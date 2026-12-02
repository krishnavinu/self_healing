"""Sample microservice used as the thing the healer watches.

One image runs as catalog or orders. Fault injection is in-memory so a restart
clears it, which is what makes the recovery demo visible.
"""

from __future__ import annotations

import os
import time
from collections import deque
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel

SERVICE_NAME = os.getenv("SERVICE_NAME", "catalog")
INSTANCE_ID = os.getenv("INSTANCE_ID", "local")
WINDOW_SECONDS = 10.0

app = FastAPI(title=f"{SERVICE_NAME} workload", version="1.0.0")


class FaultIn(BaseModel):
    mode: Literal["healthy", "slow", "errors", "crash"]


class Stats:
    def __init__(self) -> None:
        self.fault = "healthy"
        self.samples: deque[tuple[float, float, bool]] = deque()

    def record(self, latency_ms: float, error: bool) -> None:
        now = time.time()
        self.samples.append((now, latency_ms, error))
        self._prune(now)

    def _prune(self, now: float) -> None:
        cutoff = now - WINDOW_SECONDS
        while self.samples and self.samples[0][0] < cutoff:
            self.samples.popleft()

    def snapshot(self) -> dict:
        now = time.time()
        self._prune(now)
        count = len(self.samples)
        errors = sum(1 for _, _, failed in self.samples if failed)
        latency = sum(item[1] for item in self.samples) / count if count else 0.0
        error_rate = errors / count if count else 0.0
        if count:
            span = max(now - self.samples[0][0], 1.0)
            rps = count / span
        else:
            rps = 0.0
        if self.fault == "errors":
            error_rate = 1.0
            latency = max(latency, 25.0)
        elif self.fault == "slow":
            latency = max(latency, 1500.0)
            error_rate = 0.0
        return {
            "service": SERVICE_NAME,
            "instance": INSTANCE_ID,
            "fault": self.fault,
            "latency_ms": round(latency, 2),
            "error_rate": round(error_rate, 4),
            "rps": round(rps, 3),
            "requests": count,
        }


state = Stats()


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "service": SERVICE_NAME,
        "instance": INSTANCE_ID,
        "fault": state.fault,
    }


@app.get("/metrics")
def metrics() -> dict:
    return state.snapshot()


@app.post("/work")
async def work() -> dict:
    started = time.perf_counter()
    if state.fault == "crash":
        os._exit(1)
    if state.fault == "slow":
        await _sleep(1.2)
    failed = state.fault == "errors"
    latency_ms = (time.perf_counter() - started) * 1000
    state.record(latency_ms, failed)
    if failed:
        raise HTTPException(status_code=500, detail="injected error")
    return {
        "ok": True,
        "service": SERVICE_NAME,
        "instance": INSTANCE_ID,
        "latency_ms": round(latency_ms, 2),
    }


@app.post("/admin/fault")
async def set_fault(body: FaultIn, background: BackgroundTasks) -> dict:
    """Demo-only switch. There is no auth because it is meant for a local demo."""
    if body.mode == "crash":
        background.add_task(_die)
        return {"fault": "crash", "instance": INSTANCE_ID, "service": SERVICE_NAME}
    state.fault = body.mode
    if body.mode == "healthy":
        state.samples.clear()
    return state.snapshot()


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)


def _die() -> None:
    time.sleep(0.3)
    os._exit(1)
