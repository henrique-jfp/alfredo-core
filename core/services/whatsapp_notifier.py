"""
Serviço central de integração do Alfredo OS com a Evolution API.
Usa EXCLUSIVAMENTE a instância dedicada ALFREDO_WA_INSTANCE (padrão: 'alfredo_core'),
sem interferir em instâncias de outros projetos (ex: Porttag).
"""
import os
import re
import json
import logging
import requests
from typing import Optional, Dict, Any, List

logger = logging.getLogger("alfredo.whatsapp_notifier")

DEFAULT_WA_URL = "http://127.0.0.1:8085"
DEFAULT_WA_INSTANCE = "alfredo_core"
DEFAULT_WEBHOOK_URL = "http://172.19.0.1:10001/api/whatsapp/webhook"


def _get_config() -> tuple[str, str, str]:
    wa_url = (os.getenv("ALFREDO_WA_URL") or os.getenv("HEALTHCHECK_WA_URL") or DEFAULT_WA_URL).rstrip("/")
    api_key = os.getenv("ALFREDO_WA_APIKEY") or os.getenv("HEALTHCHECK_WA_APIKEY") or ""
    instance = (os.getenv("ALFREDO_WA_INSTANCE") or DEFAULT_WA_INSTANCE).strip()
    return wa_url, api_key, instance


def _headers(api_key: str) -> Dict[str, str]:
    return {"apikey": api_key, "Content-Type": "application/json"}


def normalize_phone(raw: str) -> str:
    """Extrai apenas dígitos e garante DDI 55 para números BR (10-11 dígitos)."""
    if not raw:
        return ""
    # Remove sufixo JID (@s.whatsapp.net, @lid, :device)
    cleaned = raw.split("@")[0].split(":")[0]
    digits = re.sub(r"\D", "", cleaned)
    if len(digits) in (10, 11) and not digits.startswith("55"):
        digits = "55" + digits
    return digits


def _phone_variants(digits: str) -> set[str]:
    """Gera variações com/sem 9º dígito para números brasileiros (55 + DDD + 8/9 dígitos)."""
    v = {digits}
    if digits.startswith("55"):
        if len(digits) == 13 and digits[4] == "9":
            v.add(digits[:4] + digits[5:])  # sem o 9
        elif len(digits) == 12:
            v.add(digits[:4] + "9" + digits[4:])  # com o 9
    return v


def find_resident_by_phone(db, raw_phone: str):
    """Localiza um morador ativo pelo telefone, tolerando variação do 9º dígito BR."""
    from core.brain.memory import models
    norm = normalize_phone(raw_phone)
    if not norm:
        return None
    variants = _phone_variants(norm)
    residents = db.query(models.Resident).filter(models.Resident.is_active == True).all()
    for res in residents:
        res_variants = _phone_variants(normalize_phone(res.phone))
        if variants & res_variants:
            return res
    return None


def get_instance_status() -> Dict[str, Any]:
    """Retorna o status da instância exclusiva do Alfredo na Evolution API."""
    wa_url, api_key, instance = _get_config()
    if not api_key:
        return {"instance": instance, "exists": False, "status": "unconfigured", "error": "ALFREDO_WA_APIKEY não configurada"}
    try:
        r = requests.get(f"{wa_url}/instance/fetchInstances", headers=_headers(api_key), timeout=8)
        r.raise_for_status()
        for inst in r.json():
            if inst.get("name") == instance:
                return {
                    "instance": instance,
                    "exists": True,
                    "status": inst.get("connectionStatus", "unknown"),
                    "owner_jid": inst.get("ownerJid"),
                    "profile_name": inst.get("profileName"),
                }
        return {"instance": instance, "exists": False, "status": "not_created"}
    except Exception as e:
        logger.error(f"Erro ao consultar status da instância {instance}: {e}")
        return {"instance": instance, "exists": False, "status": "error", "error": str(e)}


def ensure_instance_created() -> Dict[str, Any]:
    """Garante que a instância exclusiva 'alfredo_core' existe com webhook próprio (sem afetar outras instâncias)."""
    wa_url, api_key, instance = _get_config()
    webhook_url = os.getenv("ALFREDO_WA_WEBHOOK_URL", DEFAULT_WEBHOOK_URL)

    status = get_instance_status()
    if not status.get("exists"):
        payload = {
            "instanceName": instance,
            "integration": "WHATSAPP-BAILEYS",
            "qrcode": True,
            "rejectCall": False,
            "groupsIgnore": True,
            "alwaysOnline": False,
            "readMessages": False,
            "readStatus": False,
            "syncFullHistory": False,
            "webhook": {
                "url": webhook_url,
                "byEvents": False,
                "base64": True,
                "events": ["MESSAGES_UPSERT"],
            },
        }
        r = requests.post(f"{wa_url}/instance/create", headers=_headers(api_key), json=payload, timeout=15)
        r.raise_for_status()
        data = r.json()
        logger.info(f"Instância exclusiva '{instance}' criada na Evolution API.")
        return data

    # Garante webhook configurado apenas nessa instância
    try:
        wh_payload = {
            "webhook": {
                "enabled": True,
                "url": webhook_url,
                "webhookByEvents": False,
                "webhookBase64": True,
                "events": ["MESSAGES_UPSERT"],
            }
        }
        requests.post(f"{wa_url}/webhook/set/{instance}", headers=_headers(api_key), json=wh_payload, timeout=8)
    except Exception as e:
        logger.warning(f"Não foi possível atualizar webhook de {instance}: {e}")

    return status


def get_qr_code() -> Dict[str, Any]:
    """Retorna o QR Code (base64) para parear o WhatsApp na instância exclusiva do Alfredo."""
    wa_url, api_key, instance = _get_config()
    ensure_instance_created()
    status = get_instance_status()
    if status.get("status") == "open":
        return {"instance": instance, "status": "open", "qrcode": None, "owner_jid": status.get("owner_jid")}

    r = requests.get(f"{wa_url}/instance/connect/{instance}", headers=_headers(api_key), timeout=15)
    r.raise_for_status()
    data = r.json()
    return {
        "instance": instance,
        "status": "connecting",
        "qrcode": data.get("base64"),
        "pairing_code": data.get("pairingCode"),
    }


def logout_instance() -> Dict[str, Any]:
    """Desconecta o número atual da instância exclusiva do Alfredo (para trocar de número)."""
    wa_url, api_key, instance = _get_config()
    r = requests.delete(f"{wa_url}/instance/logout/{instance}", headers=_headers(api_key), timeout=10)
    return {"instance": instance, "status_code": r.status_code, "ok": r.ok}


def send_text(phone: str, text: str) -> bool:
    """Envia mensagem de texto pela instância exclusiva do Alfredo."""
    wa_url, api_key, instance = _get_config()
    number = normalize_phone(phone)
    if not api_key or not number or not text:
        return False
    try:
        r = requests.post(
            f"{wa_url}/message/sendText/{instance}",
            headers=_headers(api_key),
            json={"number": number, "text": text},
            timeout=10,
        )
        if not r.ok:
            logger.error(f"Falha ao enviar WhatsApp ({instance} -> {number}): {r.status_code} {r.text[:200]}")
        return r.ok
    except Exception as e:
        logger.error(f"Erro ao enviar WhatsApp ({instance} -> {number}): {e}")
        return False


def send_audio_base64(phone: str, audio_base64: str) -> bool:
    """Envia nota de voz (OGG/Opus em base64) pela instância exclusiva do Alfredo."""
    wa_url, api_key, instance = _get_config()
    number = normalize_phone(phone)
    if not api_key or not number or not audio_base64:
        return False
    try:
        r = requests.post(
            f"{wa_url}/message/sendWhatsAppAudio/{instance}",
            headers=_headers(api_key),
            json={"number": number, "audio": audio_base64},
            timeout=15,
        )
        if not r.ok:
            logger.error(f"Falha ao enviar áudio WhatsApp ({instance} -> {number}): {r.status_code} {r.text[:200]}")
        return r.ok
    except Exception as e:
        logger.error(f"Erro ao enviar áudio WhatsApp ({instance} -> {number}): {e}")
        return False


def send_media(phone: str, media_base64: str, mediatype: str = "image", caption: str = "", mimetype: str = "image/jpeg", filename: str = "snapshot.jpg") -> bool:
    """Envia imagem/mídia em base64 (pronto para alertas da futura babá eletrônica)."""
    wa_url, api_key, instance = _get_config()
    number = normalize_phone(phone)
    if not api_key or not number or not media_base64:
        return False
    try:
        r = requests.post(
            f"{wa_url}/message/sendMedia/{instance}",
            headers=_headers(api_key),
            json={
                "number": number,
                "mediatype": mediatype,
                "mimetype": mimetype,
                "caption": caption,
                "media": media_base64,
                "fileName": filename,
            },
            timeout=15,
        )
        return r.ok
    except Exception as e:
        logger.error(f"Erro ao enviar mídia WhatsApp ({instance} -> {number}): {e}")
        return False


def send_call_offer(phone: str, is_video: bool = False, call_duration: int = 10) -> bool:
    """Dispara uma ligação de alerta (Offer Call) via Evolution API para chamar atenção no celular."""
    wa_url, api_key, instance = _get_config()
    number = normalize_phone(phone)
    if not api_key or not number:
        return False
    try:
        r = requests.post(
            f"{wa_url}/call/offer/{instance}",
            headers=_headers(api_key),
            json={
                "number": number,
                "isVideo": bool(is_video),
                "callDuration": max(3, min(30, int(call_duration))),
            },
            timeout=15,
        )
        if not r.ok:
            logger.error(f"Falha ao disparar ligação WhatsApp ({instance} -> {number}): {r.status_code} {r.text[:200]}")
        else:
            logger.info(f"📞 Ligação de alerta WhatsApp disparada ({instance} -> {number}, {call_duration}s)")
        return r.ok
    except Exception as e:
        logger.error(f"Erro ao disparar ligação WhatsApp ({instance} -> {number}): {e}")
        return False


def call_residents(db, category: Optional[str] = None, call_duration: int = 10) -> int:
    """Dispara ligação de alerta no WhatsApp para moradores ativos da categoria."""
    from core.brain.memory import models
    q = db.query(models.Resident).filter(models.Resident.is_active == True)
    if category == "calendar":
        q = q.filter(models.Resident.notify_calendar == True)
    elif category == "lists":
        q = q.filter(models.Resident.notify_lists == True)
    elif category == "baby":
        q = q.filter(models.Resident.notify_baby == True)
    elif category == "commands":
        q = q.filter(models.Resident.allow_commands == True)
    called = 0
    for res in q.all():
        if send_call_offer(res.phone, call_duration=call_duration):
            called += 1
    return called


def send_to_admins(db, text: str) -> int:
    """Envia mensagem para todos os moradores ativos marcados como is_admin."""
    from core.brain.memory import models
    admins = db.query(models.Resident).filter(
        models.Resident.is_active == True,
        models.Resident.is_admin == True,
    ).all()
    sent = 0
    for admin in admins:
        if send_text(admin.phone, text):
            sent += 1
    return sent


def send_to_residents(db, text: str, category: Optional[str] = None) -> int:
    """Envia mensagem para moradores ativos filtrando por categoria ('calendar', 'lists', 'baby')."""
    from core.brain.memory import models
    q = db.query(models.Resident).filter(models.Resident.is_active == True)
    if category == "calendar":
        q = q.filter(models.Resident.notify_calendar == True)
    elif category == "lists":
        q = q.filter(models.Resident.notify_lists == True)
    elif category == "baby":
        q = q.filter(models.Resident.notify_baby == True)
    sent = 0
    for res in q.all():
        if send_text(res.phone, text):
            sent += 1
    return sent


def fetch_media_base64(message_key: Dict[str, Any]) -> Optional[str]:
    """Busca o base64 de uma mídia (áudio/imagem) via Evolution API quando não vier inline no webhook."""
    wa_url, api_key, instance = _get_config()
    if not api_key or not message_key:
        return None
    try:
        r = requests.post(
            f"{wa_url}/chat/getBase64FromMediaMessage/{instance}",
            headers=_headers(api_key),
            json={"message": {"key": message_key}, "convertToMp4": False},
            timeout=15,
        )
        if r.ok:
            return r.json().get("base64")
        logger.warning(f"getBase64FromMediaMessage falhou ({r.status_code}): {r.text[:200]}")
    except Exception as e:
        logger.error(f"Erro em fetch_media_base64: {e}")
    return None
