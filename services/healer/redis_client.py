"""Tiny Redis stand-in so the healer can run tests without a server."""

from __future__ import annotations

import fnmatch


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
