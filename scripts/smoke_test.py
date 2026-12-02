"""Check the compose stack: discover replicas, inject errors, see a recovery action."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

HEALER = "http://127.0.0.1:8090"
GATEWAY = "http://127.0.0.1:8000"
DASHBOARD = "http://127.0.0.1:8080"
CATALOG_1 = "http://127.0.0.1:18001"


def request(method: str, url: str, body: dict | None = None, timeout: float = 5):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"} if data else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.status, json.loads(response.read().decode())


def wait_ready() -> None:
    deadline = time.time() + 90
    last = "starting"
    while time.time() < deadline:
        try:
            request("GET", f"{DASHBOARD}/health")
            request("GET", f"{GATEWAY}/health")
            _, status = request("GET", f"{HEALER}/status")
            names = [
                instance["name"]
                for service in status.get("services", [])
                if service["name"] == "catalog"
                for instance in service["instances"]
            ]
            if {"catalog-1", "catalog-2"} <= set(names):
                print("healer sees", sorted(names))
                return
            last = f"catalog replicas: {names or 'none yet'}"
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last = str(exc)
        time.sleep(2)
    raise SystemExit(f"stack was not ready: {last}")


def wait_for_recovery() -> None:
    deadline = time.time() + 40
    while time.time() < deadline:
        _, payload = request("GET", f"{HEALER}/actions")
        kinds = {item["kind"] for item in payload.get("actions", []) if item.get("instance") == "catalog-1"}
        if "quarantine" in kinds and ("restart" in kinds or "restart_failed" in kinds):
            print("recovery actions:", sorted(kinds))
            return
        time.sleep(2)
    raise SystemExit("healer did not quarantine and restart catalog-1")


def main() -> None:
    wait_ready()
    status, body = request("POST", f"{CATALOG_1}/admin/fault", {"mode": "errors"})
    print("fault", status, body.get("fault"), "error_rate", body.get("error_rate"))
    wait_for_recovery()
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            status, body = request("POST", f"{GATEWAY}/api/catalog/work")
        except urllib.error.HTTPError as exc:
            print("gateway", exc.code)
            time.sleep(1)
            continue
        if status == 200:
            print("gateway still serving", body.get("instance"))
            return
        time.sleep(1)
    raise SystemExit("gateway did not serve catalog work after recovery")


if __name__ == "__main__":
    main()
