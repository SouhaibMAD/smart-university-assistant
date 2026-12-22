"""Page d'accueil : état du backend, connexion, inscription, déconnexion.

Périmètre : Hafsa (feature/streamlit-ui).
Après connexion, `st.session_state` contient `token`, `username` et `role`.
"""

import streamlit as st

import api_client
import theme

st.set_page_config(page_title="Smart University Assistant", page_icon="🎓", layout="wide")

USERNAME_MIN, USERNAME_MAX = 3, 50
PASSWORD_MIN, PASSWORD_MAX = 8, 128


@st.cache_data(ttl=10)
def backend_is_up() -> bool:
    """État du backend, mis en cache 10 s (donnée globale, pas une donnée utilisateur)."""
    return api_client.health()


def save_session(token_response: dict) -> None:
    """Enregistre le token, le nom et le rôle renvoyés par l'API, puis relance la page."""
    st.session_state["token"] = token_response["access_token"]
    st.session_state["username"] = token_response["username"]
    st.session_state["role"] = token_response["role"]
    st.rerun()


def registration_error(username: str, password: str, confirmation: str) -> str | None:
    """Contrôle les champs d'inscription avant l'appel ; renvoie le message d'erreur ou None."""
    if not USERNAME_MIN <= len(username) <= USERNAME_MAX:
        return f"L'identifiant doit contenir entre {USERNAME_MIN} et {USERNAME_MAX} caractères."
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        return f"Le mot de passe doit contenir entre {PASSWORD_MIN} et {PASSWORD_MAX} caractères."
    if password != confirmation:
        return "Les deux mots de passe ne sont pas identiques."
    return None


def show_login_form() -> None:
    """Formulaire de connexion."""
    with st.form("login_form"):
        username = st.text_input("Identifiant")
        password = st.text_input("Mot de passe", type="password")
        submitted = st.form_submit_button("Se connecter", type="primary")
    if not submitted:
        return
    if not username.strip() or not password:
        st.warning("Renseignez l'identifiant et le mot de passe.")
        return
    try:
        save_session(api_client.login(username.strip(), password))
    except api_client.ApiError as error:
        st.error(error.message)


def show_register_form() -> None:
    """Formulaire d'inscription : l'utilisateur est connecté directement en cas de succès."""
    with st.form("register_form"):
        username = st.text_input("Identifiant (3 à 50 caractères)")
        password = st.text_input("Mot de passe (8 à 128 caractères)", type="password")
        confirmation = st.text_input("Confirmation du mot de passe", type="password")
        submitted = st.form_submit_button("Créer mon compte", type="primary")
    if not submitted:
        return
    username = username.strip()
    message = registration_error(username, password, confirmation)
    if message:
        st.warning(message)
        return
    try:
        save_session(api_client.register(username, password))
    except api_client.ApiError as error:
        st.error(error.message)


def show_welcome() -> None:
    """Accueil de l'utilisateur connecté et bouton de déconnexion."""
    role_label = "administrateur" if st.session_state["role"] == "admin" else "étudiant"
    st.success(f"Bienvenue {st.session_state['username']} (rôle : {role_label}).")
    st.page_link("pages/1_Chat.py", label="Ouvrir l'assistant", icon="💬")
    if st.session_state["role"] == "admin":
        st.page_link("pages/2_Admin.py", label="Gérer les documents", icon="📂")
    if st.button("Déconnexion"):
        st.session_state.clear()
        st.rerun()


theme.apply(
    "Smart University Assistant",
    "Posez vos questions sur l'école : réponses issues des documents officiels, "
    "avec leurs sources.",
)

if backend_is_up():
    st.success("Backend joignable.")
else:
    st.error("Backend injoignable.")

if "flash" in st.session_state:
    st.warning(st.session_state.pop("flash"))

if st.session_state.get("token"):
    show_welcome()
else:
    login_tab, register_tab = st.tabs(["Connexion", "Inscription"])
    with login_tab:
        show_login_form()
    with register_tab:
        show_register_form()

theme.footer()
