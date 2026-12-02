from types import SimpleNamespace

from runtime import DockerRuntime, KubernetesRuntime


class FakeContainer:
    def __init__(self, cid, name, labels, image="selfhealing:local"):
        self.id = cid
        self.name = name
        self.labels = labels
        self.image = SimpleNamespace(tags=[image])
        self.status = "running"
        self.stopped = False
        self.removed = False
        self.restarted = False

    def restart(self, timeout=5):
        self.restarted = True

    def stop(self, timeout=2):
        self.stopped = True
        self.status = "exited"

    def remove(self, force=False):
        self.removed = True


class FakeContainers:
    def __init__(self, containers):
        self._containers = containers
        self.ran = []

    def list(self, all=False, filters=None):
        items = []
        for container in self._containers:
            if container.removed:
                continue
            if not all and container.stopped:
                continue
            if filters and "label" in filters:
                key, value = filters["label"].split("=", 1)
                if container.labels.get(key) != value:
                    continue
            items.append(container)
        return items

    def get(self, cid):
        for container in self._containers:
            if container.id == cid:
                return container
        raise KeyError(cid)

    def run(self, image, name=None, **kwargs):
        container = FakeContainer(f"id-{name}", name, kwargs.get("labels", {}), image)
        self._containers.append(container)
        self.ran.append(name)
        return container


def catalog(name, extra=False):
    return FakeContainer(
        f"id-{name}",
        name,
        {
            "heal.role": "workload",
            "heal.service": "catalog",
            "heal.instance": name,
            "heal.port": "8000",
            "heal.extra": "true" if extra else "false",
        },
    )


def test_docker_runtime_lists_and_restarts():
    containers = FakeContainers([catalog("catalog-1"), catalog("catalog-2")])
    runtime = DockerRuntime(SimpleNamespace(containers=containers), "selfhealing_default")
    found = runtime.list_instances()
    assert {item.name for item in found} == {"catalog-1", "catalog-2"}
    assert found[0].url.startswith("http://catalog-")
    runtime.restart("id-catalog-1")
    assert containers.get("id-catalog-1").restarted is True


def test_docker_runtime_scales_up_and_down():
    containers = FakeContainers([catalog("catalog-1"), catalog("catalog-2"), catalog("catalog-extra-1", extra=True)])
    runtime = DockerRuntime(SimpleNamespace(containers=containers), "selfhealing_default")
    runtime.scale("catalog", 4)
    assert containers.ran == ["catalog-extra-2"]
    runtime.scale("catalog", 2)
    assert containers.get("id-catalog-extra-1").removed is True
    assert containers.get("id-catalog-1").removed is False
    assert containers.get("id-catalog-2").removed is False


def test_kubernetes_runtime_deletes_pod_and_patches_deployment():
    running = SimpleNamespace(
        metadata=SimpleNamespace(name="catalog-abc", labels={"heal.role": "workload", "heal.service": "catalog"}),
        status=SimpleNamespace(phase="Running", pod_ip="10.0.0.8"),
    )
    pending = SimpleNamespace(
        metadata=SimpleNamespace(name="catalog-new", labels={"heal.role": "workload", "heal.service": "catalog"}),
        status=SimpleNamespace(phase="Pending", pod_ip=None),
    )
    core = SimpleNamespace(
        pods=[running, pending],
        deleted=[],
        list_namespaced_pod=lambda namespace, label_selector=None: SimpleNamespace(items=[running, pending]),
        delete_namespaced_pod=lambda name, namespace: core.deleted.append((namespace, name)),
    )
    apps = SimpleNamespace(patched=[])

    def patch(name, namespace, body):
        apps.patched.append((name, namespace, body))

    apps.patch_namespaced_deployment = patch
    runtime = KubernetesRuntime("selfhealing", core=core, apps=apps)
    found = runtime.list_instances()
    assert [item.name for item in found] == ["catalog-abc"]
    assert found[0].url == "http://10.0.0.8:8000"
    runtime.restart("catalog-abc")
    runtime.scale("catalog", 3)
    assert core.deleted == [("selfhealing", "catalog-abc")]
    assert apps.patched == [("catalog", "selfhealing", {"spec": {"replicas": 3}})]
