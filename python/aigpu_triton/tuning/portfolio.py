# SPDX-License-Identifier: Apache-2.0
"""Exact measured dispatch selection under a common VXBIN storage budget.

A single native image may serve multiple scalar keys. The optimizer charges
its bytes once while retaining the observed score of each specialization.
Only finalists that completed every measurement can contribute a choice.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction

from aigpu_cc.ir.types import MAX_ADDRESS, integer
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.experiment import MAX_COMPILE, MAX_VARIANTS

from ..contracts import require
from .analysis import Analysis, Envelope, Point, rational
from .policy import OBJECTIVES
from .store import KEY
from .study import Study


MAX_KEYS = 128
MAX_FRONTIER = 65536
MAX_TRANSITIONS = 4_000_000


def _key(value, label):
    require(type(value) is str and KEY.fullmatch(value), f"expected a hexadecimal {label}")


@dataclass(frozen=True, slots=True)
class Choice:
    """One feasible implementation and exact per-dispatch score."""

    index: int
    image_sha256: str
    image_bytes: int
    cost: Fraction

    def __post_init__(self):
        integer(self.index, "candidate index", 0, MAX_VARIANTS - 1)
        _key(self.image_sha256, "native image digest")
        integer(self.image_bytes, "VXBIN byte count", 1, MAX_ADDRESS)
        require(type(self.cost) is Fraction and self.cost > 0, "expected a positive rational cost")
        require(self.cost.numerator.bit_length() <= 192 and self.cost.denominator.bit_length() <= 64,
                "cost exceeds deployment arithmetic limits")

    def describe(self):
        return {**asdict(self), "cost": rational(self.cost)}


@dataclass(frozen=True, slots=True)
class Demand:
    """Exactly one feasible choice must be selected for this dispatch key."""

    key: str
    weight: int
    choices: tuple[Choice, ...]

    def __post_init__(self):
        _key(self.key, "dispatch key")
        integer(self.weight, "relative dispatch count", 1, 1_000_000_000)
        require(type(self.choices) in (tuple, list) and 1 <= len(self.choices) <= MAX_COMPILE
                and all(type(c) is Choice for c in self.choices), "expected bounded deployment choices")
        require(len({c.index for c in self.choices}) == len(self.choices), "duplicate candidate index")
        object.__setattr__(self, "choices", tuple(sorted(self.choices, key=lambda c: c.index)))

    def best(self) -> Choice:
        return min(self.choices, key=lambda c: (c.cost, c.index))

    def choice(self, index: int) -> Choice:
        integer(index, "candidate index", 0, MAX_VARIANTS - 1)
        for candidate in self.choices:
            if candidate.index == index:
                return candidate
        raise KeyError(index)


@dataclass(frozen=True, slots=True)
class Storage:
    max_bytes: int
    max_states: int = 16384
    max_transitions: int = 1_000_000

    def __post_init__(self):
        integer(self.max_bytes, "VXBIN budget", 1, MAX_ADDRESS)
        integer(self.max_states, "frontier state budget", 1, MAX_FRONTIER)
        integer(self.max_transitions, "transition budget", 1, MAX_TRANSITIONS)


@dataclass(frozen=True, slots=True)
class Progress:
    """Search counters for one dispatch key, in the canonical key order."""

    expanded: int
    over_capacity: int
    discarded: int
    retained: int

    def __post_init__(self):
        require(self.expanded == self.over_capacity + self.discarded + self.retained,
                "inconsistent portfolio search accounting")


@dataclass(frozen=True, slots=True)
class Assignment:
    demands: tuple[Demand, ...]
    choices: tuple[Choice, ...]
    progress: tuple[Progress, ...]
    storage: Storage

    @property
    def images(self) -> dict[str, int]:
        return {choice.image_sha256: choice.image_bytes for choice in self.choices}

    @property
    def used_bytes(self) -> int:
        return sum(self.images.values())

    @property
    def objective(self) -> Fraction:
        return sum(d.weight * c.cost for d, c in zip(self.demands, self.choices, strict=True))

    @property
    def normalized(self) -> Fraction:
        return self.objective / sum(d.weight for d in self.demands)

    @property
    def unconstrained(self) -> Fraction:
        """Lower bound with no storage limit, expressed in the same units as objective."""
        return sum(d.weight * d.best().cost for d in self.demands)

    def describe(self) -> dict:
        return {
            "storage": asdict(self.storage),
            "images": self.images,
            "used_bytes": self.used_bytes,
            "objective": rational(self.objective),
            "weighted_average": rational(self.normalized),
            "unconstrained_objective": rational(self.unconstrained),
            "relative_to_unconstrained": rational(self.objective / self.unconstrained),
            "entries": [
                {
                    "dispatch_key": demand.key,
                    "weight": demand.weight,
                    "options": len(demand.choices),
                    "selected": choice.describe(),
                    "progress": asdict(progress),
                }
                for demand, choice, progress in zip(self.demands, self.choices, self.progress, strict=True)
            ],
        }


@dataclass(frozen=True, slots=True)
class _Prefix:
    """A frontier state before processing the next dispatch key.

    Only identities that appear in a later key matter to future cost.
    All earlier images still contribute to total bytes.
    """

    live: frozenset[str]
    used: int
    cost: Fraction
    indices: tuple[int, ...]

    def extend(self, position, demand, choice, last_use):
        live = self.live
        if choice.image_sha256 in live:
            size = self.used
        else:
            size = self.used + choice.image_bytes
            live = live | {choice.image_sha256}
        carry = frozenset(image for image in live if last_use[image] > position)
        return _Prefix(carry, size, self.cost + demand.weight * choice.cost,
                       self.indices + (choice.index,))


def _nondominated(groups):
    # Histories sharing a live set pay exactly the same cost for every
    # suffix. With increasing bytes, keep a state only on a strict cost
    # improvement. Smaller storage wins ties before configuration order.
    frontier = []
    for by_size in groups.values():
        best = None
        for size in sorted(by_size):
            item = by_size[size]
            if best is None or item.cost < best:
                frontier.append(item)
                best = item.cost
    return frontier


def _step(position, demand, last_use, frontier, storage, transitions):
    expanded = len(frontier) * len(demand.choices)
    if expanded + transitions > storage.max_transitions:
        raise CapacityError(f"portfolio search transition limit at dispatch {position}")
    rejected = count = 0
    groups = {}
    for prior in frontier:
        for candidate in demand.choices:
            state = prior.extend(position, demand, candidate, last_use)
            if state.used > storage.max_bytes:
                rejected += 1
                continue
            bucket = groups.setdefault(state.live, {})
            old = bucket.get(state.used)
            if old is None:
                count += 1
                if count > storage.max_states:
                    raise CapacityError(f"portfolio search state limit at dispatch {position}")
                bucket[state.used] = state
            elif (state.cost, state.indices) < (old.cost, old.indices):
                bucket[state.used] = state
    if not groups:
        raise CapacityError(f"cannot fit every dispatch in {storage.max_bytes} VXBIN bytes")
    entries = _nondominated(groups)
    stats = Progress(expanded, rejected, expanded - rejected - len(entries), len(entries))
    return entries, stats


def _frontier(demands, storage):
    require(type(storage) is Storage, "expected a checked storage budget")
    require(type(demands) in (tuple, list) and 1 <= len(demands) <= MAX_KEYS
            and all(type(item) is Demand for item in demands), "expected bounded dispatch demands")
    demands = tuple(sorted(demands, key=lambda d: d.key))
    require(len({d.key for d in demands}) == len(demands), "duplicate dispatch key")
    sizes = {}
    last_use = {}
    for position, demand in enumerate(demands):
        for candidate in demand.choices:
            digest = candidate.image_sha256
            size = sizes.setdefault(digest, candidate.image_bytes)
            require(size == candidate.image_bytes, "inconsistent byte count for one image")
            last_use[digest] = position
    frontier = [_Prefix(frozenset(), 0, Fraction(0), ())]
    history = []
    transitions = 0
    for position, demand in enumerate(demands):
        frontier, progress = _step(position, demand, last_use, frontier, storage, transitions)
        history.append(progress)
        transitions += progress.expanded
    return demands, tuple(history), frontier


def _restore(demands, history, storage, best):
    choices = tuple(d.choice(i) for d, i in zip(demands, best.indices, strict=True))
    result = Assignment(demands, choices, history, storage)
    require(not best.live and result.used_bytes == best.used and result.objective == best.cost,
            "portfolio reconstruction differs from optimum")
    return result


def allocate(demands: tuple[Demand, ...], storage: Storage) -> Assignment:
    """Find an exact minimum-cost feasible choice per key or fail explicitly.

    Tie order is total distinct VXBIN bytes, followed by the vector of
    configuration indices in ascending key order. Reaching a state or
    transition limit raises rather than returning an approximate solution.
    """
    demands, history, frontier = _frontier(demands, storage)
    best = min(frontier, key=lambda item: (item.cost, item.used, item.indices))
    return _restore(demands, history, storage, best)


@dataclass(frozen=True, slots=True)
class Breakpoint:
    """The lowest cost from this byte count until the next strict improvement."""

    first_byte: int
    last_byte: int
    choice: Assignment

    def describe(self):
        return {
            "min_bytes": self.first_byte,
            "max_bytes": self.last_byte,
            "cost": rational(self.choice.objective),
            "indices": [c.index for c in self.choice.choices],
        }


def breakpoints(demands: tuple[Demand, ...], storage: Storage):
    """Stream every optimal capacity interval without repeating the dynamic program.

    Budgets below the first interval are infeasible. The assignments
    retain the search's original maximum and traversal statistics.
    """
    demands, history, frontier = _frontier(demands, storage)
    # After the last key every live set is empty. The surviving states
    # are already ordered by increasing bytes and strict decreases in cost.
    for i, state in enumerate(frontier):
        limit = frontier[i+1].used - 1 if i + 1 < len(frontier) else storage.max_bytes
        option = _restore(demands, history, storage, state)
        yield Breakpoint(state.used, limit, option)


@dataclass(frozen=True, slots=True)
class Workload:
    study: Study
    weight: int = 1
    envelope: Envelope = Envelope()

    def __post_init__(self):
        require(type(self.study) is Study and type(self.envelope) is Envelope,
                "expected a verified race and a deployment envelope")
        integer(self.weight, "relative dispatch count", 1, 1_000_000_000)

    def demand(self, objective: str) -> Demand:
        analysis = Analysis.compute(self.study, objective=objective, envelope=self.envelope)
        options = []
        # A locally dominated implementation can still win when its
        # executable is shared by another workload.
        for point in analysis.eligible:
            image = self.study.image(point.index)
            options.append(Choice(point.index, image.executable_sha256, point.image_bytes,
                                  point.average))
        if not options:
            raise CapacityError(f"no eligible finalists for dispatch {self.study.dispatch_key}")
        return Demand(self.study.dispatch_key, self.weight, tuple(options))


@dataclass(frozen=True, slots=True)
class Portfolio:
    objective: str
    workloads: tuple[Workload, ...]
    assignment: Assignment

    @classmethod
    def solve(cls, workloads, storage: Storage, *, objective: str = "cycles") -> Portfolio:
        require(type(objective) is str and objective in OBJECTIVES, "unknown portfolio objective")
        require(type(workloads) in (tuple, list) and 1 <= len(workloads) <= MAX_KEYS
                and all(type(entry) is Workload for entry in workloads),
                "expected a bounded workload sequence")
        ordered = tuple(sorted(workloads, key=lambda w: w.study.dispatch_key))
        require(len({(item.study.identity_sha256, item.study.records_sha256,
                       item.study.board.runner_sha256) for item in ordered}) == 1,
                "all workloads must use the same target, supporting files and runner")
        assignment = allocate(tuple(entry.demand(objective) for entry in ordered), storage)
        return cls(objective, ordered, assignment)

    @property
    def selected(self) -> tuple[Point, ...]:
        pairs = zip(self.workloads, self.assignment.choices, strict=True)
        return tuple(Point.inspect(workload.study, choice.index, self.objective)
                     for workload, choice in pairs)

    def describe(self) -> dict:
        return {
            "metric": self.objective,
            "allocation": self.assignment.describe(),
            "workloads": [
                {
                    "key": workload.study.dispatch_key,
                    "study_sha256": workload.study.digest(),
                    "envelope": asdict(workload.envelope),
                    "configured_winner": workload.study.winner,
                    "selection": point.describe(),
                }
                for workload, point in zip(self.workloads, self.selected, strict=True)
            ],
        }
