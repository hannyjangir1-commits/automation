"""Cryptographic tokens, session hashing, CSRF protection, and PKCE helpers."""

import base64
import hashlib
import hmac
import secrets

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a URL-safe cryptographically random token."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """Hash an opaque session or verification token with SHA-256 for storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, S256 code_challenge) for OAuth 2.0 PKCE."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def create_signed_token(secret: str, payload: dict[str, str], salt: str) -> str:
    """Create a timestamped HMAC-signed token."""
    serializer = URLSafeTimedSerializer(secret_key=secret, salt=salt)
    return serializer.dumps(payload)


def verify_signed_token(
    secret: str,
    token: str,
    salt: str,
    max_age_seconds: int,
) -> dict[str, str] | None:
    """Verify and decode a timestamped HMAC-signed token."""
    serializer = URLSafeTimedSerializer(secret_key=secret, salt=salt)
    try:
        data = serializer.loads(token, max_age=max_age_seconds)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
        return None
    except (BadSignature, SignatureExpired):
        return None


def generate_csrf_token(secret: str, session_binding: str) -> str:
    """Generate a CSRF token bound to a session or anonymous browser binding."""
    nonce = secrets.token_urlsafe(16)
    msg = f"{session_binding}:{nonce}".encode()
    sig = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"{nonce}.{sig}"


def verify_csrf_token(secret: str, token: str, session_binding: str) -> bool:
    """Verify a CSRF token in constant time."""
    if not token or "." not in token:
        return False
    nonce, provided_sig = token.split(".", 1)
    if not nonce or not provided_sig:
        return False
    msg = f"{session_binding}:{nonce}".encode()
    expected_sig = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided_sig, expected_sig)
