# SPDX-License-Identifier: Apache-2.0
"""Launch and storage admission, exact statistics and schedule regeneration."""

from dataclasses import replace
from fractions import Fraction
import json
import math
from random import Random
import unittest

from aigpu_ccl import checkpoint as cp, rankcheck as c, rankplan as p
from aigpu_ccl.rankcheck.planning import reconstruct
from aigpu_ccl.rankcheck.statistics import distribution, paired, summarize

from paired_case import POLICY, SESSIONS, SMALL, STUDY


class Protocol(unittest.TestCase):
    def test_order(self):
        for name in ("baseline", "proposed"):
            for pairs in (1, 2, 3):
                options = c.Protocol(first=name, pairs=pairs, warmups=1, epoch=11)
                stages = tuple(options.schedule(3))
                self.assertEqual(stages[0].side, name)
                self.assertEqual([stage.epoch for stage in stages], list(range(11, 11 + 6 * (pairs + 1), 3)))
                self.assertEqual([stage.warmup for stage in stages], [True] * 2 + [False] * (2 * pairs))
                for index, stage in enumerate(stages):
                    self.assertEqual((stage.index, stage.position), divmod(index, 2))
                    self.assertEqual(stage.optimized, stage.side == "proposed")
                    if index:
                        self.assertEqual(stage.side != stages[index - 1].side, bool(index % 2))
                self.assertEqual(len({stage.name for stage in stages}), len(stages))

    def test_field_limits(self):
        for key, bad in {
            "pairs": (True, 1.0, 0, 65), "warmups": (-1, 17, False), "epoch": (0, 1 << 64),
            "processes": (0, 65537), "samples": (-1, 65), "first": ("", "candidate", None),
            "partitions": (-1, 0, 129), "report_bytes": (0, 1 << 30),
            "arrays": (0, (1 << 32) + 1), "checkpoint_bytes": (-1, 1 << 52),
            "updates": (-1, 1 << 29),
        }.items():
            for entry in bad:
                with self.subTest(key=key, value=entry), self.assertRaises((TypeError, ValueError)):
                    c.Protocol(**{key: entry})
        high = (1 << 64) - 6
        self.assertEqual(tuple(c.Protocol(epoch=high).schedule(3))[-1].epoch, high + 3)
        with self.assertRaises(ValueError):
            tuple(c.Protocol(epoch=high + 1).schedule(3))
        with self.assertRaises(TypeError):
            c.Restart("file", 1)
        with self.assertRaises(TypeError):
            c.plan(SMALL, SESSIONS, start=1)
        with self.assertRaises(TypeError):
            c.plan(SMALL, SESSIONS, protocol={})

    def test_resource_envelope(self):
        options = c.Protocol(pairs=2, warmups=1)
        job = c.plan(STUDY, SESSIONS, policy=POLICY, protocol=options)
        schedule = job.envelope
        self.assertEqual(schedule.processes, 36)
        self.assertEqual(schedule.groups, 18)
        self.assertEqual(schedule.updates, 18)
        self.assertEqual(schedule.checkpoint_bytes,
                         sum(schedule.retention(slot).bytes for slot in schedule.slots))
        for slot in schedule.slots:
            items = schedule.branch(slot)
            self.assertEqual(schedule.retention(slot).entries, 2)
            self.assertEqual([item.generation for item in items], [1, 2])
            self.assertEqual([item.number for item in items], [1, 2])
            self.assertEqual([item.ranks for item in items], [2, 3])
            self.assertEqual([item.updates for item in items], [2, 3])
            for row in items:
                self.assertGreater(row.maximum - row.manifest, row.logical)
        for key in ("checkpoint_bytes", "updates", "processes"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                changed = replace(options, **{key: getattr(schedule, key) - 1})
                c.plan(STUDY, SESSIONS, policy=POLICY, protocol=changed)
        exact = replace(options, checkpoint_bytes=schedule.checkpoint_bytes, updates=18, processes=36)
        self.assertEqual(c.plan(STUDY, SESSIONS, policy=POLICY, protocol=exact).envelope, schedule)
        with self.assertRaisesRegex(ValueError, "report size"):
            c.plan(STUDY, SESSIONS, protocol=c.Protocol(report_bytes=1))
        with self.assertRaisesRegex(ValueError, "logical array"):
            c.plan(STUDY, SESSIONS, protocol=c.Protocol(arrays=5))
        with self.assertRaisesRegex(ValueError, "baseline placement"):
            policy = p.Policy(workers=((p.Worker(8), p.Worker()), None, None))
            c.plan(STUDY, SESSIONS, policy=policy)

    def test_schema_metadata_sizes(self):
        for study in (SMALL, STUDY):
            for index in range(len(study.phases)):
                trainer = study.trainer(SESSIONS, index)
                schema = cp.Schema.optimizer(trainer.optimizer)
                table = cp.Schema(schema.model)
                self.assertGreater(schema.manifest_bytes(cp.Encoding()),
                                   table.manifest_bytes(cp.Encoding()))
                for record in (table, schema):
                    with self.assertRaises(TypeError):
                        record.manifest_bytes(None)

    def test_original_corpus(self):
        proposed = c.plan(STUDY, SESSIONS, policy=POLICY)
        self.assertEqual(reconstruct(proposed.json(), SESSIONS).json(), proposed.json())
        rows = proposed.as_dict()
        rows["advice"]["corpus_id"] = "d" * 64
        with self.assertRaisesRegex(ValueError, "experiment plan changed"):
            reconstruct(json.dumps(rows), SESSIONS)
        with self.assertRaisesRegex(ValueError, "unsupported"):
            reconstruct('{"format":"unknown"}', SESSIONS)


def unpack(value):
    return Fraction(value["numerator"], value["denominator"])


def center(ordered):
    size = len(ordered)
    return Fraction(ordered[(size - 1)//2] + ordered[size//2], 2)


class Statistics(unittest.TestCase):
    def test_extreme_fraction_medians(self):
        self.assertIsNone(distribution([]))
        with self.assertRaises(ValueError):
            summarize(())
        rng = Random(9827)
        for count in range(1, 65):
            values = [Fraction(rng.randint(-1, 1) * rng.getrandbits(80), rng.randrange(1, 1 << 16))
                      for _ in range(count)]
            report = distribution(values)
            values.sort()
            middle = center(values)
            self.assertEqual(unpack(report["minimum"]), values[0])
            self.assertEqual(unpack(report["maximum"]), values[-1])
            self.assertEqual(unpack(report["median"]), middle)
            self.assertEqual(unpack(report["mad"]), center(sorted(abs(x - middle) for x in values)))
            self.assertEqual(unpack(report["p95"]), values[math.ceil(Fraction(count * 95, 100)) - 1])

    def test_zero_and_extreme(self):
        result = paired([(10, 4), (0, 2), (3, 9), (0, 0), (10**50, 10**50 - 1)])
        self.assertEqual(result["zero_baseline"], 2)
        self.assertEqual((result["lower"], result["higher"], result["tied"]), (2, 2, 1))
        self.assertEqual(unpack(result["ratio"]["median"]), Fraction(10**50 - 1, 10**50))
        self.assertEqual(unpack(result["difference"]["median"]), 0)
        self.assertEqual(unpack(result["baseline"]["median"]), 3)
        self.assertEqual(unpack(result["proposed"]["median"]), 4)
        self.assertIsNone(paired([(0, 3)])["ratio"])
