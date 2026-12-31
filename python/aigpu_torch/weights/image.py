# SPDX-License-Identifier: Apache-2.0
"""Portable, immutable packed linear weights and their native codec."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math

import torch

from ..kernels.execution import (
    Bytes, FLOATS, Indices, check, dims, integer, pointer, require, scalar, select,
)
from ..kernels.session import Footprint, Session
from . import abi


ENCODINGS = ("signed", "affine", "nf4", "e2m1")


@dataclass(frozen=True, slots=True)
class Format:
    """One quantizer candidate. Group width is capped by matrix width."""

    encoding: str = "nf4"
    bits: int = 4
    group: int = 64
    outliers: int = 0
    trials: int = 1
    minimum: float = 0.

    def __post_init__(self):
        mode = select(self.encoding, ENCODINGS, "encoding")
        integer(self.bits, "bits", 2, 8)
        check(mode < 2 or self.bits == 4, "floating codebooks require four bits")
        integer(self.group, "group")
        integer(self.outliers, "outliers", 0, min(self.group, 32))
        integer(self.trials, "trials", 1, 128)
        lower = scalar(self.minimum, "minimum")
        check((self.trials == 1 and lower == 0) or (self.trials > 1 and 0. < lower < 1.),
              "use minimum zero for one trial, or a fraction strictly between zero and one")

    def layout(self, rows, cols, *, ordered=False):
        return Layout(rows, cols, min(self.group, cols), self.bits, self.encoding, self.outliers, ordered)


@dataclass(frozen=True, slots=True)
class Layout:
    rows: int
    cols: int
    group: int
    bits: int
    encoding: str
    outliers: int
    ordered: bool

    def __post_init__(self):
        integer(self.rows, "rows")
        integer(self.cols, "cols")
        integer(self.group, "group", high=self.cols)
        Format(self.encoding, self.bits, self.group, self.outliers)
        check(type(self.ordered) is bool, "ordered must be boolean")

    @property
    def shape(self):
        return (self.rows, self.cols)

    @property
    def groups(self):
        return (self.cols + self.group - 1) // self.group

    @property
    def code_bytes(self):
        return (self.bits * self.group + 7) // 8

    @property
    def record_bytes(self):
        return 8 + ((self.code_bytes + 3) & ~3) + self.outliers * 8

    @property
    def record_offset(self):
        return 64 + (8 * self.cols if self.ordered else 0)

    @property
    def nbytes(self):
        return self.record_offset + self.rows * self.groups * self.record_bytes

    @property
    def bits_per_weight(self):
        return self.nbytes * 8 / (self.rows * self.cols)

    def native(self):
        return abi.Shape(self.rows, self.cols, self.group, self.bits, ENCODINGS.index(self.encoding),
                         self.outliers, int(self.ordered), 0)

    def validate(self, sizes):
        require(sizes.groups == self.groups and sizes.record_bytes == self.record_bytes and
                sizes.code_bytes == self.code_bytes and sizes.record_offset == self.record_offset and
                sizes.image_bytes == self.nbytes and sizes.override_offset == self.record_bytes - 8 * self.outliers,
                "wire layout differs from native weights library")


def _call(session, action, *args):
    check(isinstance(session, Session), "expected a B2 kernel session")
    return session._control(action, *args)


def _describe(ctx, data):
    check(type(data) is bytes and len(data) >= 64, "expected an immutable weight image")
    ctx.admit(Footprint(len(data), 0, 0, 0))
    shape = abi.Shape()
    sizes = abi.Sizes()
    ctx.extension(abi.Library)("describe", data, len(data), shape, sizes)
    require(shape.encoding < len(ENCODINGS) and shape.flags <= 1 and not shape.reserved,
            "unknown native weight layout")
    layout = Layout(shape.rows, shape.cols, shape.group, shape.bits, ENCODINGS[shape.encoding],
                    shape.outliers, bool(shape.flags))
    layout.validate(sizes)
    require(len(data) == layout.nbytes, "weight image length mismatch")
    return layout


def _bytes(ctx, source):
    if type(source) is bytes:
        return source
    length, = dims(source, "image", minimum=1, maximum=1)
    check(source.dtype == torch.uint8 and source.device.type in ("cpu", "aigpu"),
          "expected a CPU or aigpu uint8 tensor")
    ctx.admit(Footprint(length, length, 0, 0))
    return source.detach().resolve_neg().cpu().contiguous().numpy().tobytes()


@dataclass(frozen=True, slots=True)
class Image:
    """Checkpoint value. Untrusted data must pass inspection before unpack or execution."""

    layout: Layout
    data: bytes = field(repr=False)

    def __post_init__(self):
        check(type(self.layout) is Layout and type(self.data) is bytes and self.layout.nbytes == len(self.data),
              "packed weight length or metadata mismatch")

    @property
    def sha256(self):
        return hashlib.sha256(self.data).hexdigest()

    def tensor(self):
        """Return a private, writable uint8 checkpoint tensor."""
        return torch.frombuffer(bytearray(self.data), dtype=torch.uint8)

    @classmethod
    def read(cls, session, source):
        """Validate the complete byte string or tensor including maps, padding and codes."""
        def parse(ctx):
            data = _bytes(ctx, source)
            return cls(_describe(ctx, data), data)

        return _call(session, parse)

    def _verify(self, ctx):
        check(_describe(ctx, self.data) == self.layout, "declared and encoded layouts differ")

    def unpack(self, session):
        """Reconstruct FP32 weights in logical (out_features, in_features) order."""
        def decode(ctx):
            self._verify(ctx)
            n = self.layout.rows * self.layout.cols
            ctx.admit(Footprint(len(self.data), n * 4, 0, 0))
            output = torch.empty(self.layout.shape, dtype=torch.float32, device="cpu")
            ctx.extension(abi.Library)("unpack", self.data, len(self.data), pointer(output), n)
            return output

        return _call(session, decode)

    def load(self, session):
        """Retain a private immutable copy until release or session close."""
        from .resident import load

        return load(session, self)


@dataclass(frozen=True, slots=True)
class Error:
    squared_error: float
    weighted_error: float
    max_error: float
    zeros: int
    overrides: int
    clipped_groups: int


@dataclass(frozen=True, slots=True)
class Packed:
    image: Image
    error: Error

    @property
    def rmse(self):
        layout = self.image.layout
        return math.sqrt(self.error.squared_error / (layout.rows * layout.cols))


def _buffer(ctx, layout, input_bytes, extra=0):
    # The C++ writer validates and commits an entire private second
    # image. A detached Python bytes object takes over at publication.
    ctx.admit(Footprint(input_bytes, layout.nbytes, layout.nbytes + extra, 0))
    native = layout.native()
    sizes = abi.Sizes()
    ctx.extension(abi.Library)("requirements", native, sizes)
    layout.validate(sizes)
    result = torch.empty(layout.nbytes, dtype=torch.uint8, device="cpu")
    return native, result


def _stage(value, shape, name, kinds, dtype):
    check(dims(value, name) == shape and value.dtype in kinds, f"invalid shape or dtype for {name}")
    check(value.device.type in ("cpu", "aigpu"), f"invalid device for {name}")
    # copy_ applies a lazy negative bit while writing the private buffer.
    # A separate resolve_neg followed by a copy would double staging.
    result = torch.empty(shape, device="cpu", dtype=dtype)
    if value.device.type == "aigpu" and value.is_neg():
        # The PrivateUse1 bridge requires a physical source. Negate
        # after exact widening to FP32, using only the private buffer.
        check(value.dtype in FLOATS, f"unsupported lazy integer control {name}")
        result.copy_(torch._neg_view(value.detach()))
        result.neg_()
    else:
        result.copy_(value.detach())
    require(tuple(result.shape) == shape and result.numel() == math.prod(shape), f"resized {name}")
    return result


def _indices(value, cols, limit, name):
    if value is None:
        return None
    index = _stage(value, (cols,), name, (torch.int64, torch.int32, torch.uint32), torch.int64)
    check(index.min().item() >= 0 and index.max().item() < limit, f"out of range {name}")
    return index.to(torch.uint32)


def _finish(ctx, layout, tensor):
    data = tensor.numpy().tobytes()
    check(_describe(ctx, data) == layout, "weight metadata changed during encoding")
    return Image(layout, data)


def _pack(ctx, weight, format, importance, order):
    rows, cols = dims(weight, "weight", minimum=2, maximum=2)
    layout = format.layout(rows, cols, ordered=order is not None)
    read = 4 * rows * cols + (4 * cols if importance is not None else 0)
    shape, storage = _buffer(ctx, layout, read + (12 * cols if order is not None else 0))
    matrix = _stage(weight, layout.shape, "weight", FLOATS, torch.float32)
    index = _indices(order, cols, cols, "order")
    factors = None
    if importance is not None:
        factors = _stage(importance, (cols,), "importance", FLOATS, torch.float32)
    params = abi.Pack(pointer(matrix), pointer(factors), pointer(index, Indices),
                      format.trials, scalar(format.minimum, "minimum"))
    stats = abi.Statistics()
    ctx.extension(abi.Library)("pack", shape, params, pointer(storage, Bytes), storage.numel(), stats)
    error = Error(*(getattr(stats, field) for field in Error.__slots__))
    return Packed(_finish(ctx, layout, storage), error)


def pack(session, weight, format=Format(), *, importance=None, order=None):
    """Freeze a snapshot of a dense matrix with optional logical-column importance and order."""
    check(type(format) is Format, "expected a Format")
    return _call(session, _pack, weight, format, importance, order)
