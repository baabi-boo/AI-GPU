# SPDX-License-Identifier: Apache-2.0
"""Numerical model of the eight-lane dot tree and stable online softmax."""

from __future__ import annotations

from dataclasses import dataclass
import math
import struct

import numpy as np

from ..ir import DType, InvalidIR, Tensor
from ..ir.types import integer
from ..tile.block import LANES
from .problem import Problem, Row


def read(tensor: Tensor, offset: int):
    """Load exactly one physical element without widening a full BF16 array."""
    dtype = tensor.type.dtype
    if offset < 0 or offset % dtype.bytes or offset+dtype.bytes > tensor.type.nbytes:
        raise InvalidIR("invalid attention replay element address")
    if dtype is DType.BOOL:
        return bool(tensor.data[offset])
    if dtype is DType.FP32:
        return struct.unpack_from("<f", tensor.data, offset)[0]
    if dtype is DType.FP16:
        return struct.unpack_from("<e", tensor.data, offset)[0]
    if dtype is DType.BF16:
        word = struct.unpack_from("<H", tensor.data, offset)[0]
        return struct.unpack("<f", struct.pack("<I", word << 16))[0]
    raise InvalidIR("unsupported attention replay input type")


def number(value):
    """JSON-safe diagnostic scalar retaining infinities and NaN classifications."""
    value = float(value)
    if math.isfinite(value):
        return value
    return "nan" if math.isnan(value) else "+inf" if value > 0 else "-inf"


@dataclass(frozen=True, slots=True)
class Reduction:
    lanes: tuple[float, ...]
    halves: tuple[float, ...]
    pairs: tuple[float, ...]
    dot: float

    def describe(self):
        return {
            "lane_partials": list(map(number, self.lanes)),
            "distance_4": list(map(number, self.halves)),
            "distance_2": list(map(number, self.pairs)),
            "distance_1": number(self.dot),
        }


def reduce(query, key):
    """Accumulate in increasing lane-local order, then XOR with 4, 2 and 1.

    Adding the lower and upper halves gives the unique live results of
    one butterfly exchange. The upper lanes see swapped operands, which
    makes no difference for finite sums or NaN classification.
    """
    q = np.asarray(query, dtype=np.float32)
    k = np.asarray(key, dtype=np.float32)
    if q.shape != k.shape or q.ndim != 1 or q.size < LANES or q.size%LANES:
        raise InvalidIR("expected equal padded attention feature vectors")
    lanes = np.zeros(LANES, dtype=np.float32)
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        for block in np.multiply(q, k).reshape(-1, LANES):
            np.add(lanes, block, out=lanes)
        halves = lanes[:4]+lanes[4:]
        pairs = halves[:2]+halves[2:]
        dot = pairs[0]+pairs[1]
    return Reduction(tuple(map(float, lanes)), tuple(map(float, halves)), tuple(map(float, pairs)), float(dot))


@dataclass(frozen=True, slots=True)
class Score:
    index: int
    reduction: Reduction
    scaled: float
    mask: float | bool | None
    structural: bool
    result: float

    @property
    def masked(self):
        return self.result == -math.inf

    @property
    def invalid(self):
        return not self.masked and not math.isfinite(self.result)

    def describe(self):
        return {
            "key": self.index,
            **self.reduction.describe(),
            "scaled": number(self.scaled),
            "mask": number(self.mask) if type(self.mask) is float else self.mask,
            "inside_window": self.structural,
            "score": number(self.result),
            "masked": self.masked,
            "invalid": self.invalid,
        }


def score(problem: Problem, row: Row, index: int, reduction: Reduction, mask):
    integer(index, "score key", 0, problem.keys-1)
    allowed = index in problem.interval(row.query)
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        scaled = np.float32(reduction.dot)*np.float32(problem.scale)
        final = scaled
        if type(mask) is float:
            final += np.float32(mask)
        if not allowed or mask is False:
            final = -math.inf
    return Score(index, reduction, float(scaled), mask, allowed, float(final))


@dataclass(frozen=True, slots=True)
class Update:
    peak: float
    mass: float
    rescale: float
    weight: float

    def describe(self):
        return {
            "peak": number(self.peak),
            "mass": number(self.mass),
            "rescale": number(self.rescale),
            "weight": number(self.weight),
        }


@dataclass(frozen=True, slots=True)
class Sample:
    score: Score
    update: Update
    value: float
    numerator: float

    def describe(self):
        return {**self.score.describe(), **self.update.describe(),
                "value": number(self.value), "numerator": number(self.numerator)}


class State:
    """Per-reader state. No storage grows with the number of attention keys."""

    def __init__(self, channels: int):
        self.peak = -math.inf
        self.mass = 0.0
        self.numerator = np.zeros(integer(channels, "attention channels", 1, 64), dtype=np.float64)
        self.count = self.masked = self.invalid = self.peaks = self.underflows = 0

    @property
    def empty(self):
        return self.mass == 0.0

    @property
    def logsumexp(self):
        if self.empty:
            return -math.inf
        return self.peak+math.log(self.mass)

    def advance(self, item: Score, payload):
        if type(item) is not Score or item.index != self.count:
            raise InvalidIR("non-sequential online score")
        vector = np.asarray(payload, dtype=np.float64)
        if vector.shape != self.numerator.shape:
            raise InvalidIR("attention value contribution changed shape")
        rescale = 1.0
        if item.masked:
            weight = 0.0
            self.masked += 1
        elif item.invalid:
            weight = math.nan
            self.invalid += 1
        elif item.result > self.peak:
            rescale = math.exp(self.peak-item.result)
            self.underflows += int(rescale == 0.0 and self.peak != -math.inf)
            self.peak = item.result
            self.peaks += 1
            weight = 1.0
        else:
            weight = math.exp(item.result-self.peak)
            self.underflows += int(weight == 0.0)
        self.mass = self.mass*rescale+weight
        with np.errstate(invalid="ignore", under="ignore"):
            self.numerator *= rescale
            self.numerator += weight*vector
        self.count += 1
        return Update(self.peak, self.mass, rescale, weight)

    def finish(self, problem: Problem):
        if self.count != problem.keys:
            raise InvalidIR("online attention did not visit the entire key stream")
        denominator = 1.0 if self.empty and problem.allow_empty else self.mass
        with np.errstate(invalid="ignore", divide="ignore", over="ignore", under="ignore"):
            return np.asarray(self.numerator/denominator, dtype=np.float32)

    def describe(self):
        return {
            "keys": self.count, "masked": self.masked, "invalid": self.invalid,
            "peak": number(self.peak), "mass": number(self.mass),
            "logsumexp": number(self.logsumexp), "empty": self.empty,
            "peak_updates": self.peaks, "underflows": self.underflows,
        }
