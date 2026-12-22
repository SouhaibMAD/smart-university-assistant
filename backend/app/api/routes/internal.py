"""Routes /internal — réservées à n8n (clé X-API-Key, pas de JWT). Périmètre : Yassine."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import require_n8n_key
from app.api.routes.documents import UPLOAD_ERRORS, ingest_upload
from app.db import crud
from app.db.models import Document
from app.db.session import get_db
from app.schemas.schemas import DocumentOut, UnansweredQuestionOut

router = APIRouter(
    prefix="/internal",
    tags=["internal"],
    dependencies=[Depends(require_n8n_key)],
)

# 403 (rôle admin) n'existe pas ici : l'authentification se fait par clé API.
INGEST_ERRORS = {code: info for code, info in UPLOAD_ERRORS.items() if code != 403}
INGEST_ERRORS[401] = {"description": "Clé X-API-Key absente ou invalide"}


@router.post(
    "/ingest",
    response_model=DocumentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Indexer un document (n8n)",
    responses=INGEST_ERRORS,
)
def ingest(file: UploadFile, db: Session = Depends(get_db)) -> Document:
    return ingest_upload(db, file, uploaded_by=None)


@router.get(
    "/stats/unanswered",
    response_model=list[UnansweredQuestionOut],
    summary="Questions sans réponse des N derniers jours (n8n)",
    responses={401: {"description": "Clé X-API-Key absente ou invalide"}},
)
def unanswered_questions(
    days: int = Query(default=7, ge=1, le=90, description="Fenêtre en jours (1 à 90)"),
    db: Session = Depends(get_db),
) -> list[UnansweredQuestionOut]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    messages = crud.list_unanswered_questions(db, since)
    questions = [
        UnansweredQuestionOut(
            conversation_id=m.conversation_id, question=m.content, asked_at=m.created_at
        )
        for m in messages
    ]
    return sorted(questions, key=lambda q: q.asked_at, reverse=True)
