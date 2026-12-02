"""Status page. The browser only talks to this service; it proxies the others."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

HEALER_URL = os.getenv("HEALER_URL", "http://127.0.0.1:8090").rstrip("/")
REVIEWER_URL = os.getenv("REVIEWER_URL", "http://127.0.0.1:8091").rstrip("/")
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://127.0.0.1:8000").rstrip("/")
INDEX = Path(__file__).with_name("index.html")

# Stable compose names. The healer snapshot wins when it already knows a pod IP.
FALLBACK_URLS = {
    "catalog-1": os.getenv("CATALOG_1_URL", "http://catalog-1:8000"),
    "catalog-2": os.getenv("CATALOG_2_URL", "http://catalog-2:8000"),
    "orders": os.getenv("ORDERS_URL", "http://orders:8000"),
}

app = FastAPI(title="Dashboard", version="1.0.0")


class FaultIn(BaseModel):
    instance: str
    mode: Literal["healthy", "slow", "errors", "crash"]


class LoadIn(BaseModel):
    service: str = "catalog"
    requests: int = Field(default=40, ge=1, le=80)


class ReviewIn(BaseModel):
    diff: str
    title: str = "dashboard"


def find_instance(status: dict, name: str) -> str | None:
    for service in status.get("services") or []:
        for instance in service.get("instances") or []:
            if instance.get("name") == name and instance.get("url"):
                return instance["url"]
    return None


async def _proxy_get(url: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPError as exc:
        return {"error": str(exc)}


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return INDEX.read_text(encoding="utf-8")


@app.get("/api/status")
async def status() -> dict:
    return await _proxy_get(f"{HEALER_URL}/status")


@app.get("/api/actions")
async def actions() -> dict:
    return await _proxy_get(f"{HEALER_URL}/actions")


@app.get("/api/reviews")
async def reviews() -> dict:
    return await _proxy_get(f"{REVIEWER_URL}/reviews")


@app.get("/api/activity")
async def activity() -> dict:
    return await _proxy_get(f"{REVIEWER_URL}/activity")


@app.get("/api/pipelines")
async def pipelines() -> dict:
    return await _proxy_get(f"{REVIEWER_URL}/pipelines")


@app.get("/api/reviewer")
async def reviewer() -> dict:
    return await _proxy_get(f"{REVIEWER_URL}/status")


@app.post("/api/demo/fault")
async def fault(body: FaultIn) -> dict:
    status = await _proxy_get(f"{HEALER_URL}/status")
    url = find_instance(status, body.instance) or FALLBACK_URLS.get(body.instance)
    if not url:
        raise HTTPException(status_code=404, detail=f"unknown instance {body.instance}")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.post(f"{url.rstrip('/')}/admin/fault", json={"mode": body.mode})
            if response.status_code >= 400:
                raise HTTPException(status_code=response.status_code, detail=response.text)
            return response.json()
    except httpx.HTTPError as exc:
        if body.mode == "crash":
            return {"fault": "crash", "instance": body.instance, "note": "instance stopped responding"}
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/demo/load")
async def load(body: LoadIn) -> dict:
    ok = 0
    failed = 0
    async with httpx.AsyncClient(timeout=5.0) as client:
        async def one() -> bool:
            try:
                response = await client.post(f"{GATEWAY_URL}/api/{body.service}/work")
                return response.status_code < 500
            except httpx.HTTPError:
                return False

        results = await asyncio.gather(*[one() for _ in range(body.requests)])
    for succeeded in results:
        if succeeded:
            ok += 1
        else:
            failed += 1
    return {"service": body.service, "sent": body.requests, "ok": ok, "failed": failed}


@app.post("/api/review")
async def review(body: ReviewIn) -> dict:
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(
                f"{REVIEWER_URL}/review",
                json={"diff": body.diff, "title": body.title},
            )
            if response.status_code >= 400:
                raise HTTPException(status_code=response.status_code, detail=response.text)
            return response.json()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
