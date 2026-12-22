"""Tests des métriques (evaluation/metrics.py) sur des cas construits à la main.

Chaque résultat attendu est calculé à la main dans le commentaire du test.
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]  # dépôt (hôte, CI) ou « / » (conteneur)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation import metrics  # noqa: E402
from evaluation.db_guard import ForbiddenDatabaseError, check_target_database  # noqa: E402

PDF = "brochure.pdf"
TXT = "frais.txt"


def test_rank_strict_requires_the_expected_page_of_the_pdf():
    passages = [(TXT, None), (PDF, 7), (PDF, 5), (PDF, 5)]
    # strict : premier passage du PDF à la page 5 -> rang 3
    assert metrics.first_good_rank(passages, [PDF], 5, strict=True) == 3
    # assoupli : premier passage du PDF, quelle que soit la page -> rang 2
    assert metrics.first_good_rank(passages, [PDF], 5, strict=False) == 2


def test_rank_for_a_txt_without_page_is_the_document_rank():
    passages = [(PDF, 2), (PDF, 3), (TXT, None)]
    assert metrics.first_good_rank(passages, [TXT], None, strict=True) == 3
    assert metrics.first_good_rank(passages, [TXT], None, strict=False) == 3


def test_rank_with_a_list_of_expected_documents():
    passages = [("autre.txt", None), ("temoignages.txt", None), (PDF, 26)]
    expected = ["temoignages.txt", PDF]
    # le TXT de la liste n'a pas de page : il compte en strict même si une page est attendue
    assert metrics.first_good_rank(passages, expected, 26, strict=True) == 2
    assert metrics.first_good_rank(passages, [PDF], 26, strict=True) == 3


def test_rank_is_none_when_no_good_passage():
    passages = [(TXT, None)] * 10
    assert metrics.first_good_rank(passages, [PDF], 4, strict=False) is None
    assert metrics.first_good_rank([], [PDF], 4, strict=False) is None


def test_hit_at_k():
    ranks = [1, 2, 4, None]
    # Hit@1 : seul le rang 1 -> 1/4 ; Hit@3 : rangs 1 et 2 -> 2/4 ; Hit@5 : 1, 2, 4 -> 3/4
    assert metrics.hit_at_k(ranks, 1) == pytest.approx(0.25)
    assert metrics.hit_at_k(ranks, 3) == pytest.approx(0.50)
    assert metrics.hit_at_k(ranks, 5) == pytest.approx(0.75)
    assert metrics.hit_at_k([], 5) is None


def test_mrr_counts_zero_for_a_question_without_good_passage():
    # (1/1 + 1/2 + 1/4 + 0) / 4 = 1.75 / 4 = 0.4375
    assert metrics.mean_reciprocal_rank([1, 2, 4, None]) == pytest.approx(0.4375)
    assert metrics.mean_reciprocal_rank([None, None]) == 0.0
    assert metrics.mean_reciprocal_rank([]) is None


def test_refusal_rates_exclude_provider_errors():
    rows = [
        {"answerable": False, "answered": False, "status": "ok"},  # bon refus
        {"answerable": False, "answered": True, "status": "ok"},  # refus manqué
        {"answerable": False, "answered": None, "status": "error"},  # exclue
        {"answerable": True, "answered": False, "status": "ok"},  # faux refus
        {"answerable": True, "answered": True, "status": "ok"},
        {"answerable": True, "answered": True, "status": "ok"},
        {"answerable": True, "answered": True, "status": "ok"},
        {"answerable": True, "answered": None, "status": "error"},  # exclue
    ]
    # refus correct : 1 refus sur 2 questions sans réponse valides -> 0.5
    assert metrics.correct_refusal_rate(rows) == pytest.approx(0.5)
    # faux refus : 1 refus sur 4 questions avec réponse valides -> 0.25
    assert metrics.false_refusal_rate(rows) == pytest.approx(0.25)
    assert metrics.correct_refusal_rate([rows[2]]) is None


def test_median_and_p95_nearest_rank():
    values = [float(v) for v in range(1, 21)]  # 1, 2, ..., 20
    # médiane de 20 valeurs : (10 + 11) / 2 = 10.5
    assert metrics.median(values) == pytest.approx(10.5)
    # p95 : rang ceil(0.95 * 20) = 19 -> 19e valeur triée = 19
    assert metrics.percentile_nearest_rank(values, 95) == 19.0
    # 7 valeurs : rang ceil(0.95 * 7) = ceil(6.65) = 7 -> la plus grande
    assert metrics.percentile_nearest_rank([30, 10, 70, 20, 50, 40, 60], 95) == 70
    assert metrics.percentile_nearest_rank([5.0], 95) == 5.0
    assert metrics.median([]) is None
    assert metrics.percentile_nearest_rank([], 95) is None
    with pytest.raises(ValueError):
        metrics.percentile_nearest_rank(values, 0)


def test_classify_outcome():
    assert metrics.classify_outcome(True, True, 2, "ok") == "ok"
    assert metrics.classify_outcome(True, True, None, "ok") == "retrieval_miss"
    assert metrics.classify_outcome(True, False, None, "ok") == "retrieval_miss"
    assert metrics.classify_outcome(True, False, 1, "ok") == "false_refusal"
    assert metrics.classify_outcome(False, True, None, "ok") == "missed_refusal"
    assert metrics.classify_outcome(False, False, None, "ok") == "ok"
    assert metrics.classify_outcome(True, None, None, "error") == "error"


def test_wilson_interval():
    # 8 succès sur 10 : intervalle de Wilson à 95 % ≈ [0.490, 0.943] (valeur de référence)
    low, high = metrics.wilson_interval(8, 10)
    assert low == pytest.approx(0.4902, abs=1e-3)
    assert high == pytest.approx(0.9433, abs=1e-3)
    assert metrics.wilson_interval(0, 0) is None
    low, high = metrics.wilson_interval(10, 10)
    assert high == 1.0 and low < 1.0


def test_application_database_is_refused():
    with pytest.raises(ForbiddenDatabaseError):
        check_target_database("sua")
    with pytest.raises(ForbiddenDatabaseError):
        check_target_database(" SUA ")
    with pytest.raises(ForbiddenDatabaseError):
        check_target_database("")
    assert check_target_database("sua_eval") == "sua_eval"


def test_below_threshold_rate_is_the_refusal_before_the_llm():
    # meilleur passage à 0.79 et 0.81 ; seuil 0.80 -> une sur deux refusée sans LLM
    assert metrics.below_threshold_rate([0.79, 0.81], 0.80) == 0.5
    assert metrics.below_threshold_rate([0.80], 0.80) == 0.0  # score égal au seuil : gardé
    assert metrics.below_threshold_rate([None, 0.9], 0.80) == 0.5  # aucun passage : refus
    assert metrics.below_threshold_rate([], 0.80) is None
