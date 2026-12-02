"""Train the diff risk model on synthetic feature rows and save it.

The rows are synthetic on purpose. The signal is the risky-pattern counts, not
the size of the diff, so a large clean change stays low risk and a one-line
secret does not.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from diff_features import FEATURE_NAMES

MODEL_PATH = Path(__file__).with_name("model.joblib")


def build_rows(seed: int = 7) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    rows: list[list[float]] = []
    labels: list[int] = []
    for _ in range(500):
        rows.append(
            [
                float(rng.integers(1, 250)),
                float(rng.integers(0, 80)),
                float(rng.integers(1, 8)),
                0,
                0,
                0,
                0,
                0,
                0,
                float(rng.random() < 0.05),
            ]
        )
        labels.append(0)
    for _ in range(500):
        flags = [0, 0, 0, 0, 0, 0]
        flags[int(rng.integers(0, 6))] = int(rng.integers(1, 4))
        if rng.random() < 0.35:
            flags[int(rng.integers(0, 6))] = int(rng.integers(1, 3))
        rows.append(
            [
                float(rng.integers(1, 250)),
                float(rng.integers(0, 80)),
                float(rng.integers(1, 8)),
                *flags,
                float(rng.random() < 0.1),
            ]
        )
        labels.append(1)
    return np.array(rows, dtype=float), np.array(labels)


def train(path: Path = MODEL_PATH):
    import joblib

    features, labels = build_rows()
    model = Pipeline(
        [
            ("scale", StandardScaler()),
            (
                "clf",
                LogisticRegression(max_iter=500, class_weight="balanced", random_state=7),
            ),
        ]
    )
    model.fit(features, labels)
    _sanity_check(model)
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "features": FEATURE_NAMES, "type": "logistic_regression"}, path)
    return model


def _sanity_check(model) -> None:
    clean = np.array([[20, 2, 1, 0, 0, 0, 0, 0, 0, 0]], dtype=float)
    risky = np.array([[20, 2, 1, 2, 0, 0, 0, 0, 0, 0]], dtype=float)
    clean_p = float(model.predict_proba(clean)[0][1])
    risky_p = float(model.predict_proba(risky)[0][1])
    if not (risky_p > clean_p and risky_p >= 0.5 and clean_p <= 0.45):
        raise RuntimeError(f"review model failed sanity check clean={clean_p:.3f} risky={risky_p:.3f}")


if __name__ == "__main__":
    saved = train()
    print(f"saved {MODEL_PATH} type={type(saved).__name__}")
