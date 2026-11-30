import pytest

from app.db.session import init_db


@pytest.fixture(scope="session", autouse=True)
def _init_database():
    """Crée l'extension pgvector et les tables avant les tests (base vide en CI)."""
    init_db()
