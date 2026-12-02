import httpx

from probe import probe_instance


def test_probe_reads_health_and_metrics():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/metrics":
            return httpx.Response(200, json={"latency_ms": 12, "error_rate": 0.5, "rps": 3})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = probe_instance("http://catalog-1:8000", client=client)
    assert result.healthy is True
    assert result.error_rate == 0.5
    assert result.latency_ms == 12
    assert result.rps == 3


def test_probe_treats_connection_errors_as_unhealthy():
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = probe_instance("http://catalog-1:8000", client=client)
    assert result.healthy is False
    assert result.error_rate == 0
