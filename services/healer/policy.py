"""Recovery decisions.

The healer does not restart a process just because it is busy. The rules are:

- High errors, or two failed health checks, on one replica: take it out of the
  gateway and restart it. The other replicas keep the traffic.
- Every replica slow, or a healthy service whose request rate is high: add a
  replica. Restarting a slow-but-alive process would not add capacity.
- Request rate near zero and nothing unhealthy: remove one replica, down to
  the configured minimum.
- A cooldown blocks the same restart or the same scale from firing again on
  the next tick.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class InstanceView:
    service: str
    name: str
    instance_id: str
    url: str
    healthy: bool
    anomaly: bool
    reason: str
    rps: float
    latency_ms: float = 0.0
    error_rate: float = 0.0
    score: float = 0.0


@dataclass
class Action:
    kind: str
    service: str
    instance: str | None = None
    instance_id: str | None = None
    detail: str = ""
    replicas: int | None = None


@dataclass
class PolicyConfig:
    min_replicas: dict[str, int] = field(default_factory=lambda: {"catalog": 2, "orders": 1})
    max_replicas: dict[str, int] = field(default_factory=lambda: {"catalog": 4, "orders": 2})
    scale_up_rps: float = 15.0
    scale_down_rps: float = 1.0
    restart_cooldown: float = 20.0
    scale_cooldown: float = 15.0

    def limits(self, service: str) -> tuple[int, int]:
        return self.min_replicas.get(service, 1), self.max_replicas.get(service, 3)


def repairable(view: InstanceView) -> bool:
    """True when this replica should be pulled from rotation and restarted.

    Pure latency is a capacity signal, not a broken process. Multivariate
    outliers that are mostly slow are treated the same way.
    """
    if not view.anomaly:
        return False
    if view.reason == "latency":
        return False
    if view.reason == "multivariate" and view.error_rate < 0.25:
        return False
    return True


def _cooling(last_action_at: dict, key: tuple, now: float, window: float) -> bool:
    previous = last_action_at.get(key)
    return previous is not None and (now - previous) < window


def decide(
    views: list[InstanceView],
    *,
    config: PolicyConfig,
    now: float,
    last_action_at: dict,
) -> list[Action]:
    grouped: dict[str, list[InstanceView]] = defaultdict(list)
    for view in views:
        grouped[view.service].append(view)

    actions: list[Action] = []
    for service, group in grouped.items():
        minimum, maximum = config.limits(service)
        replicas = len(group)
        rps = sum(view.rps for view in group)
        repair = [view for view in group if repairable(view)]
        any_unhealthy = any(not view.healthy for view in group)
        clean = all(view.healthy and not view.anomaly for view in group)
        load_spike = rps >= config.scale_up_rps and replicas < maximum

        if repair and (len(repair) < len(group) or any_unhealthy or not load_spike):
            actions.extend(_repair_actions(repair, now, last_action_at, config))
            continue

        if repair and load_spike and not any_unhealthy:
            # Every replica is failing its work while traffic is high. Adding
            # capacity is the action; restarting all of them at once drops the
            # service. A later quiet tick can still restart them.
            if not _cooling(last_action_at, ("scale", service), now, config.scale_cooldown):
                actions.append(
                    Action(
                        "scale_up",
                        service,
                        replicas=replicas + 1,
                        detail=f"rps {rps:.1f} with anomalies on every replica",
                    )
                )
            continue

        if load_spike and not any_unhealthy and not _cooling(
            last_action_at, ("scale", service), now, config.scale_cooldown
        ):
            actions.append(
                Action(
                    "scale_up",
                    service,
                    replicas=replicas + 1,
                    detail=f"rps {rps:.1f} >= {config.scale_up_rps}",
                )
            )
            continue

        if (
            clean
            and rps < config.scale_down_rps
            and replicas > minimum
            and not _cooling(last_action_at, ("scale", service), now, config.scale_cooldown)
        ):
            actions.append(
                Action(
                    "scale_down",
                    service,
                    replicas=replicas - 1,
                    detail=f"rps {rps:.1f} < {config.scale_down_rps}",
                )
            )
    return actions


def _repair_actions(
    repair: list[InstanceView],
    now: float,
    last_action_at: dict,
    config: PolicyConfig,
) -> list[Action]:
    actions: list[Action] = []
    for view in repair:
        detail = view.reason or "unhealthy"
        actions.append(Action("quarantine", view.service, instance=view.name, detail=detail))
        if _cooling(last_action_at, ("restart", view.name), now, config.restart_cooldown):
            continue
        actions.append(
            Action(
                "restart",
                view.service,
                instance=view.name,
                instance_id=view.instance_id,
                detail=detail,
            )
        )
    return actions


def select_routes(views: list[InstanceView]) -> dict[str, list[InstanceView]]:
    """Replicas that should receive traffic on this tick.

    A failed health check is removed immediately, before the restart is even
    decided. A replica that is only slow stays in the pool.
    """
    grouped: dict[str, list[InstanceView]] = defaultdict(list)
    for view in views:
        grouped[view.service].append(view)
    return {
        service: [view for view in group if view.healthy and not repairable(view)]
        for service, group in grouped.items()
    }
