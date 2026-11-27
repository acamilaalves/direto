"""
Utilitários de linha de comando.

    python -m app.cli chaves   -> gera SECRET_KEY, ENCRYPTION_KEY e WEBHOOK_VERIFY_TOKEN
    python -m app.cli senha    -> pede uma senha e mostra o hash para ADMIN_PASSWORD_HASH
"""
import getpass
import secrets
import sys

from .security import hash_password, new_fernet_key


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "chaves":
        print("Copie estas linhas para o seu arquivo .env:\n")
        print(f"SECRET_KEY={secrets.token_urlsafe(48)}")
        print(f"ENCRYPTION_KEY={new_fernet_key()}")
        print(f"WEBHOOK_VERIFY_TOKEN={secrets.token_urlsafe(24)}")
    elif cmd == "senha":
        pw = getpass.getpass("Nova senha do painel (mín. 12 caracteres): ")
        if len(pw) < 12:
            sys.exit("Senha curta demais. Use pelo menos 12 caracteres.")
        if pw != getpass.getpass("Repita a senha: "):
            sys.exit("As senhas não conferem.")
        print("\nCopie esta linha para o seu arquivo .env:\n")
        print(f"ADMIN_PASSWORD_HASH={hash_password(pw)}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
