import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.api import library
from core.brain.skills.fallback_skill import FallbackSkill
from core.services import google_calendar
from core.voice.stt.engine import WhisperGroqSTT


class TestUrgentFixes(unittest.TestCase):
    def test_pause_book_is_async_coroutine(self):
        self.assertTrue(inspect.iscoroutinefunction(library.pause_book))

    @patch("requests.post")
    def test_fallback_skill_uses_active_gemini_model(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "Resposta ok"}]}}],
            "usageMetadata": {"totalTokenCount": 10},
        }
        mock_post.return_value = mock_resp

        skill = FallbackSkill()
        with patch("core.services.key_manager.next_gemini_key", return_value=("fake-key", 1, 1)):
            out = skill._call_gemini("oi", [], "sys", None, "ROOM_LIVING")
        self.assertEqual(out, "Resposta ok")
        called_url = mock_post.call_args[0][0]
        self.assertIn("gemini-3.1-flash-lite", called_url)
        self.assertNotIn("gemini-1.5-flash", called_url)

    def test_stt_fallback_skips_15_flash_and_uses_live_model(self):
        stt = WhisperGroqSTT()
        fake_client = MagicMock()
        fake_client.audio.transcriptions.create.side_effect = RuntimeError("Connection error")
        stt._get_client = lambda: fake_client

        fake_genai = MagicMock()
        fake_model = MagicMock()
        fake_model.generate_content.return_value = SimpleNamespace(text="liga a luz")
        fake_genai.GenerativeModel.return_value = fake_model

        with patch.dict("sys.modules", {"google.generativeai": fake_genai}), \
             patch("core.services.key_manager.next_gemini_key", return_value=("fake-key", 1, 1)):
            res = stt.transcribe_bytes(b"\x00" * 3200)
        self.assertEqual(res, "liga a luz")
        fake_genai.GenerativeModel.assert_called_with("gemini-3.1-flash-lite")

    def test_google_calendar_disables_on_deleted_client(self):
        fake_integ = SimpleNamespace(is_connected=True, token_data='{"token":"x","refresh_token":"r","client_id":"c","client_secret":"s"}')
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = fake_integ

        fake_creds = MagicMock(expired=True, refresh_token="r")
        fake_creds.refresh.side_effect = RuntimeError("deleted_client: The OAuth client was deleted.")

        with patch("core.services.google_calendar.Credentials.from_authorized_user_info", return_value=fake_creds):
            creds = google_calendar.get_credentials(db)
        self.assertIsNone(creds)
        self.assertFalse(fake_integ.is_connected)
        db.commit.assert_called()


if __name__ == "__main__":
    unittest.main()
