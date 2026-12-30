"""JWT + bcrypt authentication helpers for Fusync ID."""

from __future__ import annotations

from datetime import timedelta
import jwt
import bcrypt

from . import db

TOKEN_TTL_DAYS = 30
ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def create_token(user: dict) -> str:
    payload = {
        "sub": str(user["id"]),
        "email": user["email"],
        "name": user["display_name"],
        "provider": user.get("auth_provider", "password"),
        "machine_guid": user.get("machine_guid"),
        "iat": db.utc_now(),
        "exp": db.utc_now() + timedelta(days=TOKEN_TTL_DAYS),
        "iss": "fusync-gateway",
    }
    return jwt.encode(payload, db.get_jwt_secret(), algorithm=ALGORITHM)


def decode_token(token: str):
    try:
        return jwt.decode(token, db.get_jwt_secret(), algorithms=[ALGORITHM], issuer="fusync-gateway")
    except jwt.PyJWTError:
        return None


def user_public(user: dict) -> dict:
    """Never expose password_hash."""
    if not user:
        return None
    return {
        "id": user["id"],
        "email": user["email"],
        "display_name": user["display_name"],
        "auth_provider": user.get("auth_provider", "password"),
        "machine_guid": user.get("machine_guid"),
        "pass_active": bool(user.get("pass_key")) and _pass_not_expired(user.get("pass_expires_at")),
        "pass_key": user.get("pass_key"),
        "pass_expires_at": user.get("pass_expires_at"),
        "created_at": user.get("created_at"),
        "last_login_at": user.get("last_login_at"),
    }


def _pass_not_expired(expires_at):
    if not expires_at:
        return True
    try:
        from datetime import datetime
        d = datetime.fromisoformat(expires_at)
        if d.tzinfo is None:
            from datetime import timezone
            d = d.replace(tzinfo=timezone.utc)
        return d > db.utc_now()
    except Exception:
        return False
