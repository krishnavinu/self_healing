"""HTTP probes against a workload replica."""

from __future__ import annotations

from dataclasses import dataclass

import httpx


@dataclass
class ProbeResult:
    healthy: bool
    latency_ms: float
    error_rate: float
    rps: float


def probe_instance(url: str, client: httpx.Client | None = None) -> ProbeResult:
    own_client = client is None
    client = client or httpx.Client(timeout=1.0)
    try:
        try:
            health = client.get(f"{url.rstrip('/')}/health")
            healthy = health.status_code == 200
        except httpx.HTTPError:
            return ProbeResult(False, 0.0, 0.0, 0.0)
        try:
            metrics = client.get(f"{url.rstrip('/')}/metrics")
            metrics.raise_for_status()
            body = metrics.json()
            return ProbeResult(
                healthy=healthy,
                latency_ms=float(body.get("latency_ms", 0.0)),
                error_rate=float(body.get("error_rate", 0.0)),
                rps=float(body.get("rps", 0.0)),
            )
        except (httpx.HTTPError, ValueError, TypeError):
            return ProbeResult(healthy, 0.0, 0.0, 0.0)
    finally:
        if own_client:
            client.close()
