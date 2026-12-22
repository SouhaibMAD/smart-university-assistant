"""Tests de evaluation/run_eval.py qui ne demandent ni modèle, ni LLM, ni base d'évaluation.

Ils prouvent que la configuration demandée est bien celle que lisent ingestion et retrieval,
que la base sua est refusée, et que la reprise (--resume / --retry-errors) choisit les bonnes
questions.
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]  # dépôt (hôte, CI) ou « / » (conteneur)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation import run_eval  # noqa: E402
from evaluation.db_guard import ForbiddenDatabaseError  # noqa: E402


@pytest.fixture
def settings(monkeypatch):
    """Objet de configuration partagé, restauré après le test."""
    from app.core.config import get_settings

    s = get_settings()
    for field in ("chunk_size", "top_k", "min_score", "embedding_model"):
        monkeypatch.setattr(s, field, getattr(s, field))
    return s


def test_apply_config_changes_the_settings_read_by_the_services(settings):
    from app.core.config import get_settings

    run_eval.apply_config(run_eval.EvalConfig(500, 3, 0.77))
    # ingestion.py et retrieval.py appellent get_settings() à chaque appel : même objet
    assert get_settings() is settings
    assert (settings.chunk_size, settings.top_k, settings.min_score) == (500, 3, 0.77)


def test_retrieve_uses_the_applied_top_k_and_min_score(settings, monkeypatch):
    """retrieve(db, q) sans argument lit top_k et min_score de la config appliquée."""
    from app.services import retrieval

    seen = {}

    class FakeResult:
        def all(self):
            return []

    class FakeDb:
        def execute(self, stmt):
            seen["limit"] = stmt._limit_clause.value
            return FakeResult()

    run_eval.apply_config(run_eval.EvalConfig(1500, 3, 0.83))
    retrieval.retrieve(FakeDb(), "question", embed_fn=lambda q: [0.0] * settings.embedding_dim)
    assert seen["limit"] == 3


def test_eval_database_url_targets_sua_eval_and_refuses_sua(settings):
    url = run_eval.eval_database_url(settings)
    assert url.endswith("/sua_eval")
    with pytest.raises(ForbiddenDatabaseError):
        run_eval.eval_database_url(settings, "sua")


def test_main_refuses_the_application_database_before_anything(tmp_path):
    with pytest.raises(ForbiddenDatabaseError):
        run_eval.main(["--report", "--database", "sua", "--results-dir", str(tmp_path)])
    assert not any(tmp_path.iterdir())


def test_experiment_plan_matches_the_mission():
    ids = [c.cid for c in run_eval.experiment_plan()]
    assert ids == [
        "cs500_k3_ms0.80",
        "cs500_k5_ms0.80",
        "cs1000_k3_ms0.80",
        "cs1000_k5_ms0.80",
        "cs1000_k5_ms0.77",
        "cs1000_k5_ms0.83",
        "cs1000_k5_ms0.80_run2",
        "cs1500_k3_ms0.80",
        "cs1500_k5_ms0.80",
    ]
    assert run_eval.REFERENCE.cid == "cs1000_k5_ms0.80"


def test_questions_to_run_for_new_resume_and_retry():
    questions = [{"id": f"q{i}"} for i in range(1, 5)]
    existing = {"q1": {"status": "ok"}, "q2": {"status": "error"}}
    ids = lambda rows: [r["id"] for r in rows]  # noqa: E731
    assert ids(run_eval.questions_to_run(questions, {}, False, False)) == ["q1", "q2", "q3", "q4"]
    assert ids(run_eval.questions_to_run(questions, existing, True, False)) == ["q3", "q4"]
    assert ids(run_eval.questions_to_run(questions, existing, False, True)) == ["q2"]
    assert ids(run_eval.questions_to_run(questions, existing, True, True)) == ["q2", "q3", "q4"]


def test_followups_file_is_valid():
    cases = run_eval.load_followups()
    assert 3 <= len(cases) <= 4
    assert len({c["id"] for c in cases}) == len(cases)


def test_retrieval_only_measures_ranks_without_calling_the_llm(monkeypatch):
    from app.services import retrieval
    from app.services.types import RetrievedChunk

    chunks = [
        RetrievedChunk(1, 10, "autre.txt", None, "x", 0.9),
        RetrievedChunk(2, 11, "frais-et-financement.txt", None, "y", 0.85),
    ]
    monkeypatch.setattr(retrieval, "retrieve", lambda *a, **k: chunks)
    monkeypatch.setattr(run_eval, "ask", lambda *a, **k: pytest.fail("LLM appelé"))
    q = {
        "id": "q1",
        "question": "Frais ?",
        "answerable": True,
        "category": "frais",
        "expected_document": "frais-et-financement.txt",
        "expected_page": None,
    }
    row = run_eval.evaluate_question(None, q, generate=False)
    assert (row["rank_strict"], row["rank_doc"]) == (2, 2)
    assert row["status"] == "error" and row["error_message"] == run_eval.NOT_GENERATED
    assert row["answered"] is None and row["outcome"] == "error"
