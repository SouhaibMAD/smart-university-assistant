"""Page d'administration des documents : import, liste, suppression.

Périmètre : Hafsa (feature/streamlit-ui).
Réservée au rôle `admin` (le serveur refuse de toute façon les autres rôles par un 403).
"""

from datetime import datetime

import pandas as pd
import streamlit as st

import api_client
import theme

SESSION_EXPIRED = "Session expirée, veuillez vous reconnecter."


def back_to_login() -> None:
    """Session expirée (401) : on vide la session, on pose un message et on revient à l'accueil."""
    st.session_state.clear()
    st.session_state["flash"] = SESSION_EXPIRED
    st.switch_page("app.py")


def check_access() -> None:
    """Arrête la page si l'utilisateur n'est pas connecté ou n'est pas administrateur."""
    if not st.session_state.get("token"):
        st.warning("Vous devez être connecté pour accéder à cette page.")
        st.page_link("app.py", label="Aller à la connexion", icon="🎓")
        st.stop()
    if st.session_state.get("role") != "admin":
        st.error("Accès réservé aux administrateurs")
        st.stop()


def load_documents() -> list[dict]:
    """Liste des documents, chargée une seule fois puis gardée dans la session."""
    if st.session_state.get("documents") is None:
        try:
            st.session_state["documents"] = api_client.list_documents(st.session_state["token"])
        except api_client.ApiError as error:
            if error.status_code == 401:
                back_to_login()
            st.error(error.message)
            return []
    return st.session_state["documents"]


def import_one(file) -> tuple[str, str]:
    """Importe un fichier ; renvoie (niveau, texte) : niveau = success, warning ou error."""
    try:
        document = api_client.upload_document(
            st.session_state["token"], file.name, file.getvalue(), file.type or "text/plain"
        )
    except api_client.ApiError as error:
        if error.status_code == 401:
            back_to_login()
        if error.status_code == 409:
            return "warning", f"⚠️ {file.name} : doublon (déjà importé)"
        return "error", f"❌ {file.name} : {error.message}"
    n = document["num_chunks"]
    return "success", f"✅ {file.name} : importé ({n} segment{'s' if n > 1 else ''})"


def import_files(files: list) -> None:
    """Importe les fichiers un par un avec une barre de progression et garde les résultats."""
    progress = st.progress(0.0, text="Import en cours…")
    results = []
    for index, file in enumerate(files, start=1):
        progress.progress((index - 1) / len(files), text=f"Import de {file.name}…")
        results.append(import_one(file))
    progress.progress(1.0, text="Import terminé.")
    st.session_state["import_results"] = results
    st.session_state["documents"] = None
    st.session_state["uploader_key"] = st.session_state.get("uploader_key", 0) + 1
    st.rerun()


def show_import_section() -> None:
    """Zone d'import multi-fichiers et résultats du dernier import."""
    st.subheader("Importer des documents")
    files = st.file_uploader(
        "Fichiers PDF ou TXT (20 Mo maximum chacun)",
        type=["pdf", "txt"],
        accept_multiple_files=True,
        key=f"uploader_{st.session_state.get('uploader_key', 0)}",
    )
    if st.button("Importer", type="primary", disabled=not files):
        import_files(files)
    for level, text in st.session_state.pop("import_results", []):
        getattr(st, level)(text)


def format_date(iso_date: str) -> str:
    """Date ISO de l'API -> « jj/mm/aaaa HH:MM » (heure UTC)."""
    return datetime.fromisoformat(iso_date).strftime("%d/%m/%Y %H:%M")


def show_documents_table(documents: list[dict]) -> None:
    """Tableau des documents (sans l'index)."""
    rows = [
        {
            "Nom": doc["filename"],
            "Type": doc["file_type"].upper(),
            "Pages": "-" if doc["num_pages"] is None else str(doc["num_pages"]),
            "Segments": doc["num_chunks"],
            "Statut": doc["status"],
            "Date d'import (UTC)": format_date(doc["created_at"]),
        }
        for doc in documents
    ]
    st.dataframe(pd.DataFrame(rows), hide_index=True)


def delete_selected(document: dict) -> None:
    """Supprime le document confirmé, puis recharge la liste."""
    try:
        api_client.delete_document(st.session_state["token"], document["id"])
    except api_client.ApiError as error:
        if error.status_code == 401:
            back_to_login()
        st.error(error.message)
        return
    st.session_state["pending_delete"] = None
    st.session_state["documents"] = None
    st.session_state["delete_message"] = f"🗑 {document['filename']} supprimé."
    st.rerun()


def show_delete_section(documents: list[dict]) -> None:
    """Suppression en deux temps : choix + « Supprimer », puis « Confirmer » ou « Annuler »."""
    st.subheader("Supprimer un document")
    by_name = {f"{doc['filename']} (id {doc['id']})": doc for doc in documents}
    choice = st.selectbox("Document à supprimer", list(by_name))
    if st.button("🗑 Supprimer"):
        st.session_state["pending_delete"] = by_name[choice]
    pending = st.session_state.get("pending_delete")
    if pending is None:
        return
    st.warning(f"Supprimer « {pending['filename']} » et tous ses segments ?")
    confirm_col, cancel_col = st.columns(2)
    if confirm_col.button("✅ Confirmer"):
        delete_selected(pending)
    if cancel_col.button("✖ Annuler"):
        st.session_state["pending_delete"] = None
        st.rerun()


theme.apply(
    "Administration des documents", "Importer, consulter et supprimer les documents indexés."
)
check_access()
show_import_section()

st.subheader("Documents indexés")
if st.button("🔄 Rafraîchir"):
    st.session_state["documents"] = None
if "delete_message" in st.session_state:
    st.success(st.session_state.pop("delete_message"))
documents = load_documents()
if documents:
    show_documents_table(documents)
    show_delete_section(documents)
else:
    st.info("Aucun document.")
