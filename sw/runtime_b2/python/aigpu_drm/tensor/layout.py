# SPDX-License-Identifier: Apache-2.0
"""Finite affine tensor views with byte offsets relative to an owned DRM region."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod

from .._base import bounded, number
from .scalar import Scalar

MAX_RANK = 16
MAX_DIM = (1 << 31) - 1
MAX_ADDRESS = (1 << 63) - 1


def _integer(value, name):
    return number(value, name, MAX_ADDRESS, -MAX_ADDRESS)


def _axis(value, rank):
    axis = number(value, "axis", rank - 1, -rank)
    return axis + rank if axis < 0 else axis


def _dimensions(shape):
    return tuple(number(d, "extent", MAX_DIM, 1) for d in bounded(shape, MAX_RANK))


def _packed(shape, itemsize):
    total = itemsize
    result = []
    for extent in reversed(shape):
        result.append(total)
        total *= extent
    if total > MAX_ADDRESS:
        raise ValueError("tensor byte count overflows signed 64 bits")
    return tuple(reversed(result))


def _expanded(index, rank):
    """Expand implicit full slices, without treating boolean values as indices."""
    keys = index if isinstance(index, tuple) else (index,)
    if len(keys) > rank + MAX_RANK + 1:
        raise IndexError("too many tensor indices")
    fill = rank - sum(key is not Ellipsis and key is not None for key in keys)
    if fill < 0:
        raise IndexError("too many tensor indices")
    positions = [i for i, key in enumerate(keys) if key is Ellipsis]
    if len(positions) > 1:
        raise IndexError("multiple ellipses in tensor index")
    position = positions[0] if positions else len(keys)
    return keys[:position] + (slice(None),) * fill + keys[position+1:]


def _slice(key, length):
    def endpoint(value):
        return None if value is None else _integer(value, "slice endpoint")

    step = endpoint(key.step)
    start, stop, step = slice(endpoint(key.start), endpoint(key.stop), step).indices(length)
    count = len(range(start, stop, step))
    if not count:
        raise ValueError("empty tensor views are not representable")
    return start, count, step


@dataclass(frozen=True, slots=True, init=False)
class Layout:
    """A logical scalar or positive shape with signed, element-aligned byte strides.

    Offsets and strides use bytes, including for bit transfers. The leftmost
    address may precede offset when a view traverses a reversed dimension.
    """

    scalar: Scalar
    shape: tuple[int, ...]
    strides: tuple[int, ...]
    offset: int

    def __init__(self, shape, dtype, *, strides=None, offset=0):
        kind = Scalar.parse(dtype)
        dims = _dimensions(shape)
        packed = _packed(dims, kind.width)
        if strides is None:
            steps = packed
        else:
            steps = tuple(_integer(s, "stride") for s in bounded(strides, len(dims)))
            if len(steps) != len(dims):
                raise ValueError("expected one byte stride per dimension")
        start = number(offset, "offset", MAX_ADDRESS)
        if any(step % kind.width for step in (*steps, start)):
            raise ValueError("byte strides and offset must be element aligned")
        object.__setattr__(self, "scalar", kind)
        object.__setattr__(self, "shape", dims)
        object.__setattr__(self, "strides", steps)
        object.__setattr__(self, "offset", start)
        low, high = self.bounds
        if low < 0 or high > MAX_ADDRESS:
            raise ValueError("tensor byte interval leaves the signed address range")

    @property
    def rank(self):
        return len(self.shape)

    @property
    def dtype(self):
        return self.scalar.dtype

    @property
    def size(self):
        return prod(self.shape)

    @property
    def nbytes(self):
        return self.size * self.scalar.width

    @property
    def bounds(self):
        """Smallest half-open byte range containing all addressed elements."""
        low = high = self.offset
        for size, stride in zip(self.shape, self.strides):
            delta = (size - 1) * stride
            if delta < 0:
                low += delta
            else:
                high += delta
        return low, high + self.scalar.width

    @property
    def span(self):
        first, end = self.bounds
        return end - first

    @property
    def contiguous(self):
        """Row-major, ignoring singleton axes."""
        step = self.scalar.width
        for size, stride in reversed(tuple(zip(self.shape, self.strides))):
            if size > 1 and stride != step:
                return False
            step *= size
        return True

    @property
    def unique(self):
        """Conservative non-alias proof for writes.

        Grow an interval in order of increasing absolute stride. An axis
        is admissible when its shifted copies of this interval are disjoint.
        Some injective, interleaved layouts fail this sufficient condition.
        """
        width = self.scalar.width
        for step, extent in self._ordered():
            if step < width:
                return False
            width += step * (extent - 1)
        return True

    @property
    def dense(self):
        """True if elements tile one byte interval in any orientation."""
        return self.unique and self.nbytes == self.span

    def _ordered(self):
        return sorted((abs(step), size) for size, step in zip(self.shape, self.strides) if size > 1)

    def address(self, indices):
        """Address of one logical element. Negative indices count from the end."""
        point = bounded(indices, self.rank)
        if len(point) != self.rank:
            raise IndexError("wrong tensor index rank")
        at = self.offset
        for size, step, index in zip(self.shape, self.strides, point):
            value = number(index, "index", size - 1, -size)
            at += (value + size if value < 0 else value) * step
        return at

    def __getitem__(self, index):
        """Apply basic integer, slice, ellipsis and new-axis indexing."""
        shape = []
        strides = []
        at = self.offset
        source = iter(zip(self.shape, self.strides))
        for key in _expanded(index, self.rank):
            if key is None:
                shape.append(1)
                strides.append(0)
                continue
            size, stride = next(source)
            if isinstance(key, slice):
                start, count, step = _slice(key, size)
                at += stride * start
                shape.append(count)
                strides.append(0 if count == 1 else stride * step)
            else:
                i = number(key, "index", size - 1, -size)
                at += (i + size if i < 0 else i) * stride
        return Layout(shape, self.scalar, strides=strides, offset=at)

    def transpose(self, axes=None):
        """Permute axes, reversing their order when axes is omitted."""
        if axes is None:
            axes = reversed(range(self.rank))
        order = tuple(_axis(a, self.rank) for a in bounded(axes, self.rank))
        if len(set(order)) != self.rank:
            raise ValueError("expected an axis permutation")
        return Layout((self.shape[a] for a in order), self.scalar,
                      strides=(self.strides[a] for a in order), offset=self.offset)

    def moveaxis(self, source, destination):
        order = list(range(self.rank))
        old = _axis(source, self.rank)
        order.insert(_axis(destination, self.rank), order.pop(old))
        return self.transpose(order)

    def flip(self, *axes):
        """Reverse selected axes, or all axes if none are supplied."""
        keys = [slice(None)] * self.rank
        for axis in axes or tuple(range(self.rank)):
            index = _axis(axis, self.rank)
            if keys[index].step is not None:
                raise ValueError("repeated flip axis")
            keys[index] = slice(None, None, -1)
        return self[tuple(keys)]

    def broadcast_to(self, shape):
        """Expand singleton or leading axes by repeating their addresses."""
        target = _dimensions(shape)
        padding = len(target) - self.rank
        if padding < 0:
            raise ValueError("broadcast cannot reduce rank")
        steps = [0] * padding
        for src, dst, step in zip(self.shape, target[padding:], self.strides):
            if src != 1 and src != dst:
                raise ValueError(f"cannot broadcast dimension {src} to {dst}")
            steps.append(step if src == dst else 0)
        return Layout(target, self.scalar, strides=steps, offset=self.offset)

    def reshape(self, shape):
        """Reshape a contiguous view in C order. One extent may be -1."""
        if not self.contiguous:
            raise ValueError("reshape requires a C-contiguous source")
        sizes = [number(d, "extent", MAX_DIM, -1) for d in bounded(shape, MAX_RANK)]
        if 0 in sizes or sizes.count(-1) > 1:
            raise ValueError("reshape requires positive sizes and at most one inferred axis")
        if -1 in sizes:
            sizes[sizes.index(-1)] = self.size // -prod(sizes)
        if prod(sizes) != self.size:
            raise ValueError("reshape would change element count")
        return Layout(sizes, self.scalar, offset=self.offset)

    def diagonal(self, offset=0, axis1=-2, axis2=-1):
        """Remove two axes and append their selected diagonal as the final axis."""
        i, j = _axis(axis1, self.rank), _axis(axis2, self.rank)
        if i == j:
            raise ValueError("diagonal requires two different axes")
        delta = _integer(offset, "diagonal offset")
        row = max(0, -delta)
        col = max(0, delta)
        size = min(self.shape[i] - row, self.shape[j] - col)
        if size < 1:
            raise ValueError("selected diagonal is empty")
        free = tuple(k for k in range(self.rank) if k not in (i, j))
        at = self.offset + row * self.strides[i] + col * self.strides[j]
        dims = tuple(self.shape[k] for k in free) + (size,)
        step = self.strides[i] + self.strides[j] if size > 1 else 0
        steps = tuple(self.strides[k] for k in free) + (step,)
        return Layout(dims, self.scalar, strides=steps, offset=at)

    def unfold(self, axis, size, *, step=1, dilation=1):
        """Append sliding windows along one axis, dropping the incomplete tail."""
        index = _axis(axis, self.rank)
        count = number(size, "window size", MAX_DIM, 1)
        advance = number(step, "step", MAX_DIM, 1)
        gap = number(dilation, "dilation", MAX_DIM, 1)
        available = self.shape[index] - 1 - (count - 1) * gap
        if available < 0:
            raise ValueError("window exceeds axis")
        shape = [*self.shape, count]
        shape[index] = available // advance + 1
        stride = self.strides[index]
        strides = [*self.strides, stride * gap if count > 1 else 0]
        strides[index] = stride * advance if shape[index] > 1 else 0
        return Layout(shape, self.scalar, strides=strides, offset=self.offset)

    def split(self, axis, sizes):
        """Partition into exactly covering positive extents."""
        i = _axis(axis, self.rank)
        widths = tuple(number(n, "part width", MAX_DIM, 1) for n in bounded(sizes, 65536))
        if sum(widths) != self.shape[i]:
            raise ValueError("split widths must cover the entire axis")
        result = []
        start = 0
        for width in widths:
            result.append(self[(slice(None),) * i + (slice(start, start + width),)])
            start += width
        return tuple(result)
