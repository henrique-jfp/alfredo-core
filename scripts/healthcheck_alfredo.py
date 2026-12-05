#!/home/pvserver/alfredo-core/.venv/bin/python3
"""
Healthcheck do Alfredo OS com alertas proativos via WhatsApp (Evolution API).
- Verifica serviços críticos (API, Satélite, Microfone PS3 Eye, Home Assistant, Central Tuya, Edge-TTS, Disco).
- Evita spam: só envia alerta quando um item muda de OK -> FALHA ou FALHA -> RECUPERADO
  (ou 1 lembrete a cada 24h se continuar fora).
"""
import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

BASE_DIR = Path("/home/pvserver/alfredo-core")
ENV_FILE = BASE_DIR / ".env"
STATE_FILE = BASE_DIR / "data" / "healthcheck_state.json"
REMINDER_INTERVAL_SEC = 24 * 3600  # 24h entre lembretes de falha contínua
FAILURE_THRESHOLD = 2  # Exige 2 falhas consecutivas antes de alertar (evita falsos positivos)
DEFAULT_LOGS_GROUP_NAME = "Logs do pvserver"


def load_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def check_alfredo_api() -> tuple[bool, str]:
    try:
        r = subprocess.run(["systemctl", "is-active", "alfredo-api.service"], capture_output=True, text=True, timeout=5)
        if r.stdout.strip() != "active":
            return False, f"systemd={r.stdout.strip() or 'inactive'}"
        with urllib.request.urlopen("http://127.0.0.1:10001/api/dashboard/satellites/online", timeout=5) as resp:
            if resp.status == 200:
                return True, "OK"
            return False, f"HTTP {resp.status}"
    except Exception as e:
        return False, str(e)


def check_alfredo_satellite() -> tuple[bool, str]:
    try:
        r = subprocess.run(["systemctl", "is-active", "alfredo-satellite.service"], capture_output=True, text=True, timeout=5)
        if r.stdout.strip() != "active":
            return False, f"systemd={r.stdout.strip() or 'inactive'}"
        with urllib.request.urlopen("http://127.0.0.1:10001/api/dashboard/satellites/online", timeout=5) as resp:
            sats = json.loads(resp.read().decode())
        ids = [s.get("device_id") for s in sats]
        if "server-satellite-sala" in ids:
            return True, "conectado"
        return False, f"satélite da sala offline (online: {ids})"
    except Exception as e:
        return False, str(e)


def check_ps3_eye_mic() -> tuple[bool, str]:
    try:
        r = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=5)
        out = r.stdout
        if "USB Camera" in out or "CameraB409241" in out:
            return True, "PS3 Eye detectada"
        return False, "PS3 Eye desconectada do USB (caiu no mic interno)"
    except Exception as e:
        return False, str(e)


def check_home_assistant(env: dict[str, str]) -> tuple[bool, str]:
    url = env.get("HOME_ASSISTANT_URL", "http://127.0.0.1:8123").rstrip("/")
    token = env.get("HOME_ASSISTANT_TOKEN", "")
    try:
        req = urllib.request.Request(f"{url}/api/", headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            if resp.status == 200:
                return True, "OK"
            return False, f"HTTP {resp.status}"
    except Exception as e:
        return False, str(e)


def check_tuya_central(env: dict[str, str]) -> tuple[bool, str]:
    """Verifica a integração Tuya diretamente pela API do Home Assistant (sem conflitar tokens)."""
    url = env.get("HOME_ASSISTANT_URL", "http://127.0.0.1:8123").rstrip("/")
    token = env.get("HOME_ASSISTANT_TOKEN", "")
    try:
        req = urllib.request.Request(f"{url}/api/states", headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            states = json.loads(resp.read().decode())
        tuya_scenes = [s for s in states if s["entity_id"] in ("scene.luz_sala", "scene.luz_casal", "scene.luz_quarto_laura")]
        if not tuya_scenes:
            return False, "cenas Tuya ausentes no Home Assistant"
        unavail = [s["entity_id"] for s in tuya_scenes if s.get("state") == "unavailable"]
        if unavail:
            return False, f"entidades Tuya indisponíveis: {', '.join(unavail)}"
        return True, f"{len(tuya_scenes)} cenas principais carregadas no HA"
    except Exception as e:
        return False, str(e)


def check_edge_tts() -> tuple[bool, str]:
    async def _run() -> int:
        import edge_tts
        comm = edge_tts.Communicate("ok", "pt-BR-FranciscaNeural")
        total = 0
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                total += len(chunk["data"])
        return total

    try:
        size = asyncio.run(asyncio.wait_for(_run(), timeout=12))
        if size > 0:
            return True, "OK"
        return False, "retornou 0 bytes"
    except Exception as e:
        return False, str(e)[:120]


def check_disk_space() -> tuple[bool, str]:
    usage = shutil.disk_usage("/")
    pct = (usage.used / usage.total) * 100
    free_gb = usage.free / (1024 ** 3)
    if pct >= 90:
        return False, f"disco em {pct:.1f}% ({free_gb:.1f} GB livres)"
    return True, f"{pct:.1f}% usado ({free_gb:.1f} GB livres)"


def _get_admin_phones(env: dict[str, str]) -> list[str]:
    """Busca telefones dos moradores ativos marcados como is_admin no SQLite."""
    import sqlite3
    phones: list[str] = []
    db_path = BASE_DIR / "alfredo_memory.db"
    if db_path.exists():
        try:
            conn = sqlite3.connect(str(db_path), timeout=5)
            rows = conn.execute(
                "SELECT phone FROM residents WHERE is_active = 1 AND is_admin = 1"
            ).fetchall()
            conn.close()
            phones = [r[0] for r in rows if r[0]]
        except Exception as e:
            print(f"Aviso: erro lendo tabela residents: {e}", file=sys.stderr)
    if not phones and env.get("HEALTHCHECK_WA_NUMBER"):
        phones = [env["HEALTHCHECK_WA_NUMBER"]]
    return phones


def _resolve_logs_group_jid(
    env: dict[str, str],
    wa_url: str,
    api_key: str,
    instance: str,
    cached_jid: str | None = None,
) -> str | None:
    """Resolve o JID (@g.us) do grupo de logs (via env explícito, cache ou busca pelo nome na Evolution API)."""
    explicit = (env.get("ALFREDO_WA_LOGS_GROUP_JID") or env.get("HEALTHCHECK_WA_GROUP_JID") or "").strip()
    if explicit:
        return explicit if "@" in explicit else f"{explicit}@g.us"

    if cached_jid and "@g.us" in cached_jid:
        return cached_jid

    group_name = (
        env.get("ALFREDO_WA_LOGS_GROUP_NAME")
        or env.get("HEALTHCHECK_WA_LOGS_GROUP")
        or DEFAULT_LOGS_GROUP_NAME
    ).strip().lower()
    if not group_name:
        return None

    try:
        req = urllib.request.Request(
            f"{wa_url}/group/fetchAllGroups/{instance}?getParticipants=false",
            headers={"apikey": api_key},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            groups = json.loads(resp.read().decode())
        if isinstance(groups, list):
            for g in groups:
                subj = (g.get("subject") or "").strip().lower()
                if subj == group_name and g.get("id"):
                    return g["id"]
            # Fallback parcial se o nome tiver emoji/espaço extra
            for g in groups:
                subj = (g.get("subject") or "").strip().lower()
                if group_name in subj and g.get("id"):
                    return g["id"]
    except Exception as e:
        print(f"Aviso: não foi possível consultar grupos na Evolution API: {e}", file=sys.stderr)
    return None


def send_whatsapp(env: dict[str, str], text: str, state: dict | None = None) -> bool:
    """Envia alerta EXCLUSIVAMENTE pela instância alfredo_core.
    Prioriza o grupo de logs ('Logs do pvserver'); só cai para admins privados se o grupo não existir.
    """
    wa_url = (env.get("ALFREDO_WA_URL") or env.get("HEALTHCHECK_WA_URL") or "http://127.0.0.1:8085").rstrip("/")
    api_key = env.get("ALFREDO_WA_APIKEY") or env.get("HEALTHCHECK_WA_APIKEY") or ""
    instance = (env.get("ALFREDO_WA_INSTANCE") or "alfredo_core").strip()
    if not api_key:
        print("ERRO: ALFREDO_WA_APIKEY não configurada", file=sys.stderr)
        return False

    # Confirma que a instância exclusiva está aberta (NUNCA usa instâncias de outros projetos)
    try:
        req = urllib.request.Request(f"{wa_url}/instance/fetchInstances", headers={"apikey": api_key})
        with urllib.request.urlopen(req, timeout=8) as resp:
            instances = json.loads(resp.read().decode())
        inst_obj = next((i for i in instances if i.get("name") == instance), None)
        if not inst_obj or inst_obj.get("connectionStatus") != "open":
            st = inst_obj.get("connectionStatus") if inst_obj else "not_created"
            print(f"AVISO: Instância exclusiva '{instance}' não está conectada (status={st}). Conecte via QR Code na aba Moradores.", file=sys.stderr)
            return False
    except Exception as e:
        print(f"ERRO consultando Evolution API: {e}", file=sys.stderr)
        return False

    cached_jid = state.get("_logs_group_jid") if isinstance(state, dict) else None
    group_jid = _resolve_logs_group_jid(env, wa_url, api_key, instance, cached_jid)
    if group_jid:
        if isinstance(state, dict):
            state["_logs_group_jid"] = group_jid
        targets = [group_jid]
    else:
        targets = _get_admin_phones(env)
        if not targets:
            print("ERRO: Grupo de logs não encontrado e nenhum morador admin configurado", file=sys.stderr)
            return False

    ok_any = False
    for target in targets:
        try:
            payload = json.dumps({"number": target, "text": text}).encode("utf-8")
            req = urllib.request.Request(
                f"{wa_url}/message/sendText/{instance}",
                data=payload,
                headers={"apikey": api_key, "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if 200 <= resp.status < 300:
                    ok_any = True
        except Exception as e:
            print(f"ERRO enviando WhatsApp para {target}: {e}", file=sys.stderr)
    return ok_any


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true", help="Envia relatório de teste no WhatsApp agora")
    parser.add_argument("--dry-run", action="store_true", help="Apenas imprime o status sem enviar WhatsApp")
    args = parser.parse_args()

    env = load_env(ENV_FILE)
    checks = {
        "Alfredo API": check_alfredo_api(),
        "Satélite da Sala": check_alfredo_satellite(),
        "Microfone PS3 Eye": check_ps3_eye_mic(),
        "Home Assistant": check_home_assistant(env),
        "Central Tuya (IR/RF)": check_tuya_central(env),
        "Edge-TTS (Voz)": check_edge_tts(),
        "Disco do Servidor": check_disk_space(),
    }

    now = time.time()
    ts_str = datetime.now().strftime("%d/%m %H:%M")

    for name, (ok, detail) in checks.items():
        icon = "✅" if ok else "❌"
        print(f"{icon} {name}: {detail}")

    if args.dry_run:
        return 0

    prev = load_state()
    if args.test:
        lines = [f"🎩 *Alfredo Healthcheck (Teste)* — {ts_str}\n"]
        for name, (ok, detail) in checks.items():
            lines.append(f"{'✅' if ok else '❌'} *{name}:* {detail}")
        sent = send_whatsapp(env, "\n".join(lines), state=prev)
        save_state(prev)
        print("WhatsApp test sent:", sent)
        return 0 if sent else 1

    new_failures = []
    reminders = []
    recovered = []
    next_state = {}
    if "_logs_group_jid" in prev:
        next_state["_logs_group_jid"] = prev["_logs_group_jid"]

    for name, (ok, detail) in checks.items():
        old = prev.get(name, {"ok": True, "last_alert": 0, "fail_streak": 0, "alerted": False})
        if not ok:
            streak = int(old.get("fail_streak", 0)) + 1
            was_alerted = bool(old.get("alerted", not old.get("ok", True)))
            if not was_alerted and streak >= FAILURE_THRESHOLD:
                new_failures.append((name, detail))
                next_state[name] = {"ok": False, "detail": detail, "last_alert": now, "fail_streak": streak, "alerted": True}
            elif was_alerted and now - old.get("last_alert", 0) >= REMINDER_INTERVAL_SEC:
                reminders.append((name, detail))
                next_state[name] = {"ok": False, "detail": detail, "last_alert": now, "fail_streak": streak, "alerted": True}
            else:
                next_state[name] = {
                    "ok": False,
                    "detail": detail,
                    "last_alert": old.get("last_alert", 0),
                    "fail_streak": streak,
                    "alerted": was_alerted,
                }
        else:
            was_alerted = bool(old.get("alerted", not old.get("ok", True)))
            if was_alerted:
                recovered.append((name, detail))
            next_state[name] = {"ok": True, "detail": detail, "last_alert": 0, "fail_streak": 0, "alerted": False}

    if new_failures or reminders or recovered:
        parts = [f"🎩 *Alfredo OS — Alerta do Servidor* ({ts_str})"]
        if new_failures:
            parts.append("\n🚨 *Falhas detectadas:*")
            for name, detail in new_failures:
                parts.append(f"• ❌ *{name}:* {detail}")
        if reminders:
            parts.append("\n⏳ *Ainda com falha (24h+):*")
            for name, detail in reminders:
                parts.append(f"• ⚠️ *{name}:* {detail}")
        if recovered:
            parts.append("\n🎉 *Recuperados:*")
            for name, detail in recovered:
                parts.append(f"• ✅ *{name}:* {detail}")
        send_whatsapp(env, "\n".join(parts), state=next_state)

    save_state(next_state)

    return 0


if __name__ == "__main__":
    sys.exit(main())
