"""Tests d'interface sans navigateur (streamlit.testing.v1.AppTest), API simulée.

Usage, depuis la racine du dépôt :
    python frontend/tests/verif_ui_apptest.py
Les fonctions de api_client sont remplacées par de fausses fonctions : aucun serveur requis.
"""

import sys
from pathlib import Path
from unittest import mock

FRONTEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRONTEND))

from streamlit.testing.v1 import AppTest  # noqa: E402

import api_client  # noqa: E402

APP = str(FRONTEND / "app.py")
STUDENT = {"token": "faux-token", "username": "hafsa", "role": "student"}
ADMIN = {"token": "faux-token", "username": "admin", "role": "admin"}
SOURCE = {
    "document_id": 1,
    "document_name": "frais-et-financement.txt",
    "page": 3,
    "excerpt": "Frais de scolarité : 44 100 Dh/an",
    "score": 0.87,
}
results: list[bool] = []


def check(name: str, condition: bool) -> None:
    results.append(bool(condition))
    print(f"[{'OK' if condition else 'ÉCHEC'}] {name}")


def texts(elements) -> list[str]:
    return [e.value for e in elements]


def page(path: str, state: dict | None = None) -> AppTest:
    """Ouvre app.py puis la page demandée, avec un état de session donné."""
    at = AppTest.from_file(APP, default_timeout=30)
    for key, value in (state or {}).items():
        at.session_state[key] = value
    at.run()
    at.switch_page(path)
    at.run()
    return at


def answer(answered: bool, sources: list) -> dict:
    return {
        "conversation_id": 7,
        "answer": "Les frais sont de 44 100 Dh/an.",
        "answered": answered,
        "sources": sources,
        "latency_ms": 900,
    }


def test_guards() -> None:
    with mock.patch.object(api_client, "health", return_value=True):
        at = page("pages/1_Chat.py")
        check(
            "(a) Chat sans token : avertissement", any("connecté" in w for w in texts(at.warning))
        )
        check("(a) Chat sans token : aucune zone de saisie (st.stop)", len(at.chat_input) == 0)
        at = page("pages/2_Admin.py", STUDENT)
        check(
            "(b) Admin avec rôle student : refus",
            "Accès réservé aux administrateurs" in texts(at.error),
        )
        check("(b) Admin avec rôle student : rien d'autre (st.stop)", len(at.button) == 0)


def test_answers() -> None:
    with mock.patch.multiple(
        api_client, health=mock.DEFAULT, list_conversations=mock.DEFAULT, chat=mock.DEFAULT
    ) as fakes:
        fakes["health"].return_value = True
        fakes["list_conversations"].return_value = []
        fakes["chat"].return_value = answer(False, [])
        at = page("pages/1_Chat.py", STUDENT)
        check("(e) Aucune conversation. affiché", "Aucune conversation." in texts(at.caption))
        at.chat_input[0].set_value("Quel est le menu de la cafétéria demain ?").run()
        check(
            "(c) answered=False : avertissement « Information non trouvée… »",
            any("Information non trouvée" in w for w in texts(at.warning)),
        )
        check("(c) answered=False : pas d'expander de sources", len(at.expander) == 0)

        fakes["chat"].return_value = answer(True, [SOURCE])
        at.chat_input[0].set_value("Quels sont les frais du cycle ingénieur ?").run()
        labels = [e.label for e in at.expander]
        check("(d) Expander « 📚 Sources (1) »", "📚 Sources (1)" in labels)
        md = " ".join(texts(at.markdown))
        check("(d) Score en pourcentage (87 %) et page", "87 %" in md and "page 3" in md)
        check("La 2e question réutilise conversation_id=7", fakes["chat"].call_args.args[2] == 7)


def test_validation() -> None:
    with mock.patch.multiple(
        api_client, health=mock.DEFAULT, list_conversations=mock.DEFAULT, chat=mock.DEFAULT
    ) as fakes:
        fakes["health"].return_value = True
        fakes["list_conversations"].return_value = []
        at = page("pages/1_Chat.py", STUDENT)
        for value, label in (("   ", "vide"), ("ok", "2 caractères"), ("a" * 1001, "1001 car.")):
            at.chat_input[0].set_value(value).run()
            shown = texts(at.warning) + texts(at.error)
            check(f"(f) Question {label} : message affiché", len(shown) > 0)
        check("(f) Aucun appel à chat() pour ces trois questions", fakes["chat"].call_count == 0)


def test_errors() -> None:
    with mock.patch.multiple(
        api_client, health=mock.DEFAULT, list_conversations=mock.DEFAULT, chat=mock.DEFAULT
    ) as fakes:
        fakes["health"].return_value = True
        fakes["list_conversations"].return_value = []
        fakes["chat"].side_effect = api_client.ApiError(
            "Le service de génération est momentanément indisponible.", 503
        )
        at = page("pages/1_Chat.py", STUDENT)
        at.chat_input[0].set_value("Quels sont les frais ?").run()
        check(
            "503 : message fixe affiché",
            "Le service de génération est momentanément indisponible." in texts(at.error),
        )
        check("503 : rien ajouté à l'historique", at.session_state["messages"] == [])
        check("503 : conversation_id inchangé (None)", at.session_state["conversation_id"] is None)

        fakes["chat"].side_effect = api_client.ApiError(api_client.UNREACHABLE_MESSAGE, None)
        at.chat_input[0].set_value("Quels sont les frais ?").run()
        check(
            "Injoignable : question conservée",
            at.session_state["pending_question"] == "Quels sont les frais ?",
        )
        retry = [b for b in at.button if b.label == "↻ Réessayer"]
        check("Injoignable : bouton « ↻ Réessayer » affiché", len(retry) == 1)
        fakes["chat"].side_effect = None
        fakes["chat"].return_value = answer(True, [SOURCE])
        retry[0].click().run()
        check(
            "Réessayer : la question est renvoyée et la réponse affichée",
            len(at.session_state["messages"]) == 2 and at.session_state["pending_question"] is None,
        )

        fakes["chat"].side_effect = api_client.ApiError("Token invalide ou expiré.", 401)
        at.chat_input[0].set_value("Quels sont les frais ?").run()
        check(
            "401 : retour à l'accueil avec message flash",
            any("Session expirée" in w for w in texts(at.warning))
            and "token" not in at.session_state,
        )


def test_conversations() -> None:
    conv = {
        "id": 7,
        "title": "Quels sont les frais du cycle ingénieur ?",
        "created_at": "2026-12-14T00:37:27Z",
        "updated_at": "2026-12-14T00:38:00Z",
    }
    history = [
        {
            "id": 1,
            "role": "user",
            "content": "Quels sont les frais ?",
            "sources": None,
            "answered": None,
            "created_at": "2026-12-14T00:37:27Z",
        },
        {
            "id": 2,
            "role": "assistant",
            "content": "44 100 Dh/an.",
            "sources": [SOURCE],
            "answered": True,
            "created_at": "2026-12-14T00:37:28Z",
        },
    ]
    with mock.patch.multiple(
        api_client,
        health=mock.DEFAULT,
        list_conversations=mock.DEFAULT,
        get_messages=mock.DEFAULT,
        delete_conversation=mock.DEFAULT,
    ) as fakes:
        fakes["health"].return_value = True
        fakes["list_conversations"].return_value = [conv]
        fakes["get_messages"].return_value = history
        at = page("pages/1_Chat.py", STUDENT)
        open_button = [b for b in at.button if b.key == "open_7"][0]
        check(
            f"Barre latérale : titre tronqué ({open_button.label}) + date jj/mm HH:MM",
            open_button.label == "Quels sont les frais du…" and "14/12 00:38" in texts(at.caption),
        )
        open_button.click().run()
        check(
            "Réouverture : messages ET sources affichés (même render_message)",
            "📚 Sources (1)" in [e.label for e in at.expander],
        )
        at.run()
        check(
            "Pas d'appel inutile au rerun (liste chargée 1 fois)",
            fakes["list_conversations"].call_count == 1 and fakes["get_messages"].call_count == 1,
        )
        [b for b in at.button if b.key == "delete_7"][0].click().run()
        check(
            "Suppression : premier clic = demande de confirmation, aucun appel",
            any("Supprimer « " in w for w in texts(at.warning))
            and fakes["delete_conversation"].call_count == 0,
        )
        [b for b in at.button if b.key == "confirm_7"][0].click().run()
        check(
            "Suppression confirmée : appel API et écran vidé",
            fakes["delete_conversation"].call_count == 1 and at.session_state["messages"] == [],
        )


def test_admin() -> None:
    doc = {
        "id": 1,
        "filename": "frais-et-financement.txt",
        "file_type": "txt",
        "size_bytes": 3129,
        "num_pages": None,
        "num_chunks": 4,
        "status": "ready",
        "created_at": "2026-12-14T00:37:27.162927Z",
    }
    with mock.patch.multiple(
        api_client, health=mock.DEFAULT, list_documents=mock.DEFAULT, delete_document=mock.DEFAULT
    ) as fakes:
        fakes["health"].return_value = True
        fakes["list_documents"].return_value = []
        at = page("pages/2_Admin.py", ADMIN)
        check("(e) Aucun document. affiché", "Aucun document." in texts(at.info))
        fakes["list_documents"].return_value = [doc]
        [b for b in at.button if b.label == "🔄 Rafraîchir"][0].click().run()
        table = at.dataframe[0].value
        check(
            "Tableau : colonnes attendues",
            list(table.columns)
            == ["Nom", "Type", "Pages", "Segments", "Statut", "Date d'import (UTC)"],
        )
        check(
            "Tableau : num_pages null -> tiret, date formatée",
            table.iloc[0]["Pages"] == "-"
            and table.iloc[0]["Date d'import (UTC)"] == "14/12/2026 00:37",
        )
        [b for b in at.button if b.label == "🗑 Supprimer"][0].click().run()
        check(
            "Suppression document : confirmation demandée, aucun appel",
            fakes["delete_document"].call_count == 0
            and any("Supprimer « " in w for w in texts(at.warning)),
        )
        [b for b in at.button if b.label == "✖ Annuler"][0].click().run()
        check("Annuler : aucun appel de suppression", fakes["delete_document"].call_count == 0)
        [b for b in at.button if b.label == "🗑 Supprimer"][0].click().run()
        [b for b in at.button if b.label == "✅ Confirmer"][0].click().run()
        check(
            "Confirmer : suppression appelée avec le bon id",
            fakes["delete_document"].call_args.args[1] == 1,
        )


def test_home() -> None:
    import streamlit as st

    st.cache_data.clear()  # l'état du backend est mis en cache 10 s par app.py
    with mock.patch.multiple(api_client, health=mock.DEFAULT, register=mock.DEFAULT) as fakes:
        fakes["health"].return_value = False
        fakes["register"].return_value = {
            "access_token": "t",
            "token_type": "bearer",
            "role": "student",
            "username": "hafsa",
        }
        at = AppTest.from_file(APP, default_timeout=30).run()
        check(
            "Accueil : backend arrêté -> « Backend injoignable. »",
            "Backend injoignable." in texts(at.error),
        )
        at.text_input[2].input("hafsa")
        at.text_input[3].input("motdepasse1")
        at.text_input[4].input("autre-mot")
        at.button[1].click().run()
        check(
            "Inscription : confirmation différente refusée sans appel",
            fakes["register"].call_count == 0 and len(at.warning) > 0,
        )
        at.text_input[4].input("motdepasse1")
        at.button[1].click().run()
        check(
            "Inscription réussie : connecté directement",
            at.session_state["token"] == "t" and any("Bienvenue" in s for s in texts(at.success)),
        )
        [b for b in at.button if b.label == "Déconnexion"][0].click().run()
        check(
            "Déconnexion : session vidée, formulaires réaffichés",
            "token" not in at.session_state and len(at.tabs) == 2,
        )
        check("Aucune exception dans l'accueil", len(at.exception) == 0)


if __name__ == "__main__":
    for test in (
        test_guards,
        test_answers,
        test_validation,
        test_errors,
        test_conversations,
        test_admin,
        test_home,
    ):
        print(f"--- {test.__name__}")
        test()
    print(f"\n{sum(results)}/{len(results)} vérifications réussies.")
    sys.exit(0 if all(results) else 1)
