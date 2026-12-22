"""Outils partagés par les tests d'API (pas de test ici).

conftest.py n'est pas dans le périmètre de cette PR : les fixtures sont déclarées dans chaque
fichier de test, et la logique commune est dans ce module.
Base réelle ; `rag.answer_question` et les embeddings sont remplacés par des faux.
"""

import math
import random
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.core.config import get_settings
from app.core.security import hash_password
from app.db import crud
from app.db.models import Document, User
from app.db.session import SessionLocal
from app.main import app
from app.services.types import RagAnswer, RetrievedChunk

PREFIX = "apitest"
PASSWORD = "motdepasse123"

client = TestClient(app)


def unique(label: str = "") -> str:
    return f"{PREFIX}_{label}_{uuid.uuid4().hex[:10]}"


def register_student(label: str = "etu") -> tuple[str, dict]:
    """Inscrit un étudiant via l'API. Retourne (username, en-têtes d'authentification)."""
    username = unique(label)
    response = client.post("/auth/register", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return username, bearer(response.json()["access_token"])


def create_admin(label: str = "adm") -> tuple[str, dict]:
    """Crée un admin directement en base (register ne peut pas) puis se connecte."""
    username = unique(label)
    with SessionLocal() as db:
        crud.create_user(db, username, hash_password(PASSWORD), role="admin")
    response = client.post("/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return username, bearer(response.json()["access_token"])


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def n8n_headers() -> dict:
    return {"X-API-Key": get_settings().n8n_api_key}


def fake_embed_passages(texts: list[str]) -> list[list[float]]:
    """Vecteurs de la bonne dimension, normalisés et différents d'un texte à l'autre.

    Des vecteurs tous identiques dégradent l'index HNSW partagé avec test_retrieval.
    """
    dim = get_settings().embedding_dim
    vectors = []
    for text in texts:
        rng = random.Random(text)
        vec = [rng.uniform(-1.0, 1.0) for _ in range(dim)]
        norm = math.sqrt(sum(v * v for v in vec))
        vectors.append([v / norm for v in vec])
    return vectors


def txt_file(content: str | None = None, name: str | None = None) -> dict:
    """Fichier TXT unique (le contenu l'est : sinon le 2e test déclencherait un doublon)."""
    text = content if content is not None else f"Contenu de test {uuid.uuid4()}."
    filename = name or f"{PREFIX}_{uuid.uuid4().hex[:8]}.txt"
    return {"file": (filename, text.encode("utf-8"), "text/plain")}


def make_chunk(**overrides) -> RetrievedChunk:
    values = {
        "chunk_id": 1,
        "document_id": 1,
        "document_name": "reglement.pdf",
        "page": 3,
        "content": "Extrait du règlement intérieur.",
        "score": 0.91,
    }
    values.update(overrides)
    return RetrievedChunk(**values)


def make_answer(answer="Voici la réponse.", answered=True, sources=None) -> RagAnswer:
    return RagAnswer(
        answer=answer,
        answered=answered,
        sources=[make_chunk()] if sources is None else sources,
    )


def cleanup() -> None:
    """Supprime tout ce que les tests ont créé (utilisateurs, conversations, documents)."""
    with SessionLocal() as db:
        db.execute(delete(User).where(User.username.like(f"{PREFIX}\\_%")))
        db.execute(delete(Document).where(Document.filename.like(f"{PREFIX}\\_%")))
        db.commit()
