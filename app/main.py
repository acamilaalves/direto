"""
Servidor web: painel (protegido por login) + webhook da Meta + links rastreados.
Rodar:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
import csv
import io
import json
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import (HTMLResponse, PlainTextResponse, RedirectResponse,
                               Response, StreamingResponse)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import db, engine, instagram
from .config import BASE_DIR, settings
from .security import csrf_token, csrf_valid, login_throttle, valid_meta_signature, verify_password
from .worker import Worker, paused_until, sent_last_hour

MAX_WEBHOOK_BYTES = 1_000_000

problems = settings.problems()
if problems:
    raise SystemExit("Configuração incompleta no .env:\n  - " + "\n  - ".join(problems))


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    worker = Worker()
    if settings.WORKER_ENABLED:
        worker.start()
    db.log("info", "Direto iniciado" + (" em MODO TESTE (DRY_RUN)" if settings.DRY_RUN else ""))
    yield
    worker.stop()


# docs_url=None: não expomos a documentação automática da API publicamente
app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=settings.SECRET_KEY,
                   session_cookie="direto_session", max_age=settings.SESSION_HOURS * 3600,
                   same_site="strict", https_only=settings.COOKIE_SECURE)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def _fmt_time(ts):
    return datetime.fromtimestamp(ts).strftime("%d/%m %H:%M") if ts else "—"


templates.env.filters["hora"] = _fmt_time


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update({
        "Content-Security-Policy": "default-src 'self'; img-src 'self' https: data:; "
                                   "style-src 'self'; script-src 'self'; frame-ancestors 'none'; "
                                   "form-action 'self'; base-uri 'none'",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    })
    if settings.COOKIE_SECURE:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


# ---------- helpers --------------------------------------------------------

class NotLogged(Exception):
    pass


@app.exception_handler(NotLogged)
async def _to_login(request: Request, exc: NotLogged):
    return RedirectResponse("/login", status_code=303)


def require_login(request: Request) -> None:
    if request.session.get("user") != settings.ADMIN_USER:
        raise NotLogged()


async def checked_form(request: Request):
    form = await request.form()
    if not csrf_valid(request.session, form.get("csrf")):
        raise NotLogged()
    return form


def render(request: Request, name: str, **ctx):
    ctx.update(request=request, csrf=csrf_token(request.session), dry_run=settings.DRY_RUN,
               username=db.kv_get("ig_username"), flash=request.session.pop("flash", None))
    return templates.TemplateResponse(request, name, ctx)


def flash(request: Request, text: str, kind: str = "ok") -> None:
    request.session["flash"] = {"text": text, "kind": kind}


# ---------- login ----------------------------------------------------------

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return render(request, "login.html")


@app.post("/login")
async def login(request: Request):
    ip = request.client.host if request.client else "?"
    form = await checked_form_login(request)
    if login_throttle.blocked(ip):
        flash(request, "Muitas tentativas. Aguarde 15 minutos.", "erro")
        return RedirectResponse("/login", status_code=303)
    user_ok = secrets.compare_digest(form.get("usuario", ""), settings.ADMIN_USER)
    pass_ok = verify_password(form.get("senha", ""), settings.ADMIN_PASSWORD_HASH)
    if not (user_ok and pass_ok):
        login_throttle.fail(ip)
        flash(request, "Usuário ou senha incorretos.", "erro")
        return RedirectResponse("/login", status_code=303)
    login_throttle.reset(ip)
    request.session.clear()  # nova sessão a cada login (evita fixação de sessão)
    request.session["user"] = settings.ADMIN_USER
    return RedirectResponse("/", status_code=303)


async def checked_form_login(request: Request):
    form = await request.form()
    if not csrf_valid(request.session, form.get("csrf")):
        return {}
    return form


@app.post("/logout")
async def logout(request: Request):
    await checked_form(request)
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---------- painel ---------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    require_login(request)
    c, t = db.conn(), db.now()
    day = t - 86400
    stats = {
        "dms_24h": c.execute("SELECT COUNT(*) FROM jobs WHERE status='sent' AND kind!='public_reply' AND sent_at>?", (day,)).fetchone()[0],
        "public_24h": c.execute("SELECT COUNT(*) FROM jobs WHERE status='sent' AND kind='public_reply' AND sent_at>?", (day,)).fetchone()[0],
        "pending": c.execute("SELECT COUNT(*) FROM jobs WHERE status='pending'").fetchone()[0],
        "failed_24h": c.execute("SELECT COUNT(*) FROM jobs WHERE status='failed' AND created_at>?", (day,)).fetchone()[0],
        "contacts": c.execute("SELECT COUNT(*) FROM contacts").fetchone()[0],
        "emails": c.execute("SELECT COUNT(*) FROM contacts WHERE email IS NOT NULL").fetchone()[0],
        "clicks": c.execute("SELECT COALESCE(SUM(link_clicks),0) FROM automations").fetchone()[0],
        "pr_hour": sent_last_hour("private_reply"),
        "pr_limit": settings.PRIVATE_REPLIES_PER_HOUR,
        "paused": paused_until("private_reply") > t,
    }
    autos = db.list_automations()
    recent = c.execute("SELECT * FROM activity ORDER BY id DESC LIMIT 12").fetchall()
    return render(request, "dashboard.html", stats=stats, autos=autos, recent=recent,
                  token_ok=bool(instagram.get_token()))


@app.get("/automacoes", response_class=HTMLResponse)
async def automations_list(request: Request):
    require_login(request)
    return render(request, "automations.html", autos=db.list_automations())


def _media_options():
    # Ler a lista de posts é seguro mesmo no modo teste (não envia nada)
    if not instagram.get_token():
        return []
    try:
        return instagram.list_media(30)
    except instagram.ApiError as e:
        db.log("warn", f"Não foi possível listar publicações: {e}")
        return []


@app.get("/automacoes/nova", response_class=HTMLResponse)
async def automation_new(request: Request, tipo: str = "comment"):
    require_login(request)
    tipo = tipo if tipo in ("comment", "story", "dm") else "comment"
    blank = dict(id=None, name="", type=tipo, active=1, media_scope="all", media_id="",
                 keywords=[], match_mode="contains", public_replies=[], opening_enabled=1,
                 opening_text="Oi! 😊 Que bom que você se interessou. Toque no botão abaixo para receber.",
                 opening_button="Quero receber", follow_gate=0,
                 follow_text="Para liberar o material, siga nosso perfil e depois toque em “Já estou seguindo” 👇",
                 email_gate=0, email_text="Me conta seu melhor e-mail para eu te enviar novidades 💌",
                 dm_variations=["Aqui está o seu material: [LINK]"], link_url="", cooldown_hours=24)
    return render(request, "automation_form.html", a=blank, media=_media_options())


@app.get("/automacoes/{aid}", response_class=HTMLResponse)
async def automation_edit(request: Request, aid: int):
    require_login(request)
    a = db.get_automation(aid)
    if not a:
        return RedirectResponse("/automacoes", status_code=303)
    return render(request, "automation_form.html", a=a, media=_media_options())


def _lines(text: str) -> list[str]:
    return [l.strip() for l in (text or "").splitlines() if l.strip()]


@app.post("/automacoes/salvar")
async def automation_save(request: Request):
    require_login(request)
    f = await checked_form(request)
    errors = []
    aid = int(f["id"]) if f.get("id") else None
    name = f.get("name", "").strip()[:80]
    tipo = f.get("type") if f.get("type") in ("comment", "story", "dm") else "comment"
    match_mode = f.get("match_mode") if f.get("match_mode") in ("contains", "exact", "any") else "contains"
    keywords = [k.strip() for k in f.get("keywords", "").replace("\n", ",").split(",") if k.strip()]
    public = _lines(f.get("public_replies", "")) if tipo == "comment" else []
    dms = [v.strip() for v in f.get("dm_variations", "").split("\n---") if v.strip()]
    link = f.get("link_url", "").strip()
    scope = f.get("media_scope") if f.get("media_scope") in ("all", "specific", "next") else "all"
    media_id = f.get("media_id", "").strip() if scope == "specific" else None

    if not name:
        errors.append("Dê um nome à automação.")
    if match_mode != "any" and not keywords:
        errors.append("Informe ao menos uma palavra-chave (ou escolha 'qualquer mensagem').")
    if len(keywords) > 20:
        errors.append("Máximo de 20 palavras-chave.")
    if len(public) > 5 or any(len(p) > 280 for p in public):
        errors.append("Respostas públicas: até 5 variações de no máximo 280 caracteres.")
    if not dms or any(len(d) > 1000 for d in dms):
        errors.append("Escreva ao menos uma mensagem final (máx. 1.000 caracteres cada).")
    if link and urlparse(link).scheme not in ("http", "https"):
        errors.append("O link precisa começar com http:// ou https://")
    if tipo == "comment" and scope == "specific" and not media_id:
        errors.append("Escolha a publicação.")

    values = dict(
        name=name, type=tipo, media_scope=scope if tipo == "comment" else "all", media_id=media_id,
        keywords=json.dumps(keywords, ensure_ascii=False), match_mode=match_mode,
        public_replies=json.dumps(public, ensure_ascii=False),
        opening_enabled=1 if f.get("opening_enabled") else 0,
        opening_text=f.get("opening_text", "")[:1000], opening_button=f.get("opening_button", "")[:20],
        follow_gate=1 if f.get("follow_gate") else 0, follow_text=f.get("follow_text", "")[:1000],
        email_gate=1 if f.get("email_gate") else 0, email_text=f.get("email_text", "")[:1000],
        dm_variations=json.dumps(dms, ensure_ascii=False), link_url=link,
        cooldown_hours=max(0, min(int(f.get("cooldown_hours") or 24), 8760)),
    )
    if errors:
        a = {**values, "id": aid, "keywords": keywords, "public_replies": public,
             "dm_variations": dms, "active": 1}
        request.session["flash"] = {"text": " ".join(errors), "kind": "erro"}
        return render(request, "automation_form.html", a=a, media=_media_options())

    c = db.conn()
    if aid:
        sets = ", ".join(f"{k}=?" for k in values)
        c.execute(f"UPDATE automations SET {sets} WHERE id=?", (*values.values(), aid))
    else:
        values.update(link_code=engine.new_link_code(), created_at=db.now(), active=1)
        cols = ", ".join(values)
        c.execute(f"INSERT INTO automations({cols}) VALUES({','.join('?' * len(values))})",
                  tuple(values.values()))
    flash(request, "Automação salva.")
    return RedirectResponse("/automacoes", status_code=303)


@app.post("/automacoes/{aid}/alternar")
async def automation_toggle(request: Request, aid: int):
    require_login(request)
    await checked_form(request)
    db.conn().execute("UPDATE automations SET active=1-active WHERE id=?", (aid,))
    return RedirectResponse("/automacoes", status_code=303)


@app.post("/automacoes/{aid}/excluir")
async def automation_delete(request: Request, aid: int):
    require_login(request)
    await checked_form(request)
    c = db.conn()
    c.execute("DELETE FROM jobs WHERE automation_id=? AND status='pending'", (aid,))
    c.execute("DELETE FROM flow_state WHERE automation_id=?", (aid,))
    c.execute("DELETE FROM automations WHERE id=?", (aid,))
    flash(request, "Automação excluída.")
    return RedirectResponse("/automacoes", status_code=303)


@app.post("/automacoes/{aid}/reprocessar")
async def automation_rewind(request: Request, aid: int):
    require_login(request)
    await checked_form(request)
    a = db.get_automation(aid)
    try:
        n = engine.rewind(a)
        flash(request, f"{n} comentário(s) dos últimos 7 dias enviados para processamento.")
    except (ValueError, instagram.ApiError) as e:
        flash(request, f"Não foi possível reprocessar: {e}", "erro")
    return RedirectResponse("/automacoes", status_code=303)


@app.get("/contatos", response_class=HTMLResponse)
async def contacts(request: Request, q: str = ""):
    require_login(request)
    like = f"%{q.strip()}%"
    rows = db.conn().execute(
        """SELECT c.*, a.name AS source FROM contacts c LEFT JOIN automations a ON a.id=c.source_id
           WHERE COALESCE(c.username,'') LIKE ? OR COALESCE(c.email,'') LIKE ? OR c.ig_user_id LIKE ?
           ORDER BY c.last_seen DESC LIMIT 500""", (like, like, like)).fetchall()
    return render(request, "contacts.html", rows=rows, q=q)


@app.get("/contatos.csv")
async def contacts_csv(request: Request):
    require_login(request)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ig_user_id", "usuario", "email", "origem", "interacoes", "primeiro_contato", "ultimo_contato"])
    for r in db.conn().execute(
            "SELECT c.*, a.name AS source FROM contacts c LEFT JOIN automations a ON a.id=c.source_id"):
        # prefixo ' evita que o Excel interprete =, +, - como fórmula (injeção de CSV)
        safe = [("'" + str(v)) if str(v or "")[:1] in "=+-@" else v for v in
                (r["ig_user_id"], r["username"], r["email"], r["source"], r["interactions"],
                 _fmt_time(r["first_seen"]), _fmt_time(r["last_seen"]))]
        w.writerow(safe)
    return StreamingResponse(iter(["﻿" + buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=contatos.csv"})


@app.get("/atividade", response_class=HTMLResponse)
async def activity(request: Request):
    require_login(request)
    c = db.conn()
    logs = c.execute("SELECT * FROM activity ORDER BY id DESC LIMIT 300").fetchall()
    jobs = c.execute("""SELECT j.*, a.name AS auto FROM jobs j LEFT JOIN automations a ON a.id=j.automation_id
                        ORDER BY j.id DESC LIMIT 200""").fetchall()
    return render(request, "activity.html", logs=logs, jobs=jobs)


@app.post("/atividade/reenviar-falhas")
async def retry_failed(request: Request):
    require_login(request)
    await checked_form(request)
    n = db.conn().execute(
        """UPDATE jobs SET status='pending', attempts=0, next_attempt_at=? WHERE status='failed'
           AND (last_error IS NULL OR last_error NOT LIKE 'Janela%')""", (db.now(),)).rowcount
    flash(request, f"{n} envio(s) voltaram para a fila.")
    return RedirectResponse("/atividade", status_code=303)


# ---------- configurações --------------------------------------------------

@app.get("/config", response_class=HTMLResponse)
async def config_page(request: Request):
    require_login(request)
    saved = db.kv_get("ig_token_saved_at")
    return render(request, "settings.html", token_ok=bool(instagram.get_token()),
                  token_saved=int(saved) if saved else None, s=settings,
                  webhook_url=f"{settings.BASE_URL}/webhook")


@app.post("/config/token")
async def config_token(request: Request):
    require_login(request)
    f = await checked_form(request)
    token = f.get("token", "").strip()
    if len(token) < 20:
        flash(request, "Token inválido.", "erro")
        return RedirectResponse("/config", status_code=303)
    instagram.save_token(token)
    return await _check_connection(request)


@app.post("/config/testar")
async def config_test(request: Request):
    require_login(request)
    await checked_form(request)
    return await _check_connection(request)


async def _check_connection(request: Request):
    try:
        info = instagram.me()
        db.kv_set("ig_user_id", str(info.get("user_id") or info.get("id")))
        db.kv_set("ig_username", info.get("username", ""))
        flash(request, f"Conectado como @{info.get('username')}.")
    except instagram.ApiError as e:
        flash(request, f"Falha ao conectar: {e}", "erro")
    return RedirectResponse("/config", status_code=303)


@app.post("/config/inscrever")
async def config_subscribe(request: Request):
    require_login(request)
    await checked_form(request)
    try:
        instagram.subscribe_webhooks()
        flash(request, "Conta inscrita para receber comentários e mensagens.")
    except instagram.ApiError as e:
        flash(request, f"Falha na inscrição: {e}", "erro")
    return RedirectResponse("/config", status_code=303)


@app.post("/teste/simular")
async def simulate(request: Request):
    """Só no modo teste: finge que alguém comentou, para você ver o fluxo funcionando."""
    require_login(request)
    f = await checked_form(request)
    if not settings.DRY_RUN:
        return RedirectResponse("/", status_code=303)
    fake_user = f.get("usuario", "pessoa_teste").strip().lstrip("@") or "pessoa_teste"
    uid = "teste_" + fake_user
    if f.get("tipo") == "comment":
        body = {"object": "instagram", "entry": [{"time": db.now(), "changes": [{"field": "comments", "value": {
            "id": "c" + secrets.token_hex(6), "text": f.get("texto", ""),
            "from": {"id": uid, "username": fake_user},
            "media": {"id": f.get("media_id") or "midia_teste"}}}]}]}
    else:
        msg = {"mid": "m" + secrets.token_hex(6), "text": f.get("texto", "")}
        if f.get("payload"):
            msg["quick_reply"] = {"payload": f.get("payload")}
        body = {"object": "instagram", "entry": [{"time": db.now(), "messaging": [
            {"sender": {"id": uid}, "recipient": {"id": "eu"}, "timestamp": db.now(), "message": msg}]}]}
    engine.store_webhook(body)
    flash(request, "Evento simulado. Veja o resultado em Atividade em 1–2 segundos.")
    return RedirectResponse("/atividade", status_code=303)


# ---------- webhook da Meta ------------------------------------------------

@app.get("/webhook")
async def webhook_verify(request: Request):
    p = request.query_params
    if (p.get("hub.mode") == "subscribe" and settings.WEBHOOK_VERIFY_TOKEN
            and secrets.compare_digest(p.get("hub.verify_token", ""), settings.WEBHOOK_VERIFY_TOKEN)):
        return PlainTextResponse(p.get("hub.challenge", ""))
    return Response(status_code=403)


@app.post("/webhook")
async def webhook_receive(request: Request):
    raw = await request.body()
    if len(raw) > MAX_WEBHOOK_BYTES:
        return Response(status_code=413)
    if not valid_meta_signature(raw, request.headers.get("X-Hub-Signature-256")):
        db.log("warn", "Webhook com assinatura inválida descartado")
        return Response(status_code=401)
    try:
        engine.store_webhook(json.loads(raw))
    except (json.JSONDecodeError, AttributeError):
        return Response(status_code=400)
    # respondemos rápido; o processamento acontece na fila
    return Response(status_code=200)


# ---------- links rastreados e saúde ----------------------------------------

@app.get("/r/{code}")
async def tracked_link(code: str):
    c = db.conn()
    row = c.execute("SELECT id, link_url FROM automations WHERE link_code=?", (code[:32],)).fetchone()
    if not row or not row["link_url"]:
        return Response(status_code=404)
    c.execute("UPDATE automations SET link_clicks=link_clicks+1 WHERE id=?", (row["id"],))
    return RedirectResponse(row["link_url"], status_code=302)


@app.get("/privacidade", response_class=HTMLResponse)
async def privacy(request: Request):
    """Página pública exigida pela Meta para colocar o app no modo Live."""
    return templates.TemplateResponse(request, "privacy.html", {
        "nome": settings.PRIVACY_NAME, "contato": settings.PRIVACY_CONTACT,
        "data": datetime.now().strftime("%d/%m/%Y")})


@app.get("/saude")
async def health():
    return {"ok": True}