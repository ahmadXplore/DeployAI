import base64
import hashlib
import os
from functools import lru_cache
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import storage


class SecretCryptoError(Exception):
    """Raised when application secret encryption configuration or decryption fails."""


def _derive_fernet_key(raw_key: str) -> bytes:
    cleaned = raw_key.strip()
    if len(cleaned) < 16:
        raise SecretCryptoError(
            "DEPLOYAI_ENCRYPTION_KEY must be at least 16 characters (or a Fernet key)."
        )
    # Accept a standard 32-byte URL-safe base64 Fernet key directly, or derive one deterministically.
    try:
        decoded = base64.urlsafe_b64decode(cleaned.encode("ascii"))
        if len(decoded) == 32 and base64.urlsafe_b64encode(decoded).decode("ascii") == cleaned:
            return cleaned.encode("ascii")
    except Exception:
        pass
    digest = hashlib.sha256(cleaned.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def _local_key_file() -> Path:
    data_dir = Path(os.environ.get("DEPLOYAI_DATA_DIR") or storage.DATA_DIR)
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / ".encryption.key"


@lru_cache(maxsize=4)
def _fernet_for_source(env_key: str, key_file_str: str) -> Fernet:
    if env_key:
        return Fernet(_derive_fernet_key(env_key))

    key_file = Path(key_file_str)
    if key_file.is_file():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return Fernet(_derive_fernet_key(stored))

    generated = Fernet.generate_key().decode("ascii")
    try:
        key_file.write_text(generated, encoding="utf-8")
        if os.name == "posix":
            os.chmod(key_file, 0o600)
    except OSError as exc:
        raise SecretCryptoError(f"Could not persist local encryption key: {exc}") from exc
    return Fernet(generated.encode("ascii"))


def clear_crypto_cache() -> None:
    _fernet_for_source.cache_clear()


def _get_fernet() -> Fernet:
    env_key = os.environ.get("DEPLOYAI_ENCRYPTION_KEY", "").strip()
    key_file_str = "" if env_key else str(_local_key_file())
    return _fernet_for_source(env_key, key_file_str)


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        raise SecretCryptoError("Secret value cannot be empty.")
    token = _get_fernet().encrypt(plaintext.encode("utf-8"))
    return token.decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        raise SecretCryptoError("Encrypted secret value is empty.")
    try:
        return _get_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretCryptoError(
            "Could not decrypt stored secret. Check DEPLOYAI_ENCRYPTION_KEY."
        ) from exc


def mask_secret(value: str) -> str:
    if len(value) <= 4:
        return "••••"
    return f"••••{value[-4:]}"
