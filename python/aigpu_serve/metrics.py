# SPDX-License-Identifier: Apache-2.0
"""Bounded serving metrics with per-request and per-token latency accounting."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter, deque
from dataclasses import asdict, dataclass
import math

from .errors import check, integer, number, state
from .speculative import SpeculationStats


DEFAULT_BUCKETS = tuple(0.0001 * (2 ** i) for i in range(24))


class Histogram:
    def __init__(self, bounds=DEFAULT_BUCKETS):
        self.bounds = tuple(number(value, "histogram bound", 0) for value in bounds)
        check(self.bounds and all(a < b for a, b in zip(self.bounds, self.bounds[1:])),
              "expected ascending histogram bounds")
        self.buckets = [0] * (len(self.bounds) + 1)
        self.total = 0
        self.sum = self.peak = 0.0
        self.low = math.inf

    def observe(self, value):
        x = number(value, "metric", 0)
        self.buckets[bisect_left(self.bounds, x)] += 1
        self.total += 1
        self.low = min(self.low, x)
        self.peak = max(self.peak, x)
        self.sum += x

    def cumulative(self):
        running = 0
        for bound, count in zip(self.bounds, self.buckets):
            running += count
            yield bound, running
        yield math.inf, self.total

    def percentile(self, fraction):
        quantile = number(fraction, "fraction", 0, 1)
        if not self.total:
            return None
        if quantile == 0:
            return self.low
        rank = max(1, math.ceil(quantile * self.total))
        for limit, count in self.cumulative():
            if count >= rank:
                return min(limit, self.peak)
        state(False, "histogram ledger mismatch")

    def as_record(self):
        return {"count": self.total, "sum": self.sum, "min": self.low if self.total else None,
                "max": self.peak if self.total else None,
                "mean": self.sum / self.total if self.total else None,
                "p50_upper": self.percentile(.5), "p95_upper": self.percentile(.95),
                "p99_upper": self.percentile(.99)}


@dataclass(frozen=True, slots=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    visible_tokens: int
    cached_tokens: int
    model_tokens: int
    proposed: int
    accepted: int

    @property
    def total_tokens(self):
        return self.prompt_tokens + self.completion_tokens

    def as_record(self):
        return {"prompt_tokens": self.prompt_tokens, "completion_tokens": self.completion_tokens,
                "total_tokens": self.total_tokens, "prompt_tokens_details": {"cached_tokens": self.cached_tokens}}


@dataclass(frozen=True, slots=True)
class Timing:
    submitted: float
    admitted: float | None
    first_token: float | None
    last_token: float | None
    finished: float

    @property
    def latency(self):
        return self.finished - self.submitted

    @property
    def queued(self):
        end = self.admitted if self.admitted is not None else self.finished
        return end - self.submitted

    @property
    def ttft(self):
        return self.first_token - self.submitted if self.first_token is not None else None

    def time_per_output(self, count):
        if self.first_token is None or self.last_token is None or count <= 1:
            return None
        return (self.last_token - self.first_token) / (count - 1)


@dataclass(frozen=True, slots=True)
class Iteration:
    index: int
    started: float
    ended: float
    waiting: int
    active: int
    batch: int
    prefill: int
    decode: int
    logit_rows: int
    selected: int
    published: int
    forwards: int
    failures: int
    pages_in_use: int

    @property
    def elapsed(self):
        return self.ended - self.started


class Metrics:
    """Snapshot-friendly counters. No token IDs or request text are retained."""

    def __init__(self, started, *, history=128):
        self.started = number(started, "start")
        self.history = deque(maxlen=integer(history, "metric history", 0, 1 << 16))
        self.counters = Counter()
        self.finishes = Counter()
        self.speculation = SpeculationStats()
        self.histograms = {name: Histogram() for name in
                           ("queue_seconds", "first_token_seconds", "request_seconds",
                            "per_output_seconds", "iteration_seconds", "forward_seconds",
                            "batch_size", "tokens_per_batch")}

    def observe_forward(self, count, rows, elapsed, *, failed=False):
        self.counters["forwards"] += 1
        self.counters["executed_tokens"] += count
        self.counters["projected_rows"] += rows
        self.counters["failed_forwards"] += int(failed)
        self.histograms["forward_seconds"].observe(elapsed)

    def observe_iteration(self, record):
        self.history.append(record)
        self.counters["iterations"] += 1
        self.counters["prefill_inputs"] += record.prefill
        self.counters["decode_inputs"] += record.decode
        self.counters["selected_tokens"] += record.selected
        self.counters["published_tokens"] += record.published
        self.histograms["iteration_seconds"].observe(record.elapsed)
        if record.batch:
            self.histograms["batch_size"].observe(record.batch)
            self.histograms["tokens_per_batch"].observe(record.prefill + record.decode)

    def observe_finish(self, reason, usage, timing):
        self.finishes[reason] += 1
        self.counters["finished"] += 1
        self.counters["prompt_tokens"] += usage.prompt_tokens
        self.counters["completion_tokens"] += usage.completion_tokens
        self.counters["cached_tokens"] += usage.cached_tokens
        self.histograms["request_seconds"].observe(timing.latency)
        self.histograms["queue_seconds"].observe(timing.queued)
        if timing.ttft is not None:
            self.histograms["first_token_seconds"].observe(timing.ttft)
        per_output = timing.time_per_output(usage.completion_tokens)
        if per_output is not None:
            self.histograms["per_output_seconds"].observe(per_output)

    def snapshot(self, now, *, active, waiting, cache, trace=False):
        elapsed = number(now - self.started, "metric interval", 0)
        throughput = self.counters["selected_tokens"] / elapsed if elapsed else 0.0
        result = {"elapsed_seconds": elapsed, "waiting": waiting, "active": active,
                  "output_tokens_per_second": throughput, "counters": dict(self.counters),
                  "finish_reasons": dict(self.finishes),
                  "histograms": {key: h.as_record() for key, h in self.histograms.items()},
                  "speculation": {**asdict(self.speculation),
                                  "acceptance_rate": self.speculation.acceptance_rate,
                                  "tokens_per_pass": self.speculation.tokens_per_pass},
                  "cache": asdict(cache)}
        if trace:
            result["iterations"] = [asdict(item) for item in self.history]
        return result
