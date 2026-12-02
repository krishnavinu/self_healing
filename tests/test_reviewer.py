import hashlib
import hmac
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from conftest import load_app
from diff_features import analyze
from github_api import fetch_snapshot, parse_webhook, verify_signature
from review_store import ReviewStore
from risk_model import review_diff


RISKY = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1,2 +10,4 @@
+API_KEY = "sk_live_abc123XYZ"
+subprocess.run(cmd, shell=True)
"""

CLEAN = """diff --git a/math.py b/math.py
--- a/math.py
+++ b/math.py
@@ -1,2 +1,3 @@
+def add(a, b):
+    return a + b
"""

SQL = """diff --git a/db.py b/db.py
--- a/db.py
+++ b/db.py
@@ -1,1 +1,2 @@
+cursor.execute("SELECT * FROM users WHERE id = " + user_id)
+result = eval(payload)
+except:
+pickle.loads(blob)
"""


def test_rules_find_secret_and_shell_with_line_numbers():
    features = analyze(RISKY)
    rules = {comment["rule"] for comment in features.comments}
    assert rules == {"secret", "shell"}
    secret = next(comment for comment in features.comments if comment["rule"] == "secret")
    assert secret["line"] == 10
    assert secret["file"] == "app.py"


def test_review_scores_risky_above_clean():
    risky = review_diff(RISKY, "leaked key")
    clean = review_diff(CLEAN, "add helper")
    assert risky["risk_level"] == "high"
    assert clean["risk_level"] == "low"
    assert risky["risk_score"] > clean["risk_score"]
    assert {comment["rule"] for comment in risky["comments"]} >= {"secret", "shell"}
    assert clean["comments"] == []


def test_sql_eval_pickle_and_bare_except():
    features = analyze(SQL)
    assert {comment["rule"] for comment in features.comments} >= {
        "sql",
        "eval",
        "pickle",
        "bare_except",
    }


def test_signature_round_trip():
    body = b'{"ok": true}'
    secret = "shh"
    digest = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert verify_signature(secret, body, digest) is True
    assert verify_signature(secret, body, "sha256=nope") is False
    assert verify_signature("", body, "") is True


def test_webhook_and_poll_are_stored(monkeypatch, tmp_path):
    monkeypatch.setenv("REVIEWER_DB", str(tmp_path / "reviewer.db"))
    monkeypatch.setenv("WEBHOOK_SECRET", "shh")
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    monkeypatch.setenv("GITHUB_REPO", "octocat/hello")
    module = load_app("reviewer")
    payload = {
        "action": "opened",
        "sender": {"login": "krishna"},
        "pull_request": {
            "title": "Add retry",
            "html_url": "https://example/pr/1",
            "updated_at": "2026-01-01T00:00:00Z",
        },
    }
    raw = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(b"shh", raw, hashlib.sha256).hexdigest()

    class Response:
        def __init__(self, payload):
            self._payload = payload
            self.text = ""

        def json(self):
            return self._payload

        def raise_for_status(self):
            return None

    class Client:
        def get(self, url, headers=None, params=None, timeout=None):
            if url.endswith("/pulls"):
                return Response(
                    [
                        {
                            "number": 7,
                            "title": "Fix retry",
                            "user": {"login": "krishna"},
                            "html_url": "https://example/7",
                            "updated_at": "2026-01-02T00:00:00Z",
                        }
                    ]
                )
            if url.endswith("/actions/runs"):
                return Response(
                    {
                        "workflow_runs": [
                            {
                                "name": "ci",
                                "status": "completed",
                                "conclusion": "success",
                                "head_branch": "main",
                                "html_url": "https://example/run/1",
                                "updated_at": "2026-01-02T00:00:00Z",
                            }
                        ]
                    }
                )
            if url.endswith("/events"):
                return Response(
                    [{"type": "PushEvent", "actor": {"login": "krishna"}, "created_at": "2026-01-02T00:00:00Z"}]
                )
            raise AssertionError(url)

    with TestClient(module.app) as client:
        denied = client.post(
            "/webhooks/github",
            content=raw,
            headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=nope", "Content-Type": "application/json"},
        )
        assert denied.status_code == 401
        accepted = client.post(
            "/webhooks/github",
            content=raw,
            headers={
                "X-GitHub-Event": "pull_request",
                "X-Hub-Signature-256": signature,
                "Content-Type": "application/json",
            },
        )
        assert accepted.status_code == 200
        activity = client.get("/activity").json()["activity"]
        assert activity[0]["event"] == "pull_request.opened"
        polled = module.sync_github(client.app.state.store, client=Client())
        assert polled["configured"] is True
        assert polled["runs"] == 1
        names = [item["name"] for item in client.get("/pipelines").json()["pipelines"]]
        assert names == ["ci"]


def test_parse_workflow_run_becomes_a_pipeline():
    parsed = parse_webhook(
        "workflow_run",
        {
            "action": "completed",
            "sender": {"login": "github"},
            "workflow_run": {
                "name": "ci",
                "status": "completed",
                "conclusion": "failure",
                "head_branch": "main",
                "html_url": "https://example/run/9",
                "updated_at": "2026-01-03T00:00:00Z",
            },
        },
    )
    assert parsed["pipeline"]["conclusion"] == "failure"
    assert parsed["activity"]["event"] == "workflow_run.completed"


def test_git_range_rejects_flags():
    module = load_app("reviewer")
    with pytest.raises(HTTPException):
        module.diff_from_git("--output=/tmp/x")


def test_review_endpoint_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("REVIEWER_DB", str(tmp_path / "reviewer.db"))
    module = load_app("reviewer")
    with TestClient(module.app) as client:
        response = client.post("/review", json={"diff": CLEAN, "title": "math"})
        assert response.status_code == 200
        assert response.json()["risk_level"] == "low"
        assert client.get("/reviews").json()["reviews"][0]["title"] == "math"


def test_fetch_snapshot_shapes_the_payload():
    class Response:
        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            return None

    class Client:
        def get(self, url, headers=None, params=None, timeout=None):
            if url.endswith("/pulls"):
                return Response([])
            if url.endswith("/actions/runs"):
                return Response({"workflow_runs": []})
            if url.endswith("/events"):
                return Response([])
            raise AssertionError(url)

    snapshot = fetch_snapshot("octocat/hello", "token", Client())
    assert snapshot == {"pulls": [], "runs": [], "events": []}


def test_duplicate_activity_is_stored_once():
    store = ReviewStore(":memory:")
    item = {"ts": "t", "source": "poll", "event": "push", "actor": "a", "title": "main", "url": ""}
    store.add_activity(item)
    store.add_activity(item)
    assert len(store.list_activity()) == 1
