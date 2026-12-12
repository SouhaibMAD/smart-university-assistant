from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.db.models import Document, Message
from app.db.session import SessionLocal
from tests.test_api_helpers import (
    cleanup,
    client,
    create_admin,
    fake_embed_passages,
    make_answer,
    n8n_headers,
    register_student,
    txt_file,
)


@pytest.fixture(autouse=True)
def _isolation(monkeypatch):
    monkeypatch.setattr("app.services.embeddings.embed_passages", fake_embed_passages)
    yield
    cleanup()


def ask_unanswered(monkeypatch, headers: dict, question: str, answered: bool = False) -> int:
    monkeypatch.setattr(
        "app.services.rag.answer_question",
        lambda db, q, history=None: make_answer(
            answer="Réponse.", answered=answered, sources=[]
        ),
    )
    response = client.post("/chat", json={"question": question}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["conversation_id"]


# ---------- authentification par clé ----------

def test_ingest_without_key_returns_401():
    assert client.post("/internal/ingest", files=txt_file()).status_code == 401


def test_ingest_with_wrong_key_returns_401():
    response = client.post(
        "/internal/ingest", files=txt_file(), headers={"X-API-Key": "mauvaise-cle"}
    )
    assert response.status_code == 401


def test_ingest_with_non_ascii_key_returns_401_not_500():
    response = client.post(
        "/internal/ingest", files=txt_file(), headers={"X-API-Key": "clé-é".encode()}
    )
    assert response.status_code == 401


def test_jwt_alone_is_not_enough_for_internal_routes():
    _, admin = create_admin()
    assert client.post("/internal/ingest", files=txt_file(), headers=admin).status_code == 401
    assert client.get("/internal/stats/unanswered", headers=admin).status_code == 401


def test_stats_without_key_returns_401():
    assert client.get("/internal/stats/unanswered").status_code == 401


# ---------- /internal/ingest ----------

def test_ingest_with_key_returns_201_and_no_uploader():
    response = client.post(
        "/internal/ingest", files=txt_file("Document déposé par n8n."), headers=n8n_headers()
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "ready"
    with SessionLocal() as db:
        document = db.scalar(select(Document).where(Document.id == body["id"]))
        assert document.uploaded_by is None


def test_ingest_duplicate_returns_409_and_bad_extension_415():
    files = txt_file("Doublon via n8n.")
    assert client.post("/internal/ingest", files=files, headers=n8n_headers()).status_code == 201
    assert client.post("/internal/ingest", files=files, headers=n8n_headers()).status_code == 409
    bad = {"file": ("apitest_x.docx", b"PK", "application/octet-stream")}
    assert client.post("/internal/ingest", files=bad, headers=n8n_headers()).status_code == 415


# ---------- /internal/stats/unanswered ----------

def test_unanswered_lists_only_unanswered_questions(monkeypatch):
    _, headers = register_student()
    missed = ask_unanswered(monkeypatch, headers, "Question sans réponse ?")
    answered = ask_unanswered(monkeypatch, headers, "Question répondue ?", answered=True)

    response = client.get("/internal/stats/unanswered", headers=n8n_headers())
    assert response.status_code == 200
    by_conversation = {q["conversation_id"]: q for q in response.json()}
    assert by_conversation[missed]["question"] == "Question sans réponse ?"
    assert "asked_at" in by_conversation[missed]
    assert answered not in by_conversation


def test_unanswered_lists_all_unanswered_of_same_user(monkeypatch):
    _, headers = register_student()
    missed = [
        ask_unanswered(monkeypatch, headers, f"Question sans réponse numéro {i} ?")
        for i in range(3)
    ]
    answered = ask_unanswered(monkeypatch, headers, "Question répondue ?", answered=True)

    response = client.get("/internal/stats/unanswered", headers=n8n_headers())

    assert response.status_code == 200
    ids = {q["conversation_id"] for q in response.json()}
    assert set(missed) <= ids
    assert answered not in ids


def test_unanswered_respects_days_window(monkeypatch):
    _, headers = register_student()
    conversation_id = ask_unanswered(monkeypatch, headers, "Vieille question sans réponse ?")
    ten_days_ago = datetime.now(timezone.utc) - timedelta(days=10)
    with SessionLocal() as db:
        db.execute(
            update(Message)
            .where(Message.conversation_id == conversation_id, Message.role == "user")
            .values(created_at=ten_days_ago)
        )
        db.commit()

    def ids(days: int) -> set[int]:
        response = client.get(f"/internal/stats/unanswered?days={days}", headers=n8n_headers())
        assert response.status_code == 200
        return {q["conversation_id"] for q in response.json()}

    assert conversation_id not in ids(7)
    assert conversation_id in ids(30)


@pytest.mark.parametrize("days", [0, -1, 91])
def test_unanswered_days_out_of_range_returns_422(days):
    response = client.get(f"/internal/stats/unanswered?days={days}", headers=n8n_headers())
    assert response.status_code == 422