# SPDX-License-Identifier: Apache-2.0
"""Top-k and cross entropy on column-sharded vocabulary projections."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import accumulate
from math import prod
import struct

import numpy as np

from . import _abi, _shapes
from ._util import array, instance, integer, sequence
from .conversions import decode
from .group import Group
from .request import Request
from .transport import Call, Report


@dataclass(frozen=True, slots=True)
class VocabularyChunk:
    """Transport evidence for a contiguous range of flattened token rows."""
    first: int
    stop: int
    candidates: Report
    statistics: Report


@dataclass(frozen=True, slots=True)
class Prediction:
    """Top classes by descending score with ties broken by smaller token ID."""
    ids: np.ndarray
    scores: np.ndarray
    log_probabilities: np.ndarray
    log_partition: np.ndarray
    agreement: Report
    chunks: tuple[VocabularyChunk, ...]
    ready: Report


@dataclass(frozen=True, slots=True)
class VocabularyLoss:
    """Per-token loss and optional local derivative of the unreduced objective."""
    prediction: Prediction
    losses: np.ndarray
    target_log_probabilities: np.ndarray
    gradient: np.ndarray | None
    active: int
    correct: int
    label_transfer: Report

    @property
    def total(self):
        return float(self.losses.sum(dtype=np.float64))

    @property
    def mean(self):
        return self.total / self.active if self.active else 0.0

    @property
    def accuracy(self):
        return self.correct / self.active if self.active else 0.0


@dataclass(frozen=True, slots=True)
class _Objective:
    root: int
    ignore: int
    smoothing: float
    gradient: bool

    @classmethod
    def checked(cls, size, root, ignore, smoothing, gradient):
        leader = integer(root, "label source", size - 1)
        marker = integer(ignore, "ignored label", (1 << 63) - 1, -(1 << 63))
        if isinstance(smoothing, (bool, np.bool_)) or not isinstance(
                smoothing, (int, float, np.integer, np.floating)):
            raise TypeError("smoothing must be a real number")
        value = float(smoothing)
        if not 0 <= value <= 1:
            raise ValueError("smoothing must be in [0, 1]")
        if type(gradient) is not bool:
            raise TypeError("gradient must be bool")
        return cls(leader, marker, value, gradient)


def _labels(values, shape, classes, ignore):
    kinds = (np.int32, np.int64, np.uint32, np.uint64)
    if type(values) is not np.ndarray or values.dtype not in kinds:
        raise TypeError("expected signed or unsigned integer labels of width 32 or 64")
    if values.shape != shape or not values.flags.c_contiguous or not values.flags.aligned:
        raise ValueError("labels must be aligned dense arrays matching the token axes")
    flat = values.reshape(-1)
    active = flat != ignore
    if np.any(active & ((flat < 0) | (flat >= classes))):
        raise ValueError("target outside the distributed vocabulary")
    labels = np.full(len(flat), _abi.EVERY_RANK, dtype="<u4")
    labels[active] = flat[active]
    return labels.view(np.int8).reshape(-1, 4)


def _candidates(scores, start, count):
    rows, width = scores.shape
    packed = np.empty((rows, count, 2), dtype="<u4")
    if count:
        for index, row in enumerate(scores):
            # A partial sort alone can pick an arbitrary subset of tied
            # scores. Slice equal entries in increasing global ID order.
            threshold = np.partition(row, width - count)[width - count]
            above = np.flatnonzero(row > threshold)
            ties = np.flatnonzero(row == threshold)[:count - len(above)]
            chosen = np.concatenate((above, ties))
            packed[index, :, 0] = chosen + start
            packed[index, :, 1] = row[chosen].view("<u4")
    return packed.view(np.int8)


def _select(records, count):
    ids = records.view("<u4")[:, :, 0]
    scores = records.view("<f4")[:, :, 1]
    order = np.lexsort((ids, -scores), axis=1)[:, :count]
    return (np.take_along_axis(ids, order, axis=1), np.take_along_axis(scores, order, axis=1))


def _local(scores, maxima, winner, labels, first):
    """Compute the exponential tail, sum of gaps and true-label gap in FP64."""
    rows, width = scores.shape
    gaps = maxima[:, None].astype(np.float64) - scores
    # Underflow is harmless below the range of a binary64 tail. The
    # shift prevents overflow even at opposite finite FP32 extremes.
    with np.errstate(under="ignore"):
        probabilities = np.exp(-gaps)
    owned = (winner >= first) & (winner < first + width)
    probabilities[owned, winner[owned] - first] = 0
    local = np.zeros((rows, 3), dtype="<f8")
    local[:, 0] = probabilities.sum(axis=1)
    local[:, 1] = gaps.sum(axis=1)
    if labels is not None:
        targets = (labels >= first) & (labels < first + width)
        local[targets, 2] = gaps[targets, labels[targets] - first]
    return local.view(np.int8)[None, :, :], probabilities


def _derivative(weights, tail, winner, labels, first, classes, smoothing):
    """Retain the winning-class residual even when 1 + tail rounds to 1."""
    width = weights.shape[1]
    uniform = smoothing / classes
    denominator = 1 + tail
    weights /= denominator[:, None]
    weights -= uniform
    assigned = (labels >= first) & (labels < first + width)
    weights[assigned, labels[assigned] - first] -= 1 - smoothing
    local = (winner >= first) & (winner < first + width)
    correct = winner[local] == labels[local]
    delta = np.where(correct, smoothing * (1 - 1 / classes), 1 - uniform)
    target = np.where(correct, (1 - smoothing) + uniform, uniform)
    weights[local, winner[local] - first] = (delta - target * tail[local]) / denominator[local]
    weights[labels == _abi.EVERY_RANK, :] = 0
    return weights


class _Batch:
    """Private result arrays, published only after the last validation barrier."""

    def __init__(self, shape, width, count, objective):
        self.shape = shape
        rows = prod(shape)
        self.ids = np.empty((rows, count), dtype=np.uint32)
        self.scores = np.empty((rows, count), dtype=np.float32)
        self.logp = np.empty((rows, count), dtype=np.float64)
        self.partition = np.empty(rows, dtype=np.float64)
        self.labels = None
        self.label_transfer = None
        self.chunks = []
        self.grad = None
        if objective is not None:
            self.loss = np.empty(rows, dtype=np.float64)
            self.target = np.empty(rows, dtype=np.float64)
            if objective.gradient:
                self.grad = np.empty((rows, width), dtype=np.float32)

    def finish(self, agreement, ready):
        full = (*self.shape, self.ids.shape[1])
        prediction = Prediction(self.ids.reshape(full), self.scores.reshape(full),
                                self.logp.reshape(full), self.partition.reshape(self.shape),
                                agreement, tuple(self.chunks), ready)
        if self.labels is None:
            return prediction
        active = int(np.count_nonzero(self.labels != _abi.EVERY_RANK))
        correct = int(np.count_nonzero(self.ids[:, 0] == self.labels))
        grad = None if self.grad is None else self.grad.reshape((*self.shape, self.grad.shape[1]))
        return VocabularyLoss(prediction, self.loss.reshape(self.shape), self.target.reshape(self.shape),
                              grad, active, correct, self.label_transfer)


class Vocabulary:
    """Compute predictions and label-smoothed loss without assembling full logits.

    The last dimension of each input contains a contiguous range of
    classes. Supply its length on every rank in group order. Only local
    top-k candidates and three FP64 statistics per row travel between
    ranks. Cross entropy also broadcasts a single set of reference IDs.
    """

    def __init__(self, group, lengths, *, chunk_rows=64, result_bytes=1 << 30,
                 exchange_bytes=128 << 20, chunk_limit=4096):
        self._group = instance(group, Group, "group")
        count = group.size
        widths = sequence(lengths, "vocabulary lengths", count, count)
        values = tuple(integer(width, "vocabulary width", _abi.EVERY_RANK) for width in widths)
        self._offsets = tuple(accumulate(values, initial=0))
        self._widths = values
        self._classes = integer(sum(values), "vocabulary size", _abi.EVERY_RANK, 1)
        self._chunk = integer(chunk_rows, "chunk_rows", _abi.EVERY_RANK, 1)
        self._bound = integer(result_bytes, "result_bytes")
        self._exchange = integer(exchange_bytes, "exchange_bytes")
        self._limit = integer(chunk_limit, "chunk_limit", lower=1)

    @property
    def classes(self):
        return self._classes

    @property
    def lengths(self):
        return self._widths

    @property
    def start(self):
        return self._offsets[self._group.rank]

    @property
    def stop(self):
        return self._offsets[self._group.rank + 1]

    @property
    def width(self):
        return self.stop - self.start

    def top_k(self, logits, k=1, *, call=Call()):
        """Return global class IDs, scores and log probabilities for every row."""
        with self._group._transaction() as comm:
            return self._compute(comm, logits, k, None, None, call)

    def cross_entropy(self, logits, labels=None, *, root=0, k=1, smoothing=0., ignore=-100,
                      gradient=False, call=Call()):
        """Only root supplies the integer labels. Ignored rows have zero loss and gradient."""
        with self._group._transaction() as comm:
            settings = _Objective.checked(self._group.size, root, ignore, smoothing, gradient)
            return self._compute(comm, logits, k, settings, labels, call)

    def _bounds(self, rows, k, counts, objective):
        # Bound the public arrays and individual gathered packets separately.
        # Native schedule storage and local sort/decoding workspaces are extra.
        if (rows + self._chunk - 1) // self._chunk > self._limit:
            raise ValueError("vocabulary request exceeds the chunk limit")
        per_row = 16 * k + 8
        if objective is not None:
            per_row += 16 + (self.width * 4 if objective.gradient else 0)
        if rows * per_row > self._bound:
            raise ValueError("vocabulary results exceed the array budget")
        packet = min(rows, self._chunk) * max(8 * sum(counts), 24 * self._group.size)
        if packet > self._exchange or (objective is not None and rows * 4 > self._exchange):
            raise ValueError("vocabulary exchange exceeds the byte budget")

    def _signature(self, dtype, shape, k, objective):
        header = struct.pack("<4sBBBBII", b"VOC1", _shapes._storage(dtype), len(shape),
                             self._group.size, objective is not None, k, self._chunk)
        axes = struct.pack(f"<{len(shape)}Q", *shape)
        widths = struct.pack(f"<{len(self.lengths)}I", *self.lengths)
        data = header + axes + widths
        if objective is not None:
            data += struct.pack("<BqdB", objective.root, objective.ignore,
                                objective.smoothing, objective.gradient)
        return data

    def _execute(self, comm, request, value, call):
        with self._group._program(request) as program:
            return program._execute(comm, self._group.rank, value, None, call)

    def _targets(self, comm, results, objective, labels, call):
        source = None
        if self._group.rank == objective.root:
            source = _labels(labels, results.shape, self.classes, objective.ignore)
        elif labels is not None:
            raise ValueError("only the label root may supply targets")
        request = Request("broadcast", np.int8, (prod(results.shape), 4), root=objective.root)
        received = self._execute(comm, request, source, call)
        results.labels = received.output.view("<u4").reshape(-1)
        results.label_transfer = received.report

    def _chunk_result(self, comm, block, selection, counts, objective, output, call):
        rank = self._group.rank
        rows, k = len(block), output.ids.shape[1]
        scores = decode(block, library=self._group.session._api.path)
        candidates = _candidates(scores, self.start, counts[rank])
        request = Request("all_gather", np.int8, (rows, sum(counts), 8), 1, counts)
        data = self._execute(comm, request, candidates, call)
        ids, top = _select(data.output, k)
        maximum, best = top[:, 0], ids[:, 0]
        labels = None if output.labels is None else output.labels[selection]
        statistics, weights = _local(scores, maximum, best, labels, self.start)
        size = self._group.size
        request = Request("all_gather", np.int8, (size, rows, 24), 0, (1,) * size)
        evidence = self._execute(comm, request, statistics, call)
        shared = evidence.output.view("<f8").sum(axis=0)
        tail, gaps, selected = shared.T
        log_mass = np.log1p(tail)
        output.ids[selection] = ids
        output.scores[selection] = top
        output.partition[selection] = maximum + log_mass
        output.logp[selection] = (top.astype(np.float64) - maximum[:, None]) - log_mass[:, None]
        if labels is not None:
            active = labels != _abi.EVERY_RANK
            delta = objective.smoothing
            weighted = (1 - delta) * selected + (delta / self.classes) * gaps
            output.loss[selection] = np.where(active, weighted + log_mass, 0)
            output.target[selection] = np.where(active, -selected - log_mass, 0)
            if objective.gradient:
                output.grad[selection] = _derivative(weights, tail, best, labels, self.start,
                                                      self.classes, delta)
        output.chunks.append(VocabularyChunk(selection.start, selection.stop,
                                             data.report, evidence.report))

    def _compute(self, comm, logits, requested, objective, labels, call):
        value = array(logits, "local vocabulary logits")
        integer(value.ndim, "vocabulary dimensions", _abi.MAX_DIMENSIONS, 2)
        if value.shape[-1] != self.width:
            raise ValueError("logit width differs from the local vocabulary shard")
        shape = value.shape[:-1]
        rows = prod(shape)
        k = integer(requested, "top_k", self.classes, 1)
        counts = tuple(min(k, n) for n in self.lengths)
        self._bounds(rows, k, counts, objective)
        identity = self._signature(value.dtype, shape, k, objective)
        session = self._group.session
        agreement = session._gather(comm, identity, call)
        if any(item != identity for item in agreement.records):
            raise ValueError("ranks disagree on vocabulary placement or objective")
        result = _Batch(shape, self.width, k, objective)
        if objective is not None:
            self._targets(comm, result, objective, labels, call)
        blocks = value.reshape(rows, self.width)
        for start in range(0, rows, self._chunk):
            selected = slice(start, min(rows, start + self._chunk))
            self._chunk_result(comm, blocks[selected], selected, counts, objective, result, call)
        ready = session._barrier(comm, call)
        return result.finish(agreement.report, ready)
