# SPDX-License-Identifier: Apache-2.0
"""Portable experiment recipes and local process ownership schedules."""

from __future__ import annotations

from dataclasses import dataclass

from aigpu_drm import PAGE_BYTES, Quota, Resources

from .. import _abi, _transport, embedding, evaluation, owner, ranker, sparse
from .._util import choice, instance, integer, sequence
from ..checkpoint import Encoding
from ..managed import Budget
from ..sparse.layout import LIMIT
from ..training.rules import real
from ..transport import Call

FORMATS = ("float32", "float16", "bfloat16", "float8_e4m3fn", "float8_e5m2")
METHODS = {cls.__name__: cls for cls in (sparse.AdaGrad, sparse.AdamW, sparse.Lion, sparse.SGD)}
MAX_PHASES = 128
MAX_STEPS = 65536


@dataclass(frozen=True, slots=True)
class Model:
    """Vocabulary, split and initialization options for a tied embedding."""

    rows: int
    width: int
    dtype: str = "float32"
    padding: int | None = None
    minimum: int = 1
    holdout: int = 1
    initial_seed: int = 0
    radius: float = 0.125

    def __post_init__(self):
        rows = integer(self.rows, "catalog size", (1 << 31) - 1, 2)
        if self.padding is not None:
            if rows < 3:
                raise ValueError("the catalog needs at least two ordinary items")
            object.__setattr__(self, "padding", integer(self.padding, "padding ID", rows - 1))
        index = choice(self.dtype, FORMATS, "table format")
        object.__setattr__(self, "rows", rows)
        object.__setattr__(self, "dtype", FORMATS[index])
        object.__setattr__(self, "width", integer(self.width, "embedding width", 1 << 20, 1))
        object.__setattr__(self, "minimum", integer(self.minimum, "minimum history", 4096, 1))
        object.__setattr__(self, "holdout", integer(self.holdout, "holdout", 65536, 1))
        object.__setattr__(self, "initial_seed", integer(self.initial_seed, "initial seed", LIMIT))
        object.__setattr__(self, "radius", real(self.radius, "initial radius", positive=True))

    def check(self, corpus):
        instance(corpus, ranker.Sessions, "sessions")
        if (corpus.rows, corpus.minimum, corpus.holdout) != (self.rows, self.minimum, self.holdout):
            raise ValueError("sessions do not match the requested catalog and split")


@dataclass(frozen=True, slots=True)
class Scoring:
    """Explicit native owner policy. Files are supplied separately in the environment.

    A new worker group can choose another policy without changing
    optimization state or the session order. Omit the policy to
    keep all owner selection on the Python reference path.
    """

    backend: str
    verify: bool = False
    fit: bool = False
    block_threads: int = 1
    limits: owner.Limits | None = None

    def __post_init__(self):
        modes = ("host", "simx")
        mode = modes[choice(self.backend, modes, "scoring backend")]
        if type(self.verify) is not bool or type(self.fit) is not bool:
            raise TypeError("verify and fit must be bool")
        threads = integer(self.block_threads, "owner block threads", 1024, 1)
        limits = self.limits
        if limits is None:
            limits = owner.Limits(device_bytes=0) if mode == "host" else owner.Limits()
        instance(limits, owner.Limits, "owner limits")
        if mode == "host" and (limits.device_bytes or threads != 1):
            raise ValueError("host scoring requires zero device bytes and one thread")
        if mode == "simx" and not limits.device_bytes:
            raise ValueError("SimX scoring requires a positive device byte budget")
        object.__setattr__(self, "backend", mode)
        object.__setattr__(self, "block_threads", threads)
        object.__setattr__(self, "limits", limits)


@dataclass(frozen=True, slots=True)
class Phase:
    """A fresh process group. A zero-update phase validates a checkpoint read-only."""

    workers: int
    updates: int
    lengths: tuple[int, ...] | None = None
    permutation: tuple[int, ...] | None = None
    leader: int = 0
    scoring: Scoring | None = None

    def __post_init__(self):
        size = integer(self.workers, "worker count", _abi.MAX_RANKS, 1)
        object.__setattr__(self, "workers", size)
        object.__setattr__(self, "updates", integer(self.updates, "phase updates", MAX_STEPS))
        object.__setattr__(self, "leader", integer(self.leader, "checkpoint leader", size - 1))
        if self.scoring is not None:
            instance(self.scoring, Scoring, "owner scoring policy")
        if self.lengths is not None:
            entries = sequence(self.lengths, "owner lengths", size, size)
            parts = tuple(integer(value, "owner rows", (1 << 31) - 1) for value in entries)
            object.__setattr__(self, "lengths", parts)
        if self.permutation is not None:
            entries = sequence(self.permutation, "rank permutation", size, size)
            order = tuple(integer(value, "source rank", size - 1) for value in entries)
            if len(set(order)) != size:
                raise ValueError("an ownership permutation must include every worker once")
            object.__setattr__(self, "permutation", order)

    def table(self, model):
        instance(model, Model, "model")
        if self.lengths is None:
            table = embedding.Table.balanced(model.rows, model.width, self.workers, dtype=model.dtype)
        else:
            if sum(self.lengths) != model.rows:
                raise ValueError("phase lengths must sum to the catalog size")
            table = embedding.Table.split(self.lengths, model.width, dtype=model.dtype)
        return table if self.permutation is None else table.permute(self.permutation)


@dataclass(frozen=True, slots=True)
class Limits:
    """Per-owner budgets, per-collective timeout and parent wait deadline for a phase."""

    corpus_bytes: int = 256 << 20
    shuffle_bytes: int = 256 << 20
    arrays: int = 256 << 20
    system_bytes: int = 64 << 20
    socket_bytes: int = 0
    call_ms: int = 30000
    phase_ms: int = 300000

    def __post_init__(self):
        for name in ("corpus_bytes", "shuffle_bytes", "arrays"):
            value = integer(getattr(self, name), name, 1 << 32, 1)
            object.__setattr__(self, name, value)
        system = integer(self.system_bytes, "system pages in bytes", Resources().system_bytes, PAGE_BYTES)
        if system % PAGE_BYTES:
            raise ValueError("system storage must be page aligned")
        object.__setattr__(self, "system_bytes", system)
        buffer = integer(self.socket_bytes, "socket bytes", _transport.MAX_INT)
        object.__setattr__(self, "socket_bytes", buffer)
        for name in ("call_ms", "phase_ms"):
            value = integer(getattr(self, name), name, _transport.MAX_TIMEOUT, 1)
            object.__setattr__(self, name, value)

    @property
    def quota(self):
        return Quota(system_bytes=self.system_bytes)

    @property
    def call(self):
        return Call(timeout_ms=self.call_ms)

    @property
    def budget(self):
        return Budget(arrays=self.arrays)


@dataclass(frozen=True, slots=True)
class Study:
    """One corpus and mathematical recipe, possibly several storage placements."""

    model: Model
    phases: tuple[Phase, ...]
    objective: ranker.Options = ranker.Options()
    optimizer: sparse.Policy = sparse.Policy()
    cutoffs: tuple[int, ...] = (1,)
    capacity: int = 128
    block_rows: int = 512
    encoding: Encoding = Encoding()
    limits: Limits = Limits()

    def __post_init__(self):
        instance(self.model, Model, "model")
        instance(self.objective, ranker.Options, "objective")
        instance(self.optimizer, sparse.Policy, "optimizer")
        instance(self.encoding, Encoding, "encoding")
        instance(self.limits, Limits, "limits")
        if type(self.optimizer.method) not in METHODS.values():
            raise ValueError("the tied table requires a supported nonzero initializer")
        if self.objective.context.width < self.model.minimum:
            raise ValueError("the history window cannot cover the minimum prefix")
        policy = evaluation.Policy(self.cutoffs)
        if policy.depth > self.model.rows:
            raise ValueError("requested depth exceeds the catalog size")
        phases = sequence(self.phases, "phases", MAX_PHASES, 1)
        for phase in phases:
            instance(phase, Phase, "phase")
            if phase.lengths is not None and sum(phase.lengths) != self.model.rows:
                raise ValueError("phase lengths must sum to the catalog size")
        capacity = integer(self.capacity, "validation capacity", 1 << 22, 1)
        tile = integer(self.block_rows, "block rows", 1 << 20, 1)
        object.__setattr__(self, "phases", phases)
        object.__setattr__(self, "capacity", capacity)
        object.__setattr__(self, "block_rows", tile)
        object.__setattr__(self, "cutoffs", policy.cutoffs)

    @property
    def resources(self):
        return ranker.Resources(block_rows=self.block_rows)

    @property
    def updates(self):
        return sum(phase.updates for phase in self.phases)

    def trainer(self, corpus, ordinal=0):
        self.model.check(corpus)
        if corpus.nbytes > self.limits.corpus_bytes:
            raise ValueError("session storage exceeds the corpus limit")
        phase = self.phases[integer(ordinal, "phase ordinal", len(self.phases) - 1)]
        table = phase.table(self.model)
        program = sparse.Optimizer(table, self.optimizer, padding=self.model.padding)
        return ranker.Trainer(program, corpus, self.objective, shuffle_bytes=self.limits.shuffle_bytes)
