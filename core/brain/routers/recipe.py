import re
from typing import Any, Dict, List, Optional

from core.brain.semantic_router import Route


def _parse_recipe_nav(text: str) -> Optional[List[Dict[str, Any]]]:
    """
    Parser rápido para navegação durante uma sessão ativa de receita.
    O Router só aceita este match quando há sessão `manage_recipe` ativa.
    """
    t = re.sub(r"^(alexa?|alfredo?|ok google|hey google|ei google)\b[,.]?\s*", "", text.strip().lower())
    t = re.sub(r"[?!.,;]+$", "", t).strip()

    if re.fullmatch(r"(?:qual\s+(?:e|eh)\s+o\s+)?(?:proximo\s+passo|proximo|avanca(?:r)?(?:\s+passo)?|e\s+agora|qual\s+o\s+proximo(?:\s+passo)?|pode\s+continuar)", t):
        return [{"action": "next_step", "query": ""}]

    if re.fullmatch(r"(?:passo\s+anterior|volta(?:r)?(?:\s+um\s+passo|\s+passo|\s+pro\s+anterior)?|anterior)", t):
        return [{"action": "prev_step", "query": ""}]

    if re.fullmatch(r"(?:repete(?:\s+o\s+passo|\s+esse\s+passo)?|nao\s+entendi|fala\s+de\s+novo|pode\s+repetir(?:\s+o\s+passo)?)", t):
        return [{"action": "repeat_step", "query": ""}]

    if re.fullmatch(r"(?:quais\s+(?:sao\s+)?os\s+ingredientes|ingredientes|ler\s+ingredientes|lista\s+de\s+ingredientes)", t):
        return [{"action": "ingredients", "query": ""}]

    if re.fullmatch(r"(?:terminei(?:\s+a\s+receita)?|acabei(?:\s+a\s+receita)?|encerr[ae](?:\s+a\s+receita)?|finaliz[ae](?:\s+a\s+receita)?|cancel[ae](?:\s+a\s+receita)?|parar\s+receita)", t):
        return [{"action": "finish", "query": ""}]

    return None


recipe_routes = [
    Route(
        pattern=r"^$",
        tool="manage_recipe",
        args={},
        custom_parser=_parse_recipe_nav,
    ),
]
