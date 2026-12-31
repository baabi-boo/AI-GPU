# SPDX-License-Identifier: Apache-2.0
"""Describe logical tensors separately from CCL's flattened wire views."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math

import torch

from .settings import check, number
from .tensors import Binding, NATIVE, check_outputs, check_reduction, combine


ARITHMETIC = ("allreduce", "reduce", "reduce_scatter")
ROUTING = ("broadcast", "gather", "allgather", "scatter", "alltoall")


def _safe_native(tensor, operation, size):
    if tensor.dtype not in NATIVE:
        return False
    if tensor.numel() == 0:
        return True
    peak = float(tensor.abs().max())
    if not math.isfinite(peak):
        return False
    if size == 1 or operation in ("minimum", "maximum", "mean"):
        return True
    limit = torch.finfo(tensor.dtype).max
    if operation == "product":
        return peak <= (limit * .5) ** (1. / size)
    # Divert possible overflows to the PyTorch arithmetic path rather
    # than saturating a gradient the loss scaler needs to recognize.
    return peak <= limit / (2 * size)


@dataclass(frozen=True, slots=True)
class Lane:
    inputs: tuple[Binding, ...]
    outputs: tuple[Binding, ...]

    @classmethod
    def make(cls, inputs, outputs):
        sources = tuple(Binding.open(t) for t in inputs)
        destinations = tuple(Binding.open(t) for t in outputs)
        values = sources + destinations
        check(values and len({x.dtype for x in values}) == 1, "collective lane dtype mismatch")
        check(len({x.device for x in values}) == 1, "collective lane device mismatch")
        return cls(sources, destinations)

    @property
    def dtype(self):
        return (self.inputs or self.outputs)[0].dtype

    def stage(self):
        if not self.inputs:
            return None
        return combine(tuple(t.read() for t in self.inputs))

    def describe(self, tensor, reduction, size):
        native = False
        if reduction:
            check_reduction(reduction, self.dtype)
            native = _safe_native(tensor, reduction, size)
        return [[x.signature for x in self.inputs], [x.signature for x in self.outputs], native]


def _one(items):
    check(len(items) == 1, "expected one tensor per participant")
    return items[0]


def _agree(operation, root, descriptions):
    """Return whether any complete rank has data and all support native reduction."""
    inputs = [item[0] for item in descriptions]
    outputs = [item[1] for item in descriptions]
    size = len(inputs)
    if operation == "allreduce":
        signature = _one(inputs[0])
        expected = [[signature]] * size
        check(inputs == expected and outputs == expected, "all-reduce tensor mismatch")
    elif operation == "reduce":
        signature = _one(inputs[root])
        check(inputs == [[signature]] * size and outputs == [
            [signature] if rank == root else [] for rank in range(size)
        ], "reduce tensor mismatch")
    elif operation == "broadcast":
        signature = _one(inputs[root])
        check(outputs == [[signature]] * size and inputs == [
            [signature] if rank == root else [] for rank in range(size)
        ], "broadcast tensor mismatch")
    elif operation in ("gather", "allgather"):
        gather = [_one(v) for v in inputs]
        check(outputs == [
            gather if operation == "allgather" or rank == root else [] for rank in range(size)
        ], "gather output shapes differ from the source ranks")
    elif operation in ("scatter", "reduce_scatter"):
        scatter = [_one(v) for v in outputs]
        check(inputs == [
            scatter if operation == "reduce_scatter" or rank == root else [] for rank in range(size)
        ], "scatter inputs differ from the destination ranks")
    elif operation == "alltoall":
        check(all(len(group) == size for group in (*inputs, *outputs)), "wrong all-to-all block count")
        for sender in range(size):
            for target in range(size):
                check(inputs[sender][target] == outputs[target][sender],
                      f"all-to-all tensor mismatch from rank {sender} to {target}")
    else:
        raise RuntimeError("unsupported collective")
    nonempty = any(math.prod(shape) for row in inputs for _, shape in row)
    return nonempty, all(item[2] for item in descriptions)


@dataclass(frozen=True, slots=True)
class Command:
    operation: str
    lanes: tuple[Lane, ...]
    root: int = 0
    reduction: str = ""
    flavor: str = ""

    @property
    def destinations(self):
        return tuple(t for lane in self.lanes for t in lane.outputs)

    @property
    def read_bytes(self):
        return sum(t.nbytes for lane in self.lanes for t in lane.inputs)

    @property
    def write_bytes(self):
        return sum(t.nbytes for t in self.destinations)

    def validate(self, size, settings):
        number(self.root, "root rank", 0, size - 1)
        check(self.operation in (*ARITHMETIC, *ROUTING, "barrier"), "invalid collective")
        check(bool(self.reduction) == (self.operation in ARITHMETIC), "missing or invalid reduction")
        check(bool(self.lanes) == (self.operation != "barrier"), "invalid lane count")
        total = self.read_bytes + self.write_bytes
        if total > settings.tensor_bytes:
            raise MemoryError(f"collective requires {total} logical bytes, limit {settings.tensor_bytes}")
        check_outputs(self.destinations)

    def agree(self, exchange, tensors):
        signature = [1, self.operation, self.flavor, self.root, self.reduction,
                     exchange.settings.reduction_window, len(self.lanes)]
        entries = [lane.describe(data, self.reduction, exchange.size)
                   for lane, data in zip(self.lanes, tensors, strict=True)]
        record = json.dumps([signature, entries], separators=(",", ":")).encode("ascii")
        replies = exchange.agreement(record)
        participants = []
        for reply in replies:
            key, items = json.loads(reply)
            check(key == signature and len(items) == len(entries),
                  "ranks disagree on PyTorch collective, reduction, root, window or lane count")
            participants.append(items)
        return tuple(_agree(self.operation, self.root, descriptors)
                     for descriptors in zip(*participants, strict=True))
