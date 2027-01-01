import os
import re
import time
import uuid
import base64
import ipaddress
import logging
import subprocess
import asyncio
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, BackgroundTasks
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.brain.memory.database import get_db, SessionLocal
from core.brain.memory import models
from core.brain.router import get_router
from core.voice.tts.engine import get_tts_engine
from core.services import whatsapp_notifier as wa

logger = logging.getLogger("alfredo.api.whatsapp")

router = APIRouter()
tts_engine = get_tts_engine()

# ---------------------------------------------------------------------------
# Schemas — Moradores (Residents)
# ---------------------------------------------------------------------------

class ResidentCreate(BaseModel):
    name: str
    phone: str
    default_room_id: str = "ROOM_LIVING"
    is_admin: bool = False
    notify_calendar: bool = True
    notify_lists: bool = True
    notify_baby: bool = True
    can_command: bool = True
    is_active: bool = True


class ResidentUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    default_room_id: Optional[str] = None
    is_admin: Optional[bool] = None
    notify_calendar: Optional[bool] = None
    notify_lists: Optional[bool] = None
    notify_baby: Optional[bool] = None
    can_command: Optional[bool] = None
    is_active: Optional[bool] = None


def _serialize_resident(r: models.Resident) -> dict:
    return {
        "id": r.id,
        "name": r.name,
        "phone": r.phone,
        "default_room_id": r.default_room_id,
        "is_admin": bool(r.is_admin),
        "notify_calendar": bool(r.notify_calendar),
        "notify_lists": bool(r.notify_lists),
        "notify_baby": bool(r.notify_baby),
        "can_command": bool(r.can_command),
        "is_active": bool(r.is_active),
    }


@router.get("/residents")
def list_residents(db: Session = Depends(get_db)):
    rows = db.query(models.Resident).order_by(models.Resident.is_admin.desc(), models.Resident.name.asc()).all()
    return [_serialize_resident(r) for r in rows]


@router.post("/residents")
def create_resident(payload: ResidentCreate, db: Session = Depends(get_db)):
    phone = wa.normalize_phone(payload.phone)
    if len(phone) < 10:
        raise HTTPException(status_code=400, detail="Número de telefone inválido. Use DDD + número (ex: 5521999999999).")
    existing = wa.find_resident_by_phone(db, phone)
    if existing:
        raise HTTPException(status_code=409, detail=f"Já existe um morador cadastrado com este telefone ({existing.name}).")
    res = models.Resident(
        name=payload.name.strip(),
        phone=phone,
        default_room_id=payload.default_room_id or "ROOM_LIVING",
        is_admin=payload.is_admin,
        notify_calendar=payload.notify_calendar,
        notify_lists=payload.notify_lists,
        notify_baby=payload.notify_baby,
        can_command=payload.can_command,
        is_active=payload.is_active,
    )
    db.add(res)
    db.commit()
    db.refresh(res)
    return _serialize_resident(res)


@router.patch("/residents/{resident_id}")
def update_resident(resident_id: int, payload: ResidentUpdate, db: Session = Depends(get_db)):
    res = db.query(models.Resident).filter(models.Resident.id == resident_id).first()
    if not res:
        raise HTTPException(status_code=404, detail="Morador não encontrado.")
    data = payload.model_dump(exclude_unset=True)
    if "phone" in data and data["phone"] is not None:
        phone = wa.normalize_phone(data["phone"])
        if len(phone) < 10:
            raise HTTPException(status_code=400, detail="Número de telefone inválido.")
        data["phone"] = phone
    if "name" in data and data["name"] is not None:
        data["name"] = data["name"].strip()
    for k, v in data.items():
        setattr(res, k, v)
    db.commit()
    db.refresh(res)
    return _serialize_resident(res)


@router.delete("/residents/{resident_id}")
def delete_resident(resident_id: int, db: Session = Depends(get_db)):
    res = db.query(models.Resident).filter(models.Resident.id == resident_id).first()
    if not res:
        raise HTTPException(status_code=404, detail="Morador não encontrado.")
    db.delete(res)
    db.commit()
    return {"status": "deleted", "id": resident_id}


@router.post("/residents/{resident_id}/test")
def test_resident_notification(resident_id: int, db: Session = Depends(get_db)):
    res = db.query(models.Resident).filter(models.Resident.id == resident_id).first()
    if not res:
        raise HTTPException(status_code=404, detail="Morador não encontrado.")
    ok = wa.send_text(
        res.phone,
        f"🎩 Olá, *{res.name}*! Esta é uma mensagem de teste da instância exclusiva do *Alfredo OS*.\n"
        f"Seu cômodo padrão está configurado como `{res.default_room_id}`."
    )
    if not ok:
        raise HTTPException(status_code=502, detail="Falha ao enviar mensagem. Verifique se a instância 'alfredo_core' está conectada.")
    return {"status": "sent", "resident": res.name}


# ---------------------------------------------------------------------------
# Gerenciamento da Instância Exclusiva (Evolution API)
# ---------------------------------------------------------------------------

@router.get("/instance/status")
def instance_status():
    return wa.get_instance_status()


@router.post("/instance/qrcode")
def instance_qrcode():
    try:
        return wa.get_qr_code()
    except Exception as e:
        logger.error(f"Erro ao gerar QR Code da instância alfredo_core: {e}")
        raise HTTPException(status_code=502, detail=f"Erro na Evolution API: {e}")


@router.post("/instance/logout")
def instance_logout():
    try:
        return wa.logout_instance()
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


# ---------------------------------------------------------------------------
# Webhook Exclusivo da Instância 'alfredo_core' (Satélite via WhatsApp)
# ---------------------------------------------------------------------------

def _unwrap_message(msg: dict) -> dict:
    """Desembrulha mensagens efêmeras ou viewOnce do WhatsApp."""
    if not isinstance(msg, dict):
        return {}
    for wrapper in ("ephemeralMessage", "viewOnceMessage", "viewOnceMessageV2"):
        if isinstance(msg.get(wrapper), dict) and isinstance(msg[wrapper].get("message"), dict):
            return _unwrap_message(msg[wrapper]["message"])
    return msg


def _extract_text_from_message(msg: dict) -> Optional[str]:
    msg = _unwrap_message(msg)
    if msg.get("conversation"):
        return msg["conversation"].strip()
    ext = msg.get("extendedTextMessage")
    if isinstance(ext, dict) and ext.get("text"):
        return ext["text"].strip()
    return None


def _transcribe_audio_base64(b64_data: str) -> Optional[str]:
    """Transcreve áudio recebido pelo WhatsApp usando o Groq Whisper (envia OGG direto, com fallback WAV)."""
    raw_path = f"/tmp/wa_in_{uuid.uuid4().hex}.ogg"
    wav_path = raw_path.replace(".ogg", ".wav")
    try:
        if "," in b64_data:
            b64_data = b64_data.split(",", 1)[1]
        raw_bytes = base64.b64decode(b64_data)
        from core.voice.stt.engine import get_stt_engine
        stt = get_stt_engine()

        # Envia OGG diretamente para o Groq Whisper (mais rápido e sem perda de recompressão)
        if hasattr(stt, "transcribe_bytes"):
            txt = (stt.transcribe_bytes(raw_bytes, filename="audio.ogg") or "").strip()
            if txt:
                return txt

        # Fallback: converte para WAV 16kHz mono com filtro highpass
        with open(raw_path, "wb") as f:
            f.write(raw_bytes)
        subprocess.run(
            ["ffmpeg", "-y", "-i", raw_path, "-af", "highpass=f=80", "-ar", "16000", "-ac", "1", wav_path],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15
        )
        with open(wav_path, "rb") as f:
            wav_bytes = f.read()
        if hasattr(stt, "transcribe_bytes"):
            return (stt.transcribe_bytes(wav_bytes, filename="audio.wav") or "").strip()
        return (stt.transcribe_wav(wav_path) or "").strip()
    except Exception as e:
        logger.error(f"Erro ao transcrever áudio do WhatsApp: {e}")
        return None
    finally:
        for p in (raw_path, wav_path):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass


def _strip_lang_tags(text: str) -> str:
    """Remove tags <lang="...">...</lang> usadas pelo TTS antes de enviar texto no WhatsApp."""
    if not text:
        return ""
    return re.sub(r"</?lang[^>]*>", "", text).strip()


def _resolve_target_satellite_id(db: Session, room_id: str) -> Optional[str]:
    """Localiza um satélite online para o cômodo informado (com fallback para o satélite da sala)."""
    from core.api.satellite import manager

    active = manager.active_satellites
    if not active:
        return None

    # 1. Tenta um dispositivo cadastrado no cômodo alvo que esteja online
    try:
        room_devices = db.query(models.Device).filter(models.Device.room_id == room_id).all()
        for dev in room_devices:
            if dev.device_id in active:
                return dev.device_id
    except Exception as e:
        logger.warning(f"[WA Webhook] Falha ao consultar satélite do cômodo {room_id}: {e}")

    # 2. Fallback: satélite da sala ou primeiro satélite físico ativo
    active_ids = [sid for sid in active if sid != "dashboard-virtual-mic"]
    if "server-satellite-sala" in active_ids:
        return "server-satellite-sala"
    return active_ids[0] if active_ids else None


def _retarget_ws_tasks_for_room(context: dict, db: Session, room_id: str) -> None:
    """Redireciona ws_tasks com device_id virtual (whatsapp:...) para o satélite físico do cômodo."""
    tasks = context.get("ws_tasks") or []
    if not tasks:
        return
    from core.api.satellite import manager

    target_sat = None
    for task in tasks:
        dev_id = task.get("device_id")
        if dev_id and dev_id in manager.active_satellites:
            continue
        if target_sat is None:
            target_sat = _resolve_target_satellite_id(db, room_id)
        if target_sat:
            task["device_id"] = target_sat


async def _process_webhook_command(
    sender_phone: str,
    text: Optional[str],
    wants_audio: bool = False,
    audio_b64: Optional[str] = None,
    message_key: Optional[dict] = None,
):
    db = SessionLocal()
    try:
        resident = wa.find_resident_by_phone(db, sender_phone)
        if not resident or not resident.can_command:
            logger.info(f"[WA Webhook] Ignorando mensagem de número não autorizado: {sender_phone}")
            return

        if not text and wants_audio:
            b64 = audio_b64 or (await asyncio.to_thread(wa.fetch_media_base64, message_key) if message_key else None)
            if not b64:
                logger.warning(f"[WA Webhook] Áudio recebido de {resident.name} sem base64 disponível.")
                wa.send_text(resident.phone, "Não consegui baixar o seu áudio agora. Pode tentar novamente ou mandar por texto?")
                return
            text = await asyncio.to_thread(_transcribe_audio_base64, b64)
            if not text:
                logger.warning(f"[WA Webhook] Transcrição vazia para áudio de {resident.name}.")
                wa.send_text(resident.phone, "Não consegui entender o áudio. Pode repetir?")
                return

        if not text:
            return

        default_room = resident.default_room_id or "ROOM_LIVING"
        logger.info(f"[WA Webhook] Morador={resident.name} (room={default_room}, audio={wants_audio}) disse: {text!r}")

        t_start = time.time()
        agent = get_router()
        context = {
            "db": db,
            "room_id": default_room,
            "device_id": f"whatsapp:{resident.name}",
            "user_name": resident.name,
            "sender_phone": resident.phone,
            "ws_tasks": [],
            "source": "whatsapp",
            "wants_audio": wants_audio,
            "extra_wa_messages": [],
        }

        response_text = await asyncio.to_thread(agent.process, text, context)
        latency_ms = int((time.time() - t_start) * 1000)

        if "[IGNORE]" in response_text:
            response_text = response_text.replace("[IGNORE]", "").strip()
            if not response_text:
                return

        response_text = re.sub(r"\[DOCUMENT_FILE=.*?\]", "", response_text).strip()
        response_text = response_text.replace("**", "*")
        clean_text = _strip_lang_tags(response_text)

        # Persiste histórico da conversa no banco para contexto de curto prazo
        try:
            interaction = models.Interaction(
                device_id=f"whatsapp:{resident.name}",
                room_id=default_room,
                input_text=text,
                output_text=clean_text,
                latency_ms=latency_ms,
            )
            db.add(interaction)
            db.commit()
        except Exception as e:
            logger.warning(f"[WA Webhook] Falha ao salvar interação no histórico: {e}")
            db.rollback()

        # Redireciona tarefas de satélite (YouTube, timer_start) para o satélite físico do cômodo
        _retarget_ws_tasks_for_room(context, db, default_room)
        from core.api.dashboard import _dispatch_ws_tasks
        await _dispatch_ws_tasks(context)

        # Envia mensagens extras (ex: ingredientes separados dos passos na RecipeSkill)
        for extra_msg in context.get("extra_wa_messages") or []:
            if extra_msg and str(extra_msg).strip():
                wa.send_text(resident.phone, str(extra_msg).strip())

        # Se o morador mandou áudio e a resposta não for só "Ok.", responde em áudio (com fallback texto)
        sent_audio = False
        if wants_audio and response_text and clean_text.lower() not in {"ok", "ok."}:
            wav_out = f"/tmp/wa_out_{uuid.uuid4().hex}.wav"
            ogg_out = wav_out.replace(".wav", ".ogg")
            try:
                # Mantém tags <lang> no TTS para pronúncia nativa em traduções
                await tts_engine.synthesize_wav(response_text, wav_out)
                subprocess.run(
                    ["ffmpeg", "-y", "-i", wav_out, "-c:a", "libopus", "-b:a", "32k", ogg_out],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15
                )
                with open(ogg_out, "rb") as f:
                    b64_audio = base64.b64encode(f.read()).decode("ascii")
                sent_audio = wa.send_audio_base64(resident.phone, b64_audio)
            except Exception as e:
                logger.warning(f"[WA Webhook] Falha ao responder em áudio, enviando texto: {e}")
            finally:
                for p in (wav_out, ogg_out):
                    if os.path.exists(p):
                        try:
                            os.remove(p)
                        except Exception:
                            pass

        if not sent_audio and clean_text:
            wa.send_text(resident.phone, clean_text)
    except Exception as e:
        logger.error(f"[WA Webhook] Erro processando comando de {sender_phone}: {e}", exc_info=True)
    finally:
        db.close()


def _is_local_or_docker_client(request: Request) -> bool:
    """Aceita webhook apenas da rede local/Docker (Evolution API local) — bloqueia POSTs externos."""
    # Se veio pela borda da Cloudflare (internet pública), rejeita
    if request.headers.get("cf-connecting-ip"):
        return False
    host = request.client.host if request.client else ""
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return host in ("localhost",)


@router.post("/webhook")
async def evolution_webhook(request: Request, background_tasks: BackgroundTasks):
    """Recebe eventos MESSAGES_UPSERT exclusivamente da instância alfredo_core (somente rede local/Docker)."""
    if not _is_local_or_docker_client(request):
        logger.warning(f"[WA Webhook] Rejeitando webhook externo de {request.client.host if request.client else 'unknown'}")
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        body = await request.json()
    except Exception:
        return {"status": "ignored"}

    event = (body.get("event") or "").lower()
    if event not in ("messages.upsert", "messages_upsert"):
        return {"status": "ignored", "event": event}

    data = body.get("data") or {}
    key = data.get("key") or {}

    if key.get("fromMe"):
        return {"status": "ignored_from_me"}

    remote_jid = key.get("remoteJid") or ""
    if "@g.us" in remote_jid or "status@broadcast" in remote_jid:
        return {"status": "ignored_group"}

    sender_jid = key.get("remoteJidAlt") or remote_jid
    sender_phone = wa.normalize_phone(sender_jid)
    if not sender_phone:
        return {"status": "ignored_no_phone"}

    raw_msg = data.get("message") or {}
    msg = _unwrap_message(raw_msg)
    text = _extract_text_from_message(msg)
    wants_audio = False
    audio_b64 = None

    if not text and isinstance(msg.get("audioMessage"), dict):
        wants_audio = True
        audio_b64 = raw_msg.get("base64") or msg.get("base64") or data.get("base64")

    if not text and not wants_audio:
        return {"status": "ignored_empty"}

    background_tasks.add_task(_process_webhook_command, sender_phone, text, wants_audio, audio_b64, key)
    return {"status": "queued", "sender": sender_phone, "audio": wants_audio}


# ---------------------------------------------------------------------------
# Endpoint legado (/api/whatsapp/message) mantido para compatibilidade
# ---------------------------------------------------------------------------

class WhatsappRequest(BaseModel):
    text: str
    sender: str
    wants_audio: bool = False


@router.post("/message")
async def handle_whatsapp_message(req: WhatsappRequest, db: Session = Depends(get_db)):
    resident = wa.find_resident_by_phone(db, req.sender)
    default_room = resident.default_room_id if resident else "ROOM_LIVING"
    agent = get_router()
    context = {
        "db": db,
        "room_id": default_room,
        "device_id": req.sender,
        "user_name": resident.name if resident else None,
        "ws_tasks": [],
        "source": "whatsapp",
    }

    try:
        response_text = agent.process(req.text, context)
    except Exception as e:
        response_text = f"Desculpe, ocorreu um erro: {e}"

    if "[IGNORE]" in response_text:
        response_text = response_text.replace("[IGNORE]", "").strip()
        if not response_text:
            response_text = "Comando ignorado."

    response_text = response_text.replace("**", "*")

    document_file = None
    doc_match = re.search(r'\[DOCUMENT_FILE=(.*?)\]', response_text)
    if doc_match:
        document_file = doc_match.group(1).strip()
        response_text = response_text.replace(doc_match.group(0), "").strip()

    _QUICK_ACK = {"ok", "ok.", "oque", "oke"}
    clean_text = _strip_lang_tags(response_text)
    is_action_only = clean_text.lower() in _QUICK_ACK

    ogg_filename = None
    if req.wants_audio and not is_action_only:
        audio_filename = f"/tmp/whatsapp_{uuid.uuid4().hex}.wav"
        ogg_filename = audio_filename.replace(".wav", ".ogg")

        await tts_engine.synthesize_wav(response_text, audio_filename)
        try:
            subprocess.run([
                "ffmpeg", "-y", "-i", audio_filename,
                "-c:a", "libopus", "-b:a", "32k", ogg_filename
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError:
            pass

        if os.path.exists(audio_filename):
            os.remove(audio_filename)

    _retarget_ws_tasks_for_room(context, db, default_room)
    from core.api.dashboard import _dispatch_ws_tasks
    await _dispatch_ws_tasks(context)

    return {
        "response_text": clean_text,
        "audio_file": ogg_filename if ogg_filename and os.path.exists(ogg_filename) else None,
        "document_file": document_file if document_file and os.path.exists(document_file) else None,
        "is_action_only": is_action_only,
    }
