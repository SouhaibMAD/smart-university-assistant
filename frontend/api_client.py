"""Client HTTP unique vers le backend FastAPI.

Périmètre : Hafsa (feature/streamlit-ui).
Règle : TOUS les appels HTTP passent par ce fichier. Aucun `import streamlit` ici.
Toute erreur (réseau, délai, code HTTP d'erreur, réponse illisible) devient une `ApiError`.
"""

import os

import requests

BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
TIMEOUT = 60
# L'indexation d'un document calcule des embeddings : elle peut dépasser 60 s.
UPLOAD_TIMEOUT = 180

UNREACHABLE_MESSAGE = "Le serveur est injoignable. Vérifiez qu'il est démarré puis réessayez."
TIMEOUT_MESSAGE = "Le serveur met trop de temps à répondre. Réessayez dans un instant."
UNREADABLE_MESSAGE = "Réponse inattendue du serveur."
SERVER_ERROR_MESSAGE = "Erreur du serveur. Réessayez plus tard."
GENERIC_MESSAGES = {
    401: "Session expirée ou identifiants invalides.",
    403: "Accès refusé.",
    404: "Élément introuvable.",
    409: "Cet élément existe déjà.",
    413: "Fichier trop volumineux (20 Mo maximum).",
    415: "Type de fichier non pris en charge (PDF ou TXT uniquement).",
    422: "Données invalides.",
    503: "Le service de génération est momentanément indisponible.",
}


class ApiError(Exception):
    """Erreur renvoyée par l'API, avec un message lisible par l'utilisateur."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _error_message(response: requests.Response) -> str:
    """Message de l'API (champ `detail` s'il est du texte), sinon message générique."""
    try:
        body = response.json()
    except ValueError:
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str) and detail.strip():
        return detail
    if response.status_code in GENERIC_MESSAGES:
        return GENERIC_MESSAGES[response.status_code]
    if response.status_code >= 500:
        return SERVER_ERROR_MESSAGE
    return UNREADABLE_MESSAGE


def _request(method: str, path: str, token: str | None = None, timeout: int = TIMEOUT, **kwargs):
    """Envoie la requête, renvoie le JSON (ou None pour un 204), lève ApiError sinon."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = requests.request(
            method, f"{BACKEND_URL}{path}", headers=headers, timeout=timeout, **kwargs
        )
    except requests.Timeout as exc:
        raise ApiError(TIMEOUT_MESSAGE) from exc
    except requests.RequestException as exc:
        raise ApiError(UNREACHABLE_MESSAGE) from exc
    if not response.ok:
        raise ApiError(_error_message(response), response.status_code)
    if response.status_code == 204:
        return None
    try:
        return response.json()
    except ValueError as exc:
        raise ApiError(UNREADABLE_MESSAGE, response.status_code) from exc


def health() -> bool:
    """Vrai si le backend répond sur /health (jamais d'exception)."""
    try:
        return requests.get(f"{BACKEND_URL}/health", timeout=5).ok
    except requests.RequestException:
        return False


def login(username: str, password: str) -> dict:
    """Connexion : renvoie access_token, token_type, role, username."""
    return _request("POST", "/auth/login", json={"username": username, "password": password})


def register(username: str, password: str) -> dict:
    """Inscription d'un étudiant : renvoie directement un token (même forme que login)."""
    return _request("POST", "/auth/register", json={"username": username, "password": password})


def me(token: str) -> dict:
    """Profil de l'utilisateur connecté : id, username, role."""
    return _request("GET", "/auth/me", token)


def list_documents(token: str) -> list[dict]:
    """Liste des documents indexés (plus récents d'abord)."""
    return _request("GET", "/documents", token)


def upload_document(token: str, filename: str, data: bytes, content_type: str) -> dict:
    """Envoie un fichier (champ multipart `file`) ; renvoie le document créé."""
    files = {"file": (filename, data, content_type)}
    return _request("POST", "/documents", token, timeout=UPLOAD_TIMEOUT, files=files)


def delete_document(token: str, document_id: int) -> None:
    """Supprime un document et ses segments (réservé à l'admin)."""
    _request("DELETE", f"/documents/{document_id}", token)


def chat(token: str, question: str, conversation_id: int | None = None) -> dict:
    """Pose une question ; sans conversation_id, le serveur crée une nouvelle conversation."""
    payload = {"question": question, "conversation_id": conversation_id}
    return _request("POST", "/chat", token, json=payload)


def list_conversations(token: str) -> list[dict]:
    """Conversations de l'utilisateur, les plus récentes d'abord."""
    return _request("GET", "/conversations", token)


def get_messages(token: str, conversation_id: int) -> list[dict]:
    """Messages d'une conversation, dans l'ordre chronologique."""
    return _request("GET", f"/conversations/{conversation_id}/messages", token)


def delete_conversation(token: str, conversation_id: int) -> None:
    """Supprime une conversation et ses messages."""
    _request("DELETE", f"/conversations/{conversation_id}", token)
