import pytest
from sqlalchemy import func, select

from app.db.models import Message
from app.db.session import SessionLocal
from tests.test_api_helpers import cleanup, client, make_answer, register_student


@pytest.fixture(autouse=True)
def _isolation(monkeypatch):
    monkeypatch.setattr(
        "app.services.rag.answer_question", lambda db, question, history=None: make_answer()
    )
    yield
    cleanup()


def ask(headers: dict, question: str, conversation_id: int | None = None) -> int:
    payload = {"question": question}
    if conversation_id is not None:
        payload["conversation_id"] = conversation_id
    response = client.post("/chat", json=payload, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["conversation_id"]


def test_conversations_require_login():
    assert client.get("/conversations").status_code == 401
    assert client.get("/conversations/1/messages").status_code == 401
    assert client.delete("/conversations/1").status_code == 401


def test_list_contains_only_my_conversations_newest_first():
    _, headers_a = register_student("a")
    _, headers_b = register_student("b")
    first = ask(headers_a, "Première conversation de A ?")
    second = ask(headers_a, "Deuxième conversation de A ?")
    ask(headers_b, "Conversation de B ?")

    ids = [c["id"] for c in client.get("/conversations", headers=headers_a).json()]
    assert ids == [second, first]


def test_messages_are_in_chronological_order():
    _, headers = register_student()
    conversation_id = ask(headers, "Question un ?")
    ask(headers, "Question deux ?", conversation_id)

    messages = client.get(f"/conversations/{conversation_id}/messages", headers=headers).json()
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    assert messages[0]["content"] == "Question un ?"
    assert messages[2]["content"] == "Question deux ?"
    assert [m["id"] for m in messages] == sorted(m["id"] for m in messages)


def test_user_cannot_read_another_users_conversation():
    _, headers_a = register_student("a")
    _, headers_b = register_student("b")
    conversation_id = ask(headers_b, "Question privée de B ?")

    response = client.get(f"/conversations/{conversation_id}/messages", headers=headers_a)
    assert response.status_code == 404  # 404 et non 403 : on ne révèle pas l'existence


def test_user_cannot_delete_another_users_conversation():
    _, headers_a = register_student("a")
    _, headers_b = register_student("b")
    conversation_id = ask(headers_b, "Question privée de B ?")

    assert client.delete(f"/conversations/{conversation_id}", headers=headers_a).status_code == 404
    still_there = client.get(f"/conversations/{conversation_id}/messages", headers=headers_b)
    assert still_there.status_code == 200
    assert len(still_there.json()) == 2


def test_unknown_conversation_returns_404_like_a_foreign_one():
    _, headers = register_student()
    assert client.get("/conversations/999999999/messages", headers=headers).status_code == 404
    assert client.delete("/conversations/999999999", headers=headers).status_code == 404


def test_delete_own_conversation_returns_204_and_removes_messages():
    _, headers = register_student()
    conversation_id = ask(headers, "À effacer ?")

    assert client.delete(f"/conversations/{conversation_id}", headers=headers).status_code == 204
    gone = client.get(f"/conversations/{conversation_id}/messages", headers=headers)
    assert gone.status_code == 404
    with SessionLocal() as db:
        remaining = db.scalar(
            select(func.count()).select_from(Message).where(
                Message.conversation_id == conversation_id
            )
        )
    assert remaining == 0
