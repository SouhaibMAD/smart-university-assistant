"""Types partagés entre les services. Propriété du tech lead."""

from dataclasses import dataclass, field


@dataclass
class PageText:
    page: int | None  # None pour un fichier TXT
    text: str


@dataclass
class ChunkDraft:
    chunk_index: int
    page: int | None
    content: str


@dataclass
class RetrievedChunk:
    chunk_id: int
    document_id: int
    document_name: str
    page: int | None
    content: str
    score: float  # similarité cosinus, entre 0 et 1


REFUSAL_THRESHOLD = "threshold"  # aucun passage au-dessus de MIN_SCORE : le LLM n'est pas appelé
REFUSAL_LLM = "llm"  # le LLM a jugé les passages insuffisants ([[NO_ANSWER]])


@dataclass
class RagAnswer:
    answer: str
    answered: bool
    sources: list[RetrievedChunk] = field(default_factory=list)
    # Cause du refus (REFUSAL_THRESHOLD ou REFUSAL_LLM) ; None quand answered est True.
    # Lue par l'évaluation et par les métriques Prometheus (sua_refusals_total{reason}).
    refusal_reason: str | None = None
