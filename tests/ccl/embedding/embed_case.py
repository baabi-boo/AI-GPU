# SPDX-License-Identifier: Apache-2.0
"""Independent dense gather and transpose, treating every token separately."""

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as emb
from managed_case import Case


def direct(data, spec, ids, offsets=None, weights=None):
    width = data.shape[1]
    positions = ids.reshape(-1)
    points = np.arange(ids.size + 1) if offsets is None else offsets
    output = np.zeros((points.size - 1, width), dtype=np.float64)
    transpose = np.zeros((positions.size, width), dtype=np.float64)
    groups = np.zeros(positions.size, dtype=np.int64)
    counts = np.zeros(data.shape[0], dtype=np.int64)
    for bag, (start, end) in enumerate(zip(points, points[1:])):
        tokens = [i for i in range(int(start), int(end)) if positions[i] != spec.padding]
        if not tokens:
            continue
        rows = data[positions[tokens]].astype(np.float64)
        np.add.at(counts, positions[tokens], 1)
        groups[tokens] = bag
        if spec.pool == "max":
            for col in range(width):
                winner = np.argmax(rows[:, col])
                output[bag, col] = rows[winner, col]
                transpose[tokens[winner], col] = 1
        else:
            for j, i in enumerate(tokens):
                factor = 1.0
                if weights is not None:
                    factor = float(weights.reshape(-1)[i])
                elif spec.pool == "mean":
                    factor /= len(tokens)
                output[bag] += rows[j] * factor
                transpose[i] = factor
    shape = (*ids.shape, width) if offsets is None else (offsets.size - 1, width)

    def backward(upstream):
        seed = upstream.reshape(-1, width).astype(np.float64)
        table = np.zeros(data.shape, dtype=np.float64)
        gradient = np.zeros(positions.size, dtype=np.float64)
        for i, row in enumerate(positions):
            if row != spec.padding:
                table[row] += transpose[i] * seed[groups[i]]
                gradient[i] = np.dot(seed[groups[i]], data[row].astype(np.float64))
        samples = None if weights is None else gradient.astype(np.float32).reshape(ids.shape)
        return table, samples
    return output.astype(np.float32).reshape(shape), counts, backward


class Embed(Case):
    def prepare(self, table=None, values=None, *, bits=False):
        if table is None:
            table = emb.Table.split((3, 0, 4), 5).permute((2, 1, 0))
        self.table = table
        self.start(table.size)
        if values is None:
            values = np.arange(table.rows * table.width, dtype=table.scalar.dtype)
            values = values.reshape(table.rows, table.width) - 11
        self.data = values
        self.shards = self.distribute(table.placement, {table.name: values}, bits=bits)

    def forward(self, args, plan, **options):
        def lookup(i):
            return plan.lookup(self.groups[i], self.shards[i], **args[i],
                               versions=self.shards[i].versions(), call=c.Call(13), **options)
        result = self.run_ranks(lookup)
        for rank, item in enumerate(result):
            self.receipt(item.receipt, rank, 13)
            self.assertEqual(item.tape.rank, rank)
            self.assertEqual(item.tape.shape, item.output.shape)
            self.assertEqual(item.tape.options, plan.options)
            self.assertEqual(item.tape.schedule, result[0].tape.schedule)
        return result

    def check(self, args, *, seed=82, **params):
        rng = np.random.default_rng(seed)
        plan = emb.Embedding(self.table, **params)
        reference = [direct(self.data, plan.options, **request) for request in args]
        result = self.forward(args, plan, context=b"weights-1")
        total = sum(parts[1] for parts in reference)
        targets = [rng.normal(size=out.shape).astype("f4") for out, _, _ in reference]
        expected = np.zeros(self.data.shape, dtype="f8")
        weight_gradients = []
        for rank, actual in enumerate(result):
            want, counts, transpose = reference[rank]
            np.testing.assert_allclose(actual.output, want, atol=2e-6, rtol=1e-6)
            self.assertEqual(actual.output.dtype, np.float32)
            self.assertEqual(actual.work.tokens, args[rank]["ids"].size)
            self.assertEqual(actual.work.padding, actual.work.tokens - int(counts.sum()))
            self.assertEqual(actual.work.distinct, np.count_nonzero(counts))
            self.assertEqual(actual.work.duplicate_tokens, counts.sum() - np.count_nonzero(counts))
            low, end = self.table.interval(rank)
            self.assertEqual(actual.work.owner_rows, np.count_nonzero(total[low:end]))
            self.assertEqual(actual.work.owner_occurrences, total[low:end].sum())
            self.assertEqual(actual.work.logical_reads,
                             int(np.count_nonzero(total[low:end])) * self.data.strides[0])
            table, samples = transpose(targets[rank])
            expected += table
            weight_gradients.append(samples)
            actual.output.fill(np.nan)
        for role in ("queries", "replies", "gradients"):
            sent = sum(getattr(x.work.traffic, role + "_sent") for x in result)
            received = sum(getattr(x.work.traffic, role + "_received") for x in result)
            self.assertEqual(sent, received)
        if plan.options.average:
            expected /= self.table.size
        if plan.options.frequency:
            expected /= np.maximum(total[:, None], 1)
        backward = self.run_ranks(lambda i: result[i].backward(targets[i], call=c.Call(15)))
        for rank, item in enumerate(backward):
            self.receipt(item.receipt, rank, 15)
            self.assertEqual(item.lookup, result[rank].tape.sequence)
            self.assertEqual(item.context, b"weights-1")
            self.assertEqual(item.gradient.rank, rank)
            self.assertEqual(item.gradient.table, self.table)
            first, end = self.table.interval(rank)
            ids = np.flatnonzero(total[first:end]) + first
            np.testing.assert_array_equal(item.gradient.ids, ids)
            np.testing.assert_array_equal(item.gradient.counts, total[ids])
            np.testing.assert_array_equal(item.gradient.local, ids - first)
            np.testing.assert_allclose(item.gradient.dense(), expected[first:end],
                                       rtol=2e-6, atol=1e-6)
            self.assertAlmostEqual(item.gradient.norm(), np.linalg.norm(expected[first:end]), 5)
            if weight_gradients[rank] is None:
                self.assertIsNone(item.sample_weights)
            else:
                np.testing.assert_allclose(item.sample_weights, weight_gradients[rank], rtol=1e-6)
            self.boards[rank].audit()
        return result, backward
