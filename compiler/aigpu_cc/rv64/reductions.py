# SPDX-License-Identifier: Apache-2.0
"""Static reduction nests, ordered scans and stable top-k selection."""

from __future__ import annotations

import math

from ..ir import DType, InvalidIR, Node, Tensor
from ..ir.tensor import storage_dtype
from .emit import Kernel, axis_coordinates, calculation_type, coordinates, dimensions_product


def ordered_fold(node: Node, source: Tensor) -> Tensor:
    """Run emitted floating sum or mean order in bounded windows.

    A convolution's bias adjoint is a scalar reduction over batch and
    two non-contiguous spatial axes. NumPy sum may change its reduction
    tree with the operand strides. Preserve the previous binary32 carry
    across windows instead, including the device's initial +0.
    """
    import numpy as np

    if (type(node) is not Node or node.kind not in ("sum", "mean") or len(node.inputs) != 1
            or type(source) is not Tensor
            or not source.type.dtype.floating or node.checked({node.inputs[0]: source.type}) != node):
        raise InvalidIR("expected a canonical floating sum or mean and its operand")
    spec = source.type
    axes = node.options["axes"]
    free = tuple(i for i in range(spec.rank) if i not in axes)
    steps = math.prod(spec.shape[i] for i in axes)
    strides = spec.strides

    def offsets(indices, first, length):
        flat = np.arange(first, first+length, dtype=np.int64)
        output = np.zeros(length, dtype=np.int64)
        for axis in reversed(indices):
            flat, position = divmod(flat, spec.shape[axis])
            output += position*strides[axis]
        return output

    raw = np.frombuffer(source.data, dtype=storage_dtype(spec.dtype))
    totals = np.zeros(node.type.numel, dtype=np.float32)
    block = 65536
    lines = max(1, block//(steps+1))
    depth = max(1, block//lines-1)
    with np.errstate(invalid="ignore", over="ignore", under="ignore"):
        for first in range(0, len(totals), lines):
            current = totals[first:first+lines]
            base = offsets(free, first, len(current))
            carry = np.empty((len(current), min(steps, depth)+1), dtype=np.float32)
            for j in range(0, steps, depth):
                size = min(depth, steps-j)
                indices = base[:, None]+offsets(axes, j, size)
                values = raw[indices]
                if spec.dtype is DType.BF16:
                    values = (values.astype("<u4") << 16).view("<f4")
                sums = carry[:, :size+1]
                sums[:, 0] = current
                sums[:, 1:] = values
                np.add.accumulate(sums, axis=1, out=sums)
                current[:] = sums[:, -1]
        if node.kind == "mean":
            totals /= np.float32(steps)
    return Tensor.from_array(totals.reshape(node.type.shape), node.type)


def _scan(k: Kernel):
    axis = k.opts["axis"]
    width = k.shape[axis]
    reverse = k.opts["reverse"]
    exclusive = k.opts["exclusive"]
    batch = k.shape[:axis]+k.shape[axis+1:]
    initial = k.values[2].read(coordinates(batch), broadcast=batch) if len(k.values) == 3 else "0"
    k.line(f"{calculation_type(k.dtype)} running = {initial};")
    with k.loop("step", width):
        position = f"({width-1}u - step)" if reverse else "step"
        index = axis_coordinates(k.shape, axis, position)
        if k.kind == "segmented_sum":
            head = k.values[1].read(index, broadcast=k.shape)
            k.line(f"if ({head}) running = 0;")
        if exclusive:
            k.store("running", index)
        k.line(f"running += {k.values[0].read(index)};")
        if not exclusive:
            k.store("running", index)


def _topk(k: Kernel):
    source = k.values[0]
    axis = k.opts["axis"]
    width = source.spec.shape[axis]
    largest = k.opts["largest"]
    better = ">" if largest else "<"
    worse = "<" if largest else ">"
    scalar = calculation_type(source.spec.dtype)
    k.line(f"{scalar} previous = 0;")
    k.line("uint32_t previous_index = 0;")
    # Select the next pair in (ordered value, original index) order on each
    # scan. This avoids sorting scratch and preserves the first index on ties.
    with k.loop("rank", k.opts["k"]):
        k.line(f"{scalar} best = 0;")
        k.line("uint32_t best_index = 0;")
        k.line("bool found = false;")
        with k.loop("j", width):
            index = axis_coordinates(k.shape, axis, "j")
            k.let("candidate", source.read(index))
            if source.spec.dtype.floating:
                with k.scope("if (nan32(candidate))"):
                    k.line("fail(done, item, Fault::unordered);")
            k.let("after", f"rank == 0 || candidate {worse} previous || "
                  "(candidate == previous && j > previous_index)")
            with k.scope(f"if (after && (!found || candidate {better} best))"):
                k.line("best = candidate;")
                k.line("best_index = j;")
                k.line("found = true;")
        with k.scope("if (!found)"):
            k.line("fail(done, item, Fault::unordered);")
        k.store("best_index", axis_coordinates(k.shape, axis, "rank"))
        k.line("previous_index = best_index;")
        k.line("previous = best;")


def _arg_extreme(k: Kernel):
    source = k.values[0]
    axis = k.opts["axis"]
    width = source.spec.shape[axis]
    better = ">" if k.kind == "argmax" else "<"
    compare = f"candidate {better} best"
    if source.spec.dtype.floating:
        # NumPy returns the first NaN even in an otherwise ordered row.
        compare = f"({compare}) || (!nan32(best) && nan32(candidate))"
    first = axis_coordinates(source.spec.shape, axis, "0u")
    k.line(f"auto best = {source.read(first)};")
    k.line("uint32_t chosen = 0;")
    with k.scope(f"for (uint32_t j = 1; j < {width}u; ++j)"):
        index = axis_coordinates(source.spec.shape, axis, "j")
        k.let("candidate", source.read(index))
        with k.scope(f"if ({compare})"):
            k.line("best = candidate;")
            k.line("chosen = j;")
    k.store("chosen")


def _multi_axis_indices(k: Kernel):
    source = k.values[0]
    axes = k.opts["axes"]
    extents = tuple(source.spec.shape[i] for i in axes)
    free = iter(coordinates(tuple(d for i, d in enumerate(source.spec.shape) if i not in axes)))
    reduced = iter(coordinates(extents, "j"))
    # Singleton kept axes do not participate in the flattened output index.
    index = tuple(next(reduced if i in axes else free) for i in range(source.spec.rank))
    return dimensions_product(extents), source.read(index)


def _variance(k: Kernel, count: int, expression: str):
    k.line("float sum = 0;")
    with k.loop("j", count):
        k.line(f"sum += {expression};")
    k.let("mean", f"sum / float({count}u)")
    k.line("float variance = 0;")
    with k.loop("j", count):
        k.let("deviation", f"{expression} - mean")
        k.line("variance += deviation * deviation;")
    k.store(f"variance / float({count - k.opts['correction']}u)")


def _logsumexp(k: Kernel, count: int, expression: str):
    k.line("float peak = -INFINITY;")
    with k.loop("j", count):
        k.line(f"peak = greater(peak, {expression});")
    k.let("shift", "finite32(peak) ? peak : 0.0f")
    k.line("float normalizer = 0;")
    with k.loop("j", count):
        k.line(f"normalizer += expf({expression} - shift);")
    k.store("logf(normalizer) + shift")


def reduction(k: Kernel):
    kind = k.kind
    if kind in ("cumsum", "segmented_sum"):
        _scan(k)
        return
    if kind == "topk_indices":
        _topk(k)
        return
    if kind in ("argmax", "argmin"):
        _arg_extreme(k)
        return
    count, expression = _multi_axis_indices(k)
    if kind == "variance":
        _variance(k, count, expression)
        return
    if kind == "logsumexp":
        _logsumexp(k, count, expression)
        return
    if kind in ("sum", "mean"):
        initial = "0"
        combine = f"acc += {expression};"
    elif kind in ("max", "min"):
        positive = kind == "min"
        if k.dtype.floating:
            initial = "INFINITY" if positive else "-INFINITY"
        else:
            initial = str(k.dtype.bounds[int(positive)])
        comparator = "lesser" if positive else "greater"
        combine = f"acc = {comparator}(acc, {expression});"
    elif kind in ("any", "all"):
        initial = "true" if kind == "all" else "false"
        operator = "&&" if kind == "all" else "||"
        combine = f"acc = acc {operator} {expression};"
    else:
        raise InvalidIR(f"{kind}: unsupported reduction")
    k.line(f"{calculation_type(k.dtype)} acc = {initial};")
    with k.loop("j", count):
        k.line(combine)
    k.store(f"acc / float({count}u)" if kind == "mean" else "acc")
