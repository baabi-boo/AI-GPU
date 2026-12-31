# SPDX-License-Identifier: Apache-2.0
"""Permute a compact physical expert bank to reduce modeled cache-line misses."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from itertools import permutations

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..passes import CapacityError
from ..tile.locality import CacheModel, _Cache
from ..tile.operands import Addresses
from ..tile.trace import Operand, Range
from .schedule import Program
from .trace import counts, requests


@dataclass(frozen=True, slots=True)
class PlacementPolicy:
    """Budget the recorded warp stream and the repeated cache simulations separately."""

    model: CacheModel = CacheModel()
    candidates: int = 32
    requests: int = 100_000
    visits: int = 4_000_000
    residents: int = 256

    def __post_init__(self):
        if type(self.model) is not CacheModel:
            raise InvalidIR("expected a cache model for expert placement")
        integer(self.candidates, "placement candidate limit", 1, 2048)
        integer(self.requests, "recorded warp request limit", 1, 1 << 20)
        integer(self.visits, "placement address evaluation limit", 1, 1 << 31)
        integer(self.residents, "physical expert limit", 1, 4096)

    def check(self, program: Program, samples: int):
        if type(program) is not Program or not program.problem.mapped:
            raise InvalidIR("placement search requires a mapped expert program")
        integer(samples, "placement sample count", 1, 128)
        if program.problem.resident > self.residents:
            raise CapacityError("expert slot count exceeds placement limit")
        required = counts(program).total*samples
        if required > self.requests:
            raise CapacityError(f"placement trace needs {required} requests, limit is {self.requests}")


@dataclass(frozen=True, slots=True)
class Relocation:
    """A single warp reference. All active lanes use the same expert."""

    operand: Operand
    old_slot: int
    stride: int
    addresses: tuple[int, ...]

    @classmethod
    def capture(cls, request, tables):
        addresses = tuple(dict.fromkeys(x for x in request.addresses if x is not None))
        if not addresses:
            raise InvalidIR("unexpected all-masked expert trace")
        if request.operand not in tables:
            return cls(request.operand, 0, 0, addresses)
        base, stride, resident = tables[request.operand]
        slot = (addresses[0]-base)//stride
        if not 0 <= slot < resident or any((addr-base)//stride != slot for addr in addresses):
            raise InvalidIR("expert warp reference crosses resident rows")
        return cls(request.operand, slot, stride, addresses)

    def lines(self, translation, line_bytes):
        shift = self.stride*(translation[self.old_slot]-self.old_slot)
        return dict.fromkeys((addr+shift)//line_bytes for addr in self.addresses)


@dataclass(frozen=True, slots=True)
class Locality:
    read_misses: int
    table_misses: int
    line_requests: int
    insertions: int
    evictions: int
    busiest_set: int

    @classmethod
    def from_report(cls, report):
        tables = (Operand.GATE, Operand.UP, Operand.DOWN)
        misses = sum(g.misses for g in report.globals if g.operand in tables)
        cache = report.cache
        return cls(report.read_misses, misses, report.line_requests, cache.allocations,
                   cache.evictions, cache.peak_set_accesses)


@dataclass(frozen=True, slots=True)
class Trial:
    """Slots give the old row number at each new position."""

    slots: tuple[int, ...]
    cases: tuple[Locality, ...]

    @property
    def misses(self):
        return sum(case.read_misses for case in self.cases)

    @property
    def priority(self):
        return (
            self.misses, max(case.read_misses for case in self.cases),
            sum(case.line_requests for case in self.cases),
            sum(case.evictions for case in self.cases),
            max(case.busiest_set for case in self.cases),
            self.slots,
        )

    def describe(self):
        return {**asdict(self), "read_misses": self.misses}


@dataclass(frozen=True, slots=True)
class Placement:
    policy: PlacementPolicy
    bases: Addresses
    requests: int
    visits: int
    trials: tuple[Trial, ...]
    exhaustive: bool

    @property
    def original(self):
        return self.trials[0]

    @property
    def best(self):
        return min(self.trials, key=lambda trial: trial.priority)

    def reorder(self, residents: tuple[int, ...]):
        if type(residents) is not tuple or len(residents) != len(self.best.slots):
            raise InvalidIR("expected one logical expert per physical slot")
        return tuple(residents[index] for index in self.best.slots)

    def describe(self):
        return {
            "model": "analytic-lru-reset-per-sample", "policy": asdict(self.policy),
            "bases": asdict(self.bases), "recorded_global_requests": self.requests,
            "address_evaluations": self.visits, "exhaustive": self.exhaustive,
            "selected_slots": self.best.slots,
            "read_misses_saved": self.original.misses-self.best.misses,
            "trials": [trial.describe() for trial in self.trials],
        }


def _tables(program, bases):
    p = program.problem
    result = {}
    for index, role in enumerate((Operand.UP, Operand.DOWN, Operand.GATE)[:2+p.gated], 1):
        result[role] = (bases.inputs[index], p.inputs[index].nbytes//p.resident, p.resident)
    return result


def _record(program, data, bases, policy):
    tables = _tables(program, bases)
    for request in requests(program, data, bases=bases, scope=Range(limit=policy.requests)):
        if not request.local:
            yield Relocation.capture(request, tables)


def _measure(record, translation, model):
    cache = _Cache(model)
    read_misses = table_misses = visits = 0
    for access in record:
        reading = access.operand is not Operand.RESULT
        for line in access.lines(translation, model.line_bytes):
            visits += 1
            hit = cache.visit(line, reading)
            if reading and not hit:
                read_misses += 1
                table_misses += bool(access.stride)
    stats = cache.summary()
    return Locality(read_misses, table_misses, visits, stats.allocations,
                    stats.evictions, stats.peak_set_accesses)


def _translation(order: tuple[int, ...]):
    remap = [0]*len(order)
    for index, previous in enumerate(order):
        remap[previous] = index
    return tuple(remap)


def _fits_exhaustive(size, capacity):
    total = 1
    for k in range(2, size+1):
        total *= k
        if total > capacity:
            return False
    return True


def _initial_orders(records, size):
    """Generate spatial placements using first-touch and traffic frequency."""
    visits = Counter()
    for stream in records:
        for item in stream:
            if item.stride:
                visits[item.old_slot] += len(item.addresses)
    for i in range(size):
        visits.setdefault(i, 0)
    order = tuple(visits)
    ranked = tuple(sorted(visits, key=lambda i: (-visits[i], i)))
    yield order
    yield ranked
    yield ranked[::2]+ranked[1::2][::-1]
    yield order[::-1]
    yield tuple(reversed(range(size)))


def _evaluate(records, policy, size, capacity):
    identity = tuple(range(size))
    exhaustive = _fits_exhaustive(size, capacity)
    trials = {}

    def visit(slots):
        if slots in trials or len(trials) >= capacity:
            return
        translation = _translation(slots)
        cases = tuple(_measure(record, translation, policy.model) for record in records)
        trials[slots] = Trial(slots, cases)

    if exhaustive:
        for slots in permutations(identity):
            visit(slots)
    else:
        visit(identity)
        for slots in _initial_orders(records, size):
            visit(slots)
        # Improve the best mapping by a series of deterministic two-row
        # swaps. Stop immediately at the evaluation budget or local optimum.
        while len(trials) < capacity:
            best = min(trials.values(), key=lambda t: t.priority)
            for first in range(size):
                for second in range(first+1, size):
                    order = list(best.slots)
                    order[first], order[second] = order[second], order[first]
                    visit(tuple(order))
                    if len(trials) >= capacity:
                        break
                if len(trials) >= capacity:
                    break
            if min(trials.values(), key=lambda t: t.priority) == best:
                break
    return tuple(trials.values()), exhaustive


def place(program: Program, samples: tuple[tuple[Tensor, ...], ...], *,
          bases: Addresses | None = None, policy: PlacementPolicy = PlacementPolicy()):
    """Rank bank orders without copying weight tensors for rejected candidates.

    Every trial moves complete physical rows and updates the logical slot
    lookup. Table strides and base addresses remain fixed. Calibrated
    deployment separately confirms these assumptions after relowering.
    """
    if type(samples) is not tuple or type(policy) is not PlacementPolicy:
        raise InvalidIR("expected an expert placement policy and sample tuple")
    policy.check(program, len(samples))
    if bases is None:
        bases = Addresses.dense(program)
    if type(bases) is not Addresses:
        raise InvalidIR("expected tensor base addresses")
    bases.verify(program)
    p = program.problem
    for sample in samples:
        p.validate(sample)
        if sample[p.mapping] != samples[0][p.mapping]:
            raise InvalidIR("expert map must be fixed across calibration cases")
    records = tuple(tuple(_record(program, sample, bases, policy)) for sample in samples)
    accesses = sum(len(r.addresses) for rec in records for r in rec)
    capacity = min(policy.candidates, policy.visits//accesses)
    if not capacity:
        raise CapacityError(f"placement requires at least {accesses} address evaluations")
    trials, exhaustive = _evaluate(records, policy, p.resident, capacity)
    return Placement(policy, bases, sum(map(len, records)), accesses*len(trials), trials, exhaustive)
