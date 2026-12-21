from fastapi.testclient import TestClient

from app.main import app


def test_metrics_endpoint_returns_200():
    response = TestClient(app).get("/metrics")
    assert response.status_code == 200
    assert "http_request" in response.text


def test_business_counters_are_exposed():
    from app.core import metrics

    metrics.CHAT_REQUESTS.labels(answered="false").inc()
    metrics.REFUSALS.labels(reason="threshold").inc()
    metrics.LLM_ERRORS.inc()
    body = TestClient(app).get("/metrics").text
    assert 'sua_chat_requests_total{answered="false"}' in body
    assert 'sua_refusals_total{reason="threshold"}' in body
    assert "sua_llm_errors_total" in body
