# SPDX-License-Identifier: Apache-2.0
"""Guard, service, shape and dtype checks through the real C17 client."""

from concurrent.futures import ThreadPoolExecutor
import copy
import errno
import os
import threading

import numpy as np

import aigpu_drm as d
from aigpu_drm.tensor import Layout, Limits, Scalar, Tensor, TransferError
from devices import Live, PAGE


class Storage(Live):
    def test_numeric(self):
        for kind in Scalar:
            if kind.optional and not os.environ.get("AIGPU_TEST_ML_DTYPES"):
                continue
            with self.subTest(scalar=kind):
                source = np.arange(4 * 5 * 6).reshape(4, 5, 6).astype(kind.dtype)[:, :, ::-1]
                with Tensor.from_array(self.lease, source) as view:
                    self.assertEqual(view.dtype, kind.dtype)
                    self.assertEqual(view.layout.scalar, kind)
                    result = view.read()
                    np.testing.assert_array_equal(result, source)
                    self.assertTrue(result.flags.c_contiguous)
                    self.assertFalse(np.shares_memory(result, source))
                    result.fill(0)
                    view.read_into(result)
                    np.testing.assert_array_equal(result, source)
                    with view.contiguous_region() as storage:
                        self.assertEqual(storage.inspect(), source.tobytes(order="C"))

    def test_exact_bits(self):
        rng = np.random.default_rng(112)
        for scalar in Scalar:
            source = np.frombuffer(rng.bytes(90 * scalar.width), dtype=scalar.bits).reshape((6, 15))
            with Tensor.from_array(self.lease, source, bits_as=scalar, mapped=False) as tensor:
                self.assertEqual(tensor.layout.scalar, scalar)
                self.assertEqual(tensor.inspect(bits=True).tobytes(), source.tobytes())
                with tensor.flip(1) as mirror:
                    mirror.write(source, bits=True)
                self.assertEqual(tensor.read(bits=True).tobytes(), source[:, ::-1].tobytes())
        with self.assertRaises(TypeError):
            Tensor.from_array(self.lease, np.ones(12, "f4"), bits_as=Scalar.BF16)

    def test_interleaving(self):
        data = np.arange(4*5*6, dtype=np.uint32).reshape(4, 5, 6)
        source = self.upload(data)
        left = self.own(source[:, :, ::2])
        with source.storage() as storage, storage.map() as other:
            right = self.own(Tensor(other, source.layout[:, :, 1::2]))
        self.assertTrue(source.overlaps(right))
        self.assertFalse(left.overlaps(right))
        self.assertTrue(left.overlaps(source[0]))
        self.assertTrue(right.writable())
        old = source.version
        fill = np.full(left.shape, 500, dtype=data.dtype)
        receipt = left.write(fill, expected=old)
        self.assertEqual(receipt.after, source.version)
        self.assertEqual((receipt.before, receipt.bytes), (old, fill.nbytes))
        self.assertEqual((receipt.transactions, receipt.calls), (fill.size, fill.size))
        data[:, :, ::2] = fill
        np.testing.assert_array_equal(source.inspect(), data)
        with self.assertRaises(TransferError) as error:
            right.write(fill, expected=old)
        self.assertEqual(error.exception.status, d.Status.BUSY)
        self.assertEqual(error.exception.progress.driver_errno, -errno.ESTALE)
        self.assertEqual((error.exception.completed, error.exception.offset), (0, data.itemsize))
        target = np.zeros(right.shape, right.dtype)
        with self.assertRaises(TransferError):
            right.read_into(target, expected=old)
        self.assertFalse(np.any(target))
        with self.assertRaises(TransferError):
            source.inspect(expected=old)
        np.testing.assert_array_equal(source.inspect(), data)
        with right.storage() as storage:
            storage.protect(d.Access.READ)
        self.assertFalse(right.writable())
        with self.assertRaises(TransferError) as error:
            right.write(fill)
        self.assertEqual(error.exception.status, d.Status.ACCESS_DENIED)
        self.assertTrue(left.writable())

    def test_exact_non_alias_proof(self):
        # Stride order alone cannot prove this injective layout.
        layout = Layout((3, 2), "u1", strides=(2, 3))
        source = np.arange(6, dtype=np.uint8).reshape(3, 2)
        with self.lease.allocate(8) as storage, Tensor(storage, layout) as view:
            self.assertFalse(layout.unique)
            self.assertTrue(view.footprint().unique)
            self.assertTrue(view.writable())
            view.write(source)
            np.testing.assert_array_equal(view.read(), source)
            self.assertEqual(storage.inspect(), bytes((0, 0, 2, 1, 4, 3, 0, 5)))

    def test_scalar_and_ownership(self):
        scalar = self.upload(np.asarray(-3.25, dtype="f4"))
        expanded = self.own(scalar.broadcast_to((5, 7)))
        owner = self.own(copy.copy(expanded))
        scalar.close()
        expanded.close()
        self.assertTrue(expanded.closed)
        self.assertFalse(owner.closed)
        self.assertFalse(owner.writable())
        self.assertEqual(owner.nbytes, 140)
        np.testing.assert_array_equal(owner.read(), -3.25)
        with self.assertRaises(ValueError):
            owner.write(np.zeros(owner.shape, "f4"))
        with self.assertRaises(ValueError):
            owner.contiguous_region()
        with self.assertRaises(ValueError):
            owner.inspect(limits=Limits(bytes=100))
        with owner[-1, -1] as one:
            self.assertEqual(one.read().shape, ())
            self.assertEqual(one.write(np.array(2.5, "f4")).bytes, 4)
        np.testing.assert_array_equal(owner.read(), 2.5)
        self.lease.close()
        owner.close()
        with self.assertRaises(RuntimeError):
            owner.inspect()
        self.assertEqual(self.file.cleanup().objects, 1)

    def test_chained_views(self):
        values = np.arange(2*4*6, dtype="i4").reshape(2, 4, 6)
        source = self.upload(values)
        self.own(source.transpose())
        np.testing.assert_array_equal(source.moveaxis(0, 1).read(), values.swapaxes(0, 1))
        np.testing.assert_array_equal(source.diagonal(-1).inspect(),
                                      np.diagonal(values, -1, axis1=1, axis2=2))
        win = self.own(source.unfold(-1, 3))
        self.assertFalse(win.writable())
        np.testing.assert_array_equal(win.read(), np.lib.stride_tricks.sliding_window_view(values, 3, axis=-1))
        for part, want in zip(source.reshape((8, -1)).split(0, (3, 5)), np.split(values.reshape(8, 6), [3])):
            np.testing.assert_array_equal(self.own(part).read(), want)

    def test_rejections(self):
        view = self.empty((3, 2), np.uint32)
        with self.assertRaises(TypeError):
            Tensor.from_array(self.lease, [1, 2])
        with self.assertRaises(TypeError):
            Tensor.from_array(self.lease, np.ma.array([1, 2], mask=[True, False]))
        with self.assertRaises(TypeError):
            view.write(np.ones((3, 2), dtype="i4"))
        with self.assertRaises(ValueError):
            view.write(np.ones((2, 3), dtype="u4"))
        with self.assertRaises(ValueError):
            view.read_into(np.empty((2, 3), dtype="u4").T)
        with self.assertRaises(TypeError):
            view.inspect(bits=1)
        with self.assertRaises(ValueError):
            view.view(Layout((4,), "f8"))
        with view.storage() as region, region.slice(1) as part:
            with self.assertRaises(ValueError):
                Tensor(part, Layout((2,), "u4"))
        self.assertEqual(view.version, 1)

    def test_guarded_writers(self):
        source = self.empty((512, 3), "f4")
        first = self.own(source[:, 0])
        second = self.own(source[:, 1])
        barrier = threading.Barrier(2)
        start = source.version

        def run(worker):
            target, value = worker
            data = np.full(target.shape, value, target.dtype)
            barrier.wait(timeout=20)
            try:
                return target.write(data, expected=start)
            except TransferError as error:
                return error

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(run, [(first, 10), (second, 20)]))
        successes = [i for i, r in enumerate(results) if not isinstance(r, TransferError)]
        self.assertEqual(len(successes), 1)
        win, = successes
        self.assertEqual(results[1-win].completed, 0)
        self.assertEqual(results[win].after, source.version)
        expected = np.zeros(source.shape, "f4")
        expected[:, win] = 10 * (win+1)
        np.testing.assert_array_equal(source.read(), expected)


class Paging(Live):
    def test_sparse_reads(self):
        cache = self.own(self.lease.cache())
        source = self.empty((6, PAGE), "u1", domain=d.Domain.MANAGED)
        view = self.own(source[::2, 30:300])
        self.assertEqual(view.footprint().bytes, 810)
        np.testing.assert_array_equal(view.inspect(), 0)
        self.assertIsNone(cache.fault())
        with view.survey(cache) as selected:
            self.assertEqual([page.offset for page in selected], [0, 2*PAGE, 4*PAGE])
        self.lease.policy = d.FaultPolicy.SYSTEM
        view.write(np.full(view.shape, 5, dtype="u1"))
        with source.survey(cache) as pages:
            self.assertEqual([p.location for p in pages], [d.Location.SYSTEM, d.Location.ABSENT]*3)
        np.testing.assert_array_equal(view.read(), 5)
        with source.storage() as storage, storage.slice(PAGE - 1, PAGE + 3) as short:
            with Tensor(short, Layout((PAGE+3,), "u1")) as alias:
                with self.assertRaises(ValueError):
                    alias.survey(cache)
                with self.assertRaises(ValueError):
                    alias.survey(cache, backing=storage.slice(0, PAGE))
                with alias.survey(cache, backing=storage) as subset:
                    self.assertEqual(len(subset), 3)
        self.assertEqual(self.lease.memory().system_bytes, 3*PAGE)

    def test_partial_guard(self):
        source = self.empty((3, PAGE), "u1", domain=d.Domain.MANAGED)
        view = self.own(source[:, 500:3000])
        with source.storage() as storage, storage.slice(0, PAGE) as first:
            first.prefetch(d.Domain.LOCAL)
        with self.assertRaises(TransferError) as stopped:
            view.write(np.full(view.shape, 9, "u1"))
        error = stopped.exception
        self.assertEqual((error.completed, error.offset), (2500, PAGE+500))
        self.assertEqual(error.progress.driver_errno, -errno.EAGAIN)
        self.assertEqual(source.version, 4)
        np.testing.assert_array_equal(view.inspect()[0], 9)
        np.testing.assert_array_equal(view.inspect()[1:], 0)
        with self.lease.cache() as cache:
            cache.resolve(cache.fault(), d.Domain.LOCAL)
        self.lease.policy = d.FaultPolicy.PREFER_LOCAL
        done = view.write(np.full(view.shape, 7, "u1"), expected=source.version)
        self.assertEqual((done.transactions, done.calls), (9, 6))
        self.assertEqual(done.after, source.version)
        np.testing.assert_array_equal(view.read(), 7)

    def test_one_page_working_set(self):
        quota = d.Quota(system_bytes=PAGE, local_bytes=0)
        with self.file.reserve(quota) as lease, lease.cache() as cache:
            cache.enable(d.WorkingSet(eviction=d.Reclaim()))
            with lease.allocate(5*PAGE, d.Domain.MANAGED, mapped=True) as region:
                data = np.arange(3*1543, dtype=np.uint32).reshape((3, 1543))
                layout = Layout(data.shape, data.dtype, offset=4, strides=(6308, 4))
                with Tensor(region, layout) as view:
                    receipt = view.write(data)
                    self.assertEqual(receipt.after, region.info.version)
                    self.assertGreater(receipt.calls, 3)
                    self.assertGreater(cache.info().saved_bytes, 0)
                    np.testing.assert_array_equal(view.inspect(), data)
                    np.testing.assert_array_equal(view.read(), data)
                self.assertLessEqual(lease.memory().system_bytes, PAGE)
        self.board.audit()
