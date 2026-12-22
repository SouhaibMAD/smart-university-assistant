import pytest

from app.services import rag
from app.services.llm import LLMError
from app.services.types import REFUSAL_LLM, REFUSAL_THRESHOLD, RetrievedChunk


def _chunk(content="Le maximum est de 3 absences.", page=12, score=0.8) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=1,
        document_id=1,
        document_name="reglement.pdf",
        page=page,
        content=content,
        score=score,
    )


def _never(*_a, **_k):
    raise AssertionError("ne doit pas être appelé")


def test_aucun_chunk_refuse_sans_appeler_le_llm():
    res = rag.answer_question(None, "Question ?", retrieve_fn=lambda *_: [], llm_fn=_never)
    assert res.answered is False
    assert res.sources == []
    assert res.answer == rag.REFUSAL_MESSAGE
    assert res.refusal_reason == REFUSAL_THRESHOLD


def test_reponse_normale_avec_sources():
    chunks = [_chunk()]
    res = rag.answer_question(
        None,
        "Combien d'absences ?",
        retrieve_fn=lambda *_: chunks,
        llm_fn=lambda _m: "  3 absences (Source : reglement.pdf, p. 12).  ",
    )
    assert res.answered is True
    assert res.answer.startswith("3 absences")
    assert res.sources == chunks
    assert res.refusal_reason is None


@pytest.mark.parametrize("raw", ["[[NO_ANSWER]]", "Désolé. [[NO_ANSWER]]", "[[NO_ANSWER]] voilà"])
def test_no_answer_detecte_partout(raw):
    res = rag.answer_question(None, "Q ?", retrieve_fn=lambda *_: [_chunk()], llm_fn=lambda _m: raw)
    assert res.answered is False
    assert res.sources == []
    assert rag.NO_ANSWER_TOKEN not in res.answer
    assert res.refusal_reason == REFUSAL_LLM


def test_messages_construits_correctement():
    captured = {}

    def fake_llm(messages, **_kw):
        captured["m"] = messages
        return "ok"

    history = [{"role": "user", "content": f"q{i}"} for i in range(10)]
    history.append({"role": "system", "content": "intrus"})  # rôle invalide ignoré
    rag.answer_question(
        None,
        "Ma question ?",
        history=history,
        retrieve_fn=lambda *_: [_chunk(page=None)],
        llm_fn=fake_llm,
    )
    msgs = captured["m"]
    assert msgs[0]["role"] == "system"
    assert "[[NO_ANSWER]]" in msgs[0]["content"]
    assert all(m["content"] != "intrus" for m in msgs)
    assert len(msgs) == 1 + 5 + 1  # system + 5 derniers valides (6 pris, 1 invalide) + question
    last = msgs[-1]["content"]
    assert "reglement.pdf" in last and "QUESTION : Ma question ?" in last
    assert "p. " not in last  # page None : pas de mention de page


def test_erreur_llm_remonte():
    def boom(_m):
        raise LLMError("quota")

    with pytest.raises(LLMError):
        rag.answer_question(None, "Q ?", retrieve_fn=lambda *_: [_chunk()], llm_fn=boom)


def test_prompt_systeme_charge():
    prompt = rag._load_system_prompt()
    assert "[[NO_ANSWER]]" in prompt


def _c(name: str, page: int | None, score: float = 0.8) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=page or 0,
        document_id=1,
        document_name=name,
        page=page,
        content="x",
        score=score,
    )


HISTORY = [
    {"role": "user", "content": "Quel est le délai de réclamation ?"},
    {"role": "assistant", "content": "7 jours."},
]


def test_question_de_suivi_reecrite_pour_le_retrieval():
    seen, calls = {}, []

    def fake_retrieve(_db, q):
        seen["q"] = q
        return [_chunk()]

    def fake_llm(messages, **_kw):
        calls.append(messages)
        if len(calls) == 1:
            return "Quel est le délai de réclamation pour les rattrapages ?"
        return "Réponse (Source : reglement.pdf, p. 12)."

    res = rag.answer_question(
        None,
        "Et pour les rattrapages ?",
        history=HISTORY,
        retrieve_fn=fake_retrieve,
        llm_fn=fake_llm,
    )
    assert seen["q"] == "Quel est le délai de réclamation pour les rattrapages ?"
    assert len(calls) == 2
    assert "QUESTION : Et pour les rattrapages ?" in calls[1][-1]["content"]
    assert res.answered is True


def test_sans_historique_pas_de_reecriture():
    calls = []

    def fake_llm(messages, **_kw):
        calls.append(messages)
        return "ok"

    rag.answer_question(None, "Q ?", retrieve_fn=lambda *_: [_chunk()], llm_fn=fake_llm)
    assert len(calls) == 1


def test_reecriture_en_echec_retombe_sur_la_question_brute():
    seen, n = {}, {"i": 0}

    def fake_retrieve(_db, q):
        seen["q"] = q
        return [_chunk()]

    def fake_llm(_m, **_kw):
        n["i"] += 1
        if n["i"] == 1:
            raise LLMError("panne")
        return "ok"

    rag.answer_question(
        None,
        "Et pour les rattrapages ?",
        history=HISTORY,
        retrieve_fn=fake_retrieve,
        llm_fn=fake_llm,
    )
    assert seen["q"] == "Et pour les rattrapages ?"


def test_reecriture_trop_longue_ignoree():
    seen, n = {}, {"i": 0}

    def fake_retrieve(_db, q):
        seen["q"] = q
        return [_chunk()]

    def fake_llm(_m, **_kw):
        n["i"] += 1
        return "x" * 500 if n["i"] == 1 else "ok"

    rag.answer_question(
        None, "Et après ?", history=HISTORY, retrieve_fn=fake_retrieve, llm_fn=fake_llm
    )
    assert seen["q"] == "Et après ?"


def test_sources_filtrees_sur_les_citations():
    chunks = [_c("reglement.pdf", 12), _c("reglement.pdf", 5), _c("guide.pdf", 4)]
    out = rag.select_cited_sources("3 absences (Source : reglement.pdf, p. 12).", chunks)
    assert [(c.document_name, c.page) for c in out] == [("reglement.pdf", 12)]


def test_sources_plusieurs_pages():
    chunks = [_c("reglement.pdf", 12), _c("reglement.pdf", 5), _c("reglement.pdf", 9)]
    out = rag.select_cited_sources("(Source : reglement.pdf, pp. 12 et 5)", chunks)
    assert {c.page for c in out} == {12, 5}


def test_sources_document_cite_page_non_reconnue():
    chunks = [_c("reglement.pdf", 12), _c("guide.pdf", 4)]
    out = rag.select_cited_sources("Voir reglement.pdf, p. 99.", chunks)
    assert [c.document_name for c in out] == ["reglement.pdf"]


def test_sources_repli_sans_citation():
    chunks = [_c("a.pdf", 1), _c("b.pdf", 2), _c("c.pdf", 3), _c("d.pdf", 4)]
    out = rag.select_cited_sources("Réponse sans aucune citation.", chunks)
    assert out == chunks[:3]
