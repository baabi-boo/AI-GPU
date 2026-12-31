# SPDX-License-Identifier: Apache-2.0
"""Local validation and peer teardown across the embedding protocol."""

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as emb
import aigpu_ccl.managed as m
import aigpu_drm as d
import aigpu_drm.tensor as t
from embed_case import Embed


class Protocol(Embed):
    def setUp(self):
        super().setUp()
        self.prepare(emb.Table.balanced(8, 2, 2))
        self.plan = emb.Embedding(self.table)
        self.ids = np.array([0, 4, 7, 7])

    def lookup(self, rank, *, plan=None, ids=None, **kwargs):
        method = plan or self.plan
        rows = self.ids if ids is None else ids
        return method.lookup(self.groups[rank], self.shards[rank], rows, **kwargs)

    def test_ids(self):
        self.reject(lambda i: self.lookup(i, ids=np.array([8-i])), (ValueError,))

    def test_unsigned(self):
        self.reject(lambda i: self.lookup(i, ids=np.array([2**63], "u8") if i else self.ids),
                    (ValueError,))

    def test_dtype(self):
        self.reject(lambda i: self.lookup(i, ids=self.ids.astype("f4") if i else self.ids),
                    (TypeError,))

    def test_bad_offsets(self):
        plan = emb.Embedding(self.table, pool="sum")
        self.reject(lambda i: self.lookup(i, plan=plan, offsets=np.array([0, 2, i*3, 4], "u4")),
                    (ValueError,))

    def test_offset_end(self):
        plan = emb.Embedding(self.table, pool="max")
        self.reject(lambda i: self.lookup(i, plan=plan, offsets=np.array([0, 4-i])), (ValueError,))

    def test_weights(self):
        plan = emb.Embedding(self.table, pool="sum", weighted=True)
        self.reject(lambda i: self.lookup(i, plan=plan, offsets=np.array([0, 4]),
                                          weights=np.ones(4-i, "f4")), (ValueError,))

    def test_incompatible_pool(self):
        other = emb.Embedding(self.table, average=True)
        self.reject(lambda i: self.lookup(i, plan=self.plan if i else other), (ValueError,))

    def test_context(self):
        self.reject(lambda i: self.lookup(i, context=bytes(i)), (ValueError,))

    def test_budget(self):
        self.reject(lambda i: self.lookup(i, budget=m.Budget(arrays=1000 if i else 100000)),
                    (ValueError,))

    def test_owner_limit(self):
        self.reject(lambda i: self.lookup(i, limits=emb.Limits(requests=3)), (ValueError,))

    def test_read_runs(self):
        self.reject(lambda i: self.lookup(i, limits=emb.Limits(runs=1)), (ValueError,))

    def test_parts_differ(self):
        self.reject(lambda i: self.lookup(i, limits=emb.Limits(tokens=3+i)), (ValueError,))

    def test_tensor_limits(self):
        self.reject(lambda i: self.lookup(i, budget=m.Budget(tensor=t.Limits(bytes=7+i))),
                    (ValueError,))

    def test_different_passes(self):
        a = self.run_ranks(self.lookup)
        b = self.run_ranks(self.lookup)
        self.reject(lambda i: (b if i else a)[i].backward(np.ones_like(a[i].output)),
                    (ValueError,))

    def test_pullback_budget(self):
        items = self.run_ranks(self.lookup)
        def replay(i):
            limit = items[i].work.backward_bytes - i
            return items[i].backward(np.ones_like(items[i].output), budget=m.Budget(arrays=limit))
        self.reject(replay, (ValueError,))

    def test_stale_versions(self):
        versions = [s.versions() for s in self.shards]
        with self.shards[1].bundle() as group, group.at(self.table.name) as tensor:
            tensor.write(tensor.read())
        self.reject(lambda i: self.lookup(i, versions=versions[i]), (d.DriverError,))

    def test_gradient_overflow(self):
        items = self.run_ranks(self.lookup)
        self.reject(lambda i: items[i].backward(np.full_like(items[i].output, 2e38)),
                    (OverflowError,))

    def test_weight_overflow(self):
        p = emb.Embedding(self.table, weighted=True)
        self.reject(lambda i: self.lookup(i, plan=p, weights=np.full(4, 2e38 if i else 1, "f4")),
                    (OverflowError,))

    def test_nonfinite_forward(self):
        with self.shards[0].bundle() as batch, batch.at(self.table.name) as tensor:
            rows = tensor.read()
            rows[0, 0] = np.inf
            tensor.write(rows)
        errors = self.reject(self.lookup, (c.CollectiveError,))
        self.assertEqual(errors[0].status, c.Status.NON_FINITE)
