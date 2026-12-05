from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.brain.memory.database import Base
from core.brain.memory import models
from core.brain.router import AgentRouter
from core.api.whatsapp import _strip_lang_tags, _retarget_ws_tasks_for_room


def _make_in_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    return Session()


def test_text_edit_and_long_messages_bypass_fast_path_and_semantic_router():
    router = AgentRouter()

    # Pedido de correção ortográfica com "me ajuda" (que antes caía no Groq fast path)
    msg_corr = "Me ajuda a corrigir a ortografia desse texto: ontem eu foi na casa dele e nos conversou muito."
    assert router._is_simple_query(msg_corr, {"source": "whatsapp"}) is False
    assert router._should_skip_semantic_router(msg_corr, {"source": "whatsapp"}) is True

    # Texto longo/multilinha contendo frase de comando ("liga a tv") não pode disparar SemanticRouter
    msg_multiline = "Corrija este trecho:\nQuando cheguei em casa, eu disse liga a tv para ver o jornal."
    assert router._should_skip_semantic_router(msg_multiline, {"source": "whatsapp"}) is True
    assert router._is_simple_query(msg_multiline, {"source": "whatsapp"}) is False

    # Comandos curtos reais continuam funcionando normalmente
    assert router._should_skip_semantic_router("liga a tv", {"source": "whatsapp"}) is False
    assert router._is_simple_query("bom dia", {"source": "whatsapp"}) is True


def test_process_injects_memory_history_session_and_time_into_system_prompt():
    db = _make_in_memory_db()
    try:
        db.add(models.MemoryFact(room_id="ROOM_LIVING", fact="O usuário é alérgico a camarão", embedding=None))
        db.add(models.Interaction(
            device_id="whatsapp:Henrique",
            room_id="ROOM_LIVING",
            input_text="Qual meu prato favorito?",
            output_text="Você gosta de lasanha.",
            timestamp=datetime.now(timezone.utc),
        ))
        db.add(models.SessionState(
            room_id="ROOM_LIVING",
            skill_name="manage_quiz",
            state_data='{"subject": "história", "score": 2}',
        ))
        db.commit()

        router = AgentRouter()
        captured = {}

        class _FakeResponse:
            parts = [MagicMock(function_call=None)]
            text = "Texto corrigido com sucesso."
            usage_metadata = None

        class _FakeChat:
            def send_message(self, msg):
                return _FakeResponse()

        class _FakeModel:
            def __init__(self, *args, **kwargs):
                captured["system_instruction"] = kwargs.get("system_instruction", "")

            def start_chat(self):
                return _FakeChat()

        context = {
            "db": db,
            "room_id": "ROOM_LIVING",
            "device_id": "whatsapp:Henrique",
            "source": "whatsapp",
            "ws_tasks": [],
        }

        with (
            patch("core.brain.router.next_gemini_key", return_value=("fake-key", 1, 1)),
            patch("core.brain.router.configure_genai"),
            patch("core.services.embedding_service.get_embedding", return_value=None),
            patch("core.brain.router.genai.GenerativeModel", _FakeModel),
        ):
            result = router.process("Corrija a ortografia: nos vai la hoje", context)

        assert result == "Texto corrigido com sucesso."
        prompt = captured["system_instruction"]
        assert "alérgico a camarão" in prompt
        assert "Qual meu prato favorito?" in prompt
        assert "manage_quiz" in prompt
        assert "Horario:" in prompt
        assert "WHATSAPP" in prompt
    finally:
        db.close()


def test_strip_lang_tags():
    raw = 'Em inglês se diz <lang="en-US">Good morning</lang> e em japonês <lang="ja-JP">Ohayou</lang>.'
    assert _strip_lang_tags(raw) == "Em inglês se diz Good morning e em japonês Ohayou."


def test_retarget_ws_tasks_for_room():
    db = _make_in_memory_db()
    try:
        db.add(models.Device(device_id="sat-quarto-01", room_id="ROOM_BEDROOM"))
        db.add(models.Device(device_id="server-satellite-sala", room_id="ROOM_LIVING"))
        db.commit()

        from core.api.satellite import manager

        fake_satellites = {
            "sat-quarto-01": object(),
            "server-satellite-sala": object(),
        }
        with patch.object(manager, "active_satellites", fake_satellites):
            # 1. Redireciona tarefa do WhatsApp para o satélite do quarto
            ctx_bedroom = {
                "ws_tasks": [{"device_id": "whatsapp:Henrique", "payload": {"type": "play_audio", "url": "http://x"}}]
            }
            _retarget_ws_tasks_for_room(ctx_bedroom, db, "ROOM_BEDROOM")
            assert ctx_bedroom["ws_tasks"][0]["device_id"] == "sat-quarto-01"

            # 2. Cômodo sem satélite online faz fallback para server-satellite-sala
            ctx_kitchen = {
                "ws_tasks": [{"device_id": "whatsapp:Henrique", "payload": {"type": "timer_start"}}]
            }
            _retarget_ws_tasks_for_room(ctx_kitchen, db, "ROOM_KITCHEN")
            assert ctx_kitchen["ws_tasks"][0]["device_id"] == "server-satellite-sala"
    finally:
        db.close()


def test_history_isolation_per_resident_on_whatsapp_and_per_room_on_satellites():
    db = _make_in_memory_db()
    try:
        now = datetime.now(timezone.utc)
        db.add_all([
            models.Interaction(
                device_id="whatsapp:Henrique",
                room_id="ROOM_LIVING",
                input_text="Segredo do Henrique",
                output_text="Anotado, Henrique.",
                timestamp=now,
            ),
            models.Interaction(
                device_id="whatsapp:Maria",
                room_id="ROOM_LIVING",
                input_text="Mensagem da Maria",
                output_text="Oi Maria!",
                timestamp=now,
            ),
            models.Interaction(
                device_id="server-satellite-sala",
                room_id="ROOM_LIVING",
                input_text="Que horas são na sala?",
                output_text="São 10 horas.",
                timestamp=now,
            ),
            models.Interaction(
                device_id="sat-quarto-01",
                room_id="ROOM_BEDROOM",
                input_text="Apaga a luz do quarto",
                output_text="Feito.",
                timestamp=now,
            ),
        ])
        db.commit()

        router = AgentRouter()

        # WhatsApp do Henrique só vê histórico do Henrique
        hist_henrique = router._get_recent_interactions(
            db, {"source": "whatsapp", "device_id": "whatsapp:Henrique", "room_id": "ROOM_LIVING"}
        )
        assert [h.input_text for h in hist_henrique] == ["Segredo do Henrique"]

        # WhatsApp da Maria só vê histórico da Maria
        hist_maria = router._get_recent_interactions(
            db, {"source": "whatsapp", "device_id": "whatsapp:Maria", "room_id": "ROOM_LIVING"}
        )
        assert [h.input_text for h in hist_maria] == ["Mensagem da Maria"]

        # Satélite da sala só vê histórico da sala (sem vazar WhatsApp nem quarto)
        hist_sala = router._get_recent_interactions(
            db, {"device_id": "server-satellite-sala", "room_id": "ROOM_LIVING"}
        )
        assert [h.input_text for h in hist_sala] == ["Que horas são na sala?"]

        # Satélite do quarto só vê histórico do quarto
        hist_quarto = router._get_recent_interactions(
            db, {"device_id": "sat-quarto-01", "room_id": "ROOM_BEDROOM"}
        )
        assert [h.input_text for h in hist_quarto] == ["Apaga a luz do quarto"]
    finally:
        db.close()


def test_smart_home_keywords_never_fall_into_groq_fast_path():
    router = AgentRouter()
    for phrase in (
        "desliga a luz",
        "desliga a luz do quarto",
        "desliga o ventilador",
        "apaga a luz",
        "liga a lampada",
    ):
        assert router._is_simple_query(phrase, {"source": "whatsapp"}) is False

