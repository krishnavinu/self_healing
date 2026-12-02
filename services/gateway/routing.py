"""Pick a healthy upstream. The healer is the only writer of this list."""

from __future__ import annotations

import fnmatch
import json


class MemoryRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, key: str):
        return self.data.get(key)

    def set(self, key: str, value: str, **_kwargs):
        self.data[key] = value
        return True

    def keys(self, pattern: str) -> list[str]:
        return [key for key in self.data if fnmatch.fnmatch(key, pattern)]

    def ping(self) -> bool:
        return True


def load_targets(redis, service: str) -> list[dict]:
    raw = redis.get(f"routing:{service}")
    if not raw:
        return []
    if isinstance(raw, bytes):
        raw = raw.decode()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict) and item.get("url")]


def choose_target(targets: list[dict], cursor: int) -> tuple[dict, int]:
    if not targets:
        raise ValueError("no targets")
    index = cursor % len(targets)
    return targets[index], cursor + 1
