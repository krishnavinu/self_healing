from conftest import load_app


def test_find_instance_uses_the_healer_snapshot():
    module = load_app("dashboard")
    status = {
        "services": [
            {
                "name": "catalog",
                "instances": [
                    {"name": "catalog-1", "url": "http://10.0.0.8:8000"},
                    {"name": "catalog-2", "url": "http://10.0.0.9:8000"},
                ],
            }
        ]
    }
    assert module.find_instance(status, "catalog-1") == "http://10.0.0.8:8000"
    assert module.find_instance(status, "missing") is None
