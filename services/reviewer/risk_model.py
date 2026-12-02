"""Score a diff with the shipped logistic regression model plus the rule hits."""

from __future__ import annotations

from functools import lru_cache

from diff_features import FEATURE_NAMES, analyze
from train_model import MODEL_PATH, train


@lru_cache(maxsize=1)
def get_model():
    import joblib

    if MODEL_PATH.exists():
        try:
            bundle = joblib.load(MODEL_PATH)
            if bundle.get("features") == FEATURE_NAMES and "model" in bundle:
                return bundle["model"]
        except Exception:
            pass
    return train(MODEL_PATH)


def risk_level(proba: float, comments: list[dict]) -> str:
    if any(comment["severity"] == "high" for comment in comments) or proba >= 0.7:
        return "high"
    if comments or proba >= 0.4:
        return "medium"
    return "low"


def summary_for(level: str, comments: list[dict]) -> str:
    if not comments and level == "low":
        return "No risky patterns found. Static rules and the risk model both treat this diff as safe."
    rules = ", ".join(sorted({comment["rule"] for comment in comments}))
    if rules:
        return f"Risk level {level}. Flagged rules: {rules}."
    return f"Risk level {level}. The model score is elevated without a specific rule hit."


def review_diff(diff: str, title: str = "untitled") -> dict:
    features = analyze(diff)
    model = get_model()
    proba = float(model.predict_proba([features.values])[0][1])
    level = risk_level(proba, features.comments)
    return {
        "title": title,
        "risk_score": round(proba, 4),
        "risk_level": level,
        "summary": summary_for(level, features.comments),
        "comments": features.comments,
        "features": dict(zip(FEATURE_NAMES, features.values)),
    }
