"""GitHub activity, pull requests, and Actions runs.

Network calls stay in this module. The reviewer stores whatever comes back and
keeps working when the token is absent.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone


def verify_signature(secret: str, body: bytes, header: str) -> bool:
    if not secret:
        return True
    if not header:
        return False
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    expected = "sha256=" + digest
    return hmac.compare_digest(expected, header)


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "self-healing-reviewer",
    }


def fetch_snapshot(repo: str, token: str, client) -> dict:
    headers = _headers(token)
    base = f"https://api.github.com/repos/{repo}"
    pulls = _get(client, f"{base}/pulls", headers, {"state": "open", "per_page": 10}) or []
    runs_body = _get(client, f"{base}/actions/runs", headers, {"per_page": 10}) or {}
    events = _get(client, f"{base}/events", headers, {"per_page": 20}) or []
    return {
        "pulls": [_pull(item) for item in pulls if isinstance(item, dict)],
        "runs": [_run(item) for item in runs_body.get("workflow_runs", [])],
        "events": [_event(item) for item in events if isinstance(item, dict)],
    }


def fetch_pull_diff(repo: str, number: int, token: str, client) -> str:
    headers = _headers(token)
    headers["Accept"] = "application/vnd.github.diff"
    url = f"https://api.github.com/repos/{repo}/pulls/{number}"
    response = client.get(url, headers=headers, timeout=20.0)
    response.raise_for_status()
    text = response.text if hasattr(response, "text") else response.content.decode()
    return text[:20000]


def post_review_comment(repo: str, number: int, token: str, body: str, client) -> None:
    url = f"https://api.github.com/repos/{repo}/pulls/{number}/reviews"
    response = client.post(
        url,
        headers=_headers(token),
        json={"event": "COMMENT", "body": body},
        timeout=20.0,
    )
    response.raise_for_status()


def parse_webhook(event: str, payload: dict) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    activity = None
    pipeline = None
    sender = (payload.get("sender") or {}).get("login", "")
    if event == "pull_request":
        pull = payload.get("pull_request") or {}
        activity = {
            "ts": pull.get("updated_at") or now,
            "source": "webhook",
            "event": f"pull_request.{payload.get('action', 'updated')}",
            "actor": sender,
            "title": pull.get("title", ""),
            "url": pull.get("html_url", ""),
        }
    elif event == "push":
        activity = {
            "ts": now,
            "source": "webhook",
            "event": "push",
            "actor": (payload.get("pusher") or {}).get("name") or sender,
            "title": payload.get("ref", ""),
            "url": payload.get("compare", ""),
        }
    elif event == "workflow_run":
        run = payload.get("workflow_run") or {}
        activity = {
            "ts": run.get("updated_at") or now,
            "source": "webhook",
            "event": f"workflow_run.{payload.get('action', 'updated')}",
            "actor": sender,
            "title": run.get("name", "workflow"),
            "url": run.get("html_url", ""),
        }
        pipeline = _run(run) if run else None
        if pipeline is not None:
            pipeline["source"] = "webhook"
    elif event == "check_suite":
        suite = payload.get("check_suite") or {}
        activity = {
            "ts": suite.get("updated_at") or now,
            "source": "webhook",
            "event": f"check_suite.{payload.get('action', 'updated')}",
            "actor": sender,
            "title": (suite.get("app") or {}).get("name", "checks"),
            "url": suite.get("url", ""),
        }
    return {"activity": activity, "pipeline": pipeline}


def _get(client, url: str, headers: dict, params: dict):
    try:
        response = client.get(url, headers=headers, params=params, timeout=15.0)
        response.raise_for_status()
        return response.json()
    except Exception:
        return None


def _pull(item: dict) -> dict:
    user = item.get("user") or {}
    return {
        "number": item.get("number"),
        "title": item.get("title", ""),
        "actor": user.get("login", ""),
        "url": item.get("html_url", ""),
        "updated_at": item.get("updated_at", ""),
    }


def _run(item: dict) -> dict:
    return {
        "name": item.get("name") or item.get("display_title") or "workflow",
        "status": item.get("status", ""),
        "conclusion": item.get("conclusion") or "",
        "branch": item.get("head_branch") or "",
        "url": item.get("html_url") or "",
        "updated_at": item.get("updated_at") or "",
        "source": "poll",
    }


def _event(item: dict) -> dict:
    actor = item.get("actor") or {}
    return {
        "ts": item.get("created_at", ""),
        "source": "poll",
        "event": item.get("type", "event"),
        "actor": actor.get("login", ""),
        "title": item.get("type", ""),
        "url": "",
    }
