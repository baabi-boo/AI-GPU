# SPDX-License-Identifier: Apache-2.0
"""Library-free bounds for owner selection during training and validation."""

from __future__ import annotations

from dataclasses import dataclass

from .settings import Scoring


@dataclass(frozen=True, slots=True)
class Interval:
    """Inclusive nonnegative counts over possible exclusion lists and tile heights."""

    low: int
    high: int

    def __post_init__(self):
        if self.low < 0 or self.high < self.low:
            raise ValueError("invalid owner workload interval")

    def contains(self, value):
        return self.low <= value <= self.high

    def scale(self, count):
        return Interval(count * self.low, count * self.high)


@dataclass(frozen=True, slots=True)
class Demand:
    """One owner's scan schedule. A validation schedule describes one observation."""

    samples: int
    queries: int
    rows: int
    padding: int
    width: int
    capacity: int
    active: int
    exclusions: Interval
    pushes: Interval
    launches: Interval
    issued_threads: Interval
    host_peak: Interval
    device_peak: Interval
    upload_bytes: Interval
    download_bytes: int
    maximum_tile: int

    @property
    def pairs(self):
        return self.queries * self.capacity

    @property
    def positions(self):
        return self.queries * self.rows

    @property
    def possible_filters(self):
        """Padding always occurs locally. Nonpadding exclusions can hit any rank."""
        local = self.queries * self.padding
        return Interval(local, min(self.positions, local + self.exclusions.high))

    def upload(self, exclusions):
        """All global exclusions are delivered once to each active native owner."""
        if not self.launches.high:
            return 0
        return self.upload_bytes.low + 4 * (exclusions - self.exclusions.low)

    def admit(self, policy):
        # Reject only a necessary failure. Exact admission runs on
        # each actual list and in the presence of other live arrays.
        if self.host_peak.low > policy.limits.host_bytes:
            raise ValueError("host scoring arrays exceed the owner limit")
        if self.device_peak.low > policy.limits.device_bytes:
            raise ValueError("device scoring arrays exceed the owner limit")


@dataclass(frozen=True, slots=True)
class Schedule:
    """Native work attached to a placement, independent of any kernel installation."""

    policy: Scoring
    validation: tuple[Demand, ...]
    training: tuple[Demand, ...]

    def stages(self):
        yield "before", self.validation
        if self.training:
            yield "train", self.training
            yield "after", self.validation


def _allocations(queries, exclusions, capacity, width, tile, simx):
    """Reconstruct the v1 owner buffer sizes from dimensions alone."""
    query_bytes = 4 * width * queries
    ids = 4 * exclusions
    cursors = 40 * queries
    replies = 16 * capacity * queries
    base = query_bytes + ids + cursors + replies
    host = base + 8 * queries
    seen = 4 * capacity
    if not simx:
        return host + seen, 0
    table = 4 * width * tile
    transfer = max(seen, table, query_bytes, ids, cursors, replies)
    return host + transfer, base + table


def _limits(study, training):
    context = study.objective.context
    # Histories are nonempty. Canonicalization folds a repeated
    # target into the seen set when mining training negatives.
    least = int(training or context.exclude_seen)
    most = int(training) + (context.width if context.exclude_seen else 0)
    eligible = study.model.rows - int(study.model.padding is not None)
    return Interval(least, min(most, eligible))


def _budget(study, policy, rows, capacity, largest, training):
    """Bounds monotone in the longest nonempty batch, including table staging."""
    width = study.model.width
    full = min(study.block_rows, rows)
    if largest * rows * width > policy.limits.products:
        raise ValueError("owner scan exceeds the selected product limit")
    simx = policy.backend == "simx"
    exclusions = _limits(study, training).scale(largest)
    least = 1 if policy.fit else full
    minimum = _allocations(largest, exclusions.low, capacity, width, least, simx)
    maximum = _allocations(largest, exclusions.high, capacity, width, full, simx)
    return Interval(minimum[0], maximum[0]), Interval(minimum[1], maximum[1])


def _demand(study, policy, rows, padding, depth, batches, training):
    samples = sum(count for count, _ in batches)
    queries = sum(count * width for count, width in batches)
    largest = max(width for count, width in batches if count)
    capacity = min(rows - padding, depth)
    exclusions = _limits(study, training).scale(queries)
    width = study.model.width
    zero = Interval(0, 0)
    if not capacity:
        return Demand(samples, queries, rows, padding, width, 0, 0, exclusions,
                      zero, zero, zero, zero, zero, zero, 0, 0)
    host, device = _budget(study, policy, rows, capacity, largest, training)
    height = min(rows, study.block_rows)
    fewest = (rows + height - 1) // height
    pushes = Interval(fewest, rows if policy.fit else fewest)
    launches = threads = upload = zero
    download = 0
    if policy.backend == "simx":
        n = policy.block_threads
        # A launch uses a whole number of blocks for each batch,
        # including a separate short tail at each epoch boundary.
        issued = sum(count * n * ((length + n - 1) // n) for count, length in batches)
        launches = pushes.scale(samples)
        threads = pushes.scale(issued)
        base = (4 * width + 40) * queries + samples * rows * width * 4
        upload = Interval(base + 4 * exclusions.low, base + 4 * exclusions.high)
        download = queries * (40 + 16 * capacity)
    demand = Demand(samples, queries, rows, padding, width, capacity, samples, exclusions,
                    pushes.scale(samples), launches, threads, host, device, upload, download, height)
    demand.admit(policy)
    return demand


def batch_counts(schedule, first, after):
    """Count full-sized windows and epoch tails without walking every update."""
    tails = after // schedule.batches - first // schedule.batches
    tail = schedule.examples - (schedule.batches - 1) * schedule.batch_size
    return ((after - first - tails, schedule.batch_size), (tails, tail))


def _series(study, trainer, first, after):
    full, tail = divmod(trainer.sessions.validation, study.capacity)
    validation = ((full, study.capacity), (int(tail != 0), tail))
    yield study.cutoffs[-1], validation, False
    if after > first:
        yield trainer.negatives, batch_counts(trainer.schedule, first, after), True


def check_capacity(study, trainer, phase, rows):
    """Check a prospective placement without assuming where padding will land.

    Rankplan needs a bound depending only on row count. Charge all
    rows to allow the solver to place this interval at any offset.
    """
    if phase.scoring is None:
        return
    items = _series(study, trainer, phase.first_update, phase.next_update)
    for depth, counts, training in items:
        _demand(study, phase.scoring.policy, rows, 0, depth, counts, training)


def schedule(study, trainer, ordinal, first, after, owners):
    policy = study.phases[ordinal].scoring
    if policy is None:
        return None
    validation = training = ()
    for depth, counts, update in _series(study, trainer, first, after):
        demands = []
        for owner in owners:
            pad = study.model.padding
            padding = int(pad is not None and owner.start <= pad < owner.stop)
            try:
                estimate = _demand(study, policy, owner.stop - owner.start, padding,
                                   depth, counts, update)
            except ValueError as error:
                operation = "training" if update else "validation"
                raise ValueError(f"{operation} rank {len(demands)}: {error}") from error
            demands.append(estimate)
        if update:
            training = tuple(demands)
        else:
            validation = tuple(demands)
    return Schedule(policy, validation, training)
