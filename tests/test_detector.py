from detector import AnomalyDetector, Sample


def test_steady_traffic_is_not_an_anomaly():
    detector = AnomalyDetector()
    for _ in range(12):
        result = detector.observe("catalog-1", Sample(40, 0.0, 2, True))
    assert result.anomaly is False


def test_error_rate_is_flagged_immediately():
    detector = AnomalyDetector()
    result = detector.observe("catalog-1", Sample(30, 0.9, 2, True))
    assert result.anomaly is True
    assert result.reason == "errors"


def test_latency_spike_against_a_flat_baseline():
    detector = AnomalyDetector()
    for _ in range(12):
        detector.observe("catalog-1", Sample(40, 0.0, 2, True))
    result = detector.observe("catalog-1", Sample(220, 0.0, 2, True))
    assert result.anomaly is True
    assert result.reason == "latency"


def test_health_needs_two_failures():
    detector = AnomalyDetector()
    first = detector.observe("catalog-1", Sample(0, 0, 0, False))
    second = detector.observe("catalog-1", Sample(0, 0, 0, False))
    assert first.anomaly is False
    assert second.anomaly is True
    assert second.reason == "health"


def test_instances_do_not_share_history():
    detector = AnomalyDetector()
    detector.observe("catalog-1", Sample(30, 1.0, 1, True))
    other = detector.observe("catalog-2", Sample(30, 0.0, 1, True))
    assert other.anomaly is False


def test_forest_flags_extreme_latency_and_accepts_normal():
    detector = AnomalyDetector()
    assert detector.forest_outlier(Sample(2000, 0.0, 3, True)) is True
    assert detector.forest_outlier(Sample(40, 0.01, 3, True)) is False
