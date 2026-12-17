import asyncio
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Dict, Any, List
from pydantic import BaseModel

from core.brain.memory.database import get_db
from core.brain.memory import models
from core.services.samsung_tv import SamsungTVManager, clear_smartthings_cache

router = APIRouter(prefix="/api/tv", tags=["tv"])


def _find_tv_config(room_id: str, db: Session):
    """Busca TVConfig com prioridade para ROOM_LIVING quando um alias de sala é usado."""
    r = (room_id or "").strip()
    if r.lower() in ("sala", "room_sala", "room_living", "sala de estar"):
        for candidate in ("ROOM_LIVING", "ROOM_SALA", "sala"):
            cfg = db.query(models.TVConfig).filter(models.TVConfig.room_id == candidate).first()
            if cfg:
                return cfg
    return db.query(models.TVConfig).filter(models.TVConfig.room_id == r).first()

class TVConfigRequest(BaseModel):
    room_id: str
    ip_address: str = None
    mac_address: str = None
    smartthings_pat: str = None
    smartthings_device_id: str = None

@router.get("/config/{room_id}")
def get_tv_config(room_id: str, db: Session = Depends(get_db)):
    config = db.query(models.TVConfig).filter(models.TVConfig.room_id == room_id).first()
    if not config:
        return {"configured": False}
    return {
        "configured": True,
        "room_id": config.room_id,
        "ip_address": config.ip_address,
        "mac_address": config.mac_address,
        "smartthings_pat": config.smartthings_pat,
        "smartthings_device_id": config.smartthings_device_id
    }

@router.post("/config")
def save_tv_config(req: TVConfigRequest, db: Session = Depends(get_db)):
    config = db.query(models.TVConfig).filter(models.TVConfig.room_id == req.room_id).first()
    if not config:
        config = models.TVConfig(room_id=req.room_id)
        db.add(config)
    
    config.ip_address = req.ip_address.strip() if req.ip_address else None
    config.mac_address = req.mac_address.strip() if req.mac_address else None
    config.smartthings_pat = req.smartthings_pat.strip() if req.smartthings_pat else None
    config.smartthings_device_id = req.smartthings_device_id.strip() if req.smartthings_device_id else None
    db.commit()
    clear_smartthings_cache()
    return {"status": "success"}

def _get_tv_manager(room_id: str, db: Session):
    config = _find_tv_config(room_id, db)
    if not config or not config.ip_address:
        raise HTTPException(status_code=400, detail="TV not configured for this room")
    return SamsungTVManager(
        ip=config.ip_address,
        mac=config.mac_address,
        smartthings_pat=config.smartthings_pat,
        smartthings_device_id=config.smartthings_device_id
    )

@router.post("/control/{room_id}/mute")
async def tv_mute(room_id: str, state: bool, db: Session = Depends(get_db)):
    # Quick endpoint used by local_satellite to auto-mute.
    # Só muta se SmartThings (absoluto) estiver funcional — nunca usa KEY_MUTE toggle!
    tv = _get_tv_manager(room_id, db)
    ok = await tv.set_mute(state, allow_toggle_fallback=False)
    return {"status": "success" if ok else "skipped"}

@router.post("/control/{room_id}/volume-step")
async def tv_volume_step(room_id: str, direction: str, steps: int = 10, delay: float = 0.12, db: Session = Depends(get_db)):
    """Ajusta o volume da TV enviando múltiplas teclas VOLDOWN/VOLUP.

    ⚡ Execução em BACKGROUND: retorna imediatamente para não bloquear
    outros comandos de TV (power, mute). As teclas continuam sendo
    enviadas em segundo plano via asyncio.create_task.

    Usado pelo satélite (handler _handle_volume / 'volume no X').

    Args:
        direction: 'down' ou 'up'.
        steps: Número de pressões de tecla (default 10).
        delay: Atraso entre teclas em segundos (default 0.12).
    """
    key = "KEY_VOLDOWN" if direction == "down" else "KEY_VOLUP"
    tv = _get_tv_manager(room_id, db)
    # Background task — não espera, não bloqueia outros endpoints
    asyncio.create_task(tv.send_key(key, times=steps, key_press_delay=delay))
    return {"status": "accepted", "direction": direction, "steps": steps, "delay": delay}

@router.post("/control/{room_id}/power")
async def tv_power(room_id: str, state: str = "toggle", db: Session = Depends(get_db)):
    """
    Controla o estado de energia da TV.

    - state='on':  Tenta ligar via SmartThings (comando absoluto) ou WOL (magic packet).
                   SÓ usa KEY_POWER (toggle) como último recurso se nenhum método absoluto
                   estiver disponível — KEY_POWER é um toggle que pode DESLIGAR uma TV em
                   standby, por isso é perigoso usá-lo antes do WOL.
    - state='off': power_off() via SmartThings (comando absoluto) ou KEY_POWER (toggle).
                   NÃO chama power_on depois — evita o bug 'desliga e liga'.
    - state='toggle' (padrão): apenas KEY_POWER (toggle puro).
    """
    tv = _get_tv_manager(room_id, db)

    if state == "on":
        # power_on() retorna True se disparou um comando ABSOLUTO (SmartThings ou WOL).
        # Só cai no KEY_POWER toggle se não houver MAC nem SmartThings configurados.
        powered = await tv.power_on()
        if not powered:
            # Último recurso: toggle via WebSocket (arriscado se TV em standby)
            await tv.send_key("KEY_POWER")
    elif state == "off":
        await tv.power_off()
    else:
        await tv.send_key("KEY_POWER")

    return {"status": "success", "state": state}

@router.post("/control/{room_id}/app")
async def tv_open_app(room_id: str, app_id: str, db: Session = Depends(get_db)):
    tv = _get_tv_manager(room_id, db)
    await tv.open_app(app_id)
    return {"status": "success"}

@router.post("/control/{room_id}/key")
async def tv_send_key(room_id: str, key_code: str, db: Session = Depends(get_db)):
    """Envia uma tecla bruta (KEY_NETFLIX, KEY_BT_VOICE, KEY_HOME, etc) para a TV."""
    tv = _get_tv_manager(room_id, db)
    asyncio.create_task(tv.send_key(key_code))
    return {"status": "success", "key": key_code}


@router.get("/status/{room_id}")
async def tv_status(room_id: str, db: Session = Depends(get_db)):
    tv = _get_tv_manager(room_id, db)
    return await tv.get_status()

@router.get("/diagnose/{room_id}")
async def tv_diagnose(room_id: str, db: Session = Depends(get_db)):
    config = _find_tv_config(room_id, db)
    if not config or not config.ip_address:
        raise HTTPException(status_code=400, detail="TV not configured for this room")

    tv = SamsungTVManager(
        ip=config.ip_address,
        mac=config.mac_address,
        smartthings_pat=config.smartthings_pat,
        smartthings_device_id=config.smartthings_device_id
    )
    diag = await tv.diagnose_smartthings()
    ha_entity = await tv._resolve_ha_media_player()
    diag["home_assistant"] = {
        "available": bool(ha_entity),
        "entity_id": ha_entity,
    }
    return diag
