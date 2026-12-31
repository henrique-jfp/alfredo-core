import logging
import threading
import unicodedata
from typing import Dict, Any, Optional
from core.brain.skills.base import Skill
from core.brain.memory import models

logger = logging.getLogger("alfredo.skills.find_phone")


def _norm(text: str) -> str:
    n = unicodedata.normalize("NFD", (text or "").lower().strip())
    return "".join(c for c in n if unicodedata.category(c) != "Mn")


class FindPhoneSkill(Skill):
    @property
    def name(self) -> str:
        return "FindPhoneSkill"

    def can_handle(self, intent: str, text: str) -> bool:
        return intent == "FIND_PHONE"

    @staticmethod
    def _resolve_resident(db, person_query: str, context: Dict[str, Any]) -> Optional[models.Resident]:
        residents = db.query(models.Resident).filter(
            models.Resident.is_active == True,
            models.Resident.ha_notify_service.isnot(None),
            models.Resident.ha_notify_service != "",
        ).all()
        if not residents:
            return None

        q = _norm(person_query)
        # Se pediu "meu celular" pelo WhatsApp, usa o remetente
        if not q or q in {"meu", "minha", "mim", "eu"}:
            sender_phone = context.get("sender_phone")
            if sender_phone:
                from core.services import whatsapp_notifier as wa
                res = wa.find_resident_by_phone(db, sender_phone)
                if res and getattr(res, "ha_notify_service", None):
                    return res

        if q:
            # Match exato ou por prefixo/apelido (ex: "nat" -> "Natasha")
            for res in residents:
                rname = _norm(res.name)
                if q == rname or rname.startswith(q) or q in rname:
                    return res
        return None

    def execute(self, text: str, context: Dict[str, Any]) -> str:
        res = self.execute_tool({"_text": text}, context)
        return res.get("direct_response", "Não consegui localizar o celular.")

    def execute_tool(self, kwargs: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        db = context.get("db")
        if not db:
            return {"error": "Sem acesso ao banco de dados", "direct_response": "Tive um problema para acessar os moradores."}

        person_query = (kwargs.get("person") or "").strip()
        raw_text = (kwargs.get("_text") or "").strip()

        resident = self._resolve_resident(db, person_query, context)
        if not resident and raw_text:
            # Tenta achar o nome de algum morador dentro da frase inteira
            all_res = db.query(models.Resident).filter(
                models.Resident.is_active == True,
                models.Resident.ha_notify_service.isnot(None),
                models.Resident.ha_notify_service != "",
            ).all()
            low_raw = _norm(raw_text)
            for r in all_res:
                rname = _norm(r.name)
                if rname in low_raw or (len(rname) >= 3 and rname[:3] in low_raw.split()):
                    resident = r
                    break

        if not resident:
            avail = db.query(models.Resident).filter(
                models.Resident.is_active == True,
                models.Resident.ha_notify_service.isnot(None),
                models.Resident.ha_notify_service != "",
            ).all()
            if not avail:
                return {
                    "status": "fail",
                    "direct_response": "Nenhum celular está vinculado ao Home Assistant no momento.",
                }
            names = " ou ".join(r.name for r in avail)
            return {
                "status": "need_person",
                "direct_response": f"De quem é o celular que você quer achar: {names}?",
            }

        from core.services.home_assistant import HomeAssistantManager
        ha = HomeAssistantManager()
        if not ha.is_configured():
            return {
                "status": "fail",
                "direct_response": "O Home Assistant não está configurado no servidor.",
            }

        svc = resident.ha_notify_service
        name = resident.name
        threading.Thread(
            target=ha.ring_phone_burst,
            args=(svc, name, 3, 3.0),
            daemon=True,
        ).start()

        logger.info(f"📱 [FIND_PHONE] Disparando 3 alertas altos para {name} ({svc})")
        return {
            "status": "success",
            "resident": name,
            "service": svc,
            "direct_response": f"Tocando o celular de {name} agora! Serão 3 alertas seguidos no volume máximo.",
        }
