# SPDX-License-Identifier: Apache-2.0
"""Check reported launches, activity and exact restart on two isolated processes."""

import json
import os
from pathlib import Path
import unittest

import aigpu_ccl as c
from aigpu_ccl import checkpoint
from managed_case import Case


class Workers(Case):
    def _launch(self, backend):
        script = Path(__file__).with_name("scoring_worker.py")
        vault = checkpoint.Vault.create(self.path / "vault")
        workers = []
        for rank in range(2):
            work = self.path / f"private-{rank}"
            work.mkdir()
            workers.append(c.Worker.python(script, (self.path, backend), directory=work))
        with c.Job.launch(workers, 911) as job:
            outcome = job.wait(900000).check()
        self.assertEqual(vault.catalog().lookup().number, 1)
        results = []
        for rank, process in enumerate(outcome.workers):
            data = json.loads((self.path / f"worker-{rank}.json").read_bytes())
            results.append(data)
            self.assertEqual(data["pid"], process.pid)
            self.assertEqual((data["epoch"], data["updates"]), (1, 2))
            self.assertGreater(data["operations"], 100)
            self.assertEqual(data["score"], results[0]["score"])
            self.assertEqual(data["global"], results[0]["global"])
            self.assertGreater(data["compared"], 0)
            local = data["local"]
            self.assertEqual(local["backend"], backend)
            self.assertEqual((local["samples"], local["active"]), (4, 4))
            self.assertTrue(local["verified"])
            counters = local["counters"]
            self.assertEqual(counters["launches"], 4 if backend == "simx" else 0)
            self.assertEqual(counters["pushes"], 4)
            self.assertGreater(counters["products"], 0)
            self.assertEqual(local["device_peak"] > 0, backend == "simx")
            self.assertEqual(counters["upload_bytes"] > 0, backend == "simx")
            self.assertEqual(counters["download_bytes"] > 0, backend == "simx")
        global_values = results[0]["global"]
        self.assertEqual(global_values["samples"], 8)
        self.assertNotEqual(results[0]["pid"], results[1]["pid"])
        for name, total in global_values["counters"].items():
            self.assertEqual(total, sum(worker["local"]["counters"][name] for worker in results))
        for name in ("host_peak", "device_peak", "longest_ns"):
            self.assertEqual(global_values[name], max(worker["local"][name] for worker in results))
        print("Verified", backend, "workers", json.dumps(global_values, sort_keys=True), flush=True)

    def test_host(self):
        self._launch("host")

    @unittest.skipUnless(os.environ.get("AIGPU_TEST_OWNER_SIMX") == "1", "select RV64 owner kernel")
    def test_simx(self):
        self._launch("simx")
