# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
import os
import unittest
from unittest.mock import patch

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import embedding, evaluation, owner, ranker, retrieval as r
from aigpu_ccl.retrieval import operands, ranking
from compact_case import Typed, values
from managed_case import equal
from scoring_case import same


class Formats(Typed):
    def pair(self, sources, policy, *, metric="dot", compact=True, verify=True):
        plain = replace(self.index, metric=metric)
        expected = self.run_ranks(lambda i: plain.search(
            self.groups[i], self.shards[i], c.decode(sources[i])))
        def execute(i):
            index = self.index_at(i, query=policy, compact=compact, metric=metric, verify=verify)
            return index.search(self.groups[i], self.shards[i], sources[i])
        results = self.run_ranks(execute)
        encoding = owner.Encoding.from_dtypes(sources[0].dtype,
                                               self.data.dtype if compact else np.float32)
        total = sum(map(len, sources))
        for i, record in enumerate(results):
            same(self, record.matches, expected[i].matches)
            self.assertEqual(record.work.backend, "host")
            self.assertEqual(record.work.encoding, encoding)
            self.assertEqual(record.work.volume, record.work.execution.forecast.volume)
            self.assertEqual(record.work.query_bytes, total * 3 * encoding.query_bytes)
            self.assertEqual(record.work.volume.saved_gather, total * 3 * (4 - encoding.query_bytes))
            self.assertEqual(record.work.volume.device, 0)
            self.assertEqual(record.work.execution.group.verified, verify)
            self.assertEqual(record.work.execution.forecast.plan.scan_rows, record.work.rows)
            self.receipt(record.receipt, i, 0)
        all_ranks = r.Volume.summarize(x.work for x in results)
        self.assertEqual(all_ranks.send, all_ranks.receive)
        self.assertEqual(all_ranks.gather, total * 3 * encoding.query_bytes * self.size)
        self.assertEqual(all_ranks.collective, all_ranks.gather + 2 * all_ranks.send)
        return results

    def test_direct_and_widened_table(self):
        for dtype, kind in [(np.float32, "f32"), (np.float16, "f16"), (np.int8, "i8")]:
            for compact in (True, False):
                self.pair(self.split(dtype), kind, compact=compact)
                self.pair(self.split(dtype), kind, metric="cosine", compact=compact, verify=False)

    def test_bf16_bits(self):
        sources = [c.encode(matrix, np.uint16) for matrix in self.split(np.float32)]
        sources[0][0, 0] = 0x8001
        self.pair(sources, "bf16")
        self.pair(sources, "bf16", metric="cosine")

    @unittest.skipUnless(os.getenv("AIGPU_TEST_ML_DTYPES"), "optional BF16 and FP8")
    def test_full_scalar_matrix(self):
        import ml_dtypes as ml

        kinds = (np.float32, np.float16, ml.bfloat16, ml.float8_e4m3fn, ml.float8_e5m2, np.int8)
        for table in kinds[:-1]:
            self.data = values(table)
            self.table = embedding.Table.split((1, 5, 0), 3, dtype=table).permute((2, 0, 1))
            self.shards = self.distribute(self.table.placement, {self.table.name: self.data})
            self.index = r.Index(self.table, 4, padding=2)
            for query in kinds:
                with self.subTest(table=table, query=query):
                    kind = owner.Encoding.from_dtypes(query, table).queries
                    self.pair(self.split(query), kind, metric="cosine")
        # Raw and typed BF16 sources must use the same wire code.
        source = self.split(ml.bfloat16)
        self.pair([source[0].view(np.uint16), source[1], source[2]], "bf16")

    def test_zero_expansion(self):
        data = self.split()
        def search(i):
            index = self.index_at(i, verify=False)
            return index.search(self.groups[i], self.shards[i], data[i])
        with patch.object(operands, "decode", side_effect=AssertionError("decoded queries")):
            with patch.object(ranking, "decode", side_effect=AssertionError("decoded catalog")):
                results = self.run_ranks(search)
        self.assertEqual(results[0].work.execution.group.compared, 0)

    def test_evaluation(self):
        truth = [evaluation.Judgments.single(np.full(n, 2, dtype="i4")) for n in (2, 4, 0)]
        def run(i, typed):
            index = self.index_at(i) if typed else self.index
            data = self.split(np.float16 if typed else np.float32)
            check = evaluation.Evaluator(index, evaluation.Policy((1, 2, 3)), capacity=2)
            return check.run(self.groups[i], self.shards[i], data[i], truth[i], keep=True)
        original = self.run_ranks(lambda i: run(i, False))
        direct = self.run_ranks(lambda i: run(i, True))
        for result, baseline in zip(direct, original):
            same(self, result.matches, baseline.matches)
            self.assertEqual(result.report, baseline.report)
            self.assertEqual(len(result.rounds), 3)
            self.assertEqual(sum(x.search.volume.saved_gather for x in result.rounds), 36)

    def test_train_encoded_query(self):
        states = [item.state for item in self.state()]
        before = [state.inspect() for state in states]
        targets = [np.full(n, 4, dtype="i4") for n in (2, 4, 0)]
        def run(i, typed):
            index = self.index_at(i, query="bf16") if typed else self.index
            data = self.split(np.float32)[i]
            vectors = c.encode(data, np.uint16) if typed else data
            return index.train(self.groups[i], states[i], vectors, targets[i], margin=.12)
        original = self.run_ranks(lambda i: run(i, False))
        direct = self.run_ranks(lambda i: run(i, True))
        for i, (result, baseline) in enumerate(zip(direct, original)):
            same(self, result.matches, baseline.matches)
            self.assertEqual(result.objective.mean, baseline.objective.mean)
            for key in ("queries", "rows", "local"):
                self.assertEqual(getattr(result.objective, key).tobytes(),
                                 getattr(baseline.objective, key).tobytes())
            equal(before[i], states[i].inspect())


class Validation(Typed):
    def test_modes(self):
        with self.assertRaises(ValueError):
            self.index_at(0, query="binary")
        with self.assertRaises(TypeError):
            self.index_at(0, compact=1)
        with self.assertRaisesRegex(ValueError, "pooled histories"):
            ranker.Resources(scorer=self.index_at(0).scorer)

    @unittest.skipUnless(os.getenv("AIGPU_OWNER_V1_LIBRARY"), "original owner DSO")
    def test_previous_library(self):
        with owner.Engine.host(os.environ["AIGPU_OWNER_V1_LIBRARY"]) as previous:
            self.assertFalse(previous.typed)
            for values in ({"compact": True}, {"queries": "i8"}):
                with self.assertRaises(c.CollectiveError) as raised:
                    r.Scorer(previous, **values)
                self.assertEqual(raised.exception.status, c.Status.UNSUPPORTED)
            legacy = replace(self.index, scorer=r.Scorer(previous))
            self.assertEqual(legacy.encoding, owner.Encoding())
            self.assertEqual(legacy.forecast(0, (1, 0, 0)).shape.encoding, owner.Encoding())

    def test_all_fp16_bf16_codes(self):
        # Both representations have nonfinite intervals on either
        # side of the sign bit. Mix the tails with opposite signs.
        values = np.arange(65536, dtype=np.uint16)
        for kind, dtype, limit in [("bf16", np.uint16, 0x7f80),
                                   ("f16", np.float16, 0x7c00)]:
            fmt = owner.Encoding(kind)
            finite = (values & 0x7fff) < limit
            batch = values[finite].view(dtype).reshape(1, -1)
            self.assertIs(operands.queries(batch, batch.shape, fmt), batch)
            for invalid in values[~finite]:
                row = np.array([[0, invalid, 0x8000]], "u2").view(dtype)
                with self.assertRaises(ValueError):
                    operands.queries(row, row.shape, fmt)

    @unittest.skipUnless(os.getenv("AIGPU_TEST_ML_DTYPES"), "optional FP8")
    def test_all_fp8_codes(self):
        import ml_dtypes as ml

        for dtype in (ml.float8_e4m3fn, ml.float8_e5m2):
            fmt = owner.Encoding.from_dtypes(dtype, np.float32)
            for value in np.arange(256, dtype=np.uint8):
                vector = np.array([[value, 0, 129]], dtype="u1").view(dtype)
                if np.isfinite(vector[0, 0]):
                    self.assertIs(operands.queries(vector, vector.shape, fmt), vector)
                else:
                    with self.assertRaises(ValueError):
                        operands.queries(vector, vector.shape, fmt)

    def test_disagreement(self):
        data = self.split()
        self.reject(lambda i: self.index_at(i, compact=i != 0).search(
            self.groups[i], self.shards[i], data[i]), (ValueError,))

    def test_same_width_disagreement(self):
        data = self.split()
        self.reject(lambda i: self.index_at(i, query="f16" if i else "bf16").search(
            self.groups[i], self.shards[i], data[i] if i else data[i].view("u2")), (ValueError,))

    def test_nonfinite_query(self):
        data = self.split()
        data[0][1, 1] = -np.inf
        self.reject(lambda i: self.index_at(i).search(
            self.groups[i], self.shards[i], data[i]), (ValueError,))

    def test_source_must_match(self):
        data = self.split()
        self.reject(lambda i: self.index_at(i, query="bf16").search(
            self.groups[i], self.shards[i], data[i]), (TypeError,))
