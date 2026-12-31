# SPDX-License-Identifier: Apache-2.0
"""Collective data movement, views and per-destination splits."""

import torch
import torch.distributed as dist

from distributed_case import CollectiveCase


def panel(a, b, n):
    return torch.arange(n * 2, dtype=torch.int32).view(n, 2) + (1000 * a + 100 * b)


class Movement(CollectiveCase):
    def test_broadcast_raw(self):
        def rank(pg):
            for dtype in (torch.int64, torch.bool, torch.bfloat16, torch.float32,
                          torch.float8_e4m3fn, torch.float8_e5m2, torch.complex64):
                material = torch.arange(32, dtype=torch.uint8).view(dtype)
                if dtype == torch.bool:
                    material = torch.arange(32) % 2 == 0
                for root in range(pg.size()):
                    options = dist.BroadcastOptions()
                    options.rootRank = root
                    t = material.clone() if pg.rank() == root else torch.zeros_like(material)
                    pg.broadcast([t], options).wait()
                    self.exact(t.view(torch.uint8), material.view(torch.uint8))

        self.run_ranks(rank)

    def test_scatter_gather(self):
        def rank(pg):
            i = pg.rank()
            for root in range(pg.size()):
                device = f"aigpu:{i % 2}"
                rows = [panel(root, j, j) for j in range(pg.size())]
                source = [[t.to(device) for t in rows]] if i == root else []
                dst = torch.empty((i, 2), dtype=torch.int32, device=device)
                opts = dist.ScatterOptions()
                opts.rootRank = root
                pg.scatter([dst], source, opts).wait()
                self.exact(dst, rows[i])
                gather = dist.GatherOptions()
                gather.rootRank = root
                outputs = [[torch.empty_like(t, device=device) for t in rows]] if i == root else []
                pg.gather(outputs, [dst], gather).wait()
                if i == root:
                    for actual, expected in zip(outputs[0], rows, strict=True):
                        self.exact(actual, expected)
                targets = [torch.empty_like(t, device=device) for t in rows]
                pg.allgather(targets, dst).wait()
                for actual, expected in zip(targets, rows, strict=True):
                    self.exact(actual, expected)

        self.run_ranks(rank)

    def test_independent_rank_shapes(self):
        def rank(pg):
            items = [torch.tensor(7.), torch.ones(2, 3), torch.empty(4, 0, 2)]
            outputs = [torch.empty_like(t) for t in items]
            pg.allgather([outputs], [items[pg.rank()]]).wait()
            for actual, expected in zip(outputs, items, strict=True):
                self.exact(actual, expected)

        self.run_ranks(rank)

    def test_coalesced(self):
        def rank(pg):
            i = pg.rank()
            entries = [torch.tensor(i, dtype=torch.int16), panel(i, 0, 3), torch.empty(1, 0)]
            rows = [[torch.empty_like(t) for t in entries] for _ in range(pg.size())]
            pg.allgather_coalesced(rows, entries).wait()
            for j, row in enumerate(rows):
                self.assertEqual(row[0].item(), j)
                self.exact(row[1], panel(j, 0, 3))
                self.assertEqual(row[2].shape, (1, 0))
            outputs = [torch.empty((pg.size(), *t.shape), dtype=t.dtype) for t in entries]
            pg.allgather_into_tensor_coalesced(outputs, entries).wait()
            for col, items in zip(outputs, zip(*rows), strict=True):
                self.exact(col, torch.stack(items))
            joined = torch.empty(9, 2, dtype=torch.int32)
            pg._allgather_base(joined, entries[1]).wait()
            self.exact(joined, outputs[1].view(9, 2))

        self.run_ranks(rank)

    def test_alltoall_ragged(self):
        counts = ((0, 7, 0), (1, 2, 0), (4, 0, 0))

        def rank(pg):
            i = pg.rank()
            for device in "cpu", "aigpu:1":
                sources = [panel(i, j, n) for j, n in enumerate(counts[i])]
                splits = [row[i] for row in counts]
                expect = [panel(j, i, n) for j, n in enumerate(splits)]
                outputs = [torch.empty_like(t, device=device) for t in expect]
                pg.alltoall(outputs, [t.to(device) for t in sources]).wait()
                for actual, expected in zip(outputs, expect, strict=True):
                    self.exact(actual, expected)
                y = torch.empty((sum(splits), 2), dtype=torch.int32, device=device)
                pg.alltoall_base(y, torch.cat(sources).to(device), splits, counts[i]).wait()
                self.exact(y, torch.cat(expect))
                inputs = torch.cat([panel(i, j, 2) for j in range(pg.size())]).to(device)
                pg.alltoall_base(inputs, inputs).wait()
                self.exact(inputs, torch.cat([panel(j, i, 2) for j in range(pg.size())]))

        self.run_ranks(rank)

    def test_empty_operations(self):
        def rank(pg):
            data = torch.empty(3, 0, 7)
            pg.allreduce(data).wait()
            pg.alltoall_base(data, data).wait()
            pg.broadcast(data, 1).wait()
            self.assertEqual([t.tensor_rounds for t in pg.history()], [0, 0, 0])
            pg.barrier().wait()
            self.assertGreater(pg.stats()["traffic_bytes"], 0)

        self.run_ranks(rank)

    def test_views(self):
        def rank(pg):
            i = pg.rank()
            src = torch.tensor([complex(i, 11.)]).conj()
            destinations = torch.zeros(3, 3, dtype=src.dtype)
            pg.allgather([row[1:2].conj() for row in destinations], src).wait()
            self.exact(destinations[:, 1], torch.tensor([complex(j, 11.) for j in range(3)]))
            self.assertFalse(torch.count_nonzero(destinations[:, ::2]))
            buffer = torch.zeros(3, 4, 7)
            targets = [buffer[j, ::2, ::2].T for j in range(3)]
            pg.allgather(targets, torch.full((4, 2), float(i + 1))).wait()
            self.assertEqual(buffer.count_nonzero().item(), 24)
            for j, target in enumerate(targets):
                self.exact(target, torch.full_like(target, j + 1))

        self.run_ranks(rank)
