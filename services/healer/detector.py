"""Anomaly detection for one replica at a time.

Two signals are combined:

- Absolute rules catch a replica that is simply broken: health checks fail
  twice in a row, the error rate is high, or latency is already too slow.
- A rolling median/MAD z-score catches a latency spike against that replica's
  own recent baseline.
- An Isolation Forest trained on normal latency, error rate, and RPS flags a
  point that is odd in combination, then the absolute checks confirm it so a
  cold start does not look like an incident.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field

import numpy as np
from sklearn.ensemble import IsolationForest


@dataclass
class Sample:
    latency_ms: float
    error_rate: float
    rps: float
    healthy: bool


@dataclass
class AnomalyResult:
    anomaly: bool
    reason: str
    score: float


def _forest_features(sample: Sample) -> list[float]:
    # Scale the three signals into a similar range so error rate is not drowned
    # out by latency, which is naturally a much larger number.
    return [
        sample.latency_ms / 100.0,
        sample.error_rate * 10.0,
        sample.rps / 10.0,
    ]


def fit_baseline_forest() -> IsolationForest:
    rng = np.random.default_rng(42)
    count = 500
    latency = np.clip(rng.normal(40, 8, count), 5, 120)
    error_rate = rng.beta(1.2, 80, count)
    rps = np.clip(rng.normal(4, 1.5, count), 0, 30)
    matrix = np.column_stack([latency / 100.0, error_rate * 10.0, rps / 10.0])
    forest = IsolationForest(
        n_estimators=80,
        contamination=0.02,
        random_state=42,
    )
    forest.fit(matrix)
    return forest


def robust_z(value: float, baseline: list[float]) -> float:
    """Z-score from the median and MAD. MAD of 0 means the baseline is flat."""
    if not baseline:
        return 0.0
    med = float(np.median(baseline))
    mad = float(np.median([abs(point - med) for point in baseline]))
    if mad < 1e-6:
        if abs(value - med) > 100:
            return 10.0 if value > med else 0.0
        return 0.0
    return 0.6745 * (value - med) / mad


@dataclass
class AnomalyDetector:
    window: int = 20
    z_threshold: float = 3.5
    error_rate_threshold: float = 0.25
    latency_threshold_ms: float = 800.0
    health_failures: int = 2
    history: dict[str, deque] = field(default_factory=lambda: defaultdict(lambda: deque(maxlen=20)))
    failures: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    forest: IsolationForest = field(default_factory=fit_baseline_forest)

    def __post_init__(self) -> None:
        self.history = defaultdict(lambda: deque(maxlen=self.window))

    def observe(self, instance_id: str, sample: Sample) -> AnomalyResult:
        series = self.history[instance_id]
        previous = [item.latency_ms for item in series]
        series.append(sample)

        if sample.healthy:
            self.failures[instance_id] = 0
        else:
            self.failures[instance_id] += 1

        z_latency = robust_z(sample.latency_ms, previous)
        reason = ""
        score = 0.0

        if self.failures[instance_id] >= self.health_failures:
            reason = "health"
            score = 1.0
        elif sample.error_rate >= self.error_rate_threshold:
            reason = "errors"
            score = min(1.0, sample.error_rate)
        elif sample.latency_ms >= self.latency_threshold_ms or (
            z_latency >= self.z_threshold and sample.latency_ms >= 150
        ):
            reason = "latency"
            score = min(1.0, sample.latency_ms / self.latency_threshold_ms)
        elif self.forest_outlier(sample) and (
            sample.error_rate >= 0.1 or sample.latency_ms >= 300
        ):
            reason = "multivariate"
            score = 0.7

        return AnomalyResult(bool(reason), reason, round(score, 3))

    def forest_outlier(self, sample: Sample) -> bool:
        point = np.array([_forest_features(sample)], dtype=float)
        return int(self.forest.predict(point)[0]) == -1
