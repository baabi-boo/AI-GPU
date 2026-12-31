# SPDX-License-Identifier: Apache-2.0
"""Partition CTA warps into matrix consumers and optional panel producers."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import LANES, Role
from ..tile.block import WARPS, ceil_div


@dataclass(frozen=True, slots=True)
class Group:
    """Contiguous half-open range of whole CTA warps."""

    first: int
    count: int

    def __post_init__(self):
        integer(self.first, "first CTA warp", 0, WARPS - 1)
        integer(self.count, "cooperating warps", 1, WARPS - self.first)

    @property
    def end(self) -> int:
        return self.first + self.count

    @property
    def warps(self) -> range:
        return range(self.first, self.end)

    @property
    def threads(self) -> range:
        return range(self.first * LANES, self.end * LANES)

    @property
    def thread_count(self) -> int:
        return self.count * LANES

    def ordinal(self, iteration: int, worker: int) -> int:
        """CTA worker to packed copy ordinal within its assigned panel."""
        integer(worker, "copy worker", self.threads.start, self.threads.stop - 1)
        integer(iteration, "copy iteration", 0, (1 << 31) - 1)
        return iteration * self.thread_count + worker - self.threads.start

    def owner(self, ordinal: int) -> tuple[int, int]:
        integer(ordinal, "copy ordinal", 0, (1 << 31) - 1)
        iteration, local = divmod(ordinal, self.thread_count)
        return iteration, self.threads.start + local

    def assignments(self, worker: int, words: int) -> range:
        integer(words, "packed words", 1, (1 << 31) - 1)
        return range(self.ordinal(0, worker), words, self.thread_count)

    def describe(self) -> dict:
        return {
            "first_warp": self.first,
            "warps": self.count,
            "first_thread": self.threads.start,
            "threads": self.thread_count,
        }


@dataclass(frozen=True, slots=True)
class Demand:
    """Per-step pack work before masking. One global word or a vector of narrow reads."""

    role: Role
    words: int
    fetches: int

    def __post_init__(self):
        if type(self.role) is not Role or self.role is Role.C:
            raise InvalidIR("expected a matrix input for a pack assignment")
        if integer(self.words, "cooperative copy words", LANES, 4096) % LANES:
            raise InvalidIR("packed input does not cover a whole warp of copy workers")
        if integer(self.fetches, "reads per word", 1, 4) == 3:
            raise InvalidIR("invalid WMMA copy width")

    def rounds(self, team: Group) -> int:
        return ceil_div(self.words, team.thread_count)

    def load(self, team: Group) -> int:
        return self.rounds(team) * (self.fetches + 1)


@dataclass(frozen=True, slots=True)
class Job:
    demand: Demand
    writers: Group

    @property
    def role(self) -> Role:
        return self.demand.role

    @property
    def rounds(self) -> int:
        return self.demand.rounds(self.writers)

    def active_words(self, warp: int) -> int:
        if warp not in self.writers.warps:
            return 0
        worker = warp * LANES
        return len(self.writers.assignments(worker, self.demand.words)) * LANES

    def verify(self):
        visited = set()
        for worker in self.writers.threads:
            for iteration, ordinal in enumerate(self.writers.assignments(worker, self.demand.words)):
                if ordinal in visited or self.writers.owner(ordinal) != (iteration, worker):
                    raise InvalidIR("cooperative copies do not have unique writers")
                visited.add(ordinal)
        if len(visited) != self.demand.words:
            raise InvalidIR("cooperative copy partition does not span the packed operand")

    def describe(self) -> dict:
        return {
            **asdict(self.demand),
            "writers": self.writers.describe(),
            "rounds": self.rounds,
            "masked_threads": self.rounds * self.writers.thread_count - self.demand.words,
        }


@dataclass(frozen=True, slots=True)
class Warp:
    index: int
    consumer: bool
    packs_a: int
    packs_b: int

    @property
    def packed_words(self) -> int:
        return self.packs_a + self.packs_b


@dataclass(frozen=True, slots=True)
class Partition:
    """Every specialized producer is outside the consumer group. All warps still fence."""

    participants: Group
    consumers: Group
    copies: tuple[Job, ...]

    def __post_init__(self):
        if type(self.participants) is not Group or type(self.consumers) is not Group:
            raise InvalidIR("expected whole CTA participants and consumers")
        if self.participants.first or self.consumers.first or self.consumers.end > self.participants.end:
            raise InvalidIR("matrix consumers must be a prefix of the CTA")
        if (type(self.copies) is not tuple or any(type(job) is not Job for job in self.copies)
                or len({job.role for job in self.copies}) != len(self.copies)):
            raise InvalidIR("expected at most one copy team per staged operand")
        if self.specialized and not self.copies:
            raise InvalidIR("dedicated producer warps require a staged matrix input")
        for job in self.copies:
            if job.writers.end > self.participants.end:
                raise InvalidIR("matrix copy group extends outside the CTA")
            if self.specialized and job.writers.first < self.consumers.end:
                raise InvalidIR("producer and matrix consumer warps overlap")
            if not self.specialized and job.writers != self.participants:
                raise InvalidIR("cooperative mode must engage all CTA warps in packing")

    @property
    def specialized(self) -> bool:
        return self.consumers != self.participants

    def job(self, role: Role) -> Job:
        for job in self.copies:
            if job.role is role:
                return job
        raise InvalidIR("this matrix operand does not participate in cooperative copies")

    def _words(self, role: Role, warp: int) -> int:
        return sum(job.active_words(warp) for job in self.copies if job.role is role)

    def warp(self, index: int) -> Warp:
        integer(index, "CTA warp index", 0, self.participants.end - 1)
        return Warp(index, index in self.consumers.warps,
                    self._words(Role.A, index), self._words(Role.B, index))

    def verify(self):
        for job in self.copies:
            job.verify()
        for i in self.participants.warps:
            warp = self.warp(i)
            if not warp.consumer and not warp.packed_words:
                raise InvalidIR("an allocated WMMA producer has no work")

    @property
    def critical_copy(self) -> int:
        return max(sum(
            job.active_words(i) // LANES * (job.demand.fetches + 1)
            for job in self.copies
        ) for i in self.participants.warps)

    def describe(self) -> dict:
        return {
            "specialized": self.specialized,
            "consumers": self.consumers.describe(),
            "copies": [job.describe() for job in self.copies],
            "per_step": [asdict(self.warp(i)) for i in self.participants.warps],
            "longest_copy_groups": self.critical_copy,
        }


def _choices(consumers: int, producers: int, jobs: tuple[Demand, ...]) -> Iterator[Partition]:
    all_warps = Group(0, consumers + producers)
    matrix = Group(0, consumers)
    if not producers:
        yield Partition(all_warps, matrix, tuple(Job(job, all_warps) for job in jobs))
        return
    team = Group(consumers, producers)
    yield Partition(all_warps, matrix, tuple(Job(job, team) for job in jobs))
    if len(jobs) == 2:
        for count in range(1, producers):
            left = Group(consumers, count)
            right = Group(left.end, producers - count)
            yield Partition(all_warps, matrix, (Job(jobs[0], left), Job(jobs[1], right)))


def partitions(consumers: int, producers: int, jobs: tuple[Demand, ...]) -> tuple[Partition, ...]:
    """Enumerate cooperative and split teams, excluding idle dedicated producer warps."""
    integer(consumers, "matrix consumers", 1, WARPS)
    integer(producers, "dedicated WMMA producers", 0, WARPS - consumers)
    if type(jobs) is not tuple or any(type(d) is not Demand for d in jobs):
        raise InvalidIR("expected staged matrix operand demands")

    # A metadata-only panel can be shorter than the producer team.
    # A split with idle producers is an invalid assignment even if
    # its longest busy warp is as fast as a fully occupied split.
    def occupied(choice):
        return all(choice.warp(i).packed_words for i in range(consumers, consumers + producers))

    choices = tuple(p for p in _choices(consumers, producers, jobs) if occupied(p))
    if not choices:
        raise InvalidIR("no WMMA producer assignment gives every warp work")
    return choices


def partition(consumers: int, producers: int, jobs: tuple[Demand, ...]) -> Partition:
    """Compare joint copies to distinct producer teams under a static load-group estimate."""
    def priority(candidate: Partition) -> tuple:
        # Prefer distinct producers at equal maximum work to keep the
        # per-warp copy loops short and each warp's accesses contiguous.
        lengths = tuple(job.writers.count for job in candidate.copies)
        return candidate.critical_copy, sum(lengths), lengths

    return min(partitions(consumers, producers, jobs), key=priority)
