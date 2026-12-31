# SPDX-License-Identifier: Apache-2.0
"""Private interpreters use one native session each and agree on the full global report."""

import json
from pathlib import Path

import aigpu_ccl as c
from managed_case import Case


class Process(Case):
    def test_cross_process(self):
        script = Path(__file__).with_name("evaluation_worker.py")
        worker = c.Worker.python(script, (self.path,))
        with c.Job.launch([worker] * 3, 211) as job:
            completed = job.wait(90000).check()
        reference = None
        for rank in range(3):
            path = self.path / f"rank-{rank}.json"
            record = json.loads(path.read_text(encoding="ascii"))
            self.assertEqual(record["pid"], completed.workers[rank].pid)
            self.assertGreater(record["calls"], 15)
            self.assertEqual(record["rounds"], 3)
            self.assertEqual(record["impressions"], 60 if rank < 2 else 0)
            self.assertEqual(record["retained"], rank == 1)
            report = record["report"]
            if reference is not None:
                self.assertEqual(reference, report)
            reference = report
        for i, group in enumerate(reference["groups"]):
            n = 6 if i else 12
            self.assertEqual(group["queries"], n)
            for score in group["cutoffs"]:
                self.assertEqual(score["recall"], 1)
                self.assertEqual(score["ndcg"], 1)
                self.assertEqual(score["catalog"]["positions"], n * score["cutoff"])
            top = group["cutoffs"][0]["catalog"]
            self.assertEqual(top["unique"], n)
            self.assertEqual(top["maximum"], 1)
            self.assertAlmostEqual(top["concentration"], 1 / n)
