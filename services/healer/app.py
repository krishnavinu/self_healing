"""Healer API and the background control loop."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from detector import AnomalyDetector
from loop import Controller
from policy import PolicyConfig
from redis_client import MemoryRedis
from runtime import DockerRuntime, KubernetesRuntime, LocalRuntime, UnavailableRuntime
from store import ActionStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("healer")


def policy_from_env() -> PolicyConfig:
    return PolicyConfig(
        min_replicas={
            "catalog": int(os.getenv("CATALOG_MIN", "2")),
            "orders": int(os.getenv("ORDERS_MIN", "1")),
        },
        max_replicas={
            "catalog": int(os.getenv("CATALOG_MAX", "4")),
            "orders": int(os.getenv("ORDERS_MAX", "2")),
        },
        scale_up_rps=float(os.getenv("SCALE_UP_RPS", "15")),
        scale_down_rps=float(os.getenv("SCALE_DOWN_RPS", "1")),
        restart_cooldown=float(os.getenv("RESTART_COOLDOWN", "20")),
        scale_cooldown=float(os.getenv("SCALE_COOLDOWN", "15")),
    )


def build_runtime(kind: str):
    try:
        if kind == "kubernetes":
            return KubernetesRuntime(os.getenv("NAMESPACE", "selfhealing"))
        if kind == "local":
            return LocalRuntime()
        import docker

        client = docker.from_env()
        return DockerRuntime(
            client,
            os.getenv("DOCKER_NETWORK", "selfhealing_default"),
            os.getenv("WORKLOAD_IMAGE"),
        )
    except Exception as exc:
        log.exception("runtime %s is unavailable", kind)
        return UnavailableRuntime(str(exc))


def build_redis():
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return MemoryRedis()
    import redis

    return redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2)


def build_controller() -> Controller:
    kind = os.getenv("HEALER_RUNTIME", "docker")
    return Controller(
        runtime=build_runtime(kind),
        detector=AnomalyDetector(),
        store=ActionStore(os.getenv("HEALER_DB", "data/healer.db")),
        redis=build_redis(),
        config=policy_from_env(),
        runtime_name=kind,
    )


async def run_loop(controller: Controller, stop: asyncio.Event) -> None:
    interval = float(os.getenv("PROBE_INTERVAL", "2"))
    while not stop.is_set():
        try:
            await asyncio.to_thread(controller.run_once)
        except Exception:
            log.exception("healer tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.controller = build_controller()
    stop = asyncio.Event()
    task = None
    if os.getenv("HEALER_LOOP", "1") != "0":
        task = asyncio.create_task(run_loop(app.state.controller, stop))
    yield
    stop.set()
    if task is not None:
        await task


app = FastAPI(title="Healer", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/status")
def status() -> dict:
    return app.state.controller.snapshot


@app.get("/actions")
def actions(limit: int = 50) -> dict:
    return {"actions": app.state.controller.store.recent(limit)}
