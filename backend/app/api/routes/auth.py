"""Routes /auth — périmètre : Yassine (feature/api-auth-n8n)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.security import create_access_token, hash_password, verify_password
from app.db import crud
from app.db.models import User
from app.db.session import get_db
from app.schemas.schemas import LoginRequest, RegisterRequest, TokenResponse, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])

INVALID_CREDENTIALS = "Identifiants incorrects."
# Hash factice : on vérifie quand même un mot de passe si l'utilisateur n'existe pas,
# pour que le temps de réponse ne révèle pas si le compte existe.
_DUMMY_HASH = hash_password("dummy-password-for-timing")


def _token_response(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(user.id, user.username, user.role),
        role=user.role,
        username=user.username,
    )


@router.post(
    "/register",
    response_model=TokenResponse,
    summary="Créer un compte étudiant",
    responses={409: {"description": "Nom d'utilisateur déjà pris"}},
)
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> TokenResponse:
    if crud.get_user_by_username(db, payload.username) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ce nom d'utilisateur est déjà pris.")

    try:
        # Rôle imposé côté serveur : jamais lu depuis la requête.
        user = crud.create_user(
            db, payload.username, hash_password(payload.password), role="student"
        )
    except IntegrityError:  # deux inscriptions simultanées avec le même nom
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Ce nom d'utilisateur est déjà pris."
        ) from None
    return _token_response(user)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Se connecter",
    responses={401: {"description": "Identifiants incorrects"}},
)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    user = crud.get_user_by_username(db, payload.username)
    password_ok = verify_password(
        payload.password, user.password_hash if user else _DUMMY_HASH
    )
    if user is None or not password_ok:
        # Même message dans les deux cas : pas de fuite d'information.
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            INVALID_CREDENTIALS,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return _token_response(user)


@router.get(
    "/me",
    response_model=UserOut,
    summary="Profil de l'utilisateur connecté",
    responses={401: {"description": "Token absent, invalide ou expiré"}},
)
def me(user: User = Depends(get_current_user)) -> User:
    return user
