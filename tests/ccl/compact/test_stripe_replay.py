# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
import struct
from unittest.mock import patch

import numpy as np

from aigpu_ccl import owner, retrieval as r
from compact_case import Typed
from retrieval_case import filters
from scoring_case import same


class Replay(Typed):
    def direct(self, rank):
        return r.Batches(self.index_at(rank))

    def test_new_exclusions_and_precision(self):
        counts = (2, 4, 0)
        limits = r.Limits(queries=2)
        data = self.split()
        def first(i):
            program = r.Packing(self.direct(i))
            return program.search(self.groups[i], self.shards[i], data[i], limits=limits)
        initial = self.run_ranks(first)
        record = initial[0].stripes.encode()
        script = r.Stripes.decode(record)
        self.assertEqual(script.ends, (2, 4, 6))
        self.assertEqual(script.counts, counts)
        self.assertEqual(script.total, 6)
        self.assertEqual(script.size, 3)
        for rank, result in enumerate(initial):
            self.assertEqual(script, result.stripes)
            self.assertEqual(record, result.stripes.encode())
            spans = list(script.windows(rank))
            self.assertEqual(sum(x.stop - x.start for x in spans), counts[rank])
            self.assertEqual(tuple(x.counts for x in spans), ((1, 1, 0), (1, 1, 0), (0, 2, 0)))

        # Different weights, source encodings, exclusions and metric.
        replacement = self.data * -1
        shards = self.distribute(self.table.placement, {self.table.name: replacement})
        raw = self.split(np.int8)
        denied = [[[1], [1, 3]], [[], [2], [2, 4], [2, 4, 5]], []]
        def second(i):
            changed = self.index_at(i, query="i8", compact=False, metric="cosine", block_rows=1)
            return script.replay(r.Batches(changed), self.groups[i], shards[i], raw[i],
                                 context=b"v2", exclude=filters(denied[i]), limits=limits)
        actual = self.run_ranks(second)
        plain = replace(self.index, metric="cosine")
        expected = self.run_ranks(lambda i: plain.search(
            self.groups[i], shards[i], raw[i].astype("f4"), exclude=filters(denied[i])))
        for rank, result in enumerate(actual):
            same(self, result.matches, expected[rank].matches)
            self.assertEqual(result.context, b"v2")
            self.assertEqual(result.stripes, script)
            self.assertEqual(len(result.rounds), script.passes)
            self.assertEqual(result.planning_bytes, len(record) + 3 * 3 * 4)
            self.assertEqual(result.volume.saved_gather, 54)
            self.assertEqual(result.profile(group=True).samples, 9)
            for offer, work in zip(result.offers, result.rounds, strict=True):
                self.assertEqual(offer.forecast, work.execution.forecast)
                self.assertEqual(offer.forecast.shape.encoding, owner.Encoding("i8", "f32"))
            self.assertEqual(tuple(x.exclusions for x in result.offers),
                             ((1, 0, 0), (2, 1, 0), (0, 5, 0)))
            self.assertGreater(result.retained, 0)

    def test_empty_replay(self):
        script = r.Stripes((0, 0, 0), ())
        self.assertEqual(script, r.Stripes.decode(script.encode()))
        data = np.empty((0, 3), dtype="f2")
        results = self.run_ranks(lambda i: script.replay(
            self.direct(i), self.groups[i], self.shards[i], data))
        for result in results:
            self.assertEqual(result.rounds, ())
            self.assertEqual(result.offers, ())
            self.assertEqual(result.volume, r.Volume())
            self.assertIsNone(result.profile())

    def test_shape_changes_are_rejected(self):
        script = r.Stripes((2, 5, 0), (3, 7))
        self.reject(lambda i: script.replay(self.direct(i), self.groups[i],
                                           self.shards[i], self.split()[i]), (ValueError,))

    def test_all_endpoints_agreed(self):
        def run(i):
            script = r.Stripes((2, 4, 0), (2 + (i == 1), 6))
            return script.replay(self.direct(i), self.groups[i], self.shards[i], self.split()[i])
        self.reject(run, (ValueError,))

    def test_preflight_rechecks_even_the_last_scan(self):
        script = r.Stripes((2, 4, 0), (1, 2, 6))
        def run(i):
            limits = r.Limits(links=r.Links(gather=22 if i == 2 else 30))
            return script.replay(self.direct(i), self.groups[i], self.shards[i], self.split()[i],
                                 limits=limits)
        with patch.object(owner.Engine, "begin", side_effect=AssertionError("started prematurely")):
            self.reject(run, (ValueError,))

    def test_schedule_validation(self):
        for ends in ([], [1], [2, 2], [2, 1, 2], [1, 3], [0, 2]):
            with self.assertRaises(ValueError):
                r.Stripes((2, 0), ends)
        with self.assertRaises(TypeError):
            r.Stripes((2, 0), [True, 2])
        with self.assertRaises(ValueError):
            r.Stripes((), ())
        with self.assertRaisesRegex(ValueError, "source rank"):
            list(r.Stripes((1,), (1,)).windows(-1))

    def test_loader(self):
        raw = r.Stripes((2, 1, 0), (1, 3)).encode()
        with self.assertRaises(TypeError):
            r.Stripes.decode(bytearray(raw))
        for data in (raw[:3], raw[:-4], raw + b"junk", b"RPS0" + raw[4:],
                     raw[:-4] + bytes(4), struct.pack("<4sII", b"RPS1", 1, 2**31)):
            with self.assertRaises(ValueError):
                r.Stripes.decode(data)
