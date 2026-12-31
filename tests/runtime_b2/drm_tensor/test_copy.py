# SPDX-License-Identifier: Apache-2.0
"""Cross-check tensor copy boxes against point pairs and actual queue retirements."""

from collections import Counter
import copy
import random
import unittest

import numpy as np

import aigpu_drm as d
from aigpu_drm.tensor import CopyError, CopyLimits, CopyPlan, Geometry, Layout
from devices import Live, PAGE


class Decomposition(unittest.TestCase):
    def test_differential(self):
        rng = random.Random(0x7821)
        for _ in range(500):
            rank = rng.randrange(6)
            shape = tuple(rng.randrange(1, 5) for _ in range(rank))

            def affine():
                strides = tuple(2 * rng.randrange(-13, 14) for _ in range(rank))
                offset = 16 - sum((n-1)*min(0, s) for n, s in zip(shape, strides))
                return Layout(shape, "u2", strides=strides, offset=offset)

            dst, src = affine(), affine()
            expected = Counter((dst.address(p), src.address(p)) for p in np.ndindex(shape))
            for simple in (True, False):
                geometry = Geometry(dst, src, linear_only=simple)
                pairs = Counter()
                for box in geometry:
                    self.assertLessEqual(box.destination + box.dst_bytes, dst.bounds[1])
                    self.assertLessEqual(box.source + box.src_bytes, src.bounds[1])
                    for plane in range(box.planes):
                        for row in range(box.rows):
                            for k in range(0, box.width, 2):
                                a = box.destination + plane * box.dst_plane + row * box.dst_row + k
                                b = box.source + plane * box.src_plane + row * box.src_row + k
                                pairs[a, b] += 1
                self.assertEqual(pairs, expected)

    def test_transposed_dense_and_boxes(self):
        source = Layout((3, 9, 10, 4), np.float32)
        reverse = source.flip(1, 3).transpose((3, 0, 1, 2))
        self.assertTrue(Geometry(reverse, reverse).linear)
        self.assertFalse(reverse.contiguous)
        src = Layout((2, 4, 5, 12), "f4", strides=(9000, 900, 112, 4))
        dst = Layout(src.shape, "f4", strides=(8000, 800, 128, 4))
        geometry = Geometry(dst, src)
        self.assertEqual((geometry.boxes, geometry.rows, geometry.planes), (2, 5, 4))
        box = geometry.box(1)
        self.assertEqual((box.destination, box.source, box.payload), (8000, 9000, 960))
        self.assertEqual(box.src_bytes, 3*900 + 4*112 + 48)
        self.assertEqual(box.dst_bytes, 3*800 + 4*128 + 48)
        with self.assertRaises(ValueError):
            Geometry(dst, src, max_boxes=1)
        with self.assertRaises(ValueError):
            geometry.box(2)
        with self.assertRaises(ValueError):
            Geometry(src, src.transpose())
        with self.assertRaises(TypeError):
            Geometry(src, Layout(src.shape, "u4"))


class Queue(Live):
    def test_aliased_memmove(self):
        self.lease.policy = d.FaultPolicy.SYSTEM
        data = np.arange(2 * PAGE + 31, dtype=np.uint32)
        source = self.upload(data, domain=d.Domain.MANAGED)
        with source.storage() as direct, direct.map() as other:
            destination = self.own(source[113:])
            origin = self.own(source.view(source.layout[:-113]))
            alias = self.own(type(source)(other, origin.layout))
        limits = CopyLimits(d.PacketLimits(pages=2, bytes=73), batch=91)
        with CopyPlan(self.lease, destination, alias, limits=limits) as plan:
            self.assertEqual(plan.cost.reverse, 1)
            self.assertEqual(plan.cost.peak_pages, 2)
            self.assertEqual(plan.cost.packets, (origin.nbytes + 72)//73)
            with plan.batches(0) as series:
                self.assertEqual(len(series), plan.cost.programs)
            receipt = plan.run()
            self.assertEqual(receipt.retired, plan.cost.packets)
            self.assertEqual(receipt.programs, plan.cost.programs)
        data[113:] = data[:-113].copy()
        np.testing.assert_array_equal(source.inspect(), data)

    def test_interleaved_and_staged(self):
        data = np.arange(8*8, dtype=np.float64).reshape(8, 8)
        tensor = self.upload(data)
        first, second = self.own(tensor[:, ::2]), self.own(tensor[:, 1::2])
        with CopyPlan(self.lease, first, second) as plan:
            self.assertEqual(plan.cost.boxes, 32)
            plan.run()
        data[:, ::2] = data[:, 1::2]
        np.testing.assert_array_equal(tensor.read(), data)
        target = self.own(tensor.transpose())
        with self.assertRaisesRegex(ValueError, "scratch"):
            CopyPlan(self.lease, target, tensor)
        with self.assertRaisesRegex(ValueError, "disjoint"):
            CopyPlan(self.lease, target, tensor, scratch=tensor)
        scratch = self.empty(data.shape, data.dtype)
        with CopyPlan(self.lease, target, tensor, scratch=scratch) as plan:
            self.assertEqual(plan.cost.legs, 2)
            self.assertEqual(plan.cost.payload_bytes, 2*data.nbytes)
            self.assertEqual(plan.run().written_bytes, 2*data.nbytes)
        np.testing.assert_array_equal(tensor.inspect(), data.T)
        np.testing.assert_array_equal(scratch.inspect(), data)

    def test_broadcast(self):
        source = self.upload(np.arange(4, dtype=np.float16))
        repeated = self.own(source.broadcast_to((9, 4)))
        target = self.empty(repeated.shape, repeated.dtype)
        with CopyPlan(self.lease, target, repeated) as plan:
            self.assertEqual((plan.cost.boxes, plan.cost.packets), (9, 9))
            self.assertEqual(plan.run().retired, 9)
        np.testing.assert_array_equal(target.inspect(), np.broadcast_to(np.arange(4), target.shape))
        with self.assertRaisesRegex(ValueError, "distinct"):
            CopyPlan(self.lease, repeated, target)

    def test_partial_and_retry(self):
        source = self.upload(np.arange(2*PAGE, dtype="u1"))
        target = self.empty(source.shape, source.dtype, domain=d.Domain.MANAGED)
        with target.storage() as storage, storage.slice(0, PAGE) as first:
            first.prefetch(d.Domain.LOCAL)
        with CopyPlan(self.lease, target, source, limits=CopyLimits(d.PacketLimits(bytes=PAGE))) as plan:
            with self.assertRaises(CopyError) as stopped:
                plan.run()
            err = stopped.exception
            self.assertEqual(err.receipt.retired, 1)
            self.assertEqual(err.receipt.written_bytes, PAGE)
            self.assertEqual(err.receipt.programs, 0)
            self.assertEqual(err.lane.completed, 1)
            np.testing.assert_array_equal(target.inspect()[:PAGE], source.inspect()[:PAGE])
            np.testing.assert_array_equal(target.inspect()[PAGE:], 0)
            with self.lease.cache() as cache:
                cache.resolve(cache.fault(), d.Domain.SYSTEM)
            self.assertEqual(plan.run().retired, 2)
        np.testing.assert_array_equal(target.read(), source.read())

    def test_graph(self):
        data = np.arange(3*4*5, dtype="f4").reshape(3, 4, 5)
        tensor = self.upload(data)
        src = self.own(tensor.transpose((2, 0, 1)).flip(0))
        dst = self.empty(src.shape, src.dtype)
        host = self.own(self.runtime.host(workers=2))
        stream = self.own(host.stream())
        bridge = self.own(stream.bridge(self.lease))
        with CopyPlan(self.lease, dst, src, limits=CopyLimits(batch=3)) as plan:
            copy_plan = self.own(copy.copy(plan))
            self.assertEqual(plan.cost.programs, 20)
        with self.assertRaises(RuntimeError):
            plan.run()
        with self.assertRaises(RuntimeError):
            plan.retain()
        with copy_plan.commands(bridge) as commands:
            self.assertEqual(len(commands), copy_plan.cost.programs)
        program = self.own(copy_plan.compile(self.runtime, bridge))
        copy_plan.close()
        src.close()
        for iteration in range(3):
            batch = data + iteration
            tensor.write(batch)
            with program.launch(stream) as run, run.completion() as done:
                done.wait()
            np.testing.assert_array_equal(dst.read(), batch.transpose(2, 0, 1)[::-1])
        self.board.audit()

    def test_budget_rejections(self):
        source = self.upload(np.zeros((4, 8), dtype="u4"))
        other = self.empty(source.shape, source.dtype)
        invalid = self.empty(source.shape, source.dtype, mapped=False)
        with self.assertRaises(ValueError):
            CopyPlan(self.lease, source, invalid)
        with self.assertRaises(ValueError):
            CopyPlan(self.file.reserve(), source, other)
        with self.assertRaises(ValueError):
            CopyPlan(self.lease, source, other, lane=63)
        with self.assertRaises(ValueError):
            CopyPlan(self.lease, other, source.flip(1), limits=CopyLimits(boxes=2))
        with self.assertRaises(ValueError):
            CopyPlan(self.lease, other, source.flip(1), limits=CopyLimits(d.PacketLimits(commands=10)))
        with self.assertRaises(ValueError):
            CopyPlan(self.lease, other, source, limits=CopyLimits(d.PacketLimits(bytes=1), batch=4, programs=2))
        with self.assertRaises(ValueError):
            CopyPlan(self.lease, other, source, scratch=invalid)
        with self.assertRaises(ValueError):
            CopyLimits(batch=257)
        with self.assertRaises(ValueError):
            CopyLimits(d.PacketLimits(pages=33))
        self.assertEqual(other.version, 1)
