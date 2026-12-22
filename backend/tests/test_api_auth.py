import time

import pytest
from jose import jwt

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.db import crud
from app.db.session import SessionLocal
from tests.test_api_helpers import (
    PASSWORD,
    bearer,
    cleanup,
    client,
    create_admin,
    register_student,
    unique,
)


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    cleanup()


# ---------- security.py (unitaire) ----------


def test_password_is_hashed_with_bcrypt_and_verified():
    hashed = hash_password("secret-pass-1")
    assert hashed != "secret-pass-1"
    assert hashed.startswith("$2")
    assert verify_password("secret-pass-1", hashed)
    assert not verify_password("autre", hashed)


def test_verify_password_rejects_malformed_hash():
    assert verify_password("x", "pas-un-hash") is False


def test_token_contains_expected_claims():
    token = create_access_token(42, "alice", "student")
    settings = get_settings()
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    assert payload["sub"] == "42"
    assert payload["username"] == "alice"
    assert payload["role"] == "student"
    remaining = payload["exp"] - time.time()
    assert 0 < remaining <= settings.jwt_expire_minutes * 60


def test_decode_rejects_garbage_and_wrong_signature():
    with pytest.raises(ValueError):
        decode_access_token("nimporte.quoi.ici")
    forged = jwt.encode({"sub": "1"}, "mauvais-secret", algorithm="HS256")
    with pytest.raises(ValueError):
        decode_access_token(forged)


# ---------- /auth/register ----------


def test_register_returns_token_and_student_role():
    username = unique("reg")
    response = client.post("/auth/register", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "student"
    assert body["username"] == username
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert "password" not in body and "password_hash" not in body


def test_register_cannot_self_assign_admin_role():
    username = unique("evil")
    response = client.post(
        "/auth/register",
        json={"username": username, "password": PASSWORD, "role": "admin"},
    )
    assert response.status_code == 200
    assert response.json()["role"] == "student"
    with SessionLocal() as db:
        assert crud.get_user_by_username(db, username).role == "student"


def test_register_duplicate_username_returns_409():
    username, _ = register_student("dup")
    response = client.post("/auth/register", json={"username": username, "password": PASSWORD})
    assert response.status_code == 409


def test_register_rejects_short_password():
    response = client.post(
        "/auth/register", json={"username": unique("short"), "password": "court"}
    )
    assert response.status_code == 422


def test_register_stores_a_hash_not_the_password():
    username, _ = register_student("hash")
    with SessionLocal() as db:
        stored = crud.get_user_by_username(db, username).password_hash
    assert stored != PASSWORD
    assert verify_password(PASSWORD, stored)


# ---------- /auth/login ----------


def test_login_success():
    username, _ = register_student("login")
    response = client.post("/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    assert response.json()["username"] == username


def test_login_wrong_password_and_unknown_user_give_same_401():
    username, _ = register_student("wrongpw")
    wrong_password = client.post("/auth/login", json={"username": username, "password": "faux"})
    unknown_user = client.post(
        "/auth/login", json={"username": unique("ghost"), "password": PASSWORD}
    )
    assert wrong_password.status_code == 401
    assert unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()


# ---------- /auth/me et dépendances ----------


def test_me_returns_user_without_password_hash():
    username, headers = register_student("me")
    response = client.get("/auth/me", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["username"] == username
    assert body["role"] == "student"
    assert set(body) == {"id", "username", "role"}


def test_missing_token_returns_401():
    assert client.get("/auth/me").status_code == 401


def test_invalid_token_returns_401():
    assert client.get("/auth/me", headers=bearer("pas.un.jwt")).status_code == 401


def test_expired_token_returns_401():
    settings = get_settings()
    expired = jwt.encode(
        {"sub": "1", "username": "x", "role": "student", "exp": int(time.time()) - 60},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    assert client.get("/auth/me", headers=bearer(expired)).status_code == 401


def test_token_of_deleted_user_returns_401():
    username, headers = register_student("gone")
    cleanup()
    assert client.get("/auth/me", headers=headers).status_code == 401
    assert username


def test_student_on_admin_route_returns_403():
    _, headers = register_student("noadmin")
    assert client.delete("/documents/1", headers=headers).status_code == 403


def test_admin_passes_admin_check():
    _, headers = create_admin()
    # 404 (document inexistant) et non 403 : le contrôle de rôle est passé.
    assert client.delete("/documents/999999999", headers=headers).status_code == 404
