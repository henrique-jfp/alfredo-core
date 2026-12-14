from core.brain.semantic_router import Route, _and, _not

ROUTES = [
    # ---- LISTAS ----
    # Adicionar item à lista (captura o que vem depois do "adiciona(r)")
    Route(_and("adiciona|adicionar|coloca|colocar|poe|por", "lista") + r"(?=.*\b(?:adiciona|adicionar|coloca|colocar|poe|por)\s+(?P<item_name>.*?)\s+(?:na|a)\b)",
          "manage_list", {"action": "add"}, None, True),

    # Enviar / mandar a lista (no WhatsApp responde com checklist + link; na voz envia aos moradores)
    Route(_and("envia|enviar|envie|manda|mandar|mande|passa|passar|passe", "lista") + _not("adiciona|adicionar|coloca|colocar|remove|remover|apaga|apagar|limpa|limpar"),
          "manage_list", {"action": "send"}, None, False),
    
    # O que tem na lista? / Mostrar lista
    Route(_and("o que tem na|le a|ler a|mostra a|mostrar a|ver a|qual a", "lista"),
          "manage_list", {"action": "read"}, None, False),

    # Limpar lista
    Route(_and("limpa|limpar|apaga|apagar|esvazia|esvaziar", "lista"),
          "manage_list", {"action": "clear"}, None, False),
]
