"""
Fila de envios (roda em segundo plano, numa thread separada).

Por que uma fila: se um post impulsionado receber 3.000 comentários em uma hora,
não dá para disparar tudo de uma vez — a Meta bloquearia. A fila:
  * conta quantas respostas privadas saíram na última hora (janela deslizante)
    e nunca passa de PRIVATE_REPLIES_PER_HOUR (padrão 700; limite da Meta: 750);
  * espaça as chamadas (MIN_INTERVAL_MS);
  * se a Meta disser "limite atingido", pausa aquele tipo de envio por 15 min;
  * tenta de novo erros temporários com espera crescente;
  * descarta respostas privadas que passaram da janela de 7 dias.
Nada se perde: o que não sai agora fica na fila e sai assim que houver espaço.
"""
import json
import threading
import time

from . import db, engine, instagram
from .config import settings

HOURLY_LIMIT = {
    "private_reply": lambda: settings.PRIVATE_REPLIES_PER_HOUR,
    "public_reply": lambda: settings.PUBLIC_REPLIES_PER_HOUR,
    "dm": lambda: 3000,  # DMs dentro da janela de 24h têm limite por segundo, bem mais alto
}
PAUSE_ON_LIMIT = 15 * 60
MAX_ATTEMPTS = 5


def sent_last_hour(kind: str) -> int:
    return db.conn().execute(
        "SELECT COUNT(*) FROM jobs WHERE kind=? AND status='sent' AND sent_at > ?",
        (kind, db.now() - 3600),
    ).fetchone()[0]


def paused_until(kind: str) -> int:
    return int(db.kv_get(f"pause:{kind}", "0"))


def _deliver(job) -> None:
    payload = json.loads(job["payload"])
    if settings.DRY_RUN:
        texto = payload.get("text") or payload["message"].get("text", "")
        db.log("dry", f"[TESTE] {job['kind']} -> {job['target']}: {texto[:200]}")
        return
    if job["kind"] == "private_reply":
        instagram.send_private_reply(job["target"], payload["message"])
    elif job["kind"] == "dm":
        instagram.send_dm(job["target"], payload["message"])
    else:
        instagram.reply_comment(job["target"], payload["text"])


def process_jobs(max_jobs: int = 20) -> int:
    c, t, done = db.conn(), db.now(), 0

    # respostas privadas vencidas (mais de 7 dias desde o comentário)
    c.execute(
        """UPDATE jobs SET status='failed', last_error='Janela de 7 dias expirou'
           WHERE status='pending' AND kind='private_reply' AND comment_time IS NOT NULL AND comment_time < ?""",
        (t - engine.PRIVATE_REPLY_WINDOW + 60,),
    )

    budget = {k: HOURLY_LIMIT[k]() - sent_last_hour(k) for k in HOURLY_LIMIT}
    jobs = c.execute(
        "SELECT * FROM jobs WHERE status='pending' AND next_attempt_at <= ? ORDER BY id LIMIT 200", (t,)
    ).fetchall()

    for job in jobs:
        kind = job["kind"]
        if budget[kind] <= 0 or paused_until(kind) > t:
            continue
        # uma DM de continuação nunca sai antes da 1ª mensagem do mesmo fluxo
        if kind == "dm" and c.execute(
            "SELECT 1 FROM jobs WHERE status='pending' AND id < ? AND automation_id=? "
            "AND kind='private_reply' AND json_extract(payload,'$.user_id')=?",
            (job["id"], job["automation_id"], json.loads(job["payload"]).get("user_id")),
        ).fetchone():
            continue
        # Reserva o envio por 2 minutos: se outro processo já o pegou, pula.
        if c.execute("UPDATE jobs SET next_attempt_at=? WHERE id=? AND status='pending' AND next_attempt_at=?",
                     (t + 120, job["id"], job["next_attempt_at"])).rowcount != 1:
            continue
        try:
            _deliver(job)
        except instagram.ApiError as e:
            attempts = job["attempts"] + 1
            if e.is_rate_limit:
                db.kv_set(f"pause:{kind}", str(t + PAUSE_ON_LIMIT))
                c.execute("UPDATE jobs SET attempts=?, last_error=? WHERE id=?", (attempts, str(e), job["id"]))
                db.log("warn", f"Limite da Meta atingido ({kind}). Pausando 15 min. {e}")
                budget[kind] = 0
            elif e.retryable and attempts < MAX_ATTEMPTS:
                c.execute("UPDATE jobs SET attempts=?, last_error=?, next_attempt_at=? WHERE id=?",
                          (attempts, str(e), t + 30 * 2 ** attempts, job["id"]))
            else:
                c.execute("UPDATE jobs SET status='failed', attempts=?, last_error=? WHERE id=?",
                          (attempts, f"[{e.code}/{e.subcode}] {e}", job["id"]))
                db.log("error", f"Envio {kind} para {job['target']} falhou: {e}")
            continue

        c.execute("UPDATE jobs SET status='sent', sent_at=?, attempts=attempts+1 WHERE id=?",
                  (db.now(), job["id"]))
        if json.loads(job["payload"]).get("final"):
            c.execute("UPDATE automations SET sent_count=sent_count+1 WHERE id=?", (job["automation_id"],))
        budget[kind] -= 1
        done += 1
        time.sleep(settings.MIN_INTERVAL_MS / 1000)
        if done >= max_jobs:
            break

    # limpeza: histórico de envios por 90 dias
    c.execute("DELETE FROM jobs WHERE status!='pending' AND created_at < ?", (t - 90 * 86400,))
    return done


def maybe_refresh_token() -> None:
    """Renova o token a cada ~30 dias (ele vence em 60)."""
    if settings.DRY_RUN or not instagram.get_token():
        return
    saved = int(db.kv_get("ig_token_saved_at", "0"))
    last_try = int(db.kv_get("ig_token_refresh_try", "0"))
    if db.now() - saved > 30 * 86400 and db.now() - last_try > 6 * 3600:
        db.kv_set("ig_token_refresh_try", str(db.now()))
        try:
            instagram.refresh_token()
            db.log("info", "Token do Instagram renovado automaticamente")
        except instagram.ApiError as e:
            db.log("error", f"Não foi possível renovar o token: {e}")


class Worker(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True, name="direto-worker")
        self._stop = threading.Event()

    def run(self) -> None:
        db.init()
        ticks = 0
        while not self._stop.is_set():
            try:
                engine.process_inbox()
                worked = process_jobs()
                if ticks % 600 == 0:
                    maybe_refresh_token()
            except Exception as e:
                db.log("error", f"Erro na fila: {e!r}")
                worked = 0
            ticks += 1
            self._stop.wait(0.2 if worked else 1.0)

    def stop(self) -> None:
        self._stop.set()