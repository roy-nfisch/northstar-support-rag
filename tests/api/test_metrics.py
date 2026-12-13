import pytest
from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families

from northstar_rag.api.metrics import ApiMetrics


@pytest.mark.unit
def test_latency_histogram_keeps_slow_answers_in_finite_buckets():
    metrics = ApiMetrics("local_extractive")
    metrics.observe_request("/questions/ask", 504, 299)
    samples = {
        sample.labels["le"]: sample.value
        for family in text_string_to_metric_families(
            generate_latest(metrics.registry).decode()
        )
        for sample in family.samples
        if sample.name == "northstar_http_request_duration_seconds_bucket"
    }
    assert samples["240.0"] == 0
    assert samples["300.0"] == 1
