# SPDX-License-Identifier: Apache-2.0
"""Serving counters with bounded label sets and Prometheus text export."""

from __future__ import annotations

from collections import Counter
import math
import threading
import time

from .errors import check, state
from .metrics import Histogram


class TransportMetrics:
    def __init__(self):
        self._lock = threading.Lock()
        self._started = time.monotonic()
        self._active = 0
        self._peak = 0
        self._counters = Counter()
        self._routes = Counter()
        self._status = Counter()
        self._latency = Histogram()

    def connected(self):
        with self._lock:
            self._active += 1
            self._peak = max(self._active, self._peak)
            self._counters["connections"] += 1

    def disconnected(self):
        with self._lock:
            state(self._active > 0, "unbalanced connection release")
            self._active -= 1

    def response(self, route, status, elapsed, sent, *, stream=False, failed=False):
        with self._lock:
            self._counters["responses"] += 1
            self._counters["bytes"] += sent
            self._counters["streams"] += int(stream)
            self._counters["interrupted"] += int(failed)
            self._status[int(status)] += 1
            self._routes[route] += 1
            self._latency.observe(elapsed)

    def overloaded(self):
        with self._lock:
            self._counters["rejected_connections"] += 1

    def transport_error(self):
        with self._lock:
            self._counters["transport_errors"] += 1

    def snapshot(self):
        with self._lock:
            return {
                "up_seconds": time.monotonic() - self._started,
                "active_connections": self._active,
                "peak_connections": self._peak,
                "counters": dict(self._counters),
                "statuses": {str(status): value for status, value in self._status.items()},
                "routes": dict(self._routes),
                "latency": self._latency.as_record(),
                "buckets": {str(upper) if math.isfinite(upper) else "+Inf": value
                            for upper, value in self._latency.cumulative()},
            }


def _quote(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class _Writer:
    def __init__(self):
        self.lines = []
        self.types = {}

    def field(self, name, value, kind="gauge", *, suffix="", **labels):
        if value is None:
            return
        check(math.isfinite(value), "nonfinite metric")
        full = "aigpu_serve_" + name
        if full not in self.types:
            self.lines.append(f"# TYPE {full} {kind}")
            self.types[full] = kind
        state(self.types[full] == kind, "metric has conflicting types")
        tail = ",".join(f'{k}="{_quote(v)}"' for k, v in sorted(labels.items()))
        if tail:
            tail = "{" + tail + "}"
        if isinstance(value, bool):
            value = int(value)
        self.lines.append(f"{full}{suffix}{tail} {value}")

    def group(self, table, prefix, *, counter=False):
        for name in sorted(table):
            value = table[name]
            if isinstance(value, (int, float)):
                self.field(prefix + name + ("_total" if counter else ""), value,
                           "counter" if counter else "gauge")

    def text(self):
        return "\n".join(self.lines) + "\n"


def prometheus(snapshot, model):
    """Render a snapshot. Request IDs, prompts and completions never become labels."""
    w = _Writer()
    transport = snapshot["http"]
    dispatch = snapshot["dispatch"]
    w.field("model_info", 1, model=model)
    for name in ("waiting", "active", "elapsed_seconds", "output_tokens_per_second"):
        w.field(name, snapshot[name])
    w.group(snapshot["counters"], "engine_", counter=True)
    w.group(dispatch, "dispatch_")
    w.group(dispatch["counters"], "dispatch_", counter=True)
    for reason, count in sorted(snapshot["finish_reasons"].items()):
        w.field("finished_total", count, "counter", reason=reason)
    w.group(snapshot["cache"], "cache_")
    for key in ("page_pool", "prefix"):
        w.group(snapshot["cache"].get(key, {}), "cache_" + key + "_")
    w.group(snapshot["speculation"], "speculation_")
    if "guides" in snapshot:
        w.group(snapshot["guides"], "guide_")
        w.group(snapshot["guides"]["counters"], "guide_", counter=True)
    if "adapters" in snapshot:
        data = snapshot["adapters"]
        w.field("adapter_requests", data["requests"])
        w.group(data["bank"], "adapter_bank_")
        for name, count in data["work"].items():
            if name == "workspace_peak":
                w.field("adapter_workspace_peak_bytes", count)
            else:
                w.field("adapter_" + name + "_total", count, "counter")
    for name, record in sorted(snapshot["histograms"].items()):
        w.field(name + "_count", record["count"], "counter")
        w.field(name + "_sum", record["sum"], "counter")
        for level in ("p50", "p95", "p99"):
            w.field(name + "_quantile_upper", record[level + "_upper"], quantile=level)
    w.group(transport, "http_")
    w.group(transport["counters"], "http_", counter=True)
    for status, count in sorted(transport["statuses"].items()):
        w.field("http_responses_by_status_total", count, "counter", status=status)
    for path, count in sorted(transport["routes"].items()):
        w.field("http_responses_by_route_total", count, "counter", route=path)
    for upper, total in transport["buckets"].items():
        w.field("http_duration_seconds", total, "histogram", suffix="_bucket", le=upper)
    for key in ("sum", "count"):
        w.field("http_duration_seconds", transport["latency"][key], "histogram", suffix="_" + key)
    return w.text()
