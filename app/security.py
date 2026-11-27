"""
Tudo que protege o sistema fica aqui.

1. Senha do painel: guardada como hash scrypt (nunca em texto puro).
2. Login: bloqueio temporário após várias tentativas erradas (contra força bruta).
3. CSRF: todo formulário leva um token secreto da sessão. Isso impede que outro
   site faça seu navegador enviar um formulário escondido para o painel.
4. Webhook: a Meta assina cada chamada com o App Secret (HMAC-SHA256). Conferimos a
   assinatura; se não bater, a requisição é descartada. Sem isso, qualquer pessoa
   poderia mandar "comentários falsos" e fazer o sistema disparar DMs.
5. Token do Instagram: criptografado no banco (Fernet/AES). Se alguém copiar o
   arquivo .db, não consegue usar o token sem a ENCRYPTION_KEY.
"""
import base64
import hashlib
import hmac
import secrets
import threading
import time

from cryptography.fernet import Fernet, InvalidToken

from .config import settings

# ---------- senha ----------------------------------------------------------

_SCRYPT = dict(n=2**14, r=8, p=1, dklen=64)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt:" + base64.b64encode(salt).decode() + ":" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_b64, digest_b64 = stored.split(":")
        if algo != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
        return hmac.compare_digest(digest, expected)  # comparação em tempo constante
    except Exception:
        return False


# ---------- proteção contra força bruta -----------------------------------

class LoginThrottle:
    """Após 5 erros em 15 min, o IP fica bloqueado por 15 min."""

    MAX_FAILS = 5
    WINDOW = 15 * 60

    def __init__(self) -> None:
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, ip: str) -> bool:
        with self._lock:
            recent = [t for t in self._fails.get(ip, []) if time.time() - t < self.WINDOW]
            self._fails[ip] = recent
            return len(recent) >= self.MAX_FAILS

    def fail(self, ip: str) -> None:
        with self._lock:
            self._fails.setdefault(ip, []).append(time.time())

    def reset(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)


login_throttle = LoginThrottle()


# ---------- CSRF -----------------------------------------------------------

def csrf_token(session: dict) -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def csrf_valid(session: dict, token: str | None) -> bool:
    expected = session.get("csrf")
    return bool(expected and token and hmac.compare_digest(expected, token))


# ---------- assinatura do webhook -----------------------------------------

def valid_meta_signature(raw_body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256=") or not settings.META_APP_SECRET:
        return False
    expected = hmac.new(settings.META_APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


# ---------- criptografia do token -----------------------------------------

def _fernet() -> Fernet:
    return Fernet(settings.ENCRYPTION_KEY.encode())


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str | None:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None


def new_fernet_key() -> str:
    return Fernet.generate_key().decode()
