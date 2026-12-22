"""Compteurs Prometheus métier (exposés avec le reste sur GET /metrics)."""

from prometheus_client import Counter

CHAT_REQUESTS = Counter(
    "sua_chat_requests_total",
    "Questions traitées par /chat, selon qu'une réponse a été donnée ou non.",
    ["answered"],
)
REFUSALS = Counter(
    "sua_refusals_total",
    "Refus de répondre, par cause (threshold = rien de pertinent, llm = NO_ANSWER).",
    ["reason"],
)
LLM_ERRORS = Counter(
    "sua_llm_errors_total",
    "Erreurs du fournisseur LLM (réponse 503 de /chat).",
)
