# SPDX-License-Identifier: Apache-2.0
"""Lower diagonals, private sums and broadcast contractions without an output × K tensor."""

from __future__ import annotations

import math

from ...ir import DType, InvalidIR, Layout
from ...ir.types import MAX_DIM, MAX_RANK

from .equation import Equation, Term
from .recipe import Matrix, Precision, Recipe, Writer


def _diagonal(writer, key, source: Term, label):
    """Collapse a maximal group of equal axes using one strided gather.

    A diagonal of a contiguous n-by-...-by-n cube addresses a geometric
    series with stride (n ** k - 1) / (n - 1). If the flattened cube
    exceeds a TensorIR dimension, repeat with smaller groups.
    """
    n = source.size(label)
    labels = source.labels
    while labels.count(label) > 1:
        positions = [i for i, k in enumerate(labels) if k == label]
        axis = positions[0]
        count = 1
        size = n
        while count < len(positions) and size*n <= MAX_DIM:
            count += 1
            size *= n
        if count == 1:
            raise InvalidIR(f"diagonal {label!r} cannot be addressed by an i32 gather")
        group = tuple(positions[:count])
        permutation = tuple(range(axis))+group+tuple(
            i for i in range(axis+1, len(labels)) if i not in group)
        key = writer.transpose(key, permutation)
        shape = writer.values[key].shape
        key = writer.reshape(key, shape[:axis]+(size,)+shape[axis+count:])
        if size != 1:
            indices = writer.apply("arange", stop=size, step=(size-1)//(n-1))
            key = writer.apply("gather", key, indices, axis=axis)
        labels = tuple(k for i, k in enumerate(labels) if i not in group[1:])
    return key, Term(labels, writer.values[key])


def operand(equation: Equation, index: int) -> Recipe:
    source = equation.terms[index]
    writer = Writer(source.type)
    key = 0
    for label in source.diagonal:
        key, source = _diagonal(writer, key, source, label)
    target = equation.boundary(1 << index)
    labels = source.labels
    removed = tuple(k for k in labels if k not in target)
    if removed:
        axes = tuple(labels.index(k) for k in removed)
        key = writer.apply("sum", key, axes=axes)
        labels = tuple(k for k in labels if k in target)
    # Keep an input's matrix orientation available to the consumer.
    # Binary results and the final result use the canonical order.
    if equation.full == 1:
        key = writer.order(key, labels, target)
        key = writer.cast(key, DType.FP32)
        if writer.values[key].layout != Layout.ROW:
            key = writer.apply("relayout", key, layout=Layout.ROW)
        labels = target
    return writer.finish(key, (False,), labels, removed)


def _align(writer, key, term, target):
    """Insert singleton axes for a broadcast pointwise product."""
    order = tuple(k for k in target if k in term.labels)
    key = writer.order(key, term.labels, order)
    key = writer.cast(key, DType.FP32)
    return writer.reshape(key, tuple(term.size(k) if k in term.labels else 1 for k in target))


def _groups(a: Term, b: Term, target, precision):
    shared = tuple(k for k in a.labels if k in b.labels)
    batch = tuple(k for k in target if k in shared)
    inner = tuple(k for k in shared if k not in target)
    if not inner:
        return None
    rows = tuple(k for k in target if k not in b.labels)
    columns = tuple(k for k in target if k not in a.labels)

    def joint(labels):
        return math.prod(max(a.size(k), b.size(k)) for k in labels)

    return Matrix(batch, rows, columns, inner, joint(batch), math.prod(a.shape(rows)),
                  math.prod(b.shape(columns)), joint(inner),
                  precision.choose(a.type.dtype, b.type.dtype))


def _matrix(writer, key, source: Term, other: Term, group: Matrix, left: bool):
    """Flatten the free and reduced axes into a rank-2 or batched matrix.

    Keep separate batch axes when possible to let matmul broadcast
    its operands. Flatten batch axes only to avoid a rank violation.
    A reversed final pair of groups can use a matmul transpose flag.
    """
    axes = group.rows if left else group.columns
    main, second = (axes, group.inner) if left else (group.inner, axes)
    first, last = (group.m, group.k) if left else (group.k, group.n)
    reverse = bool(main and second and source.labels == group.batch+second+main)
    if reverse:
        first, last = last, first
        main, second = second, main
    order = group.batch+main+second
    key = writer.order(key, source.labels, order)
    flatten = len(group.batch) > MAX_RANK-2

    def size(label):
        n = source.size(label)
        if label in group.inner or flatten and label in group.batch:
            return max(n, other.size(label))
        return n

    # Cast before expanding singleton dimensions so rounding, including
    # any requested reduced precision, applies once to each source value.
    key = writer.cast(key, group.dtype)
    key = writer.broadcast(key, tuple(size(k) for k in order))
    batch = (group.b,) if flatten else source.shape(group.batch)
    key = writer.reshape(key, batch+(first, last))
    return key, reverse


def _multiply(writer, a, b, target, group):
    left, ta = _matrix(writer, 0, a, b, group, True)
    right, tb = _matrix(writer, 1, b, a, group, False)
    product = writer.apply("matmul", left, right, transpose_a=ta, transpose_b=tb)
    shared = tuple(max(a.size(k), b.size(k)) for k in group.batch)
    shape = shared+a.shape(group.rows)+b.shape(group.columns)
    product = writer.reshape(product, shape)
    return writer.order(product, group.batch+group.rows+group.columns, target)


def contract(target, left: Recipe, right: Recipe, precision: Precision) -> Recipe:
    """Compile a pair of canonical subset results and price their local work."""
    a, b = left.output, right.output
    owned = (left.cost.retained > 0, right.cost.retained > 0)
    writer = Writer(a.type, b.type)
    group = _groups(a, b, target, precision)
    if group is None:
        x = _align(writer, 0, a, target)
        y = _align(writer, 1, b, target)
        key = writer.apply("mul", x, y)
        return writer.finish(key, owned, target, ())
    key = _multiply(writer, a, b, target, group)
    return writer.finish(key, owned, target, group.inner, group)
