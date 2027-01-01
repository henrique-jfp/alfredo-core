import os
import json
import logging
import re
import time
import threading
import google.generativeai as genai
from google.api_core import exceptions as google_exceptions
from typing import Dict, Any
from core.brain.skills.weather_skill import WeatherSkill
from core.brain.skills.traffic_skill import TrafficSkill
from core.brain.skills.list_skill import ListSkill
from core.brain.skills.time_skill import TimeSkill
from core.brain.skills.media_skill import MediaSkill
from core.brain.skills.quiz_skill import QuizSkill
from core.brain.skills.calendar_skill import CalendarSkill
from core.brain.skills.timer_skill import TimerSkill
from core.brain.skills.recipe_skill import RecipeSkill
from core.brain.skills.dream_skill import DreamSkill
from core.brain.skills.memory_skill import MemorySkill
from core.brain.skills.translate_skill import TranslateSkill
from core.brain.skills.news_skill import NewsSkill
from core.brain.skills.music_skill import MusicSkill
from core.brain.skills.tv_skill import TVSkill
from core.brain.skills.youtube_skill import YouTubeSkill
from core.brain.skills.find_phone_skill import FindPhoneSkill
from core.brain.skills.routine_skill import RoutineSkill
from core.brain.skills.smart_home_skill import SmartHomeSkill
from core.brain.skills.book_reading_skill import BookReadingSkill
from core.brain.skills.web_search_skill import WebSearchSkill
from core.brain.skills.ambience_skill import AmbienceSkill
from core.brain.skills.announce_skill import AnnounceSkill
from core.services.key_manager import (
    next_gemini_key, next_groq_key,
    mark_gemini_cooldown, mark_gemini_invalid, mark_groq_cooldown,
    is_gemini_auth_error, is_gemini_rate_limit_error,
    get_simple_status, reload_keys,
    configure_genai
)

logger = logging.getLogger("alfredo.agent")

# Funções legadas mantidas para compatibilidade com imports externos
def get_gemini_key_status():
    """Compatibilidade: retorna (total_keys, current_idx, global_requests)."""
    status = get_simple_status()
    return status["gemini_total_keys"], 1, status["gemini_total_requests"]

class AgentRouter:
    def __init__(self):
        self.skills = {
            "get_weather": WeatherSkill(),
            "get_traffic": TrafficSkill(),
            "manage_list": ListSkill(),
            "manage_timer": TimerSkill(),
            "get_time": TimeSkill(),
            "search_media": MediaSkill(),
            "manage_music": MusicSkill(),
            "manage_quiz": QuizSkill(),
            "manage_recipe": RecipeSkill(),
            "manage_calendar": CalendarSkill(),
            "log_dream": DreamSkill(),
            "manage_memory": MemorySkill(),
            "translate": TranslateSkill(),
            "get_news": NewsSkill(),
            "manage_tv": TVSkill(),
            "play_youtube": YouTubeSkill(),
            "manage_routine": RoutineSkill(),
            "manage_smart_device": SmartHomeSkill(),
            "manage_book_reading": BookReadingSkill(),
            "web_search": WebSearchSkill(),
            "set_ambient": AmbienceSkill(),
            "stop_ambient": AmbienceSkill(),
            "announce_message": AnnounceSkill(),
            "find_phone": FindPhoneSkill(),
        }
        # Groq client será criado sob demanda com a chave selecionada
        self._groq_client_cache = {}
                
        # Semantic Router Local (Fast Interceptor)
        from core.brain.semantic_router import FastSemanticRouter
        self.semantic_router = FastSemanticRouter()

    def _get_tools_schema(self):
        return [
            {
                "function_declarations": [
                    {
                        "name": "get_weather",
                        "description": "Obtém a previsão do tempo para um local e data",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "location": {"type": "string", "description": "Cidade ou local alvo. Opcional."},
                                "date": {"type": "string", "description": "Data alvo em linguagem natural. Ex: 'hoje', 'amanhã', 'depois de amanhã', 'próxima terça', 'sexta', 'semana que vem', 'mês que vem', 'daqui a 3 dias'"}
                            }
                        }
                    },
                    {
                        "name": "get_traffic",
                        "description": "Acione SEMPRE que o usuário perguntar sobre trânsito, tempo de viagem ou rota. NUNCA pergunte sobre meio de transporte.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "origin": {"type": "string", "description": "Origem. Se omitido, use 'casa'."},
                                "destination": {"type": "string", "description": "Destino. Se omitido, use 'trabalho'."}
                            }
                        }
                    },
                    {
                        "name": "manage_list",
                        "description": (
                            "GERENCIAR LISTAS: use esta ferramenta OBRIGATORIAMENTE para criar listas, listar todas as listas, "
                            "adicionar, ler, remover, limpar ou enviar via WhatsApp itens em listas. NÃO responda como texto — execute a ferramenta.\n"
                            "REGRAS:\n"
                            "- Lista padrão (quando o usuário não especifica outra): use list_type='compras'.\n"
                            "- Listas específicas (ex: utilidades, shopee, churrasco, farmácia): use list_type='compras_<nome>'.\n"
                            "- Quando o usuário pedir para CRIAR uma nova lista (com ou sem itens), use action='create' com list_type='compras_<nome>' e items=[...].\n"
                            "- Quando o usuário pedir para REMOVER/TIRAR/APAGAR um ou mais itens específicos (ex: 'remover filtro da lista utilidade'), use SEMPRE action='remove' com items=[...]. NUNCA use action='clear' para remover um item específico — 'clear' é APENAS para limpar/esvaziar a lista inteira.\n"
                            "- Quando o usuário perguntar quais listas existem, use action='list_all'."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {
                                    "type": "string",
                                    "description": "Ação: 'create' (criar nova lista específica, opcionalmente já com items), 'add' (adicionar itens), 'read' (ler lista), 'send' (enviar lista com checklist), 'remove' (remover itens), 'clear' (esvaziar lista), 'list_all' (listar todas as listas existentes)",
                                    "enum": ["create", "add", "read", "send", "remove", "clear", "list_all"]
                                },
                                "list_type": {
                                    "type": "string",
                                    "description": "Tipo da lista: 'compras' (padrão), 'tarefas', ou 'compras_<nome>' para listas específicas (ex: 'compras_shopee', 'compras_utilidades')."
                                },
                                "items": {
                                    "type": "array", 
                                    "items": {"type": "string"},
                                    "description": "Itens a adicionar ou remover (para ações 'create', 'add' e 'remove')"
                                }
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "manage_timer",
                        "description": "GERENCIAR ALARMES E TIMERS: use esta ferramenta OBRIGATORIAMENTE para criar, listar, adiar (soneca) ou deletar alarmes, despertadores ou cronômetros. Se o usuário pedir múltiplos timers na mesma frase, CHAME ESTA FERRAMENTA MÚLTIPLAS VEZES (uma para cada timer). NUNCA responda que o alarme foi criado sem acionar esta ferramenta.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "Ação a realizar: 'create', 'list', 'delete' ou 'snooze' (soneca)"},
                                "duration_seconds": {"type": "integer", "description": "Duração em segundos para timers relativos ou soneca (ex: daqui a 5 min = 300)"},
                                "target_hour": {"type": "integer", "description": "Hora absoluta (0-23) para alarmes ou despertadores (ex: às 7 da manhã = 7, às 3 da tarde = 15)"},
                                "target_minute": {"type": "integer", "description": "Minuto absoluto (0-59) para alarmes (ex: 7h43 = 43). Padrão é 0."},
                                "message": {"type": "string", "description": "Mensagem ou motivo do alarme/lembrete (ou nome do timer ao cancelar)"},
                                "target_room": {"type": "string", "description": "Cômodo onde o timer/alarme deve tocar. Use 'all' para tocar na casa toda, ou um ID específico. Deixe vazio para usar o cômodo atual."},
                                "notify_whatsapp": {"type": "boolean", "description": "Se True, envia também uma notificação no WhatsApp quando o timer/alarme disparar."},
                                "call_whatsapp": {"type": "boolean", "description": "Se True, além da mensagem, dispara uma ligação de alerta no WhatsApp para chamar atenção quando o timer/alarme acabar."},
                                "cancel_all": {"type": "boolean", "description": "Para action='delete': se True, cancela todos os timers/alarmes ativos."}
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "find_phone",
                        "description": "ACHAR CELULAR PERDIDO: dispara uma sequência de 3 alertas sonoros altos no celular de um morador (Samsung ou iPhone) via Home Assistant para ajudar a encontrar o aparelho em casa.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "person": {"type": "string", "description": "Nome ou apelido do morador dono do celular (ex: 'Henrique', 'Natasha', 'Nat', ou 'meu' se quem pediu quer achar o próprio celular)."}
                            }
                        }
                    },
                    {
                        "name": "get_time",
                        "description": "Retorna a data atual ou o horário atual do sistema",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "request_type": {"type": "string", "description": "O que o usuário quer saber: 'time' ou 'date'"}
                            },
                            "required": ["request_type"]
                        }
                    },
                    {
                        "name": "search_media",
                        "description": "Busca sugestões de filmes e séries baseadas em gênero, ano ou década usando a API do TMDB",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "media_type": {"type": "string", "description": "O tipo de mídia procurado: 'movie' para filmes, 'tv' para séries. O padrão é 'movie' se não for especificado."},
                                "genre": {"type": "string", "description": "O gênero desejado. Ex: 'Ficção científica', 'Ação', 'Comédia'"},
                                "decade_or_year": {"type": "string", "description": "Ano específico (ex: '1999') ou início de década (ex: '1990' para anos 90, '2000' para anos 2000)"}
                            }
                        }
                    },
                    {
                        "name": "manage_music",
                        "description": "Controla a reprodução no Spotify: tocar música/artista/playlist, pausar, pular faixa, voltar, retomar e ajustar volume. Use APENAS para MÚSICAS no Spotify. Para lives, podcasts ou conteúdo que só existe no YouTube, use 'play_youtube'.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "Ação: 'search' para buscar e tocar, 'pause', 'resume', 'next', 'previous' ou 'volume'"},
                                "query": {"type": "string", "description": "Nome da música ou artista (apenas para action='search')"},
                                "volume": {"type": "integer", "description": "Volume de 0 a 100 (apenas para action='volume')"}
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "manage_quiz",
                        "description": "Inicia, atualiza placar ou encerra um jogo interativo de perguntas e respostas (Quiz / Tarefa Escolar) com o usuário.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "'start' para iniciar, 'update' para salvar placar, 'stop' para encerrar"},
                                "subject": {"type": "string", "description": "O assunto do quiz. Ex: 'matemática', 'geografia', 'conhecimentos gerais'"},
                                "difficulty": {"type": "string", "description": "O nível de dificuldade do quiz. Ex: 'criança de 9 anos', 'difícil', 'adulto'"},
                                "score": {"type": "number", "description": "Número de acertos (usar com action='update')"},
                                "questions_count": {"type": "number", "description": "Total de perguntas feitas (usar com action='update')"},
                                "max_questions": {"type": "number", "description": "Limite máximo de perguntas (padrão: 10)"}
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "manage_recipe",
                        "description": "Ensina receitas estruturadas (ingredientes + etapas), acompanha passo a passo, tira dúvidas e sugere harmonização de vinhos.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "'recipe' para iniciar nova receita, 'next_step' para avançar, 'prev_step' para voltar, 'repeat_step' para repetir o passo atual, 'ingredients' para listar ingredientes, 'pairing' para harmonização, 'finish' para encerrar"},
                                "query": {"type": "string", "description": "O nome do prato ou do vinho. Ex: 'risoto de funghi' ou 'vinho tinto'"},
                                "step": {"type": "number", "description": "Número do passo (opcional)"}
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "manage_calendar",
                        "description": "Gerencia compromissos na agenda: adiciona, lê, remove ou remarca eventos futuros.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "Ação: 'add', 'read', 'remove' ou 'reschedule'"},
                                "title": {"type": "string", "description": "Título do compromisso (para add/remove/reschedule)"},
                                "start_time": {"type": "string", "description": "Data e hora ISO 8601. Ex: '2026-07-05T14:30:00' (para add)"},
                                "date": {"type": "string", "description": "Data para leitura em linguagem natural: 'hoje', 'amanhã', 'depois de amanhã', 'próxima terça', 'sexta', 'semana que vem', 'mês que vem', 'daqui a 3 dias' (apenas para read)"},
                                "reminders_minutes": {
                                    "type": "array",
                                    "items": {"type": "number"},
                                    "description": "Minutos antes do evento para lembrar. Padrão: [60]. Ex: [60,15,5] lembra 1h, 15min e 5min antes. Use [1440] para 1 dia antes."
                                },
                                "new_start_time": {"type": "string", "description": "Nova data/hora ISO 8601 (para reschedule). Ex: '2026-07-11T14:00:00'"},
                                "offset_minutes": {"type": "number", "description": "Deslocamento em minutos (para reschedule). Positivo = adiar, negativo = adiantar. Ex: 30 adia 30 min"}
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "log_dream",
                        "description": "Acionado quando o usuário relata um sonho. Extrai os temas centrais e gera uma interpretação profunda.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "themes": {
                                    "type": "array", 
                                    "items": {"type": "string"}, 
                                    "description": "3 a 5 palavras-chave curtas ou temas principais do sonho relatado."
                                },
                                "interpretation": {
                                    "type": "string", 
                                    "description": "Uma interpretação poética e psicológica do sonho em 2 frases."
                                },
                                "raw_text": {
                                    "type": "string",
                                    "description": "O relato completo do sonho como o usuário contou, preservado para registro."
                                }
                            },
                            "required": ["themes", "interpretation", "raw_text"]
                        }
                    },
                    {
                        "name": "manage_memory",
                        "description": "Salva um fato ou preferência permanente sobre o usuário (ex: alergias, horários, gostos) na memória de longo prazo.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "fact": {
                                    "type": "string", 
                                    "description": "A frase resumida sobre o fato a ser salvo. Ex: 'O usuário é alérgico a amendoim'."
                                }
                            },
                            "required": ["fact"]
                        }
                    },
                    {
                        "name": "translate",
                        "description": "Traduz frases ou palavras entre idiomas, ou dá mini-aulas de idiomas. Ex: 'traduza hello para português', 'como se fala obrigado em inglês', 'me dá uma aula de francês'",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "Ação a realizar: 'translate' para tradução normal, 'lesson' para mini-aula"},
                                "text": {"type": "string", "description": "A frase ou palavra a ser traduzida ou o tópico da aula"},
                                "target_language": {"type": "string", "description": "Idioma alvo da tradução ou aula. Ex: 'inglês', 'espanhol', 'francês', 'italiano'"}
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "get_news",
                        "description": "Obtém as principais manchetes de notícias do Brasil e do mundo. Permite filtrar por categoria: política, esportes, economia, mundo, tecnologia, saúde, cultura ou ciência.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "category": {"type": "string", "description": "Categoria opcional: politica, esportes, economia, mundo, tecnologia, saude, cultura, ciencia"}
                            }
                        }
                    },
                    {
                        "name": "manage_tv",
                        "description": "OBRIGATÓRIO: Acione esta ferramenta SEMPRE que o usuário pedir para ligar, desligar, alterar volume, mutar ou abrir aplicativos na televisão/TV (da sala ou do quarto). Permite executar MÚLTIPLAS ações em sequência (ex: ligar a tv e depois abrir netflix).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "target_room": {
                                    "type": "string",
                                    "description": "Cômodo da TV (opcional). Ex: 'sala', 'quarto', 'quarto do casal'. Se omitido, usa o cômodo atual."
                                },
                                "actions": {
                                    "type": "array",
                                    "description": "Lista de ações sequenciais a executar na TV.",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "action": {
                                                "type": "string",
                                                "description": "Ação a realizar",
                                                "enum": ["power_on", "power_off", "mute", "unmute", "volume_up", "volume_down", "set_volume", "open_app", "channel_name", "select_source"]
                                            },
                                            "app_name": {"type": "string", "description": "Nome do app (ex: netflix, youtube)"},
                                            "channel_name": {"type": "string", "description": "Nome do canal na antena (ex: globo)"},
                                            "source": {"type": "string", "description": "Entrada/fonte da TV (ex: antena, hdmi1, hdmi2)"},
                                            "volume": {"type": "integer", "description": "Volume (apenas set_volume)"},
                                            "target_room": {"type": "string", "description": "Cômodo alvo opcional (ex: 'sala', 'quarto')."}
                                        },
                                        "required": ["action"]
                                    }
                                }
                            },
                            "required": ["actions"]
                        }
                    },
                    {
                        "name": "play_youtube",
                        "description": "Toca ou para áudio do YouTube: transmissões ao vivo (ex: CazéTV, GloboNews), podcasts, vídeos. Use para LIVES, PODCASTS, CANAIS ou quando o usuário disser 'no YouTube'. Para músicas no Spotify, use 'manage_music'. Use action='stop' quando o usuário pedir para parar o YouTube.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "Ação: 'play' (padrão) para tocar, 'stop' para parar a reprodução"},
                                "query": {"type": "string", "description": "Nome do canal, live, podcast ou vídeo (apenas para action='play')"},
                                "is_live": {"type": "boolean", "description": "Se é uma transmissão ao vivo (apenas para action='play')"}
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "manage_routine",
                        "description": (
                            "GERENCIAR ROTINAS DE AUTOMAÇÃO: use esta ferramenta para CRIAR, ATUALIZAR ou DELETAR "
                            "rotinas que o Alfredo executa automaticamente em horários agendados. "
                            "EXEMPLOS de frases que você DEVE converter para esta ferramenta:\n"
                            "- 'Toda segunda-feira às 7h da manhã, acende a luz do quarto e toca notícias'\n"
                            "- '15 minutos antes do pôr do sol no Rio de Janeiro, acende a luz da varanda'\n"
                            "- 'Quando a temperatura da sala passar de 30°C, liga o ar-condicionado'\n"
                            "- 'Cria uma rotina para acender a luz da sala todo dia às 18h'\n"
                            "- 'Apaga a rotina do café da manhã'\n\n"
                            "IMPORTANTE: se o usuário pedir algo como 'acende a luz do quarto' sem contexto de "
                            "recorrência/horário, NÃO invoque esta ferramenta — a ação deve ser tratada como "
                            "comando único, não como rotina."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {
                                    "type": "string",
                                    "description": "Ação a realizar: 'create' para criar, 'update' para alterar, 'delete' para remover.",
                                    "enum": ["create", "update", "delete"]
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
                                        "- 'sunset_offset': offset do pôr do sol (ex: '-15m' = 15 minutos antes, '+30m' = 30 min depois). Suportado pelo sistema.\n"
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
                                }
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "manage_smart_device",
                        "description": (
                            "GERENCIAR DISPOSITIVOS INTELIGENTES: use esta ferramenta OBRIGATORIAMENTE para "
                            "ligar, desligar, alternar ou ajustar brilho/cor/temperatura/velocidade de lâmpadas, "
                            "ventiladores, tomadas e outros dispositivos de casa inteligente.\n"
                            "⚠️ IMPORTANTE: Se o usuário pedir para controlar múltiplos dispositivos ou dispositivos em múltiplos cômodos na mesma frase, CHAME ESTA FERRAMENTA MÚLTIPLAS VEZES PARALELAMENTE (uma para cada cômodo/dispositivo).\n\n"
                            "EXEMPLOS:\n"
                            "- 'Acende a luz da sala'\n"
                            "- 'Apaga todas as luzes do escritório'\n"
                            "- 'Deixa a luz do escritório quente em 40%'\n"
                            "- 'Coloca a luz do escritório azul em 70%'\n"
                            "- 'Liga o ventilador do quarto'\n"
                            "- 'Aumenta o brilho da luz do escritório para 80%'\n"
                            "- 'Desliga a tomada da tv'\n\n"
                            "Quando o usuário disser 'acende a luz' sem especificar cômodo, "
                            "use o cômodo atual (context) como padrão.\n"
                            "A lâmpada RGB/CCT (cores, quente/fria e porcentagem de força) fica no escritório (target_room='ROOM_OFFICE')."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {
                                    "type": "string",
                                    "description": "Ação a executar: 'turn_on' (ligar), 'turn_off' (desligar), 'toggle' (alternar), 'set_brightness' (ajustar porcentagem de força/brilho), 'set_color' (mudar cor RGB, opcionalmente com brightness_pct), 'set_color_temp' (mudar temperatura quente/neutra/fria em Kelvin, opcionalmente com brightness_pct), 'set_speed' (ajustar velocidade do ventilador)",
                                    "enum": ["turn_on", "turn_off", "toggle", "set_brightness", "set_color", "set_color_temp", "set_speed"]
                                },
                                "device_type": {
                                    "type": "string",
                                    "description": "Tipo de dispositivo (opcional). Use 'light' para luzes, 'fan' para ventiladores, 'switch' para tomadas, 'tv' para TV via infravermelho (ex: quarto). Se omitido, opera em TODOS os dispositivos do cômodo.",
                                    "enum": ["light", "fan", "switch", "tv"]
                                },
                                "device_name": {
                                    "type": "string",
                                    "description": "Nome amigável do dispositivo (opcional). Ex: 'Luz do Teto', 'Ventilador do Canto'. Se omitido, opera em TODOS os dispositivos do tipo no cômodo."
                                },
                                "target_room": {
                                    "type": "string",
                                    "description": "Nome do cômodo (opcional). Ex: 'sala', 'quarto', 'escritório', 'cozinha'. Se omitido, usa o cômodo atual."
                                },
                                "brightness_pct": {
                                    "type": "integer",
                                    "description": "Porcentagem de força/brilho da luz (0-100). Funciona com set_brightness, set_color, set_color_temp e turn_on."
                                },
                                "color": {
                                    "type": "array",
                                    "items": {"type": "integer"},
                                    "description": "Cor RGB [R, G, B] com valores de 0 a 255 (apenas para action='set_color'). Ex: [0, 0, 255] para azul."
                                },
                                "color_temp": {
                                    "type": "integer",
                                    "description": "Temperatura de cor em Kelvin (apenas para action='set_color_temp'). 2700 = quente, 4000 = neutra, 6500 = fria."
                                },
                                "value": {
                                    "type": "integer",
                                    "description": "Valor numérico legado (0-255) para brilho. Prefira brightness_pct (0-100)."
                                },
                                "speed": {
                                    "type": "string",
                                    "description": "Velocidade do ventilador (apenas para action='set_speed'). Valores: 'off', 'low', 'medium', 'high'."
                                }
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "manage_book_reading",
                        "description": (
                            "GERENCIAR LEITURA DE LIVROS/EBOOKS: use esta ferramenta para ler, pausar, "
                            "retomar, parar, avançar/voltar capítulo ou listar livros da biblioteca do Alfredo. "
                            "EXEMPLOS:\n"
                            "- 'Leia o Senhor dos Anéis'\n"
                            "- 'Continua a leitura'\n"
                            "- 'Para de ler'\n"
                            "- 'Quais livros temos?'\n"
                            "- 'Leia o capítulo 3 do Harry Potter'\n"
                            "- 'Próximo capítulo'\n"
                            "- 'Capítulo anterior'"
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "action": {
                                    "type": "string",
                                    "description": "Ação: 'play' (iniciar leitura), 'pause' (pausar), 'resume' (retomar), 'stop' (parar), 'list' (listar livros), 'next' (próximo capítulo), 'previous' (capítulo anterior)",
                                    "enum": ["play", "pause", "resume", "stop", "list", "next", "previous"]
                                },
                                "title": {
                                    "type": "string",
                                    "description": "Título do livro (busca fuzzy — não precisa ser exato)"
                                },
                                "chapter_index": {
                                    "type": "integer",
                                    "description": "Índice do capítulo (0-based, opcional). Se omitido, começa do início ou de onde parou."
                                }
                            },
                            "required": ["action"]
                        }
                    },
                    {
                        "name": "set_ambient",
                        "description": (
                            "ATIVAR SOM AMBIENTE DE FUNDO para leitura de livros ou relaxamento. "
                            "Use quando o usuário pedir sons como 'som de chuva', 'barulho de "
                            "floresta', 'som de café', 'som de fogo' ou 'som de lareira'.\n\n"
                            "Opções disponíveis: rain (chuva), forest (floresta), cafe (café), "
                            "fire (fogo/lareira).\n\n"
                            "EXEMPLOS:\n"
                            "- 'Alexa, liga o som de chuva' → set_ambient(ambient_type='rain')\n"
                            "- 'Alexa, som de floresta' → set_ambient(ambient_type='forest')\n"
                            "- 'Alexa, barulho de café' → set_ambient(ambient_type='cafe')\n\n"
                            "O som ambiente é mixado automaticamente com a voz do TTS. "
                            "Para desligar, use stop_ambient."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "ambient_type": {
                                    "type": "string",
                                    "description": "Tipo de ambiente: 'rain' (chuva), 'forest' (floresta), 'cafe' (café), 'fire' (fogo/lareira)"
                                }
                            },
                            "required": ["ambient_type"]
                        }
                    },
                    {
                        "name": "stop_ambient",
                        "description": (
                            "DESLIGAR O SOM AMBIENTE DE FUNDO. Use quando o usuário pedir "
                            "'para o som', 'desliga o som de fundo', 'silencia o ambiente'.\n\n"
                            "EXEMPLOS:\n"
                            "- 'Alexa, para o som de fundo'\n"
                            "- 'Alexa, desliga o som ambiente'\n"
                            "- 'Alexa, silencia'"
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {}
                        }
                    },
                    {
                        "name": "announce_message",
                        "description": (
                            "INTERCOMUNICADOR / ANÚNCIO NOS ALTO-FALANTES DA CASA: use esta ferramenta "
                            "SEMPRE que o usuário pedir para avisar, anunciar, dar um recado ou falar algo "
                            "no alto-falante de um cômodo ou da casa toda (especialmente via WhatsApp para a sala). "
                            "EXEMPLOS:\n"
                            "- 'Avisa na sala que estou chegando em 10 minutos'\n"
                            "- 'Fala na sala que o almoço está pronto'\n"
                            "- 'Anuncia na casa toda que vamos sair agora'\n"
                            "- 'Manda um recado na sala: desliga a TV e vem jantar'"
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "message": {
                                    "type": "string",
                                    "description": "O texto exato do recado a ser falado no alto-falante."
                                },
                                "target_room": {
                                    "type": "string",
                                    "description": "Cômodo alvo (ex: 'sala', 'quarto', 'cozinha') ou 'all' para a casa toda. Se omitido, usa 'all'."
                                }
                            },
                            "required": ["message"]
                        }
                    },
                    {
                        "name": "web_search",
                        "description": (
                            "PESQUISAR NA WEB: use esta ferramenta OBRIGATORIAMENTE para perguntas "
                            "factuais atuais: jogos de futebol (horário, onde assistir, placar), "
                            "resultados, programação, valores, preços, definições, ou QUALQUER "
                            "pergunta que exija conhecimento atualizado.\n\n"
                            "⚠️ IMPORTANTE: a query DEVE conter os termos EXATOS do usuário, "
                            "sem substituir nomes de times, pessoas ou marcas. "
                            "Se o usuário perguntou 'Fluminense', escreva 'Fluminense'.\n\n"
                            "⚠️ APÓS receber o resultado: responda APENAS com base no que "
                            "a busca retornou. NUNCA invente informações que não estão nos "
                            "resultados (horários, canais, placares, etc.).\n\n"
                            "EXEMPLOS:\n"
                            "- 'Onde assistir o jogo do Fluminense hoje?'\n"
                            "- 'Qual o horário do jogo do Flamengo?'\n"
                            "- 'Fluminense vs quem hoje?'\n"
                            "- 'Qual o valor do dólar hoje?'\n"
                            "- 'Quem ganhou o jogo do Brasil?'\n"
                            "- 'O que é fotossíntese?'\n"
                            "- 'Quanto custa o PS5?'\n"
                            "- 'Onde fica o museu do Ipiranga?'\n\n"
                            "NÃO use para: clima (get_weather), trânsito (get_traffic), "
                            "notícias em formato de manchetes (get_news)."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "A pergunta ou termo de busca exato do usuário. Seja fiel ao que o usuário perguntou. Ex: 'jogo do Fluminense hoje onde assistir', 'valor do dólar hoje', 'fotossíntese o que é'"
                                }
                            },
                            "required": ["query"]
                        }
                    }
                ]
            }
        ]

    _TEXT_EDIT_KEYWORDS = (
        "corrija", "corrige", "corrigir", "correção", "correcao",
        "ortografia", "ortográfico", "ortografico", "gramática", "gramatica",
        "reescreva", "reescreve", "reescrever",
        "revise", "revisa", "revisar", "revisão", "revisao",
        "resuma", "resume", "resumir",
    )

    def _is_long_or_text_edit(self, text: str) -> bool:
        """Detecta textos longos, multilinha ou pedidos de edição/correção de texto."""
        stripped = (text or "").strip()
        if not stripped:
            return False
        if "\n" in stripped or len(stripped.split()) > 18:
            return True
        text_lower = stripped.lower()
        return any(kw in text_lower for kw in self._TEXT_EDIT_KEYWORDS)

    _SESSION_SAFE_FAST_TOOLS = {"manage_smart_device", "manage_tv", "manage_timer", "find_phone"}

    @staticmethod
    def _get_active_session(db, room_id: Optional[str]):
        """Retorna a SessionState ativa do cômodo, ignorando leitura pausada ou sessões expiradas."""
        if not db or not room_id:
            return None
        from datetime import datetime, timedelta, timezone
        from core.brain.memory import models

        session = db.query(models.SessionState).filter(models.SessionState.room_id == room_id).first()
        if not session:
            return None
        is_paused_book = (
            session.skill_name == "manage_book_reading"
            and '"paused"' in (session.state_data or "")
        )
        if is_paused_book:
            return None
        updated = session.updated_at
        if updated and updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        ttl_minutes = 30 if session.skill_name == "manage_recipe" else 15
        if updated and (datetime.now(timezone.utc) - updated) > timedelta(minutes=ttl_minutes):
            return None
        return session

    @staticmethod
    def _persist_session_state(db, room_id: Optional[str], skill_name: str, session_data: Dict[str, Any]) -> None:
        """Salva, atualiza ou encerra a SessionState do cômodo."""
        if not db or not room_id or session_data is None:
            return
        from datetime import datetime, timezone
        from core.brain.memory import models

        existing = db.query(models.SessionState).filter(models.SessionState.room_id == room_id).first()
        if session_data.get("end"):
            if existing:
                db.delete(existing)
                db.commit()
            return
        payload = json.dumps(session_data.get("params", {}), ensure_ascii=False)
        if existing:
            existing.skill_name = skill_name
            existing.state_data = payload
            existing.updated_at = datetime.now(timezone.utc)
        else:
            db.add(models.SessionState(room_id=room_id, skill_name=skill_name, state_data=payload))
        db.commit()

    @staticmethod
    def _format_session_context(session) -> str:
        """Formata o contexto de sessão ativa para o prompt do Gemini."""
        if not session:
            return ""
        try:
            state_dict = json.loads(session.state_data) if session.state_data else {}
        except (json.JSONDecodeError, TypeError):
            state_dict = {}
        skill = session.skill_name
        if skill == "manage_recipe" and state_dict.get("steps"):
            title = state_dict.get("title") or state_dict.get("query") or "Receita"
            ingredients = state_dict.get("ingredients") or []
            steps = state_dict.get("steps") or []
            step_num = state_dict.get("step", 1)
            steps_txt = " | ".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
            return (
                f"\nContexto de receita ativa [{title}] (usuário está no passo {step_num} de {len(steps)}).\n"
                f"Ingredientes: {', '.join(ingredients)}.\n"
                f"Passos: {steps_txt}.\n"
                "Responda dúvidas diretamente usando esta receita, sem reiniciar do passo 1. "
                "Se o usuário pedir para avançar/voltar/repetir ou encerrar a receita, chame manage_recipe."
            )
        params_str = "; ".join(f"{k}: {v}" for k, v in state_dict.items() if k != "end")
        return (
            f"\nContexto de sessão ativa: você estava em [{skill}] com os parâmetros ({params_str}). "
            f"Continue naturalmente de onde parou. Se o usuário quiser encerrar, finalize a sessão."
        )

    def _resolve_semantic_match(self, text: str, context: Dict[str, Any] = None):
        """Aplica FastSemanticRouter respeitando sessões ativas e ferramentas seguras."""
        if context and context.get("_skip_semantic_router", False):
            return None
        if self._is_long_or_text_edit(text):
            return None
        match = self.semantic_router.match(text)
        if not match:
            return None
        tool_name = match[0]
        db = context.get("db") if context else None
        room_id = context.get("room_id") if context else None
        active_session = self._get_active_session(db, room_id)

        # Navegação rápida de receita só ativa durante sessão de receita
        if tool_name == "manage_recipe":
            if not active_session or active_session.skill_name != "manage_recipe":
                return None
            return match

        if active_session and tool_name not in self._SESSION_SAFE_FAST_TOOLS:
            return None
        return match

    def _should_skip_semantic_router(self, text: str, context: Dict[str, Any] = None) -> bool:
        """Evita que o SemanticRouter intercepte chamadas internas, sessões ativas ou textos longos/edição."""
        if context and context.get("_skip_semantic_router", False):
            return True
        if self._is_long_or_text_edit(text):
            return True
        if context:
            if self._get_active_session(context.get("db"), context.get("room_id")):
                return True
        return False

    def _is_simple_query(self, text: str, context: Dict[str, Any] = None) -> bool:
        """Determina heurísticamente se a requisição pode ser respondida pelo Groq Fast Path."""
        # Textos longos, multilinha ou pedidos de correção/edição/resumo precisam do Gemini
        # (o Groq fast path limita a 200 tokens e 1-2 frases curtas).
        if self._is_long_or_text_edit(text):
            return False

        # Se houver uma sessão ativa, não é simple query (precisamos do Gemini para continuar a ferramenta)
        if context:
            if self._get_active_session(context.get("db"), context.get("room_id")):
                return False
        
        """Detecta queries que NÃO precisam de ferramentas (tools) e podem ir
        direto para o Groq fast path (~300ms vs ~2-3s do Gemini).
        
        Abrange: saudações, despedidas, agradecimentos, piadas, perguntas de
        conhecimento geral, confirmações e queries curtas conversacionais.
        """
        simple_keywords = [
            # Saudações e despedidas
            "oi", "olá", "ola", "bom dia", "boa tarde", "boa noite",
            "e aí", "e ai", "opa", "tchau", "até logo", "ate logo",
            "até mais", "ate mais", "boa noite",
            # Agradecimentos e confirmações
            "obrigado", "brigado", "valeu", "sim", "não", "nao",
            "talvez", "ok", "tá bom", "ta bom", "beleza", "certo",
            "entendi", "legal", "show", "massa",
            # Piadas e entretenimento
            "piada", "conte", "conta", "história", "historia", "estória",
            "curiosidade", "fato curioso", "fato interessante",
            # Pedidos de informação geral (sem tools)
            "fale", "diga", "explique", "explica", "me fala", "me diga",
            "me conta", "me explica", "o que é", "o que são",
            "quem é", "quem foi", "quem era", "quem são",
            "como funciona", "por que", "porque", "por quê",
            # Auto-referência
            "como você", "quem é você", "o que você",
            "qual sua", "qual é sua", "qual o seu",
            # (removido: tradução precisa do Gemini para <lang> tags)
            # Conselhos e opiniões
            "o que acha", "o que você acha", "sua opinião",
            "me ajuda", "me ajude", "sugere", "sugira", "recomenda",
        ]
        
        # Keywords que indicam necessidade de tools (NÃO é simple query)
        tool_keywords = [
            "tempo", "clima", "previsão", "chuva", "sol",
            "trânsito", "transito", "rota", "caminho",
            "lista", "compras", "compra", "adicione", "adiciona",
            "remova", "remove", "apague", "apaga",
            "alarme", "timer", "cronômetro", "cronometro",
            "lembrete", "desperte", "despertador", "acorde",
            "daqui a", "daqui ", "minutos", "minuto",
            "toque", "toca", "tocar", "música", "musica", "spotify",
            "pause", "pausa", "pule", "pula", "próxima", "proxima",
            "volume",
            "receita", "ingrediente", "passo",
            "sonho", "sonhei", "diário",
            "quiz", "pergunta", "prova", "tarefa escolar",
            "agenda", "compromisso", "evento", "calendário",
            "notícia", "noticia", "manchete", "jornal", "news",
            "memorize", "memoriza", "lembre", "lembra", "guarde", "guarda",
            "que horas", "que hora", "que dia", "que data",
            "filme", "série", "serie",
            "tv", "televisão", "televisao",
            "abre", "abrir", "abri",
            "netflix", "globoplay", "disney", "prime", "hbo", "max", "apple tv",
            "youtube", "yt", "live", "podcast",
            "claro tv", "claro tv+", "claro",
            "rotina", "automação", "automatizar", "automaticamente",
            "toda", "todo dia", "todos os dias", "diariamente",
            "toda segunda", "toda terça", "toda quarta", "toda quinta", "toda sexta",
            "todo sábado", "todo sabado", "todo domingo",
            "acende a luz", "acenda a luz", "apaga a luz", "apague a luz",
            "ligar a luz", "desligar a luz",
            "luz", "luzes", "lâmpada", "lampada", "lâmpadas", "lampadas",
            "luminária", "luminaria", "abajur",
            "ventilador", "ventiladores", "exaustor", "ventilação", "ventilacao",
            "tomada", "tomadas",
            "liga", "ligue", "ligar", "desliga", "desligue", "desligar",
            "acende", "acenda", "acender", "apaga", "apague", "apagar",
            # Web Search: faz com que perguntas que exigem busca na web
            # sejam roteadas para o Gemini (que tem tool calling),
            # em vez de irem para o Groq fast path (sem busca).
            "pesquise", "pesquisa", "pesquisar", "pesquise sobre",
            "pesquisa sobre", "procure", "procurar", "busca por", "busque",
            "onde assistir", "onde fica", "onde encontrar",
            "qual valor", "quanto custa", "quanto é", "quanto tá",
            "qual o valor", "qual o preço", "qual é o",
            "como está", "como tá", "como anda",
            "o que aconteceu", "o que houve", "o que está",
            "últimas notícias", "notícias sobre", "última hora",
            "resultado", "resultados", "placar", "jogo do",
            "qual foi", "quem foi", "quem é", "quem ganhou",
            # Som ambiente
            "som de", "barulho de", "ambiente",
            "som ambiente", "som de fundo", "música de fundo",
            "liga o som", "desliga o som", "para o som",
            # Intercomunicador / anúncios
            "avisa na", "avise na", "avisar na", "avisa no", "avise no",
            "fala na", "fale na", "fala no", "fale no",
            "anuncia", "anuncie", "anunciar", "intercomunicador", "recado",
            "manda a lista", "mande a lista", "envia a lista", "envie a lista",
        ]
        
        text_lower = text.lower().strip()
        # Remove wake word do início se presente (ex: "alfredo conte uma piada" -> "conte uma piada")
        wake_prefixes = ["alfredo", "alfre", "fredo", "al fredo", "hey alfredo", "ok alfredo", "alexa", "ok alexa"]
        for prefix in wake_prefixes:
            if text_lower.startswith(prefix + " "):
                text_lower = text_lower[len(prefix) + 1:]
                break
        
        # Se contém keyword de tool, NÃO é simple query (precisa do Gemini para tool calling)
        if any(kw in text_lower for kw in tool_keywords):
            return False
        
        words = set(text_lower.split())
        if any(text_lower.startswith(kw) for kw in simple_keywords):
            return True
        if any(kw in words for kw in simple_keywords if " " not in kw):
            return True
        # Queries curtas (até 5 palavras) sem menção de tools são conversacionais
        if len(text_lower.split()) <= 5:
            return True
        return False

    def _get_groq_client(self):
        """Cria (ou reusa em cache) um cliente Groq com a chave atual do round-robin.
        O cache permite reusar o mesmo cliente enquanto a mesma chave estiver ativa,
        evitando criar um novo cliente a cada requisição."""
        from groq import Groq
        key, key_num, total = next_groq_key()
        if not key:
            return None
        cache_key = key[:20]  # preview serve como cache key
        if cache_key not in self._groq_client_cache:
            self._groq_client_cache = {}  # limpa cache velho
            self._groq_client_cache[cache_key] = Groq(api_key=key)
        if total > 1:
            logger.debug(f"Groq: usando chave [{key_num} de {total}]")
        return self._groq_client_cache[cache_key]

    def _get_recent_interactions(self, db, context: Dict[str, Any], limit: int = 3):
        """Retorna interações recentes com isolamento por canal:
        - WhatsApp: histórico exclusivo por morador (device_id='whatsapp:<Nome>').
        - Satélites/cômodos: histórico do cômodo (room_id), excluindo conversas privadas do WhatsApp.
        """
        from core.brain.memory import models
        from datetime import datetime, timedelta, timezone

        room_id = context.get("room_id")
        device_id = context.get("device_id")
        is_whatsapp = context.get("source") == "whatsapp"

        ten_minutes_ago = datetime.now(timezone.utc) - timedelta(minutes=10)
        q = db.query(models.Interaction).filter(
            models.Interaction.input_text.isnot(None),
            models.Interaction.output_text.isnot(None),
            models.Interaction.input_text != "",
            models.Interaction.timestamp >= ten_minutes_ago,
        )

        if is_whatsapp and device_id:
            q = q.filter(models.Interaction.device_id == device_id)
        elif room_id:
            q = q.filter(
                models.Interaction.room_id == room_id,
                ~models.Interaction.device_id.like("whatsapp:%"),
            )
        else:
            return []

        return q.order_by(models.Interaction.id.desc()).limit(limit).all()

    def _process_fast(self, text: str, context: Dict[str, Any]) -> str:
        """Fast path via Groq (~300ms) para queries conversacionais sem tools."""
        groq_client = self._get_groq_client()
        if not groq_client:
            return None
        import random
        system = (
            "Você é o Alfredo, assistente residencial amigável e natural. "
            "Responda com 1-2 frases curtas e diretas. NUNCA use emojis. "
            "Se o usuário te chamar de Alexa, não corrija — é apenas a wake word do sistema. "
            f"Seja variado e criativo — nunca repita respostas (Semente aleatória: {random.randint(1,10000)})."
        )
        db = context.get("db")
        room_id = context.get("room_id")
        if db and room_id:
            try:
                from core.brain.memory import models
                memory_facts = db.query(models.MemoryFact).filter(models.MemoryFact.room_id == room_id).all()
                if memory_facts:
                    memories = "\n".join([f"- {m.fact}" for m in memory_facts])
                    system += f"\n\nFatos sobre o usuário:\n{memories}"
                # Injetar mini-histórico para contexto conversacional
                last_interactions = self._get_recent_interactions(db, context, limit=2)
                if last_interactions:
                    history = ""
                    for interaction in reversed(last_interactions):
                        history += f"Usuário: {interaction.input_text}\nAlfredo: {interaction.output_text}\n"
                    system += f"\n\nHistórico recente:\n{history}"
            except Exception:
                pass
        
        # Injetar horário atual
        from datetime import datetime
        now = datetime.now()
        system += f"\n\nHorário atual: {now.strftime('%d/%m/%Y %H:%M')}"
        
        try:
            import time
            t_start = time.time()
            completion = groq_client.chat.completions.create(
                model="qwen/qwen3.8-27b",
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": text}
                ],
                temperature=0.8,
                max_tokens=200,
                timeout=2.5  # Prevent hanging for 1 minute
            )
            result = completion.choices[0].message.content.strip()
            latency = int((time.time() - t_start) * 1000)
            logger.info(f"Groq fast path respondeu em {latency}ms")
            return result
        except Exception as e:
            logger.error(f"Erro no fast path do Groq: {e}")
            return None

    async def _process_fast_stream(self, text: str, context: Dict[str, Any]):
        """Fast path via Groq (~300ms) com streaming real de tokens."""
        groq_client = self._get_groq_client()
        if not groq_client:
            return
        import random
        system = (
            "Você é o Alfredo, assistente residencial amigável e natural. "
            "Responda com 1-2 frases curtas e diretas. NUNCA use emojis. "
            "Se o usuário te chamar de Alexa, não corrija — é apenas a wake word do sistema. "
            f"Seja variado e criativo — nunca repita respostas (Semente aleatória: {random.randint(1,10000)})."
        )
        db = context.get("db")
        room_id = context.get("room_id")
        if db and room_id:
            try:
                from core.brain.memory import models
                memory_facts = db.query(models.MemoryFact).filter(models.MemoryFact.room_id == room_id).all()
                if memory_facts:
                    memories = "\n".join([f"- {m.fact}" for m in memory_facts])
                    system += f"\n\nFatos sobre o usuário:\n{memories}"
                last_interactions = self._get_recent_interactions(db, context, limit=2)
                if last_interactions:
                    history = ""
                    for interaction in reversed(last_interactions):
                        history += f"Usuário: {interaction.input_text}\nAlfredo: {interaction.output_text}\n"
                    system += f"\n\nHistórico recente:\n{history}"
            except Exception:
                pass
        
        from datetime import datetime
        now = datetime.now()
        system += f"\n\nHorário atual: {now.strftime('%d/%m/%Y %H:%M')}"
        
        try:
            import time, asyncio
            t_start = time.time()
            
            # Groq client is synchronous, so we run the streaming request in a thread
            def do_stream():
                return groq_client.chat.completions.create(
                    model="qwen/qwen3.8-27b",
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": text}
                    ],
                    temperature=0.8,
                    max_tokens=200,
                    stream=True,
                    timeout=3.0
                )
            
            stream = await asyncio.to_thread(do_stream)
            
            def get_next_chunk():
                try:
                    return next(stream)
                except StopIteration:
                    return None

            buffer = ""
            first_chunk = True
            while True:
                chunk = await asyncio.to_thread(get_next_chunk)
                if chunk is None:
                    break
                if chunk.choices[0].delta.content:
                    content = chunk.choices[0].delta.content
                    buffer += content
                    if first_chunk:
                        logger.info(f"Groq TTFB (Time to First Byte): {int((time.time() - t_start) * 1000)}ms")
                        first_chunk = False
                    
                    sentences = self._extract_sentences(buffer)
                    for sentence in sentences:
                        yield sentence + " "
                    buffer = self._get_remainder(buffer)
                    
            if buffer.strip():
                yield buffer.strip()
                
        except Exception as e:
            logger.error(f"Erro no fast path stream do Groq: {e}")

    @staticmethod
    def _split_sentences(text: str):
        """Divide texto em frases por pontuação final (.?!)."""
        remainder = text.strip()
        while remainder:
            for sep in [". ", "? ", "! ", "\n\n"]:
                idx = remainder.find(sep)
                if idx != -1:
                    sentence = remainder[:idx + len(sep)].strip()
                    if sentence:
                        yield sentence
                    remainder = remainder[idx + len(sep):].strip()
                    break
            else:
                yield remainder
                return

    @staticmethod
    def _extract_sentences(buffer: str):
        """Extrai frases completas do início do buffer (para streaming)."""
        import re
        while True:
            # Encontra pontuações (. ? !) seguidas de espaço, quebra de linha, ou final do buffer atual
            match = re.search(r'([.?!])(?:\s+|\n|$)', buffer)
            if match:
                idx = match.end(1) # Corta exatamente depois da pontuação
                sentence = buffer[:idx].strip()
                if sentence:
                    yield sentence
                buffer = buffer[match.end():].strip()
            else:
                break

    @staticmethod
    def _get_remainder(buffer: str) -> str:
        """Retorna o resto do texto que não formou uma frase completa ainda."""
        import re
        while True:
            match = re.search(r'([.?!])(?:\s+|\n|$)', buffer)
            if match:
                buffer = buffer[match.end():].strip()
            else:
                break
        return buffer

    def process(self, text: str, context: Dict[str, Any]) -> str:
        # Semantic Router Intercept — executa tools determinísticas sem Gemini
        # Pula o SemanticRouter para chamadas internas (ex: scheduler, rotinas),
        # sessões ativas (Quiz/Receita) ou textos longos/pedidos de correção de texto.
        match = self._resolve_semantic_match(text, context)
        if match:
            tool_name, tool_args, direct_response = match
            skill = self.skills.get(tool_name)
            if skill:
                if hasattr(skill, "execute_tool"):
                    tool_args["_text"] = text
                    result = skill.execute_tool(tool_args, context)
                else:
                    result = skill.execute(text, context)
                if isinstance(result, dict) and result.get("session") is not None:
                    self._persist_session_state(
                        context.get("db"), context.get("room_id"), tool_name, result["session"]
                    )
                if isinstance(result, str):
                    return result
                elif isinstance(result, dict) and result.get("direct_response"):
                    return result["direct_response"]
            if direct_response:
                return direct_response

        # Fast path: Groq para queries simples que não precisam de ferramentas
        if self._is_simple_query(text, context):
            fast_result = self._process_fast(text, context)
            if fast_result:
                logger.info(f"Groq fast path: {fast_result[:60]}...")
                return fast_result
            logger.info("Groq fast path falhou, caindo para Gemini")

        # Seleciona chave Gemini via key_manager (round-robin + cooldown)
        current_key, selected_key_number, total_keys = next_gemini_key()
        if not current_key:
            return "Erro: Nenhuma chave do Gemini configurada no .env (utilize GEMINI_API_KEYS)."

        logger.info(f"Gemini: usando chave [{selected_key_number} de {total_keys}] para esta requisição.")
        configure_genai(current_key)

        db = context.get("db")
        room_id = context.get("room_id")
        
        history_str = ""
        if db and room_id:
            from core.brain.memory import models
            from datetime import datetime, timedelta, timezone
            
            # 1. Fetch short-term history (isolado por morador no WhatsApp; por cômodo nos satélites)
            last_interactions = self._get_recent_interactions(db, context, limit=3)
            
            for interaction in reversed(last_interactions):
                history_str += f"Usuário: {interaction.input_text}\nAlfredo: {interaction.output_text}\n"
                    
            # 2. Fetch long-term memories using RAG (Vector Search)
            memory_facts = db.query(models.MemoryFact).filter(models.MemoryFact.room_id == room_id).all()
            if memory_facts:
                try:
                    import json
                    from core.services.embedding_service import get_embedding, cosine_similarity
                    # Obtém vetor da fala do usuário
                    user_vec = get_embedding(text)
                    relevant_memories = []
                    
                    if user_vec:
                        for memory in memory_facts:
                            if not memory.embedding:
                                # Se é um dado legado sem embedding, nós mantemos por garantia ou ignoramos?
                                # Por segurança, incluiremos dados sem embeddings ou com falhas
                                relevant_memories.append((1.0, memory.fact))
                                continue
                                
                            try:
                                mem_vec = json.loads(memory.embedding)
                                sim = cosine_similarity(user_vec, mem_vec)
                                if sim > 0.3: # Threshold
                                    relevant_memories.append((sim, memory.fact))
                            except Exception as e:
                                logger.error(f"Erro ao calcular RAG da memória ID {memory.id}: {e}")
                                relevant_memories.append((1.0, memory.fact))
                        
                        # Ordena pela similaridade decrescente e pega os Top 5
                        relevant_memories.sort(key=lambda x: x[0], reverse=True)
                        top_memories = relevant_memories[:5]
                        
                        if top_memories:
                            memories_str = [f"- {m[1]}" for m in top_memories]
                            long_term_memory = "\nFatos permanentes relevantes conhecidos sobre o usuário (Contexto Local):\n" + "\n".join(memories_str)
                        else:
                            long_term_memory = ""
                    else:
                        # Fallback se a API do Google GenAI falhar no embedding
                        memories_str = [f"- {m.fact}" for m in memory_facts[:5]]
                        long_term_memory = "\nFatos permanentes conhecidos sobre o usuário:\n" + "\n".join(memories_str)
                except Exception as e:
                    logger.error(f"Erro fatal no pipeline RAG: {e}")
                    long_term_memory = ""
            else:
                long_term_memory = ""

            # 3. Fetch active session state
            session = self._get_active_session(db, room_id)
            session_context = self._format_session_context(session)
        else:
            long_term_memory = ""
            session_context = ""

        # ── System Prompt compacto e otimizado para voz ───────────────────────
        # Regras de ouro para reduzir TTFT:
        is_whatsapp = context.get("source") == "whatsapp"
        
        system_prompt = (
            "Você é Alfredo, assistente residencial.\n"
            "REGRAS (não negocie):\n"
        )
        
        if is_whatsapp:
            system_prompt += (
                "- Respostas TEXTUAIS VIA WHATSAPP: Pode usar parágrafos, formatar bem, e usar alguns emojis úteis.\n"
                "- DÊ DETALHES COMPLETOS: Se o usuário perguntar sobre jogos, pesquisas, horários, placares, dê detalhes completos (hora, onde assistir, placar).\n"
                "- SEJA PRECISO COM DATAS: Se o usuário perguntar sobre 'hoje', FILTRE a busca e responda APENAS sobre hoje. Não liste eventos de outros dias.\n"
                "- RESPONDA À PERGUNTA: Dê uma resposta rica e amigável, mas focada estritamente no que foi perguntado.\n"
            )
        else:
            system_prompt += (
                "- Respostas FALADAS: sem markdown, listas, asteriscos ou emojis.\n"
                "- 1-2 frases no máximo. Sem introducões ('Claro!', 'Certamente!').\n"
                "- Confirme ações concluídas em até 3 palavras: 'Feito.', 'Pronto!'.\n"
            )
            
        system_prompt += (
            "- Existe tool para a ação? CHAME IMEDIATAMENTE, sem texto antes.\n"
            "- Wake word do sistema é 'alexa' — não corrija o usuário.\n"
            "- Traduções: use <lang=\"LOCALE\">texto</lang>.\n"
            "Quiz ativo: valide, corrija e faça nova pergunta.\n"
            "Receita ativa: UM passo por vez.\n"
            "- WEB SEARCH: SEMPRE use web_search para perguntas factuais atuais "
            "(jogos, horários, onde assistir, valores, resultados, eventos). "
            "Responda APENAS com base nos resultados da busca. "
            "NUNCA invente horários, canais ou informações.\n"
        )
        if long_term_memory:
            system_prompt += f"\n{long_term_memory}"
        if session_context:
            system_prompt += session_context
        if history_str:
            system_prompt += f"\n\nHistórico recente:\n{history_str}"

        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/Sao_Paulo"))
        system_prompt += f"\nHorario: {now.strftime('%d/%m/%Y %H:%M')}"

        tools = self._get_tools_schema()
        model = genai.GenerativeModel(
            model_name='gemini-3.1-flash-lite',
            tools=tools,
            system_instruction=system_prompt,
            generation_config=genai.GenerationConfig(temperature=0.9)
        )

        try:
            import time
            start_time = time.time()
            logger.info("Enviando requisição ao Gemini para Tool Calling...")
            chat = model.start_chat()
            response = chat.send_message(text)
            latency_ms = int((time.time() - start_time) * 1000)
            
            tokens = 0
            if response.usage_metadata:
                tokens = response.usage_metadata.total_token_count

            if response.parts:
                fc_parts = [p for p in response.parts if getattr(p, "function_call", None)]
                if fc_parts:
                    # Preserva qualquer texto que o Gemini gerou junto com as tool calls
                    try:
                        gemini_text = response.text
                    except (ValueError, AttributeError):
                        gemini_text = ""
                    if gemini_text.strip():
                        logger.info(f"Gemini gerou texto + {len(fc_parts)} tool(s): {gemini_text[:60]}...")

                    direct_responses: list[str] = []
                    tool_response_parts = []
                    has_non_direct = False

                    for part in fc_parts:
                        function_name = part.function_call.name
                        arguments = type(part.function_call).to_dict(part.function_call).get("args", {})
                        arguments["_text"] = text
                        logger.info(f"Tool Calling: {function_name} com args {arguments}")

                        skill = self.skills.get(function_name)
                        if not skill:
                            tool_result_obj = {"error": f"Ferramenta '{function_name}' não existe."}
                        else:
                            if "_tool_name" not in arguments:
                                arguments["_tool_name"] = function_name
                            if hasattr(skill, "execute_tool"):
                                tool_result_obj = skill.execute_tool(arguments, context)
                            else:
                                tool_result_obj = skill.execute(text, context)

                        logger.info(f"Resultado da Tool ({function_name}): {tool_result_obj}")

                        # Persist session state if skill returned session data
                        if isinstance(tool_result_obj, dict):
                            session_data = tool_result_obj.get("session")
                            if session_data is not None and db and room_id:
                                from datetime import datetime, timezone
                                existing = db.query(models.SessionState).filter(
                                    models.SessionState.room_id == room_id
                                ).first()
                                if session_data.get("end"):
                                    if existing:
                                        db.delete(existing)
                                        db.commit()
                                        logger.info(f"Sessão encerrada para sala {room_id}")
                                else:
                                    if existing:
                                        existing.skill_name = function_name
                                        existing.state_data = json.dumps(session_data.get("params", {}))
                                        existing.updated_at = datetime.now(timezone.utc)
                                    else:
                                        new_session = models.SessionState(
                                            room_id=room_id,
                                            skill_name=function_name,
                                            state_data=json.dumps(session_data.get("params", {}))
                                        )
                                        db.add(new_session)
                                    db.commit()
                                    logger.info(f"Sessão salva para sala {room_id}: {function_name}")

                        # Sempre registra FunctionResponse para manter paridade com os function_calls do turno
                        tool_response_parts.append(
                            genai.protos.Part(
                                function_response=genai.protos.FunctionResponse(
                                    name=function_name,
                                    response={"result": tool_result_obj}
                                )
                            )
                        )

                        if isinstance(tool_result_obj, str):
                            if tool_result_obj not in direct_responses:
                                direct_responses.append(tool_result_obj)
                        elif isinstance(tool_result_obj, dict) and tool_result_obj.get("direct_response"):
                            dr = str(tool_result_obj["direct_response"])
                            if dr not in direct_responses:
                                direct_responses.append(dr)
                        else:
                            has_non_direct = True

                    # Se TODAS as tools retornaram direct_response, pula segunda chamada ao Gemini
                    if not has_non_direct and direct_responses:
                        logger.info(f"{len(fc_parts)} tool(s) retornaram resposta direta — pulando segunda chamada Gemini")
                        if db and room_id:
                            from core.brain.memory import models
                            ai_usage = models.AIUsage(
                                provider=f"Gemini (Key {selected_key_number})",
                                tokens_used=tokens,
                                latency_ms=latency_ms,
                                room_id=room_id
                            )
                            db.add(ai_usage)
                            db.commit()
                        combined = " ".join(direct_responses)
                        if gemini_text.strip():
                            return f"{gemini_text} {combined}"
                        return combined

                    logger.info(f"Enviando {len(tool_response_parts)} resultado(s) de ferramenta de volta para o Gemini...")
                    tool_start_time = time.time()
                    tool_response = chat.send_message(
                        tool_response_parts,
                        tool_config={"function_calling_config": {"mode": "NONE"}},
                    )
                    latency_ms += int((time.time() - tool_start_time) * 1000)
                    if tool_response.usage_metadata:
                        tokens += tool_response.usage_metadata.total_token_count
                    
                    # Salva no banco de dados
                    if db and room_id:
                        from core.brain.memory import models
                        ai_usage = models.AIUsage(
                            provider=f"Gemini (Key {selected_key_number})",
                            tokens_used=tokens,
                            latency_ms=latency_ms,
                            room_id=room_id
                        )
                        db.add(ai_usage)
                        db.commit()
                        
                    final_text = tool_response.text.strip()
                    logger.info(f"Resposta final gerada: {final_text}")
                    return final_text
                else:
                    logger.info("Nenhuma ferramenta acionada. Resposta direta do Gemini.")
                    
                    # Salva no banco de dados
                    if db and room_id:
                        from core.brain.memory import models
                        ai_usage = models.AIUsage(
                            provider=f"Gemini (Key {selected_key_number})",
                            tokens_used=tokens,
                            latency_ms=latency_ms,
                            room_id=room_id
                        )
                        db.add(ai_usage)
                        db.commit()
                        
                        
                    return response.text.strip()
            
            logger.warning(f"Gemini retornou parts vazias. Finish reason: {response.candidates[0].finish_reason if response.candidates else 'Unknown'}. Fallback sem tools...")
            model_fallback = genai.GenerativeModel(
                model_name='gemini-3.1-flash-lite',
                system_instruction=system_prompt,
                generation_config=genai.GenerationConfig(temperature=0.9)
            )
            chat_fallback = model_fallback.start_chat()
            fallback_resp = chat_fallback.send_message(text)
            
            if fallback_resp.parts:
                return fallback_resp.text.strip()
                
            return "Desculpe, não entendi a resposta do meu novo cérebro."
            
        except Exception as e:
            if is_gemini_auth_error(e):
                logger.error(f"Chave Gemini [{selected_key_number}] inválida/desativada (401/403)! Desabilitando e trocando de chave.")
                mark_gemini_invalid(current_key, str(e))
                return self._process_with_fallback(text, context, tried_keys={current_key})
            if is_gemini_rate_limit_error(e):
                logger.warning(f"Chave Gemini [{selected_key_number}] atingiu rate limit! Cooldown de 60s.")
                mark_gemini_cooldown(current_key)
                return self._process_with_fallback(text, context, tried_keys={current_key})
            logger.error(f"Erro na API do Gemini: {e}")
            return "Tive um problema de comunicação com o meu núcleo neural."

    def _process_with_fallback(self, text: str, context: Dict[str, Any], tried_keys: set | None = None) -> str:
        """Tenta processar com as próximas chaves Gemini disponíveis (após 401/403/429),
        suportando múltiplas tool calls na mesma resposta."""
        tried = set(tried_keys or set())
        status_info = get_simple_status()
        max_attempts = max(1, status_info.get("gemini_total_keys", 1))
        tools = self._get_tools_schema()

        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/Sao_Paulo"))
        system_prompt = (
            "Você é o Alfredo, assistente residencial amigável e natural. "
            "NUNCA use emojis. Se o usuário te chamar de Alexa, não corrija. "
            "REGRA CRÍTICA: se existe uma ferramenta para a ação pedida, você DEVE chamá-la. "
            "Se o usuário pedir ações em vários dispositivos/cômodos, chame a ferramenta múltiplas vezes."
            f"\n\nHorário: {now.strftime('%d/%m/%Y %H:%M')}"
        )

        for _ in range(max_attempts):
            current_key, selected_key_number, total_keys = next_gemini_key()
            if not current_key or current_key in tried:
                break
            tried.add(current_key)
            logger.info(f"Gemini retry: usando chave [{selected_key_number} de {total_keys}]")
            try:
                configure_genai(current_key)
                model = genai.GenerativeModel(
                    model_name='gemini-3.1-flash-lite',
                    tools=tools,
                    system_instruction=system_prompt,
                    generation_config=genai.GenerationConfig(temperature=0.9)
                )
                chat = model.start_chat()
                response = chat.send_message(text)

                if response.parts:
                    fc_parts = [p for p in response.parts if getattr(p, "function_call", None)]
                    if fc_parts:
                        tool_response_parts = []
                        direct_responses = []
                        has_non_direct = False
                        for part in fc_parts:
                            function_name = part.function_call.name
                            arguments = type(part.function_call).to_dict(part.function_call).get("args", {})
                            arguments["_text"] = text
                            if "_tool_name" not in arguments:
                                arguments["_tool_name"] = function_name
                            skill = self.skills.get(function_name)
                            if not skill:
                                tool_result_obj = {"error": f"Ferramenta '{function_name}' não existe."}
                            elif hasattr(skill, "execute_tool"):
                                tool_result_obj = skill.execute_tool(arguments, context)
                            else:
                                tool_result_obj = skill.execute(text, context)

                            tool_response_parts.append(
                                genai.protos.Part(
                                    function_response=genai.protos.FunctionResponse(
                                        name=function_name,
                                        response={"result": tool_result_obj}
                                    )
                                )
                            )
                            if isinstance(tool_result_obj, str):
                                if tool_result_obj not in direct_responses:
                                    direct_responses.append(tool_result_obj)
                            elif isinstance(tool_result_obj, dict) and tool_result_obj.get("direct_response"):
                                dr = str(tool_result_obj["direct_response"])
                                if dr not in direct_responses:
                                    direct_responses.append(dr)
                            else:
                                has_non_direct = True

                        if not has_non_direct and direct_responses:
                            return " ".join(direct_responses)

                        tool_response = chat.send_message(
                            tool_response_parts,
                            tool_config={"function_calling_config": {"mode": "NONE"}},
                        )
                        return tool_response.text.strip()
                    return response.text.strip()
                return "Desculpe, não consegui processar sua solicitação no momento."
            except Exception as e2:
                if is_gemini_auth_error(e2):
                    mark_gemini_invalid(current_key, str(e2))
                    continue
                if is_gemini_rate_limit_error(e2):
                    mark_gemini_cooldown(current_key)
                    continue
                logger.error(f"Erro no fallback do Gemini: {e2}")
                return "Tive um problema de comunicação com o meu núcleo neural."

        return "Todas as chaves do Gemini estão temporariamente indisponíveis. Tente novamente em instantes."

    async def process_stream_async(self, text: str, context: Dict[str, Any]):
        """
        Gera a resposta via stream verdadeiro do Gemini, fazendo yield de frases
        completas conforme chegam para que o TTS possa começar a falar imediatamente.
        
        Para tool calls, executa a skill e faz yield do resultado (ou re-envia
        ao Gemini para formatação, também em streaming real).
        """
        import asyncio
        import time

        # ──────────────────────────────────────────────────────────────
        # FAST INTERCEPT: Semantic routing local para comandos diretos (<5ms)
        # ──────────────────────────────────────────────────────────────
        
        db = context.get("db")
        room_id = context.get("room_id")
        
        match = self._resolve_semantic_match(text, context)
        if match:
            if True:
                tool_name, tool_args, direct_response = match
                
                # Registra TTFB rápido caso a tool demore muito (o generator só envia chunks)
                # O direct_response pode ser feito no yield, mas se precisar chamar a skill:
                if direct_response:
                    for sentence in self._extract_sentences(direct_response):
                        yield sentence + " "
                    remainder = self._get_remainder(direct_response)
                    if remainder.strip():
                        yield remainder.strip() + " "
                    
                    # Chama a tool async pra executar a ação por trás dos panos (TV, música)
                    # Usa uma sessão própria do banco para evitar race condition quando
                    # o endpoint de streaming fecha context["db"] no finally após o TTS.
                    skill = self.skills.get(tool_name)
                    if skill:
                        if not hasattr(self, '_bg_tasks'):
                            self._bg_tasks = set()

                        def _run_bg_skill(s=skill, args=dict(tool_args), ctx=dict(context), txt=text):
                            from core.brain.memory.database import SessionLocal
                            bg_db = SessionLocal()
                            try:
                                ctx["db"] = bg_db
                                if hasattr(s, "execute_tool"):
                                    args["_text"] = txt
                                    return s.execute_tool(args, ctx)
                                return s.execute(txt, ctx)
                            except Exception as bg_err:
                                logger.error(f"Erro em background na skill {tool_name}: {bg_err}")
                            finally:
                                bg_db.close()

                        task = asyncio.create_task(asyncio.to_thread(_run_bg_skill))
                        self._bg_tasks.add(task)
                        task.add_done_callback(self._bg_tasks.discard)
                    return
                else:
                    # Precisamos da skill pra gerar a resposta (ex: pegar horas)
                    skill = self.skills.get(tool_name)
                    if skill:
                        if hasattr(skill, "execute_tool"):
                            tool_args["_text"] = text
                            result = await asyncio.to_thread(skill.execute_tool, tool_args, context)
                        else:
                            result = await asyncio.to_thread(skill.execute, text, context)
                            
                        if isinstance(result, dict) and result.get("session") is not None:
                            self._persist_session_state(db, room_id, tool_name, result["session"])
                        if isinstance(result, str):
                            for sentence in self._extract_sentences(result):
                                yield sentence + " "
                            remainder = self._get_remainder(result)
                            if remainder.strip():
                                yield remainder.strip() + " "
                            return
                        elif isinstance(result, dict) and result.get("direct_response"):
                            for sentence in self._extract_sentences(result["direct_response"]):
                                yield sentence + " "
                            remainder = self._get_remainder(result["direct_response"])
                            if remainder.strip():
                                yield remainder.strip() + " "
                            return

        # ──────────────────────────────────────────────────────────────
        # FIX DE LATÊNCIA: checar o fast path do Groq ANTES de mexer no
        # cliente do Gemini. Antes, a rotação de chave + limpeza do cache
        # do SDK (_client_manager.clients.clear() + genai.configure())
        # rodava em TODA requisição, mesmo nas que caem no fast path e
        # nunca chegam a chamar o Gemini nesse turno. Isso forçava a
        # reconstrução do cliente HTTP/gRPC (custo de conexão) à toa.
        # Movendo pra depois do fast path, esse custo só é pago quando
        # o Gemini de fato vai ser usado.
        # ──────────────────────────────────────────────────────────────

        # Fast path: Groq para queries simples que não precisam de ferramentas
        if self._is_simple_query(text, context):
            success = False
            async for chunk in self._process_fast_stream(text, context):
                yield chunk
                success = True
            
            if success:
                return
                
            logger.info("Groq fast path (stream) falhou, caindo para Gemini (stream)")
        # Montar contexto idêntico ao `process` (uma única vez, reutilizado em caso de troca de chave)
        db = context.get("db")
        room_id = context.get("room_id")
        history_str = ""
        long_term_memory = ""
        session_context = ""
        
        if db and room_id:
            from core.brain.memory import models
            from datetime import datetime, timedelta, timezone
            
            last_interactions = self._get_recent_interactions(db, context, limit=3)
            
            for interaction in reversed(last_interactions):
                history_str += f"Usuário: {interaction.input_text}\nAlfredo: {interaction.output_text}\n"
                    
            memory_facts = db.query(models.MemoryFact).filter(models.MemoryFact.room_id == room_id).all()
            if memory_facts:
                long_term_memory = "\nFatos permanentes conhecidos sobre o usuário:\n" + "\n".join([f"- {m.fact}" for m in memory_facts])

            # Fetch active session state (ignora leitura pausada ou sessões expiradas)
            session = self._get_active_session(db, room_id)
            session_context = self._format_session_context(session)

        # ── System Prompt compacto (streaming) ──────────────────────────────────
        system_prompt = (
            "Você é Alfredo, assistente residencial de voz.\n"
            "REGRAS (não negocie):\n"
            "- Respostas FALADAS: sem markdown, listas, asteriscos ou emojis.\n"
            "- 1-2 frases no máximo. Sem introducões ('Claro!', 'Certamente!').\n"
            "- Existe tool para a ação? CHAME IMEDIATAMENTE, sem texto antes.\n"
            "- Confirme ações concluídas em até 3 palavras: 'Feito.', 'Pronto!'.\n"
            "- Wake word do sistema é 'alexa' — não corrija o usuário.\n"
            "- Traduções: use <lang=\"LOCALE\">texto</lang>.\n"
            "Quiz ativo: valide, corrija e faça nova pergunta.\n"
            "Receita ativa: UM passo por vez."
        )
        if long_term_memory: system_prompt += f"\n{long_term_memory}"
        if session_context: system_prompt += session_context
        if history_str: system_prompt += f"\n\nHistórico recente:\n{history_str}"

        # Horario atual injetado de forma compacta
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/Sao_Paulo"))
        system_prompt += f"\nHorario: {now.strftime('%d/%m/%Y %H:%M')}"

        tools = self._get_tools_schema()

        # Loop resiliente multi-chave: garante retry transparente em 401/403/429
        # inclusive quando send_message_async falha antes do primeiro chunk.
        status_info = get_simple_status()
        max_attempts = max(1, status_info.get("gemini_total_keys", 1))
        tried_keys = set()

        buffer = ""
        first_chunk = False
        is_tool = False
        tool_calls_to_execute = []
        chat = None
        t_start = time.time()
        stream_succeeded = False
        selected_key_number = 0

        for _ in range(max_attempts):
            current_key, selected_key_number, total_keys = next_gemini_key()
            if not current_key or current_key in tried_keys:
                break
            tried_keys.add(current_key)

            logger.info(f"Gemini: usando chave [{selected_key_number} de {total_keys}] para este stream.")
            configure_genai(current_key)

            model = genai.GenerativeModel(
                model_name='gemini-3.1-flash-lite',
                system_instruction=system_prompt,
                tools=tools,
                generation_config=genai.GenerationConfig(temperature=0.8)
            )
            chat = model.start_chat()

            logger.info("Iniciando requisição ao Gemini (Stream)...")
            t_start = time.time()
            buffer = ""
            first_chunk = False
            is_tool = False
            tool_calls_to_execute = []

            try:
                response = await chat.send_message_async(text, stream=True)
                async for chunk in response:
                    try:
                        if chunk.parts:
                            for part in chunk.parts:
                                if part.function_call:
                                    is_tool = True
                                    tool_calls_to_execute.append({
                                        "name": part.function_call.name,
                                        "args": type(part.function_call).to_dict(part.function_call).get("args", {})
                                    })
                    except Exception:
                        pass

                    chunk_text = ""
                    try:
                        chunk_text = chunk.text
                    except Exception:
                        pass

                    if chunk_text:
                        if not first_chunk:
                            logger.info(f"GEMINI TTFB (Primeiro Chunk): {time.time() - t_start:.3f}s")
                            first_chunk = True
                        buffer += chunk_text

                        # STREAMING REAL: yield frases completas imediatamente
                        for sentence in self._extract_sentences(buffer):
                            yield sentence + " "
                        buffer = self._get_remainder(buffer)

                stream_succeeded = True
                break
            except Exception as e:
                if is_gemini_auth_error(e):
                    logger.error(
                        f"Chave Gemini [{selected_key_number}] inválida/desativada no stream (401/403)! "
                        "Desabilitando e tentando próxima chave..."
                    )
                    mark_gemini_invalid(current_key, str(e))
                    if not first_chunk:
                        continue
                elif is_gemini_rate_limit_error(e):
                    logger.warning(
                        f"Chave Gemini [{selected_key_number}] atingiu rate limit no stream! "
                        "Cooldown 60s e tentando próxima chave..."
                    )
                    mark_gemini_cooldown(current_key)
                    if not first_chunk:
                        continue
                else:
                    logger.error(f"Erro no stream do Gemini: {e}")
                    if not first_chunk:
                        yield "Tive uma pequena falha nos meus circuitos, mas já estou de volta."
                    return

        if not stream_succeeded and not first_chunk:
            yield "Desculpe, minhas chaves de inteligência artificial estão indisponíveis no momento."
            return

        if is_tool and tool_calls_to_execute:
            tool_responses_list = []
            direct_response_accumulated = ""
            
            for t_call in tool_calls_to_execute:
                t_name = t_call["name"]
                t_args = t_call["args"]
                if "_tool_name" not in t_args:
                    t_args["_tool_name"] = t_name
                logger.info(f"Tool Call detectado no stream: {t_name} ({time.time() - t_start:.2f}s). Executando...")
                if t_name in {"web_search"}:
                    on_slow_tool = context.get("on_slow_tool")
                    if callable(on_slow_tool):
                        try:
                            on_slow_tool()
                        except Exception:
                            pass
                
                skill = self.skills.get(t_name)
                tool_result_obj = None
                if skill:
                    if hasattr(skill, "execute_tool"):
                        t_args["_text"] = text
                        tool_result_obj = await asyncio.to_thread(skill.execute_tool, t_args, context)
                    else:
                        tool_result_obj = await asyncio.to_thread(skill.execute, text, context)

                    # Persist session state if skill returned session data
                    if isinstance(tool_result_obj, dict):
                        session_data = tool_result_obj.get("session")
                        if session_data is not None and db and room_id:
                            from datetime import datetime, timezone
                            existing = db.query(models.SessionState).filter(
                                models.SessionState.room_id == room_id
                            ).first()
                            if session_data.get("end"):
                                if existing:
                                    db.delete(existing)
                                    db.commit()
                                    logger.info(f"Sessão encerrada para sala {room_id}")
                            else:
                                if existing:
                                    existing.skill_name = t_name
                                    existing.state_data = json.dumps(session_data.get("params", {}))
                                    existing.updated_at = datetime.now(timezone.utc)
                                else:
                                    new_session = models.SessionState(
                                        room_id=room_id,
                                        skill_name=t_name,
                                        state_data=json.dumps(session_data.get("params", {}))
                                    )
                                    db.add(new_session)
                                db.commit()
                                logger.info(f"Sessão salva para sala {room_id}: {t_name}")

                if isinstance(tool_result_obj, str):
                    direct_response_accumulated += tool_result_obj + " "
                    tool_responses_list.append(genai.protos.Part(
                        function_response=genai.protos.FunctionResponse(
                            name=t_name,
                            response={"result": tool_result_obj}
                        )
                    ))
                elif isinstance(tool_result_obj, dict) and tool_result_obj.get("direct_response"):
                    direct_response_accumulated += tool_result_obj["direct_response"] + " "
                    tool_responses_list.append(genai.protos.Part(
                        function_response=genai.protos.FunctionResponse(
                            name=t_name,
                            response={"result": tool_result_obj}
                        )
                    ))
                else:
                    tool_responses_list.append(genai.protos.Part(
                        function_response=genai.protos.FunctionResponse(
                            name=t_name,
                            response={"result": tool_result_obj if tool_result_obj else "Desculpe, a ferramenta solicitada não existe."}
                        )
                    ))

            if direct_response_accumulated.strip():
                logger.info(f"Tool(s) retornaram string direta — pulando segunda chamada Gemini")
                direct = f"{buffer} {direct_response_accumulated.strip()}" if buffer.strip() else direct_response_accumulated.strip()
                yield direct.strip()
                buffer = ""  # Já fez yield
            else:
                # Segunda chamada ao Gemini para formatar a resposta da tool — TAMBÉM em streaming real
                logger.info("Enviando resultado(s) da tool ao Gemini (stream)...")
                # Mandar todas as partes de uma vez, proibindo novo tool call no 2º turno
                tool_response_stream = await chat.send_message_async(
                    tool_responses_list,
                    stream=True,
                    tool_config={"function_calling_config": {"mode": "NONE"}},
                )
                second_turn_yielded = False

                async for chunk in tool_response_stream:
                    chunk_text = ""
                    try:
                        chunk_text = chunk.text
                    except ValueError:
                        # Gemini returns ValueError for chunk.text if it's a function call or blocked by safety
                        if chunk.candidates and chunk.candidates[0].finish_reason:
                            reason = chunk.candidates[0].finish_reason
                            logger.warning(f"Resposta bloqueada ou interrompida no 2º turno. Motivo: {reason}")
                        elif chunk.parts and getattr(chunk.parts[0], "function_call", None):
                            logger.warning(f"Gemini tentou chamar outra tool no 2º turno: {chunk.parts[0].function_call.name}")
                        else:
                            logger.warning(f"Falha ao extrair texto do chunk no 2º turno: {chunk}")
                    except Exception as e:
                        logger.error(f"Erro inesperado ao ler chunk no 2º turno: {e}")
                        
                    if chunk_text:
                        second_turn_yielded = True
                        buffer += chunk_text
                        # Streaming real também na segunda chamada
                        for sentence in self._extract_sentences(buffer):
                            yield sentence + " "
                        buffer = self._get_remainder(buffer)

        # Yield qualquer sobra restante no buffer
        if buffer.strip():
            yield buffer.strip()
            if 'second_turn_yielded' in locals():
                second_turn_yielded = True
        
        if 'second_turn_yielded' in locals() and not second_turn_yielded:
            logger.warning("O 2º turno do Gemini não gerou nenhum texto. Usando resposta de fallback.")
            yield "A ferramenta concluiu, mas tive um problema para formular a resposta final."
        
        total_time = time.time() - t_start
        logger.info(f"Pipeline LLM concluído em {total_time:.2f}s")

_router_instance = None

def get_router():
    """Singleton: evita re-instanciar 14 skills a cada request."""
    global _router_instance
    if _router_instance is None:
        _router_instance = AgentRouter()
    return _router_instance