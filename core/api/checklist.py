"""
Checklist interativa mobile-first (Android/Samsung e iOS/Apple Safari)
para listas de compras e tarefas do Alfredo Core.

Endpoints:
  GET  /lista/{token}              -> Página HTML interativa com checkboxes
  GET  /api/checklist/{token}      -> Retorna itens atuais da lista em JSON
  POST /api/checklist/{token}/sync -> Remove itens marcados do banco (sincroniza)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import os
import time
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.brain.memory import models
from core.brain.memory.database import get_db

logger = logging.getLogger("alfredo.api.checklist")

router = APIRouter(tags=["checklist"])

_TOKEN_TTL_SECONDS = 7 * 24 * 3600  # 7 dias


def _get_signing_secret() -> bytes:
    """Chave HMAC determinística (sobrevive a restarts do servidor)."""
    raw = (
        os.getenv("ALFREDO_CHECKLIST_SECRET")
        or os.getenv("ALFREDO_WA_APIKEY")
        or os.getenv("HOME_ASSISTANT_TOKEN")
        or "alfredo-core-checklist-default-secret"
    )
    return hashlib.sha256(f"alfredo-checklist:{raw}".encode("utf-8")).digest()


def create_checklist_token(list_type: str, ttl_seconds: int = _TOKEN_TTL_SECONDS) -> str:
    """Gera token URL-safe assinado com HMAC-SHA256 para uma lista."""
    exp = int(time.time()) + ttl_seconds
    payload = json.dumps({"lt": list_type, "exp": exp}, separators=(",", ":")).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(_get_signing_secret(), b64_payload.encode("ascii"), hashlib.sha256).digest()[:12]
    b64_sig = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{b64_payload}.{b64_sig}"


def verify_checklist_token(token: str) -> str:
    """Valida assinatura e expiração do token e retorna o list_type."""
    try:
        b64_payload, b64_sig = token.split(".", 1)
    except ValueError:
        raise HTTPException(status_code=404, detail="Link de lista inválido.")

    expected_sig = hmac.new(_get_signing_secret(), b64_payload.encode("ascii"), hashlib.sha256).digest()[:12]
    expected_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
    if not hmac.compare_digest(b64_sig, expected_b64):
        raise HTTPException(status_code=403, detail="Link de lista inválido ou expirado.")

    padded = b64_payload + "=" * (-len(b64_payload) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Token malformado.")

    if int(data.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=410, detail="Este link da lista expirou. Peça um novo ao Alfredo.")

    list_type = (data.get("lt") or "").strip()
    if not list_type:
        raise HTTPException(status_code=400, detail="Lista inválida.")
    return list_type


def build_checklist_url(list_type: str) -> str:
    """Monta a URL pública completa da checklist interativa."""
    base_url = os.getenv("ALFREDO_PUBLIC_URL", "https://alfredoos.henriquedejesus.dev").rstrip("/")
    token = create_checklist_token(list_type)
    return f"{base_url}/lista/{token}"


def format_list_title(list_type: str) -> tuple[str, str]:
    """Retorna (icone, titulo_legivel) para um list_type."""
    if list_type == "tarefas":
        return "📝", "Lista de Tarefas"
    if list_type == "compras":
        return "🛒", "Lista de Compras"
    if list_type.startswith("compras_"):
        sub = list_type[len("compras_"):].replace("_", " ").strip().title()
        return "🛒", f"Lista de Compras — {sub}"
    return "📋", f"Lista — {list_type.replace('_', ' ').title()}"


class ChecklistSyncRequest(BaseModel):
    checked_ids: List[int] = []


@router.get("/api/checklist/{token}")
def get_checklist_data(token: str, db: Session = Depends(get_db)):
    list_type = verify_checklist_token(token)
    items = (
        db.query(models.ListItem)
        .filter(models.ListItem.list_type == list_type)
        .order_by(models.ListItem.id.asc())
        .all()
    )
    icon, title = format_list_title(list_type)
    return {
        "list_type": list_type,
        "icon": icon,
        "title": title,
        "items": [{"id": i.id, "content": i.content} for i in items],
    }


@router.post("/api/checklist/{token}/sync")
def sync_checklist(token: str, req: ChecklistSyncRequest, db: Session = Depends(get_db)):
    list_type = verify_checklist_token(token)
    removed = 0
    if req.checked_ids:
        to_delete = (
            db.query(models.ListItem)
            .filter(
                models.ListItem.list_type == list_type,
                models.ListItem.id.in_(req.checked_ids),
            )
            .all()
        )
        for item in to_delete:
            db.delete(item)
            removed += 1
        db.commit()
        logger.info(f"[Checklist] Lista '{list_type}': {removed} item(ns) removidos via checklist web.")

    remaining = (
        db.query(models.ListItem)
        .filter(models.ListItem.list_type == list_type)
        .order_by(models.ListItem.id.asc())
        .all()
    )
    return {
        "status": "ok",
        "removed_count": removed,
        "remaining": [{"id": i.id, "content": i.content} for i in remaining],
    }


@router.get("/lista/{token}", response_class=HTMLResponse)
def render_checklist_page(token: str, db: Session = Depends(get_db)):
    """Página standalone mobile-first compatível com Samsung/Android e Apple/iOS."""
    list_type = verify_checklist_token(token)
    items = (
        db.query(models.ListItem)
        .filter(models.ListItem.list_type == list_type)
        .order_by(models.ListItem.id.asc())
        .all()
    )
    icon, title = format_list_title(list_type)
    safe_title = html.escape(title)
    initial_json = json.dumps(
        [{"id": i.id, "content": i.content} for i in items], ensure_ascii=False
    ).replace("</", "<\\/")
    safe_token = html.escape(token, quote=True)

    page = f"""<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <meta name="theme-color" content="#121826" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <title>{safe_title} — Alfredo</title>
  <style>
    :root {{
      --bg: #0f1522;
      --card: #182133;
      --card-checked: #132821;
      --border: rgba(255,255,255,0.09);
      --border-checked: rgba(52,211,153,0.45);
      --text: #f3f6fc;
      --muted: #94a3b8;
      --accent: #34d399;
      --accent-dark: #059669;
      --btn-disabled: #263146;
    }}
    * {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent; }}
    html, body {{
      margin: 0; padding: 0; background: var(--bg); color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", Roboto, sans-serif;
      min-height: 100dvh;
    }}
    .wrap {{
      max-width: 560px; margin: 0 auto;
      padding: calc(env(safe-area-inset-top, 16px) + 16px) 16px calc(env(safe-area-inset-bottom, 16px) + 110px);
    }}
    header {{
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      margin-bottom: 16px;
    }}
    .title-group h1 {{
      margin: 0; font-size: 21px; font-weight: 700; letter-spacing: -0.02em;
    }}
    .subtitle {{
      margin-top: 4px; font-size: 13px; color: var(--muted);
    }}
    .refresh-btn {{
      background: rgba(255,255,255,0.06); color: var(--text); border: 1px solid var(--border);
      border-radius: 12px; padding: 10px 12px; font-size: 13px; font-weight: 600;
      cursor: pointer; touch-action: manipulation;
    }}
    .refresh-btn:active {{ transform: scale(0.96); }}
    .toast {{
      display: none; margin-bottom: 14px; padding: 12px 14px; border-radius: 14px;
      background: rgba(52,211,153,0.14); border: 1px solid var(--border-checked);
      color: #a7f3d0; font-size: 14px; font-weight: 500;
    }}
    .toast.error {{
      background: rgba(244,63,94,0.14); border-color: rgba(244,63,94,0.45); color: #fecdd3;
    }}
    .list {{
      display: flex; flex-direction: column; gap: 10px;
    }}
    .item {{
      display: flex; align-items: center; gap: 14px;
      background: var(--card); border: 1px solid var(--border);
      border-radius: 16px; padding: 16px; cursor: pointer;
      user-select: none; -webkit-user-select: none; touch-action: manipulation;
      transition: background 0.15s ease, border-color 0.15s ease, transform 0.08s ease;
    }}
    .item:active {{ transform: scale(0.985); }}
    .item.checked {{
      background: var(--card-checked); border-color: var(--border-checked);
    }}
    .check-box {{
      width: 26px; height: 26px; min-width: 26px; border-radius: 8px;
      border: 2px solid #64748b; display: flex; align-items: center; justify-content: center;
      transition: all 0.15s ease; background: transparent;
    }}
    .item.checked .check-box {{
      background: var(--accent); border-color: var(--accent); color: #052e1e;
    }}
    .check-box svg {{
      width: 16px; height: 16px; opacity: 0; transform: scale(0.6); transition: all 0.15s ease;
    }}
    .item.checked .check-box svg {{ opacity: 1; transform: scale(1); }}
    .item-label {{
      font-size: 16px; line-height: 1.35; font-weight: 500; word-break: break-word;
    }}
    .item.checked .item-label {{
      text-decoration: line-through; color: #86efac; opacity: 0.8;
    }}
    .empty {{
      text-align: center; padding: 48px 20px; border-radius: 18px;
      background: var(--card); border: 1px solid var(--border); color: var(--muted);
    }}
    .empty .big {{ font-size: 36px; margin-bottom: 10px; }}
    .footer {{
      position: fixed; left: 0; right: 0; bottom: 0;
      padding: 12px 16px calc(env(safe-area-inset-bottom, 12px) + 12px);
      background: linear-gradient(180deg, rgba(15,21,34,0) 0%, rgba(15,21,34,0.95) 28%, #0f1522 100%);
    }}
    .footer-inner {{ max-width: 560px; margin: 0 auto; }}
    .submit-btn {{
      width: 100%; border: 0; border-radius: 16px; padding: 16px 20px;
      font-size: 16px; font-weight: 700; cursor: pointer; touch-action: manipulation;
      background: linear-gradient(135deg, var(--accent), var(--accent-dark));
      color: #032217; box-shadow: 0 8px 24px rgba(16,185,129,0.28);
      transition: opacity 0.15s ease, transform 0.08s ease;
    }}
    .submit-btn:active {{ transform: scale(0.98); }}
    .submit-btn:disabled {{
      background: var(--btn-disabled); color: #64748b; box-shadow: none; cursor: not-allowed;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="title-group">
        <h1>{icon} {safe_title}</h1>
        <div id="counter" class="subtitle">Carregando...</div>
      </div>
      <button id="refreshBtn" class="refresh-btn" type="button">↻ Atualizar</button>
    </header>
    <div id="toast" class="toast"></div>
    <div id="list" class="list"></div>
  </div>
  <div class="footer">
    <div class="footer-inner">
      <button id="submitBtn" class="submit-btn" type="button" disabled>
        Marque os itens comprados
      </button>
    </div>
  </div>
  <script>
    const TOKEN = "{safe_token}";
    let items = {initial_json};
    let checked = new Set();

    const listEl = document.getElementById("list");
    const counterEl = document.getElementById("counter");
    const submitBtn = document.getElementById("submitBtn");
    const toastEl = document.getElementById("toast");
    const refreshBtn = document.getElementById("refreshBtn");

    function showToast(msg, isError = false) {{
      toastEl.textContent = msg;
      toastEl.className = "toast" + (isError ? " error" : "");
      toastEl.style.display = "block";
      clearTimeout(window._toastTimer);
      window._toastTimer = setTimeout(() => {{ toastEl.style.display = "none"; }}, 5000);
    }}

    function render() {{
      listEl.innerHTML = "";
      if (!items.length) {{
        counterEl.textContent = "Nenhum item pendente";
        listEl.innerHTML = '<div class="empty"><div class="big">🎉</div><div>Todos os itens foram concluídos!</div></div>';
        submitBtn.disabled = true;
        submitBtn.textContent = "Lista concluída";
        return;
      }}
      counterEl.textContent = `${{checked.size}} de ${{items.length}} marcado${{checked.size === 1 ? "" : "s"}}`;
      for (const item of items) {{
        const isChecked = checked.has(item.id);
        const row = document.createElement("div");
        row.className = "item" + (isChecked ? " checked" : "");
        row.setAttribute("role", "checkbox");
        row.setAttribute("aria-checked", String(isChecked));
        row.innerHTML = `
          <div class="check-box">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="20 6 9 17 4 12"></polyline>
            </svg>
          </div>
          <div class="item-label"></div>
        `;
        row.querySelector(".item-label").textContent = item.content;
        row.addEventListener("click", () => {{
          if (checked.has(item.id)) checked.delete(item.id);
          else checked.add(item.id);
          render();
        }});
        listEl.appendChild(row);
      }}
      if (checked.size > 0) {{
        submitBtn.disabled = false;
        submitBtn.textContent = `Enviar e remover ${{checked.size}} ${{checked.size === 1 ? "item" : "itens"}}`;
      }} else {{
        submitBtn.disabled = true;
        submitBtn.textContent = "Marque os itens para atualizar";
      }}
    }}

    submitBtn.addEventListener("click", async () => {{
      if (!checked.size) return;
      submitBtn.disabled = true;
      submitBtn.textContent = "Sincronizando...";
      try {{
        const res = await fetch(`/api/checklist/${{encodeURIComponent(TOKEN)}}/sync`, {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{ checked_ids: Array.from(checked) }})
        }});
        if (!res.ok) throw new Error("Falha ao sincronizar");
        const data = await res.json();
        items = data.remaining || [];
        checked.clear();
        render();
        showToast(`✅ ${{data.removed_count}} ${{data.removed_count === 1 ? "item removido" : "itens removidos"}}! Lista sincronizada.`);
      }} catch (err) {{
        showToast("Não foi possível sincronizar agora. Tente novamente.", true);
        render();
      }}
    }});

    refreshBtn.addEventListener("click", async () => {{
      refreshBtn.textContent = "Atualizando...";
      try {{
        const res = await fetch(`/api/checklist/${{encodeURIComponent(TOKEN)}}`);
        if (!res.ok) throw new Error("Falha");
        const data = await res.json();
        items = data.items || [];
        const validIds = new Set(items.map(i => i.id));
        checked = new Set(Array.from(checked).filter(id => validIds.has(id)));
        render();
        showToast("🔄 Lista atualizada.");
      }} catch (err) {{
        showToast("Erro ao atualizar lista.", true);
      }} finally {{
        refreshBtn.textContent = "↻ Atualizar";
      }}
    }});

    render();
  </script>
</body>
</html>"""
    return HTMLResponse(content=page)
