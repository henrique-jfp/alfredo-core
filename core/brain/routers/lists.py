from core.brain.semantic_router import Route, _and, _not

ROUTES = [
    # ---- LISTAS ----
    # Quais listas existem?
    Route(_and("quais|listar|mostrar|mostra|ver", "listas") + _not("adiciona|adicionar|coloca|colocar|cria|criar"),
          "manage_list", {"action": "list_all"}, None, False),

    # Adicionar item à lista (captura o que vem depois do "adiciona(r)")
    Route(_and("adiciona|adicionar|coloca|colocar|poe|por", "lista") + _not("cria|criar|crie|nova") + r"(?=.*\b(?:adiciona|adicionar|coloca|colocar|poe|por)\s+(?P<item_name>.*?)\s+(?:na|a)\b)",
          "manage_list", {"action": "add"}, None, True),

    # Remover item específico da lista (ex: "remover filtro da lista de compras utilidade", "tira o leite da lista")
    Route(_and("remove|remover|remova|tira|tirar|tire|apaga|apagar|apague|exclui|excluir|exclua|deleta|deletar|delete", "lista")
          + _not("toda|tudo|todos|inteira|esvazia|esvaziar|limpa|limpar")
          + r"(?=.*\b(?:remove|remover|remova|tira|tirar|tire|apaga|apagar|apague|exclui|excluir|exclua|deleta|deletar|delete)\s+(?P<item_name>.+?)\s+(?:da|de)\s+(?:minha\s+|nossa\s+)?lista\b)",
          "manage_list", {"action": "remove"}, None, False),

    # Enviar / mandar a lista (no WhatsApp responde com checklist + link; na voz envia aos moradores)
    Route(_and("envia|enviar|envie|manda|mandar|mande|passa|passar|passe", "lista") + _not("adiciona|adicionar|coloca|colocar|remove|remover|apaga|apagar|limpa|limpar|cria|criar|crie"),
          "manage_list", {"action": "send"}, None, False),

    # O que tem na lista? / Mostrar lista
    Route(_and("o que tem na|le a|ler a|mostra a|mostrar a|ver a|qual a", "lista") + _not("cria|criar|crie"),
          "manage_list", {"action": "read"}, None, False),

    # Limpar / esvaziar lista inteira (exige verbo de limpeza total ou "toda/tudo/inteira")
    Route(_and("limpa|limpar|limpe|esvazia|esvaziar|esvazie", "lista"),
          "manage_list", {"action": "clear"}, None, False),
    Route(_and("apaga|apagar|apague|exclui|excluir|deleta|deletar", "toda|tudo|todos|inteira", "lista"),
          "manage_list", {"action": "clear"}, None, False),
]
