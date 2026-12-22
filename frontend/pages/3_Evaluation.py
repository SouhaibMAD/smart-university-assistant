"""Page des résultats d'évaluation du RAG. Périmètre : Houda (feature/eval-tests).

Lit UNIQUEMENT des fichiers produits par `python -m evaluation.run_eval` dans le dossier
EVAL_RESULTS_DIR (par défaut /evaluation/results, monté en lecture seule dans le conteneur).
Aucun appel à l'API et pas de garde de connexion (décision du tech lead) : la page doit rester
consultable même si le backend est arrêté. Aucun chiffre n'est écrit en dur dans ce fichier.
"""

import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st

import theme

RESULTS_DIR = Path(os.getenv("EVAL_RESULTS_DIR", "/evaluation/results"))
REFERENCE = "cs1000_k5_ms0.80"
FAILED_EXAMPLES = 10
NOT_RUN = "Lancer l'évaluation d'abord."
SUMMARY_REQUIRED = {"config_id", "hit5_strict", "hit5_doc", "mrr_strict", "complete"}
RATE_COLUMNS = (
    "hit1_strict",
    "hit3_strict",
    "hit5_strict",
    "hit1_doc",
    "hit3_doc",
    "hit5_doc",
    "correct_refusal_rate",
    "false_refusal_rate",
    "gate_correct_refusal_rate",
    "gate_false_refusal_rate",
    "faithful_rate",
    "correct_rate",
)
COLUMN_LABELS = {
    "config_id": "Configuration",
    "chunk_size": "Taille des chunks",
    "top_k": "top_k",
    "min_score": "Seuil",
    "run": "Exécution",
    "n_chunks": "Chunks",
    "hit1_strict": "Hit@1 strict",
    "hit3_strict": "Hit@3 strict",
    "hit5_strict": "Hit@5 strict",
    "hit5_doc": "Hit@5 assoupli",
    "mrr_strict": "MRR strict",
    "mrr_doc": "MRR assoupli",
    "correct_refusal_rate": "Refus correct",
    "false_refusal_rate": "Faux refus",
    "refusals_by_threshold": "Refus (seuil)",
    "refusals_by_llm": "Refus (LLM)",
    "gate_correct_refusal_rate": "Arrêtées par le seuil (sans réponse)",
    "gate_false_refusal_rate": "Arrêtées par le seuil (avec réponse)",
    "latency_median_ms": "Latence médiane (ms)",
    "latency_p95_ms": "Latence p95 (ms)",
    "n_errors": "Erreurs",
    "complete": "Complète",
}
OUTCOME_LABELS = {
    "retrieval_miss": "bon document absent des 10 premiers passages",
    "false_refusal": "refus alors que la réponse existe",
    "missed_refusal": "réponse alors qu'il fallait refuser",
    "error": "erreur du fournisseur du LLM",
}


def load_summary() -> pd.DataFrame:
    """Lit summary.csv ; arrête la page avec un message clair si c'est impossible."""
    path = RESULTS_DIR / "summary.csv"
    if not path.is_file():
        st.info(NOT_RUN)
        st.stop()
    try:
        summary = pd.read_csv(path)
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError, OSError):
        st.error(f"Le fichier {path.name} est illisible. {NOT_RUN}")
        st.stop()
    if summary.empty or not SUMMARY_REQUIRED.issubset(summary.columns):
        st.error(f"Le fichier {path.name} est incomplet (colonnes ou lignes manquantes). {NOT_RUN}")
        st.stop()
    return summary


def load_results(config_id: str) -> pd.DataFrame | None:
    """Lignes question par question d'une configuration, ou None si le fichier est illisible."""
    path = RESULTS_DIR / f"results_{config_id}.csv"
    try:
        results = pd.read_csv(path)
    except (FileNotFoundError, pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError):
        return None
    return results if "outcome" in results.columns else None


def percent(value) -> str:
    return "—" if pd.isna(value) else f"{100 * float(value):.1f} %"


def show_comparison(summary: pd.DataFrame) -> None:
    """Tableau comparatif de toutes les configurations (taux en pourcentage)."""
    st.subheader("Comparaison des configurations")
    table = summary[[c for c in COLUMN_LABELS if c in summary.columns]].copy()
    for col in RATE_COLUMNS:
        if col in table.columns:
            table[col] = table[col] * 100
    config = {
        COLUMN_LABELS[c]: st.column_config.NumberColumn(format="%.1f %%")
        for c in RATE_COLUMNS
        if c in table.columns
    }
    config.update(
        {
            COLUMN_LABELS[c]: st.column_config.NumberColumn(format="%.3f")
            for c in ("mrr_strict", "mrr_doc")
            if c in table.columns
        }
    )
    st.dataframe(table.rename(columns=COLUMN_LABELS), column_config=config, hide_index=True)
    st.caption(
        "Hit@k et MRR : sur les 10 premiers passages renvoyés sans seuil, pour les questions avec "
        "réponse. Strict = bon document et bonne page ; assoupli = bon document. Refus correct : "
        "questions sans réponse refusées ; faux refus : questions avec réponse refusées. "
        "« Arrêtées par le seuil » : meilleur passage sous le seuil, donc refus sans appel au "
        "LLM (mesure déterministe, disponible même sans génération)."
    )


def show_key_metrics(row: pd.Series) -> None:
    """Indicateurs clés de la configuration choisie."""
    first, second, third, fourth = st.columns(4)
    first.metric("Hit@5 strict", percent(row["hit5_strict"]))
    second.metric("Hit@5 assoupli", percent(row["hit5_doc"]))
    third.metric("MRR strict", "—" if pd.isna(row["mrr_strict"]) else f"{row['mrr_strict']:.3f}")
    fourth.metric("Questions en erreur", str(int(row.get("n_errors", 0))))
    first, second, third, fourth = st.columns(4)
    first.metric("Refus correct", percent(row.get("correct_refusal_rate")))
    second.metric("Faux refus", percent(row.get("false_refusal_rate")))
    median = row.get("latency_median_ms")
    third.metric("Latence médiane", "—" if pd.isna(median) else f"{median:.0f} ms")
    p95 = row.get("latency_p95_ms")
    fourth.metric("Latence p95", "—" if pd.isna(p95) else f"{p95:.0f} ms")
    if "gate_correct_refusal_rate" in row:
        first, second, _, _ = st.columns(4)
        gate_ok, gate_ko = row["gate_correct_refusal_rate"], row["gate_false_refusal_rate"]
        first.metric("Seuil seul : sans réponse arrêtées", percent(gate_ok))
        second.metric("Seuil seul : avec réponse arrêtées", percent(gate_ko))
    if pd.notna(row.get("n_manual_review")):
        first, second, _, _ = st.columns(4)
        first.metric(
            f"Fidélité ({int(row['n_manual_review'])} réponses annotées)",
            percent(row["faithful_rate"]),
        )
        second.metric("Exactitude", percent(row["correct_rate"]))
    if not bool(row["complete"]):
        st.warning("Configuration incomplète : des questions manquent ou sont en erreur.")


def show_failures(config_id: str) -> None:
    """Exemples de questions échouées (outcome différent de ok) pour la configuration choisie."""
    st.subheader("Exemples de questions échouées")
    results = load_results(config_id)
    if results is None:
        st.warning(f"Fichier results_{config_id}.csv absent ou illisible.")
        return
    failed = results[results["outcome"] != "ok"]
    if failed.empty:
        st.success("Aucune question échouée pour cette configuration.")
        return
    st.caption(
        f"{len(failed)} question(s) échouée(s) sur {len(results)} ; "
        f"les {min(FAILED_EXAMPLES, len(failed))} premières :"
    )
    columns = [
        "id",
        "question",
        "outcome",
        "refusal_cause",
        "rank_strict",
        "rank_doc",
        "expected_document",
        "expected_page",
        "top1_document",
        "top1_page",
    ]
    shown = failed[[c for c in columns if c in failed.columns]].head(FAILED_EXAMPLES).copy()
    shown["outcome"] = shown["outcome"].map(lambda o: OUTCOME_LABELS.get(o, o))
    st.dataframe(shown, hide_index=True)


def show_plots() -> None:
    images = sorted(RESULTS_DIR.glob("*.png"))
    if not images:
        return
    st.subheader("Graphiques")
    for image in images:
        st.image(str(image), caption=image.stem.replace("_", " "))


def show_ragas() -> None:
    """Scores RAGAS du contexte retrouvé (evaluation/ragas_eval.py), s'ils ont été calculés."""
    path = RESULTS_DIR / "ragas_summary.csv"
    try:
        ragas = pd.read_csv(path)
    except (OSError, ValueError):
        return
    st.subheader("RAGAS — qualité du contexte retrouvé")
    st.caption(
        "Métriques RAGAS sans LLM juge : IDBasedContextRecall (part des pages de référence "
        "retrouvées) et IDBasedContextPrecision (part des pages retrouvées qui sont des "
        "références), sur les passages réellement donnés au LLM (top_k, score >= seuil)."
    )
    labels = {
        "config_id": "Configuration",
        "context_recall": "Rappel du contexte",
        "context_precision": "Précision du contexte",
        "false_refusal_rate": "Faux refus (seuil)",
        "unanswerable_refusal_rate": "Refus hors corpus (seuil)",
        "passed": "Porte de validation",
    }
    table = ragas[[c for c in labels if c in ragas.columns]].copy()
    for col in ("false_refusal_rate", "unanswerable_refusal_rate"):
        if col in table:
            table[col] = table[col].map(percent)
    for col in ("context_recall", "context_precision"):
        if col in table:
            table[col] = table[col].map(lambda v: "—" if pd.isna(v) else f"{v:.3f}")
    if "passed" in table:
        table["passed"] = table["passed"].map(lambda v: "OK" if v else "ÉCHEC")
    st.dataframe(table.rename(columns=labels), hide_index=True)


def show_followups() -> None:
    """Conversations à 2 tours : chaque cas en détail (aucune métrique agrégée)."""
    path = RESULTS_DIR / "followups_results.json"
    try:
        cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    except (OSError, ValueError, KeyError):
        return
    st.subheader("Conversations à deux tours")
    for case in cases:
        with st.expander(f"{case['id']} — {case['turn1']} → {case['turn2']}"):
            st.markdown(f"**Question réécrite pour la recherche :** {case['search_query_turn2']}")
            st.markdown(f"**Réponse au tour 2** (répondu : {case['turn2_answered']}) :")
            st.write(case["turn2_answer"])
            st.markdown(f"**Document attendu dans les sources :** {case['expected_in_sources']}")


theme.apply("Évaluation du RAG", "Résultats mesurés, lus depuis les fichiers générés.")
summary = load_summary()
show_comparison(summary)

configs = summary["config_id"].tolist()
default = configs.index(REFERENCE) if REFERENCE in configs else 0
chosen = st.selectbox("Configuration détaillée", configs, index=default)
st.subheader(f"Indicateurs clés — {chosen}")
show_key_metrics(summary[summary["config_id"] == chosen].iloc[0])
show_ragas()
show_plots()
show_failures(chosen)
show_followups()
