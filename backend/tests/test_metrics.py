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


def test_latency_buckets_allow_p95_above_3s():
    client = TestClient(app)
    client.get("/health")
    body = client.get("/metrics").text
    assert 'http_request_duration_seconds_bucket{handler="/health",le="3.0"' in body
    assert 'http_request_duration_seconds_bucket{handler="/health",le="30.0"' in body
