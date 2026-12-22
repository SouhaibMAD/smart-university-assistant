"""Script d'évaluation du RAG, sur la base dédiée sua_eval (jamais sur la base sua).

Périmètre : Houda (feature/eval-tests).

Commandes (depuis la racine du dépôt) :
    docker compose exec backend python -m evaluation.run_eval
        --chunk-size 1000 --top-k 5 --min-score 0.80
        [--run-label run2] [--limit N] [--resume] [--retry-errors] [--embedding-model M]
    docker compose exec backend python -m evaluation.run_eval --all [--retry-errors]
    docker compose exec backend python -m evaluation.run_eval --followups
    docker compose exec backend python -m evaluation.run_eval --score-manual-review <fichier annoté>
    docker compose exec backend python -m evaluation.run_eval --report
    python -m evaluation.run_eval --annotation-aide livraison_houda/annotation_aide.md

Le code de l'application (base, embeddings, LLM) n'est importé QU'À L'INTÉRIEUR des fonctions
qui en ont besoin : --report, --score-manual-review et --annotation-aide tournent sans base, sans
modèle et sans réseau, et les tests de la CI peuvent importer ce module.

Comment la configuration testée est appliquée, sans modifier le backend :
    get_settings() renvoie un objet unique (lru_cache) ; ingest_document lit chunk_size et
    chunk_overlap À L'APPEL, retrieve lit top_k et min_score À L'APPEL. On modifie donc cet objet
    en mémoire (apply_config) avant d'ingérer et de poser les questions.
"""

import argparse
import json
import logging
import platform
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from evaluation import metrics, report
from evaluation.dataset import expected_documents, load_questions
from evaluation.db_guard import EVAL_DATABASE, check_target_database

ROOT = Path(__file__).resolve().parents[1]  # dépôt (hôte) ou « / » (conteneur : /data, /evaluation)
QUESTIONS_PATH = ROOT / "data" / "eval" / "questions.jsonl"
FOLLOWUPS_PATH = Path(__file__).resolve().parent / "followups.jsonl"
RAW_DIR = ROOT / "data" / "raw"

RETRIEVAL_DEPTH = 10  # Hit@k et MRR sont mesurés sur les 10 premiers passages...
NO_THRESHOLD = -1.0  # ...sans seuil (un cosinus est toujours >= -1)
MAX_ATTEMPTS = 3  # essais en cas d'erreur du fournisseur du LLM
BACKOFF_SECONDS = (10, 30)  # attente croissante entre deux essais
EXCERPT_CHARS = 300
WARMUP_QUESTION = "Présente l'école en une phrase."  # appel d'échauffement, non mesuré
NOT_GENERATED = "génération non exécutée (--retrieval-only) : à compléter avec --retry-errors"

log = logging.getLogger("evaluation")


@dataclass(frozen=True)
class EvalConfig:
    """Une configuration testée : taille des chunks, nombre de passages donnés au LLM, seuil."""

    chunk_size: int
    top_k: int
    min_score: float
    run: str | None = None  # None = 1re exécution ; "run2" = 2e exécution de la même configuration

    @property
    def cid(self) -> str:
        return report.config_id(self.chunk_size, self.top_k, self.min_score, self.run)


REFERENCE = EvalConfig(1000, 5, 0.80)


def experiment_plan() -> list[EvalConfig]:
    """Plan de --all, groupé par chunk_size pour n'ingérer qu'une fois par taille."""
    plan = []
    for chunk_size in (500, 1000, 1500):
        for top_k in (3, 5):
            plan.append(EvalConfig(chunk_size, top_k, 0.80))
        if chunk_size == REFERENCE.chunk_size:
            plan.append(EvalConfig(1000, 5, 0.77))
            plan.append(EvalConfig(1000, 5, 0.83))
            plan.append(EvalConfig(1000, 5, 0.80, "run2"))
    return plan


# ---------------------------------------------------------------- configuration et base
def apply_config(cfg: EvalConfig, embedding_model: str | None = None):
    """Règle l'objet de configuration partagé (en mémoire) et le renvoie."""
    from app.core.config import get_settings

    settings = get_settings()
    settings.chunk_size = cfg.chunk_size
    settings.top_k = cfg.top_k
    settings.min_score = cfg.min_score
    if embedding_model:
        settings.embedding_model = embedding_model
    return settings


def eval_database_url(settings, database: str = EVAL_DATABASE) -> str:
    """URL de la base d'évaluation ; refuse la base de l'application."""
    name = check_target_database(database)
    return settings.model_copy(update={"postgres_db": name}).database_url


def create_eval_database(settings, database: str = EVAL_DATABASE):
    """Crée la base (si besoin), l'extension vector et les tables ; renvoie le moteur SQLAlchemy."""
    from sqlalchemy import create_engine, text

    from app.db import models  # noqa: F401  (enregistre les tables dans Base.metadata)
    from app.db.base import Base

    url = eval_database_url(settings, database)
    admin_url = settings.model_copy(update={"postgres_db": "postgres"}).database_url
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": database}
        ).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{database}"'))
            log.info("Base %s créée.", database)
    admin.dispose()

    engine = create_engine(url, pool_pre_ping=True)
    check_target_database(engine.url.database)  # double contrôle sur l'URL réellement utilisée
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS eval_state "
                "(key text PRIMARY KEY, value text NOT NULL)"
            )
        )
    Base.metadata.create_all(bind=engine)
    return engine


def check_embedding_dimension(settings) -> None:
    """Refuse un modèle d'embeddings dont la dimension diffère de EMBEDDING_DIM.

    La dimension de la colonne vector est fixée à l'import de app.db.models.
    """
    from app.services import embeddings

    embeddings._get_model.cache_clear()
    dim = embeddings._get_model().get_sentence_embedding_dimension()
    if dim != settings.embedding_dim:
        raise SystemExit(
            f"Modèle {settings.embedding_model} : dimension {dim}, mais EMBEDDING_DIM = "
            f"{settings.embedding_dim} (colonne vector({settings.embedding_dim}) fixée à l'import "
            "des modèles). Refus : la mesure se fait avec un modèle de même dimension."
        )


def corpus_files() -> list[Path]:
    return sorted(p for p in RAW_DIR.iterdir() if p.suffix.lower() in (".pdf", ".txt"))


def ensure_corpus(session_factory, settings) -> tuple[int, int]:
    """Ingère le corpus avec la configuration courante, sauf s'il l'est déjà à l'identique.

    Renvoie (nombre de chunks, longueur maximale d'un chunk).
    """
    from sqlalchemy import delete, func, select, text

    from app.db.models import Chunk, Document
    from app.services.ingestion import ingest_document

    files = corpus_files()
    wanted = json.dumps(
        {
            "chunk_size": settings.chunk_size,
            "chunk_overlap": settings.chunk_overlap,
            "embedding_model": settings.embedding_model,
            "files": [p.name for p in files],
        },
        sort_keys=True,
    )
    with session_factory() as db:
        current = db.execute(text("SELECT value FROM eval_state WHERE key = 'corpus'")).scalar()
        n_ready = db.scalar(
            select(func.count()).select_from(Document).where(Document.status == "ready")
        )
        if current != wanted or n_ready != len(files):
            log.info(
                "Ingestion du corpus (%d fichiers, chunk_size=%d)...",
                len(files),
                settings.chunk_size,
            )
            db.execute(delete(Document))
            db.commit()
            for path in files:
                doc = ingest_document(db, path.read_bytes(), path.name, uploaded_by=None)
                log.info("  %s : %d chunks", path.name, doc.num_chunks)
            db.execute(
                text(
                    "INSERT INTO eval_state (key, value) VALUES ('corpus', :v) "
                    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
                ),
                {"v": wanted},
            )
            db.commit()
        else:
            log.info("Corpus déjà ingéré avec chunk_size=%d : réutilisé.", settings.chunk_size)
        n_chunks = db.scalar(select(func.count()).select_from(Chunk))
        max_len = db.scalar(select(func.max(func.length(Chunk.content))))
    return n_chunks, max_len


# ---------------------------------------------------------------- une question
class Recorder:
    """Enveloppe retrieve et generate pour OBSERVER le pipeline sans le modifier.

    answer_question accepte retrieve_fn et llm_fn : on lui passe ces deux méthodes, qui appellent
    les vraies fonctions et notent ce qui s'est passé (requête de recherche, passages, appels LLM).
    """

    def __init__(self):
        self.queries: list[str] = []
        self.retrieved: list | None = None
        self.llm_outputs: list[str] = []

    def retrieve(self, db, query, *args, **kwargs):
        from app.services import retrieval

        chunks = retrieval.retrieve(db, query, *args, **kwargs)
        self.queries.append(query)
        self.retrieved = chunks
        return chunks

    def generate(self, messages, **kwargs):
        from app.services import llm

        output = llm.generate(messages, **kwargs)
        self.llm_outputs.append(output)
        return output


def ask(db, question: str, history: list[dict]):
    """Appelle answer_question avec nouvelles tentatives si le fournisseur du LLM échoue.

    Renvoie (RagAnswer | None, latence en ms | None, Recorder, message d'erreur | None).
    Une erreur du fournisseur n'est JAMAIS transformée en refus.
    """
    from app.services import rag
    from app.services.llm import LLMError

    error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        recorder = Recorder()
        start = time.perf_counter()
        try:
            result = rag.answer_question(
                db, question, history, retrieve_fn=recorder.retrieve, llm_fn=recorder.generate
            )
        except LLMError as exc:
            error = str(exc)
            log.warning("Erreur du fournisseur (essai %d/%d) : %s", attempt, MAX_ATTEMPTS, error)
            if attempt < MAX_ATTEMPTS:
                time.sleep(BACKOFF_SECONDS[attempt - 1])
            continue
        latency_ms = round((time.perf_counter() - start) * 1000)
        return result, latency_ms, recorder, None
    return None, None, recorder, error


def source_list(chunks) -> list[dict]:
    return [
        {
            "document": c.document_name,
            "page": c.page,
            "score": round(c.score, 4),
            "excerpt": c.content[:EXCERPT_CHARS],
        }
        for c in chunks
    ]


def evaluate_question(db, q: dict, generate: bool = True) -> dict:
    """Mesure une question : retrieval (10 sans seuil), réponse, cause du refus, latence.

    generate=False (--retrieval-only) : seul le retrieval est mesuré ; la ligne est marquée
    status = error pour que la génération soit faite plus tard avec --retry-errors.
    """
    from app.services import retrieval

    passages = retrieval.retrieve(db, q["question"], top_k=RETRIEVAL_DEPTH, min_score=NO_THRESHOLD)
    pairs = [(c.document_name, c.page) for c in passages]
    docs = expected_documents(q)
    rank_strict = rank_doc = None
    if q["answerable"]:
        rank_strict = metrics.first_good_rank(pairs, docs, q["expected_page"], strict=True)
        rank_doc = metrics.first_good_rank(pairs, docs, q["expected_page"], strict=False)

    if generate:
        result, latency_ms, recorder, error = ask(db, q["question"], [])
    else:
        result, latency_ms, recorder, error = None, None, None, NOT_GENERATED
    status = "error" if result is None else "ok"
    answered = None if result is None else result.answered
    cause = None
    if result is not None and not result.answered:
        # cause donnée par le pipeline (RagAnswer.refusal_reason), libellés des résultats existants
        cause = "seuil" if result.refusal_reason == "threshold" else "llm"

    top1 = passages[0] if passages else None
    return {
        "id": q["id"],
        "question": q["question"],
        "answerable": q["answerable"],
        "category": q["category"],
        "style": q.get("style", "normal"),
        "expected_document": q["expected_document"],
        "expected_page": q["expected_page"],
        "rank_strict": rank_strict,
        "rank_doc": rank_doc,
        "top1_score": top1.score if top1 else None,
        "top1_document": top1.document_name if top1 else None,
        "top1_page": top1.page if top1 else None,
        "answered": answered,
        "refusal_cause": cause,
        "answer": result.answer if result else "",
        "sources": source_list(result.sources) if result else [],
        "latency_ms": latency_ms,
        "status": status,
        "outcome": metrics.classify_outcome(q["answerable"], answered, rank_doc, status),
        "llm_called": bool(recorder.llm_outputs) if result else None,
        "top10": [
            {"document": c.document_name, "page": c.page, "score": round(c.score, 4)}
            for c in passages
        ],
        "error_message": error,
    }


# ---------------------------------------------------------------- une configuration
def write_meta(
    cfg: EvalConfig,
    settings,
    n_chunks: int,
    max_len: int,
    n_questions: int,
    results_dir: Path,
    database: str,
) -> None:
    meta = {
        "config_id": cfg.cid,
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "database": database,
        "chunk_size": settings.chunk_size,
        "chunk_overlap": settings.chunk_overlap,
        "top_k": settings.top_k,
        "min_score": settings.min_score,
        "n_chunks": n_chunks,
        "max_chunk_length": max_len,
        "n_questions": n_questions,
        "embedding_model": settings.embedding_model,
        "embedding_dim": settings.embedding_dim,
        "llm_model": settings.groq_model,
        "llm_temperature": settings.llm_temperature,
        "llm_reasoning_effort": settings.groq_reasoning_effort,
        "python_version": platform.python_version(),
    }
    path = report.meta_path(cfg.cid, results_dir)
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def questions_to_run(
    questions: list[dict], existing: dict[str, dict], resume: bool, retry_errors: bool
) -> list[dict]:
    """Questions à (re)poser selon les lignes déjà enregistrées."""
    todo = []
    for q in questions:
        row = existing.get(q["id"])
        if row is None:
            if resume or not existing:
                todo.append(q)
        elif retry_errors and row["status"] == "error":
            todo.append(q)
    return todo


def run_config(
    cfg: EvalConfig,
    questions: list[dict],
    results_dir: Path,
    *,
    resume: bool = False,
    retry_errors: bool = False,
    limit: int | None = None,
    embedding_model: str | None = None,
    database: str = EVAL_DATABASE,
    retrieval_only: bool = False,
) -> bool:
    """Évalue une configuration ; renvoie True si elle est complète (50 lignes, aucune erreur)."""
    from sqlalchemy.orm import sessionmaker

    path = report.results_path(cfg.cid, results_dir)
    existing = {r["id"]: r for r in report.read_results(path)} if path.exists() else {}
    if existing and not (resume or retry_errors):
        raise SystemExit(f"{path.name} existe déjà : utiliser --resume ou --retry-errors.")
    selected = questions[:limit] if limit else questions
    todo = questions_to_run(selected, existing, resume, retry_errors)

    settings = apply_config(cfg, embedding_model)
    if embedding_model:
        check_embedding_dimension(settings)
    engine = create_eval_database(settings, database)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    n_chunks, max_len = ensure_corpus(session_factory, settings)
    if max_len > settings.chunk_size:
        raise SystemExit(
            f"Contrôle échoué : chunk de {max_len} caractères > {settings.chunk_size}."
        )
    log.info(
        "Configuration effective %s : base=%s chunk_size=%d chunk_overlap=%d top_k=%d "
        "min_score=%.2f modèle=%s | %d chunks (le plus long : %d caractères) "
        "| %d question(s) à poser",
        cfg.cid,
        engine.url.database,
        settings.chunk_size,
        settings.chunk_overlap,
        settings.top_k,
        settings.min_score,
        settings.embedding_model,
        n_chunks,
        max_len,
        len(todo),
    )
    write_meta(cfg, settings, n_chunks, max_len, len(questions), results_dir, engine.url.database)

    rows = dict(existing)
    with session_factory() as db:
        if todo and retrieval_only:
            # échauffement non mesuré : chargement du modèle d'embeddings seulement
            from app.services import retrieval

            retrieval.retrieve(db, WARMUP_QUESTION, top_k=1, min_score=NO_THRESHOLD)
        elif todo:
            # échauffement non mesuré : chargement du modèle d'embeddings, connexion au LLM
            ask(db, WARMUP_QUESTION, [])
        for n, q in enumerate(todo, start=1):
            row = evaluate_question(db, q, generate=not retrieval_only)
            rows[q["id"]] = row
            ordered = [rows[x["id"]] for x in questions if x["id"] in rows]
            report.write_results(path, ordered)  # écrit au fil de l'eau : --resume possible
            log.info(
                "[%s %d/%d] %s answered=%s cause=%s rang_strict=%s %s ms %s",
                cfg.cid,
                n,
                len(todo),
                q["id"],
                row["answered"],
                row["refusal_cause"],
                row["rank_strict"],
                row["latency_ms"],
                row["status"],
            )
    engine.dispose()

    final = report.read_results(path)
    if retrieval_only:
        # --retrieval-only : complet quand le retrieval est mesuré pour toutes les questions
        # (la génération, volontairement absente, n'est pas une erreur). Utilisé par la CI.
        measured = all(r.get("top10") not in (None, "", "[]") for r in final)
        complete = len(final) == len(questions) and measured
        if not complete:
            log.warning(
                "%s : retrieval incomplet (%d/%d lignes).", cfg.cid, len(final), len(questions)
            )
        return complete
    complete = len(final) == len(questions) and all(r["status"] != "error" for r in final)
    if not complete:
        n_err = sum(r["status"] == "error" for r in final)
        log.warning(
            "%s INCOMPLÈTE : %d/%d lignes, %d en erreur.",
            cfg.cid,
            len(final),
            len(questions),
            n_err,
        )
    elif cfg == REFERENCE:
        review = report.write_review_file(cfg.cid, questions, results_dir)
        log.info("Fichier de revue manuelle : %s", review.name)
    return complete


# ---------------------------------------------------------------- conversations à 2 tours
def load_followups(path: Path = FOLLOWUPS_PATH) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    for r in rows:
        missing = {"id", "turn1", "turn2", "expected_document"} - r.keys()
        if missing:
            raise SystemExit(f"followups.jsonl, {r.get('id')} : champ(s) manquant(s) {missing}")
    return rows


def run_followups(results_dir: Path, database: str = EVAL_DATABASE) -> list[dict]:
    """Pose chaque conversation (tour 1, puis tour 2 avec l'historique) sur la référence."""
    from sqlalchemy.orm import sessionmaker

    settings = apply_config(REFERENCE)
    engine = create_eval_database(settings, database)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    n_chunks, _ = ensure_corpus(session_factory, settings)
    cases = []
    with session_factory() as db:
        ask(db, WARMUP_QUESTION, [])
        for conv in load_followups():
            first, _, _, err1 = ask(db, conv["turn1"], [])
            history = (
                []
                if first is None
                else [
                    {"role": "user", "content": conv["turn1"]},
                    {"role": "assistant", "content": first.answer},
                ]
            )
            second, latency, rec, err2 = ask(db, conv["turn2"], history)
            expected = conv["expected_document"]
            expected = expected if isinstance(expected, list) else [expected]
            sources = source_list(second.sources) if second else []
            retrieved = [c.document_name for c in (rec.retrieved or [])]
            cases.append(
                {
                    "id": conv["id"],
                    "turn1": conv["turn1"],
                    "turn1_answered": None if first is None else first.answered,
                    "turn1_answer": None if first is None else first.answer,
                    "turn2": conv["turn2"],
                    "search_query_turn2": rec.queries[0] if rec.queries else None,
                    "rewritten": bool(rec.queries) and rec.queries[0] != conv["turn2"],
                    "turn2_answered": None if second is None else second.answered,
                    "turn2_answer": None if second is None else second.answer,
                    "turn2_sources": sources,
                    "turn2_retrieved_documents": retrieved,
                    "expected_document": expected,
                    "expected_in_retrieved": any(d in expected for d in retrieved),
                    "expected_in_sources": any(s["document"] in expected for s in sources),
                    "turn2_latency_ms": latency,
                    "errors": [e for e in (err1, err2) if e],
                }
            )
            log.info(
                "%s : réécrit=%s → %r",
                conv["id"],
                cases[-1]["rewritten"],
                cases[-1]["search_query_turn2"],
            )
    engine.dispose()
    payload = {
        "config_id": REFERENCE.cid,
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "n_chunks": n_chunks,
        "cases": cases,
    }
    (results_dir / "followups_results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return cases


# ---------------------------------------------------------------- rapport (sans réseau)
def regenerate_report(results_dir: Path) -> None:
    """Régénère summary.* et les graphiques à partir des résultats bruts déjà enregistrés."""
    summary = report.write_summary(results_dir)
    log.info("summary.csv / summary.json / summary.md régénérés (%d configurations).", len(summary))
    try:
        from evaluation import plots

        for png in plots.make_all(summary, results_dir):
            log.info("Graphique : %s", png.name)
    except ImportError:
        log.warning("matplotlib absent : graphiques non régénérés (pip install matplotlib).")


# ---------------------------------------------------------------- ligne de commande
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Évaluation du RAG sur la base dédiée sua_eval.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--all", action="store_true", help="tout le plan d'expériences")
    mode.add_argument("--followups", action="store_true", help="conversations à 2 tours")
    mode.add_argument("--score-manual-review", type=Path, metavar="FICHIER")
    mode.add_argument("--report", action="store_true", help="régénère les synthèses, sans réseau")
    mode.add_argument("--annotation-aide", type=Path, metavar="SORTIE")
    parser.add_argument("--chunk-size", type=int)
    parser.add_argument("--top-k", type=int)
    parser.add_argument("--min-score", type=float)
    parser.add_argument("--run-label", help="ex. run2 (2e exécution d'une configuration)")
    parser.add_argument("--limit", type=int, help="ne poser que les N premières questions")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument(
        "--retrieval-only",
        action="store_true",
        help="mesure le retrieval sans appeler le LLM (quota) ; compléter avec --retry-errors",
    )
    parser.add_argument("--embedding-model")
    parser.add_argument("--database", default=EVAL_DATABASE, help=argparse.SUPPRESS)
    parser.add_argument("--results-dir", type=Path, default=report.RESULTS_DIR)
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "httpcore", "groq", "sentence_transformers"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    args = build_parser().parse_args(argv)
    check_target_database(args.database)  # garde : refus immédiat de la base sua
    results_dir = args.results_dir
    results_dir.mkdir(parents=True, exist_ok=True)

    if args.report:
        regenerate_report(results_dir)
        return 0
    if args.score_manual_review:
        scores = report.score_review_file(args.score_manual_review)
        cid = report.review_config_from_path(args.score_manual_review)
        out = results_dir / f"manual_review_{cid}_scores.json"
        out.write_text(json.dumps(scores, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log.info(
            "%s : fidélité %d/%d, exactitude %d/%d",
            cid,
            scores["faithful"],
            scores["n"],
            scores["correct"],
            scores["n"],
        )
        regenerate_report(results_dir)
        return 0

    questions = load_questions(args.questions)
    if args.annotation_aide:
        text = report.annotation_aide(REFERENCE.cid, questions, results_dir)
        args.annotation_aide.write_text(text, encoding="utf-8")
        log.info("Aide à l'annotation écrite : %s", args.annotation_aide)
        return 0
    if args.followups:
        run_followups(results_dir, args.database)
        return 0
    if args.all:
        incomplete = []
        for cfg in experiment_plan():
            ok = run_config(
                cfg,
                questions,
                results_dir,
                resume=True,
                retry_errors=args.retry_errors,
                embedding_model=args.embedding_model,
                database=args.database,
                retrieval_only=args.retrieval_only,
            )
            if not ok:
                incomplete.append(cfg.cid)
        regenerate_report(results_dir)
        if incomplete:
            log.warning(
                "Configurations incomplètes : %s (relancer avec --retry-errors).", incomplete
            )
            return 1
        return 0

    if None in (args.chunk_size, args.top_k, args.min_score):
        build_parser().error(
            "--chunk-size, --top-k et --min-score sont requis (ou un mode : --all, --report...)."
        )
    cfg = EvalConfig(args.chunk_size, args.top_k, args.min_score, args.run_label)
    ok = run_config(
        cfg,
        questions,
        results_dir,
        resume=args.resume,
        retry_errors=args.retry_errors,
        limit=args.limit,
        embedding_model=args.embedding_model,
        database=args.database,
        retrieval_only=args.retrieval_only,
    )
    regenerate_report(results_dir)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
