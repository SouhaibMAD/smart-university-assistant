"""Routes /documents — périmètre : Yassine (feature/api-auth-n8n)."""

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_admin
from app.core.config import get_settings
from app.db import crud
from app.db.models import Document, User
from app.db.session import get_db
from app.schemas.schemas import DocumentOut
from app.services.ingestion import (
    DuplicateDocumentError,
    UnreadableDocumentError,
    ingest_document,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/documents", tags=["documents"])

ALLOWED_EXTENSIONS = {".pdf", ".txt"}

UPLOAD_ERRORS = {
    401: {"description": "Token absent, invalide ou expiré"},
    403: {"description": "Réservé aux administrateurs"},
    409: {"description": "Document déjà indexé"},
    413: {"description": "Fichier trop volumineux"},
    415: {"description": "Extension non autorisée (.pdf et .txt uniquement)"},
    422: {"description": "Fichier illisible ou PDF scanné"},
}


def ingest_upload(db: Session, file: UploadFile, uploaded_by: int | None) -> Document:
    """Valide un fichier envoyé et l'indexe. Logique commune à /documents et /internal/ingest."""
    filename = Path(file.filename or "").name
    if not filename:
        raise HTTPException(422, "Nom de fichier manquant.")

    if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Extension non autorisée : seuls les fichiers .pdf et .txt sont acceptés.",
        )

    max_mb = get_settings().max_upload_mb
    # On lit au plus max+1 octets : on détecte le dépassement sans charger un fichier géant.
    data = file.file.read(max_mb * 1024 * 1024 + 1)
    if len(data) > max_mb * 1024 * 1024:
        raise HTTPException(
            413,
            f"Fichier trop volumineux (maximum {max_mb} Mo).",
        )

    try:
        return ingest_document(db, data, filename, uploaded_by)
    except DuplicateDocumentError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except UnreadableDocumentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.exception("Échec de l'indexation de %s", filename)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "Erreur interne pendant l'indexation du document.",
        ) from exc


# `def` et non `async def` : l'indexation est bloquante (embeddings), FastAPI
# l'exécute dans un thread et ne bloque pas les autres requêtes.
@router.post(
    "",
    response_model=DocumentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Téléverser et indexer un document (admin)",
    responses=UPLOAD_ERRORS,
)
def upload_document(
    file: UploadFile,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> Document:
    return ingest_upload(db, file, uploaded_by=admin.id)


@router.get(
    "",
    response_model=list[DocumentOut],
    summary="Lister les documents (plus récents d'abord)",
    responses={401: {"description": "Token absent, invalide ou expiré"}},
)
def list_documents(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
) -> list[Document]:
    return crud.list_documents(db)


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Supprimer un document et ses chunks (admin)",
    responses={
        401: {"description": "Token absent, invalide ou expiré"},
        403: {"description": "Réservé aux administrateurs"},
        404: {"description": "Document introuvable"},
    },
)
def delete_document(
    document_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> None:
    if not crud.delete_document(db, document_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document introuvable.")
