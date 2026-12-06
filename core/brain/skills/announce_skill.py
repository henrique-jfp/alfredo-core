"""
AnnounceSkill — Intercomunicador / Anúncio de voz nos satélites.

Permite enviar recados falados do WhatsApp para o satélite da sala (ou de um
cômodo para outro / casa toda), por exemplo:
  - "Avisa na sala que estou chegando em 10 minutos"
  - "Fala na sala que o jantar está pronto"
  - "Anuncia na casa toda que vamos sair em 5 minutos"
"""
import os
import uuid
import asyncio
import logging
from typing import Dict, Any, List

from core.brain.skills.base import Skill
from core.brain.memory import models
from core.brain.skills.smart_home_skill import _resolve_room_id

logger = logging.getLogger("alfredo.skills.announce")


def _synthesize_sync(text: str, voice: str, output_path: str) -> None:
    """Executa síntese TTS em WAV de forma síncrona (rodando dentro de worker thread)."""
    from core.voice.tts.engine import get_tts_engine

    tts_engine = get_tts_engine()
    tts_engine.reload_voice(voice)

    async def _run():
        await tts_engine.synthesize_wav(text, output_path)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        fut = asyncio.run_coroutine_threadsafe(_run(), loop)
        fut.result(timeout=20)
    else:
        asyncio.run(_run())


class AnnounceSkill(Skill):
    @property
    def name(self) -> str:
        return "AnnounceSkill"

    def can_handle(self, intent: str, text: str) -> bool:
        return intent == "ANNOUNCE"

    def execute(self, text: str, context: Dict[str, Any]) -> str:
        return "Use a ferramenta announce_message informando o recado e o cômodo."

    def execute_tool(self, kwargs: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        db = context.get("db")
        ws_tasks = context.get("ws_tasks")
        message = (kwargs.get("message") or "").strip()
        target_room = (kwargs.get("target_room") or "").strip()

        if not message:
            return {
                "status": "error",
                "direct_response": "Qual recado você gostaria que eu anunciasse?",
            }

        from core.api.satellite import manager

        active_physical = [
            sid for sid in manager.active_satellites.keys()
            if sid != "dashboard-virtual-mic"
        ]
        if not active_physical:
            return {
                "status": "offline",
                "direct_response": "Nenhum satélite físico está conectado agora para reproduzir o aviso.",
            }

        target_devices: List[str] = []
        target_label = "a casa"

        is_all = (
            not target_room
            or target_room.lower() in {"all", "todos", "todas", "casa", "casa toda", "casa inteira"}
        )

        if is_all or not db:
            target_devices = active_physical
            target_label = "todos os cômodos conectados" if len(active_physical) > 1 else "a sala"
        else:
            resolved_room_id = _resolve_room_id(db, target_room, context.get("room_id"))
            if resolved_room_id:
                room_devs = (
                    db.query(models.Device)
                    .filter(models.Device.room_id == resolved_room_id)
                    .all()
                )
                target_devices = [d.device_id for d in room_devs if d.device_id in manager.active_satellites]
                room_row = db.query(models.Room).filter(models.Room.room_id == resolved_room_id).first()
                target_label = room_row.name if room_row else target_room

            # Fallback para o satélite principal da sala se o cômodo específico não tiver satélite físico ainda
            if not target_devices:
                if "server-satellite-sala" in active_physical:
                    target_devices = ["server-satellite-sala"]
                else:
                    target_devices = [active_physical[0]]

        user_name = context.get("user_name")
        if user_name:
            spoken_text = f"Atenção! Recado de {user_name}: {message}"
        else:
            spoken_text = f"Atenção! {message}"

        voice = "pt-BR-FranciscaNeural"
        if db:
            try:
                voice_setting = db.query(models.Setting).filter(
                    models.Setting.key == "assistant_voice"
                ).first()
                if voice_setting and voice_setting.value and voice_setting.value.strip():
                    voice = voice_setting.value.strip()
            except Exception:
                pass

        temp_dir = os.path.join(os.getcwd(), "tmp")
        os.makedirs(temp_dir, exist_ok=True)
        filename = f"announce_{uuid.uuid4().hex}.wav"
        output_path = os.path.join(temp_dir, filename)

        try:
            _synthesize_sync(spoken_text, voice, output_path)
        except Exception as e:
            logger.error(f"Erro ao sintetizar anúncio '{message}': {e}")
            return {
                "status": "error",
                "direct_response": "Não consegui gerar o áudio do aviso agora.",
            }

        if ws_tasks is not None:
            audio_url = f"http://127.0.0.1:10001/api/audio/{filename}"
            for dev_id in target_devices:
                ws_tasks.append({
                    "device_id": dev_id,
                    "payload": {
                        "type": "play_audio",
                        "url": audio_url,
                    },
                })

        logger.info(f"Anúncio enfileirado para {target_devices}: {spoken_text!r}")
        return {
            "status": "success",
            "targets": target_devices,
            "direct_response": f"Pronto! Enviei o aviso para {target_label}: \"{message}\".",
        }
