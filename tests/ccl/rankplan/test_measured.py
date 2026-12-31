# SPDX-License-Identifier: Apache-2.0
"""Check estimates against fresh process groups using the actual CCL transports."""

from dataclasses import replace
import json
import os
import unittest

from aigpu_ccl import checkpoint, rankbench as bench, ranker, rankplan as rp

from plan_case import WorkingDirectory, DATA, POLICY, STUDY


class Live(WorkingDirectory):
    def check_program(self, study, data, policy=rp.Policy(), both=False):
        advice = rp.plan(study, data, policy=policy)
        picked = bench.run(advice.proposed, data, self.vault, epoch=97)
        measured = advice.measure(picked)
        self.assertEqual(len(measured), len(study.phases))
        self.assertEqual(sum(row.calls for row in measured), picked.as_dict()["summary"]["calls"])
        for decision, report in zip(advice.phases, measured, strict=True):
            self.assertLessEqual(report.peak, decision.after.peak)
            self.assertEqual(report.as_dict()["peak"]["numerator"], report.peak.numerator)
            self.assertGreater(report.elapsed_ns, 0)
            self.assertGreater(report.calls, 0)
            if len(report.owners) > 1:
                self.assertGreater(report.wire_bytes, 0)
            for cost, bound in zip(report.owners, decision.after.owners, strict=True):
                self.assertGreaterEqual(cost.slack, 0)
                self.assertEqual(cost.work + cost.slack, bound.work.maximum)
        if both:
            initial = bench.run(study, data, self.folder / "alternative", epoch=104)
            compare = advice.measure(initial, optimized=False)
            self.assertEqual(len(compare), len(measured))
            self.assertEqual(initial.updates, picked.updates)
            self.assertEqual(initial.boundary, picked.boundary)
            self.assertAlmostEqual(initial.as_dict()["summary"]["mean_loss"],
                                   picked.as_dict()["summary"]["mean_loss"], places=14)
            with self.assertRaisesRegex(ValueError, "experiment recipe"):
                advice.measure(initial)
        return advice, measured, picked

    def test_group_changes(self):
        advice, observed, _ = self.check_program(STUDY, DATA, POLICY, both=True)
        self.assertTrue(any(row.changed for row in advice.phases))
        self.assertEqual(observed[1].owners[0].work, 0)
        self.assertTrue(all(not item.slack for item in observed[-1].owners))

    def test_sparse_candidates_and_restart(self):
        data = ranker.Sessions.from_sequences(((1, 2, 3, 1, 2, 3, 2),), 4)
        study = bench.Study(
            bench.Model(4, 3, padding=0), (bench.Phase(4, 4),),
            ranker.Options(ranker.Context(4), batch_size=3, negatives=5),
            cutoffs=(1, 2, 4), capacity=1)
        advice, _, result = self.check_program(study, data, rp.Policy(reorder=True))
        self.assertGreater(sum(src.unopposed for src in advice.phases[0].sources), 0)
        self.assertEqual(sum(src.impressions for src in advice.phases[0].sources), 0)
        retry = replace(study, phases=(bench.Phase(2, 0), bench.Phase(1, 1)))
        planned = rp.plan(retry, data, updates=result.updates)
        actual = bench.resume(planned.proposed, data, checkpoint.Vault(self.vault),
                              updates=result.updates, generation=result.generation,
                              boundary=result.boundary, epoch=124)
        measured = planned.measure(actual)
        self.assertEqual(measured[0].peak, planned.phases[0].after.peak)
        self.assertEqual(actual.updates, 5)

    def test_invalid_evidence(self):
        study = replace(STUDY, phases=(bench.Phase(1, 1),))
        advice, _, actual = self.check_program(study, DATA)
        with self.assertRaises(TypeError):
            advice.measure(actual, optimized=1)
        with self.assertRaises(TypeError):
            advice.measure(actual.as_dict())
        for key in ("context_items", "context_issued", "context_requests", "context_fetches",
                    "context_occurrences", "candidate_issued", "candidate_requests",
                    "targets", "negatives", "learning_products", "candidates_sent",
                    "candidates_received", "owner_occurrences", "owner_fetches", "logical_reads"):
            with self.subTest(key=key):
                report = actual.as_dict()
                report["phases"][0]["workers"][0]["activity"][key] += 10000
                changed = replace(actual, _document=json.dumps(report))
                with self.assertRaises(ValueError):
                    advice.measure(changed)
        for key in ("impressions", "context_items", "context_issued", "context_requests",
                    "context_fetches", "context_occurrences", "candidates_received"):
            report = actual.as_dict()
            report["phases"][0]["workers"][0]["before"][key] += 1
            with self.assertRaises(ValueError):
                advice.measure(replace(actual, _document=json.dumps(report)))

    @unittest.skipUnless(os.environ.get("AIGPU_TEST_ML_DTYPES"), "optional low precision formats")
    def test_low_precision(self):
        for dtype in ("bfloat16", "float8_e4m3fn"):
            with self.subTest(dtype=dtype):
                self.vault = self.folder / dtype
                objective = ranker.Options(ranker.Context(2, .4, False), batch_size=2, negatives=12)
                study = replace(STUDY, model=replace(STUDY.model, dtype=dtype), objective=objective,
                                phases=(bench.Phase(2, 1),))
                advice, _, _ = self.check_program(study, DATA)
                self.assertEqual(advice.phases[0].row_bytes, 10 if dtype == "bfloat16" else 5)
                self.assertEqual(sum(src.negatives for src in advice.phases[0].sources), 24)
