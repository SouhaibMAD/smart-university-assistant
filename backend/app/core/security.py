"""Hachage des mots de passe (bcrypt) et JWT (python-jose).

Périmètre : Yassine (feature/api-auth-n8n).
"""

from datetime import datetime, timedelta, timezone

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import get_settings

_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return _pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _pwd_context.verify(password, password_hash)
    except ValueError:  # hash mal formé : on refuse, sans lever d'exception
        return False


def create_access_token(user_id: int, username: str, role: str) -> str:
    settings = get_settings()
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)
    claims = {
        "sub": str(user_id),  # la norme JWT impose une chaîne pour `sub`
        "username": username,
        "role": role,
        "exp": expire,
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    """Décode et valide un JWT. Lève ValueError s'il est invalide, expiré ou incomplet."""
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError as exc:
        raise ValueError("Token invalide ou expiré.") from exc
    if "sub" not in payload:
        raise ValueError("Token incomplet : claim 'sub' manquante.")
    return payload
