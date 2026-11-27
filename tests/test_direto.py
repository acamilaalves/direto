"""
Testes automáticos. Rodar:  python -m pytest -q
Usam DRY_RUN (nada vai para o Instagram) e um banco temporário.
"""
import hashlib
import hmac
import json
import os
import re
import tempfile

os.environ.update(
    DRY_RUN="true", COOKIE_SECURE="false", ADMIN_USER="camila",
    SECRET_KEY="x" * 48, META_APP_SECRET="segredo-teste", WEBHOOK_VERIFY_TOKEN="verifica",
    DB_PATH=os.path.join(tempfile.mkdtemp(), "teste.db"), MIN_INTERVAL_MS="0", WORKER_ENABLED="false",
)
from cryptography.fernet import Fernet  # noqa: E402

os.environ["ENCRYPTION_KEY"] = Fernet.generate_key().decode()
from app.security import hash_password  # noqa: E402

os.environ["ADMIN_PASSWORD_HASH"] = hash_password("senha-muito-forte")
from app.config import settings  # noqa: E402

settings.reload()

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, engine, worker  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _csrf(client, path="/login"):
    html = client.get(path).text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def _login(client):
    client.post("/login", data={"usuario": "camila", "senha": "senha-muito-forte", "csrf": _csrf(client)})


def _new_auto(**kw):
    vals = dict(name="PDF", type="comment", media_scope="all", keywords=json.dumps(["quero"]),
                match_mode="contains", public_replies=json.dumps(["Enviei no Direct!"]),
                opening_enabled=1, opening_text="Oi!", opening_button="Quero",
                follow_gate=1, follow_text="Siga", email_gate=1, email_text="E-mail?",
                dm_variations=json.dumps(["Seu PDF: [LINK]"]), link_url="https://exemplo.com/pdf",
                link_code=engine.new_link_code(), cooldown_hours=24, created_at=db.now(), active=1)
    vals.update(kw)
    cur = db.conn().execute(
        f"INSERT INTO automations({','.join(vals)}) VALUES({','.join('?' * len(vals))})", tuple(vals.values()))
    return cur.lastrowid


def _jobs():
    return db.conn().execute("SELECT * FROM jobs ORDER BY id").fetchall()


def _reset():
    for t in ("automations", "jobs", "inbox", "flow_state", "deliveries", "contacts", "kv"):
        db.conn().execute(f"DELETE FROM {t}")


# ---------- segurança ------------------------------------------------------

def test_painel_exige_login(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_login_errado_e_bloqueio(client):
    for _ in range(5):
        client.post("/login", data={"usuario": "camila", "senha": "errada", "csrf": _csrf(client)})
    _login(client)  # senha certa, mas IP bloqueado
    assert client.get("/", follow_redirects=False).status_code == 303
    from app.security import login_throttle
    login_throttle._fails.clear()


def test_login_sem_csrf_falha(client):
    client.post("/login", data={"usuario": "camila", "senha": "senha-muito-forte"})
    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_ok_e_headers(client):
    _login(client)
    r = client.get("/")
    assert r.status_code == 200 and "Visão geral" in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_webhook_rejeita_assinatura_invalida(client):
    body = json.dumps({"object": "instagram", "entry": []}).encode()
    assert client.post("/webhook", content=body, headers={"X-Hub-Signature-256": "sha256=abc"}).status_code == 401
    assert client.post("/webhook", content=body).status_code == 401


def test_webhook_verificacao(client):
    ok = client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verifica", "hub.challenge": "123"})
    assert ok.text == "123"
    assert client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"}).status_code == 403


def test_token_criptografado(client):
    from app import instagram
    instagram.save_token("IGAAtokenSecreto1234567890")
    assert "tokenSecreto" not in db.kv_get("ig_token")
    assert instagram.get_token() == "IGAAtokenSecreto1234567890"


# ---------- fluxo completo -------------------------------------------------

def _signed_post(client, body):
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(b"segredo-teste", raw, hashlib.sha256).hexdigest()
    return client.post("/webhook", content=raw, headers={"X-Hub-Signature-256": sig})


def _comment(cid, text, user="u1", name="maria", media="m1"):
    return {"object": "instagram", "entry": [{"time": db.now(), "changes": [{"field": "comments", "value": {
        "id": cid, "text": text, "from": {"id": user, "username": name}, "media": {"id": media}}}]}]}


def _dm(mid, text, user="u1", payload=None):
    msg = {"mid": mid, "text": text}
    if payload:
        msg["quick_reply"] = {"payload": payload}
    return {"object": "instagram", "entry": [{"time": db.now(), "messaging": [
        {"sender": {"id": user}, "recipient": {"id": "eu"}, "timestamp": db.now(), "message": msg}]}]}


def test_fluxo_completo_comentario_ate_link(client):
    _reset()
    aid = _new_auto()
    assert _signed_post(client, _comment("c1", "Eu QUERÓ muito!")).status_code == 200
    assert _signed_post(client, _comment("c1", "Eu QUERÓ muito!")).status_code == 200  # duplicado
    engine.process_inbox()
    jobs = _jobs()
    assert [j["kind"] for j in jobs] == ["public_reply", "private_reply"]  # duplicado ignorado
    assert json.loads(jobs[1]["payload"])["message"]["quick_replies"][0]["payload"] == f"OPEN:{aid}"

    engine.store_webhook(_dm("m1", "Quero", payload=f"OPEN:{aid}"))
    engine.process_inbox()
    # DRY_RUN considera que segue -> pula a etapa e pede e-mail
    assert json.loads(_jobs()[-1]["payload"])["message"]["text"] == "E-mail?"

    engine.store_webhook(_dm("m2", "nao tenho"))
    engine.process_inbox()
    assert "não reconheci" in json.loads(_jobs()[-1]["payload"])["message"]["text"]

    engine.store_webhook(_dm("m3", "meu email é Maria@Exemplo.com"))
    engine.process_inbox()
    final = json.loads(_jobs()[-1]["payload"])
    assert final["final"] and "/r/" in final["message"]["text"]
    assert db.conn().execute("SELECT email FROM contacts WHERE ig_user_id='u1'").fetchone()[0] == "maria@exemplo.com"
    assert db.conn().execute("SELECT COUNT(*) FROM flow_state").fetchone()[0] == 0

    worker.process_jobs(max_jobs=100)
    assert db.conn().execute("SELECT COUNT(*) FROM jobs WHERE status='sent'").fetchone()[0] == 5
    assert db.get_automation(aid)["sent_count"] == 1


def test_cooldown_e_conta_propria(client):
    _reset()
    _new_auto(opening_enabled=0, follow_gate=0, email_gate=0, public_replies="[]")
    db.kv_set("ig_user_id", "eu_mesmo")
    engine.store_webhook(_comment("c1", "quero"))
    engine.store_webhook(_comment("c2", "quero de novo"))  # mesma pessoa, dentro do intervalo
    engine.store_webhook(_comment("c3", "quero", user="eu_mesmo", name="pequenosdiscipulos"))
    engine.store_webhook(_comment("c4", "não tenho interesse", user="u2"))
    engine.process_inbox()
    jobs = _jobs()
    assert len(jobs) == 1 and json.loads(jobs[0]["payload"])["final"]


def test_publicacao_especifica(client):
    _reset()
    _new_auto(media_scope="specific", media_id="m_certa", opening_enabled=0, follow_gate=0, email_gate=0)
    engine.store_webhook(_comment("c1", "quero", media="m_errada"))
    engine.store_webhook(_comment("c2", "quero", user="u2", media="m_certa"))
    engine.process_inbox()
    assert {j["target"] for j in _jobs()} == {"c2"}


def test_limite_por_hora(client, monkeypatch):
    _reset()
    _new_auto(opening_enabled=0, follow_gate=0, email_gate=0, public_replies="[]", cooldown_hours=0)
    for i in range(12):
        engine.store_webhook(_comment(f"c{i}", "quero", user=f"u{i}"))
    engine.process_inbox()
    monkeypatch.setattr(worker.settings, "PRIVATE_REPLIES_PER_HOUR", 10)
    worker.process_jobs(max_jobs=100)
    c = db.conn()
    assert c.execute("SELECT COUNT(*) FROM jobs WHERE status='sent'").fetchone()[0] == 10
    assert c.execute("SELECT COUNT(*) FROM jobs WHERE status='pending'").fetchone()[0] == 2


def test_palavra_chave_no_direct_e_link_rastreado(client):
    _reset()
    aid = _new_auto(type="dm", keywords=json.dumps(["catálogo"]), opening_enabled=0, follow_gate=0, email_gate=0)
    engine.store_webhook(_dm("m1", "oi, me manda o CATALOGO?", user="u9"))
    engine.process_inbox()
    job = _jobs()[0]
    assert job["kind"] == "dm" and job["target"] == "u9"
    code = db.get_automation(aid)["link_code"]
    r = client.get(f"/r/{code}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://exemplo.com/pdf"
    assert db.get_automation(aid)["link_clicks"] == 1


def test_matching():
    a = {"match_mode": "contains", "keywords": ["quero"]}
    assert engine.matches(a, "EU QUERO!")
    assert not engine.matches(a, "queroquero")
    assert engine.matches({"match_mode": "exact", "keywords": ["pdf"]}, " PDF! ")
    assert not engine.matches({"match_mode": "exact", "keywords": ["pdf"]}, "quero o pdf")


def test_criar_automacao_pelo_painel(client):
    _reset()
    _login(client)
    csrf = _csrf(client, "/automacoes/nova")
    r = client.post("/automacoes/salvar", data={
        "csrf": csrf, "type": "comment", "name": "Teste", "media_scope": "all", "match_mode": "contains",
        "keywords": "quero, pdf", "dm_variations": "Oi [LINK]\n---\nOlá [LINK]", "link_url": "https://a.com",
        "cooldown_hours": "24", "opening_enabled": "on", "opening_text": "Oi", "opening_button": "Quero"})
    assert r.status_code == 200
    a = db.list_automations()[0]
    assert a["keywords"] == ["quero", "pdf"] and a["dm_variations"] == ["Oi [LINK]", "Olá [LINK]"]
    # link perigoso é recusado
    client.post("/automacoes/salvar", data={"csrf": csrf, "type": "dm", "name": "X", "match_mode": "any",
                                             "dm_variations": "oi", "link_url": "javascript:alert(1)"})
    assert len(db.list_automations()) == 1


def test_politica_privacidade_publica(client):
    r = client.get("/privacidade")
    assert r.status_code == 200 and "LGPD" in r.text


def test_evento_nao_e_processado_duas_vezes(client):
    """Simula duas filas pegando o mesmo comentário: só um envio pode ser criado."""
    _reset()
    _new_auto(opening_enabled=0, follow_gate=0, email_gate=0, public_replies="[]")
    engine.store_webhook(_comment("c1", "quero"))
    row = db.conn().execute("SELECT id FROM inbox").fetchone()
    db.conn().execute("UPDATE inbox SET processed=1 WHERE id=?", (row["id"],))  # outra fila reservou antes
    engine.process_inbox()
    assert _jobs() == []