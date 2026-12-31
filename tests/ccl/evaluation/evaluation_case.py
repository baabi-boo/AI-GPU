# SPDX-License-Identifier: Apache-2.0
"""Standalone serial ranking oracle and live multi-rank setup."""

from collections import Counter
from dataclasses import dataclass
import json
import math

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as emb
import aigpu_ccl.evaluation as ev
import aigpu_ccl.retrieval as rt
from managed_case import Case


def pack(rows):
    offsets = np.cumsum([0, *map(len, rows)], dtype="u8")
    ids = np.array([item for row in rows for item in row], dtype="i4")
    return offsets, ids


@dataclass
class Query:
    vector: list
    judgments: dict
    weight: float = 1.0
    cohort: int = 0
    blocked: tuple = ()

    def search(self, index, catalog):
        data = catalog.astype("f8")
        question = np.asarray(self.vector, dtype="f4").astype("f8")
        if index.metric == "l2":
            score = -np.sum((data - question) ** 2, axis=1)
        elif index.metric == "cosine":
            denominator = np.linalg.norm(data, axis=1) * np.linalg.norm(question)
            score = np.divide(data @ question, denominator, where=denominator > 0,
                              out=np.zeros(len(data)))
        else:
            score = data @ question
        allowed = set(range(len(data))) - set(self.blocked) - {index.padding}
        return sorted(allowed, key=lambda i: (-score[i], i))[:index.k]

    def assess(self, ranked, policy, k):
        positives = {i: v for i, v in self.judgments.items() if v > 0}
        if policy.filtered == "drop":
            for row in self.blocked:
                positives.pop(row, None)
        if not self.weight or (not positives and policy.empty == "skip"):
            return 0, 0, 0, 0, [0.0] * 8
        selected = ranked[:k]
        ranks = [i for i, row in enumerate(selected, 1) if row in positives]
        hits, total, slots = len(ranks), len(positives), len(selected)
        def dcg(scores):
            value = 0
            for i, grade in enumerate(scores[:k], 2):
                gain = grade if policy.gain == "linear" else 2**grade - 1
                value += gain / math.log2(i)
            return value
        observed = dcg([positives.get(row, 0) for row in selected])
        ideal = dcg(sorted(positives.values(), reverse=True))
        ap = sum(i / p for i, p in enumerate(ranks, 1))
        scores = [
            int(bool(hits)),
            1 / ranks[0] if hits else 0,
            ap / min(total, k) if total else 0,
            observed / ideal if ideal else 0,
            hits / k,
            hits / slots if slots else 0,
            hits / total if total else 0,
            2 * hits / (k + total),
        ]
        return self.weight, hits, slots, total, scores


def prepare(questions, width, segments):
    queries = np.array([x.vector for x in questions], dtype="f4").reshape(len(questions), width)
    items = [item.judgments for item in questions]
    rows = pack(items)
    grades = np.array([value for x in items for value in x.values()], dtype="f8")
    weights = np.array([x.weight for x in questions], dtype="f8")
    cohorts = np.array([x.cohort for x in questions], dtype="i8") if segments else None
    labels = ev.Judgments(*rows, grades=grades, weights=weights, cohorts=cohorts)
    return queries, labels, pack([x.blocked for x in questions])


class Evaluation(Case):
    def begin(self, data=None, lengths=(0, 2, 4), k=4, padding=0, metric="dot"):
        self.start(len(lengths))
        if data is None:
            data = np.array([[100, 100], [1, 0], [1, 0], [0, 1], [2, 1], [1, 2]], "f4")
        self.data = data
        self.table = emb.Table.split(lengths, data.shape[1], dtype=data.dtype)
        self.table = self.table.permute(tuple(reversed(range(len(lengths)))))
        self.shards = self.distribute(self.table.placement, {self.table.name: data})
        self.index = rt.Index(self.table, k, metric, padding=padding, block_rows=2)

    def check(self, items, rankings, policy, group):
        self.assertEqual(group.queries, len(items))
        for k in policy.cutoffs:
            score = group[k]
            counts = Counter(row for rows in rankings for row in rows[:k])
            positions = sum(counts.values())
            self.assertEqual(score.catalog.positions, positions)
            self.assertEqual(score.catalog.unique, len(counts))
            self.assertEqual(score.catalog.maximum, max(counts.values(), default=0))
            self.assertEqual(score.catalog.squared, sum(n * n for n in counts.values()))
            probabilities = [n / positions for n in counts.values()]
            self.assertAlmostEqual(score.catalog.concentration, sum(p**2 for p in probabilities))
            self.assertAlmostEqual(score.catalog.top_share, max(probabilities, default=0.0))
            entropy = -sum(p * math.log(p) for p in probabilities)
            self.assertAlmostEqual(score.catalog.entropy, entropy)
            expected_items = math.exp(entropy) if positions else 0
            self.assertAlmostEqual(score.catalog.effective_items, expected_items)
            names = ("hit_rate", "reciprocal_rank", "average_precision", "ndcg", "precision",
                     "available_precision", "recall", "f1")
            reference = np.zeros(len(names))
            weight_sum = 0
            hits = slots = positives = used = 0
            for query, rows in zip(items, rankings):
                weight, h, s, p, values = query.assess(rows, policy, k)
                hits += h
                slots += s
                positives += p
                used += int(bool(weight))
                weight_sum += weight
                reference += weight * np.array(values)
            self.assertEqual((score.hits, score.slots, score.positives), (hits, slots, positives))
            self.assertEqual(group.used, used)
            self.assertAlmostEqual(group.weight, weight_sum)
            self.assertAlmostEqual(score.micro_precision, hits / max(1, slots))
            self.assertAlmostEqual(score.micro_recall, hits / max(1, positives))
            self.assertAlmostEqual(score.micro_f1, 2 * hits / max(1, positives + slots))
            if weight_sum:
                reference /= weight_sum
            actual = [getattr(score, name) for name in names]
            np.testing.assert_allclose(actual, reference, atol=1e-14, rtol=1e-13)

    def run_model(self, batches, policy, capacity=3, *, states=None, keep=True):
        plan = ev.Evaluator(self.index, policy, capacity=capacity)
        def run(i):
            inputs, labels, exclude = prepare(batches[i], self.table.width, policy.cohorts)
            shard = self.shards[i] if states is None else states[i].state
            options = {} if states else dict(versions=shard.versions(), context=b"generation 1")
            return plan.run(self.groups[i], shard, inputs, labels, exclude=exclude, keep=keep,
                            call=c.Call(151), **options)
        results = self.run_ranks(run)
        overall = results[0].report
        self.assertEqual(json.loads(overall.json()), overall.as_dict())
        positions = overall[policy.depth].catalog.positions
        self.assertEqual(sum(r.impressions for r in results), positions)
        self.assertEqual(sum(r.products for r in results),
                         self.table.rows * self.table.width * sum(map(len, batches)))
        self.assertEqual(sum(r.exposure_bytes for r in results),
                         sum(x.exposure.received_bytes for r in results for x in r.rounds))
        all_items, expected = [], []
        for i, (result, batch) in enumerate(zip(results, batches)):
            self.receipt(result.receipt, i, 151)
            self.boards[i].audit()
            self.assertEqual(result.report, overall)
            self.assertEqual(result.schedule.counts, tuple(map(len, batches)))
            self.assertEqual(len(result.rounds), result.schedule.rounds)
            identity = states[i].state.identity if states else b"generation 1"
            self.assertEqual(result.context, identity)
            self.assertEqual(result.matches is not None, keep)
            for j, item in enumerate(batch):
                ids = item.search(self.index, self.data)
                if keep:
                    self.assertFalse(result.matches.ids.flags.writeable)
                    self.assertEqual(result.matches.counts[j], len(ids))
                    np.testing.assert_array_equal(result.matches.ids[j, :len(ids)], ids)
                    np.testing.assert_array_equal(result.matches.ids[j, len(ids):], -1)
                all_items.append(item)
                expected.append(ids)
        self.check(all_items, expected, policy, overall.overall)
        for i, name in enumerate(policy.cohorts):
            cases = [j for j, q in enumerate(all_items) if q.cohort == i]
            self.check([all_items[j] for j in cases], [expected[j] for j in cases],
                       policy, overall.cohort(name))
        return results
