# SPDX-License-Identifier: Apache-2.0
"""Static candidate enumeration, executable deduplication and test admission."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from aigpu_cc.ir import InvalidIR
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import integer
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.build import sha256

from ..contracts import require
from .cost import Breakdown, Forecast, oracle_work
from .design import Design
from .policy import MAX_CASES, Budget


@dataclass(frozen=True, slots=True)
class Reservation:
    """Upper bounds before racing, including warmups and CPU equivalence checks."""

    builds: int
    invocations: int
    device_work: int
    arena_traffic: int
    oracle_work: int
    corpus_bytes: int
    source_bytes: int

    @classmethod
    def initial(cls, design: Design, cases: int) -> Reservation:
        return cls(0, 0, 0, 0, oracle_work(design.baseline) * cases, design.bytes_per_case * cases, 0)

    def include(self, forecast: Forecast, cases: int, design: Design) -> Reservation:
        budget = design.policy.budget
        runs = cases * budget.rounds
        preflight = 0 if forecast.index == design.space.baseline else cases
        return Reservation(
            builds=self.builds + 1,
            invocations=self.invocations + runs,
            device_work=self.device_work + runs * forecast.device_work,
            arena_traffic=self.arena_traffic + 2 * runs * forecast.arena_bytes,
            oracle_work=self.oracle_work + (runs + preflight) * forecast.oracle_work,
            corpus_bytes=self.corpus_bytes,
            source_bytes=self.source_bytes + forecast.source_bytes,
        )

    def excess(self, budget: Budget) -> tuple[str, ...]:
        return tuple(name for name, used in asdict(self).items()
                     if used > getattr(budget, "max_source_bytes" if name == "source_bytes" else name))


@dataclass(frozen=True, slots=True)
class Rejection:
    index: int
    reason: str
    details: str
    equivalent: int | None = None


@dataclass(frozen=True, slots=True)
class Selection:
    design: Design
    case_count: int
    forecasts: tuple[Forecast, ...]
    selected: tuple[int, ...]
    rejected: tuple[Rejection, ...]
    reservation: Reservation

    def __post_init__(self):
        integer(self.case_count, "case count", 1, MAX_CASES)
        universe = list(range(len(self.design.space.configs)))
        indices = list(self.selected) + [entry.index for entry in self.rejected]
        require(sorted(indices) == universe, "incomplete search decision")
        admitted = {f.index: f for f in self.forecasts}
        require(len(admitted) == len(self.forecasts) and set(admitted) <= set(universe),
                "invalid cost model inventory")
        total = Reservation.initial(self.design, self.case_count)
        keys = set()
        for index in self.selected:
            require(index in admitted, "no static prediction for a selected candidate")
            f = admitted[index]
            require(f.binary_key not in keys, "duplicate executable in selection")
            keys.add(f.binary_key)
            total = total.include(f, self.case_count, self.design)
        require(self.reservation == total, "inconsistent static reservations")
        if self.selected:
            require(not total.excess(self.design.policy.budget), "oversubscribed measurement budget")

    @property
    def ready(self) -> bool:
        required = self.design.policy.race.include_baseline
        return bool(self.selected) and (not required or self.design.space.baseline in self.selected)

    def check(self):
        """Refuse to benchmark an empty or incomplete comparison."""
        if not self.ready:
            if self.selected:
                index = self.design.space.baseline
                failure = next(r for r in self.rejected if r.index == index)
                raise CapacityError(f"required baseline {index} unavailable: {failure.details}")
            reasons = sorted({r.details for r in self.rejected})
            raise CapacityError("no configurations admitted: " + ", ".join(reasons[:4]))

    def forecast(self, index: int) -> Forecast:
        integer(index, "configuration index", 0, len(self.design.space.configs) - 1)
        for f in self.forecasts:
            if f.index == index:
                return f
        entry = next(r for r in self.rejected if r.index == index)
        raise InvalidIR(f"configuration {index} has no legal plan: {entry.details}")

    def describe(self) -> dict:
        return {
            "format": "aigpu.jit.selection.v1",
            "design": self.design.describe(),
            "design_sha256": self.design.digest(),
            "case_count": self.case_count,
            "forecasts": [f.describe() for f in self.forecasts],
            "selected": self.selected,
            "rejected": [asdict(r) for r in self.rejected],
            "reservation": asdict(self.reservation),
            "ready": self.ready,
        }

    def digest(self) -> str:
        return sha256(encode_json(self.describe()))


def _violations(item: Forecast, budget: Budget) -> tuple[str, ...]:
    limits = (("max_arena", item.arena_bytes), ("max_local", item.max_local), ("max_stages", item.stages))
    return tuple(name for name, used in limits if used > getattr(budget, name))


def _score(item: Forecast):
    return item.score, item.arena_bytes, item.max_local, item.source_bytes, item.index


def _pick(design: Design, pool: list[Forecast], selected: list[int]) -> Forecast:
    race = design.policy.race
    baseline = design.space.baseline
    if not selected and race.include_baseline:
        for candidate in pool:
            if candidate.index == baseline:
                return candidate
    if not race.diversify:
        return min(pool, key=_score)
    # Pay attention to a second backend before spending a limited build
    # budget on several warps-per-CTA choices of the same matrix schedule.
    # A distinct grid still competes on score within its category.
    def family(index):
        config = design.space.configs[index]
        return config.backend

    def dispatch(index):
        config = design.space.configs[index]
        return family(index), config.num_warps

    backends = {family(index) for index in selected}
    groups = {dispatch(index) for index in selected}

    def preference(item):
        return family(item.index) in backends, dispatch(item.index) in groups, _score(item)

    return min(pool, key=preference)


def select(design: Design, *, cases: int = 1) -> Selection:
    """Explore one program at a time and retain only scalar forecasts."""
    require(type(design) is Design, "expected a JIT tuning design")
    integer(cases, "case count", 1, MAX_CASES)
    budget = design.policy.budget
    forecasts = []
    pool = []
    rejected = []
    for index in range(len(design.space.configs)):
        try:
            item = Breakdown.compute(design, index).summary
        except InvalidIR as exc:
            rejected.append(Rejection(index, "illegal", str(exc)[:2048]))
            continue
        forecasts.append(item)
        problems = _violations(item, budget)
        if problems:
            rejected.append(Rejection(index, "resource", ", ".join(problems)))
        else:
            pool.append(item)
    selected = []
    binaries = {}
    reserved = Reservation.initial(design, cases)
    while pool:
        item = _pick(design, pool, selected)
        pool.remove(item)
        previous = binaries.get(item.binary_key)
        if previous is not None:
            rejected.append(Rejection(item.index, "equivalent", "same code, commands and data", previous))
            continue
        total = reserved.include(item, cases, design)
        over = total.excess(budget)
        if over:
            rejected.append(Rejection(item.index, "budget", ", ".join(over)))
            continue
        selected.append(item.index)
        binaries[item.binary_key] = item.index
        reserved = total
    rejected.sort(key=lambda entry: entry.index)
    return Selection(design, cases, tuple(forecasts), tuple(selected), tuple(rejected), reserved)
