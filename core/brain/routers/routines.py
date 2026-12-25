from core.brain.semantic_router import Route, _and

ROUTES = [
    # Cancelar / parar / pular rotina ou avisos apenas por hoje
    # Ex: "para a rotina do lanche da laura hoje", "cancela os avisos de hoje", "pula a rotina de hoje"
    Route(
        _and(
            "para|parar|pare|cancela|cancelar|cancele|pula|pular|pule|silencia|silenciar|interrompe|interromper",
            "rotina|rotinas|aviso|avisos|lembrete|lembretes",
            "hoje",
        ),
        "manage_routine",
        {"action": "skip_today"},
        None,
        False,
    ),
]
