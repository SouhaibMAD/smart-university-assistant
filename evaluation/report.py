"""Fichiers dérivés de l'évaluation, calculés UNIQUEMENT à partir des résultats bruts enregistrés.

Bibliothèque standard uniquement : aucun réseau, aucune base, aucun modèle. Relancer ces fonctions
sur les mêmes résultats bruts redonne exactement les mêmes fichiers (c'est ce que fait --report).

Fichiers lus dans evaluation/results/ :
    results_<config>.csv            une ligne par question (écrit par run_eval)
    meta_<config>.json              configuration effective, nombre de chunks, date, modèles
    manual_review_<config>_scores.json   fidélité / exactitude (après annotation humaine)
Fichiers écrits : summary.csv, summary.json, summary.md, manual_review_<config>.csv.
"""

import csv
import json
import random
import re
from pathlib import Path

from evaluation import metrics

RESULTS_DIR = Path(__file__).resolve().parent / "results"
REFERENCE = "cs1000_k5_ms0.80"
REVIEW_SEED = 42
REVIEW_SIZE = 20
REVIEW_COLUMNS = (
    "id",
    "question",
    "expected_answer",
    "generated_answer",
    "faithful",
    "correct",
    "notes",
)
RESULT_COLUMNS = (
    "id",
    "question",
    "answerable",
    "category",
    "style",
    "expected_document",
    "expected_page",
    "rank_strict",
    "rank_doc",
    "top1_score",
    "top1_document",
    "top1_page",
    "answered",
    "refusal_cause",
    "answer",
    "sources",
    "latency_ms",
    "status",
    "outcome",
    "llm_called",
    "top10",
    "error_message",
)
SUMMARY_COLUMNS = (
    "config_id",
    "chunk_size",
    "top_k",
    "min_score",
    "run",
    "n_chunks",
    "n_answerable",
    "n_unanswerable",
    "n_errors",
    "complete",
    "hit1_strict",
    "hit3_strict",
    "hit5_strict",
    "hit1_doc",
    "hit3_doc",
    "hit5_doc",
    "mrr_strict",
    "mrr_doc",
    "correct_refusal_rate",
    "false_refusal_rate",
    "refusals_by_threshold",
    "refusals_by_llm",
    "gate_correct_refusal_rate",
    "gate_false_refusal_rate",
    "latency_median_ms",
    "latency_p95_ms",
    "latency_llm_median_ms",
    "n_manual_review",
    "faithful_rate",
    "correct_rate",
)
CONFIG_RE = re.compile(r"^cs(\d+)_k(\d+)_ms(\d+\.\d+)(?:_(\w+))?$")
# Ordre d'affichage : le plan d'expériences de la mission
PLAN_ORDER = [
    "cs500_k3_ms0.80",
    "cs500_k5_ms0.80",
    "cs1000_k3_ms0.80",
    "cs1000_k5_ms0.80",
    "cs1500_k3_ms0.80",
    "cs1500_k5_ms0.80",
    "cs1000_k5_ms0.77",
    "cs1000_k5_ms0.83",
    "cs1000_k5_ms0.80_run2",
]


class ReviewFileError(ValueError):
    """Le fichier d'annotation manuelle est incomplet ou mal rempli."""


# ---------------------------------------------------------------- identifiants de configuration
def config_id(chunk_size: int, top_k: int, min_score: float, run: str | None = None) -> str:
    """Nom d'une configuration, par exemple cs1000_k5_ms0.80 ou cs1000_k5_ms0.80_run2."""
    base = f"cs{chunk_size}_k{top_k}_ms{min_score:.2f}"
    return f"{base}_{run}" if run else base


def parse_config_id(cid: str) -> dict:
    """Inverse de config_id : {"chunk_size", "top_k", "min_score", "run"}."""
    match = CONFIG_RE.match(cid)
    if not match:
        raise ValueError(f"Identifiant de configuration invalide : {cid}")
    chunk, k, ms, run = match.groups()
    return {"chunk_size": int(chunk), "top_k": int(k), "min_score": float(ms), "run": run or "run1"}


# ---------------------------------------------------------------- lecture / écriture CSV
def _bool(value: str) -> bool | None:
    return {"true": True, "false": False}.get(value)


def _int(value: str) -> int | None:
    return int(value) if value not in ("", None) else None


def _float(value: str) -> float | None:
    return float(value) if value not in ("", None) else None


def cell(value) -> str:
    """Valeur Python -> texte de cellule CSV (booléens en true/false, None en vide)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.4f}"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def results_path(cid: str, results_dir: Path = RESULTS_DIR) -> Path:
    return results_dir / f"results_{cid}.csv"


def meta_path(cid: str, results_dir: Path = RESULTS_DIR) -> Path:
    return results_dir / f"meta_{cid}.json"


def read_results(path: Path) -> list[dict]:
    """Lit un results_<config>.csv et convertit les colonnes typées."""
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["answerable"] = _bool(r["answerable"])
        r["answered"] = _bool(r["answered"])
        r["llm_called"] = _bool(r.get("llm_called", ""))
        r["expected_page"] = _int(r["expected_page"])
        r["rank_strict"] = _int(r["rank_strict"])
        r["rank_doc"] = _int(r["rank_doc"])
        r["top1_score"] = _float(r["top1_score"])
        r["latency_ms"] = _int(r["latency_ms"])
    return rows


def write_results(path: Path, rows: list[dict]) -> None:
    """Réécrit tout le fichier (écriture dans un fichier temporaire puis remplacement)."""
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=RESULT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for r in rows:
            writer.writerow({col: cell(r.get(col)) for col in RESULT_COLUMNS})
    tmp.replace(path)


def read_json(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


# ---------------------------------------------------------------- synthèse d'une configuration
def summarize(cid: str, rows: list[dict], meta: dict | None, scores: dict | None) -> dict:
    """Calcule la ligne de synthèse d'une configuration à partir de ses lignes de résultats.

    Une erreur du fournisseur ne touche que la génération : le retrieval est mesuré AVANT l'appel
    au LLM. Hit@k et MRR portent donc sur toutes les questions avec réponse ; les taux de refus et
    les latences excluent les lignes en erreur (status = error), comptées dans n_errors.
    """
    cfg = parse_config_id(cid)
    valid = [r for r in rows if r["status"] != "error"]
    answerable = [r for r in valid if r["answerable"]]
    unanswerable = [r for r in valid if not r["answerable"]]
    retrieval_rows = [r for r in rows if r["answerable"]]
    strict = [r["rank_strict"] for r in retrieval_rows]
    doc = [r["rank_doc"] for r in retrieval_rows]
    latencies = [r["latency_ms"] for r in valid if r["latency_ms"] is not None]
    llm_latencies = [
        r["latency_ms"] for r in valid if r["llm_called"] and r["latency_ms"] is not None
    ]
    n_errors = len(rows) - len(valid)
    expected_total = (meta or {}).get("n_questions", len(rows))
    return {
        "config_id": cid,
        "chunk_size": cfg["chunk_size"],
        "top_k": cfg["top_k"],
        "min_score": cfg["min_score"],
        "run": cfg["run"],
        "n_chunks": (meta or {}).get("n_chunks"),
        "n_answerable": len(answerable),
        "n_unanswerable": len(unanswerable),
        "n_errors": n_errors,
        "complete": n_errors == 0 and len(rows) == expected_total,
        "hit1_strict": metrics.hit_at_k(strict, 1),
        "hit3_strict": metrics.hit_at_k(strict, 3),
        "hit5_strict": metrics.hit_at_k(strict, 5),
        "hit1_doc": metrics.hit_at_k(doc, 1),
        "hit3_doc": metrics.hit_at_k(doc, 3),
        "hit5_doc": metrics.hit_at_k(doc, 5),
        "mrr_strict": metrics.mean_reciprocal_rank(strict),
        "mrr_doc": metrics.mean_reciprocal_rank(doc),
        "correct_refusal_rate": metrics.correct_refusal_rate(valid),
        "false_refusal_rate": metrics.false_refusal_rate(valid),
        "refusals_by_threshold": sum(1 for r in valid if r["refusal_cause"] == "seuil"),
        "refusals_by_llm": sum(1 for r in valid if r["refusal_cause"] == "llm"),
        # filtre du seuil seul (sans LLM), sur toutes les lignes : top1_score < min_score
        "gate_correct_refusal_rate": metrics.below_threshold_rate(
            [r["top1_score"] for r in rows if not r["answerable"]], cfg["min_score"]
        ),
        "gate_false_refusal_rate": metrics.below_threshold_rate(
            [r["top1_score"] for r in rows if r["answerable"]], cfg["min_score"]
        ),
        "latency_median_ms": metrics.median(latencies),
        "latency_p95_ms": metrics.percentile_nearest_rank(latencies, 95),
        "latency_llm_median_ms": metrics.median(llm_latencies),
        "n_manual_review": (scores or {}).get("n"),
        "faithful_rate": (scores or {}).get("faithful_rate"),
        "correct_rate": (scores or {}).get("correct_rate"),
    }


def _sort_key(cid: str) -> tuple:
    return (PLAN_ORDER.index(cid), cid) if cid in PLAN_ORDER else (len(PLAN_ORDER), cid)


def list_configs(results_dir: Path = RESULTS_DIR) -> list[str]:
    """Configurations présentes (un fichier results_<config>.csv chacune), dans l'ordre du plan."""
    found = [p.stem.removeprefix("results_") for p in results_dir.glob("results_*.csv")]
    return sorted((c for c in found if CONFIG_RE.match(c)), key=_sort_key)


def build_summary(results_dir: Path = RESULTS_DIR) -> list[dict]:
    summary = []
    for cid in list_configs(results_dir):
        rows = read_results(results_path(cid, results_dir))
        meta = read_json(meta_path(cid, results_dir))
        scores = read_json(results_dir / f"manual_review_{cid}_scores.json")
        summary.append(summarize(cid, rows, meta, scores))
    return summary


# ---------------------------------------------------------------- écriture des synthèses
def _pct(value: float | None) -> str:
    return "—" if value is None else f"{100 * value:.1f} %"


def _num(value, fmt: str = "{:.3f}") -> str:
    return "—" if value is None else fmt.format(value)


def summary_markdown(summary: list[dict]) -> str:
    """Tableaux Markdown prêts à coller (retrieval, puis génération et latence)."""
    lines = [
        "### Retrieval (liste des 10 premiers passages, sans seuil)",
        "",
        "| Configuration | chunk | top_k | seuil | exécution | chunks | Hit@1 strict "
        "| Hit@3 strict | Hit@5 strict | Hit@1 doc | Hit@5 doc | MRR strict | MRR doc |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in summary:
        lines.append(
            f"| `{s['config_id']}` | {s['chunk_size']} | {s['top_k']} | {s['min_score']:.2f} "
            f"| {s['run']} | {s['n_chunks'] if s['n_chunks'] is not None else '—'} "
            f"| {_pct(s['hit1_strict'])} | {_pct(s['hit3_strict'])} | {_pct(s['hit5_strict'])} "
            f"| {_pct(s['hit1_doc'])} | {_pct(s['hit5_doc'])} "
            f"| {_num(s['mrr_strict'])} | {_num(s['mrr_doc'])} |"
        )
    lines += [
        "",
        "### Filtre du seuil seul (avant tout appel au LLM, déterministe)",
        "",
        "| Configuration | seuil | refus par seuil (sans réponse) | faux refus par seuil "
        "(avec réponse) |",
        "|---|---|---|---|",
    ]
    for s in summary:
        lines.append(
            f"| `{s['config_id']}` | {s['min_score']:.2f} | {_pct(s['gate_correct_refusal_rate'])} "
            f"| {_pct(s['gate_false_refusal_rate'])} |"
        )
    lines += [
        "",
        "### Génération, refus et latence",
        "",
        "| Configuration | refus correct | faux refus | refus par seuil | refus par LLM "
        "| latence médiane | latence p95 | latence médiane (LLM appelé) | erreurs | complète |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in summary:
        lines.append(
            f"| `{s['config_id']}` | {_pct(s['correct_refusal_rate'])} "
            f"| {_pct(s['false_refusal_rate'])} | {s['refusals_by_threshold']} "
            f"| {s['refusals_by_llm']} | {_num(s['latency_median_ms'], '{:.0f} ms')} "
            f"| {_num(s['latency_p95_ms'], '{:.0f} ms')} "
            f"| {_num(s['latency_llm_median_ms'], '{:.0f} ms')} | {s['n_errors']} "
            f"| {'oui' if s['complete'] else 'NON'} |"
        )
    reviewed = [s for s in summary if s["n_manual_review"]]
    if reviewed:
        lines += [
            "",
            "### Annotation manuelle (humaine)",
            "",
            "| Configuration | réponses annotées | fidélité | exactitude |",
            "|---|---|---|---|",
        ]
        for s in reviewed:
            lines.append(
                f"| `{s['config_id']}` | {s['n_manual_review']} | {_pct(s['faithful_rate'])} "
                f"| {_pct(s['correct_rate'])} |"
            )
    n_q = summary[0]["n_answerable"] + summary[0]["n_unanswerable"] if summary else 0
    lines += [
        "",
        "Retrieval calculé sur toutes les questions avec réponse (mesuré avant l'appel au LLM, "
        "donc aussi pour les lignes en erreur) ; refus correct sur les questions sans réponse et "
        "faux refus sur les questions avec réponse, lignes en erreur exclues "
        f"({n_q} questions sans erreur dans la première configuration). Fichier généré par "
        "`python -m evaluation.run_eval --report` à partir de "
        "`evaluation/results/results_*.csv`.",
        "",
    ]
    return "\n".join(lines)


def _meta_block(results_dir: Path) -> dict:
    """Bloc meta de summary.json, tiré des fichiers meta_<config>.json (jamais de l'horloge)."""
    metas = [read_json(meta_path(c, results_dir)) for c in list_configs(results_dir)]
    metas = [m for m in metas if m]
    if not metas:
        return {}
    first = metas[0]
    dates = sorted(m["date"] for m in metas if m.get("date"))
    return {
        "date_first_run": dates[0] if dates else None,
        "date_last_run": dates[-1] if dates else None,
        "embedding_model": first.get("embedding_model"),
        "llm_model": first.get("llm_model"),
        "llm_temperature": first.get("llm_temperature"),
        "llm_reasoning_effort": first.get("llm_reasoning_effort"),
        "chunk_overlap": first.get("chunk_overlap"),
        "python_version": first.get("python_version"),
        "retrieval_eval": "retrieve(top_k=10, min_score=-1.0) : 10 premiers passages, sans seuil",
        "review_seed": REVIEW_SEED,
    }


def _wilson_block(summary: list[dict], results_dir: Path) -> dict:
    """Intervalles de Wilson à 95 % pour la référence (Hit@5 strict, refus correct)."""
    ref = next((s for s in summary if s["config_id"] == REFERENCE), None)
    if ref is None:
        return {}
    all_rows = read_results(results_path(REFERENCE, results_dir))
    yes = [r for r in all_rows if r["answerable"]]  # retrieval : toutes les lignes
    no = [r for r in all_rows if not r["answerable"] and r["status"] != "error"]
    hits = sum(1 for r in yes if r["rank_strict"] is not None and r["rank_strict"] <= 5)
    refusals = sum(1 for r in no if not r["answered"])
    return {
        "config_id": REFERENCE,
        "hit5_strict": {"k": hits, "n": len(yes), "ic95": metrics.wilson_interval(hits, len(yes))},
        "correct_refusal_rate": {
            "k": refusals,
            "n": len(no),
            "ic95": metrics.wilson_interval(refusals, len(no)),
        },
    }


def write_summary(results_dir: Path = RESULTS_DIR) -> list[dict]:
    """Écrit summary.csv, summary.json et summary.md ; renvoie les lignes de synthèse."""
    summary = build_summary(results_dir)
    with open(results_dir / "summary.csv", "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=SUMMARY_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for s in summary:
            writer.writerow({col: cell(s[col]) for col in SUMMARY_COLUMNS})
    payload = {
        "meta": _meta_block(results_dir),
        "configs": summary,
        "wilson_reference": _wilson_block(summary, results_dir),
    }
    (results_dir / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (results_dir / "summary.md").write_text(summary_markdown(summary), encoding="utf-8")
    return summary


# ---------------------------------------------------------------- revue manuelle (G2)
def review_sample_ids(question_ids: list[str]) -> list[str]:
    """Les 20 questions à annoter : tirage par random.Random(42) parmi les 50, triées par id."""
    return sorted(random.Random(REVIEW_SEED).sample(question_ids, REVIEW_SIZE))


def write_review_file(cid: str, questions: list[dict], results_dir: Path = RESULTS_DIR) -> Path:
    """Crée manual_review_<config>.csv (colonnes faithful, correct, notes VIDES).

    Ne remplace jamais un fichier existant : il peut déjà contenir l'annotation humaine.
    """
    path = results_dir / f"manual_review_{cid}.csv"
    if path.exists():
        return path
    by_id = {r["id"]: r for r in read_results(results_path(cid, results_dir))}
    expected = {q["id"]: q.get("expected_answer") for q in questions}
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=REVIEW_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for qid in review_sample_ids([q["id"] for q in questions]):
            writer.writerow(
                {
                    "id": qid,
                    "question": by_id[qid]["question"],
                    "expected_answer": expected[qid] or "(aucune : question sans réponse)",
                    "generated_answer": by_id[qid]["answer"],
                    "faithful": "",
                    "correct": "",
                    "notes": "",
                }
            )
    return path


def score_review_file(path: Path) -> dict:
    """Calcule fidélité et exactitude d'un fichier annoté ; refuse un fichier incomplet."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if tuple(reader.fieldnames or ()) != REVIEW_COLUMNS:
            raise ReviewFileError(f"Colonnes attendues exactement : {', '.join(REVIEW_COLUMNS)}.")
        rows = list(reader)
    if len(rows) != REVIEW_SIZE:
        raise ReviewFileError(f"{len(rows)} lignes au lieu de {REVIEW_SIZE}.")
    for r in rows:
        for col in ("faithful", "correct"):
            if r[col].strip() not in ("0", "1"):
                raise ReviewFileError(
                    f"{r['id']} : la case « {col} » vaut « {r[col]} » (0 ou 1 attendu)."
                )
    n = len(rows)
    return {
        "n": n,
        "faithful": sum(int(r["faithful"]) for r in rows),
        "correct": sum(int(r["correct"]) for r in rows),
        "faithful_rate": sum(int(r["faithful"]) for r in rows) / n,
        "correct_rate": sum(int(r["correct"]) for r in rows) / n,
        "source": path.name,
    }


def review_config_from_path(path: Path) -> str:
    match = re.match(r"^manual_review_(.+?)(?:_annote|_annoté)?$", path.stem)
    if not match or not CONFIG_RE.match(match.group(1)):
        raise ReviewFileError(
            f"Nom de fichier inattendu : {path.name} (attendu : manual_review_<config>.csv)."
        )
    return match.group(1)


# ---------------------------------------------------------------- aide à l'annotation
def annotation_aide(cid: str, questions: list[dict], results_dir: Path = RESULTS_DIR) -> str:
    """Matière brute pour l'annotateur : aucune note, aucune suggestion."""
    by_id = {r["id"]: r for r in read_results(results_path(cid, results_dir))}
    q_by_id = {q["id"]: q for q in questions}
    lines = [
        f"# Aide à l'annotation — configuration `{cid}`",
        "",
        "Pour chaque question : la réponse attendue, la réponse générée et les sources citées",
        "par le système avec leur extrait (300 premiers caractères du passage). Ce fichier ne",
        "contient aucun avis : c'est à l'annotateur de vérifier dans le document et de décider.",
        "",
    ]
    for qid in review_sample_ids([q["id"] for q in questions]):
        q, r = q_by_id[qid], by_id[qid]
        docs = q.get("expected_document")
        docs = ", ".join(docs) if isinstance(docs, list) else docs
        lines += [
            f"## {qid} — {q['question']}",
            "",
            f"- question avec réponse dans le corpus : {'oui' if q['answerable'] else 'non'}",
            f"- document attendu : {docs or '—'} ; page attendue : {q.get('expected_page') or '—'}",
            f"- réponse attendue : {q.get('expected_answer') or '—'}",
            f"- le système a répondu : {'oui' if r['answered'] else 'non (refus)'}",
            "",
            "**Réponse générée :**",
            "",
            "> " + (r["answer"] or "").replace("\n", "\n> "),
            "",
            "**Sources citées :**",
            "",
        ]
        sources = json.loads(r["sources"]) if r["sources"] else []
        if not sources:
            lines.append("- (aucune source)")
        for s in sources:
            page = f", p. {s['page']}" if s.get("page") is not None else ""
            excerpt = s.get("excerpt", "").replace("\n", " ")
            lines.append(f"- `{s['document']}`{page} (score {s['score']:.3f}) : « {excerpt} »")
        lines.append("")
    return "\n".join(lines)
