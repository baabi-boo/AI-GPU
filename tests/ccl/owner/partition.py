# SPDX-License-Identifier: Apache-2.0
"""Independent ordered partition search and native schedule replay."""

from dataclasses import replace
from itertools import pairwise
import unittest

import numpy as np

from aigpu_ccl import CollectiveError, Status, owner
from oracle import IMAGE, LIBRARY, reference


DESIGN = owner.Shape(11, 1, 9, 8, 7, 3, 9, metric="cosine", exclusions=10,
                     encoding=owner.Encoding("f16", "i8"))
OFFSETS = np.array([0, 1, 2, 2, 5, 7, 8, 10], np.uint64)
EXCLUDED = np.array([0, 9, 0, 2, 4, 1, 5, 6, 3, 10], np.uint32)


def height(shape, policy, limits, device, count, blocked):
    """Independent per-interval admission using explicit input and queue sizes."""
    slots = min(shape.owned, shape.k)
    if (blocked and (count + 1) * 8 > policy.offset_bytes or
            16 * slots * count > policy.reply_bytes or
            count * shape.owned * shape.width > limits.products):
        return 0
    queries = count * shape.width * shape.encoding.query_bytes
    exclusions = 4 * blocked
    inputs = [queries, exclusions, count * 40, 16 * slots * count]
    fixed = sum(inputs)
    seen = 4 * slots
    for tile in range(min(shape.tile, shape.owned), 0, -1):
        table = tile * shape.width * shape.encoding.table_bytes
        if device and fixed + table > limits.device_bytes:
            continue
        scratch = max(*inputs, seen, table) if device else seen
        if fixed + count * 8 + scratch <= limits.host_bytes:
            return tile
    return 0


def optimum(shape, policy, limits, device, offsets):
    """Enumerate all ordered partitions, allowing every window an independent tile."""
    feasible = {}
    for start in range(shape.queries):
        for end in range(start + 1, shape.queries + 1):
            blocked = int(offsets[end] - offsets[start])
            feasible[start, end] = height(shape, policy, limits, device, end - start, blocked)
    best = None
    for bits in range(1 << (shape.queries - 1)):
        points = [0] + [j for j in range(1, shape.queries) if bits & 1 << (j - 1)] + [shape.queries]
        choices = [feasible[a, b] for a, b in pairwise(points)]
        if min(choices) and len(choices) <= policy.passes:
            objective = len(choices), -min(choices)
            if best is None or objective < best:
                best = objective
    return best, feasible


class Partition(unittest.TestCase):
    def check_exhaustive(self, engine, count):
        rng = np.random.default_rng(118)
        success = failure = 0
        for _ in range(count):
            q = int(rng.integers(2, 9))
            offsets = np.cumsum([0, *rng.integers(0, DESIGN.rows + 1, q)], dtype=np.uint64)
            encoding = owner.Encoding(rng.choice(["i8", "f32", "f16", "e4m3fn"]).item(),
                                      rng.choice(["f16", "bf16", "f32", "i8"]).item())
            shape = replace(DESIGN, k=rng.integers(1, 6), width=rng.integers(1, 15), queries=q,
                            tile=rng.integers(1, 14), exclusions=offsets[-1], encoding=encoding)
            rules = owner.Scheduling(passes=rng.integers(1, 9), reply_bytes=rng.integers(32, 480),
                                     offset_bytes=rng.integers(12, 72))
            best, heights = optimum(shape, rules, engine.limits, engine.backend == "simx", offsets)
            if best is None:
                with self.assertRaises(CollectiveError) as issue:
                    owner.schedule(engine, shape, policy=rules, offsets=offsets)
                self.assertEqual(issue.exception.status, Status.RESOURCE_LIMIT)
                failure += 1
                continue
            item = owner.schedule(engine, shape, policy=rules, offsets=offsets)
            self.assertEqual((len(item.windows), -item.common_tile), best)
            self.assertEqual(item.traffic().max_pushes, (shape.owned - 1) // -best[1] + 1)
            self.assertEqual(item.windows[0].first, 0)
            self.assertEqual(item.windows[-1].stop, shape.queries)
            self.assertEqual(sum(w.shape.exclusions for w in item.windows), shape.exclusions)
            for w in item.windows:
                self.assertEqual(w.plan.maximum_tile, heights[w.first, w.stop])
                self.assertEqual(w.begin_id, offsets[w.first])
                self.assertEqual(w.end_id, offsets[w.stop])
                self.assertLessEqual(w.reply_bytes, rules.reply_bytes)
                self.assertLessEqual(w.offset_bytes, rules.offset_bytes)
            success += 1
        self.assertGreater(success, 0)
        self.assertGreater(failure, 0)

    def test_host_exhaustive(self):
        limits = owner.Limits(host_bytes=465, device_bytes=0, products=330)
        with owner.Engine.host(LIBRARY, limits=limits) as engine:
            self.check_exhaustive(engine, 200)

    def replay(self, engine):
        rng = np.random.default_rng(1814)
        table = rng.integers(-128, 128, (9, 8), dtype=np.int8)
        queries = rng.normal(size=(7, 8)).astype(np.float16)
        ids, scores, count = reference(DESIGN, table, queries, OFFSETS, EXCLUDED)
        item = owner.schedule(engine, DESIGN, offsets=OFFSETS)
        traffic = item.traffic()
        self.assertEqual(traffic.passes, 3)
        self.assertEqual(traffic.maximum_products, 9 * 8 * 7)
        self.assertEqual(traffic.query_bytes, queries.nbytes)
        self.assertEqual(traffic.table_bytes, table.nbytes * 3)
        self.assertEqual(traffic.pairs, 21)
        self.assertEqual(traffic.reply_bytes, 3 * 3 * 16)
        self.assertEqual(traffic.offset_bytes, 4 * 8)
        output = []
        reports = []
        for w, batch in item.replay(engine, queries, table, offsets=OFFSETS, exclusions=EXCLUDED):
            self.assertEqual(batch.entries.shape, (w.shape.queries, 3))
            output.append(batch.entries)
            reports.append(batch.receipt)
            # No token remains active while control is with the reader.
            single = owner.Shape(1, 0, 1, 1, 1, 1, 1)
            with engine.begin(single, np.ones((1, 1), "f4")) as interleaved:
                self.assertEqual(interleaved.inspect().remaining, 1)
        actual = np.concatenate(output, axis=0)
        np.testing.assert_array_equal(actual["row"], ids)
        np.testing.assert_array_equal(actual["score"].view(np.uint64), scores.view(np.uint64))
        self.assertEqual(sum(info.considered for info in reports), count)
        for field in ("pushes", "launches", "issued_threads", "upload_bytes", "download_bytes"):
            self.assertEqual(sum(getattr(info, field) for info in reports), getattr(traffic, field))
        self.assertEqual(max(report.pushes for report in reports), traffic.max_pushes)
        return item

    def test_host_replay(self):
        limits = owner.Limits(device_bytes=0, products=216)
        with owner.Engine.host(LIBRARY, limits=limits) as engine:
            item = self.replay(engine)
            self.assertEqual(item.traffic().pushes, 3)
            self.assertEqual(item.traffic().launches, 0)

    @unittest.skipUnless(IMAGE, "select a SimX image")
    def test_simx(self):
        with owner.Engine.simx(LIBRARY, IMAGE, limits=owner.Limits(device_bytes=360),
                               block_threads=4) as engine:
            self.check_exhaustive(engine, 80)
            item = self.replay(engine)
            self.assertEqual(item.common_tile, 5)
            self.assertEqual(item.traffic().launches, 4)
            self.assertEqual(item.traffic().issued_threads, 16)
            self.assertEqual(item.traffic().upload_bytes, 7 * 56 + 40 + 3 * 72)
            self.assertEqual(item.traffic().download_bytes, 7 * 88)

    def test_empty(self):
        with owner.Engine.host(LIBRARY) as engine:
            for shape in (replace(DESIGN, queries=0, exclusions=0),
                          replace(DESIGN, owned=1, padding=1, exclusions=0),
                          replace(DESIGN, owned=0, exclusions=0)):
                item = owner.schedule(engine, shape, policy=owner.Scheduling(reply_bytes=0))
                table = np.zeros((shape.owned, shape.width), np.int8)
                queries = np.zeros((shape.queries, shape.width), np.float16)
                [(window, result)] = item.replay(engine, queries, table)
                self.assertEqual(result.entries.size, 0)
                self.assertEqual(tuple(window.tiles()), ())
                self.assertEqual(item.traffic().passes, 0)
                self.assertEqual(item.common_tile, 0)
                self.assertEqual(item.traffic().max_pushes, 0)

    def test_changed_admission(self):
        queries = np.zeros((7, 8), np.float16)
        table = np.zeros((9, 8), np.int8)
        with owner.Engine.host(LIBRARY) as engine:
            item = owner.schedule(engine, DESIGN, offsets=OFFSETS,
                                  policy=owner.Scheduling(reply_bytes=48))

            def fail(plan, source=OFFSETS, owner_engine=engine):
                with self.assertRaises(ValueError):
                    next(plan.replay(owner_engine, queries, table, offsets=source, exclusions=EXCLUDED))

            shifted = OFFSETS.copy()
            shifted[3] += 1
            fail(item, shifted)
            fail(replace(item, windows=item.windows[:-1]))
            last = item.windows[-1]
            broken = replace(last, plan=replace(last.plan, host_bytes=0))
            fail(replace(item, windows=(*item.windows[:-1], broken)))
            with owner.Engine.host(LIBRARY, limits=owner.Limits(products=1900, device_bytes=0)) as other:
                fail(item, owner_engine=other)
            with self.assertRaises(ValueError):
                next(item.replay(engine, queries, table[:8], offsets=OFFSETS, exclusions=EXCLUDED))

    def test_exhaustion_and_offsets(self):
        with owner.Engine.host(LIBRARY) as engine:
            for rules in ({"reply_bytes": 47}, {"offset_bytes": 15}, {"probes": 1},
                          {"reply_bytes": 48, "passes": 6}):
                with self.assertRaises(CollectiveError) as issue:
                    owner.schedule(engine, DESIGN, offsets=OFFSETS, policy=owner.Scheduling(**rules))
                self.assertEqual(issue.exception.status, Status.RESOURCE_LIMIT)
            wrong = OFFSETS.copy()
            wrong[2] = 3
            for value in (None, wrong, OFFSETS[:-1], OFFSETS.view("i8"), OFFSETS + 1):
                with self.assertRaises((TypeError, ValueError)):
                    owner.schedule(engine, DESIGN, offsets=value)
            impossible = replace(DESIGN, padding=0, exclusions=11)
            with self.assertRaises(ValueError):
                owner.schedule(engine, impossible, offsets=np.array([0] * 7 + [11], np.uint64))
            with self.assertRaises(TypeError):
                owner.Scheduling(probes=False)

    def test_retry_late_failure(self):
        with owner.Engine.host(LIBRARY) as engine:
            item = owner.schedule(engine, DESIGN, offsets=OFFSETS,
                                  policy=owner.Scheduling(reply_bytes=48))
            table = np.zeros((9, 8), np.int8)
            queries = np.zeros((7, 8), np.float16)
            queries[2] = np.inf
            batches = item.replay(engine, queries, table, offsets=OFFSETS, exclusions=EXCLUDED)
            self.assertEqual(next(batches)[0].first, 0)
            self.assertEqual(next(batches)[0].first, 1)
            with self.assertRaises(CollectiveError) as issue:
                next(batches)
            self.assertEqual(issue.exception.status, Status.NON_FINITE)
            queries[2] = 1.
            output = tuple(item.replay(engine, queries, table, offsets=OFFSETS, exclusions=EXCLUDED))
            self.assertEqual(len(output), 7)


if __name__ == "__main__":
    unittest.main(verbosity=2)
