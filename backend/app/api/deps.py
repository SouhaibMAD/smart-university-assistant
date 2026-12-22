"""Dépendances FastAPI (utilisateur courant, rôle admin, clé n8n, propriété des conversations).

Périmètre : Yassine (feature/api-auth-n8n).
"""

import secrets

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decode_access_token
from app.db import crud
from app.db.models import Conversation, User
from app.db.session import get_db

# auto_error=False : par défaut FastAPI répond 403 sans token ; on veut 401.
bearer_scheme = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise _unauthorized("Authentification requise.")

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (ValueError, TypeError):
        raise _unauthorized("Token invalide ou expiré.") from None

    user = crud.get_user(db, user_id)
    if user is None:  # compte supprimé depuis l'émission du token
        raise _unauthorized("Utilisateur introuvable.")
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Droits administrateur requis.",
        )
    return user


def require_n8n_key(x_api_key: str | None = Header(default=None)) -> None:
    expected = get_settings().n8n_api_key
    # compare_digest sur des bytes : sur des str, un caractère non ASCII lève TypeError.
    if x_api_key is None or not secrets.compare_digest(
        x_api_key.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Clé API invalide ou absente.",
        )


def get_owned_conversation(db: Session, conversation_id: int, user: User) -> Conversation:
    """Conversation de l'utilisateur, sinon 404 (jamais 403 : on ne révèle pas son existence)."""
    conversation = crud.get_conversation(db, conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation introuvable.",
        )
    return conversation
