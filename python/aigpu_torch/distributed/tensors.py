# SPDX-License-Identifier: Apache-2.0
"""Validate rank-local output storage before moving any tensor bytes."""

from __future__ import annotations

from dataclasses import dataclass
import math

import torch
import torch.distributed as dist

from .settings import check, number


# Transfers expose raw host bytes to preserve NaNs, complex components
# and integral metadata, regardless of the CCL arithmetic format set.
DTYPES = (
    torch.bool, torch.uint8, torch.int8, torch.int16, torch.int32, torch.int64,
    torch.float16, torch.bfloat16, torch.float32, torch.float64,
    torch.complex64, torch.complex128, torch.float8_e4m3fn, torch.float8_e5m2,
)
NATIVE = (torch.float16, torch.bfloat16, torch.float32)
REDUCTIONS = {
    dist.ReduceOp.SUM: "sum",
    dist.ReduceOp.AVG: "mean",
    dist.ReduceOp.PRODUCT: "product",
    dist.ReduceOp.MIN: "minimum",
    dist.ReduceOp.MAX: "maximum",
    dist.ReduceOp.BAND: "and",
    dist.ReduceOp.BOR: "or",
    dist.ReduceOp.BXOR: "xor",
}


def reduction(opts):
    if opts is None:
        return "sum"
    op = getattr(opts, "reduceOp", opts)
    op = getattr(op, "op", op)
    check(op in REDUCTIONS, "unsupported B2 reduction")
    return REDUCTIONS[op]


def check_reduction(kind, dtype):
    check(dtype not in (torch.float8_e4m3fn, torch.float8_e5m2), "FP8 reductions need an explicit cast")
    if kind in ("and", "or", "xor"):
        check(not dtype.is_complex and not dtype.is_floating_point, "bitwise reduction requires integers")
    elif kind == "mean":
        check(dtype.is_complex or dtype.is_floating_point, "mean requires a floating tensor")
    elif kind in ("minimum", "maximum"):
        check(not dtype.is_complex, "complex values have no min or max ordering")


def single(items, name):
    if isinstance(items, torch.Tensor):
        return items
    check(type(items) in (list, tuple) and len(items) == 1, f"expected one {name}")
    return items[0]


def sequence(items, name, count=None):
    check(type(items) in (list, tuple), f"expected a sequence of {name}")
    if count is None:
        check(1 <= len(items) <= 4096, f"invalid {name} count")
    else:
        check(len(items) == count, f"expected {count} {name}")
    return tuple(items)


def shards(value, size, lengths=()):
    check(isinstance(value, torch.Tensor) and value.ndim, "a partition requires a leading axis")
    if not lengths:
        check(value.shape[0] % size == 0, "a balanced split requires a divisible leading axis")
        lengths = (value.shape[0] // size,) * size
    pieces = []
    offset = 0
    for count in sequence(lengths, "split lengths", size):
        number(count, "partition length", 0, value.shape[0] - offset)
        pieces.append(value.narrow(0, offset, count))
        offset += count
    check(offset == value.shape[0], "split lengths must cover the whole tensor")
    return tuple(pieces)


def stacked(tensor, sample, size):
    """Interpret the stacked or concatenated form of an equal-size collective."""
    check(isinstance(tensor, torch.Tensor) and isinstance(sample, torch.Tensor),
          "expected tensor operands")
    shape = tuple(sample.shape)
    if tuple(tensor.shape) == (size, *shape):
        return tuple(tensor.unbind(0))
    check(shape and tuple(tensor.shape) == (shape[0] * size, *shape[1:]),
          "expected a stack or concatenation of equal-shaped tensors")
    return shards(tensor, size)


def _identity(value):
    check(type(value) in (torch.Tensor, torch.nn.Parameter) and value.layout == torch.strided
          and not value.is_nested and not value.is_quantized, "expected a dense PyTorch tensor")
    check(value.device.type in ("cpu", "aigpu"), "collective requires a CPU or aigpu tensor")
    check(value.dtype in DTYPES, "unsupported collective dtype")
    check(not value.has_names(), "remove tensor names before a collective")
    check(value.ndim <= 32, "collective tensor rank exceeds 32")
    return value.dtype, value.device, tuple(value.shape), tuple(value.stride()), value.data_ptr()


@dataclass(slots=True, eq=False)
class Binding:
    value: torch.Tensor
    dtype: torch.dtype
    device: torch.device
    shape: tuple[int, ...]
    stride: tuple[int, ...]
    address: int

    @classmethod
    def open(cls, value):
        return cls(value, *_identity(value))

    @property
    def elements(self):
        return math.prod(self.shape)

    @property
    def nbytes(self):
        return self.elements * self.dtype.itemsize

    @property
    def signature(self):
        return [DTYPES.index(self.dtype), list(self.shape)]

    def check_live(self):
        check(_identity(self.value) == (self.dtype, self.device, self.shape, self.stride, self.address),
              "a tensor was resized, moved or rebound during a collective")

    def write_span(self):
        check(not self.value.is_inference(), "collective destinations must allow ordinary in-place updates")
        if self.elements == 0:
            return None
        # Conservative range test permits permutations and positive stride
        # slicing. Reject internally overlapping and interleaved destinations.
        extent = 1
        for step, n in sorted(zip(self.stride, self.shape)):
            if n > 1:
                check(step >= extent, "collective output has overlapping strides")
                extent += (n - 1) * step
        return self.address, self.address + extent * self.dtype.itemsize

    def read(self):
        self.check_live()
        staged = self.value.detach().resolve_neg().resolve_conj().to(
            device="cpu", copy=True, memory_format=torch.contiguous_format)
        return staged.view(-1)

    def prepare(self, result):
        check(result.device.type == "cpu" and result.dtype == self.dtype
              and result.numel() == self.elements, "collective returned an incompatible tensor")
        return result.reshape(self.shape).to(self.device)


def check_outputs(destinations):
    spans = []
    for binding in destinations:
        span = binding.write_span()
        if span is not None:
            spans.append(span)
    spans.sort()
    check(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), "overlapping collective outputs")


def combine(values):
    return values[0] if len(values) == 1 else torch.cat(values, dim=0)


def separate(flat, outputs):
    check(sum(item.elements for item in outputs) == flat.numel(), "collective output extent mismatch")
    start = 0
    for item in outputs:
        yield flat.narrow(0, start, item.elements)
        start += item.elements
