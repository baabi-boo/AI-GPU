# SPDX-License-Identifier: Apache-2.0
"""Small CPU oracle for row-major spatial operators and checked C outputs."""

from __future__ import annotations

import ctypes as c
from itertools import product
from math import prod

from reference_sequence import F32, Handle, Protocol, U32, case, library, ok

ZERO, EDGE, REFLECT, CIRCULAR = range(4)


def coords(shape):
    return product(*(range(n) for n in shape))


def flatten(shape, position):
    index = 0
    for n, p in zip(shape, position, strict=True):
        case.assertTrue(0 <= p < n)
        index = index*n + p
    return index


def offset(batch, channel, site, channels, shape, last):
    spatial = prod(shape)
    if last:
        return (batch*spatial + site)*channels + channel
    return (batch*channels + channel)*spatial + site


def mapped(point, extent, mode):
    if 0 <= point < extent:
        return point
    if mode == ZERO:
        return None
    if mode == EDGE:
        return min(max(0, point), extent - 1)
    if mode == CIRCULAR:
        return point % extent
    case.assertEqual(mode, REFLECT)
    period = 2*(extent - 1)
    return min(point % period, -point % period)


class Window(c.Structure):
    _fields_ = [("rank", U32), ("boundary", U32)] + [(key, U32 * 3) for key in (
        "input", "kernel", "stride", "dilation", "before", "after", "output_padding",
    )] + [("reserved", U32)]

    @classmethod
    def make(cls, shape, kernel, *, before=(), after=(), stride=(), dilation=(), extra=(), mode=ZERO):
        ones = (1,) * len(shape)
        vectors = (shape, kernel, stride or ones, dilation or ones, before, after, extra)
        return cls(len(shape), mode, *((U32*3)(*values) for values in vectors), 0)

    @property
    def taps(self):
        return tuple(self.kernel[:self.rank])

    @property
    def image(self):
        return tuple(self.input[:self.rank])

    def result(self, transpose):
        shape = []
        for axis, size in enumerate(self.image):
            span = 1 + (self.kernel[axis] - 1)*self.dilation[axis]
            pad = self.before[axis] + self.after[axis]
            step = self.stride[axis]
            if transpose:
                n = (size - 1)*step + span - pad + self.output_padding[axis]
            else:
                n = len(range(0, size + pad - span + 1, step))
            case.assertGreater(n, 0)
            shape.append(n)
        return tuple(shape)

    def samples(self, transpose):
        """Enumerate source and target flat sites for each unrolled coefficient."""
        out = self.result(transpose)
        left, right = (out, self.image) if transpose else (self.image, out)
        for r, site in enumerate(coords(right)):
            for k, kernel in enumerate(coords(self.taps)):
                source = []
                for axis, n in enumerate(left):
                    raw = site[axis]*self.stride[axis] + kernel[axis]*self.dilation[axis]
                    source.append(mapped(raw - self.before[axis], n, self.boundary))
                if None not in source:
                    j = flatten(left, source)
                    yield (r, j, k) if transpose else (j, r, k)


class Planes(Protocol):
    """Reuse the checked sequence staging and rollback protocol for one output."""

    def __init__(self, path, prefix, shape, count, sizes, image=None, *, masks=("enabled",)):
        class Buffers(c.Structure):
            _fields_ = [("inputs", Handle * count)] + [(name, Handle) for name in (
                "upstream", *masks, "result",
            )] + [("derivatives", Handle * count)]

        self.lib = library(path)
        self.image = image
        self.masks = masks
        self.handle = Handle()
        self.count = count
        self.buffers = Buffers
        self.counts = sizes
        self.requirements = getattr(self.lib, prefix + "_requirements")
        self.host = getattr(self.lib, prefix + "_host")
        self.device = getattr(self.lib, prefix + "_run")
        self.requirements.argtypes = [c.POINTER(shape), c.POINTER(sizes)]
        jobs = [c.POINTER(shape), c.POINTER(Buffers)]
        self.host.argtypes = [*jobs, U32]
        self.device.argtypes = [Handle, *jobs]
        for fn in (self.requirements, self.host, self.device):
            fn.restype = c.c_int32

    def plan(self, shape):
        info = self.counts()
        ok(self.lib, self.requirements(shape, info))
        return info


def uniform(generator, count):
    return [F32(generator.uniform(-.75, .75)).value for _ in range(count)]
