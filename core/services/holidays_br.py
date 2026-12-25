"""
Calendário offline de feriados nacionais do Brasil + feriados do Rio de Janeiro.
Zero dependências externas — usa o algoritmo de Butcher/Meeus para calcular a Páscoa
e deriva Carnaval, Sexta-Feira Santa e Corpus Christi automaticamente para qualquer ano.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional, Tuple


def _easter_sunday(year: int) -> date:
    """Calcula o Domingo de Páscoa para o ano informado (algoritmo gregoriano)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


_FIXED_NATIONAL = {
    (1, 1): "Confraternização Universal",
    (4, 21): "Tiradentes",
    (5, 1): "Dia do Trabalho",
    (9, 7): "Independência do Brasil",
    (10, 12): "Nossa Senhora Aparecida",
    (11, 2): "Finados",
    (11, 15): "Proclamação da República",
    (11, 20): "Dia da Consciência Negra",
    (12, 25): "Natal",
}

_FIXED_RJ = {
    (1, 20): "São Sebastião (RJ)",
    (4, 23): "São Jorge (RJ)",
}


def is_holiday_br(target_date: date, include_rj: bool = True) -> Tuple[bool, Optional[str]]:
    """Retorna (True, nome_do_feriado) se target_date for feriado nacional (ou do RJ),
    ou (False, None) caso contrário."""
    key = (target_date.month, target_date.day)
    if key in _FIXED_NATIONAL:
        return True, _FIXED_NATIONAL[key]
    if include_rj and key in _FIXED_RJ:
        return True, _FIXED_RJ[key]

    easter = _easter_sunday(target_date.year)
    movable = {
        easter - timedelta(days=48): "Carnaval (Segunda)",
        easter - timedelta(days=47): "Carnaval (Terça)",
        easter - timedelta(days=2): "Sexta-Feira Santa",
        easter + timedelta(days=60): "Corpus Christi",
    }
    if target_date in movable:
        return True, movable[target_date]

    return False, None
