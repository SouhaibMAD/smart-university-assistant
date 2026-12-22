"""Scénario de bout en bout, tout réel : upload -> question -> sources, puis refus hors corpus.

Vrai modèle d'embeddings et vrai LLM Groq : aucun faux. Lancement séparé :
    docker compose exec backend pytest -q -m "slow and llm" tests/test_e2e.py
Ignoré (skip) si GROQ_API_KEY est vide, AVANT tout chargement de modèle (skipif évalué à la
collecte). Le document importé porte le préfixe apitest_ et est supprimé dans un bloc finally.
"""

import uuid

import pytest

from app.core.config import get_settings
from tests.test_api_helpers import PREFIX, cleanup, client, create_admin, register_student

pytestmark = [
    pytest.mark.slow,
    pytest.mark.llm,
    pytest.mark.skipif(not get_settings().groq_api_key, reason="GROQ_API_KEY vide"),
]

# Texte distinctif et assez long (faits inventés très précis) : un document d'une seule ligne
# peut être écarté par le seuil MIN_SCORE. Si ce test est refusé par le seuil, allonger le texte.
DOCUMENT = (
    "Le club de robotique sous-marine Nautilus-Zeta de l'école organise chaque printemps la "
    "régate des drones lacustres sur le lac du barrage de Bin El Ouidane. "
    "La régate des drones lacustres de l'édition 2026 a été remportée par l'équipe Hippocampe-42, "
    "qui a bouclé le parcours de trois bouées en 17 minutes et 38 secondes. "
    "L'équipe Hippocampe-42 pilotait un drone baptisé Tortue-Lune, propulsé par quatre hélices "
    "carénées et équipé d'un sonar artisanal. "
    "La deuxième place de la régate des drones lacustres 2026 est revenue à l'équipe Murène-Bleue. "
    "Les inscriptions à la régate des drones lacustres se font auprès du club Nautilus-Zeta."
)
QUESTION = "Quelle équipe a remporté la régate des drones lacustres du club Nautilus-Zeta en 2026 ?"
OFF_TOPIC = "Quel est le menu de la cafétéria demain ?"


def test_upload_question_sources_then_off_topic_refusal():
    filename = f"{PREFIX}_e2e_{uuid.uuid4().hex[:8]}.txt"
    try:
        _, admin = create_admin()
        upload = client.post(
            "/documents",
            files={"file": (filename, DOCUMENT.encode("utf-8"), "text/plain")},
            headers=admin,
        )
        assert upload.status_code == 201, upload.text
        assert upload.json()["status"] == "ready"

        _, student = register_student()
        response = client.post("/chat", json={"question": QUESTION}, headers=student)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["answered"] is True, body["answer"]
        assert "Hippocampe-42" in body["answer"]
        assert filename in [s["document_name"] for s in body["sources"]]

        refused = client.post("/chat", json={"question": OFF_TOPIC}, headers=student)
        assert refused.status_code == 200, refused.text
        assert refused.json()["answered"] is False
        assert refused.json()["sources"] == []
    finally:
        cleanup()  # supprime les utilisateurs et documents apitest_ (dont celui importé ici)
