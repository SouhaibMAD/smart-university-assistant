import math

import pytest

from app.core.config import get_settings
from app.services import embeddings


class FakeModel:
    def __init__(self, dim: int):
        self.dim = dim
        self.calls: list[dict] = []

    def encode(self, texts, **kwargs):
        self.calls.append({"texts": list(texts), **kwargs})
        return [[1.0] + [0.0] * (self.dim - 1) for _ in texts]


@pytest.fixture
def fake(monkeypatch):
    model = FakeModel(get_settings().embedding_dim)
    monkeypatch.setattr(embeddings, "_get_model", lambda: model)
    return model


def test_passages_prefix(fake):
    embeddings.embed_passages(["Bonjour", "Salut"])
    assert fake.calls[0]["texts"] == ["passage: Bonjour", "passage: Salut"]


def test_query_prefix(fake):
    embeddings.embed_query("Quelle est la règle ?")
    assert fake.calls[0]["texts"] == ["query: Quelle est la règle ?"]


def test_normalisation_et_batch_demandes(fake):
    embeddings.embed_passages(["a"])
    assert fake.calls[0]["normalize_embeddings"] is True
    assert fake.calls[0]["batch_size"] == embeddings.BATCH_SIZE


def test_liste_vide_ne_charge_pas_le_modele(monkeypatch):
    def boom():
        raise AssertionError("le modèle ne doit pas être chargé")

    monkeypatch.setattr(embeddings, "_get_model", boom)
    assert embeddings.embed_passages([]) == []


def test_formes_de_sortie(fake):
    dim = get_settings().embedding_dim
    out = embeddings.embed_passages(["a", "b", "c"])
    assert len(out) == 3 and all(len(v) == dim for v in out)
    assert len(embeddings.embed_query("q")) == dim


def test_dimension_incorrecte_leve_erreur(monkeypatch):
    monkeypatch.setattr(embeddings, "_get_model", lambda: FakeModel(10))
    with pytest.raises(RuntimeError, match="Dimension"):
        embeddings.embed_query("q")


@pytest.mark.slow
def test_modele_reel():
    pytest.importorskip("sentence_transformers")
    embeddings._get_model.cache_clear()
    docs = embeddings.embed_passages(
        [
            "Le nombre maximal d'absences autorisées par module est fixé à trois.",
            "La cafétéria propose un menu végétarien le jeudi.",
        ]
    )
    q = embeddings.embed_query("Combien d'absences peut-on avoir dans un module ?")
    assert len(q) == get_settings().embedding_dim
    assert math.isclose(sum(x * x for x in q), 1.0, abs_tol=1e-3)
    sim = [sum(a * b for a, b in zip(q, d, strict=True)) for d in docs]
    assert sim[0] > sim[1]
