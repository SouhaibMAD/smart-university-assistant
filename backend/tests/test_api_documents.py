import pymupdf
import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models import Chunk
from app.db.session import SessionLocal
from tests.test_api_helpers import (
    cleanup,
    client,
    create_admin,
    fake_embed_passages,
    register_student,
    txt_file,
)


@pytest.fixture(autouse=True)
def _isolation(monkeypatch):
    # Jamais de torch ni de modèle d'embeddings dans les tests.
    monkeypatch.setattr("app.services.embeddings.embed_passages", fake_embed_passages)
    yield
    cleanup()


def test_student_cannot_upload():
    _, headers = register_student()
    response = client.post("/documents", files=txt_file(), headers=headers)
    assert response.status_code == 403


def test_upload_without_token_returns_401():
    assert client.post("/documents", files=txt_file()).status_code == 401


def test_admin_upload_txt_returns_201_and_document():
    _, headers = create_admin()
    response = client.post("/documents", files=txt_file("Règlement des examens."), headers=headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "ready"
    assert body["file_type"] == "txt"
    assert body["num_chunks"] >= 1
    assert body["filename"].endswith(".txt")
    assert "sha256" not in body


def test_duplicate_upload_returns_409():
    _, headers = create_admin()
    files = txt_file("Contenu identique envoyé deux fois.")
    assert client.post("/documents", files=files, headers=headers).status_code == 201
    again = client.post("/documents", files=files, headers=headers)
    assert again.status_code == 409


def test_forbidden_extension_is_rejected():
    _, headers = create_admin()
    files = {"file": ("apitest_script.exe", b"MZ...", "application/octet-stream")}
    response = client.post("/documents", files=files, headers=headers)
    assert response.status_code == 415


def test_oversized_file_returns_413(monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_mb", 1)
    _, headers = create_admin()
    big = {"file": ("apitest_big.txt", b"a" * (1024 * 1024 + 1), "text/plain")}
    assert client.post("/documents", files=big, headers=headers).status_code == 413


def test_file_at_size_limit_is_accepted(monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_mb", 1)
    _, headers = create_admin()
    content = b"abcd " * 209715 + b"x"  # exactement 1 Mo, avec des espaces (le chunker les exige)
    assert len(content) == 1024 * 1024
    exact = {"file": ("apitest_exact.txt", content, "text/plain")}
    assert client.post("/documents", files=exact, headers=headers).status_code == 201


def test_empty_text_file_returns_422_with_message():
    _, headers = create_admin()
    response = client.post("/documents", files=txt_file("   \n  "), headers=headers)
    assert response.status_code == 422
    assert "texte exploitable" in response.json()["detail"]


def test_scanned_pdf_returns_422():
    pdf = pymupdf.open()
    pdf.new_page()  # page sans aucun texte, comme un scan
    data = pdf.tobytes()
    pdf.close()
    _, headers = create_admin()
    files = {"file": ("apitest_scan.pdf", data, "application/pdf")}
    response = client.post("/documents", files=files, headers=headers)
    assert response.status_code == 422
    assert "scanné" in response.json()["detail"]


def test_list_documents_requires_login_and_is_newest_first():
    assert client.get("/documents").status_code == 401

    _, admin = create_admin()
    first = client.post("/documents", files=txt_file("Premier."), headers=admin).json()
    second = client.post("/documents", files=txt_file("Second."), headers=admin).json()

    _, student = register_student()
    response = client.get("/documents", headers=student)
    assert response.status_code == 200
    ids = [d["id"] for d in response.json()]
    assert ids.index(second["id"]) < ids.index(first["id"])


def test_delete_document_cascades_chunks_then_404():
    _, admin = create_admin()
    document = client.post("/documents", files=txt_file("À supprimer."), headers=admin).json()

    with SessionLocal() as db:
        before = db.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.document_id == document["id"])
        )
    assert before >= 1

    assert client.delete(f"/documents/{document['id']}", headers=admin).status_code == 204

    with SessionLocal() as db:
        after = db.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.document_id == document["id"])
        )
    assert after == 0
    assert client.delete(f"/documents/{document['id']}", headers=admin).status_code == 404


def test_student_cannot_delete_document():
    _, admin = create_admin()
    document = client.post("/documents", files=txt_file("Protégé."), headers=admin).json()
    _, student = register_student()
    assert client.delete(f"/documents/{document['id']}", headers=student).status_code == 403
