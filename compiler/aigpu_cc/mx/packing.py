# SPDX-License-Identifier: Apache-2.0
"""Schedule scale and data copy teams against their actual access classes.

A scale word may gather four bytes. A value word additionally checks its
scale once and fetches either a single aligned word or four separate bytes.
These paths have different issue counts even when they produce the same
number of LMEM words. Count masked instructions as full issue groups and
distinguish consecutive scale writes from bank-swizzled data writes.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from ..ir import InvalidIR
from ..rv64x.matrix import LANES, Role
from ..simt.workers import Partition, partitions
from ..tile.banks import Banks

if TYPE_CHECKING:
    from .storage import Panel


@dataclass(frozen=True, slots=True)
class CopyGroup:
    """One warp-wide local write and the instructions required to populate it."""

    role: Role
    first: int
    metadata: bool
    source_reads: int
    validations: int
    grants: int

    @property
    def requests(self):
        return self.source_reads + self.validations + self.grants

    @classmethod
    def collect(cls, panel: Panel):
        """Group consecutive assignment ordinals before distributing them to warps."""
        banks = Banks()
        groups = []
        for first in range(0, panel.copies, LANES):
            if first < panel.metadata_words:
                offsets = ((first+i)*4 for i in range(LANES))
                passes = banks.passes(offsets, reading=False)
                groups.append(cls(panel.role, first, True, 4, 0, passes))
            else:
                offsets = (panel.data_slot(*panel.coordinates(first+i))*4 for i in range(LANES))
                passes = banks.passes(offsets, reading=False)
                width = 1 if panel.source.whole_words else 4
                groups.append(cls(panel.role, first, False, width, 1, passes))
        return tuple(groups)


@dataclass(frozen=True, slots=True)
class PackWork:
    warp: int
    scale_groups: int
    aligned_groups: int
    gathered_groups: int
    bank_grants: int

    @property
    def reads(self):
        return 4*self.scale_groups + self.aligned_groups + 4*self.gathered_groups

    @property
    def validations(self):
        return self.aligned_groups + self.gathered_groups

    @property
    def requests(self):
        return self.reads + self.validations + self.bank_grants

    @property
    def writes(self):
        return self.scale_groups + self.aligned_groups + self.gathered_groups

    @classmethod
    def count(cls, warp: int, groups: list[CopyGroup]):
        metadata = sum(g.metadata for g in groups)
        aligned = sum(not g.metadata and g.source_reads == 1 for g in groups)
        gathered = len(groups)-metadata-aligned
        item = cls(warp, metadata, aligned, gathered, sum(g.grants for g in groups))
        if item.requests != sum(group.requests for group in groups):
            raise InvalidIR("MX pack issue estimate does not reconcile with its source groups")
        return item

    def describe(self):
        return {
            **asdict(self),
            "source_reads": self.reads,
            "validation_reads": self.validations,
            "local_writes": self.writes,
            "requests_with_grants": self.requests,
        }


@dataclass(frozen=True, slots=True)
class Candidate:
    """A valid team assignment and per-iteration producer issue counts."""

    partition: Partition
    per_warp: tuple[PackWork, ...]

    @property
    def critical(self):
        return max(worker.requests for worker in self.per_warp)

    @property
    def demand(self):
        return sum(worker.requests for worker in self.per_warp)

    @property
    def dedicated(self):
        return self.partition.participants.count - self.partition.consumers.count

    @property
    def idle(self):
        """Unused warp issue slots at the end of the longest logical packing loop."""
        teams = self.dedicated or self.partition.participants.count
        return teams*self.critical - self.demand

    @property
    def lengths(self):
        return tuple(job.writers.count for job in self.partition.copies)

    @property
    def rank(self):
        # Prefer disjoint specialists when the worst-case issue count ties.
        # With the same worst case, favor a more uniform remaining burden.
        squared = sum(item.requests**2 for item in self.per_warp)
        return self.critical, sum(self.lengths), squared, self.lengths

    @classmethod
    def create(cls, workers: Partition, groups: tuple[CopyGroup, ...]):
        assignment = [[] for _ in workers.participants.warps]
        for group in groups:
            writers = workers.job(group.role).writers
            _, first = writers.owner(group.first)
            if first % LANES:
                raise InvalidIR("MX pack issue group is split across CTA warps")
            assignment[first//LANES].append(group)
        per_warp = tuple(PackWork.count(i, jobs) for i, jobs in enumerate(assignment))
        return cls(workers, per_warp)

    def describe(self):
        return {
            "left": self.partition.job(Role.A).writers.describe(),
            "right": self.partition.job(Role.B).writers.describe(),
            "per_warp_issues": [item.requests for item in self.per_warp],
            "critical": self.critical,
            "total": self.demand,
            "idle_slots": self.idle,
        }


@dataclass(frozen=True, slots=True)
class Assignment:
    selected: Candidate
    trials: tuple[Candidate, ...]

    @classmethod
    def search(cls, left: Panel, right: Panel):
        if left.role is not Role.A or right.role is not Role.B or right.grid != left.grid:
            raise InvalidIR("expected MX panel pair with a common CTA grid")
        grid = left.grid
        teams = partitions(grid.rectangle.warps, grid.producers, (left.demand, right.demand))
        groups = CopyGroup.collect(left) + CopyGroup.collect(right)
        choices = tuple(Candidate.create(team, groups) for team in teams)
        best = min(choices, key=lambda item: item.rank)
        return cls(best, choices)

    def verify(self, left: Panel, right: Panel):
        if self != Assignment.search(left, right):
            raise InvalidIR("stale MX packing schedule")
        choice = self.selected
        workers = choice.partition
        workers.verify()
        for panel in (left, right):
            if workers.job(panel.role).demand != panel.demand:
                raise InvalidIR("MX pack demand does not match its panel")
        for item in choice.per_warp:
            if item.writes*LANES != workers.warp(item.warp).packed_words:
                raise InvalidIR("MX local pack estimate disagrees with assignment")
        if choice.idle < 0 or choice.critical <= 0:
            raise InvalidIR("invalid MX pack issue count")
        if any(trial.demand != choice.demand for trial in self.trials):
            raise InvalidIR("changing MX producer teams changed total issued work")

    def describe(self):
        chosen = self.selected
        workers = chosen.partition
        return {
            "specialized": workers.specialized,
            "consumers": workers.consumers.describe(),
            "selected": chosen.describe(),
            "per_step": [worker.describe() for worker in chosen.per_warp],
            "candidates": [trial.describe() for trial in self.trials],
        }
