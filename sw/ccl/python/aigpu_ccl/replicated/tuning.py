# SPDX-License-Identifier: Apache-2.0
"""Compare bounded fusion choices against a supplied topology and explicit resource caps."""

from __future__ import annotations

from dataclasses import dataclass, replace

from .._abi import CollectiveError, Status
from .._util import ALGORITHMS, choice, instance, integer, sequence
from ..request import Options
from ..topology import Topology
from ..transport import Limits
from .forecast import Forecast
from .plan import ReplicaPlan
from .rules import BucketLimits, Ownership


@dataclass(frozen=True, slots=True)
class Constraints:
    """Upper bounds for each compiled data operation, independent of tensor storage."""

    workspace: int = 256 << 20
    transport: Limits = Limits()
    launch_ns: int = 0

    def __post_init__(self):
        integer(self.workspace, "workspace")
        instance(self.transport, Limits, "transport limits")
        integer(self.launch_ns, "launch_ns", (1 << 63) - 1)

    def check(self, forecast):
        if forecast.peak_workspace > self.workspace:
            raise ValueError("native rank workspace exceeds budget")
        if forecast.largest_manifest > self.transport.agreement_bytes:
            raise ValueError("native manifest exceeds budget")
        if forecast.largest_packet > self.transport.packet_bytes:
            raise ValueError("native packet exceeds budget")


@dataclass(frozen=True, slots=True)
class Trial:
    """Lightweight evidence for one algorithm and byte limit."""

    bytes: int
    algorithm: str
    reason: str | None
    calls: int | None = None
    estimated_ns: int | None = None
    payload_bytes: int | None = None
    peak_workspace: int | None = None

    @property
    def feasible(self):
        return self.reason is None

    @property
    def score(self):
        if not self.feasible:
            raise ValueError("a rejected candidate has no score")
        return self.estimated_ns, self.peak_workspace, self.payload_bytes, self.calls


class NoSchedule(ValueError):
    """No supplied combination satisfied the native and explicit resource limits."""

    def __init__(self, trials):
        self.trials = tuple(trials)
        super().__init__("no feasible replica schedule")


@dataclass(frozen=True, slots=True)
class Selection:
    """A plan and matching options for constructing a group on the same topology."""

    plan: ReplicaPlan
    options: Options
    forecast: Forecast
    trials: tuple[Trial, ...]
    index: int

    @property
    def best(self):
        return self.trials[self.index]


def _unique(values, label):
    result = sequence(values, label, 32, 1)
    if len(set(result)) != len(result):
        raise ValueError(f"duplicate {label}")
    return result


def _candidates(widths, algorithms):
    sizes = _unique(widths, "bucket width")
    methods = _unique(algorithms, "algorithm")
    if len(sizes) * len(methods) > 64:
        raise ValueError("too many replica scheduling trials")
    for size in sizes:
        integer(size, "candidate bytes", 128 << 20, 1)
    for method in methods:
        if type(method) is not str:
            raise TypeError("expected a plain algorithm name")
        choice(method, ALGORITHMS, "algorithm")
    return tuple((size, method) for size in sizes for method in methods)


def choose(placement, operation, topology, *, widths, algorithms=("automatic",), root=0,
           reductions=None, limits=BucketLimits(), options=Options(), constraints=Constraints()):
    """Choose the least estimated serialized data time among explicit candidates.

    Ties use lower peak rank workspace, payload, call count and finally
    input order. No launch, profiling or host-time inference is involved.
    The returned options include the selected algorithm. Construct the
    Group with these options and the same topology to reproduce it.
    """
    ownership = Ownership(placement, operation, root, reductions)
    instance(limits, BucketLimits, "bucket limits")
    instance(constraints, Constraints, "schedule constraints")
    if instance(topology, Topology, "topology").info.ranks != ownership.size:
        raise ValueError("topology rank count differs from placement")
    if instance(options, Options, "options").algorithm != "automatic":
        raise ValueError("supply algorithm candidates through algorithms")
    # Validate the common numeric options before any candidate trial.
    options._native(topology._api)
    rules = ownership.rules or None
    trials = []
    winner = None
    best = None
    for size, algorithm in _candidates(widths, algorithms):
        settings = replace(options, algorithm=algorithm)
        try:
            plan = ReplicaPlan(placement, operation, root=root, reductions=rules,
                               limits=replace(limits, bytes=size))
            forecast = plan.predict(topology, settings, launch_ns=constraints.launch_ns)
            constraints.check(forecast)
        except CollectiveError as error:
            if error.status not in (Status.UNSUPPORTED, Status.RESOURCE_LIMIT, Status.OVERFLOW):
                raise
            trials.append(Trial(size, algorithm, str(error)))
        except ValueError as error:
            trials.append(Trial(size, algorithm, str(error)))
        else:
            candidate = Trial(size, algorithm, None, forecast.calls, forecast.estimated_ns,
                              forecast.payload_bytes, forecast.peak_workspace)
            if best is None or candidate.score < best.score:
                best = candidate
                winner = (plan, settings, forecast, len(trials))
            trials.append(candidate)
    if winner is None:
        raise NoSchedule(trials)
    plan, settings, forecast, selected = winner
    return Selection(plan, settings, forecast, tuple(trials), selected)
