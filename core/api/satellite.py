from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends
from typing import Dict, List
from sqlalchemy.orm import Session
from core.brain.memory import models
from core.brain.memory.database import get_db

router = APIRouter(prefix="/api/ws", tags=["WebSockets"])

# Timeout para receive() — evita que conexões half-open fiquem presas para
# sempre. Se o satélite não enviar nada em 60s (ou a conexão TCP morrer
# silenciosamente), o servidor detecta e limpa o device_id.
WS_RECEIVE_TIMEOUT = 60

class ConnectionManager:
    def __init__(self):
        # { "device_id": WebSocket }
        self.active_satellites: Dict[str, WebSocket] = {}
        # List of Dashboard clients (listeners)
        self.dashboard_clients: List[WebSocket] = []

    async def connect_satellite(self, websocket: WebSocket, device_id: str):
        # Fecha conexão antiga se o mesmo device_id já estiver conectado
        old_ws = self.active_satellites.get(device_id)
        if old_ws is not None:
            satellite_logger.warning(
                "[RECONEXÃO] Satélite %s já estava conectado — fechando conexão anterior",
                device_id,
            )
            try:
                await old_ws.close(code=1000, reason="replaced")
            except Exception:
                pass

        await websocket.accept()
        self.active_satellites[device_id] = websocket
        satellite_logger.info(
            "[CONEXÃO] Satélite %s conectado (total: %d)",
            device_id, len(self.active_satellites),
        )

    def disconnect_satellite(self, device_id: str):
        if device_id in self.active_satellites:
            del self.active_satellites[device_id]
            satellite_logger.info(
                "[DESCONEXÃO] Satélite %s removido (total: %d)",
                device_id, len(self.active_satellites),
            )

    async def connect_dashboard(self, websocket: WebSocket):
        await websocket.accept()
        self.dashboard_clients.append(websocket)

    def disconnect_dashboard(self, websocket: WebSocket):
        if websocket in self.dashboard_clients:
            self.dashboard_clients.remove(websocket)

    async def broadcast_to_dashboards(self, data: bytes):
        for client in list(self.dashboard_clients):
            try:
                await client.send_bytes(data)
            except Exception:
                pass

    async def broadcast_state(self, state: str, source: str = "satellite"):
        if not self.dashboard_clients:
            return
        import json
        msg = json.dumps({"type": "alfredo_state", "state": state, "source": source})
        for client in list(self.dashboard_clients):
            try:
                await client.send_text(msg)
            except Exception:
                self.disconnect_dashboard(client)

    async def send_command_to_satellite(self, device_id: str, command: str, payload: dict = None):
        if device_id in self.active_satellites:
            ws = self.active_satellites[device_id]
            try:
                import json
                msg = {"type": command}
                if payload:
                    msg.update(payload)
                await ws.send_text(json.dumps(msg))
                return True
            except Exception:
                # Conexão morreu — limpa para evitar falsos "online"
                satellite_logger.warning(
                    "[STALE] Satélite %s não respondeu — removendo",
                    device_id,
                )
                self.disconnect_satellite(device_id)
                try:
                    await ws.close(code=1001, reason="stale")
                except Exception:
                    pass
                return False
        return False

manager = ConnectionManager()

import webrtcvad
import asyncio
import logging
from core.brain.memory.database import SessionLocal
from core.voice.pipeline import process_audio_pipeline

satellite_logger = logging.getLogger("alfredo.satellite")

@router.websocket("/satellite/{device_id}")
async def websocket_satellite_endpoint(websocket: WebSocket, device_id: str, target_device_id: str = None):
    await manager.connect_satellite(websocket, device_id)
    
    vad = webrtcvad.Vad(3) # Modo agressivo para ignorar ruído
    audio_buffer = bytearray()
    speech_buffer = bytearray()
    silence_frames = 0
    is_speaking = False
    
    # Configuracoes para PCM 16kHz 16-bit Mono
    SILENCE_THRESHOLD = 30 # ~900ms de silêncio para cortar
    FRAME_DURATION_MS = 30
    SAMPLE_RATE = 16000
    BYTES_PER_FRAME = int(SAMPLE_RATE * (FRAME_DURATION_MS / 1000) * 2) 
    
    async def handle_phrase(phrase_bytes: bytes, vosk_text: str = ""):
        db = SessionLocal()
        try:
            device = db.query(models.Device).filter(models.Device.device_id == device_id).first()
            room_id = device.room_id if device else "ROOM_LIVING"
            
            satellite_logger.info(f"Processando áudio captado ({len(phrase_bytes)} bytes) do {device_id}")
            if device_id != "dashboard-virtual-mic":
                await manager.broadcast_state("thinking", device_id)
            
            if device_id == "dashboard-virtual-mic":
                # Para o dashboard, não faz streaming de chunks, mas sim gera 1 único arquivo WAV com todo o texto
                # Se houver um target_device_id, enviamos o áudio para o satélite alvo (como se ele tivesse pedido)
                target_ws = manager.active_satellites.get(target_device_id) if target_device_id else None
                
                async for tts_chunk in process_audio_pipeline(phrase_bytes, device_id, room_id, db, is_webm=False, stream_tts=False, vosk_text=vosk_text):
                    if tts_chunk:
                        if target_ws:
                            try:
                                await target_ws.send_bytes(tts_chunk)
                            except:
                                pass
                        else:
                            await websocket.send_bytes(tts_chunk)
                
                if target_ws:
                    import json
                    try:
                        await target_ws.send_text(json.dumps({"type": "tts_end"}))
                    except:
                        pass
            else:
                total_bytes = 0
                import time
                t_start_tts = time.time()

                # Verifica uma vez se há som ambiente ativo; se não houver (caso padrão),
                # envia cada chunk IMEDIATAMENTE para streaming real (filler + resposta).
                mix_ambience = False
                ambience = None
                try:
                    from core.voice.ambience import get_ambience_manager
                    ambience = get_ambience_manager()
                    mix_ambience = bool(ambience and ambience.is_active)
                except Exception:
                    mix_ambience = False

                if mix_ambience:
                    tts_buffer = []
                    async for tts_chunk in process_audio_pipeline(phrase_bytes, device_id, room_id, db, is_webm=False, vosk_text=vosk_text):
                        if tts_chunk:
                            total_bytes += len(tts_chunk)
                            tts_buffer.append(tts_chunk)
                    try:
                        mixed = await ambience.mix_mp3_batch(tts_buffer)
                        if mixed:
                            tts_buffer = mixed
                    except Exception as e:
                        satellite_logger.warning("Erro ao mixar ambiente: %s", e)
                    for chunk in tts_buffer:
                        if chunk:
                            await manager.broadcast_state("speaking", device_id)
                            break
                    for chunk in tts_buffer:
                        await websocket.send_bytes(chunk)
                else:
                    sent_speaking = False
                    async for tts_chunk in process_audio_pipeline(phrase_bytes, device_id, room_id, db, is_webm=False, vosk_text=vosk_text):
                        if tts_chunk:
                            if not sent_speaking:
                                sent_speaking = True
                                await manager.broadcast_state("speaking", device_id)
                            total_bytes += len(tts_chunk)
                            await websocket.send_bytes(tts_chunk)

                # Edge-TTS gera ~24-32kbps (~3500-4000 bytes/s). Usar 4000 B/s evita
                # enviar tts_end cedo demais e cortar o final da frase no satélite.
                expected_duration = total_bytes / 4000.0
                elapsed = time.time() - t_start_tts
                
                # Se não gerou áudio (ignorou), não precisa de delay
                if total_bytes == 0:
                    delay = 0
                else:
                    # Margem reduzida para 500ms: o SoundDevicePlayer (padrão)
                    # processa o pipe imediatamente após fechar stdin em
                    # _stop_playback, sem buffer adicional como ffplay/mpv.
                    delay = expected_duration - elapsed + 0.5
                    
                satellite_logger.info(f"[TTS_END DELAY] bytes={total_bytes}, exp_dur={expected_duration:.2f}s, elapsed={elapsed:.2f}s, delay={delay:.2f}s")
                if delay > 0:
                    await asyncio.sleep(delay)
                        
            import json
            try:
                from starlette.websockets import WebSocketState
                if websocket.client_state == WebSocketState.CONNECTED:
                    satellite_logger.info("Enviando tts_end para o satelite...")
                    await websocket.send_text(json.dumps({"type": "tts_end"}))
            except Exception as send_err:
                satellite_logger.debug(f"WebSocket já fechado antes do tts_end ({device_id}): {send_err}")
            if device_id != "dashboard-virtual-mic":
                await manager.broadcast_state("idle", device_id)
        except Exception as e:
            satellite_logger.error(f"Erro ao processar frase do {device_id}: {e}")
            if device_id != "dashboard-virtual-mic":
                await manager.broadcast_state("error", device_id)
        finally:
            db.close()

    try:
        vosk_text_cache = ""
        while True:
            # Timeout no receive() para não travar para sempre em conexões
            # half-open (ex: satélite perdeu internet e não enviou close frame).
            # Se a conexão estiver realmente morta, o próprio socket levantará
            # uma exceção real (não TimeoutError) no próximo receive().
            # Durante silêncio normal (ninguém falando), o timeout apenas faz
            # o loop continuar ouvindo — sem desconectar o satélite.
            try:
                message = await asyncio.wait_for(
                    websocket.receive(),
                    timeout=WS_RECEIVE_TIMEOUT,
                )
            except asyncio.TimeoutError:
                continue
            
            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect(message.get("code", 1000))
            
            if "text" in message:
                import json
                try:
                    payload = json.loads(message["text"])
                    if "vosk_text" in payload:
                        vosk_text_cache = payload["vosk_text"]
                    elif payload.get("type") == "stop_recording" and device_id == "dashboard-virtual-mic":
                        if len(audio_buffer) > 0:
                            asyncio.create_task(handle_phrase(bytes(audio_buffer), vosk_text_cache))
                            audio_buffer.clear()
                            vosk_text_cache = ""
                except: pass
                continue

            if "bytes" in message:
                data = message["bytes"]
                
                # Repassa tudo para os dashboards (modo monitoramento)
                await manager.broadcast_to_dashboards(data)
                
                if device_id == "dashboard-virtual-mic":
                    audio_buffer.extend(data)
                else:
                    # O satélite já faz o VAD localmente. Quando termina de gravar a frase,
                    # ele envia o áudio completo de uma vez (arquivos grandes).
                    if len(data) > 8000:
                        asyncio.create_task(handle_phrase(data, vosk_text_cache))
                        vosk_text_cache = ""  # Limpa o cache para o próximo comando
                
    except WebSocketDisconnect:
        manager.disconnect_satellite(device_id)
    except Exception as e:
        satellite_logger.error(f"Erro no websocket do satélite: {e}")
        manager.disconnect_satellite(device_id)

@router.websocket("/dashboard")
async def websocket_dashboard_endpoint(websocket: WebSocket):
    await manager.connect_dashboard(websocket)
    try:
        while True:
            # Receive commands from dashboard (e.g. "START_STREAM:device_id")
            data = await websocket.receive_text()
            parts = data.split(":")
            command = parts[0]
            device_id = parts[1] if len(parts) > 1 else None
            
            if not device_id:
                continue

            if command == "START_STREAM":
                await manager.send_command_to_satellite(device_id, "START_STREAM")
            elif command == "STOP_STREAM":
                await manager.send_command_to_satellite(device_id, "STOP_STREAM")
            elif command == "IDENTIFY":
                await manager.send_command_to_satellite(device_id, "IDENTIFY")
            elif command == "OTA_UPDATE":
                await manager.send_command_to_satellite(device_id, "OTA_UPDATE")
            elif command == "SET_VOLUME" and len(parts) > 2:
                volume = int(parts[2])
                # Save to DB
                db = SessionLocal()
                try:
                    device = db.query(models.Device).filter(models.Device.device_id == device_id).first()
                    if device:
                        device.volume = volume
                        db.commit()
                finally:
                    db.close()
                await manager.send_command_to_satellite(device_id, "SET_VOLUME", {"value": volume})
            elif command == "SET_BRIGHTNESS" and len(parts) > 2:
                brightness = int(parts[2])
                # Save to DB
                db = SessionLocal()
                try:
                    device = db.query(models.Device).filter(models.Device.device_id == device_id).first()
                    if device:
                        device.brightness = brightness
                        db.commit()
                finally:
                    db.close()
                await manager.send_command_to_satellite(device_id, "SET_BRIGHTNESS", {"value": brightness})
            elif command == "SET_ALSA_CAPTURE" and len(parts) > 2:
                val = parts[2]
                await manager.send_command_to_satellite(device_id, "SET_ALSA_CAPTURE", {"value": val})
            elif command == "SET_ALSA_MASTER" and len(parts) > 2:
                val = parts[2]
                await manager.send_command_to_satellite(device_id, "SET_ALSA_MASTER", {"value": val})
            elif command == "SET_SOFTWARE_PREAMP" and len(parts) > 2:
                val = parts[2]
                await manager.send_command_to_satellite(device_id, "SET_SOFTWARE_PREAMP", {"value": val})
    except WebSocketDisconnect:
        manager.disconnect_dashboard(websocket)
    except Exception as e:
        manager.disconnect_dashboard(websocket)

# Endpoint to list connected satellites (REST)
rest_router = APIRouter(prefix="/api/satellite", tags=["Satellite Control"])

@rest_router.get("/connected")
def get_connected_satellites():
    return {"connected": list(manager.active_satellites.keys())}

@rest_router.get("/devices")
def get_all_devices(db: Session = Depends(get_db)):
    devices = db.query(models.Device).all()
    result = []
    active_ws = set(manager.active_satellites.keys())
    
    for d in devices:
        result.append({
            "device_id": d.device_id,
            "room_id": d.room_id,
            "hardware": d.hardware,
            "firmware_version": d.firmware_version,
            "capabilities": d.capabilities,
            "volume": d.volume,
            "brightness": d.brightness,
            "is_online": d.device_id in active_ws
        })
    return result
