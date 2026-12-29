import re
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Dict, Any, Optional
from core.brain.skills.base import Skill
from core.brain.memory import models

logger = logging.getLogger("alfredo.skills.timer")
SP_TZ = ZoneInfo("America/Sao_Paulo")


def format_duration_pt(seconds: int) -> str:
    """Formata segundos em português natural (ex: '1 hora e 30 minutos', '5 minutos', '45 segundos')."""
    seconds = max(1, int(seconds))
    hrs = seconds // 3600
    rem = seconds % 3600
    mins = rem // 60
    secs = rem % 60

    parts = []
    if hrs:
        parts.append(f"{hrs} hora{'s' if hrs > 1 else ''}")
    if mins:
        parts.append(f"{mins} minuto{'s' if mins > 1 else ''}")
    if secs and not hrs:
        parts.append(f"{secs} segundo{'s' if secs > 1 else ''}")

    if not parts:
        return f"{seconds} segundos"
    return " e ".join(parts)


class TimerSkill(Skill):
    @property
    def name(self) -> str:
        return "TimerSkill"

    def can_handle(self, intent: str, text: str) -> bool:
        return intent == "TIMER"

    def _extract_duration_or_absolute(self, text: str) -> int:
        """Extrai a duração em segundos (relativo) ou calcula diferença até horário (absoluto)."""
        text_lower = text.lower()

        text_num = {
            "um": 1, "uma": 1, "dois": 2, "duas": 2, "três": 3, "tres": 3,
            "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9,
            "dez": 10, "onze": 11, "doze": 12, "treze": 13, "catorze": 14, "quatorze": 14,
            "quinze": 15, "dezesseis": 16, "dezessete": 17, "dezoito": 18, "dezenove": 19,
            "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60,
            "setenta": 70, "oitenta": 80, "noventa": 90, "cem": 100, "cento": 100,
        }

        # 1. Horas absolutas (ex: "alarme para as 8 horas", "me acorde às 7h30")
        is_alarm_intent = (
            "alarme" in text_lower or "acorde" in text_lower or "desperte" in text_lower or
            "despertador" in text_lower or "acordar" in text_lower or "às" in text_lower or
            bool(re.search(r'\b(?:as|para as|pras?)\s+\d+', text_lower))
        )
        if is_alarm_intent and "daqui a" not in text_lower:
            match = re.search(r'(?:às|as|para as|pras?)\s+(\d{1,2})(?:\s*[h:](\d{1,2}))?(?:\s*horas?|h|da manhã|da tarde|da noite)?', text_lower)
            if match:
                target_hour = int(match.group(1))
                target_minute = int(match.group(2)) if match.group(2) else 0
                if ("tarde" in text_lower or "noite" in text_lower) and target_hour < 12:
                    target_hour += 12
                if 0 <= target_hour <= 23 and 0 <= target_minute <= 59:
                    now = datetime.now(SP_TZ)
                    target_time = now.replace(hour=target_hour, minute=target_minute, second=0, microsecond=0)
                    if "amanhã" in text_lower or "amanha" in text_lower or target_time <= now:
                        target_time += timedelta(days=1)
                    return int((target_time - now).total_seconds())

        # 2. Formas compostas ("1 hora e meia", "2 horas e 15 minutos", "meia hora")
        m_hmeia = re.search(r'\b(\d+)\s*horas?\s+e\s+meia\b', text_lower)
        if m_hmeia:
            return int(m_hmeia.group(1)) * 3600 + 1800

        m_mmeio = re.search(r'\b(\d+)\s*minutos?\s+e\s+meio\b', text_lower)
        if m_mmeio:
            return int(m_mmeio.group(1)) * 60 + 30

        m_hm = re.search(r'\b(\d+)\s*(?:horas?|h)\s*(?:e\s*)?(\d+)\s*(?:minutos?|min|m)?\b', text_lower)
        if m_hm:
            return int(m_hm.group(1)) * 3600 + int(m_hm.group(2)) * 60

        if re.search(r'\bmeia\s+hora\b', text_lower):
            return 1800
        if re.search(r'\bmeio\s+minuto\b', text_lower):
            return 30

        # 3. Captura relativa simples
        number = 0
        tens_order = ["vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa"]
        comp_match = re.search(
            r'\b(' + '|'.join(tens_order) + r')\s+e\s+(' + '|'.join(
                [w for w in text_num if text_num[w] < 10]
            ) + r')\b',
            text_lower,
        )
        if comp_match:
            number = text_num[comp_match.group(1)] + text_num[comp_match.group(2)]

        if number == 0:
            digit_match = re.search(r'(\d+)', text_lower)
            if digit_match:
                number = int(digit_match.group(1))

        if number == 0:
            for word, val in sorted(text_num.items(), key=lambda x: -len(x[0])):
                if re.search(rf'\b{word}\b', text_lower):
                    number = val
                    break

        if number == 0:
            return 0

        if "segundo" in text_lower:
            return number
        if "hora" in text_lower:
            return number * 3600
        return number * 60

    def _extract_message(self, text: str) -> Optional[str]:
        """Extrai a mensagem do lembrete, se houver."""
        text_lower = text.lower()
        match = re.search(r'(?:lembra de|lembre de|lembrar de|lembrete de)\s+(.*?)(?:\s+(?:daqui a|em|às|as|para as|amanhã|amanha)\b|$)', text_lower)
        if match:
            return match.group(1).strip()
        return None

    def _resolve_notification_defaults(self, kwargs: Dict[str, Any], context: Dict[str, Any], default_room: str):
        """Resolve sala, WhatsApp, ligação e telefone de notificação respeitando a origem (voz vs WhatsApp)."""
        is_from_wa = context.get("source") == "whatsapp"
        target_room = (kwargs.get("target_room") or "").strip()

        if target_room.lower() == "all":
            final_room_id = "all"
        elif target_room:
            final_room_id = target_room
        elif is_from_wa:
            # Timers criados pelo WhatsApp tocam em todos os satélites conectados (ex: Sala)
            # em vez de ficar presos num quarto sem satélite.
            final_room_id = "all"
        else:
            final_room_id = default_room

        notify_wa = bool(kwargs.get("notify_whatsapp", False)) or bool(kwargs.get("call_whatsapp", False)) or is_from_wa
        # Se criado pelo WhatsApp ou se o usuário pediu aviso/ligação no WhatsApp, ativa também a ligação de alerta
        call_wa = bool(kwargs.get("call_whatsapp", False)) or bool(kwargs.get("notify_whatsapp", False)) or is_from_wa
        notify_phone = context.get("sender_phone") if is_from_wa else None
        return final_room_id, notify_wa, call_wa, notify_phone

    def execute(self, text: str, context: Dict[str, Any]) -> str:
        db = context.get("db")
        room_id = context.get("room_id")
        text_lower = text.lower()

        if not db or not room_id:
            logger.error("Contexto sem DB ou room_id na TimerSkill")
            return "Desculpe, não consegui acessar o banco de dados para criar o temporizador."

        if "quais" in text_lower and any(w in text_lower for w in ("lembrete", "timer", "alarme")):
            res = self.execute_tool({"action": "list"}, context)
            return res.get("direct_response", "Você não tem nenhum timer ativo.")

        if any(w in text_lower for w in ("soneca", "adiar", "adia")):
            dur = self._extract_duration_or_absolute(text) or 300
            res = self.execute_tool({"action": "snooze", "duration_seconds": dur}, context)
            return res.get("direct_response", "Soneca configurada.")

        cancel_keywords = ["cancela", "cancelar", "para", "parar", "remove", "remover", "deleta", "deletar"]
        target_keywords = ["timer", "alarme", "lembrete", "cronômetro", "cronometro", "temporizador"]
        if any(w in text_lower for w in cancel_keywords) and any(w in text_lower for w in target_keywords):
            cancel_all = "todos" in text_lower or "tudo" in text_lower
            res = self.execute_tool({"action": "delete", "cancel_all": cancel_all, "message": text_lower}, context)
            return res.get("direct_response") or res.get("error") or "Nenhum timer ativo para cancelar."

        duration_seconds = self._extract_duration_or_absolute(text)
        if duration_seconds == 0:
            logger.warning(f"Não foi possível extrair a duração do texto: '{text}'")
            return "Desculpe, não consegui ouvir bem o horário ou tempo. De quantos minutos você precisa ou para que horas?"

        reminder_msg = self._extract_message(text) or ""
        is_alarm = any(w in text_lower for w in ("alarme", "acorde", "desperte", "despertador", "às"))
        notify_wa = any(w in text_lower for w in ("whatsapp", "zap", "wpp", "me liga", "ligação", "ligacao"))
        target_room = "all" if any(p in text_lower for p in ("casa toda", "todos os cômodos", "todos os comodos")) else ""

        final_room_id, notify_wa_final, call_wa_final, notify_phone = self._resolve_notification_defaults(
            {"notify_whatsapp": notify_wa, "call_whatsapp": notify_wa, "target_room": target_room}, context, room_id
        )

        expires_at = datetime.now(timezone.utc) + timedelta(seconds=duration_seconds)
        new_timer = models.Timer(
            room_id=final_room_id,
            duration_seconds=duration_seconds,
            expires_at=expires_at,
            message=reminder_msg or None,
            timer_type="alarm" if is_alarm else "timer",
            notify_whatsapp=notify_wa_final,
            call_whatsapp=call_wa_final,
            notify_phone=notify_phone,
            is_active=True,
        )
        db.add(new_timer)
        db.commit()

        from core.services.scheduler import wakeup_scheduler
        wakeup_scheduler()

        ws_tasks = context.get("ws_tasks")
        device_id = context.get("device_id")
        if ws_tasks is not None and device_id:
            ws_tasks.append({
                "device_id": device_id,
                "payload": {
                    "type": "timer_start",
                    "duration_seconds": duration_seconds,
                    "message": reminder_msg or "Timer iniciado",
                },
            })

        logger.info(f"Timer criado para {final_room_id} (Duração: {duration_seconds}s, WA={notify_wa_final})")

        if reminder_msg:
            return f"Combinado! Vou te lembrar de {reminder_msg} em {format_duration_pt(duration_seconds)}."
        if is_alarm:
            target_dt = expires_at.astimezone(SP_TZ)
            return f"Entendido, alarme configurado para {target_dt.strftime('%H:%M')}."
        return f"Entendido, timer de {format_duration_pt(duration_seconds)} iniciado."

    def execute_tool(self, kwargs: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        db = context.get("db")
        room_id = context.get("room_id")

        if not db or not room_id:
            return {"error": "Sem contexto de banco ou sala"}

        # Suporte a processamento em lote (vindo do roteador rápido)
        if "actions" in kwargs:
            responses = []
            for act in kwargs["actions"]:
                res = self.execute_tool(act, context)
                if "direct_response" in res:
                    responses.append(res["direct_response"])
            return {
                "direct_response": " ".join(responses) if responses else "Feito.",
                "status": "success",
            }

        action = kwargs.get("action")

        if action == "list":
            timers = db.query(models.Timer).filter(
                models.Timer.is_active == True,
                models.Timer.room_id.in_([room_id, "all"]),
            ).order_by(models.Timer.expires_at.asc()).all()
            if not timers:
                # Também checa se há timers ativos em outras salas (ex: criados via Dashboard)
                timers = db.query(models.Timer).filter(
                    models.Timer.is_active == True
                ).order_by(models.Timer.expires_at.asc()).all()
            if not timers:
                return {"direct_response": "Você não tem nenhum timer ou alarme ativo.", "status": "success"}

            now_utc = datetime.now(timezone.utc)
            items_desc = []
            active_data = []
            for t in timers:
                exp = t.expires_at if t.expires_at.tzinfo else t.expires_at.replace(tzinfo=timezone.utc)
                rem_sec = max(0, int((exp - now_utc).total_seconds()))
                active_data.append({
                    "id": t.id,
                    "type": t.timer_type,
                    "message": t.message,
                    "expires_in_seconds": rem_sec,
                    "notify_whatsapp": bool(getattr(t, "notify_whatsapp", False)),
                })
                if t.timer_type == "alarm":
                    hora = exp.astimezone(SP_TZ).strftime("%H:%M")
                    lbl = f" ({t.message})" if t.message else ""
                    items_desc.append(f"alarme às {hora}{lbl}")
                else:
                    lbl = f" de {t.message}" if t.message else ""
                    items_desc.append(f"timer{lbl} (faltam {format_duration_pt(rem_sec)})")

            return {
                "active_timers": active_data,
                "direct_response": f"Você tem {len(timers)} ativo{'s' if len(timers) > 1 else ''}: " + ", ".join(items_desc) + ".",
                "status": "success",
            }

        if action == "delete":
            timer_id = kwargs.get("timer_id")
            cancel_all = bool(kwargs.get("cancel_all", False))
            label_query = (kwargs.get("label") or kwargs.get("message") or "").strip().lower()

            timers = db.query(models.Timer).filter(
                models.Timer.is_active == True
            ).order_by(models.Timer.expires_at.desc()).all()
            if not timers:
                return {"direct_response": "Você não tem nenhum timer ou alarme ativo para cancelar.", "status": "success"}

            if cancel_all:
                count = len(timers)
                for t in timers:
                    t.is_active = False
                db.commit()
                return {"direct_response": f"Pronto, cancelei todos os {count} timers e alarmes ativos.", "status": "success"}

            found = None
            if timer_id is not None:
                for t in timers:
                    if t.id == timer_id:
                        found = t
                        break
            elif label_query:
                for t in timers:
                    if t.message and (label_query in t.message.lower() or t.message.lower() in label_query):
                        found = t
                        break

            if not found:
                found = timers[0]

            found.is_active = False
            db.commit()
            label = found.message or ("alarme" if found.timer_type == "alarm" else "timer")
            return {"direct_response": f"OK, {label} cancelado.", "status": "success"}

        if action == "snooze":
            dur = int(kwargs.get("duration_seconds") or kwargs.get("duration") or 300)
            dur = max(30, dur)

            # Tenta herdar o rótulo/tipo do último alarme/timer recente
            last_timer = db.query(models.Timer).order_by(models.Timer.expires_at.desc()).first()
            snooze_msg = f"Soneca: {last_timer.message}" if (last_timer and last_timer.message and not last_timer.message.startswith("Soneca:")) else (last_timer.message if last_timer and last_timer.message else "Soneca")
            snooze_type = last_timer.timer_type if last_timer else "alarm"

            final_room_id, notify_wa_final, call_wa_final, notify_phone = self._resolve_notification_defaults(kwargs, context, room_id)
            if last_timer and getattr(last_timer, "notify_whatsapp", False):
                notify_wa_final = True
                notify_phone = notify_phone or getattr(last_timer, "notify_phone", None)
            if last_timer and getattr(last_timer, "call_whatsapp", False):
                call_wa_final = True

            expires_at = datetime.now(timezone.utc) + timedelta(seconds=dur)
            new_timer = models.Timer(
                room_id=final_room_id,
                duration_seconds=dur,
                expires_at=expires_at,
                message=snooze_msg,
                timer_type=snooze_type,
                notify_whatsapp=notify_wa_final,
                call_whatsapp=call_wa_final,
                notify_phone=notify_phone,
                is_active=True,
            )
            db.add(new_timer)
            db.commit()

            from core.services.scheduler import wakeup_scheduler
            wakeup_scheduler()

            return {
                "status": "success",
                "type": snooze_type,
                "duration_seconds": dur,
                "message": snooze_msg,
                "direct_response": f"Soneca ativada! Vou te avisar novamente em {format_duration_pt(dur)}.",
            }

        if action == "create":
            dur = kwargs.get("duration_seconds") or kwargs.get("duration")
            target = kwargs.get("target_hour")
            msg = (kwargs.get("message") or kwargs.get("label") or "").strip()

            final_room_id, notify_wa_final, call_wa_final, notify_phone = self._resolve_notification_defaults(kwargs, context, room_id)
            now_sp = datetime.now(SP_TZ)

            if dur is not None:
                duration_seconds = int(dur)
                is_alarm = False
                expires_at = datetime.now(timezone.utc) + timedelta(seconds=duration_seconds)
            elif target is not None:
                is_alarm = True
                target_hour = int(float(target))
                target_minute = int(float(kwargs.get("target_minute", 0)))
                target_time = now_sp.replace(hour=target_hour, minute=target_minute, second=0, microsecond=0)
                if target_time <= now_sp:
                    target_time += timedelta(days=1)
                duration_seconds = int((target_time - now_sp).total_seconds())
                expires_at = target_time.astimezone(timezone.utc)
            else:
                return {"error": "Faltam parâmetros de tempo"}

            new_timer = models.Timer(
                room_id=final_room_id,
                duration_seconds=duration_seconds,
                expires_at=expires_at,
                message=msg or None,
                timer_type="alarm" if is_alarm else "timer",
                notify_whatsapp=notify_wa_final,
                call_whatsapp=call_wa_final,
                notify_phone=notify_phone,
                is_active=True,
            )
            db.add(new_timer)
            db.commit()

            from core.services.scheduler import wakeup_scheduler
            wakeup_scheduler()

            ws_tasks = context.get("ws_tasks")
            device_id = context.get("device_id")
            if ws_tasks is not None and device_id:
                ws_tasks.append({
                    "device_id": device_id,
                    "payload": {
                        "type": "timer_start",
                        "duration_seconds": duration_seconds,
                        "message": msg or "Timer iniciado",
                    },
                })

            dur_str = format_duration_pt(duration_seconds)
            wa_suffix = " (também vou avisar no WhatsApp)" if notify_wa_final and context.get("source") != "whatsapp" else ""
            if is_alarm:
                hora = expires_at.astimezone(SP_TZ).strftime("%H:%M")
                lbl_part = f" para {msg}" if msg else ""
                direct = f"Alarme configurado para {hora}{lbl_part}{wa_suffix}."
            elif msg:
                direct = f"Combinado, timer de {dur_str} para {msg} iniciado{wa_suffix}."
            else:
                direct = f"Timer de {dur_str} iniciado{wa_suffix}."

            return {
                "status": "success",
                "type": "alarm" if is_alarm else "timer",
                "duration_seconds": duration_seconds,
                "message": msg,
                "notify_whatsapp": notify_wa_final,
                "direct_response": direct,
            }

        return {"error": f"Ação desconhecida: {action}"}
