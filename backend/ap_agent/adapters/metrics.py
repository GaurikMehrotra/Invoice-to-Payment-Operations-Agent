"""integration_core MetricsHook bridged to Prometheus."""

from __future__ import annotations

from prometheus_client import Counter, Histogram

_counters: dict[str, Counter] = {}
_hists: dict[str, Histogram] = {}


def _name(n: str) -> str:
    return "ap_" + n.replace(".", "_").replace("-", "_")


class PrometheusMetricsHook:
    def increment(self, name: str, value: float = 1.0, **labels: str) -> None:
        key = _name(name) + "|" + ",".join(sorted(labels))
        c = _counters.get(key)
        if c is None:
            c = _counters[key] = Counter(_name(name) + "_total", name, sorted(labels))
        (c.labels(**labels) if labels else c).inc(value)

    def observe(self, name: str, value: float, **labels: str) -> None:
        key = _name(name) + "|" + ",".join(sorted(labels))
        h = _hists.get(key)
        if h is None:
            h = _hists[key] = Histogram(_name(name), name, sorted(labels))
        (h.labels(**labels) if labels else h).observe(value)


metrics = PrometheusMetricsHook()
