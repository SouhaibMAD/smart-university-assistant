"""Pipeline RAG complet : retrieval -> garde-fou -> prompt -> LLM -> sources.

Périmètre : tech lead (feature/rag-core).

Contrat appelé par la route /chat :
    answer_question(db, question, history) -> RagAnswer
`history` = derniers messages [{"role": "user"|"assistant", "content": "..."}].
"""
import re
from collections.abc import Callable
from pathlib import Path

from sqlalchemy.orm import Session

from app.services import llm, retrieval
from app.services.types import REFUSAL_LLM, REFUSAL_THRESHOLD, RagAnswer, RetrievedChunk

# Marqueur métier du pipeline RAG, pas un mot de passe.
NO_ANSWER_TOKEN = "[[NO_ANSWER]]"  # nosec B105
SYSTEM_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "system_fr.txt"
REFUSAL_MESSAGE = (
    "Je n'ai pas trouvé cette information dans les documents disponibles. "
    "Vous pouvez reformuler votre question ou contacter l'administration."
)
HISTORY_LIMIT = 6

# Réécriture des questions de suivi
REWRITE_HISTORY = 4
REWRITE_MAX_CHARS = 300
REWRITE_MAX_TOKENS = 150
REWRITE_PROMPT = (
    "Tu reformules des questions d'étudiants. À partir de la conversation et de la dernière "
    "question, écris cette dernière question sous une forme autonome, compréhensible sans la "
    "conversation (remplace les pronoms et sous-entendus par les sujets précis). "
    "Si elle est déjà autonome, recopie-la telle quelle. "
    "Ne réponds PAS à la question. Réponds uniquement par la question reformulée, en français."
)

# Sélection des sources citées
FALLBACK_SOURCES = 3
_PAGE_RE = re.compile(r"\bp(?:ages?|p?\.)\s*(\d+(?:\s*(?:[-–,]|et)\s*\d+)*)", re.IGNORECASE)


def _load_system_prompt() -> str:
    return SYSTEM_PROMPT_PATH.read_text(encoding="utf-8").strip()


def _format_context(chunks: list[RetrievedChunk]) -> str:
    blocks = []
    for i, c in enumerate(chunks, start=1):
        page = f", p. {c.page}" if c.page is not None else ""
        blocks.append(f"[Extrait {i} — {c.document_name}{page}]\n{c.content}")
    return "\n\n".join(blocks)


def _build_messages(
    question: str, chunks: list[RetrievedChunk], history: list[dict] | None
) -> list[dict]:
    messages: list[dict] = [{"role": "system", "content": _load_system_prompt()}]
    for m in (history or [])[-HISTORY_LIMIT:]:
        if m.get("role") in ("user", "assistant") and m.get("content"):
            messages.append({"role": m["role"], "content": m["content"]})
    messages.append(
        {
            "role": "user",
            "content": f"EXTRAITS :\n{_format_context(chunks)}\n\nQUESTION : {question}",
        }
    )
    return messages


def _standalone_question(
    question: str, history: list[dict] | None, llm_fn: Callable[..., str]
) -> str:
    """Réécrit une question de suivi en question autonome ; repli sur la question brute."""
    recent = [
        m
        for m in (history or [])[-REWRITE_HISTORY:]
        if m.get("role") in ("user", "assistant") and m.get("content")
    ]
    if not recent:
        return question

    transcript = "\n".join(
        f"{'Étudiant' if m['role'] == 'user' else 'Assistant'} : {m['content'][:300]}"
        for m in recent
    )
    messages = [
        {
            "role": "system",
            "content": REWRITE_PROMPT
            },
        {
            "role": "user", 
            "content": f"CONVERSATION :\n{transcript}\n\nDERNIÈRE QUESTION : {question}"
            },
    ]
    try:
        rewritten = llm_fn(messages, temperature=0.0, max_tokens=REWRITE_MAX_TOKENS)
    except llm.LLMError:
        return question

    rewritten = rewritten.strip().strip('"«» ')
    if not rewritten or len(rewritten) > REWRITE_MAX_CHARS or NO_ANSWER_TOKEN in rewritten:
        return question
    return rewritten


def select_cited_sources(answer: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
    """Garde les chunks cités dans la réponse (fichier + page) ; repli sur les meilleurs."""
    low = answer.lower()
    cited_pages = {int(n) for grp in _PAGE_RE.findall(answer) for n in re.findall(r"\d+", grp)}
    by_doc = [c for c in chunks if c.document_name.lower() in low]
    by_page = [c for c in by_doc if c.page is None or c.page in cited_pages]
    return by_page or by_doc or chunks[:FALLBACK_SOURCES]


def answer_question(
    db: Session,
    question: str,
    history: list[dict] | None = None,
    retrieve_fn: Callable[..., list[RetrievedChunk]] | None = None,
    llm_fn: Callable[..., str] | None = None,
) -> RagAnswer:
    retrieve_fn = retrieve_fn or retrieval.retrieve
    llm_fn = llm_fn or llm.generate

    search_query = _standalone_question(question, history, llm_fn)
    chunks = retrieve_fn(db, search_query)
    if not chunks:  # garde-fou 1 : rien de pertinent, on ne sollicite pas le LLM
        return RagAnswer(
            answer=REFUSAL_MESSAGE, answered=False, sources=[], refusal_reason=REFUSAL_THRESHOLD
        )

    raw = llm_fn(_build_messages(question, chunks, history))
    if NO_ANSWER_TOKEN in raw:  # garde-fou 2 : le LLM juge les extraits insuffisants
        return RagAnswer(
            answer=REFUSAL_MESSAGE, answered=False, sources=[], refusal_reason=REFUSAL_LLM
        )

    answer = raw.strip()
    return RagAnswer(answer=answer, answered=True, sources=select_cited_sources(answer, chunks))