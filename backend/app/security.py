"""Credential vault + admin authentication primitives (Stage 06, B0.9).

Threat model (honest): provider credentials are encrypted at rest with
Fernet (AES-128-CBC + HMAC-SHA256, from ``cryptography``) under a
server-held key. The key comes from ``MSP_VAULT_KEY`` (urlsafe-base64
32 bytes) or, when unset, a generated key file ``<data_dir>/.vault_key``
created with mode 0600. This protects credentials against disclosure of
the SQLite database alone (backup leak, accidental commit, read-only
DB access). It does NOT protect against compromise of the server host
or of the account running the service — anyone who can read both the
key and the database can decrypt. Keep the data directory private,
bind localhost by default, and set an admin password before any
network exposure (enforced in ``app.main``).

Secrets are never logged, never returned by the API (only a masked
hint ``••••last4``), and never stored in the browser.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

_PBKDF2_ITERATIONS = 600_000
SESSION_TTL_SECONDS = 12 * 3600


def mask_secret(value: str | None) -> str | None:
    """Masked hint for display: only the last 4 characters survive."""
    if not value:
        return None
    if len(value) <= 4:
        return "••••"
    return "••••" + value[-4:]


class Vault:
    """Fernet encryption for provider credentials at rest."""

    def __init__(self, data_dir: Path, env_key: str = "") -> None:
        self._fernet = Fernet(self._load_key(Path(data_dir), env_key))

    @staticmethod
    def _load_key(data_dir: Path, env_key: str) -> bytes:
        if env_key:
            raw = env_key.strip()
            # Accept a raw 32-byte urlsafe-base64 Fernet key.
            try:
                decoded = base64.urlsafe_b64decode(raw.encode())
            except Exception as exc:
                raise ValueError("MSP_VAULT_KEY is not valid base64") from exc
            if len(decoded) != 32:
                raise ValueError("MSP_VAULT_KEY must decode to 32 bytes")
            return raw.encode()
        data_dir.mkdir(parents=True, exist_ok=True)
        key_path = data_dir / ".vault_key"
        if key_path.exists():
            return key_path.read_bytes().strip()
        key = Fernet.generate_key()
        # Create with restrictive permissions from the start.
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, key)
        finally:
            os.close(fd)
        return key

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("stored credential cannot be decrypted (vault key changed?)") from exc


# -- admin password -----------------------------------------------------------


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2-sha256${_PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_hex, digest_hex = stored.split("$")
        if scheme != "pbkdf2-sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


# -- session tokens -------------------------------------------------------------


class SessionTokens:
    """HMAC-signed, expiring session tokens (cookie or Bearer)."""

    def __init__(self, secret: bytes) -> None:
        self._secret = secret

    @classmethod
    def from_vault_key(cls, data_dir: Path, env_key: str = "") -> SessionTokens:
        # Derive a signing key distinct from the encryption key material.
        material = Vault._load_key(Path(data_dir), env_key)
        return cls(hashlib.sha256(b"mspilot-session|" + material).digest())

    def issue(self, ttl: int = SESSION_TTL_SECONDS) -> str:
        expiry = int(time.time()) + ttl
        payload = f"admin|{expiry}"
        sig = hmac.new(self._secret, payload.encode(), hashlib.sha256).hexdigest()
        return base64.urlsafe_b64encode(f"{payload}|{sig}".encode()).decode()

    def verify(self, token: str | None) -> bool:
        if not token:
            return False
        try:
            decoded = base64.urlsafe_b64decode(token.encode()).decode()
            subject, expiry, sig = decoded.rsplit("|", 2)
            expected = hmac.new(
                self._secret, f"{subject}|{expiry}".encode(), hashlib.sha256
            ).hexdigest()
        except Exception:  # noqa: BLE001 — any malformed token is invalid
            return False
        if subject != "admin" or not hmac.compare_digest(sig, expected):
            return False
        return int(expiry) > int(time.time())
