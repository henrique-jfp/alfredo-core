from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import Optional
import socket
import os
import time
from sqlalchemy import func
from core.brain.memory import models
from core.brain.memory.database import get_db
from fastapi.responses import FileResponse
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from core.services.calendar_service import ensure_utc, to_local, now_utc, now_local

TZ = ZoneInfo("America/Sao_Paulo")


def _to_brasilia_iso(dt: datetime | None) -> str | None:
    """Converte datetime do banco (SQLite CURRENT_TIMESTAMP = UTC naive) para ISO-8601 em Brasília (-03:00)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ).isoformat()

router = APIRouter(prefix="/api/dashboard", tags=["Dashboard"])

class CommandPayload(BaseModel):
    command: str

async def _dispatch_ws_tasks(context: dict) -> dict:
    from core.api.satellite import manager

    sent = 0
    failed = []
    for task in context.get("ws_tasks", []):
        device_id = task.get("device_id")
        payload = task.get("payload")
        if not device_id or not payload:
            failed.append({"device_id": device_id, "reason": "invalid_task"})
            continue
        target_ws = manager.active_satellites.get(device_id)
        if not target_ws:
            failed.append({"device_id": device_id, "reason": "offline"})
            continue
        try:
            await target_ws.send_json(payload)
            sent += 1
        except Exception as exc:
            failed.append({"device_id": device_id, "reason": str(exc)})
    return {"sent": sent, "failed": failed}


def _default_dashboard_device_id() -> str:
    from core.api.satellite import manager

    active_ids = [sid for sid in manager.active_satellites if sid != "dashboard-virtual-mic"]
    if "server-satellite-sala" in active_ids:
        return "server-satellite-sala"
    return active_ids[0] if active_ids else "dashboard"


@router.post("/command")
async def send_command(payload: CommandPayload, db: Session = Depends(get_db)):
    from core.brain.router import get_router
    agent = get_router()
    
    start_time = time.time()
    device_id = _default_dashboard_device_id()
    context = {"db": db, "room_id": "ROOM_LIVING", "device_id": device_id, "ws_tasks": []}
    response = agent.process(payload.command, context)
    ws_result = await _dispatch_ws_tasks(context)
    latency = int((time.time() - start_time) * 1000)
    
    interaction = models.Interaction(
        device_id=device_id,
        room_id="ROOM_LIVING",
        input_text=payload.command,
        output_text=response,
        latency_ms=latency
    )
    db.add(interaction)
    db.commit()
    
    return {"status": "success", "success": True, "response": response, "ws": ws_result}

@router.get("/stats")
def get_stats(db: Session = Depends(get_db)):
    """Retorna estatísticas gerais do sistema para os cartões (KPIs)."""
    # Total de interações realizadas
    total_interactions = db.query(models.Interaction).count()
    
    # Satélites/Dispositivos cadastrados e ONLINE (vistos nos últimos 5 minutos)
    from datetime import datetime, timedelta, timezone
    five_mins_ago = datetime.now(timezone.utc) - timedelta(minutes=5)
    devices_registered = db.query(models.Device).filter(models.Device.last_seen >= five_mins_ago).count()
    
    # Quantidade de cronômetros rodando no momento
    active_timers = db.query(models.Timer).filter(models.Timer.is_active == True).count()
    
    # Soma de tokens processados pela IA
    tokens_used_query = db.query(func.sum(models.AIUsage.tokens_used)).scalar()
    tokens_used = tokens_used_query if tokens_used_query else 0
    
    ai_requests = db.query(models.AIUsage).count()
    
    return {
        "interactions": total_interactions,
        "devices": devices_registered,
        "active_timers": active_timers,
        "tokens_used": tokens_used,
        "ai_requests": ai_requests
    }

class DreamPayload(BaseModel):
    text: str

@router.post("/dreams")
async def create_dream(payload: DreamPayload, db: Session = Depends(get_db)):
    from core.brain.router import AgentRouter
    agent = AgentRouter()
    prompt = f"Por favor, anote este sonho no meu diário de sonhos: {payload.text}"
    response = agent.process_text(prompt, context={"db": db, "room_id": "dashboard"})
    return {"status": "success", "response": response}

@router.get("/dreams")
def get_dreams(limit: int = 50, db: Session = Depends(get_db)):
    """Retorna o diário de sonhos e a frequência de palavras-chave para a nuvem de palavras."""
    dreams = db.query(models.DreamLog).order_by(models.DreamLog.created_at.desc()).limit(limit).all()
    
    word_freq = {}
    history = []
    
    for d in dreams:
        try:
            themes = json.loads(d.themes) if d.themes else []
            for theme in themes:
                t = theme.lower().strip()
                if t:
                    word_freq[t] = word_freq.get(t, 0) + 1
        except Exception:
            themes = []
            
        history.append({
            "id": d.id,
            "raw_text": d.raw_text,
            "themes": themes,
            "interpretation": d.interpretation,
            "created_at": _to_brasilia_iso(d.created_at)
        })
        
    return {
        "history": history,
        "word_freq": word_freq
    }

@router.get("/history")
def get_history(limit: int = 15, db: Session = Depends(get_db)):
    """Retorna o histórico de conversas do assistente."""
    # Filtra interações vazias (quando o STT não escuta nada)
    history = db.query(models.Interaction).filter(
        models.Interaction.input_text != None,
        models.Interaction.input_text != ""
    ).order_by(models.Interaction.timestamp.desc()).limit(limit).all()
    
    return [
        {
            "id": item.id,
            "room_id": item.room_id,
            "device_id": item.device_id,
            "input_text": item.input_text,
            "output_text": item.output_text,
            "latency_ms": item.latency_ms,
            "timestamp": _to_brasilia_iso(item.timestamp)
        } for item in history
    ]

@router.get("/ambientes")
def get_ambientes(db: Session = Depends(get_db)):
    """Retorna a lista de cômodos interativos baseados no house_context.yaml."""
    import yaml
    from core.services.home_assistant import HomeAssistantManager
    
    ha = HomeAssistantManager()
    state_dict = {}
    try:
        states = ha.list_states()
        state_dict = { s['entity_id']: s for s in states }
    except Exception:
        pass
        
    ambientes = []
    try:
        with open("house/house_context.yaml", "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
            
        for r in data.get("ambientes", []):
            room_id = r.get("id")
            room_name = r.get("names", [""])[0].title()
            prefix = r.get("scene_prefix")
            has_light_entity = r.get("has_light_entity", False)
            
            devices = []
            
            if has_light_entity:
                eid = f"light.{prefix}_luz_{prefix}"
                st = state_dict.get(eid, {})
                attrs = st.get("attributes", {}) or {}
                raw_brightness = attrs.get("brightness")
                brightness_pct = (
                    round((raw_brightness / 255) * 100)
                    if isinstance(raw_brightness, (int, float))
                    else None
                )
                devices.append({
                    "type": "light",
                    "name": "Luz",
                    "entity_id": eid,
                    "state": st.get("state", "unknown"),
                    "stateKnown": True,
                    "brightness": raw_brightness,
                    "brightnessPct": brightness_pct,
                    "rgbColor": attrs.get("rgb_color"),
                    "colorTempKelvin": attrs.get("color_temp_kelvin"),
                    "colorMode": attrs.get("color_mode"),
                    "minColorTempKelvin": attrs.get("min_color_temp_kelvin", 2700),
                    "maxColorTempKelvin": attrs.get("max_color_temp_kelvin", 6500),
                })
            else:
                eid = f"scene.luz_{prefix}"
                if eid in state_dict:
                    devices.append({
                        "type": "light",
                        "name": "Luz",
                        "entity_id": eid,
                        "state": "unknown",
                        "stateKnown": False
                    })
                    
            # Ventilador (com velocidades)
            fan_eid = f"scene.ventilador_{prefix}"
            # Também verifica no YAML se existe algum fan para o room
            has_fan = False
            if fan_eid in state_dict:
                has_fan = True
            else:
                # Checa na lista de devices
                for r_key, r_devices in data.get("devices", {}).items():
                    for dev in r_devices:
                        if dev.get("type") == "fan" and dev.get("room", "") == room_id.replace("ROOM_", "").lower():
                            has_fan = True
                            break
            
            room_name_lower = r.get("names", [""])[0].lower()
            
            if has_fan or prefix in ["sala", "casal", "quarto_laura"]:
                devices.append({
                    "type": "fan_speed",
                    "name": "Ventilador",
                    "entity_id": f"text_command:ventilador {room_name_lower}",
                    "state": "unknown",
                    "stateKnown": False
                })
                
            # TV (usando text_command para passar pelo roteador)
            if prefix in ["sala", "casal"]:
                devices.append({
                    "type": "tv",
                    "name": "Televisão",
                    "entity_id": f"text_command:ligar tv {room_name_lower}",
                    "state": "unknown",
                    "stateKnown": False
                })
                
            if prefix == "sala":
                off_scene = "scene.desligar_sala"
            elif prefix == "casal":
                off_scene = "scene.desligar_quarto_casal"
            elif prefix == "quarto_laura":
                off_scene = "scene.desligar_quarto_laura"
            else:
                off_scene = f"scene.desligar_{prefix}"

            if off_scene in state_dict or prefix in ["sala", "casal"]:
                devices.append({
                    "type": "power_off",
                    "name": "Desligar Tudo",
                    "entity_id": off_scene,
                    "state": "unknown",
                    "stateKnown": False
                })
                
            if devices:
                ambientes.append({
                    "id": room_id,
                    "name": room_name,
                    "devices": devices
                })
    except Exception as e:
        import logging
        logging.getLogger("alfredo.dashboard").error(f"Erro lendo ambientes: {e}")
        
    return ambientes

@router.get("/satellites/online")
def get_online_satellites(db: Session = Depends(get_db)):
    """Retorna a lista de satélites online (conectados no WebSocket)."""
    from core.api.satellite import manager
    
    active_ids = list(manager.active_satellites.keys())
    if "dashboard-virtual-mic" in active_ids:
        active_ids.remove("dashboard-virtual-mic")
        
    if not active_ids:
        return []
        
    devices = db.query(models.Device).filter(models.Device.device_id.in_(active_ids)).all()
    device_map = {d.device_id: getattr(d, "name", d.device_id) for d in devices}
    room_map = {d.device_id: d.room_id for d in devices if getattr(d, "room_id", None)}
    
    import yaml
    import os
    try:
        if os.path.exists("house/house_context.yaml"):
            with open("house/house_context.yaml", "r", encoding="utf-8") as f:
                house = yaml.safe_load(f)
                sats = house.get("satellites", {})
                if isinstance(sats, dict):
                    for sat_id, sat_data in sats.items():
                        if sat_id not in device_map:
                            device_map[sat_id] = sat_data.get("name", f"Satélite {sat_id}")
    except Exception:
        pass
    
    # Adicionar nomes amigáveis para IDs conhecidos
    if "server-satellite-sala" not in device_map or device_map["server-satellite-sala"] == "server-satellite-sala":
        device_map["server-satellite-sala"] = "Satélite da Sala (Central)"
        
    if "SAT_BEDROOM" not in device_map or device_map["SAT_BEDROOM"] == "SAT_BEDROOM":
        device_map["SAT_BEDROOM"] = "Satélite do Quarto"
    
    return [
        {
            "device_id": did,
            "room_id": room_map.get(did, "UNKNOWN"),
            "name": device_map.get(did, did),
        } for did in active_ids
    ]

@router.get("/lists")
def get_lists(db: Session = Depends(get_db)):
    """Retorna as listas de compras e tarefas atuais."""
    items = db.query(models.ListItem).order_by(models.ListItem.created_at.desc()).all()
    
    compras = []
    tarefas = []
    
    for item in items:
        obj = {
            "id": item.id,
            "content": item.content,
            "room_id": item.room_id,
            "created_at": _to_brasilia_iso(item.created_at)
        }
        if item.list_type.startswith("compras_"):
            specific_list_name = item.list_type.replace("compras_", "").replace("_", " ").title()
            obj["content"] = f"[{specific_list_name}] {item.content}"
            compras.append(obj)
        elif item.list_type == "compras":
            compras.append(obj)
        elif item.list_type == "tarefas":
            tarefas.append(obj)
            
    return {
        "compras": compras,
        "tarefas": tarefas
    }

class TimerCreate(BaseModel):
    timer_type: str = "timer"  # "timer" ou "alarm"
    duration_seconds: Optional[int] = None
    target_time: Optional[str] = None  # "HH:MM" para alarmes
    message: Optional[str] = None
    room_id: str = "all"
    notify_whatsapp: bool = True
    call_whatsapp: bool = False


@router.get("/timers")
def get_timers(db: Session = Depends(get_db)):
    """Retorna todos os timers e lembretes ativos."""
    timers = db.query(models.Timer).filter(models.Timer.is_active == True).order_by(models.Timer.expires_at.asc()).all()

    return [
        {
            "id": t.id,
            "room_id": t.room_id,
            "duration_seconds": t.duration_seconds,
            "expires_at": (t.expires_at.isoformat() + "Z") if (t.expires_at and not t.expires_at.tzinfo) else (t.expires_at.isoformat() if t.expires_at else None),
            "message": t.message,
            "timer_type": t.timer_type,
            "notify_whatsapp": bool(getattr(t, "notify_whatsapp", False)),
            "call_whatsapp": bool(getattr(t, "call_whatsapp", False)),
        } for t in timers
    ]


@router.post("/timers")
def create_timer(payload: TimerCreate, db: Session = Depends(get_db)):
    """Cria um novo timer ou alarme pelo Dashboard."""
    now_sp = datetime.now(TZ)
    is_alarm = payload.timer_type == "alarm"

    if is_alarm:
        if not payload.target_time or ":" not in payload.target_time:
            raise HTTPException(status_code=400, detail="Informe o horário no formato HH:MM para alarmes.")
        try:
            hh, mm = map(int, payload.target_time.strip().split(":", 1))
            if not (0 <= hh <= 23 and 0 <= mm <= 59):
                raise ValueError()
        except ValueError:
            raise HTTPException(status_code=400, detail="Horário inválido. Use HH:MM (ex: 07:30).")
        target_dt = now_sp.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target_dt <= now_sp:
            target_dt += timedelta(days=1)
        duration_seconds = int((target_dt - now_sp).total_seconds())
        expires_at = target_dt.astimezone(timezone.utc)
    else:
        duration_seconds = int(payload.duration_seconds or 0)
        if duration_seconds <= 0:
            raise HTTPException(status_code=400, detail="Informe uma duração maior que zero.")
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=duration_seconds)

    new_timer = models.Timer(
        room_id=payload.room_id or "all",
        duration_seconds=duration_seconds,
        expires_at=expires_at,
        message=(payload.message or "").strip() or None,
        timer_type="alarm" if is_alarm else "timer",
        notify_whatsapp=bool(payload.notify_whatsapp or payload.call_whatsapp),
        call_whatsapp=bool(payload.call_whatsapp),
        is_active=True,
    )
    db.add(new_timer)
    db.commit()
    db.refresh(new_timer)

    from core.services.scheduler import wakeup_scheduler
    wakeup_scheduler()

    return {
        "id": new_timer.id,
        "room_id": new_timer.room_id,
        "duration_seconds": new_timer.duration_seconds,
        "expires_at": new_timer.expires_at.isoformat() if new_timer.expires_at.tzinfo else new_timer.expires_at.isoformat() + "Z",
        "message": new_timer.message,
        "timer_type": new_timer.timer_type,
        "notify_whatsapp": bool(new_timer.notify_whatsapp),
        "call_whatsapp": bool(new_timer.call_whatsapp),
    }


@router.post("/timers/{timer_id}/snooze")
def snooze_timer(timer_id: int, minutes: int = 5, db: Session = Depends(get_db)):
    """Adia um timer/alarme ativo em N minutos (padrão: +5 min)."""
    timer = db.query(models.Timer).filter(models.Timer.id == timer_id, models.Timer.is_active == True).first()
    if not timer:
        raise HTTPException(status_code=404, detail="Timer não encontrado.")
    extra_sec = max(60, int(minutes) * 60)
    base_exp = timer.expires_at if timer.expires_at.tzinfo else timer.expires_at.replace(tzinfo=timezone.utc)
    now_utc = datetime.now(timezone.utc)
    timer.expires_at = max(base_exp, now_utc) + timedelta(seconds=extra_sec)
    timer.duration_seconds = int((timer.expires_at - now_utc).total_seconds())
    db.commit()
    from core.services.scheduler import wakeup_scheduler
    wakeup_scheduler()
    return {"status": "success", "expires_at": timer.expires_at.isoformat()}


@router.delete("/timers/{timer_id}")
def delete_timer(timer_id: int, db: Session = Depends(get_db)):
    """Exclui ou cancela um timer ativo."""
    timer = db.query(models.Timer).filter(models.Timer.id == timer_id).first()
    if timer:
        db.delete(timer)
        db.commit()
    return {"status": "success"}

class SpotifyCredentials(BaseModel):
    client_id: str
    client_secret: str

@router.get("/integrations")
def get_integrations(db: Session = Depends(get_db)):
    """Retorna o status das integrações e o IP local."""
    spotify = db.query(models.AppIntegration).filter(models.AppIntegration.app_name == "spotify").first()
    google_cal = db.query(models.AppIntegration).filter(models.AppIntegration.app_name == "google_calendar").first()
    
    # Tenta descobrir o IP real da máquina na rede local para o QR Code
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('10.255.255.255', 1))
        local_ip = s.getsockname()[0]
    except Exception:
        local_ip = "127.0.0.1"
    finally:
        s.close()
        
    return {
        "local_ip": local_ip,
        "spotify": {
            "is_configured": spotify is not None and bool(spotify.client_id),
            "is_connected": spotify.is_connected if spotify else False
        },
        "google_calendar": {
            "is_configured": google_cal is not None and bool(google_cal.client_id),
            "is_connected": google_cal.is_connected if google_cal else False
        }
    }

@router.post("/integrations/spotify/save")
def save_spotify_keys(creds: SpotifyCredentials, db: Session = Depends(get_db)):
    # Salva no .env permanentemente
    from core.services.env_manager import set_env_var, sync_env_to_db
    set_env_var("SPOTIFY_CLIENT_ID", creds.client_id)
    set_env_var("SPOTIFY_CLIENT_SECRET", creds.client_secret)
    
    # Salva no DB também
    spotify = db.query(models.AppIntegration).filter(models.AppIntegration.app_name == "spotify").first()
    if not spotify:
        spotify = models.AppIntegration(
            app_name="spotify",
            client_id=creds.client_id,
            client_secret=creds.client_secret,
            is_connected=False
        )
        db.add(spotify)
    else:
        spotify.client_id = creds.client_id
        spotify.client_secret = creds.client_secret
        spotify.is_connected = False
        
    db.commit()
    return {"status": "success", "message": "Credenciais salvas no .env permanentemente."}

@router.post("/integrations/spotify/test")
async def test_spotify_connection():
    """Testa a conexão do Spotify simulando 1 segundo de silêncio na API."""
    import spotipy
    from core.services.spotify_service import get_spotify_client
    
    sp = get_spotify_client()
    if not sp:
        return {"error": "Spotify não configurado."}
        
    try:
        # Pega devices
        devices = sp.devices()
        if not devices or not devices.get('devices'):
            return {"error": "Nenhum dispositivo ativo encontrado no Spotify."}
            
        return {"status": "success", "message": "Conexão bem sucedida com Spotify!"}
    except spotipy.exceptions.SpotifyException as e:
        return {"error": f"Erro Spotify API: {str(e)}"}
    except Exception as e:
        return {"error": f"Erro interno: {str(e)}"}

# --- ROTINAS ---

class RoutineCreate(BaseModel):
    name: str
    trigger_type: str = "time"
    trigger_value: str
    action_type: str
    action_value: str
    room_id: str
    days_of_week: str = "0,1,2,3,4,5,6"
    repeat_interval_minutes: Optional[int] = None
    repeat_until: Optional[str] = None
    skip_holidays: bool = False
    notify_whatsapp: bool = False


class RoutineUpdate(BaseModel):
    name: Optional[str] = None
    trigger_type: Optional[str] = None
    trigger_value: Optional[str] = None
    action_type: Optional[str] = None
    action_value: Optional[str] = None
    room_id: Optional[str] = None
    days_of_week: Optional[str] = None
    repeat_interval_minutes: Optional[int] = None
    repeat_until: Optional[str] = None
    skip_holidays: Optional[bool] = None
    notify_whatsapp: Optional[bool] = None
    is_active: Optional[bool] = None


def _compute_next_run_label(r: models.Routine, now: datetime) -> str:
    if not r.is_active:
        return "Pausada"
    if r.trigger_type == "sunset_offset":
        return f"Pôr do sol ({r.trigger_value})"

    from core.services.holidays_br import is_holiday_br
    today_str = now.strftime("%Y-%m-%d")
    days_list = [d.strip() for d in (r.days_of_week or "0,1,2,3,4,5,6").split(",")]
    day_names = ["Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb"]

    try:
        hh, mm = [int(x) for x in (r.trigger_value or "00:00").split(":")]
    except Exception:
        return r.trigger_value or ""

    for offset in range(0, 15):
        cand_date = (now + timedelta(days=offset)).date()
        cand_str = cand_date.strftime("%Y-%m-%d")
        cand_dow = str((cand_date.weekday() + 1) % 7)
        if cand_dow not in days_list:
            continue
        if offset == 0 and r.skipped_date == today_str:
            continue
        if r.skip_holidays and is_holiday_br(cand_date)[0]:
            continue
        if offset == 0:
            now_min = now.hour * 60 + now.minute
            start_min = hh * 60 + mm
            if r.repeat_interval_minutes and r.repeat_until:
                try:
                    u_hh, u_mm = [int(x) for x in r.repeat_until.split(":")]
                    until_min = u_hh * 60 + u_mm
                except Exception:
                    until_min = start_min
                if now_min < start_min:
                    return f"Hoje às {r.trigger_value}"
                if now_min < until_min:
                    step = max(1, int(r.repeat_interval_minutes))
                    steps_passed = ((now_min - start_min) // step) + 1
                    next_min = start_min + steps_passed * step
                    if next_min <= until_min:
                        return f"Hoje às {next_min // 60:02d}:{next_min % 60:02d}"
                continue
            if now_min >= start_min:
                continue
            return f"Hoje às {r.trigger_value}"
        if offset == 1:
            return f"Amanhã às {r.trigger_value}"
        return f"{day_names[int(cand_dow)]} ({cand_date.strftime('%d/%m')}) às {r.trigger_value}"
    return r.trigger_value or ""


def _serialize_routine(r: models.Routine, now: datetime | None = None) -> dict:
    now = now or datetime.now(TZ)
    today_str = now.strftime("%Y-%m-%d")
    return {
        "id": r.id,
        "name": r.name,
        "trigger_type": r.trigger_type,
        "trigger_value": r.trigger_value,
        "action_type": r.action_type,
        "action_value": r.action_value,
        "room_id": r.room_id,
        "is_active": bool(r.is_active),
        "days_of_week": r.days_of_week or "0,1,2,3,4,5,6",
        "repeat_interval_minutes": r.repeat_interval_minutes,
        "repeat_until": r.repeat_until,
        "skip_holidays": bool(r.skip_holidays),
        "skipped_date": r.skipped_date,
        "notify_whatsapp": bool(r.notify_whatsapp),
        "is_skipped_today": r.skipped_date == today_str,
        "next_run_label": _compute_next_run_label(r, now),
        "last_run": _to_brasilia_iso(r.last_run) if r.last_run else None,
        "created_at": _to_brasilia_iso(r.created_at) if r.created_at else None,
    }


@router.get("/routines")
def get_routines(db: Session = Depends(get_db)):
    """Retorna todas as rotinas enriquecidas com status de hoje e próximo disparo."""
    now = datetime.now(TZ)
    routines = db.query(models.Routine).order_by(models.Routine.created_at.desc()).all()
    return [_serialize_routine(r, now) for r in routines]


@router.post("/routines")
def create_routine(payload: RoutineCreate, db: Session = Depends(get_db)):
    """Cria uma nova rotina."""
    new_routine = models.Routine(
        name=payload.name.strip(),
        trigger_type=payload.trigger_type,
        trigger_value=payload.trigger_value,
        action_type=payload.action_type,
        action_value=payload.action_value,
        room_id=payload.room_id,
        days_of_week=payload.days_of_week,
        repeat_interval_minutes=payload.repeat_interval_minutes,
        repeat_until=payload.repeat_until,
        skip_holidays=payload.skip_holidays,
        notify_whatsapp=payload.notify_whatsapp,
    )
    db.add(new_routine)
    db.commit()
    db.refresh(new_routine)
    try:
        from core.services.scheduler import wakeup_scheduler
        wakeup_scheduler()
    except Exception:
        pass
    return _serialize_routine(new_routine)


@router.put("/routines/{routine_id}")
def update_routine(routine_id: int, payload: RoutineUpdate, db: Session = Depends(get_db)):
    """Atualiza uma rotina existente."""
    routine = db.query(models.Routine).filter(models.Routine.id == routine_id).first()
    if not routine:
        raise HTTPException(status_code=404, detail="Rotina não encontrada.")

    update_data = payload.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        if field == "name" and isinstance(value, str):
            value = value.strip()
        setattr(routine, field, value)

    db.commit()
    db.refresh(routine)
    try:
        from core.services.scheduler import wakeup_scheduler
        wakeup_scheduler()
    except Exception:
        pass
    return _serialize_routine(routine)


@router.post("/routines/{routine_id}/skip-today")
def skip_routine_today(routine_id: int, db: Session = Depends(get_db)):
    """Alterna o pulo da rotina apenas para o dia de hoje."""
    routine = db.query(models.Routine).filter(models.Routine.id == routine_id).first()
    if not routine:
        raise HTTPException(status_code=404, detail="Rotina não encontrada.")

    now = datetime.now(TZ)
    today_str = now.strftime("%Y-%m-%d")
    if routine.skipped_date == today_str:
        routine.skipped_date = None
    else:
        routine.skipped_date = today_str
    db.commit()
    db.refresh(routine)
    return _serialize_routine(routine, now)


@router.delete("/routines/{routine_id}")
def delete_routine(routine_id: int, db: Session = Depends(get_db)):
    """Exclui uma rotina."""
    routine = db.query(models.Routine).filter(models.Routine.id == routine_id).first()
    if routine:
        db.delete(routine)
        db.commit()
    return {"status": "success"}


@router.patch("/routines/{routine_id}/toggle")
def toggle_routine(routine_id: int, db: Session = Depends(get_db)):
    """Pausa ou ativa uma rotina."""
    routine = db.query(models.Routine).filter(models.Routine.id == routine_id).first()
    if not routine:
        raise HTTPException(status_code=404, detail="Rotina não encontrada.")

    routine.is_active = not routine.is_active
    db.commit()
    db.refresh(routine)
    return _serialize_routine(routine)

@router.post("/routines/{routine_id}/test")
def test_routine(routine_id: int, db: Session = Depends(get_db)):
    """Dispara a rotina instantaneamente para testes, sem alterar a agenda."""
    import threading
    threading.Thread(target=_dispatch_routine_test, args=(routine_id,), daemon=True).start()
    return {"status": "success", "message": "A rotina foi enviada para execução!"}

def _dispatch_routine_test(routine_id: int):
    import asyncio
    from core.services.scheduler import execute_routine_now
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(execute_routine_now(routine_id))

# --- CONFIGURAÇÕES ---

class SettingsPayload(BaseModel):
    settings: dict
    
@router.get("/settings")
def get_settings(db: Session = Depends(get_db)):
    """Retorna todas as configurações."""
    settings = db.query(models.Setting).all()
    # Converte de lista de models para um dict simples {key: value}
    settings_dict = {s.key: s.value for s in settings}
    settings_dict.setdefault("oww_wake_word", "alfredo")
    return settings_dict

@router.post("/settings")
async def save_settings(payload: SettingsPayload, db: Session = Depends(get_db)):
    """Salva um dicionário de configurações e avisa satélites se a wake word mudar."""
    wake_changed = False
    new_wake_word = ""

    for key, value in payload.settings.items():
        if key == "oww_wake_word":
            val_norm = str(value).strip().lower()
            if val_norm not in ("alfredo", "alexa", "both"):
                val_norm = "alfredo"
            value = val_norm

        setting = db.query(models.Setting).filter(models.Setting.key == key).first()
        if setting:
            if key == "oww_wake_word" and setting.value != value:
                wake_changed = True
                new_wake_word = value
            setting.value = value
        else:
            if key == "oww_wake_word":
                wake_changed = True
                new_wake_word = value
            new_setting = models.Setting(key=key, value=value)
            db.add(new_setting)

    db.commit()

    # Se a wake word do OpenWakeWord mudou, avisa todos os satélites via WebSocket em tempo real
    if wake_changed and new_wake_word:
        from core.api.main import get_active_connections
        active_conns = get_active_connections()
        for device_id, ws in active_conns.items():
            try:
                await ws.send_json({
                    "type": "update_wake_word",
                    "wake_word": new_wake_word,
                })
            except Exception:
                pass

    return {"status": "success", "wake_word_updated": wake_changed}

class VoiceTestPayload(BaseModel):
    voice_name: str

@router.post("/tts/test")
async def test_tts(payload: VoiceTestPayload):
    """Testa uma voz específica e retorna o áudio."""
    from core.voice.tts.engine import get_tts_engine
    
    temp_dir = os.path.join(os.getcwd(), "tmp")
    os.makedirs(temp_dir, exist_ok=True)
    output_filepath = os.path.join(temp_dir, f"test_{int(time.time())}.wav")
    
    try:
        tts = get_tts_engine()
        tts.reload_voice(payload.voice_name)
        await tts.synthesize_wav("Olá, eu sou o seu assistente. Como posso ajudar hoje?", output_filepath)
        return FileResponse(output_filepath, media_type="audio/wav")
    except Exception as e:
        return {"error": str(e)}

# --- ENDEREÇOS SALVOS ---

class LocationCreate(BaseModel):
    name: str
    latitude: str
    longitude: str
    icon: str = "pin"

@router.get("/locations")
def get_locations(db: Session = Depends(get_db)):
    """Retorna todos os endereços salvos."""
    locations = db.query(models.SavedLocation).order_by(models.SavedLocation.created_at.desc()).all()
    return [
        {
            "id": loc.id,
            "name": loc.name,
            "latitude": loc.latitude,
            "longitude": loc.longitude,
            "icon": loc.icon,
            "created_at": _to_brasilia_iso(loc.created_at)
        } for loc in locations
    ]

@router.post("/locations")
def create_location(payload: LocationCreate, db: Session = Depends(get_db)):
    """Cria um novo endereço salvo."""
    new_loc = models.SavedLocation(
        name=payload.name,
        latitude=payload.latitude,
        longitude=payload.longitude,
        icon=payload.icon
    )
    db.add(new_loc)
    db.commit()
    db.refresh(new_loc)
    return {"status": "success", "id": new_loc.id}

@router.delete("/locations/{location_id}")
def delete_location(location_id: int, db: Session = Depends(get_db)):
    """Exclui um endereço salvo."""
    loc = db.query(models.SavedLocation).filter(models.SavedLocation.id == location_id).first()
    if loc:
        db.delete(loc)
        db.commit()
    return {"status": "success"}

# --- INTELIGÊNCIA / MEMÓRIA ---

@router.get("/memories")
def get_memories(db: Session = Depends(get_db)):
    memories = db.query(models.MemoryFact).order_by(models.MemoryFact.created_at.desc()).all()
    return [{"id": m.id, "fact": m.fact, "room_id": m.room_id, "created_at": _to_brasilia_iso(m.created_at)} for m in memories]

class MemoryCreate(BaseModel):
    fact: str
    room_id: str = "default"

@router.post("/memories")
def create_memory(payload: MemoryCreate, db: Session = Depends(get_db)):
    new_mem = models.MemoryFact(fact=payload.fact, room_id=payload.room_id)
    db.add(new_mem)
    db.commit()
    db.refresh(new_mem)
    return {"status": "success", "id": new_mem.id}

@router.delete("/memories/{memory_id}")
def delete_memory(memory_id: int, db: Session = Depends(get_db)):
    mem = db.query(models.MemoryFact).filter(models.MemoryFact.id == memory_id).first()
    if mem:
        db.delete(mem)
        db.commit()
    return {"status": "success"}

class MemoryUpdate(BaseModel):
    fact: str

@router.put("/memories/{memory_id}")
def update_memory(memory_id: int, payload: MemoryUpdate, db: Session = Depends(get_db)):
    mem = db.query(models.MemoryFact).filter(models.MemoryFact.id == memory_id).first()
    if not mem:
        return {"error": "Memory not found"}
    mem.fact = payload.fact
    db.commit()
    return {"status": "success", "id": mem.id}

@router.get("/status")
def get_api_status():
    from core.services.key_manager import get_simple_status
    ks = get_simple_status()
    
    return {
        "status": "online",
        "model": "gemini-3.1-flash-lite",
        "gemini": {
            "total_keys": ks["gemini_total_keys"],
            "active_keys": ks["gemini_active_keys"],
            "in_cooldown": ks["gemini_in_cooldown"],
            "total_requests": ks["gemini_total_requests"]
        },
        "groq": {
            "total_keys": ks["groq_total_keys"],
            "active_keys": ks["groq_active_keys"],
            "in_cooldown": ks["groq_in_cooldown"],
            "total_requests": ks["groq_total_requests"]
        }
    }

class DateRangePayload(BaseModel):
    start: str = ""
    end: str = ""

@router.get("/events")
def get_events(start: str = "", end: str = "", db: Session = Depends(get_db)):
    """Retorna eventos do calendário em um intervalo de datas."""
    now = now_local()
    if start:
        start_dt = datetime.fromisoformat(start)
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=TZ)
        start_utc = ensure_utc(start_dt)
    else:
        start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
        start_utc = ensure_utc(start_dt)

    if end:
        end_dt = datetime.fromisoformat(end)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=TZ)
        end_utc = ensure_utc(end_dt)
    else:
        end_dt = start_dt + timedelta(days=6)
        end_dt = end_dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        end_utc = ensure_utc(end_dt)

    events = db.query(models.Event).filter(
        models.Event.start_time >= start_utc,
        models.Event.start_time <= end_utc
    ).order_by(models.Event.start_time.asc()).all()

    result = []
    for e in events:
        local = to_local(e.start_time)
        hora_str = local.strftime("%H:%M").replace(":00", " horas")
        result.append({
            "id": e.id,
            "title": e.title,
            "start_time": local.isoformat(),
            "time": hora_str,
            "date": local.strftime("%Y-%m-%d"),
            "day_name": local.strftime("%A").capitalize(),
            "room_id": e.room_id,
            "source": e.source,
        })

    return {"events": result, "start": start_dt.isoformat(), "end": end_dt.isoformat()}

class EventCreatePayload(BaseModel):
    title: str
    start_time: str
    room_id: str = "ROOM_LIVING"
    reminders: str = "60"

@router.post("/events")
def create_event(payload: EventCreatePayload, db: Session = Depends(get_db)):
    """Cria um novo evento no calendário."""
    try:
        from core.services.calendar_service import ensure_utc, create_event as ce
        start_dt = datetime.fromisoformat(payload.start_time)
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=TZ)
        start_utc = ensure_utc(start_dt)
        event = ce(
            db=db,
            title=payload.title,
            start_time=start_utc,
            room_id=payload.room_id,
            source="LOCAL",
            reminders=payload.reminders,
        )
        return {"status": "created", "id": event.id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.delete("/events/{event_id}")
def delete_event(event_id: int, db: Session = Depends(get_db)):
    """Remove um evento."""
    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Evento não encontrado")
    db.delete(event)
    db.commit()
    return {"status": "deleted"}

@router.get("/ai_metrics")
def get_ai_metrics(db: Session = Depends(get_db)):
    from sqlalchemy import func
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    one_hour_ago = now - timedelta(hours=1)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    # Agrupar por chaves (provider)
    usage_by_provider = db.query(
        models.AIUsage.provider,
        func.count(models.AIUsage.id).label("requests"),
        func.sum(models.AIUsage.tokens_used).label("tokens")
    ).group_by(models.AIUsage.provider).all()

    keys_data = []
    total_tokens = 0
    for p, r, t in usage_by_provider:
        keys_data.append({
            "provider": p,
            "requests": r,
            "tokens": t or 0
        })
        total_tokens += (t or 0)

    # Requisições e tokens totais
    global_requests = db.query(func.count(models.AIUsage.id)).scalar() or 0

    # RPM e TPM (última hora dividida por 60)
    last_hour_usage = db.query(
        func.count(models.AIUsage.id).label("requests"),
        func.sum(models.AIUsage.tokens_used).label("tokens")
    ).filter(models.AIUsage.timestamp >= one_hour_ago).first()

    rpm = (last_hour_usage.requests or 0) / 60.0
    tpm = (last_hour_usage.tokens or 0) / 60.0

    # Latência média (últimas 10 reqs)
    recent_latencies = db.query(models.AIUsage.latency_ms).order_by(models.AIUsage.id.desc()).limit(10).all()
    latencies = [x[0] for x in recent_latencies if x[0]]
    avg_latency = sum(latencies) / len(latencies) if latencies else 0

    # Custo estimado (ex: $0.15 por 1M tokens) - como estamos no free tier, é economia.
    estimated_savings_usd = (total_tokens / 1_000_000) * 0.15

    return {
        "model": "gemini-3.1-flash-lite",
        "global_requests": global_requests,
        "total_tokens": total_tokens,
        "rpm": round(rpm, 2),
        "tpm": round(tpm, 2),
        "avg_latency_ms": int(avg_latency),
        "estimated_savings_usd": round(estimated_savings_usd, 4),
        "keys": keys_data
    }


class VoicePreviewPayload(BaseModel):
    voice: str = "pt-BR-FranciscaNeural"
    assistant_name: str = "Alfredo"


_ALLOWED_PREVIEW_VOICES = frozenset({
    "pt-BR-FranciscaNeural",
    "pt-BR-AntonioNeural",
    "pt-BR-ThalitaNeural",
})


@router.post("/voice/preview")
async def preview_assistant_voice(payload: VoicePreviewPayload):
    """Sintetiza em memória uma prévia curta da voz selecionada (MP3 via Edge-TTS)."""
    from fastapi.responses import Response
    import edge_tts

    voice = payload.voice.strip() if payload.voice else "pt-BR-FranciscaNeural"
    if voice not in _ALLOWED_PREVIEW_VOICES:
        voice = "pt-BR-FranciscaNeural"

    name = (payload.assistant_name or "Alfredo").strip()[:30]
    sample_text = f"Olá! Eu sou o {name}, seu assistente residencial. Esta é uma prévia da minha voz."

    chunks = bytearray()
    communicate = edge_tts.Communicate(sample_text, voice, rate="+15%")
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            chunks.extend(chunk["data"])

    if not chunks:
        raise HTTPException(status_code=502, detail="Falha ao sintetizar prévia de voz.")

    return Response(content=bytes(chunks), media_type="audio/mpeg")
