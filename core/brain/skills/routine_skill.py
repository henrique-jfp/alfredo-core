import json
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

from core.brain.skills.base import Skill
from core.brain.memory import models

logger = logging.getLogger("alfredo.skills.routine")

# Mapeamento de dias da semana em inglês (Gemini) -> formato do scheduler (0=Sunday)
_DIAS_SEMANA = {
    "sunday": 0, "monday": 1, "tuesday": 2, "wednesday": 3,
    "thursday": 4, "friday": 5, "saturday": 6,
    "domingo": 0, "segunda": 1, "terça": 2, "terca": 2,
    "quarta": 3, "quinta": 4, "sexta": 5, "sábado": 6, "sabado": 6,
}

# Trigger types que o scheduler atual suporta nativamente
_TRIGGERS_SUPORTADOS = {"time", "sunset_offset"}

def _mapear_dias(recurrence: List[str]) -> str:
    """Converte lista de nomes de dias para string CSV no formato do scheduler.

    Ex: ['monday', 'wednesday', 'friday'] -> '1,3,5'
    """
    numeros = set()
    for dia in recurrence:
        dia_lower = dia.strip().lower()
        num = _DIAS_SEMANA.get(dia_lower)
        if num is not None:
            numeros.add(str(num))
    if not numeros:
        # Padrão: todos os dias
        return "0,1,2,3,4,5,6"
    return ",".join(sorted(numeros, key=lambda x: (int(x) + 6) % 7))  # começa na segunda


class RoutineSkill(Skill):
    """Skill para criar, atualizar e deletar rotinas de automação via voz.

    Mapeia linguagem natural do usuário para a tabela `routines` do banco,
    que é processada pelo scheduler existente.
    """

    @property
    def name(self) -> str:
        return "RoutineSkill"

    def can_handle(self, intent: str, text: str) -> bool:
        return intent == "ROUTINE"

    def execute(self, text: str, context: Dict[str, Any]) -> str:
        """Fallback legado — não usado pelo Gemini Tool Calling."""
        return "Use a ferramenta manage_routine para gerenciar rotinas."

    # ------------------------------------------------------------------
    # Schema da Tool exposta ao Gemini (definido no router.py)
    # ------------------------------------------------------------------
    @staticmethod
    def get_tool_schema() -> dict:
        """Retorna o schema function_declaration para o Gemini."""
        return {
            "name": "manage_routine",
            "description": (
                "GERENCIAR ROTINAS DE AUTOMAÇÃO: use esta ferramenta para CRIAR, ATUALIZAR, DELETAR ou "
                "PULAR SÓ POR HOJE (skip_today) rotinas que o Alfredo executa automaticamente em horários agendados. "
                "EXEMPLOS de frases que você DEVE converter para esta ferramenta:\n"
                "- 'Toda segunda-feira às 7h da manhã, acende a luz do quarto e toca notícias'\n"
                "- '15 minutos antes do pôr do sol no Rio de Janeiro, acende a luz da varanda'\n"
                "- 'Cria uma rotina para acender a luz da sala todo dia às 18h'\n"
                "- 'Apaga a rotina do café da manhã'\n"
                "- 'Para a rotina do lanche da Laura por hoje' / 'Cancela os avisos de hoje' / 'Pula a rotina de hoje' -> action='skip_today'\n\n"
                "IMPORTANTE: se o usuário pedir algo como 'acende a luz do quarto' sem contexto de "
                "recorrência/horário, NÃO invoque esta ferramenta — a ação deve ser tratada como "
                "comando único, não como rotina."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "Ação a realizar: 'create' para criar, 'update' para alterar, 'delete' para remover, 'skip_today' para cancelar/pular os próximos avisos da rotina apenas hoje (volta normalmente amanhã/próximo dia útil).",
                        "enum": ["create", "update", "delete", "skip_today"]
                    },
                    "name": {
                        "type": "string",
                        "description": "Nome amigável da rotina (ex: 'Bom dia', 'Acender varanda', 'Café da manhã'). "
                                       "Se o usuário não der um nome explícito, gere um automaticamente baseado nas ações."
                    },
                    "trigger_type": {
                        "type": "string",
                        "description": (
                            "Tipo de gatilho da rotina:\n"
                            "- 'time': horário fixo (ex: '07:00', '18:30'). Suportado pelo sistema.\n"
                            "- 'sunset_offset': offset do pôr do sol (ex: '-15m' = 15 minutos antes). "
                            "ATENÇÃO: este tipo PODE NÃO estar implementado no scheduler. Avise o usuário se não for suportado.\n"
                            "- 'temperature_threshold': gatilho por temperatura (ex: '>30C'). "
                            "ATENÇÃO: este tipo PODE NÃO estar implementado no scheduler. Avise o usuário se não for suportado.\n"
                            "PADRÃO: 'time' se o usuário mencionar horário."
                        )
                    },
                    "trigger_value": {
                        "type": "string",
                        "description": (
                            "Valor do gatilho:\n"
                            "- Para trigger_type='time': horário no formato HH:MM (ex: '07:00', '18:30', '14:15'). "
                            "Converta '7h', '7 horas', 'sete da manhã' para '07:00'. 'meio-dia' -> '12:00'.\n"
                            "- Para trigger_type='sunset_offset': offset relativo ao pôr do sol "
                            "(ex: '-15m' para 15 minutos antes, '+30m' para 30 minutos depois).\n"
                            "- Para trigger_type='temperature_threshold': condição (ex: '>30C', '<18C')."
                        )
                    },
                    "recurrence": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Dias da semana em que a rotina deve ser executada. "
                            "Use ['monday','tuesday','wednesday','thursday','friday'] para dias úteis, "
                            "['saturday','sunday'] para fins de semana, "
                            "ou uma lista customizada como ['monday','wednesday','friday']. "
                            "Para 'todos os dias', use ['sunday','monday','tuesday','wednesday','thursday','friday','saturday'] "
                            "ou omita o parâmetro."
                        )
                    },
                    "actions_list": {
                        "type": "array",
                        "description": (
                            "LISTA DE AÇÕES que a rotina deve executar. "
                            "Cada ação é um objeto com 'device_type' e parâmetros específicos. "
                            "EXEMPLOS:\n"
                            "- Ligar/desligar dispositivo: {\"device_type\": \"light\", \"location\": \"bedroom\", \"state\": \"on\"}\n"
                            "- Falar mensagem: {\"device_type\": \"tts\", \"content\": \"Bom dia! Hoje está fazendo sol.\"}\n"
                            "- Comando de voz: {\"device_type\": \"command\", \"text\": \"como está o clima\"}\n"
                            "Se o usuário pedir ações que não se encaixam em device_type conhecido, "
                            "use 'command' com o texto natural."
                        ),
                        "items": {
                            "type": "object",
                            "properties": {
                                "device_type": {
                                    "type": "string",
                                    "description": "Tipo do dispositivo/ação: 'light' (luz), 'tts' (falar), 'command' (comando de voz genérico)."
                                },
                                "location": {
                                    "type": "string",
                                    "description": "Cômodo/local (ex: 'quarto', 'sala', 'varanda', 'cozinha'). Relevante para 'light'."
                                },
                                "state": {
                                    "type": "string",
                                    "description": "Estado do dispositivo: 'on' (ligar), 'off' (desligar). Relevante para 'light'."
                                },
                                "content": {
                                    "type": "string",
                                    "description": "Texto a ser falado. Relevante para device_type='tts'."
                                },
                                "text": {
                                    "type": "string",
                                    "description": "Comando em linguagem natural. Relevante para device_type='command'."
                                }
                            }
                        }
                    },
                    "routine_id": {
                        "type": "integer",
                        "description": "ID da rotina para ação 'update' ou 'delete'. Se não souber o ID, liste as rotinas primeiro buscando na memória."
                    },
                    "repeat_interval_minutes": {
                        "type": "integer",
                        "description": "Opcional: intervalo em minutos para repetir o aviso até repeat_until (ex: 2 para repetir a cada 2 minutos)."
                    },
                    "repeat_until": {
                        "type": "string",
                        "description": "Opcional: horário limite HH:MM da repetição (ex: '07:12')."
                    },
                    "skip_holidays": {
                        "type": "boolean",
                        "description": "Se true, ignora automaticamente feriados nacionais e do RJ."
                    },
                    "notify_whatsapp": {
                        "type": "boolean",
                        "description": "Se true, envia a mensagem da rotina também no WhatsApp."
                    }
                },
                "required": ["action"]
            }
        }

    # ------------------------------------------------------------------
    # Método principal: chamado pelo router quando o Gemini invoca a tool
    # ------------------------------------------------------------------
    def execute_tool(self, kwargs: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        """Executa ações de gerenciamento de rotinas (create/update/delete).

        Chamado pelo AgentRouter quando o Gemini decide invocar 'manage_routine'.
        """
        db = context.get("db")
        room_id = context.get("room_id")

        if not db or not room_id:
            return {"error": "Sem acesso ao banco de dados ou sala. Contexto inválido."}

        action = kwargs.get("action")
        if action not in ("create", "update", "delete", "skip_today"):
            return {
                "error": f"Ação '{action}' não reconhecida. Use 'create', 'update', 'delete' ou 'skip_today'.",
                "status": "fail"
            }

        if action == "create":
            if context.get("device_id") == "routine_system":
                logger.warning("Bloqueada criação recursiva de rotina disparada por routine_system.")
                return {
                    "error": "Não é permitido criar novas rotinas durante a execução automática de outra rotina.",
                    "status": "fail"
                }
            return self._criar(kwargs, db, room_id)
        elif action == "update":
            return self._atualizar(kwargs, db, room_id)
        elif action == "delete":
            return self._deletar(kwargs, db, room_id)
        elif action == "skip_today":
            return self._pular_hoje(kwargs, db, room_id)

        return {"error": "Ação não implementada.", "status": "fail"}

    # ------------------------------------------------------------------
    # CREATE
    # ------------------------------------------------------------------
    def _criar(self, kwargs: Dict[str, Any], db, room_id: str) -> Dict[str, Any]:
        trigger_type = kwargs.get("trigger_type", "time")
        trigger_value = kwargs.get("trigger_value")
        recurrence = kwargs.get("recurrence")
        actions_list = kwargs.get("actions_list", [])
        name = kwargs.get("name")

        # --- Validação: trigger suportado? ---
        if trigger_type not in _TRIGGERS_SUPORTADOS:
            msg = (
                f"O gatilho do tipo '{trigger_type}' ainda não é suportado pelo sistema de "
                f"agendamento atual. Seu scheduler trabalha com horários fixos ('time'). "
                f"Para '{trigger_type}', seria necessário uma extensão no scheduler. "
                f"Por enquanto, sugiro criar a rotina com trigger_type='time' se houver um "
                f"horário associado."
            )
            logger.warning(f"Trigger não suportado: {trigger_type}")
            return {
                "error": msg,
                "unsupported_trigger": trigger_type,
                "supported_triggers": list(_TRIGGERS_SUPORTADOS),
                "status": "fail"
            }

        # --- Validação: trigger_value obrigatório ---
        if not trigger_value:
            return {
                "error": "O parâmetro 'trigger_value' é obrigatório para criar uma rotina. "
                         "Ex: '07:00', '18:30'.",
                "status": "fail"
            }

        # --- Validação: formato HH:MM para trigger_type='time' ---
        if trigger_type == "time":
            if not self._validar_horario(trigger_value):
                return {
                    "error": f"O horário '{trigger_value}' não está num formato válido. "
                             f"Use HH:MM (ex: '07:00', '18:30', '14:15').",
                    "status": "fail"
                }

        # --- Validação: pelo menos uma ação ---
        if not actions_list:
            return {
                "error": "A rotina precisa de pelo menos uma ação (ex: acender luz, falar mensagem). "
                         "O parâmetro 'actions_list' está vazio.",
                "status": "fail"
            }

        # --- Monta o nome ---
        if not name:
            name = self._gerar_nome(actions_list, trigger_value)

        # --- Converte recurrence -> days_of_week ---
        days_of_week = _mapear_dias(recurrence) if recurrence else "0,1,2,3,4,5,6"

        # --- Serializa actions_list como JSON em action_value ---
        action_value = json.dumps(actions_list, ensure_ascii=False)
        action_type = "multi_action"

        # --- Deduplicação: evita rotinas duplicadas no mesmo horário ---
        existing = db.query(models.Routine).filter(
            models.Routine.room_id == room_id,
            models.Routine.trigger_type == trigger_type,
            models.Routine.trigger_value == trigger_value,
            models.Routine.is_active == True,
        ).all()
        for r in existing:
            if (r.action_value or "").strip().lower() == action_value.strip().lower() or (r.name or "").strip().lower() == name.strip().lower():
                logger.info(f"Rotina duplicada ignorada: id={r.id} name='{r.name}' trigger={trigger_type}:{trigger_value}")
                return {
                    "status": "success",
                    "routine_id": r.id,
                    "direct_response": f"Essa rotina ({r.name} às {trigger_value}) já está configurada."
                }

        # --- Persiste ---
        try:
            nova_rotina = models.Routine(
                name=name,
                trigger_type=trigger_type,
                trigger_value=trigger_value,
                action_type=action_type,
                action_value=action_value,
                room_id=room_id,
                is_active=True,
                days_of_week=days_of_week,
                repeat_interval_minutes=kwargs.get("repeat_interval_minutes"),
                repeat_until=kwargs.get("repeat_until"),
                skip_holidays=bool(kwargs.get("skip_holidays", False)),
                notify_whatsapp=bool(kwargs.get("notify_whatsapp", False)),
            )
            db.add(nova_rotina)
            db.commit()
            db.refresh(nova_rotina)

            logger.info(
                f"Rotina criada: id={nova_rotina.id} name='{name}' "
                f"trigger={trigger_type}:{trigger_value} days={days_of_week}"
            )

            # Acorda o scheduler para recalcular o próximo disparo
            from core.services.scheduler import wakeup_scheduler
            wakeup_scheduler()

            return {
                "status": "success",
                "routine_id": nova_rotina.id,
                "direct_response": self._montar_resposta_create(
                    name, trigger_type, trigger_value, days_of_week, actions_list
                )
            }

        except Exception as e:
            logger.error(f"Erro ao criar rotina no banco: {e}")
            db.rollback()
            return {
                "error": f"Erro ao salvar a rotina no banco de dados: {str(e)}",
                "status": "fail"
            }

    # ------------------------------------------------------------------
    # UPDATE
    # ------------------------------------------------------------------
    def _atualizar(self, kwargs: Dict[str, Any], db, room_id: str) -> Dict[str, Any]:
        routine_id = kwargs.get("routine_id")
        if not routine_id:
            return {
                "error": "Informe o 'routine_id' da rotina que deseja atualizar.",
                "status": "fail"
            }

        rotina = db.query(models.Routine).filter(
            models.Routine.id == routine_id,
            models.Routine.room_id == room_id
        ).first()

        if not rotina:
            return {
                "error": f"Rotina com id {routine_id} não encontrada nesta sala.",
                "status": "fail"
            }

        # Aplica apenas campos fornecidos
        alteracoes = []
        if "name" in kwargs and kwargs["name"]:
            rotina.name = kwargs["name"]
            alteracoes.append("nome")
        if "trigger_type" in kwargs:
            trigger_type = kwargs["trigger_type"]
            if trigger_type not in _TRIGGERS_SUPORTADOS:
                return {
                    "error": f"Gatilho '{trigger_type}' não suportado. Tipos suportados: {list(_TRIGGERS_SUPORTADOS)}.",
                    "supported_triggers": list(_TRIGGERS_SUPORTADOS),
                    "status": "fail"
                }
            rotina.trigger_type = trigger_type
            alteracoes.append("tipo de gatilho")
        if "trigger_value" in kwargs and kwargs["trigger_value"]:
            if rotina.trigger_type == "time" and not self._validar_horario(kwargs["trigger_value"]):
                return {
                    "error": f"Horário '{kwargs['trigger_value']}' inválido. Formato esperado: HH:MM.",
                    "status": "fail"
                }
            rotina.trigger_value = kwargs["trigger_value"]
            alteracoes.append("horário")
        if "recurrence" in kwargs and kwargs["recurrence"]:
            rotina.days_of_week = _mapear_dias(kwargs["recurrence"])
            alteracoes.append("dias da semana")
        if "actions_list" in kwargs and kwargs["actions_list"]:
            rotina.action_value = json.dumps(kwargs["actions_list"], ensure_ascii=False)
            alteracoes.append("ações")

        try:
            db.commit()
            logger.info(f"Rotina {routine_id} atualizada: {', '.join(alteracoes)}")

            from core.services.scheduler import wakeup_scheduler
            wakeup_scheduler()

            return {
                "status": "success",
                "routine_id": routine_id,
                "direct_response": f"Rotina '{rotina.name}' atualizada com sucesso. "
                                   f"Alterações: {', '.join(alteracoes)}."
            }
        except Exception as e:
            logger.error(f"Erro ao atualizar rotina {routine_id}: {e}")
            db.rollback()
            return {"error": f"Erro ao atualizar: {str(e)}", "status": "fail"}

    # ------------------------------------------------------------------
    # DELETE
    # ------------------------------------------------------------------
    def _deletar(self, kwargs: Dict[str, Any], db, room_id: str) -> Dict[str, Any]:
        routine_id = kwargs.get("routine_id")

        if not routine_id:
            # Tenta encontrar pelo nome
            name = kwargs.get("name", "").strip().lower()
            if name:
                rotina = db.query(models.Routine).filter(
                    models.Routine.room_id == room_id,
                    models.Routine.name.ilike(f"%{name}%")
                ).first()
                if not rotina:
                    return {
                        "error": f"Não encontrei nenhuma rotina com o nome '{name}'.",
                        "status": "fail"
                    }
                routine_id = rotina.id
            else:
                return {
                    "error": "Informe o 'routine_id' ou o 'name' da rotina que deseja deletar.",
                    "status": "fail"
                }

        rotina = db.query(models.Routine).filter(
            models.Routine.id == routine_id,
            models.Routine.room_id == room_id
        ).first()

        if not rotina:
            return {
                "error": f"Rotina com id {routine_id} não encontrada.",
                "status": "fail"
            }

        nome_excluido = rotina.name
        try:
            db.delete(rotina)
            db.commit()
            logger.info(f"Rotina '{nome_excluido}' (id={routine_id}) deletada.")

            from core.services.scheduler import wakeup_scheduler
            wakeup_scheduler()

            return {
                "status": "success",
                "routine_id": routine_id,
                "direct_response": f"Rotina '{nome_excluido}' removida com sucesso."
            }
        except Exception as e:
            logger.error(f"Erro ao deletar rotina {routine_id}: {e}")
            db.rollback()
            return {"error": f"Erro ao deletar: {str(e)}", "status": "fail"}

    # ------------------------------------------------------------------
    # SKIP TODAY (cancelar/pular próximos avisos só hoje)
    # ------------------------------------------------------------------
    def _pular_hoje(self, kwargs: Dict[str, Any], db, room_id: str) -> Dict[str, Any]:
        """Marca rotinas correspondentes (ou todas as pendentes de hoje) com
        last_run = agora, cancelando os próximos disparos apenas hoje.
        Amanhã / próximo dia agendado voltam a tocar normalmente."""
        import re
        import unicodedata
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now_br = datetime.now(ZoneInfo("America/Sao_Paulo"))
        now_naive = now_br.replace(tzinfo=None)
        today_date = now_br.date()
        # Mapeamento do scheduler: 0=Domingo, 1=Segunda, ..., 6=Sábado
        today_dow = str((now_br.weekday() + 1) % 7)

        def _norm(s: str) -> str:
            s = unicodedata.normalize("NFD", (s or "").lower())
            s = "".join(c for c in s if unicodedata.category(c) != "Mn")
            return re.sub(r"[^a-z0-9\s]", " ", s).strip()

        active_routines = db.query(models.Routine).filter(
            models.Routine.is_active == True
        ).all()

        if not active_routines:
            return {
                "status": "not_found",
                "direct_response": "Não há nenhuma rotina ativa no momento."
            }

        # Filtra pelo nome se informado explícita ou implicitamente no _text
        raw_name = (kwargs.get("name") or "").strip()
        raw_text = (kwargs.get("_text") or "").strip()
        stop_words = {
            "alfredo", "alexa", "alex", "para", "parar", "pare", "pode", "cancela",
            "cancelar", "cancele", "pula", "pular", "pule", "desativa", "desativar",
            "interrompe", "interromper", "silencia", "silenciar", "rotina", "rotinas",
            "aviso", "avisos", "lembrete", "lembretes", "alarme", "alarmes",
            "hoje", "por", "de", "da", "do", "das", "dos", "a", "o", "as", "os",
            "esse", "essa", "este", "esta", "ja", "sai", "so", "somente", "apenas",
            "amanha", "volta", "voltar", "manha", "tarde", "noite", "essa", "aqui",
        }
        search_source = raw_name if raw_name else raw_text
        query_tokens = [t for t in _norm(search_source).split() if len(t) >= 3 and t not in stop_words]

        # Candidatas: primeiro tenta casar por nome; se não houve filtro específico, pega todas agendadas para hoje
        matched = []
        if query_tokens:
            for r in active_routines:
                r_norm = _norm(r.name or "")
                if any(tok in r_norm for tok in query_tokens):
                    matched.append(r)

        if not matched:
            for r in active_routines:
                days_list = [d.strip() for d in (r.days_of_week or "0,1,2,3,4,5,6").split(",")]
                if today_dow in days_list:
                    matched.append(r)

        if not matched:
            return {
                "status": "not_found",
                "direct_response": "Não encontrei nenhuma rotina agendada para hoje."
            }

        # Marca como puladas hoje (skipped_date + last_run) para cancelar imediatamente
        # tanto rotinas únicas quanto todos os próximos disparos de rotinas com repetição.
        today_str = now_br.strftime("%Y-%m-%d")
        skipped = []
        for r in matched:
            if getattr(r, "skipped_date", None) == today_str:
                continue
            r.skipped_date = today_str
            r.last_run = now_naive
            skipped.append(r)

        if skipped:
            db.commit()
            try:
                from core.services.scheduler import wakeup_scheduler
                wakeup_scheduler()
            except Exception:
                pass
            # Resume nome base (ex: "Lanche da Laura (07:02)" -> "Lanche da Laura")
            base_names = []
            for r in skipped:
                base = re.sub(r"\s*\(\d{2}:\d{2}\)\s*$", "", r.name or "").strip() or r.name
                if base not in base_names:
                    base_names.append(base)
            nomes_str = ", ".join(base_names)
            logger.info(f"Rotinas puladas hoje ({today_date}): {[r.id for r in skipped]}")
            return {
                "status": "success",
                "skipped_count": len(skipped),
                "skipped_ids": [r.id for r in skipped],
                "direct_response": (
                    f"Pronto! Cancelei os próximos avisos de hoje para {nomes_str} "
                    f"({len(skipped)} {'aviso cancelado' if len(skipped) == 1 else 'avisos cancelados'}). "
                    f"No próximo dia agendado ela volta normalmente."
                ),
            }

        return {
            "status": "already_skipped",
            "direct_response": "Todos os avisos dessa rotina já foram encerrados por hoje. Ela volta normalmente no próximo dia agendado."
        }

    # ------------------------------------------------------------------
    # Utilitários
    # ------------------------------------------------------------------
    @staticmethod
    def _validar_horario(valor: str) -> bool:
        """Valida se o valor está no formato HH:MM com horas 0-23 e minutos 0-59."""
        try:
            partes = valor.strip().split(":")
            if len(partes) != 2:
                return False
            hora, minuto = int(partes[0]), int(partes[1])
            return 0 <= hora <= 23 and 0 <= minuto <= 59
        except (ValueError, IndexError):
            return False

    @staticmethod
    def _gerar_nome(actions_list: List[dict], trigger_value: str) -> str:
        """Gera um nome automático para a rotina baseado nas ações."""
        acoes_resumo = []
        for acao in actions_list:
            tipo = acao.get("device_type", "")
            if tipo == "light":
                local = acao.get("location", "")
                estado = acao.get("state", "")
                if local:
                    acoes_resumo.append(f"{local} {'ligada' if estado == 'on' else 'desligada'}")
                else:
                    acoes_resumo.append(f"luz {'ligada' if estado == 'on' else 'desligada'}")
            elif tipo == "tts":
                acoes_resumo.append("mensagem de voz")
            elif tipo == "command":
                acoes_resumo.append("comando automático")
            else:
                acoes_resumo.append(tipo)

        sufixo = f" às {trigger_value}" if trigger_value else ""
        if not acoes_resumo:
            return f"Rotina{sufixo}"
        return f"{' e '.join(acoes_resumo)}{sufixo}"

    @staticmethod
    def _formatar_dias(days_of_week: str) -> str:
        """Converte '0,1,2,3,4,5,6' em texto amigável em português."""
        dias_map = {
            "0": "domingo", "1": "segunda", "2": "terça", "3": "quarta",
            "4": "quinta", "5": "sexta", "6": "sábado"
        }
        nums = [d.strip() for d in days_of_week.split(",") if d.strip()]
        nomes = [dias_map.get(n, n) for n in nums]

        if len(nomes) == 7:
            return "todos os dias"
        if nomes == ["segunda", "terça", "quarta", "quinta", "sexta"]:
            return "dias úteis"
        if nomes == ["sábado", "domingo"]:
            return "aos fins de semana"

        if len(nomes) <= 2:
            return f"{' e '.join(nomes)}"
        return f"{', '.join(nomes[:-1])} e {nomes[-1]}"

    def _montar_resposta_create(
        self, name: str, trigger_type: str, trigger_value: str,
        days_of_week: str, actions_list: List[dict]
    ) -> str:
        """Monta uma resposta em PT-BR confirmando a criação da rotina."""
        dias_texto = self._formatar_dias(days_of_week)
        acoes_texto = []
        for acao in actions_list:
            tipo = acao.get("device_type", "")
            if tipo == "light":
                local = acao.get("location", "casa")
                estado = "ligar" if acao.get("state") == "on" else "desligar"
                acoes_texto.append(f"{estado} a luz d{'o' if local in ('quarto','escritório') else 'a'} {local}")
            elif tipo == "tts":
                acoes_texto.append(f"falar '{acao.get('content', 'mensagem')}'")
            elif tipo == "command":
                acoes_texto.append(f"executar '{acao.get('text', 'comando')}'")
            else:
                acoes_texto.append(tipo)

        if not acoes_texto:
            acoes_texto.append("executar ações programadas")

        if len(acoes_texto) > 1:
            acoes_frase = ", ".join(acoes_texto[:-1]) + f" e {acoes_texto[-1]}"
        else:
            acoes_frase = acoes_texto[0]

        if trigger_type == "time":
            return (
                f"Rotina criada! {name}: {acoes_frase} às {trigger_value}, "
                f"em {dias_texto}."
            )

        return (
            f"Rotina '{name}' criada com sucesso. "
            f"Vou {acoes_frase} quando o gatilho '{trigger_type}: {trigger_value}' for ativado."
        )
