"""Page de chat : questions, réponses avec sources, historique des conversations.

Périmètre : Hafsa (feature/streamlit-ui).
Un message est toujours un dictionnaire {"role", "content", "sources", "answered"},
de la même forme que `MessageOut` de l'API.
"""

from datetime import datetime

import streamlit as st

import api_client
import theme

QUESTION_MIN, QUESTION_MAX = 3, 1000
TITLE_MAX = 24
NOT_FOUND_WARNING = "⚠️ Information non trouvée dans les documents disponibles"
SESSION_EXPIRED = "Session expirée, veuillez vous reconnecter."


def check_access() -> None:
    """Arrête la page si l'utilisateur n'est pas connecté."""
    if not st.session_state.get("token"):
        st.warning("Vous devez être connecté pour accéder à l'assistant.")
        st.page_link("app.py", label="Aller à la connexion", icon="🎓")
        st.stop()


def init_state() -> None:
    """Crée les clés de session du chat si elles n'existent pas encore."""
    st.session_state.setdefault("conversation_id", None)
    st.session_state.setdefault("messages", [])
    st.session_state.setdefault("conversations", None)
    st.session_state.setdefault("pending_question", None)
    st.session_state.setdefault("confirm_delete_id", None)


def back_to_login() -> None:
    """Session expirée (401) : on vide la session, on pose un message et on revient à l'accueil."""
    st.session_state.clear()
    st.session_state["flash"] = SESSION_EXPIRED
    st.switch_page("app.py")


def handle_error(error: api_client.ApiError) -> None:
    """Affiche une erreur de l'API ; 401 renvoie à la connexion, 404 repart à zéro."""
    if error.status_code == 401:
        back_to_login()
    st.error(error.message)
    if error.status_code == 404:
        start_new_conversation()
        st.session_state["conversations"] = None


def start_new_conversation() -> None:
    """Repart d'une conversation vide (le serveur la créera à la première question)."""
    st.session_state["conversation_id"] = None
    st.session_state["messages"] = []


def format_date(iso_date: str) -> str:
    """Date ISO de l'API -> « jj/mm HH:MM » (heure UTC)."""
    return datetime.fromisoformat(iso_date).strftime("%d/%m %H:%M")


def short_title(title: str) -> str:
    """Titre tronqué pour tenir dans la barre latérale."""
    return title if len(title) <= TITLE_MAX else title[:TITLE_MAX].rstrip() + "…"


def load_conversations() -> list[dict]:
    """Liste des conversations, chargée une fois puis gardée dans la session."""
    if st.session_state["conversations"] is None:
        try:
            st.session_state["conversations"] = api_client.list_conversations(
                st.session_state["token"]
            )
        except api_client.ApiError as error:
            handle_error(error)
            return []
    return st.session_state["conversations"]


def open_conversation(conversation_id: int) -> None:
    """Charge (une seule fois) les messages d'une conversation passée."""
    try:
        messages = api_client.get_messages(st.session_state["token"], conversation_id)
    except api_client.ApiError as error:
        handle_error(error)
        return
    st.session_state["conversation_id"] = conversation_id
    st.session_state["messages"] = messages
    st.session_state["pending_question"] = None


def delete_conversation(conversation_id: int) -> None:
    """Supprime une conversation confirmée ; vide l'écran si c'était celle affichée."""
    try:
        api_client.delete_conversation(st.session_state["token"], conversation_id)
    except api_client.ApiError as error:
        handle_error(error)
        return
    if st.session_state["conversation_id"] == conversation_id:
        start_new_conversation()
    st.session_state["confirm_delete_id"] = None
    st.session_state["conversations"] = None
    st.rerun()


def show_delete_confirmation(conversation: dict) -> None:
    """Deuxième temps de la suppression : « Confirmer » ou « Annuler »."""
    st.warning(f"Supprimer « {short_title(conversation['title'])} » ?")
    confirm_col, cancel_col = st.columns(2)
    if confirm_col.button("✅ Confirmer", key=f"confirm_{conversation['id']}"):
        delete_conversation(conversation["id"])
    if cancel_col.button("✖ Annuler", key=f"cancel_{conversation['id']}"):
        st.session_state["confirm_delete_id"] = None
        st.rerun()


def show_conversation_row(conversation: dict) -> None:
    """Une conversation de la barre latérale : bouton d'ouverture, date et bouton 🗑."""
    open_col, delete_col = st.columns([5, 1])
    if open_col.button(short_title(conversation["title"]), key=f"open_{conversation['id']}"):
        open_conversation(conversation["id"])
    open_col.caption(format_date(conversation["updated_at"]))
    if delete_col.button("🗑", key=f"delete_{conversation['id']}", help="Supprimer"):
        st.session_state["confirm_delete_id"] = conversation["id"]
    if st.session_state["confirm_delete_id"] == conversation["id"]:
        show_delete_confirmation(conversation)


def show_sidebar() -> None:
    """Barre latérale : nouvelle conversation et historique."""
    with st.sidebar:
        st.write(f"Connecté : **{st.session_state['username']}**")
        if st.button("➕ Nouvelle conversation"):
            start_new_conversation()
            st.session_state["pending_question"] = None
        st.subheader("Mes conversations")
        conversations = load_conversations()
        if not conversations:
            st.caption("Aucune conversation.")
        for conversation in conversations:
            show_conversation_row(conversation)


def render_sources(sources: list[dict]) -> None:
    """Expander « Sources (n) » : document, page, score en %, extrait."""
    with st.expander(f"📚 Sources ({len(sources)})"):
        for source in sources:
            page = f", page {source['page']}" if source["page"] is not None else ", sans page"
            score = round(source["score"] * 100)
            st.markdown(f"**{source['document_name']}**{page} · pertinence : {score} %")
            st.caption(source["excerpt"])


def render_message(message: dict) -> None:
    """Affiche un message (nouveau ou rechargé depuis l'historique) de la même façon."""
    with st.chat_message(message["role"]):
        if message["role"] == "assistant" and message["answered"] is False:
            st.warning(NOT_FOUND_WARNING)
            st.caption(message["content"])
            return
        st.markdown(message["content"])
        if message["sources"]:
            render_sources(message["sources"])


def question_is_valid(question: str) -> bool:
    """Contrôle la question avant l'appel (mêmes limites que l'API : 3 à 1000 caractères)."""
    if not question:
        st.warning("Veuillez saisir une question.")
        return False
    if len(question) < QUESTION_MIN:
        st.warning(f"La question doit contenir au moins {QUESTION_MIN} caractères.")
        return False
    if len(question) > QUESTION_MAX:
        st.error(f"La question ne doit pas dépasser {QUESTION_MAX} caractères.")
        return False
    return True


def ask(question: str) -> None:
    """Envoie la question ; en cas de succès, ajoute la question et la réponse puis relance."""
    try:
        with st.spinner("Recherche dans les documents…"):
            response = api_client.chat(
                st.session_state["token"], question, st.session_state["conversation_id"]
            )
    except api_client.ApiError as error:
        if error.status_code is None:  # serveur injoignable ou délai dépassé
            st.session_state["pending_question"] = question
        handle_error(error)
        return
    st.session_state["conversation_id"] = response["conversation_id"]
    st.session_state["messages"].append(
        {"role": "user", "content": question, "sources": None, "answered": None}
    )
    st.session_state["messages"].append(
        {
            "role": "assistant",
            "content": response["answer"],
            "sources": response["sources"],
            "answered": response["answered"],
        }
    )
    st.session_state["pending_question"] = None
    # Nouvelle conversation ou conversation remontée en tête : la liste est à recharger.
    st.session_state["conversations"] = None
    st.rerun()


def show_pending_question() -> None:
    """Question non envoyée (serveur injoignable) : on la réaffiche avec « Réessayer »."""
    question = st.session_state["pending_question"]
    st.info(f"Question non envoyée : « {question} »")
    if st.button("↻ Réessayer"):
        ask(question)


theme.apply("Assistant", "Réponses issues des documents de l'école, avec leurs sources.")
check_access()
init_state()
show_sidebar()

for message in st.session_state["messages"]:
    render_message(message)

typed = st.chat_input("Posez votre question sur l'université…")
if typed is not None:
    question = typed.strip()
    if question_is_valid(question):
        ask(question)
if st.session_state["pending_question"]:
    show_pending_question()
