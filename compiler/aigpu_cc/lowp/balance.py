# SPDX-License-Identifier: Apache-2.0
"""Choose per-weight formats using measured distortion and an exact packed-byte frontier."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction

from aigpu_sdk.weights import WeightStore

from ..ir.types import MAX_ADDRESS, InvalidIR, integer
from .calibration import Report, Search
from .checkpoint import Receipt, _scan, convert
from .formats import Format
from .manifest import Budget, Catalog, Entry, Matrix, Plan, Request


@dataclass(frozen=True, slots=True)
class Sweep:
    """One weight and the exact set of formats considered admissible for it."""

    name: str
    formats: tuple[Format, ...] = tuple(Format)
    axis: int = -1
    weight: int = 1
    source_sha256: str | None = None

    def __post_init__(self):
        if type(self.formats) not in (tuple, list) or not self.formats:
            raise InvalidIR("supply at least one format per weight")
        options = tuple(Format.parse(f) for f in self.formats)
        if len(set(options)) != len(options):
            raise InvalidIR("duplicate format in precision sweep")
        object.__setattr__(self, "formats", options)
        integer(self.weight, "distortion weight", 1, (1 << 31) - 1)
        Request(self.name, self.formats[0], self.axis, source_sha256=self.source_sha256)

    @classmethod
    def parse(cls, item):
        if (type(item) is not dict or "name" not in item
                or set(item) - {"name", "formats", "axis", "weight", "source_sha256"}):
            raise InvalidIR("expected name and optional formats, axis, weight and source_sha256")
        return cls(**item)


@dataclass(frozen=True, slots=True)
class Limits:
    """Independent bounds on model size, frontier width and total dynamic-program transitions."""

    tensors: int = 256
    states: int = 16_384
    transitions: int = 1_000_000

    def __post_init__(self):
        integer(self.tensors, "sweep tensor count", 1, 1024)
        integer(self.states, "frontier states", 1, 65_536)
        integer(self.transitions, "frontier transitions", 1, 8_000_000)


@dataclass(frozen=True, slots=True)
class Observation:
    entry: Entry
    report: Report
    weight: int

    @property
    def nbytes(self):
        return self.entry.matrix.blocks.nbytes

    @property
    def score(self):
        count = 1 if self.report.search.metric == "max_abs" else self.report.elements
        return Fraction(self.report.loss) * self.weight * count

    def describe(self):
        return {
            "format": self.entry.matrix.blocks.format.value,
            "packed_bytes": self.nbytes,
            "calibration": self.report.describe(),
            "source_sha256": self.entry.source_sha256,
            "values_sha256": self.entry.values_sha256,
            "scales_sha256": self.entry.scales_sha256,
            "weight": self.weight,
        }


@dataclass(frozen=True, slots=True)
class State:
    """One nondominated payload size and an exact combination of binary64 losses."""

    nbytes: int
    score: Fraction
    choices: tuple[int, ...]

    def advance(self, index, option: Observation, maximum: bool):
        next_score = option.score
        next_score = max(self.score, next_score) if maximum else self.score + next_score
        return State(self.nbytes + option.nbytes, next_score, (*self.choices, index))

    def describe(self):
        return {"packed_bytes": self.nbytes, "objective": float(self.score), "choices": self.choices}


@dataclass(frozen=True, slots=True)
class Allocation:
    state: State
    observations: tuple[Observation, ...]
    search: Search

    @property
    def catalog(self):
        return Catalog(tuple(v.entry for v in self.observations))

    @property
    def requests(self):
        return tuple(Request(x.entry.matrix.name, x.entry.matrix.blocks.format,
                             x.entry.matrix.blocks.axis, self.search, x.entry.source_sha256)
                     for x in self.observations)

    def apply(self, source: WeightStore, directory, *, budget: Budget = Budget()) -> Receipt:
        """Repeat the selected conversions and require identical packed bytes before publishing."""
        return convert(source, directory, self.requests, budget=budget,
                       expected_catalog_sha256=self.catalog.digest())

    def describe(self):
        return {
            **self.state.describe(),
            "catalog_sha256": self.catalog.digest(),
            "requests": [asdict(request) for request in self.requests],
        }


@dataclass(frozen=True, slots=True)
class Frontier:
    groups: tuple[tuple[Observation, ...], ...]
    search: Search
    states: tuple[State, ...]
    transitions: int
    widths: tuple[int, ...]
    work: int

    def choose(self, capacity: int) -> Allocation:
        bound = integer(capacity, "packed byte budget", 1, MAX_ADDRESS)
        for state in reversed(self.states):
            if state.nbytes <= bound:
                selected = tuple(group[index] for group, index in zip(self.groups, state.choices, strict=True))
                return Allocation(state, selected, self.search)
        raise InvalidIR(f"no mixed precision plan fits {capacity} bytes, minimum is {self.states[0].nbytes}")

    def describe(self):
        return {
            "search": asdict(self.search),
            "objective": "maximum_weighted_error" if self.search.metric == "max_abs" else "weighted_sum",
            "candidate_elements": self.work,
            "minimum_bytes": self.states[0].nbytes,
            "transitions": self.transitions,
            "widths": self.widths,
            "trials": [
                {"name": group[0].entry.matrix.name, "options": [item.describe() for item in group]}
                for group in self.groups
            ],
            "points": [state.describe() for state in self.states],
        }


def _prepare(source: WeightStore, jobs: tuple[Sweep, ...], search: Search, budget: Budget):
    total_work = total_read = 0
    groups = []
    for job in jobs:
        plans = []
        for mode in job.formats:
            request = Request(job.name, mode, job.axis, search, job.source_sha256)
            plan = Plan.build(source, [request], budget=budget)
            total_work += plan.work
            plans.append(plan.matrices[0])
        total_read += plans[0].source.nbytes
        groups.append(tuple(plans))
    if total_work > budget.max_work:
        raise InvalidIR(f"precision sweep needs {total_work} candidate elements, exceeds max_work")
    if total_read > budget.max_bytes:
        raise InvalidIR("source sweep exceeds max_bytes")
    return tuple(groups), total_work


def _measure(source: WeightStore, job: Sweep, trials: tuple[Matrix, ...], budget: Budget):
    expected = job.source_sha256
    result = []
    for matrix in trials:
        entry, measurement = _scan(source, matrix, budget)
        if expected is not None and expected != entry.source_sha256:
            raise InvalidIR(f"{job.name}: source digest mismatch")
        expected = entry.source_sha256
        result.append(Observation(entry, measurement, job.weight))
    return tuple(result)


def _advance(states: tuple[State, ...], observations: tuple[Observation, ...],
             maximum: bool, capacity: int, limits: Limits):
    # For every byte size, keep just its best achievable loss. Reject a
    # larger-byte state if a smaller one offers the same or better score.
    by_size = {}
    for state in states:
        for index, option in enumerate(observations):
            if state.nbytes + option.nbytes > capacity:
                continue
            updated = state.advance(index, option, maximum)
            current = by_size.get(updated.nbytes)
            if current is None or (updated.score, updated.choices) < (current.score, current.choices):
                by_size[updated.nbytes] = updated
    result = []
    for size in sorted(by_size):
        state = by_size[size]
        if not result or state.score < result[-1].score:
            result.append(state)
            if len(result) > limits.states:
                raise InvalidIR("mixed precision frontier exceeds state budget")
    if not result:
        raise InvalidIR("no combination respects the checkpoint payload limit")
    return tuple(result)


def sweep(source: WeightStore, jobs: tuple[Sweep, ...] | list[Sweep], *, search: Search = Search(),
          budget: Budget = Budget(), limits: Limits = Limits()) -> Frontier:
    """Evaluate every candidate with bounded I/O, discarding its full byte payload after hashing."""
    if type(limits) is not Limits or type(search) is not Search or type(budget) is not Budget:
        raise InvalidIR("invalid sweep options")
    if (type(jobs) not in (tuple, list) or not 0 < len(jobs) <= limits.tensors
            or not all(type(job) is Sweep for job in jobs)):
        raise InvalidIR(f"expected 1–{limits.tensors} sweep descriptions")
    if len({job.name for job in jobs}) != len(jobs):
        raise InvalidIR("duplicate weight in precision sweep")
    ordered = tuple(sorted(jobs, key=lambda j: j.name))
    trials, total = _prepare(source, ordered, search, budget)
    states = (State(0, Fraction(), ()),)
    transitions = 0
    widths = []
    observed = []
    for job, options in zip(ordered, trials, strict=True):
        transitions += len(states)*len(options)
        if transitions > limits.transitions:
            raise InvalidIR("mixed precision frontier exceeds transition budget")
        group = _measure(source, job, options, budget)
        observed.append(group)
        states = _advance(states, group, search.metric == "max_abs", budget.max_bytes, limits)
        widths.append(len(states))
    return Frontier(tuple(observed), search, states, transitions, tuple(widths), total)
