import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy.orm import Session
import os
import time
from core.brain.memory import models
from core.brain.memory.database import SessionLocal
from core.brain.router import get_router
from core.voice.tts.engine import get_tts_engine
from core.services.calendar_service import ensure_utc, to_local, now_utc, now_local

logger = logging.getLogger("alfredo.scheduler")
TZ = ZoneInfo("America/Sao_Paulo")

_global_scheduler = None

def wakeup_scheduler():
    if _global_scheduler:
        _global_scheduler.wakeup_event.set()

class SchedulerManager:
    def __init__(self, get_active_connections_cb):
        self.running = False
        self.get_active_connections_cb = get_active_connections_cb
        self._notified_events = set()
        self.wakeup_event = asyncio.Event()
        global _global_scheduler
        _global_scheduler = self

    async def _sync_next_timestamps(self):
        db: Session = SessionLocal()
        try:
            now = now_utc()
            # Próximo timer ativo
            next_timer = db.query(models.Timer).filter(models.Timer.is_active == True).order_by(models.Timer.expires_at.asc()).first()
            
            # Próximo evento não notificado completamente
            from core.services.calendar_service import get_events_for_scheduler
            upcoming_events = get_events_for_scheduler(db, now)
            
            next_event_wakeup = None
            for e in upcoming_events:
                # Pula eventos Google (eles gerenciam próprias notificações)
                if e.source != "LOCAL":
                    continue
                reminders_str = e.reminders or "60"
                notified_str = e.notified or ""
                
                reminders_list = [int(r.strip()) for r in reminders_str.split(",") if r.strip().isdigit()]
                notified_list = [int(n.strip()) for n in notified_str.split(",") if n.strip().isdigit()]
                
                for r in reminders_list:
                    if r not in notified_list:
                        wake_time = ensure_utc(e.start_time) - timedelta(minutes=r)
                        if next_event_wakeup is None or wake_time < next_event_wakeup:
                            next_event_wakeup = wake_time
            
            # Tem rotinas ativas baseadas em horário ou pôr do sol?
            has_routines = db.query(models.Routine).filter(
                models.Routine.is_active == True,
                models.Routine.trigger_type.in_(["time", "sunset_offset"])
            ).first() is not None
            
            return next_timer, next_event_wakeup, has_routines
        finally:
            db.close()

    async def start(self):
        self.running = True
        self._last_google_sync = datetime.now(timezone.utc)
        logger.info("Scheduler Event-Driven iniciado.")
        while self.running:
            self.wakeup_event.clear()
            try:
                await self._check_timers()
                await self._check_events()
                await self._check_routines()
                await self._check_google_sync()

                next_timer, next_event, has_routines = await self._sync_next_timestamps()

                now = datetime.now(timezone.utc)
                sleep_times = [900]

                if next_timer:
                    _exp = next_timer.expires_at
                    if _exp.tzinfo is None:
                        _exp = _exp.replace(tzinfo=timezone.utc)
                    delta = (_exp - now).total_seconds()
                    sleep_times.append(max(0, delta))

                if next_event:
                    _evt = next_event
                    if hasattr(_evt, 'tzinfo') and _evt.tzinfo is None:
                        _evt = _evt.replace(tzinfo=timezone.utc)
                    delta = (_evt - now).total_seconds()
                    sleep_times.append(max(0, delta))

                if has_routines:
                    now_local = datetime.now()
                    sec_to_next_minute = 60 - now_local.second
                    sleep_times.append(max(0, sec_to_next_minute))

                timeout = min(sleep_times)
                if timeout <= 0:
                    timeout = 1

                try:
                    await asyncio.wait_for(self.wakeup_event.wait(), timeout=timeout)
                except asyncio.TimeoutError:
                    pass

            except Exception as e:
                import traceback
                logger.error(f"Erro no loop do scheduler: {e}\n{traceback.format_exc()}")
                await asyncio.sleep(5)

    def stop(self):
        self.running = False
        self.wakeup_event.set()

    async def _check_timers(self):
        db: Session = SessionLocal()
        try:
            now = datetime.now(timezone.utc)
            expired_timers = db.query(models.Timer).filter(
                models.Timer.is_active == True,
                models.Timer.expires_at <= now
            ).all()

            for timer in expired_timers:
                logger.info(f"Timer {timer.id} expirou para a sala {timer.room_id}!")
                timer.is_active = False

                # Gera notificação para satélites do cômodo (com fallback para qualquer satélite online)
                if timer.room_id == "all":
                    devices = db.query(models.Device).all()
                else:
                    devices = db.query(models.Device).filter(models.Device.room_id == timer.room_id).all()
                active_connections = self.get_active_connections_cb()

                connected_devices = []
                for device in devices:
                    ws = active_connections.get(device.device_id)
                    if ws:
                        connected_devices.append((device.device_id, ws))

                # Fallback de segurança: se o cômodo do timer não tiver satélite conectado
                # (ex.: criado pelo WhatsApp ou Dashboard), toca em todos os satélites online!
                if not connected_devices and active_connections:
                    logger.info(
                        f"Timer {timer.id}: nenhum satélite conectado em '{timer.room_id}', "
                        f"usando fallback para {len(active_connections)} satélite(s) online."
                    )
                    connected_devices = list(active_connections.items())

                # Monta mensagem legível
                from core.brain.skills.timer_skill import format_duration_pt
                if timer.message:
                    if timer.timer_type == "alarm":
                        text_to_speak = f"Atenção! O seu alarme tocou: {timer.message}."
                        wa_text = f"⏰ *Alarme disparado!*\n{timer.message}"
                    else:
                        text_to_speak = f"Atenção! O seu timer acabou: {timer.message}."
                        wa_text = f"⏱️ *Timer finalizado!*\n{timer.message}"
                else:
                    desc = format_duration_pt(timer.duration_seconds)
                    if timer.timer_type == "alarm":
                        text_to_speak = "Atenção! O seu alarme está tocando."
                        wa_text = "⏰ *Alarme disparado!*"
                    else:
                        text_to_speak = f"Atenção! O seu timer de {desc} finalizou!"
                        wa_text = f"⏱️ *Timer de {desc} finalizado!*"

                # Gera TTS para timer (e opcionalmente para alarmes com rótulo)
                tts_filename = None
                if timer.timer_type == "timer" and connected_devices:
                    tts_filename = f"timer_{timer.id}_{int(time.time())}.wav"
                    temp_dir = os.path.join(os.getcwd(), "tmp")
                    os.makedirs(temp_dir, exist_ok=True)
                    output_filepath = os.path.join(temp_dir, tts_filename)

                    try:
                        tts_engine = get_tts_engine()
                        voice_setting = db.query(models.Setting).filter(models.Setting.key == "assistant_voice").first()
                        chosen_voice = voice_setting.value if voice_setting else "pt-BR-FranciscaNeural"
                        tts_engine.reload_voice(chosen_voice)
                        await tts_engine.synthesize_wav(text_to_speak, output_filepath)
                    except Exception as e:
                        logger.error(f"Erro ao gerar áudio do cronômetro: {e}")
                        tts_filename = None

                sent_satellite = 0
                for dev_id, ws in connected_devices:
                    try:
                        if timer.timer_type == "alarm":
                            await ws.send_json({
                                "type": "play_alarm",
                                "message": timer.message or "Despertador tocando!",
                            })
                        else:
                            if tts_filename:
                                await ws.send_json({
                                    "type": "play_audio",
                                    "url": f"http://127.0.0.1:10001/api/audio/{tts_filename}",
                                    "chime": True,
                                })
                            else:
                                await ws.send_json({
                                    "type": "timer_expired",
                                    "message": timer.message or "Tempo esgotado!",
                                    "duration_seconds": timer.duration_seconds,
                                })
                        sent_satellite += 1
                        logger.info(f"Notificação de timer {timer.id} enviada ao satélite {dev_id}")
                    except Exception as e:
                        logger.error(f"Erro ao enviar aviso para o satélite {dev_id}: {e}")

                # Notificação via WhatsApp: sempre quando configurado OU como fallback se nenhum satélite recebeu
                should_notify_wa = bool(getattr(timer, "notify_whatsapp", False)) or (sent_satellite == 0)
                should_call_mobile = bool(getattr(timer, "call_whatsapp", False)) or (timer.timer_type == "alarm")
                if should_notify_wa:
                    try:
                        from core.services import whatsapp_notifier as wa
                        notify_phone = getattr(timer, "notify_phone", None)
                        if notify_phone:
                            await asyncio.to_thread(wa.send_text, notify_phone, wa_text)
                            logger.info(f"Timer {timer.id} notificado no WhatsApp ({notify_phone})")
                        else:
                            sent_wa = await asyncio.to_thread(wa.send_to_residents, db, wa_text, "commands")
                            logger.info(f"Timer {timer.id} notificado no WhatsApp para {sent_wa} morador(es)")
                    except Exception as e_wa:
                        logger.error(f"Erro ao notificar timer {timer.id} no WhatsApp: {e_wa}")

                # Alarme sonoro real nos celulares via Home Assistant App (Samsung TTS alarm_stream_max / iPhone Critical Alert)
                if should_call_mobile:
                    try:
                        from core.services.home_assistant import HomeAssistantManager
                        from core.services import whatsapp_notifier as wa
                        ha = HomeAssistantManager()
                        if ha.is_configured():
                            target_services = None
                            notify_phone = getattr(timer, "notify_phone", None)
                            if notify_phone:
                                res = wa.find_resident_by_phone(db, notify_phone)
                                if res and getattr(res, "ha_notify_service", None):
                                    target_services = [res.ha_notify_service]
                            ha_title = "⏰ Alarme — Alfredo" if timer.timer_type == "alarm" else "⏱️ Timer — Alfredo"
                            ha_msg = timer.message or ("Alarme disparado!" if timer.timer_type == "alarm" else "Tempo esgotado!")
                            sent_mob = await asyncio.to_thread(ha.send_mobile_alarm, ha_title, ha_msg, text_to_speak, target_services)
                            if sent_mob:
                                logger.info(f"Timer {timer.id}: alarme mobile enviado para {sent_mob} celular(es) via HA (alvo={target_services or 'todos'})")
                    except Exception as e_ha:
                        logger.error(f"Erro ao enviar alarme mobile do timer {timer.id} via HA: {e_ha}")
                            
            if expired_timers:
                db.commit()
                
        finally:
            db.close()

    @staticmethod
    def _get_first_connected_device(devices, active_connections):
        for device in devices:
            ws = active_connections.get(device.device_id)
            if ws:
                return device, ws
        return None, None

    @staticmethod
    def _format_reminder_time(minutes: int) -> str:
        if minutes >= 43200:
            days = minutes // 1440
            return f"em {days} dias"
        if minutes >= 1440:
            return "amanhã"
        if minutes >= 2880:
            return f"em {minutes // 1440} dias"
        if minutes == 60:
            return "em 1 hora"
        if minutes == 30:
            return "em 30 minutos"
        if minutes == 15:
            return "em 15 minutos"
        if minutes == 5:
            return "em 5 minutos, está quase na hora"
        if minutes <= 1:
            return "agora"
        return f"em {minutes} minutos"

    async def _check_events(self):
        db: Session = SessionLocal()
        try:
            now = now_utc()
            window_end = now + timedelta(days=365)

            upcoming_events = db.query(models.Event).filter(
                models.Event.start_time >= now,
                models.Event.start_time <= window_end
            ).order_by(models.Event.start_time.asc()).all()

            for event in upcoming_events:
                # Eventos não-LOCAIS (Google, Outlook etc.) já gerenciam próprias notificações
                if event.source != "LOCAL":
                    if event.notified != "all":
                        event.notified = "all"
                        db.commit()
                    continue

                if not event.room_id:
                    continue
                if event.notified == "all":
                    continue

                reminders_str = event.reminders or "60"
                notified_str = event.notified or ""

                reminders_list = sorted(
                    [int(r.strip()) for r in reminders_str.split(",") if r.strip().isdigit()],
                    reverse=True
                )
                notified_list = [int(n.strip()) for n in notified_str.split(",") if n.strip().isdigit()]

                local_time = to_local(event.start_time)
                hora_str = local_time.strftime("%H:%M").replace(":00", " horas")
                any_notified = False

                for r in reminders_list:
                    if r in notified_list:
                        any_notified = True
                        continue

                    reminder_time = ensure_utc(event.start_time) - timedelta(minutes=r)
                    if now < reminder_time:
                        continue

                    tempo_str = self._format_reminder_time(r)
                    
                    from core.brain.router import get_router
                    import asyncio
                    router = get_router()
                    context = {
                        "room_id": event.room_id if event.room_id != "all" else "ROOM_LIVING",
                        "device_id": "event_system",
                        "db": db,
                        "ws_tasks": [], "_skip_semantic_router": True
                    }
                    prompt = f"Fale diretamente com o usuário para lembrá-lo proativamente que ele tem um compromisso {tempo_str}. O compromisso é '{event.title}' às {hora_str}. Seja natural, direto e amigável (sem enrolação)."
                    
                    text_to_speak = await asyncio.to_thread(router.process, prompt, context)
                    if not text_to_speak or text_to_speak.strip() == "Ok.":
                        text_to_speak = f"Com licença! Você tem um compromisso {tempo_str}: {event.title}, às {hora_str}."

                    logger.info(f"Evento '{event.title}': lembrando {r} min antes (notified: {notified_str})")

                    devices = db.query(models.Device).filter(models.Device.room_id == event.room_id).all()
                    active_connections = self.get_active_connections_cb()

                    tts_filename = None
                    try:
                        tts_filename = f"event_{event.id}_{r}_{int(time.time())}.wav"
                        temp_dir = os.path.join(os.getcwd(), "tmp")
                        os.makedirs(temp_dir, exist_ok=True)
                        output_filepath = os.path.join(temp_dir, tts_filename)
                        tts_engine = get_tts_engine()
                        voice_setting = db.query(models.Setting).filter(
                            models.Setting.key == "assistant_voice"
                        ).first()
                        chosen_voice = voice_setting.value if voice_setting else "pt-BR-FranciscaNeural"
                        tts_engine.reload_voice(chosen_voice)
                        await tts_engine.synthesize_wav(text_to_speak, output_filepath)
                    except Exception as e:
                        logger.error(f"Erro ao gerar áudio do evento: {e}")
                        tts_filename = None

                    device, ws = self._get_first_connected_device(devices, active_connections)
                    if ws:
                        try:
                            if tts_filename:
                                await ws.send_json({
                                    "type": "play_audio",
                                    "url": f"http://127.0.0.1:10001/api/audio/{tts_filename}"
                                })
                            else:
                                await ws.send_json({
                                    "type": "event_reminder",
                                    "title": event.title,
                                    "start_time": local_time.isoformat()
                                })
                            logger.info(f"Notificação de evento enviada ao device {device.device_id}")
                        except Exception as e:
                            logger.error(f"Erro ao enviar evento para {device.device_id}: {e}")

                    # Envia lembrete proativo no WhatsApp para moradores com notify_calendar=True
                    try:
                        from core.services import whatsapp_notifier as wa
                        time_label = self._format_reminder_time(r)
                        wa_msg = (
                            f"📅 *Lembrete de Agenda — Alfredo OS*\n"
                            f"*{event.title}*\n"
                            f"🕒 {local_time.strftime('%d/%m às %H:%M')} ({time_label})"
                        )
                        sent_wa = await asyncio.to_thread(wa.send_to_residents, db, wa_msg, "calendar")
                        if sent_wa:
                            logger.info(f"Lembrete de evento '{event.title}' enviado via WhatsApp para {sent_wa} morador(es)")
                    except Exception as e:
                        logger.warning(f"Falha ao enviar lembrete de agenda no WhatsApp: {e}")

                    notified_list.append(r)
                    event.notified = ",".join(str(n) for n in sorted(notified_list))
                    db.commit()
                    any_notified = True

                self._notified_events.discard(event.id)

            old_cutoff = now - timedelta(hours=2)
            old_events = db.query(models.Event).filter(
                models.Event.id.in_(self._notified_events),
                models.Event.start_time < old_cutoff
            ).all()
            for e in old_events:
                self._notified_events.discard(e.id)

        except Exception as e:
            logger.error(f"Erro no _check_events: {e}")
        finally:
            db.close()

    @staticmethod
    def _parse_offset_minutes(raw: str) -> int:
        """Converte strings de offset como '-15m', '+30m', '-1h', '-1h30m', '0' em minutos."""
        import re
        s = (raw or "").strip().lower().replace(" ", "")
        if not s:
            return 0
        sign = -1 if s.startswith("-") else 1
        s = s.lstrip("+-")
        total = 0
        m_h = re.search(r"(\d+)h", s)
        m_m = re.search(r"(\d+)m", s)
        if m_h:
            total += int(m_h.group(1)) * 60
        if m_m:
            total += int(m_m.group(1))
        if not m_h and not m_m:
            digits = re.sub(r"\D", "", s)
            if digits:
                total = int(digits)
        return sign * total

    def _fetch_today_sunset_sync(self, lat: float, lon: float) -> datetime | None:
        """Busca o horário do pôr do sol de hoje via Open-Meteo (timezone America/Sao_Paulo)."""
        import requests
        url = (
            f"https://api.open-meteo.com/v1/forecast?"
            f"latitude={lat}&longitude={lon}&daily=sunset&timezone=America/Sao_Paulo&forecast_days=1"
        )
        resp = requests.get(url, timeout=8)
        resp.raise_for_status()
        data = resp.json()
        sunsets = (data.get("daily") or {}).get("sunset") or []
        if not sunsets:
            return None
        # Formato: "2026-12-06T18:32"
        dt = datetime.fromisoformat(sunsets[0])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ)
        return dt

    async def _get_today_sunset(self, db: Session, now_local_dt: datetime) -> datetime | None:
        today_key = now_local_dt.strftime("%Y-%m-%d")
        cache = getattr(self, "_sunset_cache", None)
        if cache and cache[0] == today_key:
            return cache[1]

        lat, lon = -22.9068, -43.1729  # Padrão Rio de Janeiro
        try:
            home_loc = db.query(models.Location).filter(models.Location.name.ilike("%casa%")).first()
            if not home_loc:
                home_loc = db.query(models.Location).first()
            if home_loc and home_loc.latitude and home_loc.longitude:
                lat = float(str(home_loc.latitude).replace(",", "."))
                lon = float(str(home_loc.longitude).replace(",", "."))
        except Exception:
            pass

        try:
            sunset_dt = await asyncio.to_thread(self._fetch_today_sunset_sync, lat, lon)
            if sunset_dt:
                self._sunset_cache = (today_key, sunset_dt)
                logger.info(f"Pôr do sol de hoje ({today_key}) em cache: {sunset_dt.strftime('%H:%M')}")
            return sunset_dt
        except Exception as e:
            logger.warning(f"Falha ao obter horário do pôr do sol: {e}")
            return None

    @staticmethod
    def _hhmm_to_minutes(hhmm: str) -> int | None:
        try:
            h, m = (hhmm or "").strip().split(":")
            hi, mi = int(h), int(m)
            if 0 <= hi <= 23 and 0 <= mi <= 59:
                return hi * 60 + mi
        except Exception:
            pass
        return None

    @classmethod
    def should_routine_fire(cls, routine, now: datetime, sunset_dt: datetime | None = None) -> bool:
        """Determina se uma rotina deve disparar no minuto atual `now` (horário local).
        Respeita: is_active, days_of_week, skipped_date, skip_holidays e janela de repetição."""
        if not getattr(routine, "is_active", True):
            return False

        today_str = now.strftime("%Y-%m-%d")
        if getattr(routine, "skipped_date", None) == today_str:
            return False

        current_day_str = now.strftime("%w")  # 0=Sunday, 6=Saturday
        days_list = [d.strip() for d in (routine.days_of_week or "0,1,2,3,4,5,6").split(",")]
        if current_day_str not in days_list:
            return False

        if getattr(routine, "skip_holidays", False):
            from core.services.holidays_br import is_holiday_br
            is_hol, hol_name = is_holiday_br(now.date())
            if is_hol:
                logger.info(f"Rotina '{routine.name}' ignorada hoje ({today_str} — feriado: {hol_name}).")
                return False

        # Calcula minuto inicial alvo
        if routine.trigger_type == "time":
            start_min = cls._hhmm_to_minutes(routine.trigger_value)
        elif routine.trigger_type == "sunset_offset" and sunset_dt is not None:
            offset_min = cls._parse_offset_minutes(routine.trigger_value)
            target_dt = sunset_dt + timedelta(minutes=offset_min)
            start_min = target_dt.hour * 60 + target_dt.minute
        else:
            return False

        if start_min is None:
            return False

        current_min = now.hour * 60 + now.minute
        repeat_interval = getattr(routine, "repeat_interval_minutes", None)
        repeat_until = getattr(routine, "repeat_until", None)

        if repeat_interval and int(repeat_interval) > 0 and repeat_until:
            end_min = cls._hhmm_to_minutes(repeat_until)
            if end_min is None or end_min < start_min:
                end_min = start_min
            if not (start_min <= current_min <= end_min):
                return False
            if (current_min - start_min) % int(repeat_interval) != 0:
                return False
            # Evita disparar duas vezes no mesmo minuto
            if routine.last_run and routine.last_run.strftime("%Y-%m-%d %H:%M") == now.strftime("%Y-%m-%d %H:%M"):
                return False
            return True

        # Sem repetição: dispara apenas uma vez por dia no minuto exato
        if current_min != start_min:
            return False
        if routine.last_run and routine.last_run.date() == now.date():
            return False
        return True

    async def _check_routines(self):
        db: Session = SessionLocal()
        try:
            now = datetime.now(TZ)  # Horário de Brasília
            active_routines = db.query(models.Routine).filter(
                models.Routine.is_active == True,
                models.Routine.trigger_type.in_(["time", "sunset_offset"]),
            ).all()

            sunset_dt = None
            if any(r.trigger_type == "sunset_offset" for r in active_routines):
                sunset_dt = await self._get_today_sunset(db, now)

            has_updates = False
            for routine in active_routines:
                if not self.should_routine_fire(routine, now, sunset_dt=sunset_dt):
                    continue

                routine.last_run = now.replace(tzinfo=None)
                has_updates = True

                # Despacha para execução sem travar o loop de check
                asyncio.create_task(execute_routine_now(routine.id))

            if has_updates:
                db.commit()
        except Exception as e:
            logger.error(f"Erro no _check_routines: {e}")
        finally:
            db.close()

    async def _check_google_sync(self):
        now = datetime.now(timezone.utc)
        delta = (now - self._last_google_sync).total_seconds()
        if delta < 300:
            return
        self._last_google_sync = now

        db: Session = SessionLocal()
        try:
            from core.services.google_calendar import sync_all, get_sync_status
            status = get_sync_status(db)
            if status["is_connected"]:
                result = sync_all(db)
                logger.info(f"Google Calendar sync automático: pushed={result['pushed']}, pulled={result['pulled']}")
        except Exception as e:
            logger.error(f"Erro no _check_google_sync: {e}")
        finally:
            db.close()


async def execute_routine_now(routine_id: int):
    from core.brain.memory.database import SessionLocal
    from core.brain.memory import models
    db = SessionLocal()
    try:
        from core.brain.router import get_router
        from core.voice.tts.engine import get_tts_engine
        import json
        import asyncio
        import time
        import os
        from core.api.satellite import manager

        routine = db.query(models.Routine).filter(models.Routine.id == routine_id).first()
        if not routine:
            return
            
        logger.info(f"Executando rotina (now): {routine.name}")
        
        context = {
            "room_id": routine.room_id,
            "device_id": "routine_system", 
            "db": db,
            "ws_tasks": [], "_skip_semantic_router": True
        }
        
        response_text = ""
        
        if routine.action_type == "simulate_command":
            router = get_router()
            response_text = await asyncio.to_thread(router.process, routine.action_value, context)
            
        elif routine.action_type == "multi_action":
            try:
                actions = json.loads(routine.action_value)
                tts_parts = []
                
                for action in actions:
                    device_type = action.get("device_type")
                    if device_type == "whatsapp":
                        msg_text = (action.get("message") or "").strip()
                        if msg_text:
                            try:
                                from core.services import whatsapp_notifier as wa
                                target = str(action.get("whatsapp_target") or "all").strip()
                                if target == "all":
                                    wa.send_to_residents(db, msg_text, category=None)
                                elif target.isdigit():
                                    res = db.query(models.Resident).filter(models.Resident.id == int(target)).first()
                                    if res and res.phone:
                                        wa.send_text(res.phone, msg_text)
                            except Exception as e_wa:
                                logger.error(f"Erro ao enviar WhatsApp na rotina '{routine.name}': {e_wa}")

                    elif device_type in ("list_action", "checklist"):
                        from core.brain.skills.list_skill import ListSkill
                        raw_list_name = (action.get("list_name") or "").strip()
                        if not raw_list_name or raw_list_name.lower() in ("compras", "padrao", "padrão", "lista de compras"):
                            list_type = "compras"
                        elif raw_list_name.lower() in ("tarefas", "lista de tarefas"):
                            list_type = "tarefas"
                        else:
                            slug = ListSkill._slugify_list_name(raw_list_name)
                            list_type = f"compras_{slug}" if slug and not slug.startswith("compras_") else (slug or "compras")

                        operation = action.get("operation")
                        if not operation:
                            # Retrocompatibilidade com bloco 'checklist' antigo
                            operation = "reset"

                        raw_items = action.get("items") or []
                        if isinstance(raw_items, str):
                            raw_items = [ln.strip() for ln in raw_items.splitlines() if ln.strip()]

                        existing_items = db.query(models.ListItem).filter(
                            models.ListItem.list_type == list_type
                        ).order_by(models.ListItem.id.asc()).all()

                        if operation == "clear":
                            for old in existing_items:
                                db.delete(old)
                            db.commit()
                            existing_items = []

                        elif operation == "reset":
                            for old in existing_items:
                                db.delete(old)
                            for item_text in raw_items:
                                db.add(models.ListItem(
                                    list_type=list_type,
                                    content=str(item_text).strip(),
                                    room_id=routine.room_id,
                                ))
                            db.commit()
                            existing_items = db.query(models.ListItem).filter(
                                models.ListItem.list_type == list_type
                            ).order_by(models.ListItem.id.asc()).all()

                        elif operation == "add":
                            existing_lower = {i.content.lower().strip() for i in existing_items}
                            for item_text in raw_items:
                                clean_item = str(item_text).strip()
                                if clean_item and clean_item.lower() not in existing_lower:
                                    db.add(models.ListItem(
                                        list_type=list_type,
                                        content=clean_item,
                                        room_id=routine.room_id,
                                    ))
                                    existing_lower.add(clean_item.lower())
                            db.commit()
                            existing_items = db.query(models.ListItem).filter(
                                models.ListItem.list_type == list_type
                            ).order_by(models.ListItem.id.asc()).all()

                        should_send_wa = (operation == "send") or bool(action.get("send_link_whatsapp", False))
                        if should_send_wa and existing_items:
                            try:
                                from core.services import whatsapp_notifier as wa
                                wa_list_msg = ListSkill._format_whatsapp_list(list_type, existing_items)
                                target = str(action.get("whatsapp_target") or "all").strip()
                                if target == "all":
                                    wa.send_to_residents(db, wa_list_msg, category=None)
                                elif target.isdigit():
                                    res = db.query(models.Resident).filter(models.Resident.id == int(target)).first()
                                    if res and res.phone:
                                        wa.send_text(res.phone, wa_list_msg)
                            except Exception as e_wa:
                                logger.error(f"Erro ao enviar lista '{list_type}' no WhatsApp: {e_wa}")

                    elif device_type in ("light", "fan"):
                        from core.brain.skills.smart_home_skill import SmartHomeSkill
                        from core.brain.routers.smart_home import _extract_color, _extract_color_temp
                        from core.brain.semantic_router import normalize
                        skill = SmartHomeSkill()
                        target_room = action.get("location") or routine.room_id
                        act_name = action.get("action")
                        state = action.get("state")

                        if device_type == "light":
                            args = {"device_type": "light", "target_room": target_room}
                            if act_name == "change_color" or action.get("color_name"):
                                cname = normalize(action.get("color_name") or "")
                                kelvin = _extract_color_temp(cname)
                                rgb = _extract_color(cname) if kelvin is None else None
                                if kelvin is not None:
                                    args["action"] = "set_color_temp"
                                    args["color_temp"] = kelvin
                                elif rgb is not None:
                                    args["action"] = "set_color"
                                    args["color"] = rgb
                                else:
                                    args["action"] = "turn_on"
                                if action.get("brightness_pct") is not None:
                                    args["brightness_pct"] = action["brightness_pct"]
                            elif act_name == "power_off" or state == "off":
                                args["action"] = "turn_off"
                            else:
                                args["action"] = "turn_on"
                                if action.get("brightness_pct") is not None:
                                    args["brightness_pct"] = action["brightness_pct"]
                        else:
                            # Ventilador
                            args = {"device_type": "fan", "target_room": target_room}
                            if act_name == "turn_on_light":
                                args = {"device_type": "light", "action": "turn_on", "target_room": target_room}
                            elif act_name == "turn_off_light":
                                args = {"device_type": "light", "action": "turn_off", "target_room": target_room}
                            elif act_name == "turn_off_all":
                                args = {"device_name": "desligar", "action": "turn_off", "target_room": target_room}
                            elif act_name == "ventilation":
                                args = {"device_type": "ventilation", "action": "turn_on", "target_room": target_room}
                            elif act_name == "exhaustion":
                                args = {"device_type": "exhaust", "action": "turn_on", "target_room": target_room}
                            elif act_name == "power_off" or action.get("speed") == "off" or state == "off":
                                args["action"] = "turn_off"
                            elif act_name and act_name.startswith("set_speed_"):
                                spd = act_name.split("_")[-1]
                                args["action"] = "turn_on"
                                args["device_name"] = f"ventilador {spd}"
                            elif action.get("speed"):
                                args["action"] = "turn_on"
                                args["device_name"] = f"ventilador {action.get('speed')}"
                            else:
                                args["action"] = "turn_on"
                                args["device_name"] = "ventilador 3"

                        await asyncio.to_thread(skill.execute_tool, args, context)
                        
                    elif device_type == "tv":
                        from core.brain.skills.tv_skill import TVSkill
                        skill = TVSkill()
                        args = {
                            "action": action.get("action") or ("power_off" if action.get("state") == "off" else "power_on"),
                            "target_room": action.get("location") or routine.room_id
                        }
                        if args["action"] == "open_app":
                            args["app_name"] = action.get("app_name") or "Netflix"
                        await asyncio.to_thread(skill.execute_tool, args, context)
                        
                    elif device_type == "tts":
                        content = (action.get("content") or "").strip()
                        if content:
                            tts_parts.append(content)
                        
                    elif device_type == "command":
                        router = get_router()
                        txt = await asyncio.to_thread(router.process, action.get("text", ""), context)
                        if txt and txt != "Ok.":
                            tts_parts.append(txt)
                            
                response_text = " ".join(tts_parts)
                if not response_text.strip():
                    response_text = ""
            except Exception as e:
                logger.error(f"Erro ao processar multi_action: {e}")

        # Notificação opcional no WhatsApp
        if getattr(routine, "notify_whatsapp", False):
            try:
                from core.services import whatsapp_notifier as wa
                wa_body = response_text.strip() or f"Rotina '{routine.name}' executada."
                wa.send_to_residents(db, f"⏰ *{routine.name}*\n{wa_body}", category="commands")
            except Exception as e:
                logger.error(f"Erro ao enviar rotina '{routine.name}' no WhatsApp: {e}")
                
        if response_text or context["ws_tasks"]:
            devices = db.query(models.Device).filter(models.Device.room_id == routine.room_id).all()
            active_ids = list(manager.active_satellites.keys())
            target_ws = None
            for d in devices:
                if d.device_id in active_ids:
                    target_ws = manager.active_satellites[d.device_id]
                    break
            
            if target_ws:
                try:
                    if response_text:
                        filename = f"routine_{routine.id}_{int(time.time())}.wav"
                        temp_dir = os.path.join(os.getcwd(), "tmp")
                        os.makedirs(temp_dir, exist_ok=True)
                        output_filepath = os.path.join(temp_dir, filename)
                        
                        tts_engine = get_tts_engine()
                        await tts_engine.synthesize_wav(response_text, output_filepath)
                        
                        await target_ws.send_json({
                            "type": "play_audio",
                            "url": f"http://127.0.0.1:10001/api/audio/{filename}"
                        })
                        
                    for task in context["ws_tasks"]:
                        await target_ws.send_json(task["payload"])
                except Exception as e:
                    logger.error(f"Erro enviando wss de rotina: {e}")
    finally:
        db.close()
