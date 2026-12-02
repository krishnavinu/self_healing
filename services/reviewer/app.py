"""AI pull-request reviewer API.

The risk score always comes from the local model and the static rules. An LLM
summary is added only when LLM_API_KEY is set. GitHub polling runs only when
REVIEWER_POLL=1 and a token plus repo are set.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from github_api import fetch_pull_diff, fetch_snapshot, parse_webhook, post_review_comment, verify_signature
from llm_client import maybe_summarize
from review_store import ReviewStore
from risk_model import review_diff

log = logging.getLogger("reviewer")
GIT_RANGE = re.compile(r"[A-Za-z0-9_./~^@]+")


class ReviewIn(BaseModel):
    diff: str | None = None
    title: str = "untitled"
    git_range: str | None = None


def diff_from_git(git_range: str) -> str:
    if git_range.startswith("-") or not GIT_RANGE.fullmatch(git_range.replace("..", "")):
        raise HTTPException(status_code=400, detail="invalid git range")
    try:
        completed = subprocess.run(
            ["git", "diff", git_range],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(status_code=400, detail=f"git diff failed: {exc}") from exc
    if completed.returncode != 0:
        raise HTTPException(status_code=400, detail=completed.stderr.strip() or "git diff failed")
    if not completed.stdout.strip():
        raise HTTPException(status_code=400, detail="git diff was empty")
    return completed.stdout


def sync_github(store: ReviewStore, client=None) -> dict:
    token = os.getenv("GITHUB_TOKEN", "").strip()
    repo = os.getenv("GITHUB_REPO", "").strip()
    if not token or not repo:
        return {"configured": False, "pulls": 0, "runs": 0, "events": 0}
    own = client is None
    client = client or httpx.Client(timeout=20.0)
    try:
        snapshot = fetch_snapshot(repo, token, client)
        for pull in snapshot["pulls"]:
            store.add_activity(
                {
                    "ts": pull.get("updated_at"),
                    "source": "poll",
                    "event": "pull_request.open",
                    "actor": pull.get("actor", ""),
                    "title": pull.get("title", ""),
                    "url": pull.get("url", ""),
                }
            )
        for event in snapshot["events"]:
            store.add_activity(event)
        for run in snapshot["runs"]:
            store.upsert_pipeline(run)
        if os.getenv("POST_GITHUB_REVIEWS", "0") == "1":
            _comment_on_open_pulls(store, snapshot["pulls"], repo, token, client)
        return {
            "configured": True,
            "pulls": len(snapshot["pulls"]),
            "runs": len(snapshot["runs"]),
            "events": len(snapshot["events"]),
        }
    finally:
        if own:
            client.close()


def _comment_on_open_pulls(store, pulls, repo: str, token: str, client) -> None:
    for pull in pulls:
        number = pull.get("number")
        if not number:
            continue
        try:
            diff = fetch_pull_diff(repo, number, token, client)
            review = store_review(store, diff, pull.get("title") or f"PR {number}")
            body = review["summary"]
            if review.get("llm_summary"):
                body = f"{body}\n\n{review['llm_summary']}"
            post_review_comment(repo, number, token, body[:6000], client)
        except Exception:
            log.exception("could not review pull %s", number)


def store_review(store: ReviewStore, diff: str, title: str) -> dict:
    review = review_diff(diff, title)
    llm_summary = maybe_summarize(diff, review["comments"])
    saved = store.add_review(review, llm_summary)
    saved["llm_summary"] = llm_summary
    return saved


async def poll_loop(store: ReviewStore, stop: asyncio.Event) -> None:
    interval = float(os.getenv("GITHUB_POLL_SECONDS", "60"))
    while not stop.is_set():
        try:
            await asyncio.to_thread(sync_github, store)
        except Exception:
            log.exception("github poll failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.store = ReviewStore(os.getenv("REVIEWER_DB", "data/reviewer.db"))
    stop = asyncio.Event()
    task = None
    if os.getenv("REVIEWER_POLL", "0") == "1":
        task = asyncio.create_task(poll_loop(app.state.store, stop))
    yield
    stop.set()
    if task is not None:
        await task


app = FastAPI(title="PR Reviewer", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/status")
def status() -> dict:
    return {
        "llm_configured": bool(os.getenv("LLM_API_KEY", "").strip()),
        "github_configured": bool(
            os.getenv("GITHUB_TOKEN", "").strip() and os.getenv("GITHUB_REPO", "").strip()
        ),
        "post_reviews": os.getenv("POST_GITHUB_REVIEWS", "0") == "1",
        "polling": os.getenv("REVIEWER_POLL", "0") == "1",
    }


@app.post("/review")
def review(body: ReviewIn) -> dict:
    if body.git_range:
        diff = diff_from_git(body.git_range)
    elif body.diff and body.diff.strip():
        diff = body.diff
    else:
        raise HTTPException(status_code=400, detail="provide diff or git_range")
    return store_review(app.state.store, diff, body.title)


@app.get("/reviews")
def reviews(limit: int = 20) -> dict:
    return {"reviews": app.state.store.list_reviews(limit)}


@app.get("/activity")
def activity(limit: int = 30) -> dict:
    return {"activity": app.state.store.list_activity(limit)}


@app.get("/pipelines")
def pipelines(limit: int = 20) -> dict:
    return {"pipelines": app.state.store.list_pipelines(limit)}


@app.post("/poll")
def poll() -> dict:
    return sync_github(app.state.store)


@app.post("/webhooks/github")
async def webhook(request: Request) -> dict:
    body = await request.body()
    secret = os.getenv("WEBHOOK_SECRET", "")
    if not verify_signature(secret, body, request.headers.get("x-hub-signature-256", "")):
        raise HTTPException(status_code=401, detail="bad signature")
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="invalid JSON") from exc
    event = request.headers.get("x-github-event", "unknown")
    parsed = parse_webhook(event, payload)
    if parsed["activity"]:
        app.state.store.add_activity(parsed["activity"])
    if parsed["pipeline"]:
        app.state.store.upsert_pipeline(parsed["pipeline"])
    return {"ok": True, "event": event}
