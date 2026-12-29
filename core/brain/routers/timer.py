import re
from typing import List, Dict, Any, Optional
from core.brain.semantic_router import Route

# Palavras/expressões que confirmam intenção real de criar um timer/alarme/lembrete.
# Evita falsos positivos como "a série tem 50 minutos", "dormi 6 horas", "falta 10 minutos?".
_TIMER_TRIGGER_RE = re.compile(
    r'\b('
    r'timer|temporizador|cronometro|cronômetro|alarme|despertador|lembrete|'
    r'daqui\s+a|daqui\s+há|'
    r'me\s+avis[ae]|avis[ae]r?\s+(?:me\s+)?(?:em|daqui)|'
    r'me\s+lembr[ae]|lembr[ae]r?\s+(?:me\s+)?(?:de|em|daqui)|'
    r'(?:coloca|coloque|colocar|cria|crie|criar|marca|marque|marcar|'
    r'define|defina|definir|inicia|inicie|iniciar|poe|põe|bota|bote|'
    r'conta|conte|dispara|dispare|programa|programe|agenda|agende)\b'
    r')\b',
    re.IGNORECASE,
)

# Perguntas ou frases narrativas que NÃO são criação de timer (a menos que tenham palavra explícita de timer)
_NON_TIMER_EXCLUSION_RE = re.compile(
    r'^\s*(?:quanto|quantos|quantas|qual|quais|quando|onde|por\s+que|porque|'
    r'como|que\s+horas|eu\s+dormi|dormi|fiquei|demora|dura|tem\s+\d+)\b',
    re.IGNORECASE,
)

_CANCEL_RE = re.compile(
    r'\b(cancela|cancelar|cancele|para|parar|pare|remove|remover|remova|deleta|deletar|delete|apaga|apagar|desliga|desligar)\b'
    r'.*?\b(todos?\s+os?\s+)?(timer|timers|temporizador|temporizadores|cronometro|cronômetro|alarme|alarmes|despertador|lembrete|lembretes)\b',
    re.IGNORECASE,
)

_SNOOZE_RE = re.compile(
    r'\b(soneca|adia|adiar|adie|mais\s+\d+\s*(?:minuto|minutos|min))\b',
    re.IGNORECASE,
)

_WHATSAPP_RE = re.compile(r'\b(whatsapp|zap|wpp)\b', re.IGNORECASE)
_CALL_RE = re.compile(r'\b(me\s+lig[ae]|lig[ae]r?\s+(?:no|pelo|via)?\s*(?:whatsapp|zap|wpp|celular)?|liga[cç][aã]o)\b', re.IGNORECASE)
_ALL_ROOMS_RE = re.compile(r'\b(casa\s+toda|todos\s+os\s+c[oô]modos|todos\s+os\s+sat[eé]lites|em\s+todo\s+lugar)\b', re.IGNORECASE)

# Captura durações compostas e simples:
# - "1 hora e meia" / "2 horas e meia"
# - "1 hora e 30 minutos" / "1h30" / "1h 20m"
# - "meia hora" / "meio minuto"
# - "5 minutos" / "30 segundos" / "2 horas"
_DURATION_RE = re.compile(
    r'(?:'
    r'(?P<h_meia>\d+)\s*horas?\s+e\s+meia\b|'
    r'(?P<m_meio>\d+)\s*minutos?\s+e\s+meio\b|'
    r'(?P<h_comp>\d+)\s*(?:horas?|h)\s*(?:e\s*)?(?P<m_comp>\d+)\s*(?:minutos?|min|m)?\b|'
    r'\b(?P<meia_h>meia\s+hora)\b|'
    r'\b(?P<meio_m>meio\s+minuto)\b|'
    r'\b(?P<val>\d+)\s*(?P<unit>horas?|h|minutos?|min|segundos?|seg|s)\b'
    r')',
    re.IGNORECASE,
)


def _match_to_seconds(m: re.Match) -> int:
    if m.group('h_meia'):
        return int(m.group('h_meia')) * 3600 + 1800
    if m.group('m_meio'):
        return int(m.group('m_meio')) * 60 + 30
    if m.group('h_comp') and m.group('m_comp'):
        return int(m.group('h_comp')) * 3600 + int(m.group('m_comp')) * 60
    if m.group('meia_h'):
        return 1800
    if m.group('meio_m'):
        return 30
    val = int(m.group('val'))
    unit = m.group('unit').lower()
    if unit.startswith('h'):
        return val * 3600
    if unit.startswith('m'):
        return val * 60
    return val


def parse_timers(text: str) -> Optional[List[Dict[str, Any]]]:
    """
    Extração rápida e segura de ações de timer/alarme:
    - Cancelar timer/alarme ("cancela o timer do ovo", "cancela todos os alarmes")
    - Soneca ("soneca", "soneca de 10 minutos", "mais 5 minutos")
    - Criar um ou vários timers ("timer de 1 hora e meia para o bolo", "me avisa em 5 minutos para o ovo e 10 minutos para o arroz")
    Exige gatilho explícito de intenção para evitar falsos positivos em frases comuns.
    """
    t = text.strip()
    if not t:
        return None

    # 1. Cancelamento rápido
    cancel_match = _CANCEL_RE.search(t)
    if cancel_match:
        cancel_all = bool(cancel_match.group(2))
        # Tenta extrair o rótulo após "timer/alarme de/do/da/para"
        label = ""
        if not cancel_all:
            lbl_m = re.search(
                r'\b(?:timer|temporizador|cron[oô]metro|alarme|despertador|lembrete)\s+(?:d[eao]s?\s+|para\s+|pra\s+)?(.+)$',
                t,
                re.IGNORECASE,
            )
            if lbl_m:
                label = lbl_m.group(1).strip(" .!?")
        return [{
            "action": "delete",
            "cancel_all": cancel_all,
            "label": label,
        }]

    # 2. Soneca ("soneca", "soneca de 10 minutos", "mais 5 minutos")
    if _SNOOZE_RE.search(t):
        dur_m = _DURATION_RE.search(t)
        seconds = _match_to_seconds(dur_m) if dur_m else 300
        return [{
            "action": "snooze",
            "duration": max(30, seconds),
        }]

    # 3. Criação de timer — EXIGE gatilho explícito!
    # Se for pergunta/frase narrativa sem palavra explícita de timer, ignora (deixa a IA responder).
    if not _TIMER_TRIGGER_RE.search(t):
        return None
    if _NON_TIMER_EXCLUSION_RE.search(t) and not re.search(r'\b(timer|temporizador|cron[oô]metro|alarme|despertador)\b', t, re.IGNORECASE):
        return None

    # Se for alarme com horário absoluto ("alarme para as 7h30", "me acorde às 8 horas"),
    # deixa cair na TimerSkill / LLM que trata fuso e horários absolutos com precisão.
    if re.search(r'\b(?:às|as|para\s+as|pras?)\s+\d{1,2}(?:[:h]\d{2})?\b', t, re.IGNORECASE) and not re.search(r'\bdaqui\s+a\b', t, re.IGNORECASE):
        return None

    # Se a frase usa referência anafórica ("me lembre de novo", "avisa novamente") com contexto antes,
    # deixa a IA extrair o motivo real da frase (ex: "acabei de botar o matheus para mamar, me lembre de novo em 3 horas").
    if re.search(r'\b(?:de\s+novo|novamente)\b', t, re.IGNORECASE):
        return None

    matches = list(_DURATION_RE.finditer(t))
    if not matches:
        return None

    notify_wa = bool(_WHATSAPP_RE.search(t)) or bool(_CALL_RE.search(t))
    call_wa = bool(_WHATSAPP_RE.search(t)) or bool(_CALL_RE.search(t))
    target_room = "all" if _ALL_ROOMS_RE.search(t) else ""

    actions: List[Dict[str, Any]] = []
    for idx, match in enumerate(matches):
        seconds = _match_to_seconds(match)
        if seconds <= 0:
            continue

        # Extrai o rótulo entre o fim deste match e o início do próximo (ou fim da frase)
        seg_start = match.end()
        seg_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(t)
        segment = t[seg_start:seg_end]

        label = ""
        label_match = re.search(r'^\s*(?:para|pra|de|sobre|que)\s+(.+?)(?:\s*(?:,|e\s+daqui|e\s+em|e\s+outro|e\s+mais|e)\s*$|$)', segment, re.IGNORECASE)
        if label_match:
            label = label_match.group(1).strip(" .!?,")
            # Remove menções de canal/cômodo do rótulo
            label = re.sub(r'\b(?:no|pelo|via)\s+(?:whatsapp|zap|wpp)\b', '', label, flags=re.IGNORECASE).strip(" .!?,")
            label = re.sub(r'\b(?:na\s+casa\s+toda|em\s+todos\s+os\s+c[oô]modos)\b', '', label, flags=re.IGNORECASE).strip(" .!?,")

        # Se não encontrou rótulo depois, tenta antes ("me lembra de tirar o bolo em 5 minutos")
        if not label and len(matches) == 1:
            before = t[:match.start()]
            pre_match = re.search(r'\b(?:lembr[ae]r?\s+de|avis[ae]r?\s+(?:para|pra|de|que))\s+(.+?)(?:\s+(?:daqui\s+a|em)\s*$|$)', before, re.IGNORECASE)
            if pre_match:
                label = pre_match.group(1).strip(" .!?,")

        action_item: Dict[str, Any] = {
            "action": "create",
            "duration": seconds,
            "label": label,
        }
        if notify_wa:
            action_item["notify_whatsapp"] = True
        if call_wa:
            action_item["call_whatsapp"] = True
        if target_room:
            action_item["target_room"] = target_room
        actions.append(action_item)

    return actions if actions else None


ROUTES = [
    Route(re.compile(r'.*'), "manage_timer", {}, None, True, custom_parser=parse_timers)
]
