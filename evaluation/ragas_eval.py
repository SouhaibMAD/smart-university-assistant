"""Évaluation RAGAS du retrieval : l'« entraînement continu » (CT) du TP MLOps, adapté au RAG.

Le TP entraîne deux modèles, garde le meilleur et refuse le déploiement si son F1 < 0,90.
Notre système n'a pas de modèle entraîné : on évalue la CONFIGURATION du retrieval (taille des
chunks, top_k, seuil MIN_SCORE) avec RAGAS, on garde la meilleure et on bloque le pipeline si
elle ne respecte pas les seuils. La configuration retenue est écrite dans rag_config.json,
l'artefact transmis aux jobs suivants (l'équivalent de model.joblib).

Métriques RAGAS utilisées, SANS LLM juge (déterministes, aucun appel à Groq, donc possibles en CI) :
- IDBasedContextRecall    = part des passages de référence présents dans les passages retrouvés ;
- IDBasedContextPrecision = part des passages retrouvés (distincts) qui sont des références.
  Avec une seule page de référence par question, la précision est plafonnée (1/3 si les 3
  passages viennent de 3 pages différentes) : elle sert à COMPARER les configurations.
Identifiant d'un passage : « document#p<page> » pour un PDF, « document » pour un TXT (non paginé),
comparé à expected_document / expected_page du jeu de questions.

Les passages « retrouvés » sont ceux que l'application donnerait au LLM : les top_k premiers
parmi les 10 enregistrés par run_eval (colonne top10), dont le score >= min_score. Aucun passage
retenu = refus par le seuil : précision 0 et rappel 0 pour une question qui avait une réponse.

Les 10 questions sans réponse n'ont pas de passage de référence : RAGAS ne s'y applique pas.
Elles sont couvertes par le taux de refus par le seuil (gate_correct_refusal_rate), rapporté ici.

Usage (depuis la racine du dépôt ; aucune base, aucun modèle, aucun réseau) :
    python -m evaluation.ragas_eval                          # toutes les configurations
    python -m evaluation.ragas_eval --results-dir DIR --config cs1000_k5_ms0.80 \
        --output rag_config.json                             # ce que fait le job « evaluation »
Seuils : --min-recall, --min-precision, --max-false-refusal (ou variables d'environnement
RAGAS_MIN_RECALL, RAGAS_MIN_PRECISION, RAGAS_MAX_FALSE_REFUSAL, utiles pour la partie 11 du TP).
Code de sortie 1 si aucune configuration ne passe la porte de validation.
"""

import argparse
import csv
import json
import logging
import math
import os
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

from evaluation import report

log = logging.getLogger("evaluation.ragas")

# Seuils par défaut de la porte de validation, calibrés sur les 9 exécutions du 17/12/2026 :
# avec MIN_SCORE = 0,80, rappel entre 0,85 et 0,925, précision entre 0,265 et 0,504, aucun faux
# refus par le seuil. Le rappel ID correspond au Hit@top_k strict déjà mesuré par metrics.py.
DEFAULT_MIN_RECALL = 0.85
DEFAULT_MIN_PRECISION = 0.25
DEFAULT_MAX_FALSE_REFUSAL = 0.0

SUMMARY_COLUMNS = (
    "config_id",
    "chunk_size",
    "top_k",
    "min_score",
    "run",
    "n_samples",
    "context_recall",
    "context_precision",
    "false_refusal_rate",
    "unanswerable_refusal_rate",
    "passed",
)


# ---------------------------------------------------------------- fonctions pures
def context_id(document: str, page: int | None) -> str:
    """Identifiant d'un passage pour RAGAS : la page ne compte que pour un document paginé."""
    return f"{document}#p{page}" if page is not None else document


def reference_ids(expected_document, expected_page: int | None) -> list[str]:
    """Identifiants de référence d'une question (expected_document : chaîne, liste ou JSON)."""
    docs = expected_document
    if isinstance(docs, str) and docs.startswith("["):
        docs = json.loads(docs)
    if isinstance(docs, str):
        docs = [docs] if docs else []
    if not docs:
        return []
    ids = []
    for doc in docs:
        paginated = expected_page is not None and doc.lower().endswith(".pdf")
        ids.append(context_id(doc, expected_page if paginated else None))
    return ids


def retrieved_ids(top10, top_k: int, min_score: float) -> list[str]:
    """Passages donnés au LLM par l'application : top_k premiers, score >= min_score."""
    passages = json.loads(top10) if isinstance(top10, str) else (top10 or [])
    return [
        context_id(p["document"], p["page"])
        for p in passages[:top_k]
        if p["score"] is not None and p["score"] >= min_score
    ]


def build_samples(rows: list[dict], top_k: int, min_score: float) -> list[dict]:
    """Un échantillon RAGAS (dict) par question avec réponse."""
    samples = []
    for r in rows:
        if not r["answerable"]:
            continue
        samples.append(
            {
                "id": r["id"],
                "user_input": r["question"],
                "retrieved_context_ids": retrieved_ids(r["top10"], top_k, min_score),
                "reference_context_ids": reference_ids(r["expected_document"], r["expected_page"]),
            }
        )
    return samples


def check_complete(rows: list[dict], n_expected: int | None) -> None:
    """Refuse des résultats incomplets : une porte de validation ne décide pas sur des trous."""
    if n_expected is not None and len(rows) != n_expected:
        raise ValueError(f"{len(rows)} lignes au lieu de {n_expected}")
    missing = [r["id"] for r in rows if r.get("top10") in (None, "", "[]")]
    if missing:
        raise ValueError(f"retrieval non mesuré pour {missing[:5]}")


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def below_threshold_rate(rows: list[dict], min_score: float) -> float | None:
    """Part des questions dont le meilleur passage est sous le seuil (refus sans appel au LLM)."""
    scores = [r["top1_score"] for r in rows if r["top1_score"] is not None]
    return sum(s < min_score for s in scores) / len(scores) if scores else None


def gate_failures(summary: dict, thresholds: dict) -> list[str]:
    """Raisons d'échec de la porte de validation (liste vide = configuration acceptée)."""
    failures = []
    recall, precision = summary["context_recall"], summary["context_precision"]
    false_refusal = summary["false_refusal_rate"]
    if recall is None or recall < thresholds["min_recall"]:
        failures.append(f"rappel du contexte {recall} < {thresholds['min_recall']}")
    if precision is None or precision < thresholds["min_precision"]:
        failures.append(f"précision du contexte {precision} < {thresholds['min_precision']}")
    if false_refusal is None or false_refusal > thresholds["max_false_refusal"]:
        failures.append(
            f"faux refus par le seuil {false_refusal} > {thresholds['max_false_refusal']}"
        )
    return failures


def select_best(summaries: list[dict]) -> dict | None:
    """Meilleure configuration acceptée : rappel, puis précision, puis refus des hors corpus.

    Les répétitions (run2...) mesurent la variabilité ; elles ne sont pas candidates.
    """
    candidates = [s for s in summaries if s["passed"] and s["run"] in (None, "", "run1")]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda s: (
            s["context_recall"],
            s["context_precision"],
            s["unanswerable_refusal_rate"] or 0.0,
        ),
    )


# ---------------------------------------------------------------- RAGAS
def score_samples(samples: list[dict]) -> list[dict]:
    """Calcule IDBasedContextPrecision et IDBasedContextRecall avec RAGAS, question par question."""
    with warnings.catch_warnings():
        # ragas 0.4 annonce le déplacement de ces métriques (sans équivalent pour l'instant)
        warnings.simplefilter("ignore", DeprecationWarning)
        from ragas import SingleTurnSample
        from ragas.metrics import IDBasedContextPrecision, IDBasedContextRecall

        precision_metric = IDBasedContextPrecision()
        recall_metric = IDBasedContextRecall()
        scored = []
        for s in samples:
            sample = SingleTurnSample(
                user_input=s["user_input"],
                retrieved_context_ids=s["retrieved_context_ids"],
                reference_context_ids=s["reference_context_ids"],
            )
            if s["retrieved_context_ids"]:
                precision = float(precision_metric.single_turn_score(sample))
            else:
                precision = 0.0  # refus par le seuil : aucun contexte (RAGAS renverrait NaN)
            recall = float(recall_metric.single_turn_score(sample))
            if math.isnan(recall):
                recall = 0.0
            scored.append({**s, "context_precision": precision, "context_recall": recall})
    return scored


def evaluate_config(cid: str, results_dir: Path, thresholds: dict) -> tuple[dict, list[dict]]:
    """Synthèse RAGAS d'une configuration et détail par question."""
    cfg = report.parse_config_id(cid)
    meta = report.read_json(report.meta_path(cid, results_dir)) or {}
    rows = report.read_results(report.results_path(cid, results_dir))
    check_complete(rows, meta.get("n_questions"))
    scored = score_samples(build_samples(rows, cfg["top_k"], cfg["min_score"]))
    summary = {
        "config_id": cid,
        "chunk_size": cfg["chunk_size"],
        "top_k": cfg["top_k"],
        "min_score": cfg["min_score"],
        "run": cfg["run"],
        "n_samples": len(scored),
        "context_recall": mean([s["context_recall"] for s in scored]),
        "context_precision": mean([s["context_precision"] for s in scored]),
        "false_refusal_rate": below_threshold_rate(
            [r for r in rows if r["answerable"]], cfg["min_score"]
        ),
        "unanswerable_refusal_rate": below_threshold_rate(
            [r for r in rows if not r["answerable"]], cfg["min_score"]
        ),
    }
    summary["failures"] = gate_failures(summary, thresholds)
    summary["passed"] = not summary["failures"]
    summary["chunk_overlap"] = meta.get("chunk_overlap")
    summary["embedding_model"] = meta.get("embedding_model")
    return summary, scored


# ---------------------------------------------------------------- sorties
def _fmt(value, pct: bool = False) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.1f} %" if pct else f"{value:.3f}"


def summary_markdown(summaries: list[dict], best: dict | None, thresholds: dict) -> str:
    lines = [
        "### RAGAS : qualité du contexte retrouvé (sans LLM juge)",
        "",
        f"Porte de validation : rappel >= {thresholds['min_recall']}, "
        f"précision >= {thresholds['min_precision']}, "
        f"faux refus par le seuil <= {thresholds['max_false_refusal']}.",
        "",
        "| Configuration | Rappel du contexte | Précision du contexte | Faux refus (seuil) "
        "| Refus hors corpus (seuil) | Porte |",
        "|---|---|---|---|---|---|",
    ]
    for s in summaries:
        mark = "OK" if s["passed"] else "ÉCHEC"
        lines.append(
            f"| `{s['config_id']}` | {_fmt(s['context_recall'])} "
            f"| {_fmt(s['context_precision'])} | {_fmt(s['false_refusal_rate'], True)} "
            f"| {_fmt(s['unanswerable_refusal_rate'], True)} | {mark} |"
        )
    lines.append("")
    lines.append(
        f"Configuration retenue : `{best['config_id']}`."
        if best
        else "Aucune configuration ne passe la porte de validation."
    )
    return "\n".join(lines) + "\n"


def write_outputs(summaries, details, best, thresholds, out_dir: Path, config_path: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "ragas_summary.csv", "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=SUMMARY_COLUMNS, extrasaction="ignore", lineterminator="\n"
        )
        writer.writeheader()
        for s in summaries:
            writer.writerow({k: "" if s.get(k) is None else s[k] for k in SUMMARY_COLUMNS})
    (out_dir / "ragas_summary.md").write_text(
        summary_markdown(summaries, best, thresholds), encoding="utf-8"
    )
    with open(out_dir / "ragas_details.csv", "w", encoding="utf-8", newline="") as fh:
        fields = [
            "config_id",
            "id",
            "context_recall",
            "context_precision",
            "retrieved_context_ids",
            "reference_context_ids",
        ]
        writer = csv.DictWriter(fh, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for cid, rows in details.items():
            for r in rows:
                writer.writerow(
                    {
                        "config_id": cid,
                        "id": r["id"],
                        "context_recall": r["context_recall"],
                        "context_precision": round(r["context_precision"], 4),
                        "retrieved_context_ids": json.dumps(
                            r["retrieved_context_ids"], ensure_ascii=False
                        ),
                        "reference_context_ids": json.dumps(
                            r["reference_context_ids"], ensure_ascii=False
                        ),
                    }
                )
    if best and config_path:
        from importlib.metadata import version

        config = {
            "selected_config": best["config_id"],
            "chunk_size": best["chunk_size"],
            "chunk_overlap": best["chunk_overlap"],
            "top_k": best["top_k"],
            "min_score": best["min_score"],
            "embedding_model": best["embedding_model"],
            "metrics": {
                "ragas_id_based_context_recall": round(best["context_recall"], 4),
                "ragas_id_based_context_precision": round(best["context_precision"], 4),
                "false_refusal_rate": best["false_refusal_rate"],
                "unanswerable_refusal_rate": best["unanswerable_refusal_rate"],
                "n_samples": best["n_samples"],
            },
            "thresholds": thresholds,
            "ragas_version": version("ragas"),
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


# ---------------------------------------------------------------- ligne de commande
def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name, "").strip()
    return float(value) if value else default


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Évaluation RAGAS et porte de validation.")
    parser.add_argument("--results-dir", type=Path, default=report.RESULTS_DIR)
    parser.add_argument(
        "--config",
        action="append",
        dest="configs",
        metavar="CONFIG_ID",
        help="configuration(s) à évaluer (défaut : toutes celles du dossier)",
    )
    parser.add_argument(
        "--min-recall", type=float, default=_env_float("RAGAS_MIN_RECALL", DEFAULT_MIN_RECALL)
    )
    parser.add_argument(
        "--min-precision",
        type=float,
        default=_env_float("RAGAS_MIN_PRECISION", DEFAULT_MIN_PRECISION),
    )
    parser.add_argument(
        "--max-false-refusal",
        type=float,
        default=_env_float("RAGAS_MAX_FALSE_REFUSAL", DEFAULT_MAX_FALSE_REFUSAL),
    )
    parser.add_argument(
        "--output",
        type=Path,
        metavar="rag_config.json",
        help="écrit la configuration retenue (artefact de la CI) ; "
        "sans cette option, seules les synthèses sont écrites",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = build_parser().parse_args(argv)
    thresholds = {
        "min_recall": args.min_recall,
        "min_precision": args.min_precision,
        "max_false_refusal": args.max_false_refusal,
    }
    configs = args.configs or report.list_configs(args.results_dir)
    if not configs:
        log.error("Aucun résultat dans %s (lancer run_eval d'abord).", args.results_dir)
        return 1

    summaries, details = [], {}
    for cid in configs:
        try:
            summary, scored = evaluate_config(cid, args.results_dir, thresholds)
        except (FileNotFoundError, ValueError) as exc:
            log.error("%s : résultats inutilisables (%s).", cid, exc)
            return 1
        summaries.append(summary)
        details[cid] = scored
        log.info(
            "%s : rappel %.3f, précision %.3f, faux refus %s -> %s%s",
            cid,
            summary["context_recall"],
            summary["context_precision"],
            _fmt(summary["false_refusal_rate"], True),
            "OK" if summary["passed"] else "ÉCHEC",
            "" if summary["passed"] else f" ({'; '.join(summary['failures'])})",
        )

    best = select_best(summaries)
    write_outputs(summaries, details, best, thresholds, args.results_dir, args.output)
    if best is None:
        log.error("Validation RAGAS : ÉCHEC, aucune configuration ne passe la porte.")
        return 1
    log.info(
        "Validation RAGAS : OK, configuration retenue %s%s",
        best["config_id"],
        f" -> {args.output}" if args.output else "",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
