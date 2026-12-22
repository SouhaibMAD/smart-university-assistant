"""Embeddings locaux (Groq ne propose pas d'endpoint d'embeddings).

Périmètre : tech lead (feature/rag-core).

Contrat :
- embed_passages(texts) -> vecteurs normalisés (indexation)
- embed_query(text)     -> vecteur normalisé (requête)
Les modèles e5 exigent les préfixes "passage: " et "query: ".
"""

from functools import lru_cache

from app.core.config import get_settings

BATCH_SIZE = 32
PASSAGE_PREFIX = "passage: "
QUERY_PREFIX = "query: "


@lru_cache(maxsize=1)
def _get_model():
    """Charge le modèle à la première utilisation (import paresseux : torch hors CI)."""
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(get_settings().embedding_model)


def _encode(texts: list[str]) -> list[list[float]]:
    model = _get_model()
    vectors = model.encode(
        texts,
        batch_size=BATCH_SIZE,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    result = [[float(x) for x in v] for v in vectors]
    expected = get_settings().embedding_dim
    if result and len(result[0]) != expected:
        raise RuntimeError(
            f"Dimension d'embedding inattendue : {len(result[0])} (EMBEDDING_DIM={expected}). "
            "Vérifier EMBEDDING_MODEL / EMBEDDING_DIM."
        )
    return result


def embed_passages(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    return _encode([PASSAGE_PREFIX + t for t in texts])


def embed_query(text: str) -> list[float]:
    return _encode([QUERY_PREFIX + text])[0]
