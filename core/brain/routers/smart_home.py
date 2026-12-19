"""
Rotas semânticas para controle de dispositivos inteligentes (luzes, ventiladores,
tomadas). Permite que comandos como "liga a luz da sala" sejam interceptados
em <5ms sem passar pelo Gemini (economizando ~3-5s e dependência de internet).

Usa `custom_parser` em vez de regex puro porque precisamos extrair o cômodo
da frase (named groups são ignorados em rotas não-batchable no semantic_router).

Ordem importa: o semantic router retorna na primeira rota que bater.

v2 – Data-driven: lê os cômodos de house_context.yaml (seção 'ambientes'),
     suporta velocidade de ventilador (1-6), ventilação/exaustão, desligar
     tudo, múltiplos sinônimos de ação, e múltiplos dispositivos na mesma
     frase ("liga a luz e o ventilador da sala").
"""
import re
import logging
import pathlib
import yaml
from core.brain.semantic_router import Route, normalize

logger = logging.getLogger("alfredo.smart_home_router")

# ═══════════════════════════════════════════════════════════════════════════
# CARREGAMENTO DE CÔMODOS A PARTIR DO YAML (data-driven)
# ═══════════════════════════════════════════════════════════════════════════

_YAML_PATH = pathlib.Path(__file__).resolve().parents[3] / "house" / "house_context.yaml"


def _load_ambientes() -> list[tuple[list[str], str, str]]:
    """Retorna [(nomes_falados, room_id, scene_prefix), …] ordenados
    do mais específico (mais palavras no nome) para o mais genérico,
    garantindo que "quarto da laura" case antes de "quarto" sozinho."""
    try:
        with open(_YAML_PATH, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        ambientes = data.get("ambientes", [])
    except Exception as e:
        logger.error(f"Falha ao carregar ambientes de {_YAML_PATH}: {e}")
        ambientes = []

    result = []
    for amb in ambientes:
        room_id = amb["id"]
        names = [normalize(n) for n in amb.get("names", [])]
        prefix = amb.get("scene_prefix", "")
        result.append((names, room_id, prefix))

    # Ordena: nomes mais longos primeiro (evita "sala" casar antes de "sala de jantar")
    result.sort(key=lambda x: -max((len(n) for n in x[0]), default=0))
    return result


# Carrega uma vez na importação (o YAML quase nunca muda em runtime)
_ROOM_MAP = _load_ambientes()


# ═══════════════════════════════════════════════════════════════════════════
# PALAVRAS-CHAVE (frozensets para lookup O(1))
# ═══════════════════════════════════════════════════════════════════════════

# Ações
_ACTIONS_ON = frozenset({
    "liga", "ligue", "ligar", "acende", "acenda", "acender", "ativa", "ative", "ativar",
    "ascende", "ascenda", "ascender", "abrir", "abre", "abra", "coloca", "colocar",
    "coloque", "bota", "bote", "botar", "poe", "ponha", "por",
})
_ACTIONS_ADJUST = frozenset({
    "deixa", "deixe", "deixar", "muda", "mude", "mudar", "troca", "troque", "trocar",
    "altera", "altere", "alterar", "ajusta", "ajuste", "ajustar",
    "define", "defina", "definir", "seta", "sete", "setar",
    "aumenta", "aumente", "aumentar", "sobe", "suba", "subir",
    "diminui", "diminua", "diminuir", "baixa", "baixe", "baixar",
    "abaixa", "abaixe", "abaixar", "reduz", "reduza", "reduzir",
    "clareia", "clareie", "clarear", "escurece", "escureca", "escurecer",
})
_ACTIONS_OFF = frozenset({
    "desliga", "desligue", "desligar", "apaga", "apague", "apagar",
    "desativa", "desative", "desativar", "fecha", "feche", "fechar",
    "tira", "tire", "tirar", "remove", "remova", "remover",
    "pare", "parar",
})
_WORDS_LIST_GUARD = frozenset({
    "lista", "listas", "adicionar", "adicione", "adiciona",
    "incluir", "inclua", "inclui", "anotar", "anote", "anota",
    "comprar", "compras", "criar", "cria", "crie",
})
_ACTIONS_TOGGLE = frozenset({"alterna", "alternar"})

# Dispositivos
_WORDS_LIGHT = frozenset({
    "luz", "luzes", "lampada", "lampadas", "luminaria", "luminarias",
    "iluminacao", "abajur",
})
_WORDS_BRIGHTNESS = frozenset({
    "brilho", "forca", "intensidade", "potencia", "luminosidade", "claridade",
})
_WORDS_FAN = frozenset({
    "ventilador", "ventiladores", "ventoinha", "ventoinhas",
})
_WORDS_VENTILATION = frozenset({"ventilacao", "ventilar"})
_WORDS_EXHAUST = frozenset({"exaustao", "exaustor", "exaustores"})
_WORDS_SWITCH = frozenset({"tomada", "tomadas", "interruptor"})
_WORDS_ALL = frozenset({"tudo", "todas", "todos"})
_WORDS_TV = frozenset({"tv", "televisao", "televisão"})

# Apps de TV suportados em comandos compostos ("liga a luz da sala, liga a tv e abre o netflix")
_TV_APPS: list[tuple[str, str]] = [
    ("samsung tv plus", "samsung tv plus"),
    ("claro tv+", "claro tv+"),
    ("claro tv", "claro tv+"),
    ("amazon prime", "prime video"),
    ("prime video", "prime video"),
    ("apple tv", "apple tv"),
    ("hbo max", "hbo max"),
    ("disney plus", "disney"),
    ("disney+", "disney"),
    ("paramount+", "paramount"),
    ("paramount", "paramount"),
    ("globo play", "globoplay"),
    ("globoplay", "globoplay"),
    ("stremio", "stremio"),
    ("moonlight", "moonlight"),
    ("xbox", "xbox"),
    ("netflix", "netflix"),
    ("youtube", "youtube"),
    ("spotify", "spotify"),
    ("disney", "disney"),
    ("prime", "prime"),
    ("hbo", "hbo"),
]
_ACTIONS_OPEN_APP = frozenset({"abre", "abri", "abrir", "abra", "coloca", "colocar", "coloque", "bota", "bote", "botar", "poe", "ponha", "por"})

# Mapa de velocidades faladas → número (1-6)
_SPEED_WORDS = {
    "1": "1", "um": "1", "uma": "1", "baixa": "1", "minima": "1", "minimo": "1",
    "2": "2", "dois": "2", "duas": "2",
    "3": "3", "tres": "3", "media": "3", "medio": "3",
    "4": "4", "quatro": "4",
    "5": "5", "cinco": "5", "alta": "5", "alto": "5",
    "6": "6", "seis": "6", "sexto": "6", "maxima": "6", "maximo": "6", "turbo": "6",
}

# Mapa de temperatura de cor (branco quente / neutro / frio) → Kelvin
# Ordenado do mais específico para o mais genérico (usa modo CCT nativo da lâmpada)
_COLOR_TEMP_MAP: list[tuple[str, int]] = [
    ("branco quente", 2700),
    ("branca quente", 2700),
    ("luz quente", 2700),
    ("branco neutro", 4000),
    ("branca neutra", 4000),
    ("luz neutra", 4000),
    ("luz do dia", 4500),
    ("branco frio", 6500),
    ("branca fria", 6500),
    ("branco gelo", 6500),
    ("luz fria", 6500),
    ("aconchegante", 2700),
    ("amarelada", 2700),
    ("amarelado", 2700),
    ("quente", 2700),
    ("morna", 2700),
    ("morno", 2700),
    ("neutra", 4000),
    ("neutro", 4000),
    ("natural", 4000),
    ("azulada", 6500),
    ("azulado", 6500),
    ("gelo", 6500),
    ("fria", 6500),
    ("frio", 6500),
    ("branco", 4500),
    ("branca", 4500),
]

# Mapa de cores faladas → RGB (para lâmpada RGB do escritório)
# Ordenado de nomes compostos para simples para evitar match parcial
_COLOR_MAP: list[tuple[str, list[int]]] = [
    ("azul claro", [100, 180, 255]),
    ("azul bebe", [137, 207, 240]),
    ("azul escuro", [0, 0, 140]),
    ("azul marinho", [0, 20, 120]),
    ("azul turquesa", [0, 206, 209]),
    ("verde claro", [120, 255, 120]),
    ("verde escuro", [0, 128, 0]),
    ("verde agua", [0, 255, 170]),
    ("verde limao", [170, 255, 0]),
    ("verde menta", [80, 255, 170]),
    ("vermelho escuro", [160, 0, 0]),
    ("rosa claro", [255, 180, 210]),
    ("rosa choque", [255, 0, 160]),
    ("azul", [0, 0, 255]),
    ("vermelho", [255, 0, 0]),
    ("vermelha", [255, 0, 0]),
    ("verde", [0, 255, 0]),
    ("amarelo", [255, 220, 0]),
    ("amarela", [255, 220, 0]),
    ("laranja", [255, 100, 0]),
    ("ambar", [255, 140, 20]),
    ("dourado", [255, 185, 15]),
    ("dourada", [255, 185, 15]),
    ("roxo", [140, 0, 255]),
    ("roxa", [140, 0, 255]),
    ("purpura", [140, 0, 255]),
    ("violeta", [170, 0, 255]),
    ("lilas", [190, 110, 255]),
    ("lavanda", [190, 110, 255]),
    ("indigo", [75, 0, 180]),
    ("anil", [75, 0, 180]),
    ("magenta", [255, 0, 160]),
    ("fucsia", [255, 0, 160]),
    ("pink", [255, 0, 160]),
    ("rosa", [255, 60, 150]),
    ("ciano", [0, 255, 255]),
    ("celeste", [0, 210, 255]),
    ("turquesa", [0, 210, 200]),
    ("menta", [80, 255, 170]),
    ("lima", [170, 255, 0]),
    ("limao", [170, 255, 0]),
    ("coral", [255, 100, 80]),
    ("salmao", [255, 115, 95]),
    ("pessego", [255, 170, 110]),
    ("vinho", [140, 0, 40]),
    ("bordo", [140, 0, 40]),
    ("rubi", [220, 20, 60]),
    ("carmesim", [220, 20, 60]),
    ("esmeralda", [0, 200, 100]),
    ("safira", [15, 82, 220]),
]
_WORDS_COLOR = frozenset({"cor", "cores", "colorir", "colorida", "colorido", "tom", "temperatura"})

# Números por extenso comuns para porcentagem de brilho
_PCT_WORDS = {
    "zero": 0, "cinco": 5, "dez": 10, "quinze": 15, "vinte": 20,
    "vinte e cinco": 25, "trinta": 30, "quarenta": 40, "cinquenta": 50,
    "sessenta": 60, "setenta": 70, "oitenta": 80, "noventa": 90, "cem": 100,
}

# Palavras qualitativas de intensidade de luz → porcentagem (0-100)
_BRIGHTNESS_PRESETS: list[tuple[str, int]] = [
    ("bem fraca", 10),
    ("bem fraco", 10),
    ("bem baixa", 10),
    ("bem baixo", 10),
    ("no minimo", 10),
    ("no maximo", 100),
    ("penumbra", 15),
    ("noturna", 10),
    ("noturno", 10),
    ("minimo", 10),
    ("minima", 10),
    ("fraca", 20),
    ("fraco", 20),
    ("baixa", 20),
    ("baixo", 20),
    ("metade", 50),
    ("meia luz", 50),
    ("media", 50),
    ("medio", 50),
    ("alta", 80),
    ("alto", 80),
    ("forte", 100),
    ("maximo", 100),
    ("maxima", 100),
    ("total", 100),
]


# ═══════════════════════════════════════════════════════════════════════════
# FUNÇÕES AUXILIARES
# ═══════════════════════════════════════════════════════════════════════════

def _has_word(text: str, word_or_phrase: str) -> bool:
    """Casa palavra/frase inteira (com \\b), não substring solta."""
    return re.search(rf"\b{re.escape(word_or_phrase)}\b", text) is not None


def _has_any(text: str, words: frozenset) -> bool:
    """True se texto contiver qualquer palavra do conjunto (match inteiro)."""
    for w in words:
        if _has_word(text, w):
            return True
    return False


def _extract_room(text: str) -> tuple[str, str] | None:
    """Extrai o cômodo do texto normalizado.
    Retorna (room_id, scene_prefix) ou None."""
    for names, room_id, prefix in _ROOM_MAP:
        for name in names:
            if _has_word(text, name):
                return room_id, prefix
    return None


def _extract_tv_app(text: str) -> str | None:
    """Extrai nome de app de TV mencionado na frase (ex: netflix, youtube, prime video)."""
    for phrase, canonical in _TV_APPS:
        if _has_word(text, phrase):
            return canonical
    return None


def _extract_speed(text: str) -> str | None:
    """Extrai velocidade do ventilador do texto.
    Retorna string "1"-"6" ou None.
    Aceita padrões como:
      - "ventilador no 3"
      - "ventilador velocidade alta"
      - "ventilador 3"
    """
    # Padrão 1: "no/na/velocidade/nivel N"
    m = re.search(r'(?:no|na|velocidade|nivel|nível)\s*(\w+)', text)
    if m:
        val = _SPEED_WORDS.get(m.group(1))
        if val:
            return val

    # Padrão 2: "ventilador N" (número direto depois de ventilador)
    m = re.search(r'ventilador(?:es)?\s+(\d)', text)
    if m:
        n = m.group(1)
        if n in "123456":
            return n

    # Padrão 3: palavras soltas de velocidade
    tokens = text.split()
    for tok in tokens:
        if tok in _SPEED_WORDS and tok not in {"um", "uma"}:  # "um" é muito ambíguo
            return _SPEED_WORDS[tok]

    return None


def _extract_color_temp(text: str) -> int | None:
    """Extrai temperatura de cor em Kelvin (quente / neutra / fria / branca / NNNN K).
    Retorna int (Kelvin, ex: 2700, 4000, 6500) ou None."""
    # Kelvin explícito: "2700k", "4000 kelvin", "6500 k"
    m = re.search(r"\b(\d{4})\s*(?:k|kelvin)\b", text)
    if m:
        kelvin = int(m.group(1))
        if 1500 <= kelvin <= 9000:
            return max(2700, min(6500, kelvin))

    for name, kelvin in _COLOR_TEMP_MAP:
        if _has_word(text, name):
            return kelvin
    return None


def _extract_color(text: str) -> list[int] | None:
    """Extrai cor RGB do texto.
    Aceita padrões como:
      - 'luz azul'
      - 'cor vermelha'
      - 'deixa a luz verde claro'
    Retorna [R, G, B] ou None.
    """
    for color_name, rgb in _COLOR_MAP:
        if _has_word(text, color_name):
            return rgb
    return None


def _pct_to_brightness(pct: int) -> int:
    """Converte porcentagem (0-100) para brightness do Home Assistant (0-255)."""
    pct = max(0, min(100, int(pct)))
    if pct == 0:
        return 0
    return max(1, round((pct / 100) * 255))


def _extract_brightness(text: str, allow_qualitative: bool = True) -> int | None:
    """Extrai brilho/força da luz do texto e retorna valor 0-255 (ou None).
    Aceita padrões como:
      - '50%', '30 por cento', '80 porcento'
      - 'brilho 40', 'forca 70', 'luz do escritorio em 60', 'luz quente 30'
      - 'cinquenta por cento', 'brilho trinta'
      - 'no maximo', 'no minimo', 'fraca', 'media', 'forte', 'penumbra'
    """
    # Remove Kelvin explícito (ex: "4000k") para não confundir com número de brilho
    cleaned = re.sub(r"\b\d{4}\s*(?:k|kelvin)\b", " ", text)

    # 1. Número explícito com % / "por cento" / "porcento"
    m = re.search(r"\b(\d{1,3})\s*(?:%|(?:por\s*cento|porcento)\b)", cleaned)
    if m:
        pct = int(m.group(1))
        if 0 <= pct <= 100:
            return _pct_to_brightness(pct)

    # 2. Número por extenso seguido de "por cento" / "porcento"
    for word, pct in sorted(_PCT_WORDS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(word)}\s*(?:%|(?:por\s*cento|porcento)\b)", cleaned):
            return _pct_to_brightness(pct)

    # 3. Número após palavra de brilho/força/preposição (ex: "forca 60", "em 40", "para 80")
    m = re.search(
        r"\b(?:brilho|forca|intensidade|potencia|luminosidade|claridade|em|para|pro|pra|no|na|a)\s+(\d{1,3})\b",
        cleaned,
    )
    if m:
        pct = int(m.group(1))
        if 0 <= pct <= 100:
            return _pct_to_brightness(pct)

    # 4. Número por extenso após palavra de brilho/força/preposição
    for word, pct in sorted(_PCT_WORDS.items(), key=lambda kv: -len(kv[0])):
        if re.search(
            rf"\b(?:brilho|forca|intensidade|potencia|luminosidade|claridade|em|para|pro|pra|no|na)\s+{re.escape(word)}\b",
            cleaned,
        ):
            return _pct_to_brightness(pct)

    # 5. Número solto 0-100 no fim ou após luz/escritório/cor/temperatura
    #    (ex: "luz do escritorio 50", "luz quente 30", "azul 40")
    m = re.search(r"(?:^|\s)(\d{1,3})(?:\s|$)", cleaned)
    if m:
        pct = int(m.group(1))
        if 0 <= pct <= 100:
            return _pct_to_brightness(pct)

    # 6. Palavras qualitativas ("no maximo", "fraca", "metade", "penumbra", etc.)
    if allow_qualitative:
        for phrase, pct in _BRIGHTNESS_PRESETS:
            if _has_word(cleaned, phrase):
                return _pct_to_brightness(pct)

    return None


# ═══════════════════════════════════════════════════════════════════════════
# PARSER PRINCIPAL
# ═══════════════════════════════════════════════════════════════════════════

def _find_rooms_in_text(text: str) -> set[str]:
    """Retorna o conjunto de room_ids distintos mencionados no texto normalizado."""
    found_rooms: set[str] = set()
    remaining = text
    for names, r_id, _pref in _ROOM_MAP:
        for name in sorted(names, key=len, reverse=True):
            if _has_word(remaining, name):
                found_rooms.add(r_id)
                remaining = re.sub(rf"\b{re.escape(name)}\b", " ", remaining)
                break
    return found_rooms


def _split_smart_home_clauses(text: str) -> list[str]:
    """Divide uma frase composta em cláusulas menores por ',', ';' e ' e ',
    preservando expressões compostas como 'vinte e cinco'."""
    protected = re.sub(r"\bvinte\s+e\s+cinco\b", "vinte_e_cinco", text)
    raw_parts = re.split(r"\s*(?:,|;|\be\b)\s*", protected)
    clauses: list[str] = []
    for part in raw_parts:
        clean = part.replace("vinte_e_cinco", "vinte e cinco").strip()
        # Remove conectivos soltos no início ("tambem", "depois", "entao")
        clean = re.sub(r"^(?:tambem|depois|entao|ja|ai)\b\s*", "", clean).strip()
        if clean:
            clauses.append(clean)
    return clauses


def _parse_single_clause(
    text: str,
    inherited_action: str | None = None,
    inherited_room: tuple[str, str] | None = None,
    allow_standalone_tv: bool = False,
) -> list[dict] | None:
    """Interpreta uma única cláusula de casa inteligente (1 cômodo, 1 ação base)."""
    if not text:
        return None

    # Detecta cômodo explícito na cláusula (ou herda da cláusula vizinha)
    room_info = _extract_room(text)
    if room_info:
        room_id, scene_prefix = room_info
    elif inherited_room:
        room_id, scene_prefix = inherited_room
    else:
        room_id, scene_prefix = None, None

    # Detecta dispositivos e atributos de luz mencionados
    has_light = _has_any(text, _WORDS_LIGHT)
    has_brightness_word = _has_any(text, _WORDS_BRIGHTNESS)
    has_color_word = _has_any(text, _WORDS_COLOR)
    has_fan = _has_any(text, _WORDS_FAN)
    has_ventilation = _has_any(text, _WORDS_VENTILATION)
    has_exhaust = _has_any(text, _WORDS_EXHAUST)
    has_switch = _has_any(text, _WORDS_SWITCH)
    has_all = _has_any(text, _WORDS_ALL)
    has_tv = _has_any(text, _WORDS_TV)

    # Detecta ação
    is_on = _has_any(text, _ACTIONS_ON)
    is_adjust = _has_any(text, _ACTIONS_ADJUST)
    is_off = _has_any(text, _ACTIONS_OFF)
    is_toggle = _has_any(text, _ACTIONS_TOGGLE)

    # Contexto explícito de luz/cor/brilho/escritório (evita falsos positivos como "hoje está frio")
    has_explicit_light_context = (
        has_light
        or has_brightness_word
        or has_color_word
        or room_id == "ROOM_OFFICE"
    )
    allow_color_extract = (has_explicit_light_context or is_on or is_adjust) and not has_fan and not has_tv

    # Atributos avançados da lâmpada inteligente (escritório)
    color_temp = _extract_color_temp(text) if allow_color_extract else None
    color_rgb = _extract_color(text) if (color_temp is None and allow_color_extract) else None
    has_light_context = has_explicit_light_context or (color_temp is not None) or (color_rgb is not None)
    brightness = (
        _extract_brightness(
            text,
            allow_qualitative=(has_light or has_brightness_word or color_temp is not None or color_rgb is not None),
        )
        if (has_light_context and not has_fan and not has_tv)
        else None
    )
    has_advanced_light = (color_temp is not None) or (color_rgb is not None) or (brightness is not None)

    # Verbos de ajuste ("deixa", "muda", "aumenta", "diminui") só viram ação de smart home
    # se houver contexto de luz/cor/brilho/ventilador (nunca para volume da TV!)
    if is_adjust and not is_on and not is_off and not is_toggle:
        if has_light or has_brightness_word or has_color_word or has_advanced_light or has_fan:
            is_on = True

    # Ações conflitantes dentro da mesma cláusula simples → aborta
    if (is_on and is_off) or (is_on and is_toggle) or (is_off and is_toggle):
        return None

    if not is_on and not is_off and not is_toggle:
        # Exceções sem verbo: "ventilador 3", "luz vermelha", "luz quente 50%", "escritório azul 30%"
        speed_implicit = _extract_speed(text) if has_fan else None
        if speed_implicit or (has_advanced_light and has_explicit_light_context):
            is_on = True
        elif inherited_action == "turn_off":
            is_off = True
        elif inherited_action == "turn_on":
            is_on = True
        elif inherited_action == "toggle":
            is_toggle = True
        else:
            return None  # Sem ação detectada → não é comando smart home

    # Detecta app de TV / canal Globo na cláusula (permite cláusula isolada tipo "abre o netflix")
    tv_app = _extract_tv_app(text)
    has_antenna_globo = (
        _has_word(text, "globo")
        and not _has_word(text, "claro")
        and not _has_word(text, "globoplay")
        and not _has_word(text, "globo play")
        and not _has_word(text, "globonews")
        and not _has_word(text, "globo news")
    )

    has_any_device = (
        has_light
        or has_fan
        or has_ventilation
        or has_exhaust
        or has_switch
        or has_tv
        or has_advanced_light
        or has_brightness_word
        or has_color_word
        or (allow_standalone_tv and (tv_app is not None or has_antenna_globo))
    )

    if not has_any_device and not has_all:
        # Exceção: "desliga a sala" / "desliga o escritorio" — somente se a cláusula
        # não contiver palavras substantivas desconhecidas (evita confundir typos como
        # "o vendedor da sala" ou dispositivos não mapeados com master-off do cômodo!)
        if is_off and room_id:
            rem = text
            for names, _rid, _pref in _ROOM_MAP:
                for n in sorted(names, key=len, reverse=True):
                    rem = re.sub(rf"\b{re.escape(n)}\b", " ", rem)
            rem_tokens = [
                tok for tok in rem.split()
                if tok not in _ACTIONS_OFF
                and tok not in {"o", "a", "os", "as", "do", "da", "dos", "das", "de", "no", "na", "nos", "nas", "em", "por", "favor"}
            ]
            if rem_tokens:
                return None
        else:
            return None  # Nenhum dispositivo mencionado → não é smart home

    # Determina ação base
    if is_toggle:
        base_action = "toggle"
    elif is_off:
        base_action = "turn_off"
    else:
        base_action = "turn_on"

    # ── Monta a lista de comandos ────────────────────────────────────
    commands = []

    def _add_cmd(**kwargs):
        cmd = {"action": base_action}
        if room_id:
            cmd["target_room"] = room_id
        if scene_prefix:
            cmd["scene_prefix"] = scene_prefix
        cmd.update(kwargs)
        commands.append(cmd)

    # 1. "Desliga tudo" → manda acionar cena master de desligar
    if has_all and is_off:
        _add_cmd(device_name="desligar", action="turn_off")
        return commands

    # 1b. "Desliga a sala" (sem dispositivo específico, só cômodo) → master off
    if not has_any_device and not has_all and is_off and room_id:
        _add_cmd(device_name="desligar", action="turn_off")
        return commands

    # 2. Ventilação
    if has_ventilation:
        _add_cmd(device_type="ventilation")
        if not has_light and not has_fan and not has_exhaust:
            return commands

    # 3. Exaustão
    if has_exhaust:
        _add_cmd(device_type="exhaust")
        if not has_light and not has_fan:
            return commands

    # 4. Ventilador
    if has_fan:
        speed = _extract_speed(text)
        if speed:
            _add_cmd(device_type="fan", device_name=f"ventilador {speed}", action="turn_on")
        elif is_off:
            _add_cmd(device_type="fan", action="turn_off")
        else:
            # Ligar ventilador sem velocidade → default velocidade 3
            _add_cmd(device_type="fan", device_name="ventilador 3", action="turn_on")

    # 5. Luz (incluindo temperatura quente/neutra/fria, cores RGB e porcentagem de força)
    if has_light or has_advanced_light:
        if is_off and not has_advanced_light:
            _add_cmd(device_type="light", action="turn_off")
        elif color_temp is not None:
            extra = {"color_temp": color_temp}
            if brightness is not None:
                extra["brightness"] = brightness
            _add_cmd(
                device_type="light",
                action="set_color_temp",
                target_room="ROOM_OFFICE",
                scene_prefix="escritorio",
                **extra,
            )
        elif color_rgb is not None:
            extra = {"color": color_rgb}
            if brightness is not None:
                extra["brightness"] = brightness
            _add_cmd(
                device_type="light",
                action="set_color",
                target_room="ROOM_OFFICE",
                scene_prefix="escritorio",
                **extra,
            )
        elif brightness is not None:
            _add_cmd(
                device_type="light",
                action="set_brightness",
                target_room="ROOM_OFFICE",
                scene_prefix="escritorio",
                brightness=brightness,
            )
        elif has_light:
            _add_cmd(device_type="light")

    # 6. Tomada
    if has_switch:
        _add_cmd(device_type="switch")

    # 7. TV (IR ou combinada com outros dispositivos smart home + app/canal antena opcional)
    effective_tv_app = tv_app if (has_tv or ((commands or allow_standalone_tv) and _has_any(text, _ACTIONS_OPEN_APP))) else None
    if has_tv:
        extra_tv = {}
        if effective_tv_app and not is_off:
            extra_tv["app_name"] = effective_tv_app
        elif has_antenna_globo and not is_off:
            extra_tv["channel_name"] = "globo"
        if scene_prefix in ["casal", "quarto_laura", "escritorio"] or commands or allow_standalone_tv:
            _add_cmd(device_type="tv", **extra_tv)
        else:
            return None  # TV isolada sem cômodo IR explícito → TVSkill resolve pelo contexto
    elif effective_tv_app and (commands or allow_standalone_tv) and not is_off:
        _add_cmd(device_type="tv", action="open_app", app_name=effective_tv_app)
    elif has_antenna_globo and (commands or allow_standalone_tv) and not is_off and _has_any(text, _ACTIONS_OPEN_APP):
        _add_cmd(device_type="tv", action="channel_name", channel_name="globo")

    if commands:
        return commands

    return None


def _parse_smart_home(text: str) -> list[dict] | None:
    """
    Parser customizado para comandos de dispositivos inteligentes.
    Retorna uma lista de dicts de argumentos para a tool manage_smart_device,
    ou None se não for um comando de smart home.

    Suporta:
      - Luz, ventilador (1-6), ventilação/exaustão, tomadas, TV combinada
      - Múltiplos dispositivos no mesmo cômodo ("liga a luz e o ventilador da sala")
      - Múltiplos cômodos e/ou ações distintas na mesma frase:
        "desliga a luz do quarto do casal e o ventilador da sala"
        "desliga a luz da sala, a televisão da sala e o ventilador do quarto do casal"
        "desliga a luz do quarto do casal e coloca o ventilador no 6"
    """
    text = normalize(text)

    # Remove prefixos de wake-word ("alexa", "alex", "alfredo", etc.)
    text = re.sub(r"^(alexa?|alfredo?|ok google|hey google|ei google)\b[,.]?\s*", "", text)

    # Nunca roubar comandos de lista (ex.: "criar lista e adicionar ventilador de lâmpada")
    if _has_any(text, _WORDS_LIST_GUARD):
        return None

    found_rooms = _find_rooms_in_text(text)
    has_on = _has_any(text, _ACTIONS_ON) or _has_any(text, _ACTIONS_ADJUST)
    has_off = _has_any(text, _ACTIONS_OFF)
    has_toggle = _has_any(text, _ACTIONS_TOGGLE)
    has_conflicting_actions = sum([bool(has_on), bool(has_off), bool(has_toggle)]) > 1

    # Caso simples (1 cômodo ou nenhum, sem ações conflitantes)
    if len(found_rooms) <= 1 and not has_conflicting_actions:
        return _parse_single_clause(text)

    # Caso multi-cômodo ou multi-ação: divide em cláusulas independentes com herança
    clauses = _split_smart_home_clauses(text)
    if len(clauses) < 2:
        return None

    # Pré-extrai cômodo e verbo explícito de cada cláusula (permite herdar para frente ou para trás)
    clause_rooms = [_extract_room(c) for c in clauses]
    clause_explicit_actions: list[str | None] = []
    for c in clauses:
        if _has_any(c, _ACTIONS_TOGGLE):
            clause_explicit_actions.append("toggle")
        elif _has_any(c, _ACTIONS_OFF):
            clause_explicit_actions.append("turn_off")
        elif _has_any(c, _ACTIONS_ON) or _has_any(c, _ACTIONS_ADJUST):
            clause_explicit_actions.append("turn_on")
        else:
            clause_explicit_actions.append(None)

    all_commands: list[dict] = []
    last_action: str | None = None
    last_room: tuple[str, str] | None = None

    for idx, clause in enumerate(clauses):
        # Se a cláusula ainda tem mais de 1 cômodo mesmo após split, delega ao LLM
        if len(_find_rooms_in_text(clause)) > 1:
            return None

        explicit_act = clause_explicit_actions[idx]
        if explicit_act:
            last_action = explicit_act

        explicit_room = clause_rooms[idx]
        effective_room = explicit_room
        if effective_room is None:
            # Se a próxima cláusula NÃO tem verbo próprio mas tem cômodo (ex: "desliga a luz e a tv da sala"),
            # herda o cômodo dela para trás; senão herda o último cômodo conhecido.
            if (
                idx + 1 < len(clauses)
                and clause_explicit_actions[idx + 1] is None
                and clause_rooms[idx + 1] is not None
            ):
                effective_room = clause_rooms[idx + 1]
            else:
                effective_room = last_room

        parsed = _parse_single_clause(
            clause,
            inherited_action=last_action,
            inherited_room=effective_room,
            allow_standalone_tv=True,
        )
        if not parsed:
            # Se qualquer cláusula não for smart home (ex: timer, erro de digitação como "vendedor"),
            # devolve None para o Gemini resolver a frase inteira com segurança.
            return None

        if explicit_room:
            last_room = explicit_room

        all_commands.extend(parsed)

    return all_commands if all_commands else None


# ═══════════════════════════════════════════════════════════════════════════
# ROTAS
# ═══════════════════════════════════════════════════════════════════════════
# Usamos uma ÚNICA rota com custom_parser, que cobre todos os casos
# (liga/desliga + luz/ventilador/tomada + cômodo opcional).
ROUTES = [
    Route(
        r".*",  # pattern genérico — o parser decide se é comando válido
        "manage_smart_device",
        {},  # args default (serão sobrescritos pelo parser)
        None,
        False,
        custom_parser=_parse_smart_home,
    ),
]
