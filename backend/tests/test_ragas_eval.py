"""Tests de evaluation/ragas_eval.py : conversion vers RAGAS, porte de validation, sélection.

Sans base, sans modèle, sans réseau. Les tests qui calculent les scores avec la bibliothèque
RAGAS sont ignorés si elle n'est pas installée (pip install -r evaluation/requirements-ragas.txt).
"""

import csv
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]  # dépôt (hôte, CI) ou « / » (conteneur)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation import ragas_eval, report  # noqa: E402

THRESHOLDS = {"min_recall": 0.85, "min_precision": 0.25, "max_false_refusal": 0.0}


def _top10(*passages):
    return json.dumps([{"document": d, "page": p, "score": s} for d, p, s in passages])


def _row(qid, answerable, doc=None, page=None, top10="[]", top1=None):
    return {
        "id": qid,
        "question": f"question {qid} ?",
        "answerable": answerable,
        "expected_document": doc,
        "expected_page": page,
        "top10": top10,
        "top1_score": top1,
    }


# ---------------------------------------------------------------- identifiants
def test_context_id_page_only_for_paginated_documents():
    assert ragas_eval.context_id("brochure.pdf", 4) == "brochure.pdf#p4"
    assert ragas_eval.context_id("frais.txt", None) == "frais.txt"


def test_reference_ids_accepts_string_list_and_json():
    assert ragas_eval.reference_ids("brochure.pdf", 4) == ["brochure.pdf#p4"]
    assert ragas_eval.reference_ids("frais.txt", None) == ["frais.txt"]
    assert ragas_eval.reference_ids('["a.txt", "b.pdf"]', 2) == ["a.txt", "b.pdf#p2"]
    assert ragas_eval.reference_ids(None, None) == []


def test_retrieved_ids_keep_top_k_above_threshold_like_the_application():
    top10 = _top10(
        ("a.pdf", 1, 0.9), ("b.txt", None, 0.79), ("a.pdf", 2, 0.85), ("c.txt", None, 0.95)
    )
    # top_k = 3 : le 4e passage est ignoré même s'il a le meilleur score (ordre du retrieval)
    assert ragas_eval.retrieved_ids(top10, 3, 0.80) == ["a.pdf#p1", "a.pdf#p2"]
    assert ragas_eval.retrieved_ids(top10, 3, 0.95) == []


def test_build_samples_skips_unanswerable_questions():
    rows = [
        _row("q1", True, "a.pdf", 1, _top10(("a.pdf", 1, 0.9))),
        _row("q2", False, top10=_top10(("a.pdf", 1, 0.7))),
    ]
    samples = ragas_eval.build_samples(rows, top_k=5, min_score=0.8)
    assert [s["id"] for s in samples] == ["q1"]
    assert samples[0]["retrieved_context_ids"] == ["a.pdf#p1"]
    assert samples[0]["reference_context_ids"] == ["a.pdf#p1"]


def test_check_complete_refuses_missing_rows_or_unmeasured_retrieval():
    rows = [_row("q1", True, top10=_top10(("a.pdf", 1, 0.9)))]
    ragas_eval.check_complete(rows, 1)
    with pytest.raises(ValueError):
        ragas_eval.check_complete(rows, 50)
    with pytest.raises(ValueError):
        ragas_eval.check_complete([_row("q1", True, top10="[]")], 1)


def test_below_threshold_rate():
    rows = [_row("a", True, top1=0.79), _row("b", True, top1=0.85), _row("c", True, top1=None)]
    assert ragas_eval.below_threshold_rate(rows, 0.80) == 0.5
    assert ragas_eval.below_threshold_rate([], 0.80) is None


# ---------------------------------------------------------------- porte et sélection
def _summary(
    cid="cs1000_k5_ms0.80",
    recall=0.9,
    precision=0.3,
    false_refusal=0.0,
    run="run1",
    unanswerable=0.2,
):
    s = {
        "config_id": cid,
        "context_recall": recall,
        "context_precision": precision,
        "false_refusal_rate": false_refusal,
        "unanswerable_refusal_rate": unanswerable,
        "run": run,
    }
    s["failures"] = ragas_eval.gate_failures(s, THRESHOLDS)
    s["passed"] = not s["failures"]
    return s


def test_gate_accepts_a_good_configuration():
    assert ragas_eval.gate_failures(_summary(), THRESHOLDS) == []


@pytest.mark.parametrize(
    "kwargs",
    [{"recall": 0.80}, {"precision": 0.10}, {"false_refusal": 0.025}, {"recall": None}],
)
def test_gate_rejects_each_violated_threshold(kwargs):
    assert len(ragas_eval.gate_failures(_summary(**kwargs), THRESHOLDS)) == 1


def test_select_best_prefers_recall_then_precision_and_ignores_repeats_and_failures():
    best = ragas_eval.select_best(
        [
            _summary("cs1000_k5_ms0.80", recall=0.90, precision=0.30),
            _summary("cs500_k3_ms0.80", recall=0.925, precision=0.50),
            _summary("cs1000_k5_ms0.80_run2", recall=0.99, precision=0.99, run="run2"),
            _summary("cs1000_k5_ms0.83", recall=0.70, precision=0.99),
        ]
    )
    assert best["config_id"] == "cs500_k3_ms0.80"
    assert ragas_eval.select_best([_summary(recall=0.5)]) is None


# ---------------------------------------------------------------- avec la bibliothèque RAGAS
def test_ragas_scores_match_the_definition():
    pytest.importorskip("ragas")
    scored = ragas_eval.score_samples(
        [
            {
                "id": "q1",
                "user_input": "q",
                "retrieved_context_ids": ["a#p1", "a#p2", "a#p1"],
                "reference_context_ids": ["a#p1"],
            },
            {
                "id": "q2",
                "user_input": "q",
                "retrieved_context_ids": [],
                "reference_context_ids": ["a#p1"],
            },
        ]
    )
    # précision : 1 bonne page sur 2 pages distinctes ; rappel : la référence est retrouvée
    assert scored[0]["context_precision"] == pytest.approx(0.5)
    assert scored[0]["context_recall"] == 1.0
    # refus par le seuil : aucun contexte, 0 et 0 (et non NaN)
    assert (scored[1]["context_precision"], scored[1]["context_recall"]) == (0.0, 0.0)


def _write_config(results_dir: Path, cid: str, rows: list[dict]) -> None:
    cfg = report.parse_config_id(cid)
    meta = {
        "n_questions": len(rows),
        "chunk_size": cfg["chunk_size"],
        "chunk_overlap": 150,
        "top_k": cfg["top_k"],
        "min_score": cfg["min_score"],
        "embedding_model": "e5",
    }
    report.meta_path(cid, results_dir).write_text(json.dumps(meta), encoding="utf-8")
    full = [{"question": r["question"], "status": "error", **r} for r in rows]
    report.write_results(report.results_path(cid, results_dir), full)


def _dataset():
    return [
        _row("q1", True, "a.pdf", 1, _top10(("a.pdf", 1, 0.9), ("b.txt", None, 0.85)), 0.9),
        _row("q2", True, "b.txt", None, _top10(("b.txt", None, 0.88)), 0.88),
        _row("q3", False, None, None, _top10(("a.pdf", 3, 0.7)), 0.7),
    ]


def test_main_writes_outputs_and_rag_config(tmp_path):
    pytest.importorskip("ragas")
    _write_config(tmp_path, "cs1000_k5_ms0.80", _dataset())
    out = tmp_path / "rag_config.json"
    assert ragas_eval.main(["--results-dir", str(tmp_path), "--output", str(out)]) == 0
    config = json.loads(out.read_text(encoding="utf-8"))
    assert config["selected_config"] == "cs1000_k5_ms0.80"
    assert (config["chunk_size"], config["top_k"], config["min_score"]) == (1000, 5, 0.8)
    assert config["metrics"]["ragas_id_based_context_recall"] == 1.0
    assert config["metrics"]["ragas_id_based_context_precision"] == pytest.approx(0.75)
    assert config["metrics"]["unanswerable_refusal_rate"] == 1.0
    with open(tmp_path / "ragas_summary.csv", encoding="utf-8") as fh:
        assert [r["config_id"] for r in csv.DictReader(fh)] == ["cs1000_k5_ms0.80"]
    assert (tmp_path / "ragas_summary.md").is_file()
    assert (tmp_path / "ragas_details.csv").is_file()


def test_main_fails_the_pipeline_with_an_impossible_threshold(tmp_path, monkeypatch):
    pytest.importorskip("ragas")
    _write_config(tmp_path, "cs1000_k5_ms0.80", _dataset())
    monkeypatch.setenv("RAGAS_MIN_RECALL", "1.01")  # partie 11 du TP : seuil impossible
    out = tmp_path / "rag_config.json"
    assert ragas_eval.main(["--results-dir", str(tmp_path), "--output", str(out)]) == 1
    assert not out.exists()


def test_main_fails_on_incomplete_results(tmp_path):
    pytest.importorskip("ragas")
    _write_config(tmp_path, "cs1000_k5_ms0.80", _dataset())
    meta = report.meta_path("cs1000_k5_ms0.80", tmp_path)
    meta.write_text(json.dumps({"n_questions": 50}), encoding="utf-8")
    assert ragas_eval.main(["--results-dir", str(tmp_path)]) == 1
