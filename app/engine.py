"""
Motor das automações: recebe os eventos do webhook e decide o que enviar.

Fluxo completo de uma automação (cada etapa é opcional):

    comentário com palavra-chave
        -> resposta pública no comentário (variações sorteadas)
        -> 1ª mensagem no Direct (resposta privada, 1 por comentário, até 7 dias)
             abertura com botão  ->  pessoa toca no botão
             pedir para seguir   ->  conferimos se segue
             pedir e-mail        ->  validamos o e-mail
        -> mensagem final com o link (variações sorteadas)

Por que a mensagem de abertura existe: a Meta só deixa mandar UMA mensagem por
comentário. Quando a pessoa responde (toca no botão), abre-se uma janela de 24h
e podemos continuar a conversa normalmente.
"""
import json
import random
import re
import secrets
import unicodedata
from datetime import datetime

from . import db, instagram
from .config import settings

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PRIVATE_REPLY_WINDOW = 7 * 24 * 3600


# ---------- texto ----------------------------------------------------------

def normalize(text: str) -> str:
    """'  QUERÓ!! ' -> 'quero!!' : minúsculas, sem acentos, espaços únicos."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.lower().split())


def matches(auto: dict, text: str) -> bool:
    if auto["match_mode"] == "any":
        return True
    norm = normalize(text)
    clean = re.sub(r"[^\w\s]", " ", norm)
    clean = " ".join(clean.split())
    for kw in auto["keywords"]:
        k = normalize(kw)
        if not k:
            continue
        if auto["match_mode"] == "exact":
            if clean == k or norm == k:
                return True
        elif re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", norm):
            return True
    return False


def new_link_code() -> str:
    return secrets.token_urlsafe(6)


def render_final(auto: dict, username: str | None) -> str:
    variations = [v for v in auto["dm_variations"] if v.strip()] or ["Aqui está: [LINK]"]
    text = random.choice(variations)
    link = f"{settings.BASE_URL}/r/{auto['link_code']}" if auto["link_url"] else ""
    if "[LINK]" in text:
        text = text.replace("[LINK]", link)
    elif link:
        text = f"{text}\n\n{link}"
    return text.replace("{usuario}", f"@{username}" if username else "").strip()


def _quick(text: str, title: str, payload: str) -> dict:
    return {"text": text, "quick_replies": [
        {"content_type": "text", "title": title[:20], "payload": payload}]}


# ---------- fila -----------------------------------------------------------

def enqueue(kind: str, auto_id: int, target: str, payload: dict,
            comment_time: int | None = None) -> None:
    t = db.now()
    db.conn().execute(
        """INSERT INTO jobs(kind,automation_id,target,payload,next_attempt_at,created_at,comment_time)
           VALUES(?,?,?,?,?,?,?)""",
        (kind, auto_id, target, json.dumps(payload, ensure_ascii=False), t, t, comment_time),
    )


def _steps(auto: dict) -> list[str]:
    steps = []
    if auto["opening_enabled"]:
        steps.append("await_open")
    if auto["follow_gate"]:
        steps.append("await_follow")
    if auto["email_gate"]:
        steps.append("await_email")
    return steps


def _step_message(auto: dict, step: str, username: str | None) -> dict:
    """Mensagem que corresponde a uma etapa (ou a final, se step == 'final')."""
    if step == "await_open":
        return _quick(auto["opening_text"] or "Oi! Toque no botão para receber 👇",
                      auto["opening_button"] or "Quero!", f"OPEN:{auto['id']}")
    if step == "await_follow":
        return _quick(auto["follow_text"] or "Para liberar, siga o perfil e toque no botão 👇",
                      "Já estou seguindo", f"FOLLOWED:{auto['id']}")
    if step == "await_email":
        return {"text": auto["email_text"] or "Qual é o seu melhor e-mail?"}
    return {"text": render_final(auto, username)}


def _set_state(user_id: str, auto_id: int, step: str | None, tries: int = 0) -> None:
    c = db.conn()
    if step is None:
        c.execute("DELETE FROM flow_state WHERE ig_user_id=?", (user_id,))
    else:
        c.execute(
            """INSERT INTO flow_state(ig_user_id,automation_id,step,tries,updated_at) VALUES(?,?,?,?,?)
               ON CONFLICT(ig_user_id) DO UPDATE SET automation_id=excluded.automation_id,
               step=excluded.step, tries=excluded.tries, updated_at=excluded.updated_at""",
            (user_id, auto_id, step, tries, db.now()),
        )


def _in_cooldown(user_id: str, auto: dict) -> bool:
    row = db.conn().execute(
        "SELECT delivered_at FROM deliveries WHERE ig_user_id=? AND automation_id=?",
        (user_id, auto["id"]),
    ).fetchone()
    return bool(row and db.now() - row["delivered_at"] < auto["cooldown_hours"] * 3600)


def _mark_started(user_id: str, auto_id: int) -> None:
    db.conn().execute(
        """INSERT INTO deliveries(ig_user_id,automation_id,delivered_at) VALUES(?,?,?)
           ON CONFLICT(ig_user_id,automation_id) DO UPDATE SET delivered_at=excluded.delivered_at""",
        (user_id, auto_id, db.now()),
    )


def start_flow(auto: dict, user_id: str, username: str | None, *, comment_id: str | None,
               comment_time: int | None = None) -> None:
    """Primeira mensagem. Por comentário = resposta privada; por DM/Story = DM normal."""
    steps = _steps(auto)
    first = steps[0] if steps else "final"
    message = _step_message(auto, first, username)
    payload = {"message": message, "final": first == "final", "user_id": user_id}
    if comment_id:
        enqueue("private_reply", auto["id"], comment_id, payload, comment_time)
    else:
        enqueue("dm", auto["id"], user_id, payload)
    _set_state(user_id, auto["id"], None if first == "final" else first)
    _mark_started(user_id, auto["id"])


def advance(auto: dict, user_id: str, after_step: str, username: str | None = None) -> None:
    """Pessoa concluiu uma etapa: envia a próxima (pulando o que já estiver ok)."""
    steps = _steps(auto)
    idx = steps.index(after_step) + 1 if after_step in steps else len(steps)
    for step in steps[idx:] + ["final"]:
        if step == "await_follow" and _is_following(user_id) is True:
            continue  # já segue: pula a etapa
        enqueue("dm", auto["id"], user_id,
                {"message": _step_message(auto, step, username),
                 "final": step == "final", "user_id": user_id})
        _set_state(user_id, auto["id"], None if step == "final" else step)
        return


def _is_following(user_id: str) -> bool | None:
    """True/False, ou None se a API não respondeu (aí não travamos a pessoa)."""
    if settings.DRY_RUN:
        return True
    try:
        return bool(instagram.user_profile(user_id).get("is_user_follow_business"))
    except instagram.ApiError as e:
        db.log("warn", f"Não foi possível verificar se {user_id} segue: {e}")
        return None


# ---------- tratamento dos eventos ----------------------------------------

def _media_allowed(auto: dict, media_id: str | None) -> bool:
    scope = auto["media_scope"]
    if scope == "all":
        return True
    if not media_id:
        return False
    if auto["media_id"]:
        return auto["media_id"] == media_id
    if scope == "next":
        # vincula à primeira publicação criada DEPOIS da automação
        try:
            ts = instagram.media_timestamp(media_id) if not settings.DRY_RUN else None
        except instagram.ApiError:
            return False
        created = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z").timestamp() if ts else db.now()
        if created >= auto["created_at"]:
            db.conn().execute("UPDATE automations SET media_id=? WHERE id=?", (media_id, auto["id"]))
            db.log("info", f"Automação '{auto['name']}' vinculada à nova publicação {media_id}")
            return True
    return False


def handle_comment(value: dict, event_time: int | None = None) -> None:
    sender = value.get("from") or {}
    user_id, username = sender.get("id"), sender.get("username")
    text, comment_id = value.get("text", ""), value.get("id")
    media_id = (value.get("media") or {}).get("id")
    if not user_id or not comment_id:
        return
    if user_id == instagram.own_user_id() or (username and username == db.kv_get("ig_username")):
        return  # ignora comentários da própria conta (inclusive as respostas públicas do robô)
    comment_time = event_time or db.now()
    if db.now() - comment_time > PRIVATE_REPLY_WINDOW:
        return

    for auto in db.list_automations("comment", only_active=True):
        if not _media_allowed(auto, media_id) or not matches(auto, text):
            continue
        db.upsert_contact(user_id, username, auto["id"])
        if _in_cooldown(user_id, auto):
            db.log("info", f"@{username or user_id} já recebeu '{auto['name']}' recentemente — ignorado")
            return
        replies = [r for r in auto["public_replies"] if r.strip()]
        if replies:
            enqueue("public_reply", auto["id"], comment_id,
                    {"text": random.choice(replies).replace("{usuario}", f"@{username}" if username else "")})
        start_flow(auto, user_id, username, comment_id=comment_id, comment_time=comment_time)
        db.log("info", f"Comentário de @{username or user_id} acionou '{auto['name']}'")
        return  # só a primeira automação que combinar


def handle_message(item: dict) -> None:
    sender_id = (item.get("sender") or {}).get("id")
    msg = item.get("message") or {}
    if not sender_id or sender_id == instagram.own_user_id() or msg.get("is_echo"):
        return
    text = msg.get("text", "")
    payload = (msg.get("quick_reply") or {}).get("payload") or (item.get("postback") or {}).get("payload")

    # 1) pessoa no meio de um fluxo
    state = db.conn().execute("SELECT * FROM flow_state WHERE ig_user_id=?", (sender_id,)).fetchone()
    if state:
        auto = db.get_automation(state["automation_id"])
        if auto and auto["active"]:
            _continue_flow(auto, dict(state), text, payload)
            return
        _set_state(sender_id, 0, None)

    # 2) resposta ou reação a um Story
    if msg.get("reply_to", {}).get("story") or item.get("reaction"):
        for auto in db.list_automations("story", only_active=True):
            if matches(auto, text):
                db.upsert_contact(sender_id, None, auto["id"])
                if not _in_cooldown(sender_id, auto):
                    start_flow(auto, sender_id, None, comment_id=None)
                    db.log("info", f"Resposta ao Story acionou '{auto['name']}'")
                return
        return

    # 3) palavra-chave enviada no Direct
    if text:
        for auto in db.list_automations("dm", only_active=True):
            if matches(auto, text):
                db.upsert_contact(sender_id, None, auto["id"])
                if not _in_cooldown(sender_id, auto):
                    start_flow(auto, sender_id, None, comment_id=None)
                    db.log("info", f"Mensagem no Direct acionou '{auto['name']}'")
                return


def _continue_flow(auto: dict, state: dict, text: str, payload: str | None) -> None:
    user_id, step = state["ig_user_id"], state["step"]
    if step == "await_open":
        advance(auto, user_id, "await_open")
    elif step == "await_follow":
        following = _is_following(user_id)
        if following is False:
            if state["tries"] >= 2:
                _set_state(user_id, auto["id"], None)
                db.log("info", f"{user_id} não seguiu após 3 tentativas — fluxo encerrado")
                return
            enqueue("dm", auto["id"], user_id, {"message": _quick(
                "Ainda não apareceu aqui que você segue o perfil 🙂 Siga e toque no botão de novo.",
                "Já estou seguindo", f"FOLLOWED:{auto['id']}"), "final": False, "user_id": user_id})
            _set_state(user_id, auto["id"], step, state["tries"] + 1)
        else:
            advance(auto, user_id, "await_follow")
    elif step == "await_email":
        found = EMAIL_RE.search(text or "")
        if found:
            db.conn().execute("UPDATE contacts SET email=? WHERE ig_user_id=?",
                              (found.group(0).lower(), user_id))
            advance(auto, user_id, "await_email")
        elif state["tries"] >= 2:
            _set_state(user_id, auto["id"], None)
        else:
            enqueue("dm", auto["id"], user_id, {"message": {
                "text": "Hmm, não reconheci um e-mail. Pode enviar de novo? Ex.: nome@email.com"},
                "final": False, "user_id": user_id})
            _set_state(user_id, auto["id"], step, state["tries"] + 1)


# ---------- entrada: webhook -> inbox -------------------------------------

def store_webhook(body: dict) -> int:
    """Guarda os eventos na caixa de entrada. Retorna quantos eram novos."""
    if body.get("object") != "instagram":
        return 0
    c, stored = db.conn(), 0
    for entry in body.get("entry", []):
        etime = int(entry.get("time", db.now()))
        etime = etime // 1000 if etime > 10**11 else etime  # às vezes vem em milissegundos
        for change in entry.get("changes", []):
            if change.get("field") == "comments":
                v = change.get("value", {})
                key = f"c:{v.get('id')}"
                stored += _insert(c, key, "comment", {"value": v, "time": etime})
        for item in entry.get("messaging", []):
            mid = (item.get("message") or {}).get("mid") or (item.get("postback") or {}).get("mid")
            key = f"m:{mid}" if mid else f"m:{item.get('timestamp')}:{(item.get('sender') or {}).get('id')}"
            stored += _insert(c, key, "message", {"item": item})
    return stored


def _insert(c, key: str, kind: str, payload: dict) -> int:
    cur = c.execute(
        "INSERT OR IGNORE INTO inbox(event_key,kind,payload,created_at) VALUES(?,?,?,?)",
        (key, kind, json.dumps(payload, ensure_ascii=False), db.now()),
    )
    return cur.rowcount


def process_inbox(limit: int = 50) -> int:
    c = db.conn()
    rows = c.execute("SELECT * FROM inbox WHERE processed=0 ORDER BY id LIMIT ?", (limit,)).fetchall()
    for row in rows:
        # "Reserva" o evento: só quem conseguir marcar processed=1 primeiro o processa.
        # Isso evita que duas threads/processos tratem o mesmo comentário (envio duplicado).
        if c.execute("UPDATE inbox SET processed=1 WHERE id=? AND processed=0", (row["id"],)).rowcount != 1:
            continue
        data = json.loads(row["payload"])
        try:
            if row["kind"] == "comment":
                handle_comment(data["value"], data.get("time"))
            else:
                handle_message(data["item"])
        except Exception as e:  # um evento ruim não pode travar a fila
            db.log("error", f"Erro ao processar evento {row['event_key']}: {e!r}")
    c.execute("DELETE FROM inbox WHERE processed=1 AND created_at < ?", (db.now() - 30 * 86400,))
    return len(rows)


def rewind(auto: dict) -> int:
    """Busca comentários antigos (últimos 7 dias) da publicação e processa como novos."""
    if not auto["media_id"]:
        raise ValueError("A automação precisa estar ligada a uma publicação específica.")
    count = 0
    for cm in instagram.list_comments(auto["media_id"]):
        ts = datetime.strptime(cm["timestamp"], "%Y-%m-%dT%H:%M:%S%z").timestamp()
        if db.now() - ts > PRIVATE_REPLY_WINDOW:
            continue
        frm = cm.get("from") or {"id": None, "username": cm.get("username")}
        value = {"id": cm["id"], "text": cm.get("text", ""), "from": frm,
                 "media": {"id": auto["media_id"]}}
        count += _insert(db.conn(), f"c:{cm['id']}", "comment", {"value": value, "time": int(ts)})
    return count