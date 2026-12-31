# SPDX-License-Identifier: Apache-2.0
"""Resources and integral cost units for an offline ranker placement decision."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from .._util import instance, integer, sequence
from ..rankbench.input import _mapping, decode, encode, read
from ..rankbench.settings import MAX_PHASES

_MAX_POLICY = 1 << 20


@dataclass(frozen=True, slots=True)
class Weights:
    """Nonnegative prices. Every item is charged on its destination owner."""

    coordinate: int = 1
    fetch_byte: int = 4
    request_byte: int = 1
    reply_byte: int = 1
    occurrence: int = 32

    def __post_init__(self):
        for field in fields(self):
            value = integer(getattr(self, field.name), field.name, (1 << 31) - 1)
            object.__setattr__(self, field.name, value)
        if not any(asdict(self).values()):
            raise ValueError("at least one resource must have a positive cost")


@dataclass(frozen=True, slots=True)
class Worker:
    """Optional row ceiling and relative service rate of one physical rank."""

    rows: int | None = None
    rate: int = 1

    def __post_init__(self):
        if self.rows is not None:
            object.__setattr__(self, "rows", integer(self.rows, "row ceiling", (1 << 31) - 1))
        object.__setattr__(self, "rate", integer(self.rate, "relative rate", 1 << 20, 1))


@dataclass(frozen=True, slots=True)
class Limits:
    """Independent limits on scans, retained histograms and the search grid."""

    queries: int = 1 << 23
    contexts: int = 1 << 26
    distinct: int = 1 << 19
    cells: int = 1 << 20
    bins: int = 1 << 14
    routes: int = 1 << 15
    steps: int = 1 << 17

    def __post_init__(self):
        for name, maximum in (("queries", 1 << 28), ("contexts", 1 << 32), ("distinct", 1 << 23),
                              ("cells", 1 << 23), ("bins", 1 << 20), ("routes", 1 << 18),
                              ("steps", 1 << 22)):
            value = integer(getattr(self, name), name, maximum, 1)
            object.__setattr__(self, name, value)


@dataclass(frozen=True, slots=True)
class Policy:
    """One placement search. Resource lists are in process rank order."""

    grain: int | None = None
    reorder: bool = False
    slack_bps: int = 0
    weights: Weights = Weights()
    limits: Limits = Limits()
    workers: tuple[tuple[Worker, ...] | None, ...] | None = None

    def __post_init__(self):
        if type(self.reorder) is not bool:
            raise TypeError("reorder must be bool")
        if self.grain is not None:
            granularity = integer(self.grain, "bin width", (1 << 31) - 1, 1)
            object.__setattr__(self, "grain", granularity)
        slack = integer(self.slack_bps, "permitted peak increase in basis points", 10000)
        object.__setattr__(self, "slack_bps", slack)
        instance(self.weights, Weights, "weights")
        instance(self.limits, Limits, "limits")
        if self.workers is not None:
            choices = sequence(self.workers, "phase resources", MAX_PHASES, 1)
            groups = []
            for group in choices:
                if group is None:
                    groups.append(None)
                    continue
                workers = sequence(group, "worker resources", minimum=1)
                groups.append(tuple(instance(item, Worker, "worker") for item in workers))
            object.__setattr__(self, "workers", tuple(groups))

    def assignments(self, study):
        """Resolve all inherited defaults before reading the corpus."""
        sizes = [phase.workers for phase in study.phases]
        if self.workers is not None and len(self.workers) != len(sizes):
            raise ValueError("expected one resource group per phase")
        groups = []
        for index, size in enumerate(sizes):
            workers = None if self.workers is None else self.workers[index]
            if workers is None:
                workers = (Worker(),) * size
            if len(workers) != size:
                raise ValueError(f"expected {size} worker specifications in phase {index}")
            groups.append(workers)
        return tuple(groups)

    def as_dict(self):
        return asdict(self)

    def json(self):
        return encode(self.as_dict())


def parse(text):
    """Load a policy from strict JSON. A null group inherits the default rates."""
    if isinstance(text, str):
        text = text.encode("utf-8")
    if len(instance(text, bytes, "policy data")) > _MAX_POLICY:
        raise ValueError("policy exceeds byte limit")
    config = _mapping(decode(text), Policy)
    weights = Weights(**_mapping(config.pop("weights", {}), Weights))
    limits = Limits(**_mapping(config.pop("limits", {}), Limits))
    raw = config.pop("workers", None)
    groups = None
    if raw is not None:
        groups = []
        for group in sequence(raw, "worker groups", MAX_PHASES, 1):
            if group is None:
                groups.append(None)
            else:
                entries = sequence(group, "worker group", minimum=1)
                groups.append(tuple(Worker(**_mapping(item, Worker)) for item in entries))
    return Policy(weights=weights, limits=limits, workers=groups, **config)


def load(path):
    return parse(read(path, _MAX_POLICY))
