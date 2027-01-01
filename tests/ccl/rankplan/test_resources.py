# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
import json
import os
import subprocess
import sys
import unittest

from aigpu_ccl import rankbench as b, ranker as r, rankplan as p

from plan_case import DATA, POLICY, STUDY, WorkingDirectory


class Configuration(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(p.parse(POLICY.json().encode("utf-8")), POLICY)
        self.assertEqual(p.parse("{}"), p.Policy())
        alt = p.parse('{"workers":[null,[{},{"rows":0}]],"limits":{"bins":60}}')
        self.assertEqual(alt.limits.bins, 60)
        self.assertEqual(alt.workers[1][1], p.Worker(0, 1))

    def test_bad_policy(self):
        for text in (
            '{"worker":[]}', '{"reorder":1}', '{"workers":[true]}', '{"workers":[[]]}',
            '{"workers":[[null]]}', '{"workers":[[{"capacity":0}]]}',
            '{"weights":{"coordinate":-1}}', '{"weights":{"reply_byte":null}}', '{"limits":null}',
            '{"grain":1,"grain":2}', '{"weights":false}', '{"grain":true}', '{"grain":0}',
            '{"slack_bps":-1}', '{"limits":{"routes":0}}', '{"limits":{"distinct":0}}',
            '{"slack_bps":10001}', '{"workers":[[{"rows":false}]]}', '{"workers":[[{"rate":0}]]}',
            '{"workers":[[{"rate":NaN}]]}', '{"workers":[[{"rate":2147483648}]]}',
        ):
            with self.subTest(text=text), self.assertRaises((ValueError, TypeError)):
                p.parse(text)
        with self.assertRaises(ValueError):
            p.parse(b" " * (1 + 2**20))
        with self.assertRaises(ValueError):
            p.Weights(0, 0, 0, 0, 0)
        with self.assertRaises(ValueError):
            p.Range(2, 1)

    def test_worker_group_shape(self):
        with self.assertRaisesRegex(ValueError, "per phase"):
            p.plan(STUDY, DATA, policy=p.Policy(workers=[None]))
        with self.assertRaisesRegex(ValueError, "phase 1"):
            p.plan(STUDY, DATA, policy=p.Policy(workers=(None, (p.Worker(),), None)))
        bad = p.Policy(workers=((p.Worker(5), p.Worker(11)), None, None))
        with self.assertRaisesRegex(ValueError, "cannot hold"):
            p.plan(STUDY, DATA, policy=bad)

    def test_admissions(self):
        for key, limit, reason in (
            ("queries", 2, "queries"), ("contexts", 4, "context items"),
            ("distinct", 2, "distinct rows"), ("routes", 16, "routes"),
            ("steps", 3, "updates"), ("bins", 1, "existing intervals"),
            ("cells", 2, "existing intervals"),
        ):
            config = replace(p.Limits(), **{key: limit})
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, reason):
                p.plan(STUDY, DATA, policy=p.Policy(limits=config))
        equal = p.Policy(limits=p.Limits(queries=43, distinct=17, cells=70, routes=17, steps=4))
        result = p.plan(STUDY, DATA, policy=equal)
        self.assertLessEqual(result.peak_cells, 70)
        strict = replace(equal, limits=replace(equal.limits, contexts=result.history_events))
        self.assertEqual(p.plan(STUDY, DATA, policy=strict).proposed, result.proposed)
        with self.assertRaisesRegex(ValueError, "context items"):
            p.plan(STUDY, DATA, policy=replace(strict, limits=replace(
                strict.limits, contexts=result.history_events - 1)))

    def test_grid_limit(self):
        exact = p.Policy(grain=1, limits=p.Limits(cells=53))
        with self.assertRaisesRegex(ValueError, "regular partition"):
            p.plan(STUDY, DATA, policy=exact)
        enough = replace(exact, limits=p.Limits(cells=54))
        self.assertEqual(p.plan(STUDY, DATA, policy=enough).peak_cells, 54)
        with self.assertRaisesRegex(ValueError, "regular partition"):
            p.plan(STUDY, DATA, policy=replace(enough, reorder=True))
        auto = replace(enough, grain=None, reorder=True)
        advice = p.plan(STUDY, DATA, policy=auto)
        self.assertLessEqual(advice.peak_cells, 54)
        self.assertGreater(advice.phases[1].grain, 1)
        with self.assertRaisesRegex(ValueError, "ten workers"):
            p.plan(replace(STUDY, phases=(b.Phase(11, 1),)), DATA, policy=p.Policy(reorder=True))

    def test_storage_limit(self):
        study = replace(STUDY, model=replace(STUDY.model, rows=1092, width=11),
                        phases=(b.Phase(2, 2),), limits=b.Limits(system_bytes=262144))
        data = r.Sessions.from_sequences(((1, 2, 3, 4, 5),), 1092, holdout=2)
        plan = p.plan(study, data, policy=p.Policy(grain=11))
        for owner in plan.phases[0].after.owners:
            with self.subTest(rank=owner.rank):
                self.assertLess(owner.capacity, study.model.rows)
                self.assertGreaterEqual(owner.capacity, study.model.rows // 2)
                for extra in (0, 1):
                    size = owner.capacity + extra
                    lengths = (size, study.model.rows - size)
                    if owner.rank:
                        lengths = lengths[::-1]
                    varied = replace(study, phases=(b.Phase(2, 2, lengths),))
                    if extra:
                        with self.assertRaisesRegex(ValueError, "system page"):
                            b.plan(varied, data)
                    else:
                        b.plan(varied, data)

    def test_schedule_cursor(self):
        source = replace(STUDY, phases=(b.Phase(2, 0),))
        with self.assertRaisesRegex(ValueError, "first phase"):
            p.plan(source, DATA)
        gate = p.plan(source, DATA, updates=2**64 - 1)
        self.assertEqual(gate.prediction.first_update, 2**64 - 1)
        self.assertEqual(gate.phases[0].evaluations, 1)
        with self.assertRaises(ValueError):
            p.plan(STUDY, DATA, updates=2**64 - 1)


class Command(WorkingDirectory):
    def call(self, *args, status=0):
        env = dict(os.environ)
        env["AIGPU_DRM_LIB"] = "/absent/runtime.so"
        env["AIGPU_CCL_LIBRARY"] = "/absent/transport.so"
        result = subprocess.run([sys.executable, "-B", "-W", "error", "-m", "aigpu_ccl.rankplan",
                                 self.study, self.items, *args],
                                env=env, text=True, capture_output=True, timeout=90)
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertEqual(result.stdout, "")
            self.assertIn("rankplan:", result.stderr)
            return None
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_portable(self):
        self.prepare()
        report = self.call("--policy", self.policy, "--updates", "3")
        advice = p.plan(STUDY, DATA, policy=POLICY, updates=3)
        self.assertEqual(report, json.loads(advice.json()))
        self.assertEqual(report["format"], "aigpu.rankplan.v1")
        self.assertEqual(report["proposed"], self.call("--policy", self.policy, "--recipe", "--updates", "3"))
        new = b.parse(json.dumps(report["proposed"]))
        self.assertEqual(b.plan(new, DATA, updates=3), advice.prediction)
        self.assertEqual(self.call()["initial_updates"], 0)

    def test_rejected(self):
        self.prepare()
        self.call("--updates", "-1", status=1)
        self.policy.write_text('{"reorder":null}')
        self.call("--policy", self.policy, status=1)
        self.study.write_text("{}")
        self.call(status=1)
