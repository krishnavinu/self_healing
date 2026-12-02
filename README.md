# Self-Healing Distributed Systems Platform

Python services that watch each other and recover on their own. A replica that starts returning errors is pulled out of rotation and restarted. When request rate climbs, the healer adds a replica. When it drops, the extra replica is removed. A separate reviewer scores pull-request diffs and can track GitHub activity and GitHub Actions.

Docker Compose is the demo you can run on a laptop. The same image and a Kubernetes runtime are in [`k8s/`](k8s/) for a real cluster.

## How to explain it

Docker and Kubernetes already restart a dead process. This project is the decision layer in front of that:

- The **detector** flags a replica from its own metrics: failed health checks, a high error rate, a latency spike against that replica's recent baseline (median and MAD), and an Isolation Forest trained on normal latency, error rate, and request rate.
- The **policy** chooses the action. One bad replica is quarantined and restarted. Slowness on every replica, or a high request rate while replicas are healthy, adds capacity instead of restarting everything. Low traffic removes a replica down to a minimum. A cooldown stops the same action from repeating on the next tick.
- The **gateway** round-robins only the addresses the healer published to Redis. The publish happens before the restart, so traffic moves while the bad replica is still coming back.
- The **reviewer** is a logistic regression over diff features (size plus counts of secrets, `shell=True`, `eval`/`exec`, string-built SQL, `pickle.loads`, and bare `except`). Those rules also become review comments. An LLM summary is added only when `LLM_API_KEY` is set. With a GitHub token it records open pull requests, repo events, and Actions runs.

The fault endpoint on the sample services is for the local demo. It is not an authenticated admin API.

## Layout

| Path | Role |
| --- | --- |
| [`services/workload`](services/workload) | Catalog and orders. Same image, different `SERVICE_NAME`. |
| [`services/gateway`](services/gateway) | Reverse proxy. Reads `routing:{service}` from Redis. |
| [`services/healer`](services/healer) | Probe loop, detector, policy, Docker and Kubernetes runtimes. |
| [`services/reviewer`](services/reviewer) | Diff risk model, webhooks, GitHub poll, CI status. |
| [`services/dashboard`](services/dashboard) | One page that shows replicas, actions, reviews, and CI. |
| [`k8s/`](k8s/) | Namespace, RBAC, and Deployments. Healer deletes pods and patches replica counts. |
| [`tests/`](tests/) | Detector, policy, runtimes, gateway, reviewer. No cluster and no Docker required. |

## Run the demo

Docker Desktop needs to be running.

```powershell
docker compose up --build
```

Open [http://localhost:8080](http://localhost:8080).

| Port | Process |
| --- | --- |
| 8080 | Dashboard |
| 8000 | Gateway |
| 8090 | Healer API (`/status`, `/actions`) |
| 8091 | Reviewer API (`/docs`) |
| 18001, 18002 | Catalog replicas, for injecting a fault into one of them |
| 18011 | Orders |

Each service also serves FastAPI docs at `/docs`.

Inject errors into one catalog replica:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:18001/admin/fault -ContentType "application/json" -Body '{"mode":"errors"}'
```

Or use the button on the dashboard. Within a couple of seconds the healer drops `catalog-1` from Redis, the gateway keeps serving `catalog-2`, and the healer restarts `catalog-1`. The restart clears the in-memory fault. The action list shows `quarantine` and `restart`.

`slow` raises latency without failing `/health`, so the detector is what notices it. `crash` kills the process. Compose brings the container back, and the healer restarts it after two failed probes.

Generate load from the dashboard (or send a burst of `POST`s to `http://localhost:8000/api/catalog/work`). Above about 15 requests per second the healer starts `catalog-extra-1`. After the burst ages out and the scale cooldown passes, it removes that extra and leaves the two Compose replicas.

Shut it down with `docker compose down`.

## Reviewer

`POST /review` on port 8091 takes a unified diff. The dashboard has the same form, including a sample risky diff and a sample clean one.

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8091/review -ContentType "application/json" -Body '{"title":"check","diff":"diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1,2 @@\n+API_KEY = \"sk_live_abc123XYZ\"\n"}'
```

Copy [`.env.example`](.env.example) to `.env` only if you want the optional pieces:

- `GITHUB_TOKEN` and `GITHUB_REPO` (`owner/name`) poll open pull requests, repo events, and Actions runs into `/activity` and `/pipelines`.
- `POST_GITHUB_REVIEWS=1` also posts a comment on each open pull request. Leave it at `0` unless you want that.
- `WEBHOOK_SECRET` checks `X-Hub-Signature-256` on `POST /webhooks/github`.
- `LLM_API_KEY` adds a short prose summary from an OpenAI-compatible chat endpoint (`LLM_BASE_URL`, `LLM_MODEL`).

The risk score does not need any of those. Retrain the model with `python scripts/train_review_model.py`. It trains on synthetic feature rows, checks that a secret row scores higher than a clean row, and writes `services/reviewer/model.joblib`.

## Tests

```powershell
python -m pip install -r requirements.txt
python scripts/train_review_model.py
pytest
```

`scripts/smoke_test.py` is the Compose check: it waits until both catalog replicas are visible, injects errors into `catalog-1`, and waits for a quarantine plus a restart. The unit tests do not need Docker.

## Kubernetes

Build the image, load it into the cluster, then apply the manifests. For [kind](https://kind.sigs.k8s.io/):

```powershell
docker build -t selfhealing:local .
kind load docker-image selfhealing:local
kubectl apply -f k8s/
kubectl -n selfhealing port-forward svc/dashboard 8080:8000
```

The healer ServiceAccount can list and delete pods and patch Deployments. Deleting a pod is the restart: the ReplicaSet creates the replacement. Scaling patches `spec.replicas` on the `catalog` or `orders` Deployment. The gateway still uses the Redis list, whose addresses are pod IPs, so a replica the healer does not trust stops receiving traffic even while the Kubernetes Service still knows about it.

Set `HEALER_RUNTIME=kubernetes` is already in [`k8s/05-healer.yaml`](k8s/05-healer.yaml). Compose uses `HEALER_RUNTIME=docker`.

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) installs dependencies, retrains the review model, runs pytest, and builds `selfhealing:local` in a second job. That is the pipeline the reviewer is meant to watch once this repo is on GitHub.

## Recovery rules

These live in [`services/healer/policy.py`](services/healer/policy.py) and are what the tests lock in:

- High errors, or two failed health checks, on one replica: quarantine that replica and restart it. Do not scale.
- Every replica slow, or a healthy service over the request-rate threshold: scale up by one, up to the max. Slow replicas stay in the pool, because restarting them does not add capacity.
- Nothing wrong and request rate under the low threshold: scale down by one, not below the minimum (`catalog` 2, `orders` 1 in the demo).
- Restart cooldown is 20 seconds. Scale cooldown is 15 seconds.
