"""Argon2id password hashing and strict password policy enforcement."""

import re

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

# OWASP-aligned Argon2id parameters
_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,  # 64 MiB
    parallelism=2,
    hash_len=32,
    salt_len=16,
)

_UPPER_RE = re.compile(r"[A-Z]")
_LOWER_RE = re.compile(r"[a-z]")
_DIGIT_RE = re.compile(r"[0-9]")
_SYMBOL_RE = re.compile(r"[^A-Za-z0-9\s]")


def validate_password_strength(password: str) -> list[str]:
    """Return a list of password policy violations, or empty list if valid.

    Policy: minimum 8 characters (max 128), at least one uppercase letter,
    one lowercase letter, one digit, and one symbol.
    """
    errors: list[str] = []
    if len(password) < 8:
        errors.append("Password must be at least 8 characters long.")
    if len(password) > 128:
        errors.append("Password must be 128 characters or fewer.")
    if not _UPPER_RE.search(password):
        errors.append("Password must include at least one uppercase letter.")
    if not _LOWER_RE.search(password):
        errors.append("Password must include at least one lowercase letter.")
    if not _DIGIT_RE.search(password):
        errors.append("Password must include at least one number.")
    if not _SYMBOL_RE.search(password):
        errors.append("Password must include at least one symbol.")
    return errors


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    if not password_hash:
        return False
    try:
        return _HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Return True if the Argon2id hash parameters should be upgraded."""
    return _HASHER.check_needs_rehash(password_hash)
