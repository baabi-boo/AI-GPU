# SPDX-License-Identifier: Apache-2.0
"""Paired scan statistics separated by backend and operation."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..rankbench.delivery import Installation
from ..retrieval import Counters
from .statistics import paired


def _empty():
    return {
        **asdict(Counters()),
        "samples": 0,
        "active": 0,
        "compared": 0,
        "exclusions": 0,
        "host_peak": 0,
        "device_peak": 0,
        "longest_ns": 0,
        "arrays_peak": 0,
        "adapted": 0,
    }


def _accumulate(values, phase, name):
    details = phase["scoring"]["stages"][name]
    profile = details["profile"]
    for key, amount in profile["counters"].items():
        values[key] += amount
    values["samples"] += profile["samples"]
    values["active"] += profile["active"]
    values["compared"] += details["compared"]
    values["exclusions"] += details["exclusions"]
    for key in ("host_peak", "device_peak", "longest_ns"):
        values[key] = max(values[key], profile[key])
    for member in phase["workers"]:
        local = member["scans"][name]
        values["adapted"] += local["adapted"]
        values["arrays_peak"] = max(values["arrays_peak"], local["arrays_peak"])


def _identity(values):
    # Source shuffles and target schedules are fixed. No placement
    # decision can change how many items qualify for scoring. The
    # number of emitted pairs, launches or heap changes can differ.
    return tuple(values[key] for key in ("exclusions", "considered", "filtered", "products"))


@dataclass(slots=True)
class _Pair:
    baseline: dict
    proposed: dict


class Comparison:
    """A library and kernel must stay fixed for all pairs, including warmups."""

    def __init__(self):
        self._deployments = {}
        self._population = {}
        self._observations = {}

    def _one(self, trial):
        result = {}
        for ordinal, phase in enumerate(trial.phases):
            if "scoring" not in phase:
                continue
            selection = phase["scoring"]
            deployment = Installation(**selection["installation"])
            backend = deployment.backend
            previous = self._deployments.setdefault(backend, deployment)
            if previous != deployment:
                raise ValueError("owner deployment changed between measured trials")
            for name, stage in selection["stages"].items():
                values = stage["profile"]["counters"]
                identity = _identity({**values, "exclusions": stage["exclusions"]})
                key = (ordinal, name)
                if self._population.setdefault(key, identity) != identity:
                    raise ValueError("placement changed the eligible owner coordinates")
                operation = "train" if name == "train" else "validate"
                group = backend, operation
                if group not in result:
                    result[group] = _empty()
                _accumulate(result[group], phase, name)
        return result

    def add(self, left, right):
        before = self._one(left)
        after = self._one(right)
        if before.keys() != after.keys():
            raise ValueError("paired trials selected different owner backends")
        if left.slot.warmup:
            return
        for key, values in before.items():
            self._observations.setdefault(key, []).append(_Pair(values, after[key]))

    def finish(self):
        groups = {}
        for (backend, operation), pairs in self._observations.items():
            report = groups.setdefault(backend, {
                "installation": asdict(self._deployments[backend]),
            })
            report[operation] = {
                "pairs": len(pairs),
                "metrics": {
                    key: paired((item.baseline[key], item.proposed[key]) for item in pairs)
                    for key in _empty()
                },
            }
        return groups
