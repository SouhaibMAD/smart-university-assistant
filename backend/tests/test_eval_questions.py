"""Validation du VRAI jeu data/eval/questions.jsonl (format, quotas, réponses retrouvées).

Preuve que « les pages sont vérifiées » : chaque expected_answer est cherchée dans le texte
du document (pour le PDF : sur la page expected_page, extraite avec PyMuPDF) après normalisation.
"""

import json
import re
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parents[2]  # dépôt (hôte, CI) ou « / » (conteneur)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.dataset import expected_documents, load_questions, normalize_text  # noqa: E402

QUESTIONS = ROOT / "data" / "eval" / "questions.jsonl"
CALIBRATION = ROOT / "data" / "eval" / "calibration.jsonl"
RAW = ROOT / "data" / "raw"
BROCHURE = "brochure_emsi_2025.pdf"
SIMILARITY_MAX = 0.5  # au-delà, la question est jugée trop proche d'une question de calibration

ROWS = load_questions(QUESTIONS)
ANSWERABLE = [r for r in ROWS if r["answerable"]]
UNANSWERABLE = [r for r in ROWS if not r["answerable"]]


def words(text: str) -> set[str]:
    """Mots de plus de 2 lettres d'une question normalisée."""
    return {w for w in re.findall(r"\w+", normalize_text(text)) if len(w) > 2}


def jaccard(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    return len(wa & wb) / len(wa | wb) if wa | wb else 0.0


@lru_cache(maxsize=None)
def pdf_page_text(filename: str, page: int) -> str:
    """Texte normalisé d'une page du PDF (page physique, numérotée à partir de 1)."""
    with pymupdf.open(RAW / filename) as pdf:
        return normalize_text(pdf[page - 1].get_text("text"))


@lru_cache(maxsize=None)
def txt_text(filename: str) -> str:
    return normalize_text((RAW / filename).read_text(encoding="utf-8-sig"))


def test_50_questions_40_with_answer_10_without():
    assert len(ROWS) == 50
    assert (len(ANSWERABLE), len(UNANSWERABLE)) == (40, 10)


def test_ids_are_unique_and_numbered():
    ids = [r["id"] for r in ROWS]
    assert len(set(ids)) == 50
    assert sorted(ids) == [f"q{i:03d}" for i in range(1, 51)]


def test_no_duplicate_question():
    normalized = [normalize_text(r["question"]) for r in ROWS]
    assert len(set(normalized)) == len(normalized)


def test_no_question_taken_from_calibration():
    calibration = [
        json.loads(line)["question"]
        for line in CALIBRATION.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for row in ROWS:
        for cal in calibration:
            assert normalize_text(row["question"]) != normalize_text(cal), row["id"]
            assert jaccard(row["question"], cal) <= SIMILARITY_MAX, (row["id"], cal)


def test_expected_documents_exist_in_raw():
    for row in ANSWERABLE:
        for doc in expected_documents(row):
            assert (RAW / doc).is_file(), (row["id"], doc)


def test_pages_only_for_the_pdf():
    for row in ANSWERABLE:
        docs = expected_documents(row)
        if row["expected_page"] is not None:
            assert BROCHURE in docs, row["id"]
        if docs == [BROCHURE]:
            assert row["expected_page"] is not None, row["id"]


def test_at_least_12_questions_on_the_brochure():
    assert sum(BROCHURE in expected_documents(r) for r in ANSWERABLE) >= 12


def test_several_documents_are_covered():
    covered = {doc for r in ANSWERABLE for doc in expected_documents(r)}
    assert len(covered) >= 6


def test_style_quotas():
    styles = Counter(r.get("style", "normal") for r in ANSWERABLE)
    assert styles["faute"] >= 5
    assert styles["paraphrase"] >= 5


def test_category_quotas():
    categories = Counter(r["category"] for r in ANSWERABLE)
    assert len(categories) >= 3
    assert all(n >= 5 for n in categories.values()), categories
    assert max(categories.values()) <= len(ANSWERABLE) // 2, categories


def test_unanswerable_split_5_off_topic_5_traps():
    assert Counter(r["category"] for r in UNANSWERABLE) == {"hors_sujet": 5, "piege": 5}


@pytest.mark.parametrize("row", ANSWERABLE, ids=[r["id"] for r in ANSWERABLE])
def test_expected_answer_is_found_in_the_document(row):
    answer = normalize_text(row["expected_answer"])
    for doc in expected_documents(row):
        if doc.lower().endswith(".pdf"):
            text = pdf_page_text(doc, row["expected_page"])
            where = f"{doc} p.{row['expected_page']}"
        else:
            text = txt_text(doc)
            where = doc
        assert answer in text, f"{row['id']} : « {row['expected_answer']} » absente de {where}"
