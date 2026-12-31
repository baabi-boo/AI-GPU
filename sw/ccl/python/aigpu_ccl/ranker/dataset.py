# SPDX-License-Identifier: Apache-2.0
"""Compact ordered histories and chronological training and validation targets."""

from __future__ import annotations

from array import array
from dataclasses import dataclass, field
import hashlib
import struct

import numpy as np

from .._util import instance, integer
from ..embedding.inputs import immutable, indices
from ..training.rules import real

_MAX_EVENTS = 1 << 26
_MAX_SESSIONS = 1 << 22
_HEADER = struct.Struct("<4sIIIII")


@dataclass(frozen=True, slots=True)
class Context:
    """Encode a prefix by a bounded, normalized, recency-weighted sum of item vectors."""

    width: int = 16
    decay: float = 1.
    exclude_seen: bool = True

    def __post_init__(self):
        width = integer(self.width, "context width", 4096, 1)
        decay = real(self.decay, "context decay", 1, positive=True)
        if type(self.exclude_seen) is not bool:
            raise TypeError("exclude_seen must be bool")
        if decay ** (width - 1) / width < np.finfo("f4").tiny.item():
            raise ValueError("oldest normalized context weight could underflow")
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "decay", decay)

    def coefficients(self, length):
        """Weights run from oldest to newest and sum to one up to the final FP32 cast."""
        count = integer(length, "context length", self.width, 1)
        weights = np.power(self.decay, np.arange(count - 1, -1, -1, dtype="f8"))
        return (weights / np.sum(weights, dtype="f8")).astype("f4")

    def encode(self):
        return struct.pack("<Id?", self.width, self.decay, self.exclude_seen)


@dataclass(frozen=True, slots=True, eq=False)
class Contexts:
    """Truncated histories and their normalized per-event weights in source order."""

    offsets: np.ndarray
    ids: np.ndarray
    weights: np.ndarray
    exclude_seen: bool

    @property
    def size(self):
        return self.offsets.size - 1

    @property
    def nbytes(self):
        return self.offsets.nbytes + self.ids.nbytes + self.weights.nbytes

    @property
    def exclusions(self):
        return (self.offsets, self.ids) if self.exclude_seen else None

    def history(self, index):
        i = integer(index, "history", self.size - 1)
        selection = slice(int(self.offsets[i]), int(self.offsets[i + 1]))
        return self.ids[selection], self.weights[selection]

    @classmethod
    def _build(cls, items, starts, positions, context, tokens, fixed, limit):
        lengths = positions - starts
        np.minimum(lengths, context.width, out=lengths)
        offsets = np.empty(len(positions) + 1, dtype="<u8")
        offsets[0] = 0
        np.cumsum(lengths, dtype="<u8", out=offsets[1:])
        total = integer(offsets[-1], "batch tokens", tokens)
        if fixed + 16 * total + 32 * int(lengths.max(initial=0)) > limit:
            raise ValueError("materialized histories exceed array budget")
        ids = np.empty(total, dtype="<u4")
        weights = np.empty(total, dtype="<f4")
        for i, (position, length) in enumerate(zip(positions, lengths, strict=True)):
            part = slice(offsets[i], offsets[i + 1])
            ids[part] = items[position - length:position]
            weights[part] = context.coefficients(length)
        return cls(immutable(offsets), immutable(ids), immutable(weights), context.exclude_seen)


@dataclass(frozen=True, slots=True, eq=False)
class Queries(Contexts):
    """A rank's ragged contexts, targets and their original event positions."""

    targets: np.ndarray
    sessions: np.ndarray
    positions: np.ndarray
    repeated: np.ndarray

    @property
    def nbytes(self):
        fields = self.targets, self.sessions, self.positions, self.repeated
        return super(Queries, self).nbytes + sum(values.nbytes for values in fields)


@dataclass(frozen=True, slots=True, init=False, eq=False)
class Sessions:
    """An immutable sequence corpus stored once per process.

    A session contributes one next-item example per event after
    its minimum prefix. The last holdout targets are validation
    only. Contexts are built lazily so overlapping prefixes do not
    inflate the persistent dataset.
    """

    rows: int
    holdout: int
    minimum: int
    training: int
    validation: int
    events: int
    count: int
    fingerprint: bytes
    _events: bytes = field(repr=False)
    _offsets: bytes = field(repr=False)
    _ends: bytes = field(repr=False)

    def __init__(self, items, offsets, rows, *, holdout=1, minimum=1, max_bytes=256 << 20):
        rows = integer(rows, "item rows", (1 << 31) - 1, 2)
        holdout = integer(holdout, "holdout", 1 << 16, 1)
        minimum = integer(minimum, "minimum history", 4096, 1)
        limit = integer(max_bytes, "corpus bytes", 1 << 32, 1)
        items = indices(items, "items", rows - 1)
        if items.ndim != 1 or not 1 <= len(items) <= _MAX_EVENTS:
            raise ValueError("expected a bounded item vector")
        bounds = indices(offsets, "session offsets", len(items))
        if bounds.ndim != 1 or not 2 <= len(bounds) <= _MAX_SESSIONS + 1:
            raise ValueError("session offsets require one final sentinel")
        if bounds[0] != 0 or bounds[-1] != len(items):
            raise ValueError("session offsets must cover exactly the supplied items")
        if 4 * (len(items) + 2 * len(bounds) - 1) > limit:
            raise ValueError("corpus exceeds the storage budget")
        lengths = np.diff(bounds.astype("<i8"))
        if np.any(lengths < minimum + holdout):
            raise ValueError("each session needs a prefix and all holdout events")
        training = np.cumsum(lengths - minimum - holdout, dtype="<u4")
        if not training[-1]:
            raise ValueError("corpus contains no training examples")
        total = len(lengths)
        raw = items.astype("<u4", copy=False).tobytes()
        starts = bounds.astype("<u4", copy=False).tobytes()
        digest = hashlib.sha256(_HEADER.pack(b"SEQ1", rows, holdout, minimum, total, len(items)))
        digest.update(starts)
        digest.update(raw)
        object.__setattr__(self, "rows", rows)
        object.__setattr__(self, "holdout", holdout)
        object.__setattr__(self, "minimum", minimum)
        object.__setattr__(self, "training", int(training[-1]))
        object.__setattr__(self, "validation", holdout * total)
        object.__setattr__(self, "events", len(items))
        object.__setattr__(self, "count", total)
        object.__setattr__(self, "fingerprint", digest.digest())
        object.__setattr__(self, "_events", raw)
        object.__setattr__(self, "_offsets", starts)
        object.__setattr__(self, "_ends", training.tobytes())

    @classmethod
    def from_sequences(cls, sequences, rows, *, holdout=1, minimum=1, max_bytes=256 << 20):
        """Consume a finite iterable of ordered item-ID sequences once."""
        limit = integer(max_bytes, "corpus bytes", 1 << 32, 1)
        width = integer(rows, "item rows", (1 << 31) - 1, 2)
        items, bounds = array("I"), array("I", [0])
        if items.itemsize != 4:
            raise RuntimeError("corpus creation requires a 32-bit unsigned int")
        if isinstance(sequences, (str, bytes, set, frozenset, dict)):
            raise TypeError("sessions must be ordered")
        for session in sequences:
            if isinstance(session, (str, bytes, set, frozenset, dict)):
                raise TypeError("session events must be ordered")
            if len(bounds) > _MAX_SESSIONS:
                raise ValueError("too many sessions")
            for item in session:
                if len(items) == _MAX_EVENTS or 4 * (len(items) + 2 * len(bounds) + 2) > limit:
                    raise ValueError("too many events or too little corpus storage")
                items.append(integer(item, "item row", width - 1))
            if len(items) == bounds[-1]:
                raise ValueError("empty session")
            bounds.append(len(items))
        return cls(np.asarray(items), np.asarray(bounds), width, holdout=holdout, minimum=minimum,
                   max_bytes=limit)

    @property
    def items(self):
        return np.frombuffer(self._events, dtype="<u4")

    @property
    def offsets(self):
        return np.frombuffer(self._offsets, dtype="<u4")

    @property
    def nbytes(self):
        return len(self._events) + len(self._offsets) + len(self._ends)

    def positions(self, ordinals, *, validation=False):
        """Locate each target, returning its session and absolute event offset."""
        if type(validation) is not bool:
            raise TypeError("validation must be bool")
        count = self.validation if validation else self.training
        requested = indices(ordinals, "example ordinals", count - 1)
        if requested.ndim != 1:
            raise ValueError("example ordinals must be a vector")
        batch = requested.astype(np.intp, copy=False)
        if validation:
            sessions, index = np.divmod(batch, self.holdout)
            positions = self.offsets[sessions + 1].astype(np.intp) - self.holdout + index
        else:
            ends = np.frombuffer(self._ends, dtype="<u4")
            sessions = np.searchsorted(ends, batch, side="right")
            offset = ends[sessions].astype(np.intp) - batch
            positions = self.offsets[sessions + 1].astype(np.intp) - self.holdout - offset
        return sessions, positions

    def batch(self, ordinals, *, validation=False, context=Context(), max_tokens=1 << 22,
              max_bytes=256 << 20):
        """Materialize contexts from strictly earlier events, including prior validation clicks."""
        instance(context, Context, "context")
        if context.width < self.minimum:
            raise ValueError("context window is smaller than the required prefix")
        limit = integer(max_bytes, "batch bytes", 1 << 32, 1)
        tokens = integer(max_tokens, "batch tokens", 1 << 27, 1)
        if type(ordinals) is not np.ndarray or ordinals.ndim != 1:
            raise TypeError("example ordinals must be a NumPy vector")
        fixed = 96 * (ordinals.size + 1)
        if fixed > limit:
            raise ValueError("example coordinates exceed array budget")
        sessions, positions = self.positions(ordinals, validation=validation)
        starts = self.offsets[sessions].astype(np.intp)
        histories = Contexts._build(self.items, starts, positions, context, tokens, fixed, limit)
        repeated = np.empty(positions.size, dtype="<u4")
        targets = immutable(self.items[positions])
        for i, target in enumerate(targets):
            prefix, _ = histories.history(i)
            repeated[i] = np.any(prefix == target)
        return Queries(histories.offsets, histories.ids, histories.weights, context.exclude_seen,
                       targets, immutable(sessions), immutable(positions), immutable(repeated))
