"""Testes de regressão para TV da sala (Samsung + Home Assistant fallback)
e TV do quarto (Hub IR/RF via cenas do Home Assistant)."""
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.brain.memory import models
from core.brain.memory.database import Base
from core.brain.semantic_router import FastSemanticRouter
from core.brain.skills.smart_home_skill import SmartHomeSkill
from core.brain.skills.tv_skill import TVSkill
from core.services.samsung_tv import SamsungTVManager, clear_smartthings_cache


def _make_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add_all([
        models.Room(room_id="ROOM_LIVING", name="Sala"),
        models.Room(room_id="ROOM_BEDROOM_MASTER", name="Quarto Casal"),
        models.Room(room_id="ROOM_OFFICE", name="Escritório"),
    ])
    db.add_all([
        models.SmartDevice(
            entity_id="scene.luz_sala",
            friendly_name="Luz da Sala",
            device_type="light",
            room_id="ROOM_LIVING",
            is_active=True,
        ),
        models.SmartDevice(
            entity_id="scene.ventilador_3_sala",
            friendly_name="Ventilador 3 Sala",
            device_type="fan",
            room_id="ROOM_LIVING",
            is_active=True,
        ),
        models.SmartDevice(
            entity_id="scene.luz_casal",
            friendly_name="Luz Quarto Casal",
            device_type="light",
            room_id="ROOM_BEDROOM_MASTER",
            is_active=True,
        ),
        models.SmartDevice(
            entity_id="scene.ventilador_3_casal",
            friendly_name="Ventilador 3 Casal",
            device_type="fan",
            room_id="ROOM_BEDROOM_MASTER",
            is_active=True,
        ),
        models.SmartDevice(
            entity_id="scene.ligar_desligar_tv_quarto_casal",
            friendly_name="TV Casal",
            device_type="tv",
            room_id="ROOM_BEDROOM_MASTER",
            is_active=True,
        ),
    ])
    db.commit()
    return db


class TestSamsungTVHomeAssistantFallback(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clear_smartthings_cache()

    @patch("core.services.samsung_tv.requests.get")
    @patch("core.services.home_assistant.HomeAssistantManager")
    async def test_never_auto_selects_google_cast_entity(self, mock_ha_cls, mock_get):
        """Nunca deve auto-descobrir media_player.50_crystal_uhd (Google Cast),
        pois turn_on nele abre o app Home Assistant Cast na TV."""
        mock_get.return_value = MagicMock(status_code=401)
        ha_inst = MagicMock()
        ha_inst.is_configured.return_value = True
        ha_inst.list_states.return_value = [
            {"entity_id": "media_player.50_crystal_uhd", "state": "off", "attributes": {"friendly_name": '50" Crystal UHD'}}
        ]
        mock_ha_cls.return_value = ha_inst

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HOME_ASSISTANT_TV_ENTITY", None)
            tv = SamsungTVManager(
                ip="192.168.0.2",
                mac="cc:20:ac:a0:74:b2",
                smartthings_pat="expired-pat",
                smartthings_device_id="dev-123",
            )
            with patch.object(tv, "_run_local_command", side_effect=[{"device": {"PowerState": "standby"}}, True]) as mock_local:
                ok = await tv.power_on()
            self.assertTrue(ok)
            ha_inst.turn_on.assert_not_called()
            # Deve usar KEY_POWER local via WebSocket 8002 quando PowerState == 'standby'
            self.assertEqual(mock_local.call_args_list[1][0][1], "KEY_POWER")

    @patch("core.services.samsung_tv.requests.get")
    @patch("core.services.home_assistant.HomeAssistantManager")
    async def test_power_on_uses_explicit_ha_entity_when_configured(self, mock_ha_cls, mock_get):
        mock_get.return_value = MagicMock(status_code=401)
        ha_inst = MagicMock()
        ha_inst.is_configured.return_value = True
        mock_ha_cls.return_value = ha_inst

        with patch.dict(os.environ, {"HOME_ASSISTANT_TV_ENTITY": "media_player.samsung_tv_sala"}):
            tv = SamsungTVManager(
                ip="192.168.0.2",
                mac="cc:20:ac:a0:74:b2",
                smartthings_pat="expired-pat",
                smartthings_device_id="dev-123",
            )
            with patch.object(tv, "_run_local_command", return_value={"device": {"PowerState": "on"}}):
                ok = await tv.power_on()
        self.assertTrue(ok)
        ha_inst.turn_on.assert_called_once_with("media_player.samsung_tv_sala")

    @patch("core.services.samsung_tv.send_magic_packet")
    @patch("core.services.samsung_tv.asyncio.sleep")
    @patch("core.services.home_assistant.HomeAssistantManager")
    async def test_power_on_sends_wol_and_skips_mute_when_tv_off(self, mock_ha_cls, mock_sleep, mock_wol):
        """Se HA turn_on deixar a TV em standby, power_on reforça com WOL direto;
        e auto-mute (allow_toggle_fallback=False) deve sair em 5ms se HA disser state=off."""
        mock_sleep.return_value = None
        ha_inst = MagicMock()
        ha_inst.is_configured.return_value = True
        ha_inst.get_state.return_value = {"state": "off"}
        mock_ha_cls.return_value = ha_inst

        with patch.dict(os.environ, {"HOME_ASSISTANT_TV_ENTITY": "media_player.samsung_tv_sala"}):
            tv = SamsungTVManager(
                ip="192.168.0.2",
                mac="cc:20:ac:a0:74:b2",
            )
            # 1) Auto-mute com TV desligada não chama media_player_mute (evita timeout de 5s)
            muted = await tv.set_mute(True, allow_toggle_fallback=False)
            self.assertFalse(muted)
            ha_inst.media_player_mute.assert_not_called()

            # 2) power_on com HA turn_on em standby dispara WOL e retorna True quando acorda
            with patch.object(
                tv,
                "_run_local_command",
                side_effect=[
                    {"device": {"PowerState": "standby"}},
                    {"device": {"PowerState": "standby"}},
                    {"device": {"PowerState": "on"}},
                ],
            ):
                ok = await tv.power_on()
            self.assertTrue(ok)
            self.assertGreaterEqual(mock_wol.call_count, 2)

    @patch("core.services.samsung_tv.requests.get")
    async def test_power_off_skips_toggle_when_already_standby(self, mock_get):
        mock_get.return_value = MagicMock(status_code=401)
        tv = SamsungTVManager(
            ip="192.168.0.2",
            smartthings_pat="expired-pat",
            smartthings_device_id="dev-123",
        )
        with patch.object(tv, "_run_local_command", return_value={"device": {"PowerState": "standby"}}) as mock_local:
            ok = await tv.power_off()
        self.assertTrue(ok)
        # Apenas 1 chamada (rest_device_info); não deve enviar KEY_POWER
        self.assertEqual(mock_local.call_count, 1)

    @patch("core.services.home_assistant.HomeAssistantManager")
    async def test_get_status_overrides_powerstate_when_explicit_ha_says_off(self, mock_ha_cls):
        ha_inst = MagicMock()
        ha_inst.is_configured.return_value = True
        ha_inst.get_state.return_value = {"entity_id": "media_player.samsung_tv_sala", "state": "off"}
        mock_ha_cls.return_value = ha_inst

        tv = SamsungTVManager(ip="192.168.0.2", ha_entity_id="media_player.samsung_tv_sala")
        with patch.object(tv, "_run_local_command", return_value={"device": {"PowerState": "on"}}):
            status = await tv.get_status()
        self.assertEqual(status["ha_state"], "off")
        self.assertEqual(status["device"]["PowerState"], "off")


class TestTVAndBedroomRouting(unittest.TestCase):
    def setUp(self):
        self.db = _make_memory_db()
        self.router = FastSemanticRouter()

    def tearDown(self):
        self.db.close()

    def test_tv_skill_never_skips_power_on_on_false_powerstate_on(self):
        self.db.add(models.TVConfig(
            room_id="ROOM_LIVING",
            ip_address="192.168.0.2",
            mac_address="cc:20:ac:a0:74:b2",
        ))
        self.db.commit()

        with patch("core.brain.skills.tv_skill.SamsungTVManager") as mock_tv_cls:
            inst = MagicMock()

            async def fake_status():
                return {"device": {"PowerState": "on"}}

            async def fake_power_on():
                return True

            inst.get_status.side_effect = fake_status
            inst.power_on.side_effect = fake_power_on
            mock_tv_cls.return_value = inst

            res = TVSkill().execute_tool(
                {"actions": [{"action": "power_on"}]},
                {"db": self.db, "room_id": "ROOM_LIVING"},
            )
            self.assertEqual(res, "Ok!")
            inst.power_on.assert_called_once()

    def test_tv_skill_reports_warning_when_power_on_fails(self):
        self.db.add(models.TVConfig(room_id="ROOM_LIVING", ip_address="192.168.0.2"))
        self.db.commit()

        with patch("core.brain.skills.tv_skill.SamsungTVManager") as mock_tv_cls:
            inst = MagicMock()
            inst._LOCAL_FAIL = object()

            async def fake_status():
                return {"status": "offline"}

            async def fake_power_on():
                return False

            inst.get_status.side_effect = fake_status
            inst.power_on.side_effect = fake_power_on
            mock_tv_cls.return_value = inst

            res = TVSkill().execute_tool(
                {"actions": [{"action": "power_on"}]},
                {"db": self.db, "room_id": "ROOM_LIVING"},
            )
            self.assertIn("Não consegui ligar a TV", res)

    def test_tv_skill_prioritizes_room_living_over_legacy_room_sala(self):
        self.db.add_all([
            models.TVConfig(room_id="ROOM_SALA", ip_address="192.168.0.99", smartthings_pat="old-pat"),
            models.TVConfig(room_id="ROOM_LIVING", ip_address="192.168.0.2", smartthings_pat="new-pat"),
        ])
        self.db.commit()

        with patch("core.brain.skills.tv_skill.SamsungTVManager") as mock_tv_cls:
            inst = MagicMock()

            async def fake_status():
                return {"status": "offline"}

            async def fake_power_on():
                return True

            inst.get_status.side_effect = fake_status
            inst.power_on.side_effect = fake_power_on
            mock_tv_cls.return_value = inst

            TVSkill().execute_tool(
                {"actions": [{"action": "power_on", "target_room": "sala"}]},
                {"db": self.db, "room_id": "ROOM_BEDROOM_MASTER"},
            )
            self.assertEqual(mock_tv_cls.call_args.kwargs["ip"], "192.168.0.2")
            self.assertEqual(mock_tv_cls.call_args.kwargs["smartthings_pat"], "new-pat")

    @patch("core.brain.skills.smart_home_skill._execute_ha_calls", return_value=(1, 0))
    def test_bedroom_tv_without_room_name_delegates_to_ir_scene(self, mock_ha_exec):
        """Estando em ROOM_BEDROOM_MASTER (ex: WhatsApp do Henrique), 'liga a televisão'
        deve acionar a cena IR do quarto e NÃO cair na TV Samsung da sala."""
        self.db.add(models.TVConfig(room_id="ROOM_LIVING", ip_address="192.168.0.2"))
        self.db.commit()

        match = self.router.match("liga a televisão")
        self.assertIsNotNone(match)
        tool_name, tool_args, _ = match
        self.assertEqual(tool_name, "manage_tv")

        res = TVSkill().execute_tool(
            tool_args,
            {"db": self.db, "room_id": "ROOM_BEDROOM_MASTER", "source": "whatsapp"},
        )
        self.assertEqual(res, "Ok.")
        mock_ha_exec.assert_called_once()
        jobs = mock_ha_exec.call_args[0][0]
        self.assertEqual(jobs[0]["entity_id"], "scene.ligar_desligar_tv_quarto_casal")

    @patch("core.brain.skills.smart_home_skill._execute_ha_calls", return_value=(3, 0))
    def test_compound_bedroom_command_includes_ir_tv(self, mock_ha_exec):
        """'liga a luz, ventilador no 3 e liga a televisão' em ROOM_BEDROOM_MASTER
        deve incluir a TV do quarto no lote."""
        match = self.router.match("liga a luz ventilador no 3 e liga a televisão")
        self.assertIsNotNone(match)
        tool_name, tool_args, _ = match
        self.assertEqual(tool_name, "manage_smart_device")

        res = SmartHomeSkill().execute_tool(
            tool_args,
            {"db": self.db, "room_id": "ROOM_BEDROOM_MASTER", "source": "whatsapp"},
        )
        self.assertEqual(res["status"], "success")
        jobs = mock_ha_exec.call_args[0][0]
        entities = {j["entity_id"] for j in jobs}
        self.assertIn("scene.luz_casal", entities)
        self.assertIn("scene.ventilador_3_casal", entities)
        self.assertIn("scene.ligar_desligar_tv_quarto_casal", entities)

    @patch("core.brain.skills.smart_home_skill._execute_ha_calls", return_value=(1, 0))
    @patch("core.brain.skills.tv_skill.TVSkill.execute_tool", return_value="Ok!")
    def test_compound_living_room_command_delegates_samsung_tv(self, mock_tv_exec, mock_ha_exec):
        """'desliga a luz da sala e a televisão' deve desligar a luz via HA e delegar a TV à TVSkill."""
        match = self.router.match("desliga a luz da sala e a televisão")
        self.assertIsNotNone(match)
        tool_name, tool_args, _ = match
        self.assertEqual(tool_name, "manage_smart_device")

        res = SmartHomeSkill().execute_tool(
            tool_args,
            {"db": self.db, "room_id": "ROOM_LIVING", "source": "whatsapp"},
        )
        self.assertEqual(res["status"], "success")
        mock_ha_exec.assert_called_once()
        mock_tv_exec.assert_called_once()
        tv_args = mock_tv_exec.call_args[0][0]
        self.assertEqual(tv_args["actions"][0]["action"], "power_off")
        self.assertEqual(tv_args["target_room"], "ROOM_LIVING")

    @patch("core.brain.skills.smart_home_skill._execute_ha_calls", return_value=(2, 0))
    @patch("core.brain.skills.tv_skill.TVSkill.execute_tool", return_value="Ok!")
    def test_full_compound_living_room_light_fan_tv_and_netflix(self, mock_tv_exec, mock_ha_exec):
        """'Liga a luz da sala, ventilador no 3, liga a televisão da sala e abre o netflix'
        deve ligar luz + ventilador 3 da sala no HA e delegar power_on + open_app(netflix) à TVSkill."""
        phrase = "Liga a luz da sala, ventilador no 3, liga a televisão da sala e abre o netflix"
        match = self.router.match(phrase)
        self.assertIsNotNone(match)
        tool_name, tool_args, _ = match
        self.assertEqual(tool_name, "manage_smart_device")

        res = SmartHomeSkill().execute_tool(
            tool_args,
            {"db": self.db, "room_id": "ROOM_BEDROOM_MASTER", "source": "whatsapp"},
        )
        self.assertEqual(res["status"], "success")
        jobs = mock_ha_exec.call_args[0][0]
        entities = {j["entity_id"] for j in jobs}
        self.assertIn("scene.luz_sala", entities)
        self.assertIn("scene.ventilador_3_sala", entities)

        mock_tv_exec.assert_called_once()
        tv_args = mock_tv_exec.call_args[0][0]
        self.assertEqual(tv_args["target_room"], "ROOM_LIVING")
        self.assertEqual(
            tv_args["actions"],
            [
                {"action": "power_on", "target_room": "ROOM_LIVING"},
                {"action": "open_app", "app_name": "netflix"},
            ],
        )

    @patch("core.brain.skills.tv_skill.time.sleep")
    def test_whatsapp_open_netflix_without_room_uses_living_room_samsung_tv(self, _mock_sleep):
        """No WhatsApp do Henrique (ROOM_BEDROOM_MASTER), 'abrir netflix' deve abrir na Samsung TV
        da sala e NÃO falhar na TV IR do quarto."""
        self.db.add(models.TVConfig(room_id="ROOM_LIVING", ip_address="192.168.0.2"))
        self.db.commit()

        match = self.router.match("abrir netflix")
        self.assertIsNotNone(match)
        tool_name, tool_args, _ = match
        self.assertEqual(tool_name, "manage_tv")

        with patch("core.brain.skills.tv_skill.SamsungTVManager") as mock_tv_cls:
            inst = MagicMock()

            async def fake_status():
                return {"device": {"PowerState": "on"}}

            async def fake_open_app(app_id, app_name=""):
                return True

            inst.get_status.side_effect = fake_status
            inst.open_app.side_effect = fake_open_app
            mock_tv_cls.return_value = inst

            res = TVSkill().execute_tool(
                tool_args,
                {"db": self.db, "room_id": "ROOM_BEDROOM_MASTER", "source": "whatsapp"},
            )
            self.assertEqual(res, "Ok!")
            inst.open_app.assert_called_once()
            self.assertEqual(inst.open_app.call_args.kwargs["app_name"], "netflix")

    @patch("core.brain.skills.tv_skill.time.sleep")
    def test_power_on_from_standby_waits_before_open_app(self, mock_sleep):
        """'ligar a televisão da sala e abrir netflix' com TV em standby deve aguardar
        PowerState mudar para 'on' antes de chamar open_app."""
        self.db.add(models.TVConfig(room_id="ROOM_LIVING", ip_address="192.168.0.2"))
        self.db.commit()

        match = self.router.match("ligar a televisão da sala e abrir netflix")
        self.assertIsNotNone(match)
        tool_name, tool_args, _ = match
        self.assertEqual(tool_name, "manage_tv")

        statuses = iter([
            {"device": {"PowerState": "standby"}},
            {"device": {"PowerState": "standby"}},
            {"device": {"PowerState": "on"}},
        ])

        with patch("core.brain.skills.tv_skill.SamsungTVManager") as mock_tv_cls:
            inst = MagicMock()

            async def fake_status():
                return next(statuses)

            async def fake_power_on():
                return True

            async def fake_open_app(app_id, app_name=""):
                return True

            inst.get_status.side_effect = fake_status
            inst.power_on.side_effect = fake_power_on
            inst.open_app.side_effect = fake_open_app
            mock_tv_cls.return_value = inst

            res = TVSkill().execute_tool(
                tool_args,
                {"db": self.db, "room_id": "ROOM_BEDROOM_MASTER", "source": "whatsapp"},
            )
            self.assertEqual(res, "Ok!")
            inst.power_on.assert_called_once()
            inst.open_app.assert_called_once()
            self.assertGreaterEqual(mock_sleep.call_count, 2)

    @patch("core.brain.skills.tv_skill.time.sleep")
    def test_abre_a_globo_switches_to_antenna_key_tv(self, _mock_sleep):
        """'abre a globo' e 'coloca a televisão na globo' devem chamar switch_to_live_tv_channel('4')
        (KEY_HOME -> KEY_CH_LIST -> KEY_RETURN -> play_media canal 4) sem exigir a palavra 'canal'."""
        self.db.add(models.TVConfig(room_id="ROOM_LIVING", ip_address="192.168.0.2"))
        self.db.commit()

        for phrase in ("abre a globo", "alexa coloca a televisão na globo", "bota na globo"):
            match = self.router.match(phrase)
            self.assertIsNotNone(match, phrase)
            tool_name, tool_args, _ = match
            self.assertEqual(tool_name, "manage_tv", phrase)
            self.assertEqual(tool_args["actions"][0]["action"], "channel_name", phrase)
            self.assertEqual(tool_args["actions"][0]["channel_name"], "globo", phrase)

            with patch("core.brain.skills.tv_skill.SamsungTVManager") as mock_tv_cls:
                inst = MagicMock()

                async def fake_status():
                    return {"device": {"PowerState": "on"}}

                async def fake_switch_live(channel="4"):
                    return True

                inst.get_status.side_effect = fake_status
                inst.switch_to_live_tv_channel.side_effect = fake_switch_live
                mock_tv_cls.return_value = inst

                res = TVSkill().execute_tool(
                    tool_args,
                    {"db": self.db, "room_id": "ROOM_BEDROOM_MASTER", "source": "whatsapp"},
                )
                self.assertEqual(res, "Ok!")
                inst.switch_to_live_tv_channel.assert_called_once_with("4")

        # Verifica a sequência interna validada na Samsung UN50U8600FGXZD:
        # KEY_HOME -> KEY_CH_LIST -> KEY_RETURN -> play_media(channel='4')
        import asyncio

        ha = MagicMock()
        ha.is_configured.return_value = True
        ha.send_remote_command.return_value = True
        ha.media_player_play_channel.return_value = True

        async def fake_sleep(_):
            return None

        with patch("core.services.samsung_tv.SamsungTVWS"), \
             patch("core.services.samsung_tv.asyncio.sleep", side_effect=fake_sleep):
            mgr = SamsungTVManager(
                ip="192.168.0.2",
                ha_entity_id="media_player.50_crystal_uhd_un50u8600fgxzd",
            )
            with patch.object(mgr, "_get_ha_manager", return_value=ha):
                ok = asyncio.run(mgr.switch_to_live_tv_channel("4"))
        self.assertTrue(ok)
        remote_cmds = [c[0] for c in ha.send_remote_command.call_args_list]
        self.assertEqual(
            remote_cmds,
            [
                ("remote.50_crystal_uhd_un50u8600fgxzd", "KEY_HOME"),
                ("remote.50_crystal_uhd_un50u8600fgxzd", "KEY_CH_LIST"),
                ("remote.50_crystal_uhd_un50u8600fgxzd", "KEY_RETURN"),
            ],
        )
        ha.media_player_play_channel.assert_called_once_with(
            "media_player.50_crystal_uhd_un50u8600fgxzd", "4"
        )

        # 'abre o globoplay' / 'abre o globo play' NÃO deve virar antena Globo nem disparar media_play
        for app_phrase in ("abre o globoplay", "abre o globo play", "abre a claro tv", "abre o stremio"):
            m_app = self.router.match(app_phrase)
            self.assertIsNotNone(m_app, app_phrase)
            self.assertEqual(len(m_app[1]["actions"]), 1, app_phrase)
            self.assertEqual(m_app[1]["actions"][0]["action"], "open_app", app_phrase)

    @patch("core.brain.skills.smart_home_skill._execute_ha_calls", return_value=(1, 0))
    @patch("core.brain.skills.tv_skill.TVSkill.execute_tool", return_value="Ok!")
    def test_compound_light_tv_and_globo_antenna(self, mock_tv_exec, mock_ha_exec):
        phrase = "liga a luz da sala, liga a tv e coloca na globo"
        match = self.router.match(phrase)
        self.assertIsNotNone(match)
        tool_name, tool_args, _ = match
        self.assertEqual(tool_name, "manage_smart_device")

        res = SmartHomeSkill().execute_tool(
            tool_args,
            {"db": self.db, "room_id": "ROOM_LIVING", "source": "whatsapp"},
        )
        self.assertEqual(res["status"], "success")
        mock_ha_exec.assert_called_once()
        tv_args = mock_tv_exec.call_args[0][0]
        self.assertEqual(
            tv_args["actions"],
            [
                {"action": "power_on", "target_room": "ROOM_LIVING"},
                {"action": "channel_name", "channel_name": "globo"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
