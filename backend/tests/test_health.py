from fastapi.testclient import TestClient

from app.main import app


def test_health():
    # Pas de `with` : on ne déclenche pas le lifespan (pas de base nécessaire)
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_root():
    response = TestClient(app).get("/")
    assert response.status_code == 200
    assert response.json() == {
        "service": "Smart University Assistant",
        "status": "ok",
        "docs": "/docs",
    }


def test_health_rejects_post():
    response = TestClient(app).post("/health")
    assert response.status_code == 405


def test_unknown_route_returns_404():
    response = TestClient(app).get("/route-inexistante")
    assert response.status_code == 404
