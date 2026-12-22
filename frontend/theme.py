"""Habillage commun des pages (charte vert et blanc de l'EMSI).

Appelé en tête de chaque page : `theme.apply(titre, sous_titre)`. Les couleurs de base sont dans
.streamlit/config.toml ; ce module ajoute un bandeau d'en-tête et quelques règles CSS.
"""

import streamlit as st

GREEN = "#00843D"
GREEN_DARK = "#00602C"
GREEN_LIGHT = "#F2F8F4"

CSS = f"""
<style>
.block-container {{ padding-top: 3.2rem; max-width: 1100px; }}
/* La page d'accueil s'appelle « app » (nom du fichier) dans le menu : on affiche « Accueil ». */
span[label="app"] p {{ font-size: 0; }}
span[label="app"] p::after {{ content: "Accueil"; font-size: .875rem; }}
[data-testid="stSidebarNavLink"][aria-current="page"] {{ background: #DCEFE3; }}
.sua-header {{
    background: linear-gradient(90deg, {GREEN_DARK} 0%, {GREEN} 100%);
    color: #FFFFFF; border-radius: 12px; padding: 1.1rem 1.4rem; margin-bottom: 1.2rem;
}}
.sua-header .sua-brand {{ font-size: .78rem; letter-spacing: .12em; opacity: .85; }}
.sua-header h1 {{ color: #FFFFFF; font-size: 1.7rem; margin: .15rem 0 .2rem 0; padding: 0; }}
.sua-header p {{ margin: 0; opacity: .92; font-size: .95rem; }}
[data-testid="stSidebar"] {{ background: {GREEN_LIGHT}; border-right: 3px solid {GREEN}; }}
.stButton > button, .stFormSubmitButton > button {{ border-radius: 8px; }}
[data-testid="stMetric"] {{
    background: #FFFFFF; border: 1px solid #DDE9E1; border-left: 4px solid {GREEN};
    border-radius: 8px; padding: .6rem .8rem;
}}
[data-testid="stExpander"] details {{ border-color: #DDE9E1; border-radius: 8px; }}
h2, h3 {{ color: {GREEN_DARK}; }}
</style>
"""


def apply(title: str, subtitle: str = "") -> None:
    """Injecte le style commun et affiche le bandeau vert de la page."""
    st.markdown(CSS, unsafe_allow_html=True)
    sub = f"<p>{subtitle}</p>" if subtitle else ""
    st.markdown(
        f'<div class="sua-header"><div class="sua-brand">EMSI · SMART UNIVERSITY ASSISTANT'
        f"</div><h1>{title}</h1>{sub}</div>",
        unsafe_allow_html=True,
    )


def footer() -> None:
    """Pied de page commun : rappel de la source des réponses."""
    st.markdown(
        f'<hr style="border-color: {GREEN_LIGHT}; margin-top: 2rem;">'
        '<p style="text-align: center; color: #6B7C72; font-size: .8rem;">'
        "EMSI · Smart University Assistant — les réponses proviennent des documents officiels "
        "de l'école ; vérifiez les informations importantes auprès de l'administration.</p>",
        unsafe_allow_html=True,
    )
