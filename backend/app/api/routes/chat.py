"""Routes /chat — périmètre : Yassine (feature/api-auth-n8n)."""
import logging
import time

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_owned_conversation
from app.core import metrics
from app.db import crud
from app.db.models import User
from app.db.session import get_db
from app.schemas.schemas import ChatRequest, ChatResponse, SourceOut
from app.services import rag
from app.services.llm import LLMError

router = APIRouter(prefix="/chat", tags=["chat"])
logger = logging.getLogger(__name__)

HISTORY_LIMIT = 6
TITLE_MAX_CHARS = 60
EXCERPT_MAX_CHARS = 300


# `def` et non `async def` : l'appel RAG est bloquant (embeddings + LLM, plusieurs secondes).
@router.post(
    "",
    response_model=ChatResponse,
    summary="Poser une question à l'assistant",
    responses={
        401: {"description": "Token absent, invalide ou expiré"},
        404: {"description": "Conversation introuvable (ou appartenant à un autre utilisateur)"},
        503: {"description": "Service de génération (LLM) indisponible"},
    },
)
def chat(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ChatResponse:
    conversation = None
    history: list[dict] = []

    if payload.conversation_id is not None:
        conversation = get_owned_conversation(db, payload.conversation_id, user)
        # Les 6 derniers messages AVANT d'enregistrer la question courante.
        previous = crud.list_messages(db, conversation.id)[-HISTORY_LIMIT:]
        history = [{"role": m.role, "content": m.content} for m in previous]

    start = time.perf_counter()
    try:
        # Appel via le module (rag.answer_question) pour que le monkeypatch des tests fonctionne.
        result = rag.answer_question(db, payload.question, history)
    except LLMError as exc:
        # Détail journalisé côté serveur, jamais renvoyé au client (clé, URL, message du SDK...).
        logger.error("Erreur du fournisseur LLM : %s", exc)
        metrics.LLM_ERRORS.inc()
        # Rien n'est enregistré : ni message assistant, ni conversation orpheline.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Le service de génération est momentanément indisponible.",
        ) from exc
    latency_ms = int((time.perf_counter() - start) * 1000)

    metrics.CHAT_REQUESTS.labels(answered=str(result.answered).lower()).inc()
    if not result.answered:
        # `refusal_reason` ("threshold" | "llm") arrive avec la PR RAGAS de Souhaib.
        reason = getattr(result, "refusal_reason", None) or "unknown"
        metrics.REFUSALS.labels(reason=reason).inc()

    sources = [
        SourceOut(
            document_id=chunk.document_id,
            document_name=chunk.document_name,
            page=chunk.page,
            excerpt=chunk.content[:EXCERPT_MAX_CHARS],
            score=chunk.score,
        )
        for chunk in result.sources
    ]

    if conversation is None:
        conversation = crud.create_conversation(
            db, user.id, payload.question[:TITLE_MAX_CHARS]
        )

    crud.add_message(db, conversation.id, "user", payload.question)
    crud.add_message(
        db,
        conversation.id,
        "assistant",
        result.answer,
        sources=[source.model_dump() for source in sources],
        answered=result.answered,
        latency_ms=latency_ms,
    )

    # Remonte la conversation en tête de liste (updated_at ne bouge pas tout seul).
    conversation.updated_at = func.now()
    db.commit()

    return ChatResponse(
        conversation_id=conversation.id,
        answer=result.answer,
        answered=result.answered,
        sources=sources,
        latency_ms=latency_ms,
    )