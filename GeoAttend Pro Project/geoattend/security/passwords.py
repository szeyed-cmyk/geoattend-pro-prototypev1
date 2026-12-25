# GeoAttend Pro - GPS geofenced attendance PWA
# Developer: Syed Abue Tayeb Al-Zeyed
"""Argon2id password hashing and the password strength policy."""
from __future__ import annotations

import secrets
import string

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
_DUMMY = _ph.hash("geoattend-dummy-password-for-timing")

MIN_LENGTH = 10


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    """Constant-work verification (a dummy hash is checked when the user does not exist)."""
    try:
        return _ph.verify(stored or _DUMMY, password) and stored is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored: str) -> bool:
    try:
        return _ph.check_needs_rehash(stored)
    except InvalidHashError:  # pragma: no cover - only for foreign hashes
        return True


def policy_errors(password: str, old_password: str | None = None) -> list[str]:
    """Return i18n keys for every rule the password breaks (empty list = acceptable).

    The same policy applies on every form: first-run setup, new employees, resets, imports and password changes."""
    errs: list[str] = []
    classes = sum([any(c.islower() for c in password), any(c.isupper() for c in password),
                   any(c.isdigit() for c in password), any(not c.isalnum() for c in password)])
    if len(password) < MIN_LENGTH:
        errs.append("pw_rule_len")
    if classes < 3:
        errs.append("pw_rule_mix")
    if old_password is not None and password == old_password:
        errs.append("pw_rule_reuse")
    if len(password) > 128:
        errs.append("pw_rule_long")
    return errs


def generate_password(length: int = 12) -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        core = "".join(secrets.choice(alphabet) for _ in range(length - 1))
        pw = core[:4] + secrets.choice("@#%*") + core[4:]
        if any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
            return pw
