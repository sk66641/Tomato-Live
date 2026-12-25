from fastapi.testclient import TestClient

from app.main import app


def test_root_and_health_endpoints_are_available():
    with TestClient(app) as client:
        root_response = client.get("/")
        health_response = client.get("/health")

    assert root_response.status_code == 200
    assert root_response.json() == {"service": "Tomato Live API", "status": "ok"}
    assert health_response.status_code == 200
    assert health_response.json() == {"status": "ok"}
