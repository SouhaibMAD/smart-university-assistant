from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Chunk, Document
from app.services.types import RetrievedChunk


def retrieve(
    db: Session,
    query: str,
    top_k: int | None = None,
    min_score: float | None = None,
    embed_fn: Callable[[str], list[float]] | None = None,
) -> list[RetrievedChunk]:
    """Renvoie les top_k chunks les plus proches de la requête (score cosinus >= min_score)."""
    settings = get_settings()
    top_k = settings.top_k if top_k is None else top_k
    min_score = settings.min_score if min_score is None else min_score

    if not query.strip():
        return []

    if embed_fn is None:
        from app.services.embeddings import embed_query  # import paresseux (torch)

        embed_fn = embed_query
    query_vec = embed_fn(query)

    distance = Chunk.embedding.cosine_distance(query_vec)
    stmt = (
        select(Chunk, Document.filename, distance.label("distance"))
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.embedding.is_not(None), Document.status == "ready")
        .order_by(distance)
        .limit(top_k)
    )

    results: list[RetrievedChunk] = []
    for chunk, filename, dist in db.execute(stmt).all():
        score = 1.0 - float(dist)
        if score >= min_score:
            results.append(
                RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    document_name=filename,
                    page=chunk.page,
                    content=chunk.content,
                    score=score,
                )
            )
    return results
