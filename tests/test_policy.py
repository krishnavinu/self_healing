from policy import InstanceView, PolicyConfig, decide, select_routes


def view(name, **overrides):
    data = dict(
        service="catalog",
        name=name,
        instance_id=name,
        url=f"http://{name}:8000",
        healthy=True,
        anomaly=False,
        reason="",
        rps=1.0,
        latency_ms=40.0,
        error_rate=0.0,
    )
    data.update(overrides)
    return InstanceView(**data)


def test_one_bad_replica_is_quarantined_and_restarted():
    views = [
        view("catalog-1", anomaly=True, reason="errors", error_rate=1.0, rps=30),
        view("catalog-2", rps=30),
    ]
    actions = decide(views, config=PolicyConfig(), now=100, last_action_at={})
    kinds = [action.kind for action in actions]
    assert kinds == ["quarantine", "restart"]
    assert actions[1].instance_id == "catalog-1"
    assert "scale_up" not in kinds
    routed = [item.name for item in select_routes(views)["catalog"]]
    assert routed == ["catalog-2"]


def test_cluster_latency_under_load_scales_without_restart():
    views = [
        view("catalog-1", anomaly=True, reason="latency", rps=12, latency_ms=900),
        view("catalog-2", anomaly=True, reason="latency", rps=12, latency_ms=900),
    ]
    actions = decide(views, config=PolicyConfig(), now=100, last_action_at={})
    assert [action.kind for action in actions] == ["scale_up"]
    assert actions[0].replicas == 3
    assert len(select_routes(views)["catalog"]) == 2


def test_low_traffic_scales_down_to_the_minimum():
    views = [view("catalog-1", rps=0), view("catalog-2", rps=0), view("catalog-extra-1", rps=0)]
    actions = decide(views, config=PolicyConfig(), now=100, last_action_at={})
    assert [action.kind for action in actions] == ["scale_down"]
    assert actions[0].replicas == 2


def test_restart_cooldown_still_quarantines():
    views = [
        view("catalog-1", anomaly=True, reason="errors", error_rate=1.0),
        view("catalog-2"),
    ]
    actions = decide(
        views,
        config=PolicyConfig(),
        now=100,
        last_action_at={("restart", "catalog-1"): 90},
    )
    assert [action.kind for action in actions] == ["quarantine"]


def test_healthy_load_scales_up():
    views = [view("catalog-1", rps=10), view("catalog-2", rps=10)]
    actions = decide(views, config=PolicyConfig(), now=50, last_action_at={})
    assert [action.kind for action in actions] == ["scale_up"]
    assert actions[0].replicas == 3
