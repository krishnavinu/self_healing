"""One control tick: probe, decide, publish routes, then restart or scale.

Routes are published before any restart so the gateway stops using a bad
replica while that replica is still coming back.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone

from detector import AnomalyDetector, Sample
from policy import Action, InstanceView, PolicyConfig, decide, repairable, select_routes
from probe import ProbeResult, probe_instance
from store import ActionStore

log = logging.getLogger("healer")


class Controller:
    def __init__(
        self,
        runtime,
        detector: AnomalyDetector,
        store: ActionStore,
        redis,
        config: PolicyConfig,
        probe=probe_instance,
        runtime_name: str = "local",
    ) -> None:
        self.runtime = runtime
        self.detector = detector
        self.store = store
        self.redis = redis
        self.config = config
        self.probe = probe
        self.runtime_name = runtime_name
        self.last_action_at: dict[tuple, float] = {}
        self.quarantined: set[str] = set()
        self.snapshot: dict = {
            "runtime": runtime_name,
            "updated_at": None,
            "services": [],
        }

    def run_once(self, now: float | None = None) -> list[Action]:
        moment = time.time() if now is None else now
        views = self._views()
        actions = decide(
            views,
            config=self.config,
            now=moment,
            last_action_at=self.last_action_at,
        )
        routes = select_routes(views)
        self._publish(routes)
        applied = self._apply(actions, moment)
        still_bad = {
            view.name for view in views if (not view.healthy) or repairable(view)
        }
        self.quarantined &= still_bad
        self.snapshot = _snapshot(
            views,
            routes,
            self.config,
            self.runtime_name,
            moment,
            getattr(self.runtime, "reason", ""),
        )
        return applied

    def _views(self) -> list[InstanceView]:
        views: list[InstanceView] = []
        for instance in self.runtime.list_instances():
            try:
                probed = self.probe(instance.url)
            except Exception:
                log.exception("probe failed for %s", instance.name)
                probed = ProbeResult(False, 0.0, 0.0, 0.0)
            result = self.detector.observe(
                instance.name,
                Sample(
                    latency_ms=probed.latency_ms,
                    error_rate=probed.error_rate,
                    rps=probed.rps,
                    healthy=probed.healthy,
                ),
            )
            views.append(
                InstanceView(
                    service=instance.service,
                    name=instance.name,
                    instance_id=instance.id,
                    url=instance.url,
                    healthy=probed.healthy,
                    anomaly=result.anomaly,
                    reason=result.reason,
                    rps=probed.rps,
                    latency_ms=probed.latency_ms,
                    error_rate=probed.error_rate,
                    score=result.score,
                )
            )
        return views

    def _publish(self, routes: dict) -> None:
        for service, chosen in routes.items():
            payload = [{"name": view.name, "url": view.url} for view in chosen]
            try:
                self.redis.set(f"routing:{service}", json.dumps(payload))
            except Exception:
                log.exception("failed to publish routes for %s", service)

    def _apply(self, actions: list[Action], moment: float) -> list[Action]:
        applied: list[Action] = []
        for action in actions:
            if action.kind == "quarantine":
                if action.instance in self.quarantined:
                    continue
                self.quarantined.add(action.instance or "")
            elif action.kind == "restart":
                try:
                    self.runtime.restart(action.instance_id or action.instance or "")
                except Exception as exc:
                    log.exception("restart failed for %s", action.instance)
                    action = Action(
                        "restart_failed",
                        action.service,
                        instance=action.instance,
                        instance_id=action.instance_id,
                        detail=str(exc),
                    )
                self.last_action_at[("restart", action.instance)] = moment
            elif action.kind in {"scale_up", "scale_down"}:
                try:
                    self.runtime.scale(action.service, int(action.replicas or 1))
                except Exception as exc:
                    log.exception("scale failed for %s", action.service)
                    action = Action(
                        "scale_failed",
                        action.service,
                        detail=str(exc),
                        replicas=action.replicas,
                    )
                self.last_action_at[("scale", action.service)] = moment
            self.store.add(action, moment)
            applied.append(action)
            log.info(
                "%s service=%s instance=%s %s",
                action.kind,
                action.service,
                action.instance or "-",
                action.detail,
            )
        return applied


def _snapshot(
    views,
    routes,
    config: PolicyConfig,
    runtime_name: str,
    moment: float,
    runtime_error: str = "",
) -> dict:
    grouped: dict[str, list] = {}
    for view in views:
        grouped.setdefault(view.service, []).append(view)
    services = []
    for service, group in sorted(grouped.items()):
        routed = {view.name for view in routes.get(service, [])}
        minimum, maximum = config.limits(service)
        services.append(
            {
                "name": service,
                "rps": round(sum(view.rps for view in group), 3),
                "replicas": len(group),
                "min_replicas": minimum,
                "max_replicas": maximum,
                "routed": sorted(routed),
                "instances": [
                    {
                        "name": view.name,
                        "healthy": view.healthy,
                        "anomaly": view.anomaly,
                        "reason": view.reason,
                        "score": view.score,
                        "latency_ms": view.latency_ms,
                        "error_rate": view.error_rate,
                        "rps": view.rps,
                        "routed": view.name in routed,
                        "url": view.url,
                    }
                    for view in sorted(group, key=lambda item: item.name)
                ],
            }
        )
    return {
        "runtime": runtime_name,
        "runtime_error": runtime_error,
        "updated_at": datetime.fromtimestamp(moment, timezone.utc).isoformat(),
        "services": services,
    }
