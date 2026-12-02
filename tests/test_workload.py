from fastapi.testclient import TestClient

from conftest import load_app


def test_error_fault_is_visible_without_failing_health():
    module = load_app("workload")
    with TestClient(module.app) as client:
        assert client.get("/health").status_code == 200
        faulted = client.post("/admin/fault", json={"mode": "errors"})
        assert faulted.json()["error_rate"] == 1.0
        assert client.get("/health").status_code == 200
        assert client.post("/work").status_code == 500
        client.post("/admin/fault", json={"mode": "healthy"})


def test_slow_fault_raises_reported_latency():
    module = load_app("workload")
    with TestClient(module.app) as client:
        client.post("/admin/fault", json={"mode": "slow"})
        assert client.get("/metrics").json()["latency_ms"] >= 1500
        client.post("/admin/fault", json={"mode": "healthy"})
