import pytest
from sqlalchemy import func, select

from app.db.models import Message
from app.db.session import SessionLocal
from app.services.llm import LLMError
from tests.test_api_helpers import (
    cleanup,
    client,
    make_answer,
    make_chunk,
    register_student,
)


@pytest.fixture(autouse=True)
def _isolation():
    yield
    cleanup()


def mock_rag(monkeypatch, answer=None, calls=None):
    def fake(db, question, history=None):
        if calls is not None:
            calls.append({"question": question, "history": history})
        return answer or make_answer()

    monkeypatch.setattr("app.services.rag.answer_question", fake)


def test_chat_without_token_returns_401():
    assert client.post("/chat", json={"question": "Bonjour ?"}).status_code == 401


def test_chat_rejects_too_short_question():
    _, headers = register_student()
    assert client.post("/chat", json={"question": "a"}, headers=headers).status_code == 422


def test_chat_creates_conversation_and_persists_two_messages(monkeypatch):
    mock_rag(monkeypatch)
    _, headers = register_student()
    question = "Quelles sont les conditions d'inscription en master ?"

    response = client.post("/chat", json={"question": question}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["answer"] == "Voici la réponse."
    assert body["answered"] is True
    assert isinstance(body["latency_ms"], int) and body["latency_ms"] >= 0
    assert body["sources"] == [
        {
            "document_id": 1,
            "document_name": "reglement.pdf",
            "page": 3,
            "excerpt": "Extrait du règlement intérieur.",
            "score": 0.91,
        }
    ]

    messages = client.get(f"/conversations/{body['conversation_id']}/messages", headers=headers)
    roles = [m["role"] for m in messages.json()]
    assert roles == ["user", "assistant"]
    assert messages.json()[0]["content"] == question
    assert messages.json()[1]["sources"][0]["document_name"] == "reglement.pdf"
    assert messages.json()[1]["answered"] is True


def test_conversation_title_is_first_60_chars_of_question(monkeypatch):
    mock_rag(monkeypatch)
    _, headers = register_student()
    question = "x" * 100
    client.post("/chat", json={"question": question}, headers=headers)
    conversations = client.get("/conversations", headers=headers).json()
    assert conversations[0]["title"] == "x" * 60


def test_excerpt_is_truncated_to_300_characters(monkeypatch):
    mock_rag(monkeypatch, make_answer(sources=[make_chunk(content="y" * 1000)]))
    _, headers = register_student()
    body = client.post("/chat", json={"question": "Une question ?"}, headers=headers).json()
    assert len(body["sources"][0]["excerpt"]) == 300


def test_unanswered_answer_is_stored_with_flag(monkeypatch):
    mock_rag(monkeypatch, make_answer(answer="Pas trouvé.", answered=False, sources=[]))
    _, headers = register_student()
    body = client.post("/chat", json={"question": "Question hors sujet ?"}, headers=headers).json()
    assert body["answered"] is False
    assert body["sources"] == []
    stored = client.get(f"/conversations/{body['conversation_id']}/messages", headers=headers)
    assert stored.json()[1]["answered"] is False


def test_history_excludes_current_question_and_is_limited_to_6(monkeypatch):
    calls: list[dict] = []
    mock_rag(monkeypatch, calls=calls)
    _, headers = register_student()

    first = client.post("/chat", json={"question": "Question numéro 0 ?"}, headers=headers).json()
    conversation_id = first["conversation_id"]
    assert calls[0]["history"] == []  # nouvelle conversation : pas d'historique

    for i in range(1, 5):  # 5 échanges au total = 10 messages en base
        client.post(
            "/chat",
            json={"question": f"Question numéro {i} ?", "conversation_id": conversation_id},
            headers=headers,
        )

    last_history = calls[-1]["history"]
    assert len(last_history) == 6
    assert all(set(m) == {"role", "content"} for m in last_history)
    assert "Question numéro 4 ?" not in [m["content"] for m in last_history]
    assert last_history[-1]["role"] == "assistant"


def test_chat_on_another_users_conversation_returns_404_and_writes_nothing(monkeypatch):
    mock_rag(monkeypatch)
    _, headers_a = register_student("a")
    _, headers_b = register_student("b")
    conversation_id = client.post(
        "/chat", json={"question": "Question de A ?"}, headers=headers_a
    ).json()["conversation_id"]

    response = client.post(
        "/chat",
        json={"question": "Intrusion de B ?", "conversation_id": conversation_id},
        headers=headers_b,
    )
    assert response.status_code == 404
    messages = client.get(f"/conversations/{conversation_id}/messages", headers=headers_a)
    assert len(messages.json()) == 2


def test_chat_with_unknown_conversation_returns_404(monkeypatch):
    mock_rag(monkeypatch)
    _, headers = register_student()
    response = client.post(
        "/chat", json={"question": "Bonjour ?", "conversation_id": 999999999}, headers=headers
    )
    assert response.status_code == 404


def test_llm_error_on_new_conversation_returns_503_and_stores_nothing(monkeypatch):
    def boom(db, question, history=None):
        raise LLMError("Quota du service de génération atteint.")

    monkeypatch.setattr("app.services.rag.answer_question", boom)
    _, headers = register_student()

    response = client.post("/chat", json={"question": "Une question ?"}, headers=headers)
    assert response.status_code == 503
    assert response.json()["detail"] == "Le service de génération est momentanément indisponible."
    assert client.get("/conversations", headers=headers).json() == []


def test_llm_error_on_existing_conversation_adds_no_assistant_message(monkeypatch):
    mock_rag(monkeypatch)
    _, headers = register_student()
    conversation_id = client.post(
        "/chat", json={"question": "Première question ?"}, headers=headers
    ).json()["conversation_id"]

    def boom(db, question, history=None):
        raise LLMError("Service indisponible.")

    monkeypatch.setattr("app.services.rag.answer_question", boom)
    response = client.post(
        "/chat",
        json={"question": "Deuxième question ?", "conversation_id": conversation_id},
        headers=headers,
    )
    assert response.status_code == 503

    with SessionLocal() as db:
        total = db.scalar(
            select(func.count()).select_from(Message).where(
                Message.conversation_id == conversation_id
            )
        )
        assistants = db.scalar(
            select(func.count()).select_from(Message).where(
                Message.conversation_id == conversation_id, Message.role == "assistant"
            )
        )
    assert (total, assistants) == (2, 1)  # seul l'échange réussi est conservé


def test_existing_conversation_moves_to_top_of_list(monkeypatch):
    mock_rag(monkeypatch)
    _, headers = register_student()
    older = client.post("/chat", json={"question": "Conversation ancienne ?"}, headers=headers)
    client.post("/chat", json={"question": "Conversation récente ?"}, headers=headers)
    older_id = older.json()["conversation_id"]

    client.post(
        "/chat",
        json={"question": "Relance de l'ancienne ?", "conversation_id": older_id},
        headers=headers,
    )
    assert client.get("/conversations", headers=headers).json()[0]["id"] == older_id


def test_no_stray_conversations_created_on_404(monkeypatch):
    mock_rag(monkeypatch)
    _, headers = register_student()
    client.post(
        "/chat", json={"question": "Bonjour ?", "conversation_id": 999999999}, headers=headers
    )
    assert client.get("/conversations", headers=headers).json() == []
