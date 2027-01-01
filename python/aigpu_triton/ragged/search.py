# SPDX-License-Identifier: Apache-2.0
"""Bounded measurement of one winning native schedule per dense tile geometry."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import integer
from aigpu_cc.rv64.build import sha256

from .. import tuning
from ..contracts import require
from ..tuning.policy import MAX_CASES
from .program import Call, Program


@dataclass(frozen=True, slots=True)
class Representative:
    """A tile near the median occupancy of a band of like-shaped inputs."""

    ordinal: int
    weight: int
    minimum: int
    live: int
    maximum: int


def _bands(program, indices, limit):
    ordered = sorted(indices, key=lambda i: (program.tile(i).live, i))
    count = min(len(indices), limit)
    for i in range(count):
        start = i*len(indices)//count
        stop = (i+1)*len(indices)//count
        ordinal = ordered[(start+stop-1)//2]
        yield Representative(
            ordinal, stop-start, program.tile(ordered[start]).live,
            program.tile(ordinal).live, program.tile(ordered[stop-1]).live,
        )


@dataclass(frozen=True, slots=True)
class Group:
    geometry: tuple[int, int]
    ordinals: tuple[int, ...]
    samples: tuple[Representative, ...]
    selection: tuning.Selection

    @property
    def design(self):
        return self.selection.design

    def describe(self):
        return {
            "geometry": self.geometry,
            "tiles": self.ordinals,
            "representatives": [asdict(s) for s in self.samples],
            "selection_sha256": self.selection.digest(),
            "selected": self.selection.selected,
            "rejected": [asdict(r) for r in self.selection.rejected],
            "reservation": asdict(self.selection.reservation),
        }


def _group(program, tuner, tiles, limit):
    first = program.tile(tiles[0])
    design = tuner.design(first.programs, **program.signature.arguments(first))
    sample = tuple(_bands(program, tiles, limit))
    choice = tuning.select(design, cases=len(sample))
    choice.check()
    return Group(first.geometry, tuple(tiles), sample, choice)


@dataclass(frozen=True, slots=True)
class Search:
    """One bounded calibration search per shape, followed by a checked run per tile.

    Width and ordering parameters come from the ragged operation. Restrict
    the tuner to code generation and scheduling knobs so it cannot select
    a different result length, direction or padding contract.
    """

    space: tuning.Space
    representatives: int = 2
    quota: tuning.Quota = tuning.Quota()

    def __post_init__(self):
        require(type(self.space) is tuning.Space and type(self.quota) is tuning.Quota,
                "expected a measured search space and calibration quota")
        integer(self.representatives, "representative tiles", 1, MAX_CASES)
        require(not self.space.tuned, "the ragged dispatcher owns every kernel constexpr")

    def plan(self, program: Program):
        return Calibration(program, self)


@dataclass(frozen=True, slots=True, init=False)
class Calibration:
    program: Program
    search: Search
    groups: tuple[Group, ...]
    reservation: tuning.Reservation

    def __init__(self, program: Program, search: Search):
        require(type(program) is Program and type(search) is Search, "expected a program and a ragged search")
        tuner = tuning.Autotuned(program.operation.kernel, search.space)
        buckets = {}
        for tile in program.layout.tiles:
            buckets.setdefault(tile.geometry, []).append(tile.ordinal)
        groups = []
        totals = {name: 0 for name in asdict(search.quota)}
        for tiles in buckets.values():
            group = _group(program, tuner, tiles, search.representatives)
            for name, charge in asdict(group.selection.reservation).items():
                totals[name] += charge
            search.quota.check(totals)
            groups.append(group)
        object.__setattr__(self, "program", program)
        object.__setattr__(self, "search", search)
        object.__setattr__(self, "groups", tuple(groups))
        object.__setattr__(self, "reservation", tuning.Reservation(**totals))

    def corpus(self, call: Call, group: Group):
        """Materialize only the representative inputs for one calibration study."""
        require(type(call) is Call and call.program == self.program, "different ragged workload")
        require(any(group is g for g in self.groups), "expected a calibration group from this plan")
        cases = []
        for i, sample in enumerate(group.samples):
            arguments = call.bind(sample.ordinal).arguments
            cases.append(tuning.Case.snapshot(
                group.design, arguments, name=f"band{i}", weight=sample.weight,
            ))
        return tuning.Corpus(group.design, tuple(cases))

    def describe(self):
        return {
            "format": "aigpu.ragged.calibration.v1",
            "program_sha256": self.program.digest(),
            "space_sha256": self.search.space.digest(),
            "groups": [g.describe() for g in self.groups],
            "calibration_reservation": asdict(self.reservation),
            "calibration_quota": asdict(self.search.quota),
            "application_runs": len(self.program.layout.tiles),
        }

    def digest(self):
        return sha256(encode_json(self.describe()))


@dataclass(frozen=True, slots=True)
class Decision:
    """Evidence for a measured choice. Trials do not count as application runs."""

    geometry: tuple[int, int]
    key: str
    hit: bool
    same_cases: bool
    study_sha256: str
    measured_cases_sha256: str
    winning_index: int
    selected: tuple[int, ...]
    measurements: int

    @classmethod
    def of(cls, group: Group, resolution: tuning.Resolution):
        study = resolution.study
        require(group.selection.digest() == study.selection.digest(),
                "measured schedules differ from the admitted calibration")
        return cls(group.geometry, resolution.key, resolution.hit, resolution.same_cases,
                   study.digest(), study.corpus_sha256, study.winner,
                   study.selection.selected, len(study.board.observations))
