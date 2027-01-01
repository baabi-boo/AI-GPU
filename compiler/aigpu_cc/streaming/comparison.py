# SPDX-License-Identifier: Apache-2.0
"""Compare complete result checkpoints with no in-memory whole-tensor requirement."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import re

from aigpu_sdk.weights import WeightLimits, open_weights

from .. import rv64
from ..ir import ArithmeticFault, InvalidIR, Tensor, TensorType
from ..ir.types import integer

from .plan import Plan
from .storage import _check
from .traffic import Exceeded


@dataclass(frozen=True, slots=True)
class Difference:
    """Checkpoint byte and numerical comparisons in logical C order."""

    reference_trace: str
    actual_trace: str
    tolerance: rv64.Tolerance
    comparisons: tuple[rv64.Comparison, ...]
    transferred: int
    chunks_per_side: int

    @property
    def exact(self):
        return all(item.exact for item in self.comparisons)

    @property
    def passed(self):
        return all(item.passed for item in self.comparisons)

    def require(self):
        if not self.passed:
            raise rv64.Mismatch(self.comparisons)
        return self

    def describe(self):
        return {
            "reference_trace": self.reference_trace,
            "actual_trace": self.actual_trace,
            "passed": self.passed,
            "raw_exact": self.exact,
            "transferred": self.transferred,
            "chunks_per_side": self.chunks_per_side,
            "tolerance": asdict(self.tolerance),
            "comparisons": [item.describe() for item in self.comparisons],
        }


def _coordinate(shape, ordinal):
    point = []
    for extent in reversed(shape):
        ordinal, i = divmod(ordinal, extent)
        point.append(i)
    return tuple(reversed(point))


def _finite(spec, data, name):
    # Even equal corrupt payloads must fail to meet the producer's
    # finite-output contract. Scan each chunk in bounded mask blocks.
    import numpy as np

    value = Tensor(spec, data)
    values = value.array()
    for i in range(0, values.size, 65536):
        if not np.isfinite(values[i:i+65536]).all():
            raise ArithmeticFault(f"{name}: nonfinite result payload")
    return value


def _compare(reference, actual, port, tolerance, size):
    left = reference.chunks(port.name, chunk_bytes=size)
    right = actual.chunks(port.name, chunk_bytes=size)
    a = hashlib.sha256()
    b = hashlib.sha256()
    offset = different = errors = 0
    max_abs = max_rel = 0.
    first = None
    for source, observed in zip(left, right, strict=True):
        a.update(source)
        b.update(observed)
        spec = TensorType((len(source)//4,), "fp32")
        comparison = rv64.compare_tensor(
            port.name, _finite(spec, source, port.name), _finite(spec, observed, port.name), tolerance,
        )
        different += comparison.different_bits
        errors += comparison.unacceptable
        max_abs = max(max_abs, comparison.max_absolute_finite)
        max_rel = max(max_rel, comparison.max_relative_nonzero_finite)
        if first is None and comparison.first_mismatch is not None:
            first = _coordinate(port.type.shape, offset+comparison.first_mismatch[0])
        offset += spec.numel
    if offset != port.type.numel:
        raise InvalidIR(f"inconsistent comparison length for {port.name}")
    return rv64.Comparison(port.name, a.hexdigest(), b.hexdigest(), offset, different, errors,
                           first, max_abs, max_rel)


def _identify(checkpoint, plan):
    _check(checkpoint, plan.outputs)
    if checkpoint.metadata.get("aigpu.stream.plan") != plan.digest():
        raise InvalidIR("checkpoint does not match the specified stream plan")
    trace = checkpoint.metadata.get("aigpu.stream.trace", "")
    if not re.fullmatch("[0-9a-f]{64}", trace):
        raise InvalidIR("checkpoint lacks a valid stream trace")
    return trace


def compare(plan, reference, actual, *, against=None, tolerance=rv64.Tolerance(),
            chunk_bytes=4 << 20, max_bytes=1 << 40, max_chunks=1 << 22):
    """Compare two results from the same equation under possibly different plans.

    The left checkpoint supplies relative tolerance denominators. Neither
    run is itself verified by this comparison. Use independent ground truth
    for claims about model correctness.
    """
    if against is None:
        against = plan
    if type(plan) is not Plan or type(against) is not Plan or type(tolerance) is not rv64.Tolerance:
        raise InvalidIR("expected plans and comparison tolerance")
    if plan.equation != against.equation or plan.gradients != against.gradients:
        raise InvalidIR("plans must have the same equation and derivative outputs")
    integer(chunk_bytes, "comparison chunk bytes", 4, 1 << 30)
    integer(max_bytes, "comparison bytes", 0, 1 << 42)
    integer(max_chunks, "comparison chunks", 1, 1 << 34)
    size = (chunk_bytes//4)*4
    transferred = 2*sum(p.type.nbytes for p in plan.outputs)
    count = sum((p.type.nbytes-1)//size+1 for p in plan.outputs)
    if transferred > max_bytes:
        raise Exceeded("comparison bytes", transferred, max_bytes)
    if count > max_chunks:
        raise Exceeded("comparison chunks per operand", count, max_chunks)
    io = WeightLimits(max_read=size)
    with open_weights(reference, limits=io) as left, open_weights(actual, limits=io) as right:
        a = _identify(left, against)
        b = _identify(right, plan)
        comparisons = tuple(_compare(left, right, p, tolerance, size) for p in plan.outputs)
    return Difference(a, b, tolerance, comparisons, transferred, count)
