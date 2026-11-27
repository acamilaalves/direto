"""
Cliente da API oficial do Instagram (Instagram API com login do Instagram).

Usamos SOMENTE a API oficial da Meta. Ferramentas que pedem sua senha do Instagram
ou simulam um navegador violam os termos e podem levar ao banimento da conta.
"""
import json

import httpx

from . import db
from .config import settings
from .security import decrypt, encrypt

# Códigos de erro da Meta que significam "espere e tente de novo"
RATE_LIMIT_CODES = {4, 17, 32, 613, 80002, 80006}
RETRYABLE_CODES = RATE_LIMIT_CODES | {1, 2}


class ApiError(Exception):
    def __init__(self, message: str, code: int = 0, subcode: int = 0, status: int = 0):
        super().__init__(message)
        self.code, self.subcode, self.status = code, subcode, status

    @property
    def is_rate_limit(self) -> bool:
        return self.code in RATE_LIMIT_CODES or self.status == 429

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE_CODES or self.status == 429 or self.status >= 500


# ---------- token ----------------------------------------------------------

def save_token(token: str) -> None:
    db.kv_set("ig_token", encrypt(token.strip()))
    db.kv_set("ig_token_saved_at", str(db.now()))


def get_token() -> str | None:
    stored = db.kv_get("ig_token")
    return decrypt(stored) if stored else None


def own_user_id() -> str | None:
    return db.kv_get("ig_user_id")


# ---------- chamadas -------------------------------------------------------

def _url(path: str) -> str:
    return f"{settings.GRAPH_HOST}/{settings.GRAPH_VERSION}/{path.lstrip('/')}"


def _request(method: str, path: str, *, params=None, json_body=None, url=None) -> dict:
    token = get_token()
    if not token:
        raise ApiError("Token do Instagram não configurado", code=190)
    headers = {"Authorization": f"Bearer {token}"}
    try:
        r = httpx.request(method, url or _url(path), params=params, json=json_body,
                          headers=headers, timeout=20)
    except httpx.HTTPError as e:
        raise ApiError(f"Falha de rede: {e.__class__.__name__}", status=599) from e
    try:
        data = r.json()
    except json.JSONDecodeError:
        data = {}
    if r.status_code >= 400 or "error" in data:
        err = data.get("error", {})
        raise ApiError(
            err.get("message", f"HTTP {r.status_code}"),
            code=int(err.get("code", 0) or 0),
            subcode=int(err.get("error_subcode", 0) or 0),
            status=r.status_code,
        )
    return data


def me() -> dict:
    return _request("GET", "me", params={"fields": "user_id,username"})


def list_media(limit: int = 30) -> list[dict]:
    fields = "id,caption,media_type,media_product_type,thumbnail_url,media_url,permalink,timestamp"
    return _request("GET", "me/media", params={"fields": fields, "limit": limit}).get("data", [])


def media_timestamp(media_id: str) -> str | None:
    return _request("GET", media_id, params={"fields": "timestamp"}).get("timestamp")


def list_comments(media_id: str, max_pages: int = 20):
    """Gera comentários de uma publicação (paginado). Usado no 'Reprocessar antigos'."""
    data = _request("GET", f"{media_id}/comments",
                    params={"fields": "id,text,timestamp,from,username", "limit": 50})
    pages = 0
    while True:
        yield from data.get("data", [])
        nxt = data.get("paging", {}).get("next")
        pages += 1
        if not nxt or pages >= max_pages:
            break
        data = _request("GET", "", url=nxt)


def user_profile(igsid: str) -> dict:
    return _request("GET", igsid, params={"fields": "username,is_user_follow_business"})


def subscribe_webhooks() -> dict:
    return _request("POST", "me/subscribed_apps",
                    params={"subscribed_fields": "comments,messages,messaging_postbacks"})


def refresh_token() -> str:
    """Tokens de longa duração valem 60 dias; renovamos antes de vencer."""
    data = _request("GET", "", url=f"{settings.GRAPH_HOST}/refresh_access_token",
                    params={"grant_type": "ig_refresh_token", "access_token": get_token()})
    save_token(data["access_token"])
    return data["access_token"]


# ---------- envios (chamados apenas pela fila) -----------------------------

def send_private_reply(comment_id: str, message: dict) -> dict:
    return _request("POST", "me/messages",
                    json_body={"recipient": {"comment_id": comment_id}, "message": message})


def send_dm(igsid: str, message: dict) -> dict:
    return _request("POST", "me/messages",
                    json_body={"recipient": {"id": igsid}, "message": message})


def reply_comment(comment_id: str, text: str) -> dict:
    return _request("POST", f"{comment_id}/replies", params={"message": text})
