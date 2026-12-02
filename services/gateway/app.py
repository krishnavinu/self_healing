"""Gateway. Traffic goes only to the replicas the healer currently trusts."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from routing import MemoryRedis, choose_target, load_targets

HOP = {
    "host",
    "content-length",
    "connection",
    "accept-encoding",
    "transfer-encoding",
    "keep-alive",
}


def build_redis():
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return MemoryRedis()
    import redis

    return redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.redis = build_redis()
    app.state.cursors = {}
    yield


app = FastAPI(title="Gateway", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/routes")
def routes() -> dict:
    found = {}
    try:
        keys = app.state.redis.keys("routing:*")
    except Exception:
        keys = []
    for key in keys:
        name = key.split(":", 1)[-1]
        found[name] = load_targets(app.state.redis, name)
    return {"routes": found}


@app.api_route(
    "/api/{service}/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
)
async def proxy(service: str, path: str, request: Request) -> Response:
    targets = load_targets(request.app.state.redis, service)
    if not targets:
        raise HTTPException(status_code=503, detail=f"no healthy targets for {service}")

    body = await request.body()
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in HOP
    }
    cursor = request.app.state.cursors.get(service, 0)
    last_error = "upstream unreachable"
    async with httpx.AsyncClient(timeout=5.0) as client:
        for _ in range(len(targets)):
            target, cursor = choose_target(targets, cursor)
            request.app.state.cursors[service] = cursor
            url = f"{target['url'].rstrip('/')}/{path}"
            try:
                upstream = await client.request(
                    request.method,
                    url,
                    content=body,
                    params=request.query_params,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                last_error = str(exc)
                continue
            response_headers = {
                key: value
                for key, value in upstream.headers.items()
                if key.lower() not in HOP
            }
            response_headers["X-Upstream-Instance"] = str(target.get("name", ""))
            return Response(
                content=upstream.content,
                status_code=upstream.status_code,
                headers=response_headers,
                media_type=upstream.headers.get("content-type"),
            )
    raise HTTPException(status_code=502, detail=last_error)
