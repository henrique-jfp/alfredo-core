# -*- coding: utf-8 -*-
"""
Testes unitários para:
1. FastSemanticRouter multi-cômodo e multi-ação (ex.: luz do quarto + ventilador da sala)
2. Resiliência de chaves Gemini (banimento em 401/ACCOUNT_STATE_INVALID + fallback no stream e síncrono)
3. Home Assistant: timeout diferenciado (10s POST / 5s GET), bloqueio de retry em toggle
   após ReadTimeout e execução paralela por cômodo.
"""
import asyncio
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestMultiRoomSmartHomeRouter(unittest.TestCase):
    def setUp(self):
        from core.brain.routers.smart_home import _parse_smart_home
        self.parse = _parse_smart_home

    def test_multiroom_voice_incident_phrase(self):
        """'alex desliga a luz do quarto do casal e o ventilador da sala' deve ser interceptado localmente."""
        cmds = self.parse("alex desliga a luz do quarto do casal e o ventilador da sala")
        self.assertIsNotNone(cmds)
        self.assertEqual(len(cmds), 2)
        self.assertEqual(cmds[0]["action"], "turn_off")
        self.assertEqual(cmds[0]["device_type"], "light")
        self.assertEqual(cmds[0]["target_room"], "ROOM_BEDROOM_MASTER")
        self.assertEqual(cmds[1]["action"], "turn_off")
        self.assertEqual(cmds[1]["device_type"], "fan")
        self.assertEqual(cmds[1]["target_room"], "ROOM_LIVING")

    def test_multiroom_three_devices_with_tv(self):
        """'desliga a luz da sala, a televisão da sala e o ventilador do quarto do casal' -> 3 ações."""
        cmds = self.parse("desliga a luz da sala, a televisão da sala e o ventilador do quarto do casal")
        self.assertIsNotNone(cmds)
        self.assertEqual(len(cmds), 3)
        self.assertEqual(
            [(c["device_type"], c["target_room"], c["action"]) for c in cmds],
            [
                ("light", "ROOM_LIVING", "turn_off"),
                ("tv", "ROOM_LIVING", "turn_off"),
                ("fan", "ROOM_BEDROOM_MASTER", "turn_off"),
            ],
        )

    def test_multiroom_backward_room_inheritance(self):
        """'desliga a luz e a tv da sala e o ventilador do quarto do casal' herda 'sala' para a luz."""
        cmds = self.parse("desliga a luz e a tv da sala e o ventilador do quarto do casal")
        self.assertIsNotNone(cmds)
        self.assertEqual(len(cmds), 3)
        self.assertEqual(
            [(c["device_type"], c["target_room"], c["action"]) for c in cmds],
            [
                ("light", "ROOM_LIVING", "turn_off"),
                ("tv", "ROOM_LIVING", "turn_off"),
                ("fan", "ROOM_BEDROOM_MASTER", "turn_off"),
            ],
        )

    def test_mixed_actions_and_sexto_speed(self):
        """'alexa desliga a luz do quarto do casal e coloca o ventilador no sexto' -> light off + fan 6 on."""
        cmds = self.parse("alexa desliga a luz do quarto do casal e coloca o ventilador no sexto")
        self.assertIsNotNone(cmds)
        self.assertEqual(len(cmds), 2)
        self.assertEqual(cmds[0]["device_type"], "light")
        self.assertEqual(cmds[0]["action"], "turn_off")
        self.assertEqual(cmds[0]["target_room"], "ROOM_BEDROOM_MASTER")
        self.assertEqual(cmds[1]["device_type"], "fan")
        self.assertEqual(cmds[1]["action"], "turn_on")
        self.assertEqual(cmds[1]["device_name"], "ventilador 6")
        self.assertEqual(cmds[1]["target_room"], "ROOM_BEDROOM_MASTER")

    def test_non_smart_home_clause_falls_back_to_llm(self):
        """Cláusula não-smart-home (timer ou erro de digitação 'vendedor') deve retornar None para o LLM."""
        self.assertIsNone(self.parse("desliga a luz da sala e cria um timer de 5 minutos"))
        self.assertIsNone(self.parse("Desliga a luz do quarto do casal e o vendedor da sala"))


class TestGeminiKeyResilience(unittest.TestCase):
    def test_mark_gemini_invalid_skips_dead_key_forever_until_reload(self):
        from core.services import key_manager as km

        with patch.dict(os.environ, {"GEMINI_API_KEYS": "KEY_A_12345678,KEY_B_12345678,KEY_C_12345678"}, clear=False):
            km.reload_keys()
            km.mark_gemini_invalid("KEY_B_12345678", "401 ACCOUNT_STATE_INVALID")
            picked = [km.next_gemini_key()[0] for _ in range(6)]
            self.assertNotIn("KEY_B_12345678", picked)
            self.assertIn("KEY_A_12345678", picked)
            self.assertIn("KEY_C_12345678", picked)
            st = km.get_simple_status()
            self.assertEqual(st["gemini_disabled_keys"], 1)
            self.assertEqual(st["gemini_active_keys"], 2)

    def test_stream_retries_next_key_on_401_without_silence(self):
        """Se a 1ª chave retornar 401 ACCOUNT_STATE_INVALID em send_message_async, troca e responde com a 2ª chave."""
        from core.services import key_manager as km
        from core.brain.router import AgentRouter

        class _FakeChunk:
            def __init__(self, txt):
                self.text = txt
                self.parts = []

        async def _ok_stream():
            yield _FakeChunk("Tudo certo por aqui.")

        call_keys = []

        class _FakeChat:
            def __init__(self, key):
                self._key = key

            async def send_message_async(self, text, stream=True):
                call_keys.append(self._key)
                if self._key == "DEAD_KEY_00001":
                    raise RuntimeError("401 The bound service account is deleted or disabled. ACCOUNT_STATE_INVALID")
                return _ok_stream()

        configured = {"key": None}

        def fake_configure(k):
            configured["key"] = k

        def fake_model(*args, **kwargs):
            m = MagicMock()
            m.start_chat.return_value = _FakeChat(configured["key"])
            return m

        with patch.dict(os.environ, {"GEMINI_API_KEYS": "DEAD_KEY_00001,GOOD_KEY_00002"}, clear=False):
            km.reload_keys()
            km._gemini_idx = 0

            router = AgentRouter()
            with patch.object(router.semantic_router, "match", return_value=None), \
                 patch.object(router, "_is_simple_query", return_value=False), \
                 patch("core.brain.router.configure_genai", side_effect=fake_configure), \
                 patch("core.brain.router.genai.GenerativeModel", side_effect=fake_model):
                async def _collect():
                    out = []
                    async for piece in router.process_stream_async("qualquer pergunta complexa", {}):
                        out.append(piece)
                    return "".join(out)

                result = asyncio.run(_collect())

            self.assertEqual(call_keys, ["DEAD_KEY_00001", "GOOD_KEY_00002"])
            self.assertIn("Tudo certo", result)
            # DEAD_KEY_00001 deve estar banida permanentemente
            self.assertEqual(km.next_gemini_key()[0], "GOOD_KEY_00002")


class TestHomeAssistantToggleSafetyAndParallelism(unittest.TestCase):
    def test_timeout_differentiation_post_vs_get(self):
        from core.services.home_assistant import HomeAssistantManager

        ha = HomeAssistantManager(base_url="http://127.0.0.1:8123", token="tok")
        fake_resp = MagicMock(text="{}")
        fake_resp.json.return_value = {}
        fake_resp.raise_for_status.return_value = None

        with patch("core.services.home_assistant.requests.request", return_value=fake_resp) as mock_req:
            ha.activate_scene("scene.luz_casal")
            self.assertEqual(mock_req.call_args.kwargs["timeout"], 10)

            ha.get_state("media_player.tv")
            self.assertEqual(mock_req.call_args.kwargs["timeout"], 5)

    def test_toggle_scene_never_retries_on_read_timeout(self):
        import requests
        from core.brain.skills.smart_home_skill import _execute_ha_calls

        fake_ha = MagicMock()
        fake_ha.activate_scene.side_effect = requests.ReadTimeout("Read timed out. (read timeout=10)")

        with patch("core.services.home_assistant.HomeAssistantManager", return_value=fake_ha):
            ok_count, fail_count = _execute_ha_calls([
                {
                    "entity_id": "scene.luz_casal",
                    "action": "activate_scene",
                    "room_id": "ROOM_BEDROOM_MASTER",
                    "device_type": "light",
                }
            ])

        # Apenas 1 tentativa! Nunca reenvia toggle após ReadTimeout
        self.assertEqual(fake_ha.activate_scene.call_count, 1)
        self.assertEqual((ok_count, fail_count), (1, 0))

    def test_idempotent_scene_retries_on_read_timeout(self):
        import requests
        from core.brain.skills.smart_home_skill import _execute_ha_calls

        fake_ha = MagicMock()
        fake_ha.activate_scene.side_effect = [
            requests.ReadTimeout("Read timed out"),
            {},
        ]

        with patch("core.services.home_assistant.HomeAssistantManager", return_value=fake_ha), \
             patch("core.brain.skills.smart_home_skill.time.sleep"):
            ok_count, fail_count = _execute_ha_calls([
                {
                    "entity_id": "scene.desligar_ventilador_sala",
                    "action": "activate_scene",
                    "room_id": "ROOM_LIVING",
                    "device_type": "fan",
                }
            ])

        self.assertEqual(fake_ha.activate_scene.call_count, 2)
        self.assertEqual((ok_count, fail_count), (1, 0))

    def test_different_rooms_run_in_parallel(self):
        from core.brain.skills.smart_home_skill import _execute_ha_calls

        fake_ha = MagicMock()

        def slow_scene(_eid):
            time.sleep(0.25)

        fake_ha.activate_scene.side_effect = slow_scene

        with patch("core.services.home_assistant.HomeAssistantManager", return_value=fake_ha):
            t0 = time.monotonic()
            ok_count, fail_count = _execute_ha_calls([
                {"entity_id": "scene.luz_casal", "action": "activate_scene", "room_id": "ROOM_BEDROOM_MASTER"},
                {"entity_id": "scene.desligar_ventilador_sala", "action": "activate_scene", "room_id": "ROOM_LIVING"},
            ])
            elapsed = time.monotonic() - t0

        self.assertEqual((ok_count, fail_count), (2, 0))
        # Em paralelo, 2 chamadas de 0.25s terminam bem abaixo de 0.45s (sequencial seria >= 0.50s)
        self.assertLess(elapsed, 0.45, f"Esperado execução paralela (<0.45s), levou {elapsed:.3f}s")


if __name__ == "__main__":
    unittest.main()
