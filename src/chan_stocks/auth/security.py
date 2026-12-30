"""Password hashing, session tokens, PKCE pairs, and tamper-proof OAuth state signing.

All helpers are dependency-light (argon2-cffi + stdlib) so they work identically
against SQLite and PostgreSQL deployments and stay fully offline in tests.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# One shared Argon2id hasher (OWASP-recommended parameters by default).
_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Argon2id hash of *password* (salted; safe to store in ``users.password_hash``)."""
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Constant-time-ish Argon2 verification; ``False`` for any malformed/stale hash."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def generate_session_token() -> tuple[str, str]:
    """Fresh session token pair: ``(raw_token, sha256_hash_to_store)``.

    Only the hash is persisted; the raw token lives solely in the HttpOnly cookie.
    """
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_session_token(raw_token)


def hash_session_token(raw_token: str) -> str:
    """SHA-256 hex digest used as the ``sessions.token_hash`` lookup key."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_pkce_pair() -> tuple[str, str]:
    """RFC 7636 S256 PKCE pair: ``(code_verifier, code_challenge)``."""
    code_verifier = secrets.token_urlsafe(32)  # 43 unreserved chars (within 43..128)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return code_verifier, code_challenge


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def sign_oauth_state(payload: dict, secret: str) -> str:
    """Compact ``base64url(json).hmac-sha256-hex`` token binding OAuth state to a secret.

    Used for the short-lived ``chan_oauth_state`` cookie so the callback can prove
    the browser round-tripped through *our* ``/google/start`` endpoint.
    """
    body = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(
        secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{body}.{signature}"


def verify_oauth_state(token: str, secret: str) -> dict | None:
    """Validate a signed state token; ``None`` when missing, tampered, or non-JSON."""
    if not token or "." not in token:
        return None
    body, _, signature = token.rpartition(".")
    expected = hmac.new(
        secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        return None
    try:
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload