import logging
"""
API REST para gerenciamento de cômodos (rooms) e dispositivos inteligentes
(smart_devices). Segue o mesmo padrão de core/api/tv.py.

Endpoints:
  /api/rooms          — GET (listar), POST (criar)
  /api/rooms/{id}     — PUT, DELETE
  /api/smart-devices  — GET (listar por room_id), POST (criar)
  /api/smart-devices/{id} — PUT, DELETE
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel

from core.brain.memory.database import get_db
from core.brain.memory import models

router = APIRouter(prefix="/api", tags=["smart_home"])

# ── Schemas ────────────────────────────────────────────────────────────

class RoomCreate(BaseModel):
    room_id: str
    name: str

class RoomUpdate(BaseModel):
    name: Optional[str] = None

class RoomResponse(BaseModel):
    id: int
    room_id: str
    name: str

    class Config:
        from_attributes = True

class SmartDeviceCreate(BaseModel):
    entity_id: str
    friendly_name: str
    device_type: str  # "light", "fan", "switch", "lock", "sensor"
    room_id: str
    is_active: bool = True

class SmartDeviceUpdate(BaseModel):
    friendly_name: Optional[str] = None
    device_type: Optional[str] = None
    room_id: Optional[str] = None
    is_active: Optional[bool] = None

class SmartDeviceResponse(BaseModel):
    id: int
    entity_id: str
    friendly_name: str
    device_type: str
    room_id: str
    is_active: bool

    class Config:
        from_attributes = True

# ── Rooms ──────────────────────────────────────────────────────────────

@router.get("/rooms", response_model=List[RoomResponse])
def list_rooms(db: Session = Depends(get_db)):
    """Lista todos os cômodos cadastrados."""
    return db.query(models.Room).order_by(models.Room.name).all()

@router.post("/rooms", response_model=RoomResponse)
def create_room(req: RoomCreate, db: Session = Depends(get_db)):
    """Cria um novo cômodo."""
    existing = db.query(models.Room).filter(
        models.Room.room_id == req.room_id
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Cômodo '{req.room_id}' já existe.")
    room = models.Room(room_id=req.room_id, name=req.name)
    db.add(room)
    db.commit()
    db.refresh(room)
    return room

@router.put("/rooms/{room_id}", response_model=RoomResponse)
def update_room(room_id: str, req: RoomUpdate, db: Session = Depends(get_db)):
    """Atualiza um cômodo existente."""
    room = db.query(models.Room).filter(models.Room.room_id == room_id).first()
    if not room:
        raise HTTPException(status_code=404, detail="Cômodo não encontrado.")
    if req.name is not None:
        room.name = req.name
    db.commit()
    db.refresh(room)
    return room

@router.delete("/rooms/{room_id}")
def delete_room(room_id: str, db: Session = Depends(get_db)):
    """Remove um cômodo e seus dispositivos associados."""
    room = db.query(models.Room).filter(models.Room.room_id == room_id).first()
    if not room:
        raise HTTPException(status_code=404, detail="Cômodo não encontrado.")
    # Remove dispositivos ligados a este cômodo
    db.query(models.SmartDevice).filter(
        models.SmartDevice.room_id == room_id
    ).delete()
    db.delete(room)
    db.commit()
    return {"status": "deleted"}

# ── Smart Devices ──────────────────────────────────────────────────────

@router.get("/smart-devices", response_model=List[SmartDeviceResponse])
def list_smart_devices(
    room_id: Optional[str] = None,
    device_type: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Lista dispositivos inteligentes. Filtros opcionais: room_id, device_type."""
    q = db.query(models.SmartDevice)
    if room_id:
        q = q.filter(models.SmartDevice.room_id == room_id)
    if device_type:
        q = q.filter(models.SmartDevice.device_type == device_type)
    return q.order_by(models.SmartDevice.friendly_name).all()

@router.post("/smart-devices", response_model=SmartDeviceResponse)
def create_smart_device(req: SmartDeviceCreate, db: Session = Depends(get_db)):
    """Cadastra um novo dispositivo inteligente."""
    # Verifica se o cômodo existe
    room = db.query(models.Room).filter(models.Room.room_id == req.room_id).first()
    if not room:
        raise HTTPException(
            status_code=400,
            detail=f"Cômodo '{req.room_id}' não encontrado. Crie o cômodo primeiro.",
        )
    existing = db.query(models.SmartDevice).filter(
        models.SmartDevice.entity_id == req.entity_id
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail=f"Dispositivo '{req.entity_id}' já cadastrado.")
    dev = models.SmartDevice(
        entity_id=req.entity_id,
        friendly_name=req.friendly_name,
        device_type=req.device_type,
        room_id=req.room_id,
        is_active=req.is_active,
    )
    db.add(dev)
    db.commit()
    db.refresh(dev)
    return dev

@router.put("/smart-devices/{device_id}", response_model=SmartDeviceResponse)
def update_smart_device(
    device_id: int,
    req: SmartDeviceUpdate,
    db: Session = Depends(get_db),
):
    """Atualiza um dispositivo inteligente."""
    dev = db.query(models.SmartDevice).filter(models.SmartDevice.id == device_id).first()
    if not dev:
        raise HTTPException(status_code=404, detail="Dispositivo não encontrado.")
    if req.friendly_name is not None:
        dev.friendly_name = req.friendly_name
    if req.device_type is not None:
        dev.device_type = req.device_type
    if req.room_id is not None:
        room = db.query(models.Room).filter(models.Room.room_id == req.room_id).first()
        if not room:
            raise HTTPException(status_code=400, detail=f"Cômodo '{req.room_id}' não encontrado.")
        dev.room_id = req.room_id
    if req.is_active is not None:
        dev.is_active = req.is_active
    db.commit()
    db.refresh(dev)
    return dev

@router.delete("/smart-devices/{device_id}")
def delete_smart_device(device_id: int, db: Session = Depends(get_db)):
    """Remove um dispositivo inteligente."""
    dev = db.query(models.SmartDevice).filter(models.SmartDevice.id == device_id).first()
    if not dev:
        raise HTTPException(status_code=404, detail="Dispositivo não encontrado.")
    db.delete(dev)
    db.commit()
    return {"status": "deleted"}


# ── Endpoint offline / direto (sem LLM) ────────────────────────────────

class SmartHomeOfflineRequest(BaseModel):
    """Requisição para controle direto de dispositivo inteligente."""
    action: str = "turn_on"  # "turn_on" | "turn_off" | "toggle" | "set_color" | "set_color_temp" | "set_brightness"
    entity_id: Optional[str] = None
    device_type: Optional[str] = None
    room_id: Optional[str] = None
    rgb_color: Optional[list[int]] = None
    brightness: Optional[int] = None
    brightness_pct: Optional[int] = None
    color_temp: Optional[int] = None


@router.post("/smart-home/offline")
def smart_home_offline(req: SmartHomeOfflineRequest, db: Session = Depends(get_db)):
    """
    ⚡ ENDPOINT OFFLINE — controle direto de dispositivos sem LLM.
    """
    from core.services.home_assistant import HomeAssistantManager

    ha = HomeAssistantManager()
    results = []

    resolved_brightness = req.brightness
    if resolved_brightness is None and req.brightness_pct is not None:
        pct = max(0, min(100, int(req.brightness_pct)))
        resolved_brightness = round((pct / 100) * 255)

    if req.entity_id:
        # ── Modo direto: entity_id explícito ───────────────────────
        entity_ids = [e.strip() for e in req.entity_id.split(",")]
        for eid in entity_ids:
            try:
                current_action = req.action
                if eid.startswith("scene.") and current_action == "toggle":
                    current_action = "turn_on"
                    
                if current_action == "turn_on":
                    ha.turn_on(eid, brightness=resolved_brightness)
                elif current_action == "turn_off":
                    ha.turn_off(eid)
                elif current_action == "toggle":
                    ha.toggle(eid)
                elif current_action == "set_color" and req.rgb_color:
                    ha.set_color(eid, req.rgb_color, brightness=resolved_brightness)
                elif current_action == "set_color_temp" and req.color_temp:
                    ha.set_color_temp(eid, req.color_temp, brightness=resolved_brightness)
                elif current_action == "set_brightness" and resolved_brightness is not None:
                    ha.set_brightness(eid, resolved_brightness)
                else:
                    raise HTTPException(status_code=400, detail=f"Ação inválida ou parâmetros faltando: {current_action}")
                results.append(eid)
            except Exception as e:
                logger = logging.getLogger("alfredo.api.smart_home")
                logger.error(f"Erro offline ao controlar {eid}: {e}")
    else:
        # ── Modo banco: busca devices por room_id + device_type ────
        if not req.room_id:
            raise HTTPException(status_code=400, detail="Informe entity_id ou room_id.")
        
        q = db.query(models.SmartDevice).filter(
            models.SmartDevice.room_id == req.room_id,
            models.SmartDevice.is_active == True,
        )
        if req.device_type:
            q = q.filter(models.SmartDevice.device_type == req.device_type)
        
        devices = q.all()
        if not devices:
            raise HTTPException(status_code=404, detail="Nenhum dispositivo encontrado.")
        
        for dev in devices:
            try:
                if req.action == "turn_on":
                    ha.turn_on(dev.entity_id)
                elif req.action == "turn_off":
                    ha.turn_off(dev.entity_id)
                elif req.action == "toggle":
                    ha.toggle(dev.entity_id)
                results.append(dev.friendly_name or dev.entity_id)
            except Exception as e:
                logger = logging.getLogger("alfredo.api.smart_home")
                logger.error(f"Erro offline ao controlar {dev.entity_id}: {e}")

    return {
        "status": "ok",
        "action": req.action,
        "devices_controlled": results,
    }
