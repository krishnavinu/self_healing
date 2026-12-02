"""Turn a unified diff into model features and review comments."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FEATURE_NAMES = [
    "loc_added",
    "loc_deleted",
    "files_changed",
    "secret_hits",
    "shell_hits",
    "eval_hits",
    "sql_hits",
    "bare_except_hits",
    "pickle_hits",
    "large_file",
]

SECRET_PATTERNS = (
    re.compile(
        r"(?i)(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][^'\"]{6,}['\"]"
    ),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk_live_[0-9A-Za-z]{8,}\b"),
)
SHELL_PATTERN = re.compile(r"shell\s*=\s*True")
EVAL_PATTERN = re.compile(r"\b(eval|exec)\s*\(")
SQL_PATTERN = re.compile(r"(?i)\b(select|insert|update|delete)\b.+(?:\+|%s|\{)")
EXCEPT_PATTERN = re.compile(r"^\s*except\s*:\s*(#.*)?$")
PICKLE_PATTERN = re.compile(r"pickle\.loads\s*\(")

RULES = (
    ("secret", "high", SECRET_PATTERNS, "Possible secret in the diff. Remove it and rotate the credential."),
    ("shell", "high", (SHELL_PATTERN,), "shell=True passes the command through a shell."),
    ("eval", "high", (EVAL_PATTERN,), "eval or exec runs whatever string it is given."),
    ("sql", "high", (SQL_PATTERN,), "SQL is being built with string concatenation or interpolation."),
    ("pickle", "high", (PICKLE_PATTERN,), "pickle.loads can execute code from untrusted data."),
    ("bare_except", "medium", (EXCEPT_PATTERN,), "A bare except hides the real error."),
)


@dataclass
class AddedLine:
    file: str
    line: int | None
    text: str


@dataclass
class DiffFeatures:
    values: list[float]
    comments: list[dict] = field(default_factory=list)
    files_changed: int = 0


def parse_added_lines(diff: str) -> tuple[list[AddedLine], int, set[str]]:
    current = "unknown"
    new_line: int | None = None
    added: list[AddedLine] = []
    deleted = 0
    files: set[str] = set()
    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            parts = raw.split(" b/")
            current = parts[-1] if len(parts) > 1 else "unknown"
            files.add(current)
            new_line = None
            continue
        if raw.startswith("+++ "):
            path = raw[4:].strip()
            if path.startswith("b/"):
                path = path[2:]
            if path != "/dev/null":
                current = path
                files.add(current)
            continue
        if raw.startswith("--- "):
            continue
        if raw.startswith("@@"):
            match = re.search(r"\+(\d+)", raw)
            new_line = int(match.group(1)) if match else None
            continue
        if raw.startswith("+"):
            added.append(AddedLine(current, new_line, raw[1:]))
            if new_line is not None:
                new_line += 1
            continue
        if raw.startswith("-"):
            deleted += 1
            continue
        if raw.startswith("\\"):
            continue
        if new_line is not None:
            new_line += 1
    return added, deleted, files


def _matches(patterns, text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def analyze(diff: str) -> DiffFeatures:
    added, deleted, files = parse_added_lines(diff)
    per_file: dict[str, int] = {}
    hits = {name: 0 for name, _, _, _ in RULES}
    comments: list[dict] = []

    for item in added:
        per_file[item.file] = per_file.get(item.file, 0) + 1
        for rule, severity, patterns, message in RULES:
            if not _matches(patterns, item.text):
                continue
            hits[rule] += 1
            if len(comments) < 30:
                comments.append(
                    {
                        "file": item.file,
                        "line": item.line,
                        "severity": severity,
                        "rule": rule,
                        "message": message,
                    }
                )

    large_file = 1 if any(count > 200 for count in per_file.values()) else 0
    values = [
        float(len(added)),
        float(deleted),
        float(len(files)),
        float(hits["secret"]),
        float(hits["shell"]),
        float(hits["eval"]),
        float(hits["sql"]),
        float(hits["bare_except"]),
        float(hits["pickle"]),
        float(large_file),
    ]
    return DiffFeatures(values=values, comments=comments, files_changed=len(files))
