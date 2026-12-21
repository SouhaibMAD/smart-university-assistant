"""Validation automatique des résultats JMeter (adapté de la partie 5 du TP).

JMeter produit les mesures, mais un temps de réponse trop long ne le fait pas échouer.
Ce script lit results.jtl et transforme les mesures en décision : OK ou ÉCHEC.

Usage :
    python performance/check_results.py            # lit results.jtl
    python performance/check_results.py autre.jtl
"""

import csv
import math
import os
import sys

# Taux d'erreur maximum autorisé (même critère que le TP).
MAX_ERROR_RATE = 0.01

# P95 maximum par route, en millisecondes.
# Le TP fixe 500 ms pour /predict (un petit modèle scikit-learn).
# Ici, certaines routes font plus de travail : on fixe un seuil par route.
# À ajuster après la première mesure, et à justifier dans le README.
P95_LIMITS_MS = {
    "POST /auth/login": 1500,  # bcrypt est volontairement lent (sécurité)
    "GET /auth/me": 500,
    "GET /conversations": 500,
    "GET /health/db": 500,
    "POST /chat (hors corpus)": 3000,  # embedding + recherche pgvector, sans LLM
    "POST /auth/login (LLM)": 1500,
    "POST /chat (LLM)": 15000,  # appel au LLM Groq (latence médiane mesurée : 6,8 s)
}
DEFAULT_P95_MS = 500

# Partie 11 du TP : PERF_P95_OVERRIDE_MS=10 impose un seuil impossible à toutes les routes,
# pour montrer que la validation bloque bien le pipeline. Vide = seuils normaux.
OVERRIDE_MS = os.environ.get("PERF_P95_OVERRIDE_MS", "").strip()
if OVERRIDE_MS:
    P95_LIMITS_MS = dict.fromkeys(P95_LIMITS_MS, int(OVERRIDE_MS))
    DEFAULT_P95_MS = int(OVERRIDE_MS)


def p95(times: list[int]) -> int:
    ordered = sorted(times)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def main(path: str) -> int:
    with open(path, encoding="utf-8") as file:
        rows = [row for row in csv.DictReader(file) if not row["label"].startswith("setUp")]

    if not rows:
        print("Aucun résultat JMeter dans", path)
        return 1

    by_label: dict[str, list[dict]] = {}
    for row in rows:
        by_label.setdefault(row["label"], []).append(row)

    if OVERRIDE_MS:
        print(f"Seuil P95 forcé à {OVERRIDE_MS} ms (PERF_P95_OVERRIDE_MS)\n")

    failed = False
    header = f"{'Route':<28}{'Requêtes':>9}{'Erreurs':>9}{'Moyenne':>10}{'P95':>9}"
    print(f"{header}{'Seuil P95':>11}  Statut")
    for label, items in by_label.items():
        times = [int(r["elapsed"]) for r in items]
        errors = sum(r["success"].lower() != "true" for r in items)
        error_rate = errors / len(items)
        value = p95(times)
        limit = P95_LIMITS_MS.get(label, DEFAULT_P95_MS)
        ok = error_rate <= MAX_ERROR_RATE and value <= limit
        failed = failed or not ok
        print(
            f"{label:<28}{len(items):>9}{error_rate:>8.1%}{sum(times) / len(times):>8.0f}ms"
            f"{value:>7}ms{limit:>9}ms  {'OK' if ok else 'ÉCHEC'}"
        )

    total_errors = sum(r["success"].lower() != "true" for r in rows)
    global_rate = total_errors / len(rows)
    print(f"\nTotal : {len(rows)} requêtes, taux d'erreur global {global_rate:.2%}")

    if failed or global_rate > MAX_ERROR_RATE:
        print("Validation des performances : ÉCHEC")
        return 1
    print("Validation des performances : OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "results.jtl"))
