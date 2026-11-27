"""
Configuração central do Direto.

Por que assim: todos os segredos (senha, chave de criptografia, App Secret da Meta)
vêm de variáveis de ambiente (arquivo .env), NUNCA do código. Assim você pode
publicar o código no GitHub sem expor nada.
"""
import os
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Lê um arquivo .env simples (CHAVE=valor) sem depender de bibliotecas extras."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


BASE_DIR = Path(__file__).resolve().parent.parent
_load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).lower() in ("1", "true", "yes", "sim")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


class Settings:
    def __init__(self) -> None:
        self.reload()

    def reload(self) -> None:
        # --- Acesso ao painel ---
        self.ADMIN_USER = os.getenv("ADMIN_USER", "admin")
        self.ADMIN_PASSWORD_HASH = os.getenv("ADMIN_PASSWORD_HASH", "")
        self.SECRET_KEY = os.getenv("SECRET_KEY", "")          # assina o cookie de sessão
        self.ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY", "")  # criptografa o token do Instagram no banco
        self.SESSION_HOURS = _int("SESSION_HOURS", 12)
        self.COOKIE_SECURE = _bool("COOKIE_SECURE", True)     # False só para testar em http://localhost

        # --- Meta / Instagram ---
        self.META_APP_SECRET = os.getenv("META_APP_SECRET", "")      # valida a assinatura dos webhooks
        self.WEBHOOK_VERIFY_TOKEN = os.getenv("WEBHOOK_VERIFY_TOKEN", "")
        self.GRAPH_HOST = os.getenv("GRAPH_HOST", "https://graph.instagram.com")
        self.GRAPH_VERSION = os.getenv("GRAPH_VERSION", "v23.0")

        # --- Endereço público (usado nos links rastreados /r/xxxx) ---
        self.BASE_URL = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")

        # --- Página de Política de Privacidade (/privacidade), exigida pela Meta ---
        self.PRIVACY_NAME = os.getenv("PRIVACY_NAME", "Nosso perfil")
        self.PRIVACY_CONTACT = os.getenv("PRIVACY_CONTACT", "seu-email@exemplo.com")

        # --- Limites de envio ---
        # Limite oficial da Meta: 750 respostas privadas/hora por conta.
        # Usamos 700 por padrão para ter margem de segurança.
        self.PRIVATE_REPLIES_PER_HOUR = min(_int("PRIVATE_REPLIES_PER_HOUR", 700), 750)
        # Respostas públicas em comentários não têm número publicado; ficamos conservadores.
        self.PUBLIC_REPLIES_PER_HOUR = _int("PUBLIC_REPLIES_PER_HOUR", 200)
        # Intervalo mínimo entre chamadas (ms), evita rajadas.
        self.MIN_INTERVAL_MS = _int("MIN_INTERVAL_MS", 400)

        # --- Testes ---
        # DRY_RUN=true: nada é enviado ao Instagram, apenas registrado no painel.
        self.DRY_RUN = _bool("DRY_RUN", False)
        # Liga a fila em segundo plano. Os testes desligam para controlar quando ela roda.
        self.WORKER_ENABLED = _bool("WORKER_ENABLED", True)

        self.DB_PATH = os.getenv("DB_PATH", str(BASE_DIR / "data" / "direto.db"))


    def problems(self) -> list[str]:
        """Lista configurações obrigatórias que estão faltando."""
        missing = []
        if not self.ADMIN_PASSWORD_HASH:
            missing.append("ADMIN_PASSWORD_HASH (rode: python -m app.cli senha)")
        if len(self.SECRET_KEY) < 32:
            missing.append("SECRET_KEY (rode: python -m app.cli chaves)")
        if not self.ENCRYPTION_KEY:
            missing.append("ENCRYPTION_KEY (rode: python -m app.cli chaves)")
        if not self.DRY_RUN:
            if not self.META_APP_SECRET:
                missing.append("META_APP_SECRET (painel do app na Meta)")
            if not self.WEBHOOK_VERIFY_TOKEN:
                missing.append("WEBHOOK_VERIFY_TOKEN (rode: python -m app.cli chaves)")
        return missing


settings = Settings()