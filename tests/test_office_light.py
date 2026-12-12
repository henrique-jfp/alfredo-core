"""
Testes unitários para todos os comandos da luz do escritório:
- Ligar / desligar / alternar
- Temperatura de cor (quente / neutra / fria / Kelvin)
- Paleta expandida de cores RGB
- Porcentagem de força / brilho (0-100%, por extenso, qualitativos)
- Combinação de porcentagem de força + quente/fria/qualquer cor
- Proteção contra falsos positivos (clima, TV, ventilador)
- Execução via SmartHomeSkill e HomeAssistantManager
"""
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

if "requests" not in sys.modules:
    try:
        import requests  # noqa: F401
    except ModuleNotFoundError:
        _req_stub = types.ModuleType("requests")
        _req_stub.Timeout = TimeoutError
        _req_stub.RequestException = Exception
        _req_stub.request = MagicMock()
        _req_stub.get = MagicMock()
        sys.modules["requests"] = _req_stub

from core.brain.routers.smart_home import _parse_smart_home, _pct_to_brightness
from core.brain.skills.smart_home_skill import _pick_best_device, _execute_ha_calls
from core.services.home_assistant import HomeAssistantManager


class TestOfficeLightParser(unittest.TestCase):
    def test_basic_on_off(self):
        cmds = _parse_smart_home("liga a luz do escritório")
        self.assertEqual(len(cmds), 1)
        self.assertEqual(cmds[0]["action"], "turn_on")
        self.assertEqual(cmds[0]["target_room"], "ROOM_OFFICE")
        self.assertEqual(cmds[0]["device_type"], "light")

        cmds = _parse_smart_home("apaga a luz do escritório")
        self.assertEqual(len(cmds), 1)
        self.assertEqual(cmds[0]["action"], "turn_off")
        self.assertEqual(cmds[0]["target_room"], "ROOM_OFFICE")

    def test_color_temp_quente_neutra_fria(self):
        for phrase, expected_k in [
            ("luz do escritório quente", 2700),
            ("coloca a luz do escritório branco quente", 2700),
            ("deixa a luz neutra no escritório", 4000),
            ("muda a luz do escritório para fria", 6500),
            ("luz branca fria", 6500),
            ("luz do escritório 3500k", 3500),
        ]:
            cmds = _parse_smart_home(phrase)
            self.assertIsNotNone(cmds, f"Falhou para: {phrase}")
            self.assertEqual(cmds[0]["action"], "set_color_temp", f"Falhou para: {phrase}")
            self.assertEqual(cmds[0]["target_room"], "ROOM_OFFICE")
            self.assertEqual(cmds[0]["color_temp"], expected_k, f"Falhou para: {phrase}")

    def test_color_temp_with_brightness_pct(self):
        cmds = _parse_smart_home("deixa a luz do escritório quente em 40%")
        self.assertIsNotNone(cmds)
        self.assertEqual(cmds[0]["action"], "set_color_temp")
        self.assertEqual(cmds[0]["color_temp"], 2700)
        self.assertEqual(cmds[0]["brightness"], _pct_to_brightness(40))

        cmds = _parse_smart_home("luz fria 80 por cento no escritório")
        self.assertIsNotNone(cmds)
        self.assertEqual(cmds[0]["action"], "set_color_temp")
        self.assertEqual(cmds[0]["color_temp"], 6500)
        self.assertEqual(cmds[0]["brightness"], _pct_to_brightness(80))

        cmds = _parse_smart_home("escritório quente no mínimo")
        self.assertIsNotNone(cmds)
        self.assertEqual(cmds[0]["action"], "set_color_temp")
        self.assertEqual(cmds[0]["color_temp"], 2700)
        self.assertEqual(cmds[0]["brightness"], _pct_to_brightness(10))

    def test_rgb_colors_and_brightness(self):
        for phrase, expected_rgb, expected_pct in [
            ("luz azul no escritório", [0, 0, 255], None),
            ("coloca a luz do escritório vermelha em 30%", [255, 0, 0], 30),
            ("cor roxa 60%", [140, 0, 255], 60),
            ("escritório turquesa 25%", [0, 210, 200], 25),
            ("deixa a luz lilás cinquenta por cento", [190, 110, 255], 50),
            ("luz azul claro 75%", [100, 180, 255], 75),
            ("luz verde água 100%", [0, 255, 170], 100),
            ("coloca âmbar 20%", [255, 140, 20], 20),
        ]:
            cmds = _parse_smart_home(phrase)
            self.assertIsNotNone(cmds, f"Falhou para: {phrase}")
            self.assertEqual(cmds[0]["action"], "set_color", f"Falhou para: {phrase}")
            self.assertEqual(cmds[0]["target_room"], "ROOM_OFFICE")
            self.assertEqual(cmds[0]["color"], expected_rgb, f"Falhou para: {phrase}")
            if expected_pct is None:
                self.assertNotIn("brightness", cmds[0])
            else:
                self.assertEqual(cmds[0]["brightness"], _pct_to_brightness(expected_pct), f"Falhou para: {phrase}")

    def test_brightness_only(self):
        for phrase, expected_pct in [
            ("luz do escritório 50%", 50),
            ("diminui a luz do escritório para 20%", 20),
            ("aumenta o brilho do escritório para 90%", 90),
            ("força 35% na luz do escritório", 35),
            ("brilho 70%", 70),
            ("deixa a luz do escritório fraca", 20),
            ("luz do escritório no máximo", 100),
            ("luz do escritório 0%", 0),
        ]:
            cmds = _parse_smart_home(phrase)
            self.assertIsNotNone(cmds, f"Falhou para: {phrase}")
            self.assertEqual(cmds[0]["action"], "set_brightness", f"Falhou para: {phrase}")
            self.assertEqual(cmds[0]["target_room"], "ROOM_OFFICE")
            self.assertEqual(cmds[0]["brightness"], _pct_to_brightness(expected_pct), f"Falhou para: {phrase}")

    def test_no_false_positives(self):
        for phrase in [
            "hoje está frio",
            "está muito quente hoje",
            "aumenta o volume da tv",
            "diminui o volume da tv da sala",
        ]:
            self.assertIsNone(_parse_smart_home(phrase), f"Falso positivo para: {phrase}")

        # Ventilador continua funcionando normalmente
        cmds = _parse_smart_home("ventilador da sala velocidade alta")
        self.assertIsNotNone(cmds)
        self.assertEqual(cmds[0]["device_type"], "fan")
        self.assertEqual(cmds[0]["device_name"], "ventilador 5")


class TestOfficeLightExecution(unittest.TestCase):
    def test_pick_best_device_prefers_light_entity_for_advanced_actions(self):
        scene = SimpleNamespace(entity_id="scene.luz_escritorio", friendly_name="Luz Escritório")
        light = SimpleNamespace(entity_id="light.escritorio_luz_escritorio", friendly_name="Luz do Escritório")
        for action in ("set_color", "set_color_temp", "set_brightness"):
            picked = _pick_best_device([scene, light], action, None, "light")
            self.assertEqual([d.entity_id for d in picked], ["light.escritorio_luz_escritorio"])

    @patch("core.services.home_assistant.HomeAssistantManager")
    def test_execute_ha_calls_color_and_temp_with_brightness(self, mock_ha_cls):
        ha = MagicMock()
        mock_ha_cls.return_value = ha

        ok, fail = _execute_ha_calls([
            {
                "entity_id": "light.escritorio_luz_escritorio",
                "action": "set_color_temp",
                "kwargs": {"color_temp": 2700, "brightness": 102},
            },
            {
                "entity_id": "light.escritorio_luz_escritorio",
                "action": "set_color",
                "kwargs": {"color": [0, 0, 255], "brightness": 77},
            },
            {
                "entity_id": "light.escritorio_luz_escritorio",
                "action": "set_brightness",
                "kwargs": {"brightness": 128},
            },
        ])
        self.assertEqual((ok, fail), (3, 0))
        ha.set_color_temp.assert_called_once_with(
            "light.escritorio_luz_escritorio", kelvin=2700, brightness=102
        )
        ha.set_color.assert_called_once_with(
            "light.escritorio_luz_escritorio", rgb_color=[0, 0, 255], brightness=77
        )
        ha.set_brightness.assert_called_once_with("light.escritorio_luz_escritorio", 128)

    def test_ha_manager_payloads(self):
        ha = HomeAssistantManager(base_url="http://ha.local:8123", token="tok")
        ha._call_service = MagicMock()

        ha.set_color("light.escritorio_luz_escritorio", [255, 0, 0], brightness=100)
        ha._call_service.assert_called_with(
            "light", "turn_on", "light.escritorio_luz_escritorio", rgb_color=[255, 0, 0], brightness=100
        )

        ha.set_color_temp("light.escritorio_luz_escritorio", 2700, brightness=64)
        ha._call_service.assert_called_with(
            "light", "turn_on", "light.escritorio_luz_escritorio", color_temp_kelvin=2700, brightness=64
        )

        ha.set_brightness("light.escritorio_luz_escritorio", 0)
        ha._call_service.assert_called_with("light", "turn_off", "light.escritorio_luz_escritorio")


if __name__ == "__main__":
    unittest.main()
