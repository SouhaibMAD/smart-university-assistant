"""Lecture et validation du jeu de questions d'évaluation (format JSONL).

Bibliothèque standard uniquement : ce module est importé par la CI (sans torch ni modèle).

Une ligne = une question :
    {"id": "q001", "question": "...", "answerable": true,
     "expected_document": "fichier.pdf" | ["a.txt", "b.pdf"] | null,
     "expected_page": 4 | null, "expected_answer": "..." | null,
     "category": "...", "style": "normal" | "faute" | "paraphrase"}
"""

import json
import re
import unicodedata
from pathlib import Path

REQUIRED_FIELDS = (
    "id",
    "question",
    "answerable",
    "expected_document",
    "expected_page",
    "expected_answer",
    "category",
)
STYLES = ("normal", "faute", "paraphrase")
EXPECTED_ANSWERABLE = 40
EXPECTED_UNANSWERABLE = 10


class DatasetError(ValueError):
    """Le fichier de questions est invalide (le message dit quelle ligne et pourquoi)."""


def expected_documents(question: dict) -> list[str]:
    """Renvoie `expected_document` sous forme de liste (chaîne seule, liste ou null)."""
    value = question.get("expected_document")
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)


def normalize_text(text: str) -> str:
    """Normalise un texte pour comparer une réponse attendue au document.

    Minuscules, ligatures décomposées (NFKC), apostrophes typographiques ramenées à « ' »,
    césures de fin de ligne recollées (« mé-\\ncanique » -> « mécanique »), espaces unifiés.
    """
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u00a0", " ")
    text = re.sub(r"-\s*\n\s*", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def _check_answerable(n: int, row: dict) -> None:
    """Contrôles propres à une question avec réponse."""
    docs = expected_documents(row)
    if not docs or not all(isinstance(d, str) and d for d in docs):
        raise DatasetError(f"Ligne {n} ({row['id']}) : expected_document manquant.")
    if not isinstance(row["expected_answer"], str) or not row["expected_answer"].strip():
        raise DatasetError(f"Ligne {n} ({row['id']}) : expected_answer manquant.")
    page = row["expected_page"]
    if page is not None and (not isinstance(page, int) or isinstance(page, bool) or page < 1):
        raise DatasetError(f"Ligne {n} ({row['id']}) : expected_page doit être un entier >= 1.")


def _check_unanswerable(n: int, row: dict) -> None:
    """Une question sans réponse n'a ni document, ni page, ni réponse attendus."""
    for field in ("expected_document", "expected_page", "expected_answer"):
        if row[field] is not None:
            raise DatasetError(f"Ligne {n} ({row['id']}) : {field} doit être null.")


def validate_row(n: int, row: object) -> dict:
    """Vérifie une ligne déjà décodée ; lève DatasetError si elle est invalide."""
    if not isinstance(row, dict):
        raise DatasetError(f"Ligne {n} : un objet JSON est attendu.")
    missing = [field for field in REQUIRED_FIELDS if field not in row]
    if missing:
        raise DatasetError(f"Ligne {n} : champ(s) manquant(s) : {', '.join(missing)}.")
    if not isinstance(row["id"], str) or not row["id"]:
        raise DatasetError(f"Ligne {n} : id invalide.")
    if not isinstance(row["question"], str) or not row["question"].strip():
        raise DatasetError(f"Ligne {n} ({row['id']}) : question vide.")
    if not isinstance(row["answerable"], bool):
        raise DatasetError(f"Ligne {n} ({row['id']}) : answerable doit être true ou false.")
    if row.get("style", "normal") not in STYLES:
        raise DatasetError(f"Ligne {n} ({row['id']}) : style inconnu ({row.get('style')}).")
    if row["answerable"]:
        _check_answerable(n, row)
    else:
        _check_unanswerable(n, row)
    return row


def parse_lines(lines: list[str], check_counts: bool = True) -> list[dict]:
    """Décode et valide des lignes JSONL (lignes vides ignorées).

    check_counts=True impose le décompte du jeu officiel : 40 questions avec réponse, 10 sans.
    """
    rows: list[dict] = []
    seen: set[str] = set()
    for n, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            decoded = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"Ligne {n} : JSON invalide ({exc.msg}).") from exc
        row = validate_row(n, decoded)
        if row["id"] in seen:
            raise DatasetError(f"Ligne {n} : id en double ({row['id']}).")
        seen.add(row["id"])
        rows.append(row)

    if check_counts:
        n_yes = sum(1 for r in rows if r["answerable"])
        n_no = len(rows) - n_yes
        if (n_yes, n_no) != (EXPECTED_ANSWERABLE, EXPECTED_UNANSWERABLE):
            raise DatasetError(
                f"Décompte incorrect : {n_yes} avec réponse / {n_no} sans réponse "
                f"(attendu {EXPECTED_ANSWERABLE} / {EXPECTED_UNANSWERABLE})."
            )
    return rows


def load_questions(path: Path, check_counts: bool = True) -> list[dict]:
    """Lit et valide un fichier JSONL de questions."""
    return parse_lines(Path(path).read_text(encoding="utf-8").splitlines(), check_counts)
