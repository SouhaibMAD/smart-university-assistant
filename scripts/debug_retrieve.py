"""Affiche le top-k du retrieval (sans seuil) pour des questions passées en argument.

Usage (depuis backend/, db allumée) :
    $env:PYTHONPATH="."
    python ..\\scripts\\debug_retrieve.py "ma question 1" "ma question 2"
"""

import sys

from app.db.session import SessionLocal
from app.services.retrieval import retrieve

TOP_K = 20


def main() -> None:
    questions = sys.argv[1:]
    if not questions:
        sys.exit('Usage : python ..\\scripts\\debug_retrieve.py "question" ["question" ...]')

    with SessionLocal() as db:
        for q in questions:
            print(f"\n=== {q}")
            for rank, c in enumerate(retrieve(db, q, top_k=TOP_K, min_score=0.0), 1):
                extrait = c.content[:110].replace("\n", " ")
                print(f"{rank}. {c.score:.3f}  {c.document_name} p.{c.page}  | {extrait}")


if __name__ == "__main__":
    main()
