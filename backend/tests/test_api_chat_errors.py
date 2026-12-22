"""Erreurs de /chat : le 503 ne doit jamais divulguer le détail de l'exception."""

import pytest

from app.services.llm import LLMError
from tests.test_api_helpers import cleanup, client, register_student


@pytest.fixture(autouse=True)
def _isolation():
    yield
    cleanup()


def test_chat_503_has_fixed_message_and_creates_no_conversation(monkeypatch):
    _, headers = register_student()

    def boom(db, question, history=None):
        raise LLMError("cle-api-secrete-xyz")

    monkeypatch.setattr("app.services.rag.answer_question", boom)

    response = client.post("/chat", json={"question": "Une question ?"}, headers=headers)

    assert response.status_code == 503
    assert "cle-api-secrete-xyz" not in response.text
    assert client.get("/conversations", headers=headers).json() == []
