# SPDX-License-Identifier: Apache-2.0
"""Descriptive paired statistics with exact ratios and explicit execution-order strata."""

from __future__ import annotations

from dataclasses import dataclass, fields
from fractions import Fraction
from statistics import median

from .protocol import SIDES


def ratio(value):
    return {"numerator": value.numerator, "denominator": value.denominator}


def distribution(values):
    """Nearest-rank p95, midpoint median and unscaled median absolute deviation."""
    ordered = sorted(map(Fraction, values))
    if not ordered:
        return None
    count = len(ordered)
    middle = median(ordered)
    deviation = median(abs(value - middle) for value in ordered)
    return {
        "count": count, "median": ratio(middle), "mad": ratio(deviation),
        "minimum": ratio(ordered[0]), "maximum": ratio(ordered[-1]),
        "p95": ratio(ordered[(95 * count - 1) // 100]),
    }


def paired(samples):
    """Every delta uses measurements from the same pair. A zero baseline has no ratio."""
    baseline = []
    proposed = []
    deltas = []
    ratios = []
    for left, right in samples:
        baseline.append(left)
        proposed.append(right)
        deltas.append(right - left)
        if left:
            ratios.append(Fraction(right, left))
    return {
        "baseline": distribution(baseline),
        "proposed": distribution(proposed),
        "difference": distribution(deltas),
        "ratio": distribution(ratios),
        "zero_baseline": len(deltas) - len(ratios),
        "lower": sum(change < 0 for change in deltas),
        "tied": sum(change == 0 for change in deltas),
        "higher": sum(change > 0 for change in deltas),
    }


def _count(item, name):
    value = item[name]
    if type(value) is not int or value < 0:
        raise ValueError(f"invalid recorded {name}")
    return value


@dataclass(frozen=True, slots=True)
class Observation:
    """Totals from one measured execution. Clock intervals are host wall time."""

    elapsed_ns: int
    job_sum_ns: int
    train_max_sum_ns: int
    evaluation_max_sum_ns: int
    native_sum_ns: int
    calls: int
    wire_bytes: int
    payload_bytes: int
    socket_frames: int
    checkpoint_reads: int
    checkpoint_decoded: int
    checkpoint_published: int
    request_bytes: int
    read_bytes: int
    work: int
    peak_ticks: Fraction

    def as_dict(self):
        return {key.name: ratio(getattr(self, key.name)) for key in fields(self)}

    @classmethod
    def collect(cls, result, measured):
        phases = result["phases"]
        summary = result["summary"]
        training = evaluation = native = 0
        for phase in phases:
            for operation, counter in phase["operations"].items():
                native += _count(counter, "native_sum_ns")
                if operation == "train":
                    training += _count(counter["owner_wall"], "max_ns")
                if operation in ("before_evaluate", "after_evaluate"):
                    evaluation += _count(counter["owner_wall"], "max_ns")
        owners = [owner for entry in measured for owner in entry.owners]
        return cls(
            _count(summary, "elapsed_ns"), _count(summary, "job_sum_ns"),
            training, evaluation, native, _count(summary, "calls"),
            _count(summary, "wire_bytes"), sum(_count(phase, "data_payload") for phase in phases),
            _count(summary, "frames"), _count(summary, "checkpoint_reads"),
            sum(_count(phase["files"], "decoded_bytes") for phase in phases),
            _count(summary, "published_bytes"), sum(item.request_bytes for item in owners),
            sum(item.read_bytes for item in owners), sum(item.work for item in owners),
            max(entry.peak for entry in measured),
        )


@dataclass(frozen=True, slots=True)
class Sample:
    """One complete pair. The position of each side is independent of its role."""

    first: str
    baseline: Observation
    proposed: Observation


def _group(samples):
    result = {}
    for key in fields(Observation):
        result[key.name] = paired((getattr(row.baseline, key.name), getattr(row.proposed, key.name))
                                  for row in samples)
    return {"pairs": len(samples), "metrics": result}


def summarize(measured):
    """Pool all measured pairs and report each nonempty order separately."""
    if not measured:
        raise ValueError("no measured pairs")
    by_order = {}
    for side in SIDES:
        subset = tuple(pair for pair in measured if pair.first == side)
        if subset:
            by_order[side] = _group(subset)
    return {"all": _group(measured), "first": by_order}
