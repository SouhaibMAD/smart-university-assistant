from types import SimpleNamespace

import httpx
import pytest
from groq import APIConnectionError, APITimeoutError

from app.core.config import get_settings
from app.services import llm


class _FakeCompletions:
    def __init__(self, content: str | None = None, exc: Exception | None = None):
        self.content, self.exc, self.kwargs = content, exc, {}

    def create(self, **kwargs):
        self.kwargs = kwargs
        if self.exc:
            raise self.exc
        message = SimpleNamespace(content=self.content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _patch_client(monkeypatch, completions: _FakeCompletions) -> None:
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    monkeypatch.setattr(llm, "_get_client", lambda: client)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Bonjour", "Bonjour"),
        ("<think>je réfléchis</think>\n\nRéponse", "Réponse"),
        ("raisonnement sans balise ouvrante</think>Réponse", "Réponse"),
        ("<think>tronqué sans fin", ""),
        ("  espaces  ", "espaces"),
    ],
)
def test_strip_reasoning(raw, expected):
    assert llm.strip_reasoning(raw) == expected


def test_generate_ok_et_parametres(monkeypatch):
    fake = _FakeCompletions(content="<think>x</think>Bonjour")
    _patch_client(monkeypatch, fake)
    out = llm.generate([{"role": "user", "content": "salut"}], temperature=0.5, max_tokens=50)
    assert out == "Bonjour"
    assert fake.kwargs["temperature"] == 0.5
    assert fake.kwargs["max_tokens"] == 50
    assert fake.kwargs["model"] == get_settings().groq_model


def test_generate_reponse_vide(monkeypatch):
    _patch_client(monkeypatch, _FakeCompletions(content="<think>seulement</think>"))
    with pytest.raises(llm.LLMError):
        llm.generate([{"role": "user", "content": "salut"}])


@pytest.mark.parametrize("exc_cls", [APIConnectionError, APITimeoutError])
def test_generate_erreurs_reseau(monkeypatch, exc_cls):
    request = httpx.Request("POST", "https://api.groq.com")
    exc = exc_cls(request=request)
    _patch_client(monkeypatch, _FakeCompletions(exc=exc))
    with pytest.raises(llm.LLMError):
        llm.generate([{"role": "user", "content": "salut"}])


@pytest.mark.slow
@pytest.mark.llm
@pytest.mark.skipif(not get_settings().groq_api_key, reason="GROQ_API_KEY absente")
def test_generate_reel():
    out = llm.generate([{"role": "user", "content": "Réponds uniquement par : OK"}], max_tokens=200)
    assert "<think>" not in out
    assert out


def test_generate_envoie_reasoning_effort(monkeypatch):
    fake = _FakeCompletions(content="Bonjour")
    _patch_client(monkeypatch, fake)
    monkeypatch.setattr(get_settings(), "groq_reasoning_effort", "none")
    llm.generate([{"role": "user", "content": "salut"}])
    assert fake.kwargs["extra_body"] == {"reasoning_effort": "none"}


def test_generate_sans_reasoning_effort(monkeypatch):
    fake = _FakeCompletions(content="Bonjour")
    _patch_client(monkeypatch, fake)
    monkeypatch.setattr(get_settings(), "groq_reasoning_effort", "")
    llm.generate([{"role": "user", "content": "salut"}])
    assert "extra_body" not in fake.kwargs
