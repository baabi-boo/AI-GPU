# SPDX-License-Identifier: Apache-2.0
"""Validate both placements and storage needs before opening an experiment directory."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .. import checkpoint as cp
from .. import rankbench, ranker, rankplan
from .._util import instance, integer
from ..managed import Budget, Placement
from ..rankbench.input import decode, encode
from ..sparse.layout import LIMIT
from .protocol import Envelope, Origin, Protocol, Publication

FORMAT = "aigpu.rankcheck.plan.v1"


def _publications(study, corpus, program, source):
    items = []
    if source is not None:
        trainer = study.trainer(corpus)
        if source.entry.kind != "sparse" or source.entry.label != trainer.label(source.updates):
            raise cp.Conflict("restart label does not match the experiment and update cursor")
        items.append(Publication.existing(source))
    for stage in program.phases:
        if not stage.updates:
            continue
        trainer = study.trainer(corpus, stage.ordinal)
        schema = cp.Schema.optimizer(trainer.optimizer)
        metadata = schema.manifest_bytes(study.encoding)
        logical = sum(item.optimizer_bytes for item in stage.owners)
        cap = metadata + sum(item.uncompressed_part_bytes for item in stage.owners)
        number = items[-1].number + 1 if items else 1
        generation = items[-1].generation + 1 if items else 1
        integer(generation, "final checkpoint generation", LIMIT)
        items.append(Publication(number, generation, stage.next_update,
                                 trainer.label(stage.next_update), schema.size,
                                 logical, metadata, cap))
    return tuple(items)


def _partitions(protocol, storage):
    if protocol.partitions is None:
        return storage
    return Placement.partition(storage.schema, protocol.partitions)


def _working_set(storage, protocol):
    # Restore scratch depends on actual intersections at each boundary.
    # Check the necessary output pair and each tensor before launch.
    budget = Budget(arrays=protocol.arrays)
    layout = _partitions(protocol, storage)
    for index in range(layout.size):
        local = layout.local(index)
        budget.admit(2 * local.logical_bytes)
        for spec in local.layouts.values():
            budget.tensor.admit(spec)


def _envelope(advice, corpus, source, protocol):
    if any(not entry.before.fits for entry in advice.phases):
        raise ValueError("baseline placement exceeds a worker capacity")
    phases = advice.baseline.phases
    slots = tuple(protocol.schedule(len(phases)))
    count = len(slots)
    processes = count * sum(item.workers for item in phases)
    updates = count * advice.baseline.updates
    original = _publications(advice.baseline, corpus, advice.original, source)
    proposed = _publications(advice.proposed, corpus, advice.prediction, source)
    result = Envelope(processes, updates, count * len(phases), slots, original, proposed)
    result.admit(protocol)
    for phase in advice.prediction.phases:
        if phase.updates:
            trainer = advice.proposed.trainer(corpus, phase.ordinal)
            _working_set(trainer.optimizer.layout.storage, protocol)
    return result


@dataclass(frozen=True, slots=True, init=False)
class Plan:
    """A fully specified baseline, candidate, corpus and launch sequence."""

    advice: rankplan.Advice
    corpus: ranker.Sessions = field(repr=False)
    origin: Origin | None
    protocol: Protocol
    envelope: Envelope

    def __init__(self, study, corpus, *, policy=rankplan.Policy(), origin=None,
                 protocol=Protocol()):
        instance(protocol, Protocol, "protocol")
        first = 0 if origin is None else instance(origin, Origin, "origin").updates
        advice = rankplan.plan(study, corpus, policy=policy, updates=first)
        rankbench.serialize(study)
        envelope = _envelope(advice, corpus, origin, protocol)
        object.__setattr__(self, "advice", advice)
        object.__setattr__(self, "corpus", corpus)
        object.__setattr__(self, "origin", origin)
        object.__setattr__(self, "protocol", protocol)
        object.__setattr__(self, "envelope", envelope)
        if len(self.json()) > protocol.report_bytes:
            raise ValueError("expanded plan exceeds the report size limit")

    def as_dict(self):
        return {
            "format": FORMAT, "advice": self.advice.as_dict(),
            "origin": self.origin.as_dict() if self.origin is not None else None,
            "protocol": asdict(self.protocol), "envelope": self.envelope.as_dict(),
        }

    def json(self):
        return encode(self.as_dict())

    def check(self, start):
        """Ensure a launch uses exactly the requested source and optimizer schema."""
        current = Origin.capture(start) if start is not None else None
        if current != self.origin:
            raise cp.Conflict("requested restart differs from the planned origin")
        if current is not None:
            schema = cp.Schema.optimizer(self.advice.baseline.trainer(self.corpus).optimizer)
            stored = start.point.inspect().schema
            stored.check(schema)
            _working_set(stored.storage, self.protocol)

    def placement(self, storage):
        return _partitions(self.protocol, storage)

    def execute(self, directory, *, start=None):
        """Run every prescribed pair in a new private directory."""
        from .experiment import execute

        return execute(self, directory, start)


def plan(study, corpus, *, policy=rankplan.Policy(), start=None, protocol=Protocol()):
    """Propose and preflight an experiment without launching a process."""
    origin = Origin.capture(start) if start is not None else None
    result = Plan(study, corpus, policy=policy, origin=origin, protocol=protocol)
    result.check(start)
    return result


def reconstruct(text, sessions):
    """Recompute the pair from a recorded recipe using the supplied corpus."""
    data = decode(text)
    if data.get("format") != FORMAT:
        raise ValueError("unsupported paired experiment plan")
    advice = data["advice"]
    study = rankbench.parse(encode(advice["baseline"]))
    policy = rankplan.parse(encode(advice["policy"]))
    if not isinstance(sessions, ranker.Sessions):
        sessions = rankbench.sessions(study, sessions)
    protocol = Protocol(**data["protocol"])
    origin = None if data["origin"] is None else Origin.from_record(data["origin"])
    result = Plan(study, sessions, policy=policy, origin=origin, protocol=protocol)
    if result.json() != text:
        raise ValueError("experiment plan changed with the current corpus or settings")
    return result
