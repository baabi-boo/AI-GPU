# SPDX-License-Identifier: Apache-2.0
"""Paired workload comparisons with explicit exclusions and rank-based uncertainty."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import comb, isfinite
from statistics import median
from typing import Iterable

from .profile import Capture
from .records import check, same


@dataclass(frozen=True)
class Change:
    key: str
    unit: str
    baseline: int | float
    candidate: int | float
    delta: int | float
    percent: float | None
    lower: int | float | None
    upper: int | float | None
    increased: int
    decreased: int
    unchanged: int


@dataclass(frozen=True)
class Comparison:
    baseline: str
    candidate: str
    count: int
    changes: tuple[Change, ...]
    unmatched: tuple[str, ...]
    differences: tuple[str, ...]
    sources: tuple[tuple[str, str], ...]

    def as_record(self) -> dict:
        return {"format": "aigpu-prof-diff-v1", **asdict(self)}


def _ranks(count: int) -> tuple[int, int] | None:
    """Exact two-sided distribution-free 95% bounds for a continuous median."""
    total = 1 << count
    tail = 0
    last = -1
    for i in range(count // 2):
        tail += comb(count, i)
        if tail * 40 > total:
            break
        last = i
    if last < 0:
        return None
    return last, count - last - 1


def _change(key: str, unit: str, left: list, right: list,
            ranks: tuple[int, int] | None) -> Change:
    deltas = sorted(b - a for a, b in zip(left, right, strict=True))
    # Never silently drop a repetition with a zero denominator.
    relative = None
    if all(left):
        relative = median(100 * (b - a) / abs(a) for a, b in zip(left, right, strict=True))
    center = median(left), median(right), median(deltas)
    check(all(isfinite(v) for v in (*center, *deltas)) and (relative is None or isfinite(relative)),
          f"comparison overflows for {key}")
    return Change(key, unit, *center, relative,
                  deltas[ranks[0]] if ranks else None, deltas[ranks[1]] if ranks else None,
                  sum(x > 0 for x in deltas), sum(x < 0 for x in deltas), deltas.count(0))


def _identity(capture: Capture, *, allow_build_change: bool) -> dict:
    check(capture.outcome == "complete", "incomplete captures cannot be performance samples")
    properties = capture.attributes
    if capture.kind == "dxa":
        fixed = ("m", "k", "n", "a_sha256", "b_sha256", "output_sha256",
                 "replayed", "output_checked")
        tools = ("elf_sha256", "tool_sha256", "model_revision")
    elif capture.kind == "pmu":
        fixed = ("workload", "driver", "counter_class", "cores", "threads", "warps")
        fixed += ("xlen", "clusters", "cores_per_cluster", "socket_size", "issue_width", "detail")
        tools = ("config_sha256",)
    else:
        check(False, f"no comparison contract for {capture.kind}")
    keys = fixed if allow_build_change else fixed + tools
    result = {"kind": capture.kind}
    for field in keys:
        check(field in properties, f"missing comparison field {field}")
        result[field] = properties[field]
    if capture.kind == "pmu":
        for key in ("operations", "block_bytes", "peak_ops", "peak_bytes"):
            result[key] = properties.get(key)
        result["data_sha256"] = properties.get("data_sha256")
        result["collected"] = "build_sha256" in properties
        if not allow_build_change:
            result["build_sha256"] = properties.get("build_sha256")
        result["availability"] = {k: v for k, v in properties.items() if k.endswith("_disabled")}
    return result


def _variant(capture: Capture) -> dict:
    keys = ("encoding", "elf_sha256", "tool_sha256", "model_revision", "config_sha256", "build_sha256")
    return {k: capture.attributes[k] for k in keys if k in capture.attributes}


def compare(samples: Iterable[tuple[Capture, Capture]], *, allow_build_change=False) -> Comparison:
    pairs = list(samples)
    check(1 <= len(pairs) <= 1024, "comparison requires 1 to 1024 matched repetitions")
    base, candidate = pairs[0]
    identity = _identity(base, allow_build_change=allow_build_change)
    variants = (_variant(base), _variant(candidate))
    indices = []
    used = set()
    for i, pair in enumerate(pairs):
        for side, capture in enumerate(pair):
            record = _identity(capture, allow_build_change=allow_build_change)
            same(record, identity, f"repetition {i+1} workload")
            same(_variant(capture), variants[side], f"repetition {i+1} variant")
            if len(pairs) > 1:
                check(capture.source_sha256 not in used, "a repetition reuses an input capture")
            used.add(capture.source_sha256)
            indices.append(capture.index())
    common = set.intersection(*(set(index) for index in indices))
    all_keys = set.union(*(set(index) for index in indices))
    check(common, "no shared measurements")
    ranks = _ranks(len(pairs))
    changes = []
    for key in sorted(common):
        unit = indices[0][key].unit
        check(all(index[key].unit == unit for index in indices), f"unit mismatch on {key}")
        before = [index[key].value for index in indices[::2]]
        after = [index[key].value for index in indices[1::2]]
        changes.append(_change(key, unit, before, after, ranks))
    differences = tuple(k for k in variants[0] if variants[0][k] != variants[1].get(k))
    return Comparison(base.name, candidate.name, len(pairs), tuple(changes),
                      tuple(sorted(all_keys - common)), differences,
                      tuple((a.source_sha256, b.source_sha256) for a, b in pairs))
