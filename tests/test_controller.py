import json

from detector import AnomalyDetector
from loop import Controller
from policy import PolicyConfig
from probe import ProbeResult
from redis_client import MemoryRedis
from runtime import Instance, LocalRuntime
from store import ActionStore


def controller(instances, probe):
    runtime = LocalRuntime(instances)
    ctl = Controller(
        runtime=runtime,
        detector=AnomalyDetector(),
        store=ActionStore(":memory:"),
        redis=MemoryRedis(),
        config=PolicyConfig(),
        probe=probe,
        runtime_name="local",
    )
    return ctl, runtime


def test_tick_reroutes_before_restarting_the_bad_replica():
    bad = Instance("c1", "catalog", "catalog-1", "http://catalog-1:8000")
    good = Instance("c2", "catalog", "catalog-2", "http://catalog-2:8000")

    def probe(url):
        if "catalog-1" in url:
            return ProbeResult(True, 30, 1.0, 5)
        return ProbeResult(True, 30, 0.0, 5)

    ctl, runtime = controller([bad, good], probe)
    ctl.run_once(now=1000)
    routed = json.loads(ctl.redis.get("routing:catalog"))
    assert [item["name"] for item in routed] == ["catalog-2"]
    assert runtime.restarts == ["c1"]
    kinds = [item["kind"] for item in ctl.store.recent()]
    assert "quarantine" in kinds
    assert "restart" in kinds


def test_health_failure_restarts_on_the_second_tick():
    only = Instance("c1", "catalog", "catalog-1", "http://catalog-1:8000")
    other = Instance("c2", "catalog", "catalog-2", "http://catalog-2:8000")

    def probe(url):
        if "catalog-1" in url:
            return ProbeResult(False, 0, 0, 0)
        return ProbeResult(True, 20, 0, 1)

    ctl, runtime = controller([only, other], probe)
    ctl.run_once(now=1)
    assert runtime.restarts == []
    ctl.run_once(now=2)
    assert runtime.restarts == ["c1"]


def test_load_scales_the_service():
    instances = [
        Instance("c1", "catalog", "catalog-1", "http://catalog-1:8000"),
        Instance("c2", "catalog", "catalog-2", "http://catalog-2:8000"),
    ]

    def probe(_url):
        return ProbeResult(True, 40, 0.0, 10)

    ctl, runtime = controller(instances, probe)
    ctl.run_once(now=10)
    assert runtime.scales == [("catalog", 3)]
    assert runtime.restarts == []
