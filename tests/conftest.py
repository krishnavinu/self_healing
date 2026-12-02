import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

os.environ["HEALER_RUNTIME"] = "local"
os.environ["HEALER_LOOP"] = "0"
os.environ["REDIS_URL"] = ""
os.environ["REVIEWER_POLL"] = "0"
os.environ["POST_GITHUB_REVIEWS"] = "0"
os.environ.pop("LLM_API_KEY", None)
os.environ.pop("GITHUB_TOKEN", None)
os.environ.pop("GITHUB_REPO", None)
os.environ.pop("WEBHOOK_SECRET", None)

for service in ("healer", "gateway", "reviewer", "workload", "dashboard"):
    path = str(ROOT / "services" / service)
    if path not in sys.path:
        sys.path.insert(0, path)


def load_app(service: str):
    path = ROOT / "services" / service / "app.py"
    name = f"{service}_app"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
