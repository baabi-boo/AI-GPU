# SPDX-License-Identifier: Apache-2.0
"""Live CCL routing, empty workers, gradients, repeated IDs and weighted pooling."""

import importlib.util

import numpy as np

import aigpu_ccl.embedding as emb
import aigpu_drm.tensor as t
from embed_case import Embed


def row(values, *, offsets=None, weights=None, dtype="i8"):
    result = {"ids": np.asarray(values, dtype=dtype)}
    if offsets is not None:
        result["offsets"] = np.asarray(offsets, dtype="u8")
    if weights is not None:
        result["weights"] = np.asarray(weights, dtype="f4")
    return result


class Modes(Embed):
    def test_plain(self):
        self.prepare()
        self.check([row([[0, 6], [1, 6]], dtype="u4"), row([1, 3, 3]), row(2)],
                   padding=0, average=True)
        self.check([row([1, 2, 3, 6, 1]), row([1, 2, 5, 4]), row([3, 2, 2])],
                   frequency=True, average=True)

    def test_maximum_rank(self):
        self.prepare()
        ids = np.array([1, 3], dtype="i4").reshape((1,) * 7 + (2,))
        result, _ = self.check([row(ids), row(ids + 1), row([], dtype="u4")])
        self.assertEqual(result[0].output.shape, (*ids.shape, self.table.width))

    def test_bags(self):
        self.prepare()
        args = [
            row([0, 0, 3, 5, 5, 6, 1], offsets=[0, 2, 2, 6, 7]),
            row([4, 3, 4, 0], offsets=[0, 1, 4, 4], dtype="u8"),
            row([], offsets=[0]),
        ]
        for mode in ("sum", "mean", "max"):
            self.check(args, pool=mode, padding=0, frequency=True)

    def test_weighted(self):
        self.prepare()
        self.check([row([], weights=[]), row([0, 1, 5, 5], weights=[3, 0, -1, 2]),
                    row(5, weights=.125)], weighted=True, padding=0)
        self.check([row([2, 2, 2, 2], offsets=[0, 1, 4], weights=[-2, 5, 1, 0]),
                    row([1, 6], offsets=[0, 0, 2], weights=[0, .5]),
                    row([6, 0], offsets=[0, 2], weights=[.125, -1])],
                   pool="sum", weighted=True, padding=1, frequency=True, average=True)

    def test_empty(self):
        self.prepare()
        args = [row([]), row([2, 2]), row([2])]
        _, backward = self.check(args, padding=2)
        self.assertFalse(any(item.gradient.size for item in backward))
        for mode in ("sum", "mean", "max"):
            self.check([row([], offsets=[0, 0]), row([], offsets=[0]), row([2], offsets=[0, 1])],
                       pool=mode, padding=2)

    def test_maxima_ties(self):
        table = emb.Table.balanced(4, 3, 2, dtype="f2")
        data = np.array([[1, -1, -0.], [1, -2, 0], [0, -1, -1], [2, -1, 0]], "f2")
        self.prepare(table, data)
        args = [row([0, 1, 2, 0], offsets=[0, 4]), row([2, 1, 3], offsets=[0, 3])]
        result, _ = self.check(args, pool="max")
        self.assertEqual(result[0].tape._adjoint.winners[0, 0], 0)
        forward = self.forward(args, emb.Embedding(table, pool="max"))
        self.assertTrue(np.signbit(forward[0].output[0, 2]))
        gradients = self.run_ranks(lambda i: forward[i].backward(np.ones((1, 3), "f4")))
        np.testing.assert_array_equal(gradients[0].gradient.dense(), [[1, 1, 1], [0, 0, 1]])
        np.testing.assert_array_equal(gradients[1].gradient.dense(), [[0, 1, 0], [1, 0, 0]])

    def test_sparse_reads(self):
        self.prepare(emb.Table.split((50, 50), 4))
        values = [row([0, 1, 1, 35, 36, 54]), row([36, 37, 38, 54, 99])]
        results, _ = self.check(values)
        self.assertEqual([x.work.owner_runs for x in results], [2, 2])
        self.assertEqual([x.work.shared_queries for x in results], [1, 1])
        self.assertEqual([x.work.logical_reads for x in results], [6*16, 2*16])

    def test_tape_independence(self):
        self.prepare(emb.Table.balanced(6, 3, 2))
        args = [row([0, 3, 3], weights=[.5, -1, 2]), row([5], weights=[3])]
        forward = self.forward(args, emb.Embedding(self.table, weighted=True))
        for i, shard in enumerate(self.shards):
            with shard.bundle() as bundle, bundle.at(self.table.name) as tensor:
                tensor.write(np.zeros_like(tensor.read()))
            args[i]["ids"].fill(1)
            args[i]["weights"].fill(0)
            forward[i].output.fill(0)
            shard.close()
        for factor in (1., -.25):
            gradients = self.run_ranks(lambda i: forward[i].backward(
                np.full_like(forward[i].output, factor)))
            for rank, points in enumerate(([0, 3, 3], [5])):
                values = self.data[points].sum(axis=1) * factor
                np.testing.assert_array_equal(gradients[rank].sample_weights, values)
            np.testing.assert_array_equal(gradients[0].gradient.dense()[0], np.full(3, factor*.5))
            np.testing.assert_array_equal(gradients[1].gradient.dense()[0], np.full(3, factor))

    def test_bfloat(self):
        table = emb.Table.split([0, 3], 1, dtype="bfloat16")
        bits = np.array([[0x3f80], [0x4000], [0x4040]], "u2")
        self.prepare(table, bits, bits=True)
        outputs = self.forward([row([1, 2]), row([0])], emb.Embedding(table))
        np.testing.assert_array_equal(outputs[0].output, [[2], [3]])
        np.testing.assert_array_equal(outputs[1].output, [[1]])

    def test_fp8(self):
        if importlib.util.find_spec("ml_dtypes") is None:
            self.skipTest("requires optional numeric FP8 dtypes")
        table = emb.Table.balanced(5, 4, 2, dtype="float8_e4m3fn")
        data = np.arange(20, dtype="f4").reshape(5, 4).astype(table.scalar.dtype)
        self.prepare(table, data)
        self.check([row([4, 2, 0]), row([1, 3])])

    def test_nonfinite_unselected(self):
        table = emb.Table.balanced(3, 2, 2)
        values = np.array([[1, 2], [np.nan, np.inf], [3, 4]], "f4")
        self.prepare(table, values)
        output = self.forward([row([0]), row([2])], emb.Embedding(table))
        np.testing.assert_array_equal(output[0].output, [[1, 2]])
        np.testing.assert_array_equal(output[1].output, [[3, 4]])

    def test_large_cancellation(self):
        table = emb.Table.balanced(4, 1, 2)
        values = np.array([[2**80], [1], [-2**80], [0]], "f4")
        self.prepare(table, values)
        args = [row([0, 1, 2], offsets=[0, 3]), row([], offsets=[0])]
        outputs = self.forward(args, emb.Embedding(table, pool="sum"))
        self.assertEqual(outputs[0].output.item(), 1)
        outputs = self.forward([row([1, 1]), row([1])], emb.Embedding(table))
        upstream = [np.array([[2**80], [1]], "f4"), np.array([[-2**80]], "f4")]
        result = self.run_ranks(lambda i: outputs[i].backward(upstream[i]))
        self.assertEqual(result[0].gradient.values.item(), 1)

    def test_signed_stride_and_padding(self):
        table = emb.Table.balanced(9, 3, 2)
        self.prepare(table)
        for rank, lease in enumerate(self.leases):
            a, b = table.interval(rank)
            stored = np.full((b-a, 8), np.nan, dtype="f4")
            stored[::-1, 6:0:-2] = self.data[a:b]
            with t.Tensor.from_array(lease, stored) as raw, raw[::-1, 6:0:-2] as view:
                with t.Bundle(lease, {table.name: view}) as source:
                    self.shards[rank] = self.own(table.local(rank).bind(source))
        self.check([row([0, 4, 5, 8]), row([0, 2, 5, 6, 7])])
