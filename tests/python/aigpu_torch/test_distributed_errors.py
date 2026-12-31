# SPDX-License-Identifier: Apache-2.0
"""Fail a whole rank group on disagreement without publishing staged writes."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import torch
import torch.distributed as dist

from distributed_case import CollectiveCase, backend


class Failure(CollectiveCase):
    def failed(self, work):
        with self.assertRaises(Exception):
            work.wait(timedelta(seconds=5))
        self.assertTrue(work.is_completed())
        self.assertFalse(work.is_success())
        self.assertIsNotNone(work.exception())
        with self.assertRaises(Exception):
            work.get_future().wait()

    def test_settings(self):
        for options in (
            dict(pending=False), dict(pending=0), dict(history=-1),
            dict(cache_entries=0.5), dict(limits=1), dict(reduction_window=500),
            dict(tensor_bytes=0), dict(timeout=1.), dict(timeout=timedelta()),
            dict(timeout=timedelta(days=2)),
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                backend.Settings(**options)
        with backend.local(1, settings=backend.Settings(history=0, cache_entries=0)) as world:
            pg = world[0]
            pg.barrier().wait()
            self.assertFalse(pg.history())
            self.assertFalse(pg.stats()["cache"]["entries"])
            with self.assertRaises(ValueError):
                pg.set_timeout(timedelta())
        self.assertTrue(pg.stats()["closed"])
        pg.shutdown()
        with self.assertRaises(RuntimeError):
            pg.barrier()

    def test_mismatch(self):
        def pair(submit):
            with backend.local(2) as (a, b):
                x = torch.full((4, 2), 17.)
                y = torch.full((4, 2), 19.)
                left, right = submit(a, b, x, y)
                self.failed(left)
                self.failed(right)
                self.exact(x, torch.full_like(x, 17.))
                self.exact(y, torch.full_like(y, 19.))
                for pg in (a, b):
                    self.assertTrue(pg.stats()["aborted"])
                    self.assertEqual(pg.stats()["failed"], 1)
                    self.assertEqual(pg.history()[0].published_bytes, 0)
                    with self.assertRaises(RuntimeError):
                        pg.barrier()

        pair(lambda a, b, x, y: (a.allreduce(x), b.broadcast(y)))
        pair(lambda a, b, x, y: (a.allreduce(x), b.allreduce(y.T)))
        pair(lambda a, b, x, y: (a.allreduce(x), b.allreduce(y.int())))
        pair(lambda a, b, x, y: (a.allreduce(x), b.allreduce(y, dist.ReduceOp.PRODUCT)))
        pair(lambda a, b, x, y: (a.broadcast(x, 0), b.broadcast(y, 1)))
        pair(lambda a, b, x, y: (a.allreduce_coalesced([x]), b.allreduce(y)))
        pair(lambda a, b, x, y: (a.allreduce_coalesced([x, x.clone()]),
                                   b.allreduce_coalesced([y, y[0].clone()])))
        pair(lambda a, b, x, y: (a.alltoall_base(x, x), b.alltoall_base(y, y, [1, 3], [3, 1])))

    def test_preflight_aborts_waiting_rank(self):
        for bad in (
            lambda g, t: g.broadcast(t, 10),
            lambda g, t: g.alltoall_base(t, t, [1, 1], []),
            lambda g, t: g.alltoall_base(t, t, [2, 2], [True, 3]),
            lambda g, t: g.allgather([t, t], t),
            lambda g, t: g.allreduce(t.expand(4, 4, 2)),
            lambda g, t: g.allreduce(t.to_sparse()),
            lambda g, t: g.allreduce_coalesced([t[:2], t[1:3]]),
            lambda g, t: g.allreduce_coalesced([]),
            lambda g, t: g.allreduce([t, t]),
            lambda g, t: g.allreduce(t, object()),
            lambda g, t: g.allreduce(t.to("meta")),
            lambda g, t: g._allgather_base(t, t),
            lambda g, t: g._reduce_scatter_base(t, t),
        ):
            with self.subTest(bad=bad), backend.local(2) as (a, b):
                value = torch.zeros((4, 2))
                waiting = a.barrier()
                with self.assertRaises(ValueError):
                    bad(b, value)
                self.failed(waiting)
                self.assertTrue(b.stats()["aborted"])

    def test_restricted_reduction_types(self):
        for dtype, op in ((torch.int64, dist.ReduceOp.AVG),
                          (torch.complex64, dist.ReduceOp.MAX),
                          (torch.float32, dist.ReduceOp.BAND),
                          (torch.float8_e4m3fn, dist.ReduceOp.SUM)):
            with self.subTest(dtype=dtype), backend.local(1) as (a,):
                self.failed(a.allreduce(torch.zeros(8, dtype=dtype), op))

    def test_sparse_options(self):
        # The 2.9.1 Python options omit the C++ field. Exercise both
        # paths with an extension that exposes the sparse request.
        for cls, method in ((dist.AllreduceOptions, "allreduce"),
                            (dist.AllreduceCoalescedOptions, "allreduce_coalesced")):
            class Sparse(cls):
                sparseIndices = torch.tensor([0])

            with backend.local(1) as (pg,):
                with self.assertRaisesRegex(ValueError, "sparse all-reduce"):
                    getattr(pg, method)([torch.ones(3)], Sparse())
                self.assertEqual(pg.stats()["submitted"], 0)

    def test_inference_writes(self):
        for n in (0, 1):
            with torch.inference_mode():
                frozen = torch.empty(n)
            with backend.local(1) as (pg,):
                with self.assertRaisesRegex(ValueError, "in-place updates"):
                    pg.broadcast(frozen)

    def test_queue_limits(self):
        with backend.local(2, settings=backend.Settings(pending=1)) as (a, _):
            w = a.barrier()
            with self.assertRaisesRegex(RuntimeError, "queue full"):
                a.allreduce(torch.ones(2))
            self.failed(w)
        with backend.local(2, settings=backend.Settings(tensor_bytes=15)) as (a, _):
            with self.assertRaisesRegex(MemoryError, "16 logical bytes"):
                a.allreduce(torch.ones(2))
            self.assertEqual(a.stats()["submitted"], 0)

    def test_timeout_cancels_pending(self):
        with backend.local(2) as (a, _):
            a.set_timeout(timedelta(milliseconds=60))
            x = torch.ones(4)
            jobs = [a.allreduce(x), a.barrier(), a.allreduce(x)]
            for item in jobs:
                self.failed(item)
            self.exact(x, torch.ones_like(x))
            self.assertEqual(a.stats()["failed"], 3)
            self.assertEqual(a.stats()["pending"], 0)
            a.abort()

    def test_late_storage_change_cancels_all_lanes(self):
        with backend.local(2) as (a, b):
            # Keep the actual operation in the queue behind a barrier.
            head = a.barrier()
            outputs = [torch.full((2, 3), -9.) for _ in range(2)]
            tail = a.allreduce_coalesced(outputs)
            outputs[1].resize_(4)
            b.barrier().wait()
            head.wait()
            self.failed(tail)
            self.exact(outputs[0], torch.full((2, 3), -9.))

    def test_callback_and_concurrent_shutdown(self):
        with backend.local(2) as (a, b):
            completed = Event()
            w = a.barrier()

            def callback(future):
                self.assertTrue(w.wait())
                with self.assertRaisesRegex(RuntimeError, "progress callback"):
                    a.shutdown()
                with self.assertRaisesRegex(RuntimeError, "progress callback"):
                    a._wait_for_pending_works()
                completed.set()
                return future.wait()

            chained = w.get_future().then(callback)
            b.barrier().wait()
            self.assertEqual(chained.wait(), [])
            self.assertTrue(completed.is_set())
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(lambda _: a.shutdown(), range(4)))
            self.assertTrue(a.stats()["closed"])

    def test_store_identity_and_timeout(self):
        from aigpu_torch.distributed.rendezvous import connect
        store = dist.HashStore()
        with self.assertRaises(ValueError):
            connect(store, -1, 2)
        settings = backend.Settings(timeout=timedelta(milliseconds=30))
        with self.assertRaises(Exception):
            connect(store, 0, 2, settings)
        store.set("b2/local/v1/1", b"short")
        with self.assertRaisesRegex(ValueError, "record size"):
            connect(store, 0, 2)
