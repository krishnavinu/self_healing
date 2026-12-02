"""Optional prose summary. With no API key this returns nothing and the ML review stands."""

from __future__ import annotations

import os

import httpx


def maybe_summarize(diff: str, comments: list[dict], api_key: str | None = None, client=None) -> str | None:
    key = os.getenv("LLM_API_KEY", "").strip() if api_key is None else api_key.strip()
    if not key:
        return None
    base = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "gpt-4o-mini")
    rule_lines = "\n".join(
        f"- {item['rule']} in {item['file']}:{item['line']}: {item['message']}"
        for item in comments[:12]
    ) or "- none"
    prompt = (
        "You are reviewing a pull request. Write at most 5 sentences. "
        "Mention the concrete risks below and do not invent files that are not in the diff.\n\n"
        f"Rule hits:\n{rule_lines}\n\nDiff:\n{diff[:6000]}"
    )
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": "You review code changes for risk. Be specific and brief."},
            {"role": "user", "content": prompt},
        ],
    }
    headers = {"Authorization": f"Bearer {key}"}
    try:
        if client is None:
            with httpx.Client(timeout=20.0) as owned:
                response = owned.post(f"{base}/chat/completions", headers=headers, json=payload)
                response.raise_for_status()
                body = response.json()
        else:
            response = client.post(f"{base}/chat/completions", headers=headers, json=payload, timeout=20.0)
            response.raise_for_status()
            body = response.json()
        return body["choices"][0]["message"]["content"].strip()
    except Exception:
        return None
