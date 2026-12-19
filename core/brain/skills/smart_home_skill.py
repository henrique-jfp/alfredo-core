"""
Skill para controlar dispositivos de casa inteligente (lâmpadas, ventiladores,
tomadas) via Home Assistant. Segue o mesmo padrão de tv_skill.py:

  - execute_tool(self, arguments, context)
  - Resolução de cômodo em 3 etapas (target_room → room_id → fallback)
  - Retorna dict com direct_response para evitar segunda chamada ao Gemini

v2 – Otimizações:
  - Prioriza cenas do HA (scene.*) sobre entidades individuais
  - Executa chamadas ao HA em background thread (não bloqueia o TTS)
  - Retry com backoff em caso de falha de rede
  - Resposta sempre "Ok." para latência mínima
  - Suporta múltiplos comandos (batch) na mesma requisição
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, List

logger = logging.getLogger("alfredo.smart_home_skill")


# ═══════════════════════════════════════════════════════════════════════════
# RESOLUÇÃO DE CÔMODO
# ═══════════════════════════════════════════════════════════════════════════

def _resolve_room_id(db, target_room: str | None, fallback_room_id: str | None) -> str | None:
    """Resolve um cômodo em 3 etapas, igual à tv_skill.py:

    1. Se target_room foi informado, tenta casar pelo nome na tabela rooms.
    2. Se não achou, usa o room_id do satélite (de onde a pessoa falou).
    3. Fallback: pega o primeiro cômodo cadastrado no banco.
    """
    from core.brain.memory import models

    room_row = None

    # Etapa 1 — target_room informado pelo parser
    if target_room:
        t = target_room.lower().strip()

        # Se já veio como ROOM_* (do parser data-driven), busca direto
        if t.startswith("room_"):
            room_row = (
                db.query(models.Room)
                .filter(models.Room.room_id == target_room)
                .first()
            )
            if not room_row and target_room == "ROOM_BEDROOM":
                room_row = (
                    db.query(models.Room)
                    .filter(models.Room.room_id == "ROOM_BEDROOM_MASTER")
                    .first()
                )
            if not room_row and target_room == "ROOM_SALA":
                room_row = (
                    db.query(models.Room)
                    .filter(models.Room.room_id == "ROOM_LIVING")
                    .first()
                )
        else:
            # Tenta match por nome (sem artigos/preposições)
            t_clean = t.replace(" do ", " ").replace(" da ", " ").replace(" de ", " ").replace(" no ", " ").replace(" na ", " ")
            t_clean = " ".join(t_clean.split())

            room_row = (
                db.query(models.Room)
                .filter(models.Room.name.ilike(t_clean))
                .first()
            )
            if not room_row:
                room_row = (
                    db.query(models.Room)
                    .filter(models.Room.room_id.ilike(f"%{t_clean}%"))
                    .first()
                )
            if not room_row:
                room_row = (
                    db.query(models.Room)
                    .filter(models.Room.name.ilike(f"%{t_clean}%"))
                    .first()
                )
            if not room_row:
                room_row = (
                    db.query(models.Room)
                    .filter(models.Room.name.ilike(f"%{t}%"))
                    .first()
                )

    # Etapa 2 — cômodo físico de onde o usuário falou
    if not room_row and fallback_room_id:
        room_row = (
            db.query(models.Room)
            .filter(models.Room.room_id == fallback_room_id)
            .first()
        )

    # Etapa 3 — primeiro cômodo disponível
    if not room_row:
        room_row = db.query(models.Room).first()

    return room_row.room_id if room_row else None


# ═══════════════════════════════════════════════════════════════════════════
# RESOLUÇÃO DE DISPOSITIVOS
# ═══════════════════════════════════════════════════════════════════════════

def _resolve_devices(db, room_id: str, device_type: str | None = None, device_name: str | None = None):
    """Retorna lista de SmartDevice do cômodo, opcionalmente filtrados."""
    from core.brain.memory import models

    q = db.query(models.SmartDevice).filter(
        models.SmartDevice.room_id == room_id,
        models.SmartDevice.is_active == True,
    )

    if device_type:
        q = q.filter(models.SmartDevice.device_type == device_type)
    if device_name:
        q = q.filter(models.SmartDevice.friendly_name.ilike(f"%{device_name}%"))

    return q.all()


# ═══════════════════════════════════════════════════════════════════════════
# SELEÇÃO INTELIGENTE DE CENA vs ENTIDADE
# ═══════════════════════════════════════════════════════════════════════════

def _pick_best_device(devices: list, action: str, device_name: str | None, device_type: str | None) -> list:
    """Dado uma lista de dispositivos, seleciona o melhor subconjunto
    priorizando cenas do HA (scene.*) sobre entidades individuais.

    REGRAS IMPORTANTES (baseadas no hardware físico):
      - LUZ é um TOGGLE: scene.luz_* liga E desliga (mesmo botão RF)
        → Para turn_on E turn_off de luz, usa scene.luz_*
        → NUNCA usar scene.desligar_* para desligar só a luz!
      - VENTILADOR off: usa scene.desligar_ventilador_*
      - "DESLIGAR TUDO": usa scene.desligar_* (master off)
        → Só quando device_name="desligar" (pedido explícito)
    """
    if not devices:
        return []

    scenes = [d for d in devices if d.entity_id.startswith("scene.")]
    non_scenes = [d for d in devices if not d.entity_id.startswith("scene.")]

    # ── Ações avançadas de lâmpada inteligente (cor/temperatura/brilho) ──
    # Exigem entidade light.* real (cenas RF/IR não suportam cor nem brilho)
    if action in ("set_color", "set_color_temp", "set_brightness"):
        light_entities = [d for d in non_scenes if d.entity_id.startswith("light.")]
        if light_entities:
            return light_entities
        if non_scenes:
            return non_scenes

    # Se buscou por nome específico (ex: "ventilador 3", "desligar"), retorna direto
    if device_name:
        return devices

    if not scenes:
        return non_scenes

    # ── LUZ: sempre usa a cena "luz" (toggle físico) ──────────────
    if device_type == "light":
        # Pega cenas que NÃO são "desligar" (ou seja, scene.luz_*)
        luz_scenes = [s for s in scenes if "desligar" not in s.friendly_name.lower()]
        if luz_scenes:
            return [luz_scenes[0]]
        return non_scenes  # Fallback para entidade light.* real

    # ── VENTILADOR ────────────────────────────────────────────────
    if device_type == "fan":
        if action == "turn_off":
            # Desligar ventilador → usa scene.desligar_ventilador_*
            off_scenes = [s for s in scenes if "desligar" in s.friendly_name.lower()]
            if off_scenes:
                return [off_scenes[0]]
        else:
            # Ligar ventilador (genérico sem velocidade) → primeiro que não é "desligar"
            on_scenes = [s for s in scenes if "desligar" not in s.friendly_name.lower()]
            if on_scenes:
                return [on_scenes[0]]
        return non_scenes

    # ── VENTILAÇÃO / EXAUSTÃO ─────────────────────────────────────
    if device_type in ("ventilation", "exhaust"):
        # Só tem uma cena por tipo, retorna a primeira
        return [scenes[0]] if scenes else non_scenes

    # ── TV (IR Hub) ───────────────────────────────────────────────
    if device_type == "tv":
        # TV via IR é normalmente um botão único (toggle), então
        # usamos a primeira cena disponível independentemente do nome
        if scenes:
            return [scenes[0]]
        return non_scenes

    # ── GENÉRICO (tomada, etc.) ───────────────────────────────────
    if action == "turn_off":
        off_scenes = [s for s in scenes if "desligar" in s.friendly_name.lower()]
        if off_scenes:
            return [off_scenes[0]]
    else:
        on_scenes = [s for s in scenes if "desligar" not in s.friendly_name.lower()]
        if on_scenes:
            return [on_scenes[0]]

    return non_scenes if non_scenes else devices


# ═══════════════════════════════════════════════════════════════════════════
# EXECUÇÃO EM BACKGROUND (NÃO BLOQUEIA O PIPELINE)
# ═══════════════════════════════════════════════════════════════════════════

def _is_toggle_job(job: Dict[str, Any]) -> bool:
    """Retorna True se o job for um comando toggle não-idempotente (ex.: scene.luz_*,
    scene.ligar_desligar_*, action='toggle'). Reenviar esses comandos após ReadTimeout
    pode reverter o estado físico do aparelho (religar uma luz que acabou de apagar)."""
    action = str(job.get("action") or "").lower()
    if action == "toggle":
        return True
    entity_id = str(job.get("entity_id") or "").lower()
    if not entity_id.startswith("scene."):
        return False
    if "ligar_desligar" in entity_id or entity_id.startswith("scene.luz_"):
        return True
    dev_type = str(job.get("device_type") or "").lower()
    if dev_type in ("light", "tv") and "desligar_" not in entity_id:
        return True
    return False


def _is_read_timeout(exc: Exception) -> bool:
    """Retorna True quando o erro é ReadTimeout (requisição já foi enviada ao HA,
    apenas o ACK demorou — diferente de ConnectTimeout/ConnectionError)."""
    try:
        import requests
        if isinstance(exc, requests.ConnectTimeout):
            return False
        if isinstance(exc, requests.ReadTimeout):
            return True
    except Exception:
        pass
    msg = str(exc or "").lower()
    return "read timed out" in msg


def _dispatch_single_ha_job(ha, job: Dict[str, Any]) -> bool:
    """Executa um único job no Home Assistant com proteção contra retry de toggle em ReadTimeout."""
    entity_id = job["entity_id"]
    action = job["action"]
    kwargs = job.get("kwargs", {})
    is_scene = entity_id.startswith("scene.")
    is_toggle = _is_toggle_job(job)

    for attempt in range(3):
        try:
            if action == "activate_scene" or (action == "turn_on" and is_scene):
                ha.activate_scene(entity_id)
            elif action == "turn_on":
                ha.turn_on(entity_id, **kwargs)
            elif action == "turn_off":
                if is_scene:
                    ha.activate_scene(entity_id)  # Cena de desligar = ativa a cena
                else:
                    ha.turn_off(entity_id)
            elif action == "toggle":
                ha.toggle(entity_id)
            elif action == "set_brightness":
                ha.set_brightness(entity_id, kwargs.get("brightness", 128))
            elif action == "set_speed":
                ha.set_speed(entity_id, kwargs.get("speed", "medium"))
            elif action == "set_color":
                if hasattr(ha, "set_color"):
                    ha.set_color(
                        entity_id,
                        rgb_color=kwargs.get("color", [255, 255, 255]),
                        brightness=kwargs.get("brightness"),
                    )
                else:
                    ha.turn_on(entity_id)  # Fallback
            elif action == "set_color_temp":
                if hasattr(ha, "set_color_temp"):
                    ha.set_color_temp(
                        entity_id,
                        kelvin=kwargs.get("color_temp", 4000),
                        brightness=kwargs.get("brightness"),
                    )
                else:
                    ha.turn_on(entity_id)  # Fallback
            return True

        except Exception as e:
            if is_toggle and _is_read_timeout(e):
                logger.warning(
                    f"ReadTimeout em cena/comando toggle {entity_id} — retry bloqueado para evitar "
                    f"reversão de estado físico (sinal provavelmente já entregue ao hub)."
                )
                return True
            if attempt < 2:
                wait = 0.1 * (attempt + 1)
                logger.warning(f"Retry {attempt+1}/2 para {entity_id}: {e} (aguardando {wait}s)")
                time.sleep(wait)
            else:
                logger.error(f"Falha permanente ao controlar {entity_id}: {e}")
                return False
    return False


def _execute_ha_calls(jobs: List[Dict[str, Any]]):
    """Executa todas as chamadas ao Home Assistant.

    - Agrupa jobs por cômodo (`room_id`): cômodos distintos rodam em PARALELO
      para evitar soma de latências (ex.: quarto + sala), enquanto múltiplos
      comandos no mesmo cômodo rodam em sequência para evitar colisão no hub IR/RF.
    - Bloqueia retry em ReadTimeout para cenas toggle (`scene.luz_*`, `scene.ligar_desligar_*`).
    """
    from core.services.home_assistant import HomeAssistantManager

    ha = HomeAssistantManager()
    t0 = time.monotonic()

    if not jobs:
        return 0, 0

    room_buckets: Dict[str, List[Dict[str, Any]]] = {}
    for idx, job in enumerate(jobs):
        r_key = str(job.get("room_id") or f"_single_{idx}")
        room_buckets.setdefault(r_key, []).append(job)

    def _run_bucket(bucket_jobs: List[Dict[str, Any]]):
        b_ok = 0
        b_fail = 0
        for j_idx, jb in enumerate(bucket_jobs):
            if _dispatch_single_ha_job(ha, jb):
                b_ok += 1
            else:
                b_fail += 1
            # Pequeno respiro entre múltiplos pulsos IR/RF no mesmo cômodo/hub
            if j_idx < len(bucket_jobs) - 1 and jb["entity_id"].startswith("scene."):
                time.sleep(0.15)
        return b_ok, b_fail

    ok_count = 0
    fail_count = 0

    if len(room_buckets) <= 1:
        for bucket in room_buckets.values():
            b_ok, b_fail = _run_bucket(bucket)
            ok_count += b_ok
            fail_count += b_fail
    else:
        with ThreadPoolExecutor(max_workers=min(4, len(room_buckets))) as pool:
            futures = [pool.submit(_run_bucket, bucket) for bucket in room_buckets.values()]
            for fut in futures:
                b_ok, b_fail = fut.result()
                ok_count += b_ok
                fail_count += b_fail

    elapsed = (time.monotonic() - t0) * 1000
    logger.info(
        f"HA background: {ok_count} ok, {fail_count} falhas, "
        f"{len(jobs)} chamadas em {elapsed:.0f}ms"
    )
    return ok_count, fail_count


# ═══════════════════════════════════════════════════════════════════════════
# SKILL PRINCIPAL
# ═══════════════════════════════════════════════════════════════════════════

class SmartHomeSkill:
    """Controla dispositivos de casa inteligente via Home Assistant."""

    def execute_tool(self, arguments: Dict[str, Any], context: Dict[str, Any]) -> str | dict:
        """Ponto de entrada principal. Recebe argumentos do parser e contexto do pipeline.
        Suporta tanto uma única ação quanto lotes (`{"actions": [...]}`) gerados
        pelo FastSemanticRouter para comandos compostos ("desligue a luz e o ventilador")."""

        db = context.get("db")
        fallback_room_id = context.get("room_id")

        if not db:
            return "Erro: banco de dados não disponível."

        # Normaliza entrada para lista de sub-comandos (suporte nativo a multi-comandos)
        batch = arguments.get("actions")
        if isinstance(batch, list) and batch:
            sub_commands = [cmd for cmd in batch if isinstance(cmd, dict)]
        else:
            sub_commands = [arguments]

        jobs = []
        tv_delegations = []
        seen_jobs = set()
        any_valid_action = False

        for cmd in sub_commands:
            action = cmd.get("action")
            device_type = cmd.get("device_type")
            device_name = cmd.get("device_name")
            target_room = cmd.get("target_room")

            if not action:
                continue
            any_valid_action = True

            # ── Resolve o cômodo ──────────────────────────────────────────
            resolved_room_id = _resolve_room_id(db, target_room, fallback_room_id)
            if not resolved_room_id:
                logger.warning(f"SmartHome: cômodo não encontrado para target_room={target_room}")
                continue

            logger.info(f"SmartHome: action={action}, type={device_type}, name={device_name}, room={resolved_room_id}")

            # ── Busca dispositivos ────────────────────────────────────────
            devices = _resolve_devices(db, resolved_room_id, device_type, device_name)

            if not devices and device_name:
                # Tenta sem device_name (pode ser que "ventilador 3" não esteja exato)
                devices = _resolve_devices(db, resolved_room_id, device_type, None)

            if not devices:
                # Se pediu TV e o cômodo não tem cena IR no smart_devices (ex: TV Samsung da sala
                # em comando composto "liga a luz da sala, ventilador no 3, liga a TV e abre o netflix"),
                # delega para TVSkill (incluindo open_app em sequência quando houver app_name).
                if device_type == "tv" and action in ("turn_on", "turn_off", "open_app", "channel_name"):
                    app_name = cmd.get("app_name")
                    channel_name = cmd.get("channel_name")
                    tv_actions = []
                    if action == "turn_on":
                        tv_actions.append({"action": "power_on", "target_room": resolved_room_id})
                        if app_name:
                            tv_actions.append({"action": "open_app", "app_name": app_name})
                        elif channel_name:
                            tv_actions.append({"action": "channel_name", "channel_name": channel_name})
                    elif action == "turn_off":
                        tv_actions.append({"action": "power_off", "target_room": resolved_room_id})
                    elif action == "open_app" and app_name:
                        tv_actions.append({"action": "open_app", "app_name": app_name, "target_room": resolved_room_id})
                    elif action == "channel_name" and channel_name:
                        tv_actions.append({"action": "channel_name", "channel_name": channel_name, "target_room": resolved_room_id})
                    if tv_actions:
                        tv_delegations.append({
                            "actions": tv_actions,
                            "target_room": resolved_room_id,
                        })
                    continue
                logger.warning(f"Nenhum dispositivo encontrado: room={resolved_room_id}, type={device_type}, name={device_name}")
                continue

            # ── Seleciona os melhores dispositivos (cena vs entidade) ─────
            selected = _pick_best_device(devices, action, device_name, device_type)

            if not selected:
                logger.warning(f"Nenhum dispositivo selecionado após filtragem: room={resolved_room_id}")
                continue

            # ── Normaliza parâmetros de brilho (brightness / brightness_pct / value) ──
            brightness_val = cmd.get("brightness")
            if brightness_val is None and cmd.get("brightness_pct") is not None:
                pct = max(0, min(100, int(cmd["brightness_pct"])))
                brightness_val = 0 if pct == 0 else max(1, round((pct / 100) * 255))
            elif brightness_val is None and cmd.get("value") is not None and action in ("set_brightness", "set_color", "set_color_temp", "turn_on"):
                raw_val = int(cmd["value"])
                # Se veio 0-100 de um comando LLM como porcentagem ou 0-255 direto
                brightness_val = max(0, min(255, raw_val))

            color_val = cmd.get("color") or cmd.get("rgb_color")
            color_temp_val = cmd.get("color_temp") or cmd.get("color_temp_kelvin")

            # ── Monta os jobs para execução em background ─────────────────
            for dev in selected:
                is_scene = dev.entity_id.startswith("scene.")
                dev_type_resolved = getattr(dev, "device_type", None) or device_type
                if action in ("turn_off", "turn_on") and is_scene:
                    job = {
                        "entity_id": dev.entity_id,
                        "action": "activate_scene",
                        "room_id": resolved_room_id,
                        "device_type": dev_type_resolved,
                    }
                else:
                    job = {
                        "entity_id": dev.entity_id,
                        "action": action,
                        "room_id": resolved_room_id,
                        "device_type": dev_type_resolved,
                        "kwargs": {
                            k: v for k, v in {
                                "brightness": brightness_val,
                                "speed": cmd.get("speed"),
                                "color": color_val,
                                "color_temp": color_temp_val,
                            }.items() if v is not None
                        },
                    }
                job_key = (job["entity_id"], job["action"])
                if job_key not in seen_jobs:
                    seen_jobs.add(job_key)
                    jobs.append(job)

        if not any_valid_action:
            return {"direct_response": "Não entendi qual ação você quer executar. Pode repetir?"}

        if not jobs and not tv_delegations:
            return {
                "direct_response": "Não encontrei nenhum dispositivo correspondente nesse cômodo.",
                "status": "not_found",
            }

        def _run_tv_delegations(sync_ctx: dict) -> list[str]:
            from core.brain.skills.tv_skill import TVSkill
            tv_skill = TVSkill()
            warns = []
            for tv_cmd in tv_delegations:
                try:
                    tv_res = tv_skill.execute_tool(tv_cmd, sync_ctx)
                    if isinstance(tv_res, str) and not tv_res.lower().startswith("ok"):
                        warns.append(tv_res)
                except Exception as e:
                    logger.error(f"SmartHome: erro delegando TV para TVSkill: {e}")
                    warns.append("Não consegui acionar a TV.")
            return warns

        if not jobs:
            # Só há delegação de TV (ex: "abre o netflix" roteado via smart_home)
            if context.get("source") == "whatsapp":
                tv_warnings = _run_tv_delegations(context)
                if tv_warnings:
                    return {"direct_response": " ".join(tv_warnings), "status": "error"}
                return {"direct_response": "Ok.", "status": "success"}
            def _bg_only_tv(ctx_copy=dict(context)):
                from core.brain.memory.database import SessionLocal
                bg_db = SessionLocal()
                try:
                    ctx_copy["db"] = bg_db
                    _run_tv_delegations(ctx_copy)
                finally:
                    bg_db.close()
            threading.Thread(target=_bg_only_tv, daemon=True).start()
            return {"direct_response": "Ok."}

        logger.info(f"SmartHome: despachando {len(jobs)} job(s): "
                     f"{[j['entity_id'] for j in jobs]}")

        # No WhatsApp, executa HA primeiro e TV em seguida de forma síncrona para confirmar
        if context.get("source") == "whatsapp":
            ok_count, fail_count = _execute_ha_calls(jobs)
            tv_warnings = _run_tv_delegations(context) if tv_delegations else []
            if ok_count == 0 and fail_count > 0:
                return {
                    "direct_response": "Não consegui acionar o dispositivo no Home Assistant agora. Tente novamente em instantes.",
                    "status": "error",
                }
            if ok_count > 0 and fail_count > 0:
                return {
                    "direct_response": "Consegui acionar apenas parte dos dispositivos — alguns falharam no Home Assistant.",
                    "status": "partial",
                }
            if tv_warnings:
                return {"direct_response": "Ok, mas com aviso na TV: " + " ".join(tv_warnings), "status": "partial"}
            return {"direct_response": "Ok.", "status": "success"}

        # ── No satélite de voz, dispara HA e TV em background (não bloqueia o TTS!) ──
        threading.Thread(target=_execute_ha_calls, args=(jobs,), daemon=True).start()
        if tv_delegations:
            def _bg_tv_after_ha(ctx_copy=dict(context)):
                from core.brain.memory.database import SessionLocal
                bg_db = SessionLocal()
                try:
                    ctx_copy["db"] = bg_db
                    _run_tv_delegations(ctx_copy)
                finally:
                    bg_db.close()
            threading.Thread(target=_bg_tv_after_ha, daemon=True).start()

        return {"direct_response": "Ok."}


# ═══════════════════════════════════════════════════════════════════════════
# HELPERS DE TRADUÇÃO (usados por outros módulos)
# ═══════════════════════════════════════════════════════════════════════════

def _translate_action(action: str) -> str:
    mapping = {
        "turn_on": "Liguei",
        "turn_off": "Desliguei",
        "toggle": "Alternei",
        "set_brightness": "Ajustei o brilho de",
        "set_color": "Mudei a cor de",
        "set_color_temp": "Ajustei a temperatura de cor de",
        "set_speed": "Ajustei a velocidade de",
    }
    return mapping.get(action, action)


def _translate_device_type(dt: str) -> str:
    mapping = {
        "light": "luz",
        "fan": "ventilador",
        "switch": "tomada",
        "lock": "fechadura",
        "sensor": "sensor",
        "ventilation": "ventilação",
        "exhaust": "exaustão",
    }
    return mapping.get(dt, dt)
