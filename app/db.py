"""
Banco de dados SQLite (um arquivo só, sem servidor).

Cada thread abre a própria conexão (o SQLite exige isso). O modo WAL permite que
o painel leia enquanto a fila de envios escreve.
"""
import json
import sqlite3
import threading
import time
from pathlib import Path

from .config import settings

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS automations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    type            TEXT NOT NULL CHECK (type IN ('comment','story','dm')),
    active          INTEGER NOT NULL DEFAULT 1,
    media_scope     TEXT NOT NULL DEFAULT 'all' CHECK (media_scope IN ('all','specific','next')),
    media_id        TEXT,
    keywords        TEXT NOT NULL DEFAULT '[]',
    match_mode      TEXT NOT NULL DEFAULT 'contains' CHECK (match_mode IN ('contains','exact','any')),
    public_replies  TEXT NOT NULL DEFAULT '[]',
    opening_enabled INTEGER NOT NULL DEFAULT 0,
    opening_text    TEXT NOT NULL DEFAULT '',
    opening_button  TEXT NOT NULL DEFAULT 'Quero!',
    follow_gate     INTEGER NOT NULL DEFAULT 0,
    follow_text     TEXT NOT NULL DEFAULT '',
    email_gate      INTEGER NOT NULL DEFAULT 0,
    email_text      TEXT NOT NULL DEFAULT '',
    dm_variations   TEXT NOT NULL DEFAULT '[]',
    link_url        TEXT NOT NULL DEFAULT '',
    link_code       TEXT UNIQUE,
    link_clicks     INTEGER NOT NULL DEFAULT 0,
    cooldown_hours  INTEGER NOT NULL DEFAULT 24,
    sent_count      INTEGER NOT NULL DEFAULT 0,
    created_at      INTEGER NOT NULL
);

-- Contatos (CRM): quem interagiu com alguma automação
CREATE TABLE IF NOT EXISTS contacts (
    ig_user_id    TEXT PRIMARY KEY,
    username      TEXT,
    email         TEXT,
    source_id     INTEGER,
    interactions  INTEGER NOT NULL DEFAULT 0,
    first_seen    INTEGER NOT NULL,
    last_seen     INTEGER NOT NULL
);

-- Eventos recebidos pelo webhook. event_key UNIQUE = proteção contra duplicados
-- (a Meta avisa que posts impulsionados podem disparar o mesmo webhook mais de uma vez).
CREATE TABLE IF NOT EXISTS inbox (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_key   TEXT NOT NULL UNIQUE,
    kind        TEXT NOT NULL,
    payload     TEXT NOT NULL,
    processed   INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL
);

-- Fila de envios
CREATE TABLE IF NOT EXISTS jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL CHECK (kind IN ('private_reply','public_reply','dm')),
    automation_id   INTEGER,
    target          TEXT NOT NULL,           -- comment_id ou ig_user_id
    payload         TEXT NOT NULL,           -- JSON da mensagem
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','failed')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL,
    last_error      TEXT,
    created_at      INTEGER NOT NULL,
    sent_at         INTEGER,
    comment_time    INTEGER                  -- para respeitar a janela de 7 dias
);
CREATE INDEX IF NOT EXISTS idx_jobs_pending ON jobs(status, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_jobs_sent ON jobs(kind, sent_at);

-- Em que etapa do fluxo cada pessoa está (abertura -> seguir -> e-mail -> link)
CREATE TABLE IF NOT EXISTS flow_state (
    ig_user_id    TEXT NOT NULL,
    automation_id INTEGER NOT NULL,
    step          TEXT NOT NULL,
    tries         INTEGER NOT NULL DEFAULT 0,
    updated_at    INTEGER NOT NULL,
    PRIMARY KEY (ig_user_id)
);

-- Quem já recebeu qual automação (para o "intervalo entre envios" por pessoa)
CREATE TABLE IF NOT EXISTS deliveries (
    ig_user_id    TEXT NOT NULL,
    automation_id INTEGER NOT NULL,
    delivered_at  INTEGER NOT NULL,
    PRIMARY KEY (ig_user_id, automation_id)
);

CREATE TABLE IF NOT EXISTS activity (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    level      TEXT NOT NULL,
    message    TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        Path(settings.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(settings.DB_PATH, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=30000")
        _local.conn = c
    return c


def init() -> None:
    conn().executescript(SCHEMA)


def now() -> int:
    return int(time.time())


# --- utilitários ---------------------------------------------------------

def kv_get(key: str, default: str | None = None) -> str | None:
    row = conn().execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def kv_set(key: str, value: str) -> None:
    conn().execute(
        "INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def log(level: str, message: str) -> None:
    conn().execute(
        "INSERT INTO activity(level,message,created_at) VALUES(?,?,?)", (level, message[:1000], now())
    )
    # mantém só os 5.000 registros mais recentes
    conn().execute(
        "DELETE FROM activity WHERE id < (SELECT COALESCE(MAX(id),0) - 5000 FROM activity)"
    )


def automation_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k in ("keywords", "public_replies", "dm_variations"):
        d[k] = json.loads(d[k] or "[]")
    return d


def get_automation(aid: int) -> dict | None:
    row = conn().execute("SELECT * FROM automations WHERE id=?", (aid,)).fetchone()
    return automation_to_dict(row) if row else None


def list_automations(type_: str | None = None, only_active: bool = False) -> list[dict]:
    q, args = "SELECT * FROM automations WHERE 1=1", []
    if type_:
        q += " AND type=?"
        args.append(type_)
    if only_active:
        q += " AND active=1"
    q += " ORDER BY id DESC"
    return [automation_to_dict(r) for r in conn().execute(q, args).fetchall()]


def upsert_contact(ig_user_id: str, username: str | None, source_id: int | None) -> None:
    t = now()
    conn().execute(
        """INSERT INTO contacts(ig_user_id,username,source_id,interactions,first_seen,last_seen)
           VALUES(?,?,?,1,?,?)
           ON CONFLICT(ig_user_id) DO UPDATE SET
             username=COALESCE(excluded.username, contacts.username),
             interactions=contacts.interactions+1,
             last_seen=excluded.last_seen""",
        (ig_user_id, username, source_id, t, t),
    )
