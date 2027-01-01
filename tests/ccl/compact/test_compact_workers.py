# SPDX-License-Identifier: Apache-2.0

import json
import os
from pathlib import Path
import unittest

import aigpu_ccl as c
from aigpu_ccl.retrieval import Volume
from managed_case import Case


class Owners(Case):
    def execute(self, backend):
        script = Path(__file__).with_name("compact_worker.py")
        commands = []
        for rank in range(2):
            cwd = self.path / str(rank)
            cwd.mkdir()
            commands.append(c.Worker.python(script, (self.path, backend), directory=cwd))
        with c.Job.launch(commands, 523) as job:
            finished = job.wait(900000).check()
        total = Volume()
        members = []
        for rank, process in enumerate(finished.workers):
            result = json.loads((self.path / f"rank-{rank}.json").read_bytes())
            self.assertEqual(result["rank"], rank)
            self.assertEqual(result["pid"], process.pid)
            self.assertEqual(result["passes"], 2)
            self.assertEqual(result["planning"], 116)
            members.append(result)
            total += Volume(**result["volume"])
        self.assertNotEqual(members[0]["pid"], members[1]["pid"])
        self.assertEqual(members[0]["loss"], members[1]["loss"])
        self.assertEqual(members[0]["profile"], members[1]["profile"])
        observed = members[0]["profile"]
        self.assertEqual(observed["backend"], backend)
        self.assertTrue(observed["verified"])
        self.assertEqual(observed["samples"], 6)
        self.assertEqual(observed["active"], 6)
        counts = observed["counters"]
        self.assertEqual(total.gather, 248)
        self.assertEqual(total.saved_gather, 200)
        self.assertEqual(total.send, total.receive)
        self.assertEqual(total.send, 640)
        self.assertEqual(counts["pushes"], 6)
        self.assertEqual(counts["launches"], 6 if backend == "simx" else 0)
        self.assertEqual(counts["upload_bytes"], total.upload)
        self.assertEqual(counts["download_bytes"], total.download)
        if backend == "simx":
            self.assertEqual(total.upload, 1152)
            self.assertEqual(total.download, 1440)
            self.assertEqual(total.saved_upload, 368)
        else:
            self.assertEqual(total.device, 0)
        print(backend, "two owners", total, "loss", members[0]["loss"], flush=True)

    def test_host(self):
        self.execute("host")

    @unittest.skipUnless(os.environ.get("AIGPU_TEST_OWNER_SIMX") == "1", "select RV64 owner kernel")
    def test_simx(self):
        self.execute("simx")
