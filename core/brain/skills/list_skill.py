import os
import re
import difflib
import logging
from typing import Dict, Any, Optional
import requests
from core.brain.skills.base import Skill
from core.brain.memory import models

logger = logging.getLogger("alfredo.skills.list")

class ListSkill(Skill):
    @property
    def name(self) -> str:
        return "ListSkill"

    @staticmethod
    def _slugify_list_name(name: str) -> str:
        name = re.sub(r"[^a-z0-9_ ]+", "", (name or "").strip().lower())
        name = re.sub(r"\s+", "_", name).strip("_")
        return name

    def _normalize_list_type(self, text: str) -> str:
        """Garante que só usamos os tipos de lista esperados (compras, tarefas, ou compras_*).
        Pedidos genéricos ("me envia a lista", "manda a lista padrão") sempre caem em 'compras'."""
        normalized = (text or "").strip().lower()
        if not normalized:
            return "compras"

        import unicodedata
        normalized = ''.join(c for c in unicodedata.normalize('NFD', normalized) if unicodedata.category(c) != 'Mn')
        normalized = re.sub(r"[?!.,;:]", " ", normalized)
        normalized = re.sub(r"\s+", " ", normalized).strip()

        if normalized == "compras" or normalized == "tarefas":
            return normalized
        if normalized.startswith("compras_"):
            slug = self._slugify_list_name(normalized[len("compras_"):])
            return f"compras_{slug}" if slug else "compras"

        if any(w in normalized for w in ("tarefa", "lembrete", "fazer")):
            return "tarefas"

        # Remove sufixos/preenchimentos comuns de pedidos no WhatsApp/voz
        cleaned = re.sub(
            r"\b(?:no\s+whatsapp|no\s+wpp|no\s+zap|pelo\s+whatsapp|por\s+whatsapp|pra\s+mim|para\s+mim|por\s+favor|pfv|agora|aqui)\b",
            " ",
            normalized,
        )
        cleaned = re.sub(r"\s+", " ", cleaned).strip()

        _GENERIC_SHOPPING = {
            "compras", "compra", "geral", "padrao", "principal", "normal",
            "mercado", "feira", "supermercado", "dispensa", "despensa",
            "a", "minha", "nossa", "sua", "toda", "completa", "inteira",
        }
        _NON_LIST_VERBS = {
            "me", "envia", "enviar", "envie", "manda", "mandar", "mande",
            "mostra", "mostrar", "mostre", "le", "ler", "leia", "ver", "veja",
            "qual", "quais", "quero", "passa", "passar", "passe", "traz",
            "apenas", "so", "somente", "lista", "listas", "a", "o", "de", "da", "do",
        }

        # 1. "lista (de compras) chamada/com nome X"
        match = re.search(r'(?:lista\s+(?:de\s+compras\s+)?)?(?:chamada|com\s+nome(?:\s+de)?|nomeada)\s+([a-z0-9_ ]+?)(?:\s+(?:e\s+(?:adicion|coloc|poe|inclui)|com\s+o\s+item)|$)', cleaned)
        if match:
            slug = self._slugify_list_name(match.group(1))
            if slug and slug not in _GENERIC_SHOPPING:
                return f"compras_{slug}"

        # 2. "compras de/para/do/da X"
        match = re.search(r'(?:lista\s+(?:de\s+)?)?compras?\s+(?:de|para\s+o|para\s+a|para|pro|pra|do|da)\s+([a-z0-9_ ]+?)(?:\s+(?:e\s+(?:adicion|coloc|poe|inclui))|$)', cleaned)
        if match:
            slug = self._slugify_list_name(match.group(1))
            if slug and slug not in _GENERIC_SHOPPING:
                return f"compras_{slug}"

        # 3. "lista do shopping", "lista da viagem", "nova lista reforma"
        match = re.search(r'(?:nova\s+)?lista\s+(?:(?:de|para\s+o|para\s+a|para|pro|pra|do|da)\s+)?([a-z0-9_ ]+?)(?:\s+(?:e\s+(?:adicion|coloc|poe|inclui))|$)', cleaned)
        if match:
            candidate_words = [w for w in match.group(1).split() if w not in _NON_LIST_VERBS]
            slug = self._slugify_list_name(" ".join(candidate_words))
            if slug and slug not in _GENERIC_SHOPPING and slug not in ("tarefas", "lembretes", "fazer", "tarefa"):
                return f"compras_{slug}"

        if any(w in cleaned for w in ("compra", "mercado", "feira", "supermercado", "dispensa", "despensa", "padrao", "principal")):
            return "compras"

        # Se a frase inteira só contém verbos/palavras genéricas ("me envia a lista"), usa a lista padrão
        meaningful = [w for w in cleaned.split() if w not in _NON_LIST_VERBS]
        if not meaningful:
            return "compras"

        # 4. Se o Gemini passou diretamente um nome curto de lista específica (ex: "reforma", "churrasco", "shopee")
        slug = self._slugify_list_name(" ".join(meaningful))
        if slug and len(slug.split("_")) <= 3 and slug not in _GENERIC_SHOPPING:
            return f"compras_{slug}"

        return "compras"

    @staticmethod
    def _singularize_slug(slug: str) -> str:
        """Normaliza plural simples em português por token ('utilidades' -> 'utilidade')."""
        tokens = []
        for tok in slug.split("_"):
            if len(tok) > 3 and tok.endswith("es") and tok not in ("tres", "meses"):
                # 'utilidades' -> 'utilidade' (só tira o 's' se termina em 'des'/'tes'/'res' etc., ou 'es' genérico)
                if tok.endswith(("des", "tes", "ces", "ges", "les", "nes", "pes", "ves")):
                    tok = tok[:-1]
                else:
                    tok = tok[:-2]
            elif len(tok) > 3 and tok.endswith("s"):
                tok = tok[:-1]
            tokens.append(tok)
        return "_".join(tokens)

    @staticmethod
    def _friendly_title(list_type: str) -> str:
        from core.api.checklist import format_list_title
        _, title = format_list_title(list_type)
        return title

    def _get_existing_list_types(self, db) -> list[str]:
        rows = db.query(models.ListItem.list_type).distinct().all()
        return [r[0] for r in rows if r and r[0]]

    def _resolve_existing_list_type(self, db, requested_type: str) -> Optional[str]:
        """Resolve uma lista existente no banco tolerando singular/plural,
        prefixo ('utilidades' -> 'utilidades_para_casa') e pequenos erros de digitação."""
        existing = self._get_existing_list_types(db)
        if not existing:
            return None

        # 1. Match exato
        if requested_type in existing:
            return requested_type

        if not requested_type.startswith("compras_"):
            return None

        req_sub = requested_type[len("compras_"):]
        req_sing = self._singularize_slug(req_sub)

        custom_lists = [lt for lt in existing if lt.startswith("compras_")]
        if not custom_lists:
            return None

        # 2. Match exato por singular/plural
        for lt in custom_lists:
            sub = lt[len("compras_"):]
            if self._singularize_slug(sub) == req_sing:
                return lt

        # 3. Match por prefixo / palavra contida (ex: 'utilidades' -> 'utilidades_para_casa')
        req_tokens = set(req_sing.split("_"))
        prefix_matches = []
        for lt in custom_lists:
            sub = lt[len("compras_"):]
            sub_sing = self._singularize_slug(sub)
            sub_tokens = set(sub_sing.split("_"))
            if (
                sub_sing.startswith(req_sing)
                or req_sing.startswith(sub_sing)
                or req_tokens.issubset(sub_tokens)
                or sub_tokens.issubset(req_tokens)
            ):
                prefix_matches.append(lt)
        if len(prefix_matches) == 1:
            return prefix_matches[0]

        # 4. Match fuzzy (pequenos erros de digitação, ex: 'shoppe' -> 'shopee')
        sub_map = {self._singularize_slug(lt[len("compras_"):]): lt for lt in custom_lists}
        close = difflib.get_close_matches(req_sing, list(sub_map.keys()), n=1, cutoff=0.78)
        if close:
            return sub_map[close[0]]

        return None

    def _available_lists_text(self, db) -> str:
        existing = self._get_existing_list_types(db)
        if not existing:
            return "Nenhuma lista com itens no momento."
        names = [self._friendly_title(lt) for lt in sorted(existing)]
        return ", ".join(names)

    @staticmethod
    def _is_explicit_create(text: str) -> bool:
        if not text:
            return False
        low = text.lower()
        return bool(re.search(r"\b(?:cria|criar|crie|nova\s+lista|novo\s+lista)\b", low))

    @staticmethod
    def _format_whatsapp_list(list_type: str, items_db) -> str:
        """Formata lista para WhatsApp sempre em linhas com checkbox + link da checklist interativa."""
        from core.api.checklist import build_checklist_url, format_list_title

        icon, title = format_list_title(list_type)
        total = len(items_db)
        lines = "\n".join(f"☐ {i.content}" for i in items_db)
        checklist_url = build_checklist_url(list_type)
        return (
            f"{icon} *{title}* ({total} {'item' if total == 1 else 'itens'})\n\n"
            f"{lines}\n\n"
            f"✅ *Abrir checklist (marcar e sincronizar):*\n"
            f"{checklist_url}"
        )

    def can_handle(self, intent: str, text: str) -> bool:
        return intent == "LIST"

    def execute(self, text: str, context: Dict[str, Any]) -> str:
        return "Para gerenciar listas, por favor use as funções de dashboard."

    def _remove_item(self, db, room_id, list_type, item_name) -> str:
        # Busca o item usando ilike para ignorar case e aceitar correspondência parcial
        item = db.query(models.ListItem).filter(
            models.ListItem.list_type == list_type,
            models.ListItem.content.ilike(f"%{item_name}%")
        ).first()
        
        if item:
            content_name = item.content
            db.delete(item)
            db.commit()
            logger.info(f"Item '{content_name}' removido da lista de {list_type} na sala {room_id}")
            return f"Pronto, apaguei {content_name} da sua lista de {list_type}."
        else:
            return f"Não encontrei {item_name} na sua lista de {list_type}."


    def _read_list(self, db, room_id, list_type) -> str:
        items = db.query(models.ListItem).filter(
            models.ListItem.list_type == list_type
        ).all()
        
        if not items:
            return f"A sua lista de {list_type} está vazia."
            
        # Formata com vírgulas e "e" no final. Ex: maçã, banana e leite
        item_names = [item.content for item in items]
        if len(item_names) > 1:
            itens_text = ", ".join(item_names[:-1]) + " e " + item_names[-1]
        else:
            itens_text = item_names[0]
            
        return f"Na sua lista de {list_type} tem: {itens_text}."

    def _add_item(self, db, room_id, list_type, text: str) -> str:
        # Regex para isolar o que foi pedido para adicionar
        match = re.search(r'(?:adicione|adicionar|coloque|anote|ponha|inclua|acrescente|acrescentar|comprar)\s+(.*)', text)
        
        if match:
            item_name = match.group(1).strip()
            # Remove as palavras do final da frase para isolar só o nome do item
            item_name = re.sub(r'(na minha lista.*|na sua lista.*|na lista.*|em minha lista.*|à lista.*|para a lista.*|da lista.*)$', '', item_name).strip()
        else:
            return f"Não consegui entender o que você quer adicionar na lista de {list_type}."
            
        if not item_name or item_name == "de":
            return "Não entendi o nome do item para adicionar."

        # Separa os itens se houver " e ", " e também " ou ","
        items_to_add = re.split(r'\s+e\s+também\s+|\s+e\s+tambem\s+|\s+e\s+|,\s*', item_name)
        items_to_add = [i.strip() for i in items_to_add if i.strip()]
        
        if not items_to_add:
            return "Não entendi o nome do item para adicionar."

        # Busca itens existentes para evitar duplicatas
        existing_items = db.query(models.ListItem).filter(
            models.ListItem.list_type == list_type
        ).all()
        existing_names_lower = {i.content.lower().strip() for i in existing_items}

        added = []
        already_exists = []

        for item in items_to_add:
            item_lower = item.lower().strip()
            if item_lower in existing_names_lower:
                already_exists.append(item)
            else:
                new_item = models.ListItem(
                    list_type=list_type,
                    content=item,
                    room_id=room_id
                )
                db.add(new_item)
                added.append(item)
                existing_names_lower.add(item_lower)
            
        db.commit()
        
        resp_parts = []
        if added:
            if len(added) > 1:
                itens_str = ", ".join(added[:-1]) + " e " + added[-1]
            else:
                itens_str = added[0]
            resp_parts.append(f"Adicionei {itens_str} na sua lista de {list_type}.")
        if already_exists:
            if len(already_exists) > 1:
                exist_str = ", ".join(already_exists[:-1]) + " e " + already_exists[-1]
            else:
                exist_str = already_exists[0]
            resp_parts.append(f"{exist_str} já estava na lista.")
            
        if not resp_parts:
            return f"Todos os itens já estavam na sua lista de {list_type}."
            
        logger.info(f"Itens adicionados à lista de {list_type} na sala {room_id}: +{len(added)}, dup={len(already_exists)}")
        return " ".join(resp_parts)

    def execute_tool(self, kwargs: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        db = context.get("db")
        room_id = context.get("room_id")
        action = kwargs.get("action")
        
        _text = kwargs.get("_text", "")
        if kwargs.get("list_type"):
            list_type = self._normalize_list_type(kwargs["list_type"])
        elif _text:
            list_type = self._normalize_list_type(_text)
        else:
            list_type = "compras"
            
        items = kwargs.get("items", [])
        is_whatsapp = context.get("source") == "whatsapp"
        
        if not db or not room_id:
            return {"error": "Sem contexto de banco ou sala", "direct_response": "Tive um problema ao acessar o banco de dados."}

        if action == "list_all":
            existing = sorted(self._get_existing_list_types(db))
            if not existing:
                return {"lists": [], "direct_response": "Você ainda não tem nenhuma lista com itens."}
            rows_info = []
            for lt in existing:
                cnt = db.query(models.ListItem).filter(models.ListItem.list_type == lt).count()
                rows_info.append((lt, self._friendly_title(lt), cnt))
            if is_whatsapp:
                lines = "\n".join(
                    f"• *{title}* ({cnt} {'item' if cnt == 1 else 'itens'})"
                    for _, title, cnt in rows_info
                )
                return {
                    "lists": [r[0] for r in rows_info],
                    "direct_response": f"📋 *Suas listas atuais:*\n\n{lines}",
                }
            spoken = ", ".join(f"{title} com {cnt} {'item' if cnt == 1 else 'itens'}" for _, title, cnt in rows_info)
            return {
                "lists": [r[0] for r in rows_info],
                "direct_response": f"Suas listas atuais são: {spoken}.",
            }
            
        if action == "clear":
            # Trava de segurança: se o usuário mencionou um item específico para remover
            # (ex: "remover filtro da lista utilidade") e não pediu para limpar/esvaziar tudo,
            # redireciona para 'remove' para NUNCA apagar a lista inteira por engano!
            if _text:
                low_txt = _text.lower()
                has_explicit_wipe = bool(re.search(r"\b(?:limp[ae]|limpar|esvazi[ae]|esvaziar|toda|tudo|todos|inteira|zer[ae]|zerar)\b", low_txt))
                item_in_txt = re.search(
                    r"\b(?:remove|remover|remova|tira|tirar|tire|apaga|apagar|apague|exclui|excluir|exclua|deleta|deletar|delete)\s+(.+?)\s+(?:da|de)\s+(?:minha\s+|nossa\s+)?lista\b",
                    low_txt,
                )
                if item_in_txt and not has_explicit_wipe:
                    logger.warning(f"[ListSkill] Redirecionando 'clear' -> 'remove' (item detectado: '{item_in_txt.group(1)}')")
                    action = "remove"
                    if not items and not kwargs.get("item") and not kwargs.get("item_name"):
                        kwargs = dict(kwargs, item_name=item_in_txt.group(1).strip())

        if action == "clear":
            resolved = self._resolve_existing_list_type(db, list_type) or list_type
            friendly = self._friendly_title(resolved)
            items_db = db.query(models.ListItem).filter(
                models.ListItem.list_type == resolved
            ).all()
            for item in items_db:
                db.delete(item)
            db.commit()
            return {
                "status": "success",
                "message": f"{friendly} esvaziada.",
                "direct_response": f"Pronto, a {friendly} foi esvaziada."
            }
            
        elif action == "read":
            resolved = self._resolve_existing_list_type(db, list_type)
            if not resolved:
                friendly = self._friendly_title(list_type)
                if list_type.startswith("compras_"):
                    avail = self._available_lists_text(db)
                    return {
                        "list_content": [],
                        "direct_response": f"Não encontrei a *{friendly}*. Suas listas atuais são: {avail}." if is_whatsapp else f"Não encontrei a {friendly}. Suas listas atuais são: {avail}.",
                    }
                return {
                    "list_content": [],
                    "message": f"{friendly} vazia",
                    "direct_response": f"Sua {friendly} está vazia."
                }
            items_db = db.query(models.ListItem).filter(
                models.ListItem.list_type == resolved
            ).order_by(models.ListItem.id.asc()).all()
            if not items_db:
                friendly = self._friendly_title(resolved)
                return {
                    "list_content": [],
                    "message": f"{friendly} vazia",
                    "direct_response": f"Sua {friendly} está vazia."
                }
            names = [i.content for i in items_db]
            if is_whatsapp:
                return {
                    "list_content": names,
                    "direct_response": self._format_whatsapp_list(resolved, items_db),
                }
            friendly = self._friendly_title(resolved)
            if len(names) > 1:
                text = ", ".join(names[:-1]) + " e " + names[-1]
            else:
                text = names[0]
            return {
                "list_content": names,
                "direct_response": f"Na sua {friendly} tem: {text}."
            }

        elif action == "send":
            resolved = self._resolve_existing_list_type(db, list_type)
            if not resolved:
                friendly = self._friendly_title(list_type)
                if list_type.startswith("compras_"):
                    avail = self._available_lists_text(db)
                    return {
                        "list_content": [],
                        "direct_response": f"Não encontrei a *{friendly}*. Suas listas disponíveis são: {avail}." if is_whatsapp else f"Não encontrei a {friendly}. Suas listas disponíveis são: {avail}.",
                    }
                return {
                    "list_content": [],
                    "direct_response": f"Sua {friendly} está vazia, nada para enviar."
                }
            items_db = db.query(models.ListItem).filter(
                models.ListItem.list_type == resolved
            ).order_by(models.ListItem.id.asc()).all()
            if not items_db:
                friendly = self._friendly_title(resolved)
                return {
                    "list_content": [],
                    "direct_response": f"Sua {friendly} está vazia, nada para enviar."
                }
            wa_msg = self._format_whatsapp_list(resolved, items_db)
            # Se o pedido já veio pelo WhatsApp, responde diretamente no mesmo chat
            # com a lista formatada + link da checklist interativa (sem duplicar).
            if is_whatsapp:
                return {
                    "status": "success",
                    "list_content": [i.content for i in items_db],
                    "direct_response": wa_msg,
                }
            friendly_name = self._friendly_title(resolved)
            try:
                from core.services import whatsapp_notifier as wa
                sent = wa.send_to_residents(db, wa_msg, category="lists")
                if sent > 0:
                    return {
                        "status": "success",
                        "sent_count": sent,
                        "direct_response": f"Enviei a {friendly_name} com o link da checklist no WhatsApp para {sent} morador{'es' if sent > 1 else ''}.",
                    }
                return {
                    "status": "no_recipients",
                    "direct_response": "Nenhum morador está com notificações de listas ativadas no WhatsApp.",
                }
            except Exception as e:
                logger.error(f"Erro ao enviar lista no WhatsApp: {e}")
                return {
                    "status": "error",
                    "direct_response": "Não consegui enviar a lista pelo WhatsApp agora.",
                }
            
        elif action == "remove":
            resolved = self._resolve_existing_list_type(db, list_type) or list_type
            friendly = self._friendly_title(resolved)

            # Aceita items=[...] (Gemini), item="...", item_name="..." ou extração de _text
            raw_targets: list[str] = []
            if items:
                raw_targets = [str(i).strip() for i in items if str(i).strip()]
            elif kwargs.get("item"):
                raw_targets = [str(kwargs.get("item")).strip()]
            elif kwargs.get("item_name"):
                raw_targets = [
                    p.strip()
                    for p in re.split(r'\s+e\s+|,\s*', str(kwargs.get("item_name")))
                    if p.strip()
                ]
            elif _text:
                match = re.search(
                    r'(?:remova|remover|remove|apague|apagar|apaga|tire|tirar|tira|exclua|excluir|exclui|delete|deletar|deleta)\s+(.+?)(?:\s+(?:da|de)\s+(?:minha\s+|nossa\s+)?lista.*|$)',
                    _text.lower(),
                )
                if match:
                    raw_targets = [
                        p.strip()
                        for p in re.split(r'\s+e\s+|,\s*', match.group(1).strip())
                        if p.strip()
                    ]

            # Remove artigos iniciais ("o filtro" -> "filtro", "a maçã" -> "maçã")
            targets = []
            for t in raw_targets:
                cleaned_t = re.sub(r'^(?:o|a|os|as|um|uma|uns|umas|item)\s+', '', t, flags=re.IGNORECASE).strip(" .!?,")
                if cleaned_t:
                    targets.append(cleaned_t)

            if not targets:
                return {"error": "Nenhum item fornecido para remover", "direct_response": "Não entendi o nome do item que você quer remover."}

            import unicodedata
            def _norm(s: str) -> str:
                return ''.join(c for c in unicodedata.normalize('NFD', (s or '').lower()) if unicodedata.category(c) != 'Mn').strip()

            all_list_items = db.query(models.ListItem).filter(
                models.ListItem.list_type == resolved
            ).all()

            removed_names = []
            not_found_names = []
            for target_name in targets:
                tn = _norm(target_name)
                found_item = None
                for candidate in all_list_items:
                    if tn in _norm(candidate.content):
                        found_item = candidate
                        break
                if found_item:
                    removed_names.append(found_item.content)
                    all_list_items.remove(found_item)
                    db.delete(found_item)
                else:
                    not_found_names.append(target_name)

            if removed_names:
                db.commit()
                rem_str = removed_names[0] if len(removed_names) == 1 else ", ".join(removed_names[:-1]) + " e " + removed_names[-1]
                msg = f"Pronto, removi {rem_str} da {friendly}."
                if not_found_names:
                    nf_str = ", ".join(not_found_names)
                    msg += f" Não encontrei {nf_str}."
                return {"direct_response": msg, "status": "success", "removed": removed_names}

            nf_str = ", ".join(not_found_names)
            return {"direct_response": f"Não encontrei {nf_str} na {friendly}.", "status": "fail"}

        elif action in ("add", "create"):
            explicit_create = (action == "create") or self._is_explicit_create(_text)

            # Tenta reaproveitar lista equivalente já existente (evita duplicar 'utilidade' e 'utilidades')
            resolved_existing = self._resolve_existing_list_type(db, list_type)
            target_list = resolved_existing or list_type
            friendly = self._friendly_title(target_list)

            # Regra: lista específica que ainda NÃO existe exige pedido explícito de criação
            if target_list.startswith("compras_") and not resolved_existing and not explicit_create:
                avail = self._available_lists_text(db)
                short_label = target_list[len("compras_"):].replace("_", " ")
                return {
                    "status": "list_not_found",
                    "direct_response": (
                        f"A *{friendly}* ainda não existe. "
                        f"Para criar, diga: \"Cria a lista {short_label} e adiciona ...\".\n"
                        f"Listas atuais: {avail}."
                    ) if is_whatsapp else (
                        f"A {friendly} ainda não existe. Se quiser criar, peça para criar a lista {short_label}."
                    ),
                }

            if not items and "item_name" in kwargs:
                items_to_add = re.split(r'\s+e\s+também\s+|\s+e\s+tambem\s+|\s+e\s+|,\s*', kwargs["item_name"])
                items = [i.strip() for i in items_to_add if i.strip()]
                
            if not items and _text and action == "add":
                direct = self._add_item(db, room_id, target_list, _text)
                return {"status": "success", "direct_response": direct}

            if not items and action == "create":
                return {
                    "status": "success",
                    "direct_response": f"Pronto! Para finalizar a criação da *{friendly}*, me diga o primeiro item para adicionar nela." if is_whatsapp else f"Pronto, me diga o primeiro item para colocar na {friendly}.",
                }
                
            if not items:
                return {"error": "Nenhum item fornecido para adicionar", "direct_response": "Não entendi o que você quer adicionar."}
            
            existing_items_db = db.query(models.ListItem).filter(
                models.ListItem.list_type == target_list
            ).all()
            existing_names_lower = [i.content.lower().strip() for i in existing_items_db]
            
            added = []
            already_exists = []
            
            for item in items:
                item_lower = item.lower().strip()
                if item_lower in existing_names_lower:
                    already_exists.append(item)
                else:
                    new_item = models.ListItem(
                        list_type=target_list,
                        content=item,
                        room_id=room_id
                    )
                    db.add(new_item)
                    added.append(item)
                    existing_names_lower.append(item_lower)
                    
            db.commit()

            def _join_pt(lst: list[str]) -> str:
                return lst[0] if len(lst) == 1 else ", ".join(lst[:-1]) + " e " + lst[-1]

            if explicit_create and not resolved_existing and added:
                prefix = f"Criei a *{friendly}* e adicionei {_join_pt(added)}." if is_whatsapp else f"Criei a {friendly} e adicionei {_join_pt(added)}."
            elif added:
                prefix = f"Adicionei {_join_pt(added)} na *{friendly}*." if is_whatsapp else f"Adicionei {_join_pt(added)} na {friendly}."
            else:
                prefix = ""

            if already_exists:
                suf = f"{_join_pt(already_exists)} já {'estava' if len(already_exists) == 1 else 'estavam'} na lista."
                direct = f"{prefix} {suf}".strip()
            else:
                direct = prefix

            return {
                "status": "success",
                "list_type": target_list,
                "added_items": added,
                "already_existing_items": already_exists,
                "direct_response": direct
            }
            
        elif action in ("email", "telegram"):
            items_db = db.query(models.ListItem).filter(
                models.ListItem.list_type == list_type
            ).all()

            if not items_db:
                return {
                    "error": f"A lista de {list_type} está vazia, não há nada para enviar.",
                    "direct_response": f"Sua lista de {list_type} está vazia, não tenho nada para enviar."
                }

            def _get_env(*names: str) -> str:
                for name in names:
                    value = os.getenv(name, "").strip()
                    if value:
                        return value
                return ""

            telegram_token = _get_env("TELEGRAM_BOT_TOKEN", "TELEGRAM_TOKEN", "TELEGRAM_API_TOKEN", "TQDM_TELEGRAM_TOKEN")
            telegram_chat_id = _get_env("TELEGRAM_CHAT_ID", "TELEGRAM_TARGET_CHAT_ID", "TELEGRAM_BOT_CHAT_ID", "TQDM_TELEGRAM_CHAT_ID")

            if not telegram_token or not telegram_chat_id:
                return {
                    "error": "Telegram não configurado. Defina token e chat_id no .env.",
                    "direct_response": "Não consegui enviar por Telegram porque faltou configuração do token ou chat_id."
                }

            item_lines = "\n".join([f"• {i.content}" for i in items_db])
            message = f"Lista de {list_type.capitalize()}\n\n{item_lines}"

            try:
                response = requests.post(
                    f"https://api.telegram.org/bot{telegram_token}/sendMessage",
                    json={
                        "chat_id": telegram_chat_id,
                        "text": message,
                        "disable_web_page_preview": True,
                    },
                    timeout=20,
                )
                response.raise_for_status()
                payload = response.json()
            except Exception as exc:
                logger.error(f"Falha ao enviar lista por Telegram: {exc}")
                return {
                    "error": "Falha ao enviar lista por Telegram.",
                    "direct_response": "Não consegui enviar sua lista por Telegram agora."
                }

            if not payload.get("ok"):
                logger.error(f"Telegram respondeu com erro: {payload}")
                return {
                    "error": "Falha ao enviar lista por Telegram.",
                    "direct_response": "Não consegui enviar sua lista por Telegram agora."
                }

            return {
                "status": "success",
                "message": "Lista enviada por Telegram com sucesso.",
                "direct_response": f"Pronto, enviei sua lista de {list_type} por Telegram."
            }
                
        return {"error": "Ação desconhecida"}
