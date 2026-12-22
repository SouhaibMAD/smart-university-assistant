"""Calibre MIN_SCORE à partir de data/eval/calibration.jsonl.

Usage (depuis backend/, db allumée, corpus déjà ingéré) :
    $env:PYTHONPATH="."
    python ..\\scripts\\calibrate_min_score.py

Format JSONL :
{
    "id": "c01",
    "question": "...",
    "answerable": true,
    "category": "corpus|paraphrase|faute|hors_corpus|piege"
}
Le score mesuré est le cosinus du meilleur chunk (top-1), SANS filtre de seuil.
"""

import json
import statistics
import sys
from pathlib import Path

from app.db.session import SessionLocal
from app.services.retrieval import retrieve

DATA = Path(__file__).resolve().parent.parent / "data" / "eval" / "calibration.jsonl"


def load(path: Path) -> list[dict]:
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                sys.exit(f"Ligne {n} invalide : {exc}")
    return rows


def top1_score(db, question: str) -> tuple[float, str]:
    res = retrieve(db, question, top_k=1, min_score=0.0)
    if not res:
        return 0.0, "-"
    return res[0].score, f"{res[0].document_name} p.{res[0].page}"


def stats(label: str, values: list[float]) -> None:
    if not values:
        print(f"{label}: aucune valeur")
        return
    print(
        f"{label:<14} n={len(values):<3} min={min(values):.3f} "
        f"médiane={statistics.median(values):.3f} max={max(values):.3f}"
    )


def main() -> None:
    rows = load(DATA)
    ok_scores: list[float] = []
    ko_scores: list[float] = []
    print(f"{'id':<8}{'ans':<5}{'cat':<13}{'score':<8}top-1")
    with SessionLocal() as db:
        for r in rows:
            score, src = top1_score(db, r["question"])
            (ok_scores if r["answerable"] else ko_scores).append(score)
            flag = "oui" if r["answerable"] else "non"
            print(f"{r['id']:<8}{flag:<5}{r.get('category', ''):<13}{score:<8.3f}{src}")

    print()
    stats("avec réponse", ok_scores)
    stats("sans réponse", ko_scores)

    print(f"\n{'seuil':<8}{'refus correct':<16}{'faux refus':<12}")
    best = None
    t = 0.50
    while t <= 0.95:
        refus_ok = sum(s < t for s in ko_scores) / max(len(ko_scores), 1)
        faux = sum(s < t for s in ok_scores) / max(len(ok_scores), 1)
        print(f"{t:<8.2f}{refus_ok:<16.0%}{faux:<12.0%}")
        if faux == 0:
            best = t  # plus haut seuil sans aucun faux refus
        t = round(t + 0.01, 2)

    print()
    if best is None:
        print("Aucun seuil ne donne 0 % de faux refus dans 0.50-0.95 : vérifier chunks/questions.")
    else:
        overlap = ko_scores and max(ko_scores) >= min(ok_scores)
        print(f"Plus haut seuil à 0 % de faux refus : {best:.2f}")
        print(f"Seuils proposés pour Houda : {best - 0.03:.2f} / {best:.2f} / {best + 0.03:.2f}")
        if overlap:
            print(
                "ATTENTION : les distributions se chevauchent (un hors-corpus score >= "
                "un corpus). Le seuil seul ne suffit pas : le garde-fou 2 ([[NO_ANSWER]]) "
                "doit absorber le reste. Garder un seuil prudent (faux refus ~ 0 %)."
            )


if __name__ == "__main__":
    main()
