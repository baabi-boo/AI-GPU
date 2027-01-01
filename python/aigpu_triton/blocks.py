# SPDX-License-Identifier: Apache-2.0
"""Block transformations, scans and reductions that preserve the program axis."""

from __future__ import annotations

import numpy as np

from aigpu_cc import DType, TensorType
from aigpu_cc.ir.shape import infer_reshape
from aigpu_cc.ir.types import axis_index, broadcast_shape, shape_tuple

from .contracts import axes, dtype, flag, positive, require
from .emitter import Emitter, Value, kind_of, promote, shape_of
from .index import Index, Indices, is_static, selectors, subshape
from .pointer import Pointer


def _permutation(values: tuple, rank: int) -> tuple[int, ...]:
    if len(values) == 1 and type(values[0]) is tuple:
        values = values[0]
    if not values:
        require(rank >= 2, "transpose needs at least two axes")
        return (*range(rank - 2), rank - 1, rank - 2)
    order = axes(values, rank, "permutation", ordered=True)
    require(len(order) == rank, f"expected a permutation of {rank} axes")
    return order


def _dimensions(values, rest=()) -> tuple[int, ...]:
    if type(values) is tuple:
        require(not rest, "expected one shape tuple or a sequence of dimensions")
        return values
    return (values, *rest)


class Blocks:
    def __init__(self, emit: Emitter, idx: Indices):
        self.e = emit
        self.idx = idx
        self.budget = emit.budget

    def subscript(self, value, index):
        if type(value) is tuple:
            if type(index) is int:
                require(-len(value) <= index < len(value), "compile-time tuple index out of range")
                return value[index]
            require(type(index) is slice, "expected an integer or slice for a tuple")
            require(all(x is None or type(x) is int for x in (index.start, index.stop, index.step)),
                    "tuple slice requires compile-time bounds")
            require(index.step != 0, "tuple slice cannot have step zero")
            return value[index]
        if type(value) is Pointer:
            return value.slice(index, self.idx)
        if type(value) is Index:
            return value.slice(index, self.budget)
        require(type(value) is Value, "expected a tuple or a block for subscripting")
        items = selectors(value.shape, index)
        shape = self.budget.block(subshape(items))
        spans = [slice(0, self.e.programs, 1)]
        for item in items:
            if item is not None:
                spans.append(item if type(item) is slice else slice(item, item + 1, 1))
        source = self.e.type(value.name)
        name = value.name
        if any((s.start, s.stop, s.step) != (0, size, 1) for s, size in zip(spans, source.shape)):
            name = self.e.operation("slice", name, starts=tuple(s.start for s in spans),
                                    ends=tuple(s.stop for s in spans), steps=tuple(s.step for s in spans))
        return self.e.value(self.e.reshape(name, shape))

    def reshape(self, value, shape, *dims):
        target = _dimensions(shape, dims)
        require(all(type(item) is int and (item > 0 or item == -1) for item in target),
                "reshape dimensions must be positive integers or -1")
        source = TensorType(shape_of(value), kind_of(value))
        shape = infer_reshape(source, target)
        if type(value) is Index:
            return value.reshape(shape, self.budget)
        full = self.budget.block(shape)
        return self.e.value(self.e.reshape(self.e.as_value(value).name, full))

    def transpose(self, value, *dimensions):
        order = _permutation(dimensions, len(shape_of(value)))
        if type(value) is Index:
            return value.transpose(order, self.budget)
        actual = (0, *(axis + 1 for axis in order))
        return self.e.elementwise("transpose", self.e.as_value(value), axes=actual)

    def broadcast_to(self, value, shape, *dims):
        shape = shape_tuple(_dimensions(shape, dims))
        if is_static(value):
            return self.idx.expand(value, shape)
        return self.e.distribute(value, shape)

    def broadcast(self, left, right):
        shape = broadcast_shape(shape_of(left), shape_of(right))
        return self.broadcast_to(left, shape), self.broadcast_to(right, shape)

    def expand_dims(self, value, axis):
        shape = shape_of(value)
        inserted = axes(axis, len(shape) + (len(axis) if type(axis) is tuple else 1), "expand")
        dims = list(shape)
        for index in inserted:
            dims.insert(index, 1)
        return self.reshape(value, tuple(dims))

    def squeeze(self, value, axis=None):
        shape = shape_of(value)
        removed = (tuple(i for i, n in enumerate(shape) if n == 1)
                   if axis is None else axes(axis, len(shape), "squeeze"))
        require(all(shape[i] == 1 for i in removed), "only singleton axes can be squeezed")
        return self.reshape(value, tuple(d for i, d in enumerate(shape) if i not in removed))

    def repeat(self, value, repeats, axis):
        shape = shape_of(value)
        index = axis_index(axis, len(shape))
        count = positive(repeats, "repeats")
        result = (*shape[:index], shape[index] * count, *shape[index + 1:])
        if type(value) is Index:
            self.budget.index(result)
            return Index(np.repeat(value.data, count, axis=index + 1))
        self.budget.block(result)
        return self.e.elementwise("repeat", self.e.as_value(value), axis=index + 1, count=count)

    def flip(self, value, dim):
        order = axes(dim, len(shape_of(value)), "flip")
        require(order, "flip requires a block dimension")
        if type(value) is Index:
            self.budget.index(value.shape)
            return Index(np.flip(value.data, axis=tuple(i + 1 for i in order)))
        return self.e.elementwise("reverse", self.e.as_value(value), axes=tuple(i + 1 for i in order))

    def combine(self, values, axis, *, stack: bool):
        require(type(values) is tuple and 1 <= len(values) <= 64, "expected one to 64 blocks")
        types = tuple(kind_of(v) for v in values)
        require(len(set(types)) == 1, "concatenation and stacking require matching dtypes")
        shapes = tuple(shape_of(value) for value in values)
        rank = len(shapes[0])
        index = axis_index(axis, rank + int(stack))
        if stack:
            require(all(shape == shapes[0] for shape in shapes), "stack operands must have equal shapes")
            result = (*shapes[0][:index], len(values), *shapes[0][index:])
            op, operation = "stack", np.stack
        else:
            dims = list(shapes[0])
            dims[index] = 0
            for shape in shapes:
                require(len(shape) == rank and all(i == index or d == dims[i] for i, d in enumerate(shape)),
                        "invalid concatenation shape")
                dims[index] += shape[index]
            result = tuple(dims)
            op, operation = "concat", np.concatenate
        if all(is_static(v) for v in values):
            self.budget.index(result)
            return Index(operation([self.idx.cast(v).data for v in values], axis=index + 1))
        self.budget.block(result)
        names = tuple(self.e.as_value(v).name for v in values)
        return self.e.value(self.e.operation(op, *names, axis=index + 1))

    def join(self, left, right):
        left, right = self.broadcast(left, right)
        if kind_of(left) != kind_of(right):
            common = promote(left, right)
            left, right = self.e.as_value(left, common), self.e.as_value(right, common)
        return self.combine((left, right), -1, stack=True)

    def split(self, value):
        shape = shape_of(value)
        require(shape and shape[-1] == 2, "split requires a trailing dimension of length two")
        prefix = (slice(None),) * (len(shape) - 1)
        return self.subscript(value, (*prefix, 0)), self.subscript(value, (*prefix, 1))

    def interleave(self, left, right):
        joined = self.join(left, right)
        require(len(joined.shape) >= 2, "interleave needs blocks of rank one or greater")
        return self.reshape(joined, (*joined.shape[:-2], joined.shape[-2] * 2))

    def full(self, shape, value, target):
        require(not shape_of(value), "full requires a scalar fill value")
        return self.e.distribute(value, shape_tuple(shape), dtype(target))

    def reduce(self, kind, value, axis=None, *, keep_dims=False, correction=None):
        keep = flag(keep_dims, "keep_dims")
        block = self.e.as_value(value)
        selected = tuple(range(block.ndim)) if axis is None else axes(axis, block.ndim, "reduction")
        require(selected, "a reduction must select one or more block axes")
        options = {"keepdims": keep}
        if kind in ("argmax", "argmin"):
            if axis is None and block.ndim != 1:
                original_rank = block.ndim
                vector = self.reshape(block, (block.numel,))
                result = self.reduce(kind, vector, axis=0)
                return self.reshape(result, (1,) * original_rank) if keep else result
            require(len(selected) == 1, "arg reductions select one axis or the whole block")
            options["axis"] = selected[0] + 1
        else:
            options["axes"] = tuple(i + 1 for i in selected)
        if correction is not None:
            require(kind == "variance", f"correction is not supported by {kind}")
            options["correction"] = correction
        return self.e.elementwise(kind, block, **options)

    def cumsum(self, value, axis=0, *, reverse=False, exclusive=False):
        block = self.e.as_value(value)
        index = axis_index(axis, block.ndim)
        return self.e.elementwise("cumsum", block, axis=index + 1, reverse=flag(reverse, "reverse"),
                                  exclusive=flag(exclusive, "exclusive"))

    def segmented_sum(self, value, heads, axis=0, *, initial=None, reverse=False, exclusive=False):
        """Reset before flagged samples, per program and per tuple of non-scan coordinates."""
        block = self.e.as_value(value)
        index = axis_index(axis, block.ndim)
        flags = self.e.as_value(heads)
        require(flags.dtype is DType.BOOL, "segmented_sum heads must be boolean")
        # Keep the implicit grid axis aligned even when a user broadcasts a
        # scalar control or one block of row seeds over several inner axes.
        inputs = [block.name, self.e.align(flags, block.ndim)]
        if initial is not None:
            seed = self.e.as_value(initial)
            require(seed.dtype is block.dtype.accumulator, "initial must have the accumulator dtype")
            inputs.append(self.e.align(seed, block.ndim-1))
        return self.e.value(self.e.operation(
            "segmented_sum", *inputs, axis=index+1, reverse=flag(reverse, "reverse"),
            exclusive=flag(exclusive, "exclusive"),
        ))

    def topk_indices(self, value, k, axis=-1, *, largest=True):
        block = self.e.as_value(value)
        index = axis_index(axis, block.ndim)
        return self.e.elementwise("topk_indices", block, axis=index + 1, k=positive(k, "k"),
                                  largest=flag(largest, "largest"))

    def take_along_axis(self, value, indices, axis=-1):
        source, offsets = self.e.as_value(value), self.e.as_value(indices)
        index = axis_index(axis, source.ndim)
        # Indices and source may have different lengths on the indexed axis.
        return self.e.value(self.e.operation("take_along_axis", source.name, offsets.name, axis=index + 1))

    def softmax(self, value, axis=-1, *, log=False):
        block = self.e.as_value(value)
        index = axis_index(axis, block.ndim)
        operation = "log_softmax" if flag(log, "log") else "softmax"
        return self.e.elementwise(operation, block, axis=index + 1)

    def normalize(self, value, axis=-1, *, epsilon=1e-5, rms=False, parameters=()):
        block = self.e.as_value(value)
        index = axis_index(axis, block.ndim)
        operation = "rms_norm" if flag(rms, "rms") else "layer_norm"
        return self.e.value(self.e.operation(operation, block.name, *parameters, axis=index + 1, epsilon=epsilon))
