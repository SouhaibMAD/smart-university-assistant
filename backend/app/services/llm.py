"""Client Groq (modèle configuré via GROQ_MODEL, par défaut qwen/qwen3.8-27b).

Périmètre : tech lead (feature/rag-core).
Point d'attention : retirer le raisonnement éventuel (<think>...</think>) de la réponse.
"""

from functools import lru_cache

from groq import APIConnectionError, APIStatusError, APITimeoutError, Groq

from app.core.config import get_settings


class LLMError(Exception):
    """Échec du fournisseur LLM (réseau, quota, clé, réponse vide). L'API la traduit en 503."""


@lru_cache
def _get_client() -> Groq:
    settings = get_settings()
    if not settings.groq_api_key:
        raise LLMError("GROQ_API_KEY manquante : renseigner le fichier .env.")
    # max_retries : le SDK réessaie seul sur 429 / 5xx / erreurs réseau
    return Groq(api_key=settings.groq_api_key, timeout=30.0, max_retries=2)


def strip_reasoning(text: str) -> str:
    """Retire le bloc de raisonnement <think>...</think>, même tronqué ou sans balise ouvrante."""
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    if "<think>" in text:  # raisonnement jamais fermé (réponse tronquée) : rien d'exploitable
        text = text.split("<think>", 1)[0]
    return text.strip()


def generate(
    messages: list[dict], temperature: float | None = None, max_tokens: int | None = None
) -> str:
    settings = get_settings()
    client = _get_client()
    kwargs: dict = {}
    if settings.groq_reasoning_effort:
        kwargs["extra_body"] = {"reasoning_effort": settings.groq_reasoning_effort}
    try:
        response = client.chat.completions.create(
            model=settings.groq_model,
            messages=messages,
            temperature=settings.llm_temperature if temperature is None else temperature,
            max_tokens=max_tokens or settings.llm_max_tokens,
            **kwargs,
        )
    except APITimeoutError as exc:  # sous-classe de APIConnectionError : à tester avant
        raise LLMError("Le service de génération a mis trop de temps à répondre.") from exc
    except APIConnectionError as exc:
        raise LLMError("Impossible de joindre le service de génération.") from exc
    except APIStatusError as exc:
        if exc.status_code == 429:
            raise LLMError("Quota du service de génération atteint, réessayer plus tard.") from exc
        raise LLMError(f"Erreur du service de génération (HTTP {exc.status_code}).") from exc

    answer = strip_reasoning(response.choices[0].message.content or "")
    if not answer:
        raise LLMError("Le service de génération a renvoyé une réponse vide.")
    return answer
