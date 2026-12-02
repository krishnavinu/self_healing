"""Where instances live: Docker, Kubernetes, or an in-memory list for tests.

The healer decides. These classes only list, restart, and change replica count.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Instance:
    id: str
    service: str
    name: str
    url: str


class UnavailableRuntime:
    """Keeps the API up when Docker or Kubernetes cannot be reached."""

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def list_instances(self) -> list[Instance]:
        return []

    def restart(self, instance_id: str) -> None:
        raise RuntimeError(self.reason)

    def scale(self, service: str, replicas: int) -> None:
        raise RuntimeError(self.reason)


class LocalRuntime:
    def __init__(self, instances: list[Instance] | None = None) -> None:
        self.instances = list(instances or [])
        self.restarts: list[str] = []
        self.scales: list[tuple[str, int]] = []

    def list_instances(self) -> list[Instance]:
        return list(self.instances)

    def restart(self, instance_id: str) -> None:
        self.restarts.append(instance_id)

    def scale(self, service: str, replicas: int) -> None:
        self.scales.append((service, replicas))


class DockerRuntime:
    def __init__(self, client, network: str, workload_image: str | None = None) -> None:
        self.client = client
        self.network = network
        self.workload_image = workload_image or os.getenv(
            "WORKLOAD_IMAGE", "selfhealing-workload:local"
        )

    def list_instances(self) -> list[Instance]:
        containers = self.client.containers.list(
            filters={"label": "heal.role=workload"}
        )
        found: list[Instance] = []
        for container in containers:
            labels = container.labels or {}
            service = labels.get("heal.service")
            if not service:
                continue
            name = labels.get("heal.instance") or container.name.lstrip("/")
            port = labels.get("heal.port", "8000")
            found.append(
                Instance(
                    id=container.id,
                    service=service,
                    name=name,
                    url=f"http://{name}:{port}",
                )
            )
        return found

    def restart(self, instance_id: str) -> None:
        self.client.containers.get(instance_id).restart(timeout=5)

    def scale(self, service: str, replicas: int) -> None:
        containers = self._containers_for(service)
        bases = [item for item in containers if item.labels.get("heal.extra") != "true"]
        extras = [item for item in containers if item.labels.get("heal.extra") == "true"]
        desired_extras = max(0, replicas - len(bases))
        if not bases and not extras:
            return
        if desired_extras > len(extras):
            template = bases[0] if bases else extras[0]
            image = self._image_of(template)
            for _ in range(desired_extras - len(extras)):
                self._spawn(service, image)
        elif desired_extras < len(extras):
            extras_sorted = sorted(extras, key=lambda item: item.name)
            for container in extras_sorted[desired_extras:]:
                container.stop(timeout=2)
                container.remove(force=True)

    def _containers_for(self, service: str) -> list:
        return [
            container
            for container in self.client.containers.list(
                all=True, filters={"label": "heal.role=workload"}
            )
            if (container.labels or {}).get("heal.service") == service
            and not getattr(container, "removed", False)
        ]

    def _image_of(self, container) -> str:
        tags = getattr(getattr(container, "image", None), "tags", None) or []
        if tags:
            return tags[0]
        return self.workload_image

    def _spawn(self, service: str, image: str) -> None:
        existing = {
            container.name.lstrip("/")
            for container in self.client.containers.list(all=True)
        }
        number = 1
        while f"{service}-extra-{number}" in existing:
            number += 1
        name = f"{service}-extra-{number}"
        self.client.containers.run(
            image,
            name=name,
            detach=True,
            network=self.network,
            hostname=name,
            environment={
                "SERVICE_NAME": service,
                "INSTANCE_ID": name,
            },
            labels={
                "heal.role": "workload",
                "heal.service": service,
                "heal.instance": name,
                "heal.port": "8000",
                "heal.extra": "true",
            },
            restart_policy={"Name": "unless-stopped"},
        )


class KubernetesRuntime:
    def __init__(self, namespace: str, core=None, apps=None) -> None:
        self.namespace = namespace
        if core is None or apps is None:
            from kubernetes import client, config

            try:
                config.load_incluster_config()
            except Exception:
                config.load_kube_config()
            core = core or client.CoreV1Api()
            apps = apps or client.AppsV1Api()
        self.core = core
        self.apps = apps

    def list_instances(self) -> list[Instance]:
        pods = self.core.list_namespaced_pod(
            self.namespace, label_selector="heal.role=workload"
        )
        found: list[Instance] = []
        for pod in pods.items:
            phase = getattr(pod.status, "phase", None)
            ip = getattr(pod.status, "pod_ip", None)
            if phase != "Running" or not ip:
                continue
            labels = pod.metadata.labels or {}
            service = labels.get("heal.service") or labels.get("app")
            if not service:
                continue
            name = pod.metadata.name
            found.append(
                Instance(id=name, service=service, name=name, url=f"http://{ip}:8000")
            )
        return found

    def restart(self, instance_id: str) -> None:
        # The ReplicaSet creates a replacement. That is the restart.
        self.core.delete_namespaced_pod(name=instance_id, namespace=self.namespace)

    def scale(self, service: str, replicas: int) -> None:
        self.apps.patch_namespaced_deployment(
            name=service,
            namespace=self.namespace,
            body={"spec": {"replicas": replicas}},
        )
