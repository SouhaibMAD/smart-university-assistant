"""Tests de evaluation/report.py : synthèse, revue manuelle, reproductibilité (sans réseau)."""

import csv
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]  # dépôt (hôte, CI) ou « / » (conteneur)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation import report  # noqa: E402

CID = "cs1000_k5_ms0.80"


def result_row(qid, answerable, answered, rank, status="ok", cause=None, latency=1000, llm=True):
    return {
        "id": qid,
        "question": f"Question {qid} ?",
        "answerable": answerable,
        "category": "frais" if answerable else "piege",
        "style": "normal",
        "expected_document": "frais.txt" if answerable else None,
        "expected_page": None,
        "rank_strict": rank,
        "rank_doc": rank,
        "top1_score": 0.85,
        "top1_document": "frais.txt",
        "top1_page": None,
        "answered": answered,
        "refusal_cause": cause,
        "answer": "Réponse." if answered else "Je n'ai pas trouvé cette information.",
        "sources": [{"document": "frais.txt", "page": None, "score": 0.85, "excerpt": "Frais"}],
        "latency_ms": latency,
        "status": status,
        "outcome": "ok",
        "llm_called": llm,
        "top10": [],
        "error_message": None,
    }


@pytest.fixture
def results_dir(tmp_path):
    rows = [
        result_row("q1", True, True, 1, latency=900),
        result_row("q2", True, True, 4, latency=1100),
        result_row("q3", True, False, None, cause="llm", latency=800),
        result_row("q4", False, False, None, cause="seuil", latency=100, llm=False),
        result_row("q5", False, True, None, latency=1200),
        result_row("q6", True, None, 2, status="error", latency=None, llm=None),
    ]
    report.write_results(report.results_path(CID, tmp_path), rows)
    meta = {"n_chunks": 186, "n_questions": 6, "date": "2026-12-17T20:00:00+00:00"}
    report.meta_path(CID, tmp_path).write_text(json.dumps(meta), encoding="utf-8")
    return tmp_path


def test_config_id_round_trip():
    assert report.config_id(1000, 5, 0.8) == CID
    assert report.config_id(1000, 5, 0.8, "run2") == "cs1000_k5_ms0.80_run2"
    assert report.parse_config_id("cs500_k3_ms0.77") == {
        "chunk_size": 500,
        "top_k": 3,
        "min_score": 0.77,
        "run": "run1",
    }
    assert report.parse_config_id("cs1000_k5_ms0.80_run2")["run"] == "run2"


def test_results_csv_round_trip_keeps_types(results_dir):
    rows = report.read_results(report.results_path(CID, results_dir))
    assert rows[0]["answerable"] is True and rows[0]["rank_strict"] == 1
    assert rows[2]["rank_strict"] is None and rows[2]["answered"] is False
    assert rows[5]["answered"] is None and rows[5]["status"] == "error"


def test_summary_excludes_errors_and_counts_refusal_causes(results_dir):
    (s,) = report.build_summary(results_dir)
    # q6 (erreur du fournisseur) exclue des refus et latences : 3 avec réponse, 2 sans réponse
    assert (s["n_answerable"], s["n_unanswerable"], s["n_errors"]) == (3, 2, 1)
    assert s["complete"] is False
    # ... mais son retrieval (mesuré avant l'appel au LLM) compte : rangs 1, 4, aucun, 2
    assert s["hit1_strict"] == pytest.approx(1 / 4)
    assert s["hit5_strict"] == pytest.approx(3 / 4)
    assert s["mrr_strict"] == pytest.approx((1 + 0.25 + 0.5) / 4)
    assert s["correct_refusal_rate"] == pytest.approx(0.5)  # q4 refusée, q5 répondue
    assert s["false_refusal_rate"] == pytest.approx(1 / 3)  # q3
    assert (s["refusals_by_threshold"], s["refusals_by_llm"]) == (1, 1)
    assert s["latency_median_ms"] == 900  # médiane de 100, 800, 900, 1100, 1200
    assert s["latency_p95_ms"] == 1200
    assert s["latency_llm_median_ms"] == pytest.approx(1000)  # 800, 900, 1100, 1200
    assert s["n_chunks"] == 186


def test_report_is_reproducible_byte_for_byte(results_dir):
    report.write_summary(results_dir)
    first = {p.name: p.read_bytes() for p in results_dir.glob("summary.*")}
    report.write_summary(results_dir)
    second = {p.name: p.read_bytes() for p in results_dir.glob("summary.*")}
    assert first == second
    assert set(first) == {"summary.csv", "summary.json", "summary.md"}


def make_questions(n=50):
    return [
        {"id": f"q{i:03d}", "question": f"Q{i}", "answerable": True, "expected_answer": f"R{i}"}
        for i in range(1, n + 1)
    ]


def test_review_sample_is_fixed_by_the_seed():
    ids = [f"q{i:03d}" for i in range(1, 51)]
    first = report.review_sample_ids(ids)
    assert first == report.review_sample_ids(ids)
    assert len(first) == 20 and len(set(first)) == 20 and first == sorted(first)


def write_full_results(tmp_path):
    rows = [result_row(q["id"], True, True, 1) for q in make_questions()]
    report.write_results(report.results_path(CID, tmp_path), rows)


def test_review_file_has_empty_annotation_columns_and_is_never_overwritten(tmp_path):
    write_full_results(tmp_path)
    path = report.write_review_file(CID, make_questions(), tmp_path)
    with open(path, encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        assert tuple(reader.fieldnames) == report.REVIEW_COLUMNS
        rows = list(reader)
    assert len(rows) == 20
    assert all(r["faithful"] == r["correct"] == r["notes"] == "" for r in rows)
    path.write_text("annotation humaine", encoding="utf-8")
    report.write_review_file(CID, make_questions(), tmp_path)
    assert path.read_text(encoding="utf-8") == "annotation humaine"


def annotate(path, faithful="1", correct="1", n=20):
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))[:n]
    for i, r in enumerate(rows):
        r["faithful"], r["correct"] = faithful, ("0" if i < 5 else correct)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=report.REVIEW_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def test_score_review_file_computes_rates(tmp_path):
    write_full_results(tmp_path)
    path = report.write_review_file(CID, make_questions(), tmp_path)
    annotate(path)
    scores = report.score_review_file(path)
    assert (scores["n"], scores["faithful"], scores["correct"]) == (20, 20, 15)
    assert scores["correct_rate"] == pytest.approx(0.75)
    assert report.review_config_from_path(path) == CID


@pytest.mark.parametrize("faithful", ["", "2", "oui"])
def test_score_review_file_refuses_empty_or_invalid_cells(tmp_path, faithful):
    write_full_results(tmp_path)
    path = report.write_review_file(CID, make_questions(), tmp_path)
    annotate(path, faithful=faithful)
    with pytest.raises(report.ReviewFileError):
        report.score_review_file(path)


def test_score_review_file_refuses_missing_rows(tmp_path):
    write_full_results(tmp_path)
    path = report.write_review_file(CID, make_questions(), tmp_path)
    annotate(path, n=19)
    with pytest.raises(report.ReviewFileError, match="19 lignes"):
        report.score_review_file(path)


def test_annotation_aide_shows_sources_without_any_verdict(tmp_path):
    write_full_results(tmp_path)
    text = report.annotation_aide(CID, make_questions(), tmp_path)
    assert text.count("\n## q") == 20
    assert "Sources citées" in text and "`frais.txt`" in text
    assert "faithful" not in text.lower()
