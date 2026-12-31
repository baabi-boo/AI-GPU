# SPDX-License-Identifier: Apache-2.0
"""Typed ragged operation contracts and launch-level buffer layouts."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum

from aigpu_cc import DType, TensorType
from aigpu_cc.ir.types import integer

from ..contracts import LanguageError, flag, require
from . import kernels
from .layout import Shape, Staging, Tile


class Kind(str, Enum):
    MOMENTS = "moments"
    RANKING = "ranking"
    SOFTMAX = "softmax"
    DERIVATIVE = "derivative"
    PREFIX = "prefix"
    INVERSE_CDF = "inverse_cdf"


@dataclass(frozen=True, slots=True)
class Operation:
    kind: Kind
    k: int | None = None
    largest: bool | None = None
    reverse: bool | None = None

    def __post_init__(self):
        require(isinstance(self.kind, str), "expected a ragged operation name")
        try:
            object.__setattr__(self, "kind", Kind(self.kind))
        except ValueError as error:
            raise LanguageError("unknown ragged operation") from error
        if self.kind is Kind.RANKING:
            integer(self.k, "selection width", 1, 65536)
            if self.largest is None:
                object.__setattr__(self, "largest", True)
            flag(self.largest, "largest")
        else:
            require(self.k is None and self.largest is None, "ranking controls require ranking")
        if self.kind is Kind.PREFIX:
            if self.reverse is None:
                object.__setattr__(self, "reverse", False)
            flag(self.reverse, "reverse")
        else:
            require(self.reverse is None, "direction applies to prefix only")

    @property
    def kernel(self):
        return getattr(kernels, self.kind.value)

    @property
    def backend(self):
        if self.kind is Kind.PREFIX:
            return "scan"
        if self.kind is Kind.INVERSE_CDF:
            return "rows"
        return "fold"

    def describe(self):
        return {**{k: v for k, v in asdict(self).items() if v is not None}, "kind": self.kind.value}

    def constants(self, width):
        result = {"WIDTH": width}
        if self.kind is Kind.RANKING:
            result.update(K=self.k, HIGH=self.largest)
        if self.kind is Kind.PREFIX:
            result["REVERSE"] = self.reverse
        return result


@dataclass(frozen=True, slots=True)
class Port:
    """Storage is per live sample, per row, or per row and ranking position."""

    name: str
    dtype: DType
    sample: bool
    k: int | None = None

    def dense(self, tile: Tile):
        if self.sample:
            return TensorType(tile.geometry, self.dtype)
        return TensorType((tile.programs, self.k) if self.k else (tile.programs,), self.dtype)

    def flat(self, shape: Shape):
        if self.sample:
            return TensorType((shape.elements,), self.dtype)
        return TensorType((shape.rows, self.k) if self.k else (shape.rows,), self.dtype)


def _inputs(operation, dtype):
    yield Port("data", dtype, True)
    if operation.kind is Kind.PREFIX:
        yield Port("resets", DType.BOOL, True)
        yield Port("seeds", dtype.accumulator, False)
    if operation.kind is Kind.DERIVATIVE:
        yield Port("gradients", DType.FP32, True)
    if operation.kind is Kind.INVERSE_CDF:
        yield Port("tickets", DType.I32, False)


def _outputs(op, dtype):
    fp, index = DType.FP32, DType.I32
    if op.kind is Kind.MOMENTS:
        for key in ("totals", "means", "variances", "minima", "maxima"):
            yield Port(key, fp, False)
        for key in ("imin", "imax"):
            yield Port(key, index, False)
    elif op.kind is Kind.RANKING:
        yield Port("ids", index, False, op.k)
        yield Port("scores", fp, False, op.k)
    elif op.kind is Kind.SOFTMAX:
        yield Port("probabilities", fp, True)
        yield Port("peak", fp, False)
        yield Port("log_partition", fp, False)
    elif op.kind is Kind.DERIVATIVE:
        yield Port("probabilities", fp, True)
        yield Port("dx", fp, True)
    elif op.kind is Kind.PREFIX:
        yield Port("inclusive", dtype.accumulator, True)
        yield Port("exclusive", dtype.accumulator, True)
    else:
        yield Port("cumulative", index, True)
        for key in ("totals", "selected", "starts", "stops"):
            yield Port(key, index, False)


@dataclass(frozen=True, slots=True)
class Signature:
    """Validated logical and physical ports for a kernel family."""

    operation: Operation
    dtype: DType

    def __post_init__(self):
        require(type(self.operation) is Operation, "expected a row operation")
        dtype = TensorType((), self.dtype).dtype
        kind = self.operation.kind
        if kind is Kind.INVERSE_CDF:
            require(dtype is DType.I32, "integer tickets require I32 mass")
        elif kind is Kind.PREFIX:
            require(dtype is not DType.BOOL, "a prefix requires numeric values")
        else:
            require(dtype.floating, f"{kind.value} requires a floating input")
        object.__setattr__(self, "dtype", dtype)
        names = {v.name for v in (*self.inputs, *self.outputs)} | {"lengths"}
        names.update(self.operation.constants(1))
        require(names == {p.name for p in self.operation.kernel.parameters},
                "inconsistent kernel and ragged port names")

    @property
    def inputs(self):
        return tuple(_inputs(self.operation, self.dtype))

    @property
    def outputs(self):
        return tuple(_outputs(self.operation, self.dtype))

    @property
    def staging(self):
        sample = 0
        row = 4  # one length per program
        for value in (*self.inputs, *self.outputs):
            if value.sample:
                sample += value.dtype.bytes
            else:
                row += value.dtype.bytes*(value.k or 1)
        return Staging(sample, row)

    def arguments(self, tile):
        values = {p.name: p.dense(tile) for p in (*self.inputs, *self.outputs)}
        values["lengths"] = TensorType((tile.programs,), DType.I32)
        actual = sum(v.nbytes for v in values.values())
        require(self.staging.bytes_per_program(tile.width)*tile.programs == actual,
                "inconsistent ragged staging estimate")
        return {**values, **self.operation.constants(tile.width)}
