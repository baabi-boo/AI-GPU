# SPDX-License-Identifier: Apache-2.0
"""Typed reductions and FIFO work progress through B2 CCL."""

from datetime import timedelta
import json

import torch
import torch.distributed as dist

from distributed_case import CollectiveCase, backend


class Reductions(CollectiveCase):
    def test_arithmetic(self):
        def rank(pg):
            i = pg.rank()
            self.assertEqual(pg.name(), "aigpu")
            for device in ("cpu", f"aigpu:{i % 2}"):
                for dtype in (torch.float16, torch.bfloat16, torch.float32,
                              torch.float64, torch.int32, torch.int64):
                    for op, expected in ((dist.ReduceOp.PRODUCT, 24), (dist.ReduceOp.SUM, 9),
                                         (dist.ReduceOp.MAX, 4), (dist.ReduceOp.MIN, 2),
                                         (dist.ReduceOp.AVG, 3)):
                        if op == dist.ReduceOp.AVG and not dtype.is_floating_point:
                            continue
                        src = torch.full((3, 5), 2 + i, device=device, dtype=dtype).T
                        opts = dist.AllreduceOptions()
                        opts.reduceOp = op
                        job = pg.allreduce([src], opts)
                        result = job.get_future().wait()
                        self.assertTrue(job.wait())
                        self.assertTrue(job.is_success())
                        self.assertIsNone(job.exception())
                        self.assertIs(job.result()[0], src)
                        self.assertIs(result[0], src)
                        self.exact(src, torch.full((5, 3), expected, dtype=dtype))
            self.assertTrue(pg.stats()["cache"]["hits"])
            self.assertTrue(pg.stats()["traffic_bytes"])
            return pg.stats()

        stats = self.run_ranks(rank)
        self.assertEqual([s["completed"] for s in stats], [56] * 3)

    def test_modular_int_and_nonfinite(self):
        def rank(pg):
            i = pg.rank()
            ints = torch.full((1700,), 100 + i, dtype=torch.int8)
            pg.allreduce(ints).wait()
            self.exact(ints, torch.full_like(ints, 47))
            self.assertEqual(pg.history()[-1].gathered_reductions, 1)
            self.assertGreater(pg.history()[-1].tensor_rounds, 1)
            maximum = torch.finfo(torch.float32).max
            raw = torch.tensor([torch.nan if i == 1 else 1., torch.inf if i else -torch.inf,
                                maximum, 11.])
            pg.allreduce(raw).wait()
            self.exact(raw, torch.tensor([torch.nan, torch.nan, torch.inf, 33.]))
            value = torch.tensor([maximum])
            pg.allreduce(value).wait()
            self.assertEqual(value.item(), float("inf"))
            self.assertEqual(pg.history()[-1].gathered_reductions, 1)
            complex_value = torch.tensor([complex(i, i * 2)], dtype=torch.complex128)
            pg.allreduce(complex_value).wait()
            self.exact(complex_value, torch.tensor([3 + 6j], dtype=torch.complex128))
            torch_scalar = torch.tensor(float(i))
            pg.allreduce(torch_scalar).wait()
            self.exact(torch_scalar, torch.tensor(3.))
            self.assertEqual(pg.history()[-1].gathered_reductions, 0)

        self.run_ranks(rank, reduction_window=1024)

    def test_root_and_boolean(self):
        def rank(pg):
            for root in range(pg.size()):
                opts = dist.ReduceOptions()
                opts.rootRank = root
                for dtype in torch.float32, torch.int64:
                    data = torch.arange(3, dtype=dtype) + pg.rank()
                    before = data.clone()
                    pg.reduce([data], opts).wait()
                    self.exact(data, torch.tensor([3, 6, 9], dtype=dtype) if pg.rank() == root else before)
            for op, expected in ((dist.ReduceOp.BAND, 0), (dist.ReduceOp.BOR, 7), (dist.ReduceOp.BXOR, 7)):
                item = torch.tensor(1 << pg.rank())
                pg.allreduce(item, op).wait()
                self.assertEqual(item.item(), expected)
            flags = torch.arange(3) == pg.rank()
            pg.allreduce(flags, dist.ReduceOp.BOR).wait()
            self.assertTrue(flags.all())

        self.run_ranks(rank)

    def test_reduce_scatter_list_and_tensor(self):
        def rank(pg):
            i = pg.rank()
            for dtype in (torch.float32, torch.bfloat16, torch.int64):
                slices = [torch.full((j, 2), 2 * i + j, dtype=dtype) for j in range(3)]
                result = torch.empty_like(slices[i])
                pg.reduce_scatter([result], [slices]).wait()
                self.exact(result, torch.full_like(result, 6 + 3 * i))
                source = torch.arange(18).to(dtype).reshape(3, 2, 3) + i
                for combined in (source, source.flatten(0, 1)):
                    y = torch.empty((2, 3), dtype=dtype)
                    pg._reduce_scatter_base(y, combined).wait()
                    self.exact(y, (source[i] - i) * 3 + 3)
                outputs = [torch.empty_like(y), torch.empty_like(y)]
                pg.reduce_scatter_tensor_coalesced(outputs, [source, source * 2]).wait()
                self.exact(outputs[0], y)
                self.exact(outputs[1], y * 2)

        self.run_ranks(rank)

    def test_fifo_progress(self):
        def rank(pg):
            src = torch.tensor([pg.rank() + 1.])
            first = pg.allreduce(src)
            second = pg.allreduce(src)
            done = second.get_future().then(lambda f: f.wait()[0].item())
            self.assertEqual(done.wait(), 18.)
            self.assertTrue(first.is_completed() and second.is_completed())
            self.assertLess(first.sequence, second.sequence)
            other = torch.tensor(11 + pg.rank())
            pg.allreduce_coalesced([src, other]).wait()
            self.assertEqual(other.item(), 36)
            self.assertEqual(src.item(), 54.)
            pg.barrier().synchronize()
            pg._wait_for_pending_works()
            self.assertEqual([t.sequence for t in pg.history()], [2, 3])
            self.assertEqual(pg._get_sequence_number_for_group(), 4)
            self.assertTrue(all(t.success for t in pg.history()))
            json.dumps(pg.stats())

        self.run_ranks(rank, history=2)

    def test_work_timeout_keeps_request(self):
        with backend.local(2) as (a, b):
            left = torch.tensor([7.])
            right = torch.tensor([9.])
            work = a.allreduce(left)
            self.assertFalse(work.is_completed())
            with self.assertRaises(TimeoutError):
                work.wait(timedelta(milliseconds=2))
            self.assertEqual(left.item(), 7.)
            b.allreduce(right).block_current_stream()
            self.assertTrue(work.wait())
            self.assertEqual(left.item(), 16.)
            self.exact(left, right)
