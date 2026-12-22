"""Routes /conversations — périmètre : Yassine (feature/api-auth-n8n)."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_owned_conversation
from app.db import crud
from app.db.models import Conversation, Message, User
from app.db.session import get_db
from app.schemas.schemas import ConversationOut, MessageOut

router = APIRouter(prefix="/conversations", tags=["conversations"])

COMMON_ERRORS = {
    401: {"description": "Token absent, invalide ou expiré"},
    404: {"description": "Conversation introuvable (ou appartenant à un autre utilisateur)"},
}


@router.get(
    "",
    response_model=list[ConversationOut],
    summary="Mes conversations (récentes d'abord)",
    responses={401: COMMON_ERRORS[401]},
)
def list_conversations(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Conversation]:
    return crud.list_conversations(db, user.id)


@router.get(
    "/{conversation_id}/messages",
    response_model=list[MessageOut],
    summary="Messages d'une conversation (ordre chronologique)",
    responses=COMMON_ERRORS,
)
def list_conversation_messages(
    conversation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Message]:
    get_owned_conversation(db, conversation_id, user)
    return crud.list_messages(db, conversation_id)


@router.delete(
    "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Supprimer une conversation",
    responses=COMMON_ERRORS,
)
def delete_conversation(
    conversation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    get_owned_conversation(db, conversation_id, user)
    crud.delete_conversation(db, conversation_id)
