import math
import uuid

import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.db import crud
from app.db.models import Chunk, Document
from app.db.session import SessionLocal
from app.services.retrieval import retrieve

DIM = get_settings().embedding_dim


def unit(*pairs: tuple[int, float]) -> list[float]:
    """Vecteur de dimension DIM, normalisé, avec les composantes données."""
    vec = [0.0] * DIM
    for idx, val in pairs:
        vec[idx] = val
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


@pytest.fixture
def corpus():
    """Un document 'ready' avec 3 chunks, supprimé en fin de test (cascade)."""
    db = SessionLocal()
    doc = Document(
        filename=f"test_{uuid.uuid4().hex}.txt",
        file_type="txt",
        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        size_bytes=10,
        status="ready",
    )
    db.add(doc)
    db.flush()
    db.add_all(
        [
            Chunk(document_id=doc.id, chunk_index=0, page=1, content="A", embedding=unit((0, 1.0))),
            Chunk(document_id=doc.id, chunk_index=1, page=2, content="B", embedding=unit((1, 1.0))),
            Chunk(
                document_id=doc.id,
                chunk_index=2,
                page=3,
                content="C",
                embedding=unit((0, 1.0), (1, 1.0)),
            ),
        ]
    )
    db.commit()
    # L'index HNSW est approximatif : il ne renvoie que ses ef_search (40 par défaut) meilleurs
    # candidats, y compris des lignes supprimées par les tests précédents et pas encore nettoyées
    # (VACUUM), dont les vecteurs factices sont identiques à la requête ; selon l'autovacuum,
    # top_k=1 pouvait renvoyer 0 résultat en CI. Ces tests vérifient la logique de retrieve() (tri,
    # top_k, seuil), pas le rappel de l'index : recherche exacte (sans index) pour le test.
    # Après le commit : la session garde cette connexion jusqu'au rollback du finally.
    db.execute(text("SET LOCAL enable_indexscan = off"))
    try:
        yield db, doc
    finally:
        db.rollback()
        crud.delete_document(db, doc.id)
        db.commit()
        db.close()


def test_classement_et_scores_exacts(corpus):
    db, doc = corpus
    res = retrieve(db, "q", top_k=10_000, min_score=-1.0, embed_fn=lambda _: unit((0, 1.0)))
    mine = [r for r in res if r.document_id == doc.id]
    assert [r.content for r in mine] == ["A", "C", "B"]
    assert mine[0].score == pytest.approx(1.0, abs=1e-6)
    assert mine[1].score == pytest.approx(1 / math.sqrt(2), abs=1e-6)
    assert mine[2].score == pytest.approx(0.0, abs=1e-6)
    assert mine[0].document_name == doc.filename
    assert mine[0].page == 1


def test_top_k_limite_le_nombre(corpus):
    db, _ = corpus
    res = retrieve(db, "q", top_k=1, min_score=0.0, embed_fn=lambda _: unit((0, 1.0)))
    assert len(res) == 1


def test_min_score_filtre(corpus):
    db, doc = corpus
    res = retrieve(db, "q", top_k=3, min_score=0.9, embed_fn=lambda _: unit((0, 1.0)))
    assert [r.content for r in res if r.document_id == doc.id] == ["A"]


def test_requete_vide_ne_appelle_pas_embed(corpus):
    db, _ = corpus

    def boom(_):
        raise AssertionError("embed_fn ne doit pas être appelé")

    assert retrieve(db, "   ", embed_fn=boom) == []


def test_document_non_ready_ignore(corpus):
    db, doc = corpus
    doc.status = "failed"
    db.commit()
    res = retrieve(db, "q", top_k=3, min_score=0.0, embed_fn=lambda _: unit((0, 1.0)))
    assert all(r.document_id != doc.id for r in res)
