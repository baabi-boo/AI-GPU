# SPDX-License-Identifier: Apache-2.0
"""Resource and ownership preflight without launching workers or opening a board."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .. import evaluation
from .._util import instance, integer
from ..ranker.schedule import partition
from ..sparse.layout import LIMIT
from . import continuity
from .settings import Study


@dataclass(frozen=True, slots=True)
class Owner:
    """The source assignment and table ownership are independent."""

    start: int
    stop: int
    targets: int
    validation_start: int
    validation_stop: int
    learning_products: int
    validation_products: int
    weight_bytes: int
    optimizer_bytes: int
    state_pages_bytes: int
    peak_pages_bytes: int
    checkpoint_frames: int
    uncompressed_part_bytes: int


@dataclass(frozen=True, slots=True)
class Plan:
    """One proposed worker group, including its global data cursor at both boundaries."""

    ordinal: int
    first_update: int
    next_update: int
    consumed_before: int
    consumed_after: int
    epochs_finished: int
    validation_rounds: int
    state_observation_bytes: int
    prediction_observation_bytes: int
    owners: tuple[Owner, ...]

    @property
    def training_targets(self):
        return self.consumed_after - self.consumed_before

    @property
    def updates(self):
        return self.next_update - self.first_update

    def as_dict(self):
        return {
            **asdict(self),
            "training_targets": self.training_targets,
            "updates": self.updates,
            "peak_owner_pages_bytes": max(owner.peak_pages_bytes for owner in self.owners),
            "optimizer_bytes": sum(owner.optimizer_bytes for owner in self.owners),
            "weight_bytes": sum(owner.weight_bytes for owner in self.owners),
        }


def _batch_counts(schedule, first, after):
    """Count full-sized windows and epoch tails without walking every update."""
    tails = after // schedule.batches - first // schedule.batches
    tail = schedule.examples - (schedule.batches - 1) * schedule.batch_size
    return ((after - first - tails, schedule.batch_size), (tails, tail))


def _owner(study, trainer, first, after, rank):
    start, _ = trainer.table.interval(rank)
    storage = trainer.optimizer.storage(rank)
    return _size_owner(study, trainer, first, after, rank, start, storage)


def _size_owner(study, trainer, first, after, rank, start, storage):
    """Validate an owner or a projected storage allocation under the same fixed charges."""
    budget = study.limits.budget
    table = trainer.table
    rows = storage.rows
    stop = start + rows
    examples = trainer.sessions.validation
    begin, end = partition(examples, rank, table.size)
    targets = products = 0
    limits = study.resources.search
    for batches, length in _batch_counts(trainer.schedule, first, after):
        if not batches:
            continue
        low, high = partition(length, rank, table.size)
        targets += batches * (high - low)
        scan = length * rows * table.width
        integer(scan, "training batch products", limits.products)
        integer(length, "training batch size", limits.queries)
        products += batches * scan
    checked = examples * rows * table.width
    integer(checked, "validation products", evaluation.Resources().products)
    integer(min(study.capacity, examples) * rows * table.width,
            "validation batch products", limits.products)
    expected = storage.output_storage * (2 if after != first else 1)
    if expected > study.limits.system_bytes:
        raise ValueError(f"rank {rank} needs {expected} system page bytes")
    # These are necessary fixed charges. Dynamic routing, distinct
    # touched rows and actual owner packets are checked at runtime.
    budget.admit(continuity.SCRATCH + max(storage.weights, storage.slots))
    budget.admit(continuity.SCRATCH + (end - begin) * (16 * study.cutoffs[-1] + 8))
    if first == 0:
        budget.admit(storage.working + 16 * min(rows * table.width, 65536))
    if after != first:
        budget.admit(storage.working)
        budget.admit(storage.slots + 4 * min(study.encoding.frame, storage.slots))
        frames = study.encoding.count(storage.slots)
        upper = storage.slots + study.encoding.overhead(storage.slots)
    else:
        frames = upper = 0
    return Owner(start, stop, targets, begin, end, products, checked, storage.weights, storage.slots,
                 storage.output_storage, expected, frames, upper)


def _phase(study, trainer, index, first):
    phase = study.phases[index]
    after = first + phase.updates
    schedule = trainer.schedule
    queries = trainer.sessions.validation
    rounds = (queries + study.capacity - 1) // study.capacity
    bound = evaluation.Resources()
    integer(queries, "holdout queries", bound.queries)
    integer(queries * study.cutoffs[-1], "holdout positions", bound.positions)
    integer(rounds, "validation rounds", bound.rounds)
    integer(min(study.capacity, queries), "validation batch size", study.resources.search.queries)
    owners = tuple(_owner(study, trainer, first, after, rank) for rank in range(phase.workers))
    state = continuity.state_fields(trainer)
    answers = continuity.answer_fields(trainer, study.cutoffs[-1])
    return Plan(index, first, after, schedule.consumed(first), schedule.consumed(after),
                after // schedule.batches - first // schedule.batches, rounds,
                sum(field.packet_bytes for field in state),
                sum(field.packet_bytes for field in answers), owners)


@dataclass(frozen=True, slots=True)
class Program:
    """A static prediction of the fixed work and allocation sizes at each boundary."""

    trainer_id: str
    corpus_id: str
    events: int
    sessions: int
    training: int
    validation: int
    batches: int
    corpus_bytes: int
    permutation_bytes: int
    phases: tuple[Plan, ...]

    @property
    def first_update(self):
        return self.phases[0].first_update

    @property
    def next_update(self):
        return self.phases[-1].next_update

    def as_dict(self):
        result = {key: getattr(self, key) for key in self.__slots__ if key != "phases"}
        result.update(first_update=self.first_update, next_update=self.next_update,
                      phases=[phase.as_dict() for phase in self.phases])
        return result


def plan(study, corpus, *, updates=0):
    """Validate the schedule and compute deterministic costs for each requested topology."""
    instance(study, Study, "experiment")
    first = integer(updates, "completed updates", LIMIT - study.updates)
    if not first and not study.phases[0].updates:
        raise ValueError("the first phase of a fresh experiment must train")
    stages = []
    identity = None
    for index in range(len(study.phases)):
        trainer = study.trainer(corpus, index)
        if identity is None:
            identity = trainer.identity
        elif trainer.identity != identity:
            raise RuntimeError("training recipe changed with worker placement")
        stage = _phase(study, trainer, index, first)
        if stage.training_targets != sum(owner.targets for owner in stage.owners):
            raise RuntimeError("source intervals do not cover the requested updates")
        stages.append(stage)
        first = stage.next_update
    return Program(identity.hex(), corpus.fingerprint.hex(), corpus.events, corpus.count,
                   corpus.training, corpus.validation, trainer.schedule.batches, corpus.nbytes,
                   trainer.schedule.retained, tuple(stages))
