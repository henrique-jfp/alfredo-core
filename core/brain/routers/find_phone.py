import re
from typing import Optional, Dict, Any, List
from core.brain.semantic_router import Route


def parse_find_phone(text: str) -> Optional[List[Dict[str, Any]]]:
    """
    Roteador rápido (<5ms) para localizar celular perdido:
    - "achar celular da natasha" / "acha o celular do henrique"
    - "cadê o celular da nat" / "onde está o telefone do henrique"
    - "faz o celular da natasha tocar" / "tocar meu celular"
    """
    t = (text or "").strip()
    if not t:
        return None

    has_phone = bool(re.search(r'\b(celular|telefone|iphone|samsung|aparelho)\b', t, re.IGNORECASE))
    has_find_intent = bool(re.search(
        r'\b(ach[ae]r?|encontr[ae]r?|procur[ae]r?|cad[eê]|onde\s+(?:est[aá]|ta|t[aá]|deixei|ficou)|'
        r'toc[ae]r?|dispar[ae]r?|faz(?:er)?\s+.*?\s+tocar|cham[ae]r?)\b',
        t,
        re.IGNORECASE,
    ))

    if not (has_phone and has_find_intent):
        return None

    # Extrai o dono: "... celular do/da <nome>" ou "meu celular"
    person = ""
    m_owner = re.search(
        r'\b(?:celular|telefone|iphone|samsung|aparelho)\s+(?:d[eao]\s+)?([a-zA-ZÀ-ÿ]+)\b',
        t,
        re.IGNORECASE,
    )
    if m_owner:
        cand = m_owner.group(1).strip()
        if cand.lower() not in {"tocar", "aqui", "agora", "perdido", "sumiu", "por", "favor"}:
            person = cand
    elif re.search(r'\bmeu\s+(?:celular|telefone|iphone|samsung|aparelho)\b', t, re.IGNORECASE):
        person = "meu"

    return [{"person": person}]


ROUTES = [
    Route(re.compile(r'.*'), "find_phone", {}, None, False, custom_parser=parse_find_phone)
]
