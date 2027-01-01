import json
import logging
import re
from typing import Any, Dict, List, Optional

import google.generativeai as genai

from core.brain.skills.base import Skill
from core.services.key_manager import configure_genai, next_gemini_key

logger = logging.getLogger("alfredo.skills.recipe")

_SPECIFIC_RECIPE_HINTS = (
    "melhor receita", "original", "autêntic", "autentic", "vovó", "vovo",
    "chef", "rita lobo", "paola", "jacquin", "fogaça", "ana maria",
    "tudogostoso", "tudo gostoso", "panelinha", "fermentação", "hidratac",
    "confeitaria", "profissional", "tradicional",
)


def _extract_json_block(raw: str) -> Optional[Dict[str, Any]]:
    """Extrai o primeiro objeto JSON válido de uma resposta de texto."""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _load_recipe_from_session(context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Carrega os dados estruturados da receita ativa na SessionState do cômodo."""
    db = context.get("db")
    room_id = context.get("room_id")
    if not db or not room_id:
        return None
    from core.brain.memory import models

    session = db.query(models.SessionState).filter(
        models.SessionState.room_id == room_id,
        models.SessionState.skill_name == "manage_recipe",
    ).first()
    if not session or not session.state_data:
        return None
    try:
        data = json.loads(session.state_data)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _should_web_search_recipe(query: str, raw_text: str) -> bool:
    combined = f"{query} {raw_text}".lower()
    return any(h in combined for h in _SPECIFIC_RECIPE_HINTS)


def _generate_structured_recipe(
    query: str,
    raw_text: str = "",
    concise: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Gera (e opcionalmente ancora via web_search) uma receita estruturada em JSON:
      {"title": str, "ingredients": [str, ...], "steps": [str, ...]}
    """
    web_context = ""
    if _should_web_search_recipe(query, raw_text):
        try:
            from core.brain.skills.web_search_skill import WebSearchSkill
            ws = WebSearchSkill()
            found = ws._search(f"receita {query} ingredientes modo de preparo", max_results=4)
            if found:
                web_context = f"\nReferência encontrada na web:\n{found}\n"
        except Exception as e:
            logger.debug("Busca web opcional de receita falhou: %s", e)

    style_note = (
        "Adapte o número de etapas à complexidade real do prato: receitas simples podem ter 3 a 4 passos diretos; "
        "receitas elaboradas devem ter 6 a 10 etapas bem organizadas, sempre incluindo tempos, temperaturas e o ponto "
        "visual/textura ideal (sem ser prolixo, mas sem pular detalhes importantes)."
        if concise
        else "Adapte entre 4 e 10 etapas lógicas conforme a complexidade do prato, incluindo tempos, temperaturas e ponto visual."
    )

    prompt = (
        f"Você é um Chef de Cozinha experiente e preciso.\n"
        f"Monte a melhor receita para: '{query}'.{web_context}\n"
        f"{style_note}\n"
        "Responda EXCLUSIVAMENTE com um JSON válido no formato:\n"
        "{\n"
        '  "title": "Nome do Prato",\n'
        '  "ingredients": ["item com medida 1", "item com medida 2"],\n'
        '  "steps": ["Passo 1 claro sem prefixo numérico", "Passo 2 claro sem prefixo numérico"]\n'
        "}\n"
        "Regras:\n"
        "- Sem markdown, sem explicação fora do JSON.\n"
        "- Não coloque 'Passo 1:' dentro das strings de steps.\n"
        "- Use medidas práticas brasileiras (gramas, xícaras, colheres de sopa)."
    )

    current_key, _, _ = next_gemini_key()
    if not current_key:
        return None

    try:
        configure_genai(current_key)
        model = genai.GenerativeModel(
            model_name="gemini-3.1-flash-lite",
            generation_config=genai.GenerationConfig(temperature=0.4),
        )
        resp = model.generate_content(prompt)
        data = _extract_json_block(getattr(resp, "text", "") or "")
        if not data:
            return None
        ingredients = [str(x).strip() for x in (data.get("ingredients") or []) if str(x).strip()]
        steps = [str(x).strip() for x in (data.get("steps") or []) if str(x).strip()]
        if not ingredients or not steps:
            return None
        # Remove eventuais prefixos "1. " ou "Passo 1: " que o modelo tenha colocado
        cleaned_steps = [
            re.sub(r"^(?:passo\s*\d+\s*[:.-]\s*|\d+[.)]\s*)", "", s, flags=re.IGNORECASE).strip()
            for s in steps
        ]
        return {
            "title": str(data.get("title") or query).strip(),
            "ingredients": ingredients,
            "steps": cleaned_steps,
        }
    except Exception as e:
        logger.warning("Falha ao estruturar receita '%s': %s", query, e)
        return None


def _format_whatsapp_ingredients(recipe: Dict[str, Any]) -> str:
    lines = [f"🍽️ *Receita: {recipe['title']}*", "", "📝 *Ingredientes:*"]
    for item in recipe["ingredients"]:
        lines.append(f"• {item}")
    return "\n".join(lines)


def _format_whatsapp_steps(recipe: Dict[str, Any]) -> str:
    steps = recipe["steps"]
    lines = [f"👨‍🍳 *Modo de preparo ({len(steps)} passos):*", ""]
    for idx, step_text in enumerate(steps, start=1):
        lines.append(f"{idx}. {step_text}")
    lines.append("")
    lines.append("_Se tiver alguma dúvida durante o preparo, é só me perguntar aqui!_")
    return "\n".join(lines)


def _format_spoken_all_steps(recipe: Dict[str, Any]) -> str:
    steps = recipe["steps"]
    total = len(steps)
    ordinals = [
        "Primeiro", "Segundo", "Terceiro", "Quarto", "Quinto",
        "Sexto", "Sétimo", "Oitavo", "Nono", "Décimo",
    ]
    parts = [
        f"Vamos preparar {recipe['title']}.",
        f"Os ingredientes já estão aí no texto. Separei o preparo em {total} passos didáticos.",
    ]
    for idx, step_text in enumerate(steps, start=1):
        if idx == total and total > 1:
            label = "Por último, passo final"
        elif idx <= len(ordinals):
            label = f"{ordinals[idx - 1]} passo"
        else:
            label = f"Passo {idx}"
        parts.append(f"{label}: {step_text}")
    parts.append("Se tiver alguma dúvida durante o preparo, é só me chamar aqui.")
    return " ".join(parts)


class RecipeSkill(Skill):
    @property
    def name(self) -> str:
        return "RecipeSkill"

    def can_handle(self, intent: str, text: str) -> bool:
        return intent == "RECIPE"

    def execute(self, text: str, context: Dict[str, Any]) -> str:
        return "Para qual prato você gostaria da receita?"

    def execute_tool(self, kwargs: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        action = (kwargs.get("action") or "recipe").strip().lower()
        query = (kwargs.get("query") or "").strip()
        raw_text = (kwargs.get("_text") or "").strip()
        is_whatsapp = context.get("source") == "whatsapp"
        wants_audio = bool(context.get("wants_audio", False))

        logger.info(f"RecipeSkill -> action={action}, query={query!r}, whatsapp={is_whatsapp}")

        if action == "recipe":
            if not query:
                return {
                    "direct_response": "Qual prato você quer aprender? Posso ensinar risoto, carbonara, strogonoff...",
                    "status": "fail",
                }

            recipe = _generate_structured_recipe(query, raw_text=raw_text, concise=is_whatsapp)
            if not recipe:
                # Fallback gracioso para instrução interna caso a geração JSON falhe
                return {
                    "internal_instruction": (
                        f"O usuário pediu a receita de: {query}. "
                        "Liste os ingredientes e o primeiro passo de forma clara e objetiva."
                    ),
                    "status": "success",
                    "session": {"params": {"query": query, "step": 1}},
                }

            session_params = {
                "query": query,
                "title": recipe["title"],
                "ingredients": recipe["ingredients"],
                "steps": recipe["steps"],
                "step": 1,
            }

            if is_whatsapp:
                ing_msg = _format_whatsapp_ingredients(recipe)
                steps_msg = _format_whatsapp_steps(recipe)
                extra_msgs = context.setdefault("extra_wa_messages", [])
                # Mensagem 1: ingredientes sempre em texto
                extra_msgs.append(ing_msg)
                if wants_audio:
                    # Usuário mandou áudio: envia passos em texto E áudio narrado dos passos
                    extra_msgs.append(steps_msg)
                    return {
                        "direct_response": _format_spoken_all_steps(recipe),
                        "status": "success",
                        "session": {"params": session_params},
                    }
                # Usuário mandou texto: Mensagem 1 = ingredientes, Mensagem 2 = passos
                return {
                    "direct_response": steps_msg,
                    "status": "success",
                    "session": {"params": session_params},
                }

            # Satélite / Voz: entrega ingredientes + Passo 1 de forma falada
            ing_spoken = ", ".join(recipe["ingredients"])
            total = len(recipe["steps"])
            spoken = (
                f"Receita de {recipe['title']}. "
                f"Ingredientes: {ing_spoken}. "
                f"Passo 1 de {total}: {recipe['steps'][0]} "
                "Quando estiver pronto, peça o próximo passo."
            )
            return {
                "direct_response": spoken,
                "status": "success",
                "session": {"params": session_params},
            }

        if action in {"next_step", "prev_step", "repeat_step", "ingredients"}:
            saved = _load_recipe_from_session(context)
            if not saved or not saved.get("steps"):
                return {
                    "direct_response": "Não encontrei uma receita ativa agora. Qual prato você quer preparar?",
                    "status": "fail",
                }

            steps: List[str] = saved["steps"]
            total = len(steps)
            current = int(saved.get("step") or 1)
            title = saved.get("title") or saved.get("query") or "sua receita"

            if action == "ingredients":
                ing_list = saved.get("ingredients") or []
                if is_whatsapp:
                    return {
                        "direct_response": _format_whatsapp_ingredients({"title": title, "ingredients": ing_list}),
                        "status": "success",
                    }
                return {
                    "direct_response": f"Ingredientes de {title}: {', '.join(ing_list)}.",
                    "status": "success",
                }

            if action == "next_step":
                if current >= total:
                    return {
                        "direct_response": f"Você já concluiu o último passo de {title}! Receita encerrada, bom apetite!",
                        "status": "success",
                        "session": {"end": True},
                    }
                new_step = current + 1
            elif action == "prev_step":
                new_step = max(1, current - 1)
            else:
                new_step = min(max(1, current), total)

            updated_params = dict(saved)
            updated_params["step"] = new_step
            prefix = f"Último passo, {new_step} de {total}" if new_step == total else f"Passo {new_step} de {total}"
            suffix = " Quando terminar, é só avisar!" if new_step == total else ""
            return {
                "direct_response": f"{prefix}: {steps[new_step - 1]}{suffix}",
                "status": "success",
                "session": {"params": updated_params},
            }

        if action == "finish":
            return {
                "status": "success",
                "session": {"end": True},
                "direct_response": "Receita encerrada! Bom apetite!",
            }

        if action == "pairing":
            return {
                "internal_instruction": (
                    f"O usuário perguntou sobre harmonização de vinhos e comidas envolvendo: {query}. "
                    "Assuma a persona de um Sommelier sofisticado e dê uma sugestão breve, "
                    "citando uvas e queijos ou carnes que combinam."
                ),
                "status": "success",
                "session": {"end": True},
            }

        return {
            "status": "success",
            "session": {"end": True},
            "direct_response": "Ação desconhecida. Como posso ajudar?",
        }
