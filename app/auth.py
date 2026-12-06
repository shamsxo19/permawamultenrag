"""Passwords and login tokens.

Passwords: argon2id, the winner of the Password Hashing Competition. It is
deliberately slow and memory-hungry, so a stolen hash is expensive to crack.
Each hash embeds its own random salt, so equal passwords get different hashes.

Tokens: a JWT is a small JSON payload plus a signature made with JWT_SECRET.
Anyone can READ a JWT (it's only base64), but nobody without the secret can
CHANGE it: editing tenant_id breaks the signature and the token is rejected.
That's why the tenant inside a verified token can be trusted and a tenant in
the request body cannot.
"""

import os
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from dotenv import load_dotenv

from app.security import TrustedUser

load_dotenv()

_hasher = PasswordHasher()
# Used when the email doesn't exist, so a failed login takes the same time
# either way and response timing doesn't reveal which emails are registered.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")

JWT_ALGORITHM = "HS256"
JWT_ISSUER = "permawamultenrag"
JWT_AUDIENCE = "permawamultenrag-api"


def _secret() -> str:
    secret = os.getenv("JWT_SECRET")
    if not secret or len(secret) < 32:
        raise RuntimeError("JWT_SECRET missing or too short. Run: python -m scripts.seed_auth")
    return secret


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(user: TrustedUser, ttl_minutes: int | None = None) -> str:
    now = datetime.now(timezone.utc)
    ttl = ttl_minutes if ttl_minutes is not None else int(os.getenv("JWT_TTL_MINUTES", "30"))
    payload = {
        "sub": str(user.user_id),
        "tid": user.tenant_id,
        "iat": now,
        "exp": now + timedelta(minutes=ttl),
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
    }
    return jwt.encode(payload, _secret(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> TrustedUser:
    """Verify signature, expiry, issuer and audience. Raises jwt.InvalidTokenError.

    algorithms=[...] is pinned: never let the token's own header choose the
    algorithm (the old "alg: none" attack).
    """
    payload = jwt.decode(
        token,
        _secret(),
        algorithms=[JWT_ALGORITHM],
        audience=JWT_AUDIENCE,
        issuer=JWT_ISSUER,
        options={"require": ["exp", "iat", "sub", "tid", "iss", "aud"]},
    )
    return TrustedUser(user_id=int(payload["sub"]), tenant_id=int(payload["tid"]))
