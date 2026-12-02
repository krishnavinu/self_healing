"""Train services/reviewer/model.joblib. Safe to run again."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "reviewer"))

from train_model import MODEL_PATH, train


if __name__ == "__main__":
    train(MODEL_PATH)
    print(MODEL_PATH)
