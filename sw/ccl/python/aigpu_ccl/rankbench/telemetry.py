# SPDX-License-Identifier: Apache-2.0
"""Rank-local measurements with explicit timing scopes and global count reductions."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import hashlib
import math
from time import perf_counter_ns

from ..transport import Traffic
from .input import encode


def distribution(durations):
    """Exact nearest ranks, including the maximum for tiny samples."""
    ordered = sorted(durations)
    if not ordered:
        raise ValueError("latency distribution needs at least one sample")
    n = len(ordered)
    return {"count": n, "total_ns": sum(ordered), "min_ns": ordered[0],
            "p50_ns": ordered[(n - 1) // 2], "p95_ns": ordered[(95 * n - 1) // 100],
            "max_ns": ordered[-1]}


class _Series:
    """Measurements of one operation kind, aggregated over repeated invocations."""

    def __init__(self, first):
        self.first = first
        self.calls = 0
        self.native_ns = 0
        self.signature = 0
        self.traffic = dict.fromkeys((field.name for field in fields(Traffic)), 0)
        self.samples = []

    def add(self, receipt, elapsed):
        self.samples.append(elapsed)
        self.calls += len(receipt.stages)
        self.native_ns += receipt.elapsed_ns
        self.signature += receipt.signature_bytes
        traffic = receipt.traffic
        for name in self.traffic:
            self.traffic[name] += getattr(traffic, name)

    def finish(self):
        return {
            "first": self.first,
            "calls": self.calls,
            "native_ns": self.native_ns,
            "signature_bytes": self.signature,
            "traffic": self.traffic,
            "wall": distribution(self.samples),
        }


class Recorder:
    """Admit a complete, non-overlapping covering of a session's native calls."""

    def __init__(self, session):
        self._session = session
        self._series = {}
        self._current = None
        self._completed = 0

    def record(self, kind, receipt, start):
        elapsed = perf_counter_ns() - start
        session = self._session
        if (receipt.rank, receipt.size) != (session.rank, session.size):
            raise ValueError("receipt belongs to another worker")
        if not receipt.stages:
            raise ValueError("operation has no collective calls")
        if self._current != kind:
            if kind in self._series:
                raise ValueError("interleaved measurements")
            self._current = kind
            self._series[kind] = _Series(self._completed + 1)
        for stage in receipt.stages:
            report = stage.report
            self._completed += 1
            if report.epoch != session.epoch or report.sequence != self._completed or report.tag:
                raise ValueError("collective receipt is stale or out of sequence")
        self._series[kind].add(receipt, elapsed)

    def finish(self):
        progress = self._session.progress
        if progress.aborted or progress.active or progress.completed != self._completed:
            raise RuntimeError("native session is not fully accounted for")
        return {name: metric.finish() for name, metric in self._series.items()}


@dataclass(slots=True)
class Activity:
    """Local, additive source and catalog work. Products count dense scan upper bounds."""

    targets: int = 0
    negatives: int = 0
    context_items: int = 0
    learning_products: int = 0
    candidates_sent: int = 0
    candidates_received: int = 0
    logical_reads: int = 0
    owner_occurrences: int = 0
    owner_fetches: int = 0
    context_issued: int = 0
    context_requests: int = 0
    context_fetches: int = 0
    context_occurrences: int = 0
    candidate_issued: int = 0
    candidate_requests: int = 0

    def add(self, step):
        work = step.activity
        context, search, candidates = work.context, work.search, work.candidates
        self.targets += step.window.local_size
        self.negatives += int(step.negatives.counts.sum())
        self.context_items += int(context.tokens)
        self.learning_products += search.products
        self.candidates_sent += search.candidates_sent
        self.candidates_received += search.candidates_received
        self.logical_reads += work.logical_reads
        self.owner_occurrences += context.owner_occurrences + candidates.owner_occurrences
        self.owner_fetches += context.owner_rows + candidates.owner_rows
        self.context_issued += context.distinct
        self.context_requests += context.traffic.inbound
        self.context_fetches += context.owner_rows
        self.context_occurrences += context.owner_occurrences
        self.candidate_issued += candidates.distinct
        self.candidate_requests += candidates.traffic.inbound

    def as_dict(self):
        return {name: int(value) for name, value in asdict(self).items()}


class Learning:
    """Observe all globally agreed steps, including the short batch at each epoch tail."""

    def __init__(self, updates):
        self.next_update = updates
        self._first = None
        self._last = None
        self._targets = 0
        self._terms = []
        self._clipped = 0
        self._peak_norm = 0.0
        self._row_updates = 0
        self._totals = {}
        self._observations = hashlib.sha256()
        self.local = Activity()

    def add(self, step):
        event = step.observation
        if not event.applied:
            reasons = ", ".join(f"rank {v.rank} {v.stage}" for v in event.failures)
            raise ArithmeticError(f"training {event.status} at update {self.next_update} ({reasons})")
        if (event.before != self.next_update or event.after != self.next_update + 1
                or step.state.updates != event.after):
            raise ValueError("optimizer cursor diverged from the requested updates")
        self.next_update = event.after
        counts = asdict(step.counts)
        for name, value in counts.items():
            self._totals[name] = self._totals.get(name, 0) + value
        info = {"loss": float(step.mean), "rate": event.rate, "norm": event.norm,
                "clip_factor": event.factor, "updates": event.after}
        if self._first is None:
            self._first = info
        self._last = info
        self._clipped += int(event.factor < 1.)
        self._peak_norm = max(self._peak_norm, event.norm)
        self._row_updates += event.touched
        self._targets += step.counts.targets
        self._terms.append(info["loss"] * step.counts.targets)
        # The parent can detect any worker disagreement without
        # retaining a variable-length per-update trace in the result.
        self._observations.update(encode((info, counts, event.touched)).encode("ascii"))
        self.local.add(step)

    def finish(self):
        if not self._terms:
            return None
        return {
            "digest": self._observations.hexdigest(),
            "counts": self._totals,
            "mean_loss": math.fsum(self._terms) / self._targets,
            "first": self._first,
            "last": self._last,
            "max_gradient_norm": self._peak_norm,
            "clipped_batches": self._clipped,
            "row_updates": self._row_updates,
        }


def verification(result):
    """Local work delegated by the deterministic owner assignment."""
    worker = result.receipt.rank
    return {
        "files": result.local.owners,
        "logical": result.local.logical,
        "stored": result.local.stored,
        "frames": result.local.frames,
        "compressed": result.compressed[worker],
    }


def recovery(cost):
    """Frame-level decode and selection work, excluding catalog and manifest I/O."""
    return {
        "owners": [item.owner for item in cost.files],
        "logical": cost.logical,
        "read": cost.bytes,
        "decoded": cost.decoded,
        "selected": cost.selected,
        "skipped": cost.skipped,
        "compressed": sum(item.compressed for item in cost.files),
    }
