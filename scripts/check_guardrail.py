"""T6 : passe calibration.jsonl dans answer_question avec le vrai LLM Groq.

Usage (depuis backend/, db allumée, GROQ_API_KEY dans backend/.env) :
    $env:PYTHONPATH="."
    python ..\\scripts\\check_guardrail.py
Coût : 1 appel Groq par question qui passe le seuil (max 30).
"""
import json
import time
from pathlib import Path

from app.db.session import SessionLocal
from app.services.rag import answer_question

DATA = Path(__file__).resolve().parent.parent / "data" / "eval" / "calibration.jsonl"


def main() -> None:
    rows = [json.loads(line) 
            for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    faux_refus, faux_reponses, sans_citation = [], [], []
    n_ok = n_ko = n_cite = n_answered = 0

    with SessionLocal() as db:
        for r in rows:
            t0 = time.perf_counter()
            res = answer_question(db, r["question"], [])
            ms = int((time.perf_counter() - t0) * 1000)
            attendu = r["answerable"]
            n_ok += attendu
            n_ko += not attendu

            statut = "OK " if res.answered == attendu else "ERR"
            print(f"{statut} {r['id']} {r['category']:<12} answered={res.answered!s:<5} {ms} ms")

            if attendu and not res.answered:
                faux_refus.append(r["id"])
            if not attendu and res.answered:
                faux_reponses.append(r["id"])
                print(f"     >>> RÉPONSE SUSPECTE : {res.answer[:300]}")
            if res.answered:
                n_answered += 1
                if "Source" in res.answer:
                    n_cite += 1
                else:
                    sans_citation.append(r["id"])
            time.sleep(1)  # ménage le rate limit Groq

    print("\n--- Bilan ---")
    print(f"Refus correct : {n_ko - len(faux_reponses)}/{n_ko}  \
          (réponses suspectes : {faux_reponses})")
    print(f"Faux refus    : {len(faux_refus)}/{n_ok}  ({faux_refus})")
    print(
        f"Citations '(Source : ...)' dans les réponses données : {n_cite}/{n_answered}  \
            (manquantes : {sans_citation})")


if __name__ == "__main__":
    main()
