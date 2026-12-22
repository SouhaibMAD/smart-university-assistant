"""Tests du lecteur de jeu de questions (evaluation/dataset.py) : sans base, sans modèle."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]  # dépôt (hôte, CI) ou « / » (conteneur)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.dataset import (  # noqa: E402
    DatasetError,
    expected_documents,
    normalize_text,
    parse_lines,
)


def answerable(i: int, **overrides) -> dict:
    row = {
        "id": f"q{i:03d}",
        "question": f"Question {i} ?",
        "answerable": True,
        "expected_document": "doc.txt",
        "expected_page": None,
        "expected_answer": "réponse",
        "category": "cursus",
        "style": "normal",
    }
    row.update(overrides)
    return row


def unanswerable(i: int) -> dict:
    return {
        "id": f"q{i:03d}",
        "question": f"Question hors corpus {i} ?",
        "answerable": False,
        "expected_document": None,
        "expected_page": None,
        "expected_answer": None,
        "category": "hors_sujet",
    }


def valid_lines() -> list[str]:
    rows = [answerable(i) for i in range(1, 41)] + [unanswerable(i) for i in range(41, 51)]
    return [json.dumps(r, ensure_ascii=False) for r in rows]


def test_valid_dataset_is_parsed():
    rows = parse_lines(valid_lines())
    assert len(rows) == 50
    assert rows[0]["id"] == "q001"
    assert sum(r["answerable"] for r in rows) == 40


def test_blank_lines_are_ignored():
    lines = valid_lines()
    lines.insert(3, "   ")
    assert len(parse_lines(lines)) == 50


def test_broken_json_is_rejected_with_line_number():
    lines = valid_lines()
    lines[4] = '{"id": "q005", "question": '
    with pytest.raises(DatasetError, match="Ligne 5"):
        parse_lines(lines)


def test_missing_field_is_rejected():
    lines = valid_lines()
    row = answerable(2)
    del row["category"]
    lines[1] = json.dumps(row)
    with pytest.raises(DatasetError, match="category"):
        parse_lines(lines)


def test_duplicate_id_is_rejected():
    lines = valid_lines()
    lines[1] = json.dumps(answerable(1))
    with pytest.raises(DatasetError, match="double"):
        parse_lines(lines)


def test_wrong_count_is_rejected():
    lines = valid_lines()[:-1]  # 40 / 9
    with pytest.raises(DatasetError, match="Décompte"):
        parse_lines(lines)


def test_count_check_can_be_disabled():
    assert len(parse_lines(valid_lines()[:3], check_counts=False)) == 3


def test_unanswerable_with_document_is_rejected():
    lines = valid_lines()
    row = unanswerable(41)
    row["expected_document"] = "doc.txt"
    lines[40] = json.dumps(row)
    with pytest.raises(DatasetError, match="null"):
        parse_lines(lines)


def test_answerable_without_answer_is_rejected():
    lines = valid_lines()
    lines[0] = json.dumps(answerable(1, expected_answer=""))
    with pytest.raises(DatasetError, match="expected_answer"):
        parse_lines(lines)


def test_invalid_page_and_style_are_rejected():
    lines = valid_lines()
    lines[0] = json.dumps(answerable(1, expected_page=0))
    with pytest.raises(DatasetError, match="expected_page"):
        parse_lines(lines)
    lines = valid_lines()
    lines[0] = json.dumps(answerable(1, style="argot"))
    with pytest.raises(DatasetError, match="style"):
        parse_lines(lines)


def test_expected_documents_accepts_string_list_and_null():
    assert expected_documents({"expected_document": "a.pdf"}) == ["a.pdf"]
    assert expected_documents({"expected_document": ["a.txt", "b.pdf"]}) == ["a.txt", "b.pdf"]
    assert expected_documents({"expected_document": None}) == []


def test_normalize_text_unifies_case_spaces_hyphenation_and_apostrophes():
    raw = "L\u2019EMSI  forme à la mé-\ncanique\n\tet aux ﬁnances"
    assert normalize_text(raw) == "l'emsi forme à la mécanique et aux finances"
