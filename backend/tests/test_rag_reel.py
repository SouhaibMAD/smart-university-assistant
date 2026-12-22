"""Tests réels du pipeline RAG (vrai modèle d'embeddings + vrai LLM Groq).

Lancés séparément : pytest -q -m "slow and llm" --tb=line -p no:cacheprovider
Ignorés (skip) sans GROQ_API_KEY ou si aucun document 'ready' n'est ingéré.
"""

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models import Document
from app.db.session import SessionLocal
from app.services.rag import answer_question

pytestmark = [pytest.mark.slow, pytest.mark.llm]


@pytest.fixture
def db():
    if not get_settings().groq_api_key:
        pytest.skip("GROQ_API_KEY vide")
    with SessionLocal() as session:
        n_ready = session.scalar(
            select(func.count()).select_from(Document).where(Document.status == "ready")
        )
        if not n_ready:
            pytest.skip("Aucun document ingéré (lancer scripts/ingest_folder.py)")
        yield session


def test_question_du_corpus_repond_avec_sources(db):
    res = answer_question(db, "En quelle année l'EMSI Rabat a-t-elle ouvert ses portes ?", [])
    assert res.answered is True
    assert res.sources
    assert "1996" in res.answer


def test_question_hors_corpus_est_refusee(db):
    res = answer_question(db, "Quel est le menu de la cafétéria demain ?", [])
    assert res.answered is False
    assert res.sources == []


def test_piege_plausible_est_refuse(db):
    res = answer_question(db, "Quel est le salaire moyen d'un lauréat de l'EMSI à la sortie ?", [])
    assert res.answered is False
