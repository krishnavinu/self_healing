import json

from fastapi.testclient import TestClient

from conftest import load_app
from routing import choose_target, load_targets


class Memory:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value


def test_choose_target_round_robins():
    targets = [{"name": "a", "url": "http://a"}, {"name": "b", "url": "http://b"}]
    first, cursor = choose_target(targets, 0)
    second, cursor = choose_target(targets, cursor)
    third, _ = choose_target(targets, cursor)
    assert [first["name"], second["name"], third["name"]] == ["a", "b", "a"]


def test_load_targets_rejects_garbage():
    redis = Memory()
    redis.set("routing:catalog", "not-json")
    assert load_targets(redis, "catalog") == []
    redis.set("routing:catalog", json.dumps([{"name": "catalog-1", "url": "http://catalog-1:8000"}]))
    assert load_targets(redis, "catalog")[0]["name"] == "catalog-1"


def test_gateway_returns_503_without_targets():
    module = load_app("gateway")
    with TestClient(module.app) as client:
        response = client.get("/api/catalog/work")
        assert response.status_code == 503


def test_gateway_proxies_only_published_targets(monkeypatch):
    module = load_app("gateway")
    calls = []

    class FakeResponse:
        status_code = 200
        content = b'{"ok": true}'
        headers = {"content-type": "application/json"}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def request(self, method, url, **kwargs):
            calls.append(url)
            return FakeResponse()

    monkeypatch.setattr(module.httpx, "AsyncClient", FakeClient)
    with TestClient(module.app) as client:
        client.app.state.redis.set(
            "routing:catalog",
            json.dumps(
                [
                    {"name": "catalog-1", "url": "http://catalog-1:8000"},
                    {"name": "catalog-2", "url": "http://catalog-2:8000"},
                ]
            ),
        )
        first = client.post("/api/catalog/work")
        second = client.post("/api/catalog/work")
        assert first.status_code == 200
        assert second.status_code == 200
        assert first.headers["x-upstream-instance"] == "catalog-1"
        assert second.headers["x-upstream-instance"] == "catalog-2"
        assert calls == ["http://catalog-1:8000/work", "http://catalog-2:8000/work"]
