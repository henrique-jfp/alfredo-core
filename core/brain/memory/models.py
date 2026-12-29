from sqlalchemy import Column, String, Integer, DateTime, Boolean, ForeignKey, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import json
from .database import Base

class Device(Base):
    __tablename__ = "devices"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(String, unique=True, index=True, nullable=False) # Ex: sala-001
    room_id = Column(String, nullable=False) # Ex: ROOM_LIVING
    hardware = Column(String, nullable=False) # Ex: esp32s3-deepseek-ball
    firmware_version = Column(String, nullable=False)
    # Salvando a lista de capabilities como JSON string no SQLite
    _capabilities = Column("capabilities", String, default="[]") 
    volume = Column(Integer, default=70)
    brightness = Column(Integer, default=50)
    last_seen = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    @property
    def capabilities(self):
        return json.loads(self._capabilities)

    @capabilities.setter
    def capabilities(self, value):
        self._capabilities = json.dumps(value)

class Interaction(Base):
    __tablename__ = "interactions"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(String, index=True, nullable=False)
    room_id = Column(String, nullable=False)
    # input_text ficará vazio inicialmente até o Vosk processar
    input_text = Column(String, nullable=True) 
    output_text = Column(String, nullable=True) 
    latency_ms = Column(Integer, nullable=True, default=0)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

class AIUsage(Base):
    __tablename__ = "ai_usage"

    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String, nullable=False) # Ex: Groq, Gemini
    tokens_used = Column(Integer, nullable=False, default=0)
    latency_ms = Column(Integer, nullable=False, default=0)
    room_id = Column(String, nullable=False)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())

class WeatherCache(Base):
    __tablename__ = "weather_cache"

    id = Column(Integer, primary_key=True, index=True)
    latitude = Column(String, nullable=False)
    longitude = Column(String, nullable=False)
    temperature = Column(String, nullable=False) # Usar string formatada ajuda na precisão
    humidity = Column(String, nullable=False)
    weather_code = Column(Integer, nullable=False)
    description = Column(String, nullable=False)
    max_temp = Column(String, nullable=True)
    min_temp = Column(String, nullable=True)
    timestamp = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

class Timer(Base):
    __tablename__ = "timers"

    id = Column(Integer, primary_key=True, index=True)
    room_id = Column(String, nullable=False, index=True)
    duration_seconds = Column(Integer, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    message = Column(String, nullable=True)
    timer_type = Column(String, default="timer")
    notify_whatsapp = Column(Boolean, default=False)
    call_whatsapp = Column(Boolean, default=False)
    notify_phone = Column(String, nullable=True)
    is_active = Column(Boolean, default=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class ListItem(Base):
    __tablename__ = "list_items"

    id = Column(Integer, primary_key=True, index=True)
    list_type = Column(String, nullable=False, index=True) # "compras" ou "tarefas"
    content = Column(String, nullable=False)
    room_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class Event(Base):
    __tablename__ = "events"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False)
    start_time = Column(DateTime(timezone=True), nullable=False, index=True)
    room_id = Column(String, nullable=True, index=True) # Sala física (None para eventos globais como Google)
    source = Column(String, default="LOCAL", nullable=False) # Origem: LOCAL, GOOGLE, OUTLOOK, CALDAV
    reminders = Column(String, default="60") # Minutos, separados por vírgula. Ex: "60,15,5"
    notified = Column(String, default="") # Minutos já notificados. Ex: "60"
    google_event_id = Column(String, nullable=True, index=True) # ID do evento no Google Calendar
    google_updated = Column(String, nullable=True) # Timestamp RFC3339 da última atualização no Google
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class AppIntegration(Base):
    __tablename__ = "app_integrations"

    id = Column(Integer, primary_key=True, index=True)
    app_name = Column(String, unique=True, index=True, nullable=False) # ex: 'spotify', 'google_calendar'
    client_id = Column(String, nullable=True)
    client_secret = Column(String, nullable=True)
    token_data = Column(String, nullable=True) # JSON com tokens OAuth (ex: google_calendar)
    is_connected = Column(Boolean, default=False)

class Routine(Base):
    __tablename__ = "routines"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False) # Ex: "Bom dia"
    trigger_type = Column(String, nullable=False) # "time" ou "event"
    trigger_value = Column(String, nullable=False) # "07:00" ou "user_arrived"
    action_type = Column(String, nullable=False) # "simulate_command"
    action_value = Column(String, nullable=False) # "como está o clima"
    room_id = Column(String, nullable=False, index=True)
    is_active = Column(Boolean, default=True)
    days_of_week = Column(String, default="0,1,2,3,4,5,6") # 0=Sunday, 6=Saturday
    repeat_interval_minutes = Column(Integer, nullable=True) # Ex: 2 (repete a cada 2 min)
    repeat_until = Column(String, nullable=True) # Ex: "07:12" (horário limite da repetição)
    skip_holidays = Column(Boolean, default=False) # Ignora feriados nacionais/RJ
    skipped_date = Column(String, nullable=True) # "YYYY-MM-DD" quando pulada só hoje
    notify_whatsapp = Column(Boolean, default=False) # Envia também no WhatsApp
    last_run = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class Setting(Base):
    __tablename__ = "settings"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String, unique=True, index=True, nullable=False)
    value = Column(String, nullable=True)

class SavedLocation(Base):
    __tablename__ = "saved_locations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)          # "Casa", "Trabalho", "Estádio"
    latitude = Column(String, nullable=False)
    longitude = Column(String, nullable=False)
    icon = Column(String, default="pin")            # "home", "work", "school", "stadium", "pin"
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class DreamLog(Base):
    __tablename__ = "dream_logs"

    id = Column(Integer, primary_key=True, index=True)
    raw_text = Column(String, nullable=True)
    themes = Column(String, nullable=True) # Will store JSON string of tags
    interpretation = Column(String, nullable=False)
    room_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class MemoryFact(Base):
    __tablename__ = "memory_facts"

    id = Column(Integer, primary_key=True, index=True)
    fact = Column(String, nullable=False)
    embedding = Column(String, nullable=True) # JSON array of floats for RAG
    room_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class SessionState(Base):
    __tablename__ = "session_states"

    id = Column(Integer, primary_key=True, index=True)
    room_id = Column(String, unique=True, index=True, nullable=False)
    skill_name = Column(String, nullable=False)
    state_data = Column(String, nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

class TVConfig(Base):
    __tablename__ = "tv_configs"

    id = Column(Integer, primary_key=True, index=True)
    room_id = Column(String, unique=True, index=True, nullable=False) # Ex: ROOM_LIVING
    ip_address = Column(String, nullable=True)
    mac_address = Column(String, nullable=True)
    smartthings_pat = Column(String, nullable=True)
    smartthings_device_id = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

class Room(Base):
    """Cômodo da casa. Segue a convenção existente: room_id é string única usada
    como referência em todo o resto do sistema (ex: 'ROOM_LIVING', 'ROOM_OFFICE')."""
    __tablename__ = "rooms"

    id = Column(Integer, primary_key=True, index=True)
    room_id = Column(String, unique=True, index=True, nullable=False)  # Ex: "ROOM_LIVING"
    name = Column(String, nullable=False)  # Ex: "Sala", "Escritório"
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class SmartDevice(Base):
    """Dispositivo de casa inteligente (lâmpada, ventilador, tomada) controlado
    via Home Assistant. NÃO confundir com o modelo Device (satélites físicos)."""
    __tablename__ = "smart_devices"

    id = Column(Integer, primary_key=True, index=True)
    entity_id = Column(String, unique=True, index=True, nullable=False)  # Ex: "light.luz_sala_1"
    friendly_name = Column(String, nullable=False)  # Ex: "Luz do Teto"
    device_type = Column(String, nullable=False)  # "light", "fan", "switch", "lock", "sensor"
    room_id = Column(String, ForeignKey("rooms.room_id"), nullable=False, index=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class Book(Base):
    """Livro na biblioteca permanente do Alfredo."""
    __tablename__ = "books"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False, index=True)
    author = Column(String, nullable=True)
    added_at = Column(DateTime(timezone=True), server_default=func.now())
    source_filename = Column(String, nullable=False)
    format = Column(String, nullable=False)       # 'pdf' ou 'epub'
    total_chapters = Column(Integer, default=0)
    cover_path = Column(String, nullable=True)
    voice_name = Column(String, default="pt-BR-FranciscaNeural")

    chapters = relationship("BookChapter", back_populates="book",
                            cascade="all, delete-orphan",
                            order_by="BookChapter.index")

class BookChapter(Base):
    """Capítulo extraído de um livro, com cache de anotação e áudio."""
    __tablename__ = "book_chapters"

    id = Column(Integer, primary_key=True, index=True)
    book_id = Column(Integer, ForeignKey("books.id"), nullable=False, index=True)
    index = Column(Integer, nullable=False)
    title = Column(String, nullable=True)
    raw_text_path = Column(String, nullable=True)
    annotation_json = Column(Text, nullable=True)
    audio_path = Column(String, nullable=True)

    book = relationship("Book", back_populates="chapters")

class TuyaHub(Base):
    __tablename__ = "tuya_hubs"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(String, unique=True, index=True, nullable=False)
    ip_address = Column(String, nullable=False)
    local_key = Column(String, nullable=False)
    name = Column(String, nullable=False)
    room_id = Column(String, nullable=False)
    version = Column(String, default="3.3")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class TuyaCommand(Base):
    __tablename__ = "tuya_commands"

    id = Column(Integer, primary_key=True, index=True)
    hub_id = Column(Integer, ForeignKey("tuya_hubs.id"), nullable=False, index=True)
    command_name = Column(String, nullable=False) # Ex: "turn_on", "speed_1", "power"
    device_type = Column(String, nullable=False) # Ex: "fan", "tv"
    protocol = Column(String, nullable=False) # "rf" ou "ir"
    payload_base64 = Column(String, nullable=False)
    room_id = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Resident(Base):
    """Moradores da casa cadastrados para notificações e comandos via WhatsApp."""
    __tablename__ = "residents"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    phone = Column(String, unique=True, index=True, nullable=False)
    default_room_id = Column(String, default="ROOM_LIVING", nullable=False)
    is_admin = Column(Boolean, default=False)
    notify_calendar = Column(Boolean, default=True)
    notify_lists = Column(Boolean, default=True)
    notify_baby = Column(Boolean, default=True)
    can_command = Column(Boolean, default=True)
    ha_notify_service = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
