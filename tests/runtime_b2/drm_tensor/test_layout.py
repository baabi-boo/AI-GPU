# SPDX-License-Identifier: Apache-2.0
"""Compare signed strides and interval unions to dense NumPy and brute force."""

import itertools
import random
import unittest

import numpy as np

from aigpu_drm.tensor import Footprint, Layout, Limits, MAX_RANK, Scalar


class Geometry(unittest.TestCase):
    def assert_same(self, actual, source):
        self.assertEqual(actual.shape, source.shape)
        self.assertEqual(actual.dtype, source.dtype)
        self.assertEqual(actual.nbytes, source.nbytes)
        self.assertEqual(actual.contiguous, source.flags.c_contiguous)
        elements = np.fromiter((actual.address(p) // source.dtype.itemsize
                                for p in np.ndindex(source.shape)), dtype=np.int64)
        np.testing.assert_array_equal(elements.reshape(source.shape), source)
        addresses = np.unique(source).size
        footprint = Footprint(actual)
        self.assertEqual(footprint.bytes, addresses * actual.scalar.width)
        self.assertEqual(footprint.unique, source.size == addresses)
        self.assertEqual(actual.bounds, (int(source.min()) * source.dtype.itemsize,
                                         (int(source.max()) + 1) * source.dtype.itemsize))

    def test_slice_axes_and_reshapes(self):
        shape = 3, 4, 5, 6
        source = np.arange(np.prod(shape), dtype="i4").reshape(shape)
        actual = Layout(shape, "int32")
        for index in (1, (-1, None, ..., 1), (...,), (None, 0, 2, slice(None, None, -1)),
                      (slice(-1, -3, -1), ..., slice(None, -2, 2)), (-1, 0, 3, -3),
                      (None, 1, None, ..., -1, None), ()):
            self.assert_same(actual[index], np.asarray(source[index]))
        for order in itertools.permutations(range(4)):
            self.assert_same(actual.transpose(order), source.transpose(order))
        self.assert_same(actual.transpose(), source.T)
        self.assert_same(actual.flip(), np.flip(source))
        self.assert_same(actual.flip(0, -2), np.flip(source, (0, -2)))
        self.assert_same(actual.moveaxis(-2, -1), np.moveaxis(source, -2, -1))
        self.assert_same(actual[1].reshape((10, -1)), source[1].reshape(10, -1))
        self.assert_same(actual[:, :1, 0].broadcast_to((2, 3, 5, 6)),
                         np.broadcast_to(source[:, :1, 0], (2, 3, 5, 6)))
        for piece, ref in zip(actual.flip(1).split(1, (1, 2, 1)), np.split(source[:, ::-1], (1, 3), 1)):
            self.assert_same(piece, ref)
        scalar = actual[0, 0, 0, 0]
        self.assertEqual((scalar.rank, scalar.nbytes, scalar.address(())), (0, 4, 0))
        self.assert_same(scalar.reshape((1, 1)), np.zeros((1, 1), dtype="i4"))
        self.assert_same(scalar.broadcast_to((3, 2)), np.broadcast_to(source[0, 0, 0, 0], (3, 2)))

    def test_windows_and_diagonals(self):
        shape = 4, 5, 13
        source = np.arange(np.prod(shape), dtype="u2").reshape(shape)[:, :, ::-1]
        actual = Layout(shape, np.uint16).flip(2)
        for axis in range(3):
            for step in range(1, 5):
                for size in (1, 2, 3):
                    ref = np.lib.stride_tricks.sliding_window_view(source, size, axis=axis)
                    slices = (slice(None),) * axis + (slice(None, None, step),)
                    self.assert_same(actual.unfold(axis, size, step=step), ref[slices])
        windows = np.lib.stride_tricks.sliding_window_view(source, 7, axis=2)
        self.assert_same(actual.unfold(-1, 3, dilation=3, step=2), windows[:, :, ::2, ::3])
        for axis1, axis2 in itertools.permutations(range(3), 2):
            for offset in (-2, 0, 1):
                self.assert_same(actual.diagonal(offset, axis1, axis2),
                                 np.diagonal(source, offset, axis1, axis2))

    def test_interval_differential(self):
        rng = random.Random(207196)
        for _ in range(700):
            rank = rng.randrange(6)
            shape = tuple(rng.randrange(1, 5) for _ in range(rank))
            stride = tuple(4 * rng.randrange(-2400, 2400) for _ in range(rank))
            base = 4 * rng.randrange(32) - sum((n-1) * min(0, s) for n, s in zip(shape, stride))
            layout = Layout(shape, np.float32, strides=stride, offset=base)
            points = {base + sum(i*s for i, s in zip(p, stride)) for p in np.ndindex(shape)}
            footprint = Footprint(layout)
            observed = {i for run in footprint.segments for i in range(run.start, run.end, 4)}
            self.assertEqual(points, observed)
            self.assertEqual(footprint.gaps, layout.span - 4*len(points))
            self.assertTrue(all(a.end < b.start for a, b in zip(footprint.segments, footprint.segments[1:])))
            self.assertTrue(not layout.unique or footprint.unique)
            self.assertEqual(layout.dense, layout.size == len(points) == layout.span//4)
            delta = rng.randrange(8192)
            pages = {(p+delta+b)//4096 for p in points for b in range(4)}
            self.assertEqual(pages, {i for x in footprint.pages(delta) for i in range(x.start, x.end)})
            for jump in (rng.randint(-200, 200)*4, 0):
                self.assertEqual(footprint.intersects(footprint, delta=jump),
                                 bool(points.intersection(p + jump for p in points)))

    def test_limits(self):
        layout = Layout((2, 3), "f4")
        for rejected in (
            lambda: Layout((0,), "f4"),
            lambda: Layout((True,), "f4"),
            lambda: Layout((np.bool_(True),), "f4"),
            lambda: Layout((1,) * (MAX_RANK+1), "f4"),
            lambda: Layout((1 << 31,), "i4"),
            lambda: Layout((1 << 30, 1 << 30), "c16"),
            lambda: Layout((3, 2), "i4", strides=(8,)),
            lambda: Layout((2,), "i4", strides=(-4,), offset=0),
            lambda: Layout((2,), "i4", strides=(1 << 62,), offset=1 << 62),
            lambda: Layout((2,), "f4", offset=3),
            lambda: Layout((1,), "u8", strides=(2,)),
            lambda: layout[(..., ...)],
            lambda: layout[:, :, 0],
            lambda: layout[True],
            lambda: layout[0:0],
            lambda: layout[::0],
            lambda: layout[:, ::False],
            lambda: layout[0, 3],
            lambda: layout[0, -4],
            lambda: layout.address((0,)),
            lambda: layout.transpose((0, 0)),
            lambda: layout.moveaxis(1, 2),
            lambda: layout.flip(0, -2),
            lambda: layout.diagonal(-2),
            lambda: layout.diagonal(0, 1, 1),
            lambda: layout.unfold(2, 2),
            lambda: layout.unfold(1, 3, dilation=2),
            lambda: layout.split(0, (1,)),
            lambda: layout.reshape((4, -1)),
            lambda: layout.reshape((0,)),
            lambda: layout.reshape((-1, -1)),
            lambda: layout.transpose().reshape((-1,)),
            lambda: layout.broadcast_to((3, 2)),
            lambda: layout.broadcast_to((3,)),
            lambda: Footprint(layout, Limits(bytes=16)),
            lambda: Footprint(layout, Limits(span=8)),
            lambda: Footprint(layout[:, ::2], Limits(runs=2)),
            lambda: Limits(runs=1 << 21),
        ):
            with self.assertRaises((IndexError, TypeError, ValueError)):
                rejected()
        for unsupported in (object, np.longdouble, ">u4", "U32", "timedelta64", None,
                            [("a", "i4")], ("i4", (3,)), np.dtype("f4", metadata={"scale": 4})):
            with self.assertRaises(TypeError):
                Scalar.parse(unsupported)
        wide = Layout((100, 100), "f4", strides=(0, 0))
        self.assertEqual(Footprint(wide, Limits(runs=1)).bytes, 4)
