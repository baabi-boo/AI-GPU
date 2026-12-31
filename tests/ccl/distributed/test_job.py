# SPDX-License-Identifier: Apache-2.0
"""Live Python workers for normal and terminal process outcomes."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import aigpu_ccl as ccl

HERE = Path(__file__).resolve().parent
CHILD = HERE / "worker.py"
LITERAL = "$HOME; [x] *"


def worker(mode, directory=None):
    return ccl.Worker.python(CHILD, (mode, LITERAL), directory=directory)


class Jobs(unittest.TestCase):
    def test_worker_contract(self):
        self.assertEqual(worker("tiny").executable, sys.executable)
        with self.assertRaises(ValueError):
            ccl.Worker("python", ["-B"])
        with self.assertRaises(ValueError):
            ccl.Worker(sys.executable, ["wrong\0field"])
        with self.assertRaises(ValueError):
            ccl.Worker(sys.executable, [""] * 4097)
        with self.assertRaises(ValueError):
            ccl.Worker(sys.executable, ["a" * (1 << 20)])
        with self.assertRaises(ValueError):
            ccl.Worker.module("not/dotted")
        with self.assertRaises(TypeError):
            ccl.Worker.python(CHILD, "only")
        with self.assertRaises(ValueError):
            ccl.Job.launch([], 3)
        with self.assertRaises(ccl.CollectiveError):
            ccl.Job.launch([worker("holding"), ccl.Worker("/no-such-collective-worker")], 2)

    def test_launch(self):
        with TemporaryDirectory() as parent:
            root = Path(parent)
            workers = []
            size = 3
            for rank in range(size):
                path = root / str(rank)
                path.mkdir()
                workers.append(worker("normal", path))
            with ccl.Job.launch(workers, 191, socket_bytes=1024) as job:
                self.assertEqual((job.size, job.epoch), (size, 191))
                report = job.wait(60_000).check()
                self.assertEqual(report, job.wait(0))
                self.assertEqual(report.reason, ccl.Stop.COMPLETE)
                self.assertEqual(len({exit.pid for exit in report.workers}), size)
                self.assertEqual([exit.rank for exit in report.workers], list(range(size)))
                self.assertTrue(all(exit.success for exit in report.workers))
            self.assertTrue(job.closed)
            with self.assertRaises(ccl.CollectiveError):
                job.wait()
            rows = [[(rank + target * 2) % 3 for target in range(size)] for rank in range(size)]
            data = [np.arange(sum(row) * 3, dtype=np.float32).reshape(-1, 3) + i * 100
                    for i, row in enumerate(rows)]
            for rank in range(size):
                with np.load(root / str(rank) / "rank.npz", allow_pickle=False) as result:
                    pieces = [np.split(payload, np.cumsum(row)[:-1])[rank]
                              for payload, row in zip(data, rows)]
                    np.testing.assert_array_equal(result["dispatch"], np.concatenate(pieces))
                    np.testing.assert_array_equal(result["gathered"], [[2, 3, 3], [2, 3, 3]])
                    np.testing.assert_array_equal(result["reduced"], np.full((2, rank), 6))
                    self.assertEqual(int(result["count"]), 9)

    def test_module(self):
        member = ccl.Worker.module("worker", ("tiny", LITERAL), directory=HERE)
        with ccl.Job.launch([member, member], 411) as group:
            self.assertTrue(group.wait(60_000).success)

    def test_failure(self):
        with ccl.Job.launch([worker("failure")] * 2, 216) as group:
            report = group.wait(60_000)
            self.assertEqual(report.reason, ccl.Stop.WORKER_FAILURE)
            self.assertEqual(report.workers[0].code, 43)
            self.assertGreater(report.workers[1].signal_number, 0)
            with self.assertRaises(ccl.WorkerFailure) as caught:
                report.check()
            self.assertIs(caught.exception.report, report)

    def test_timeout_and_cancel(self):
        with ccl.Job.launch([worker("holding")], 21) as group:
            with self.assertRaises(ValueError):
                group.wait(-1)
            report = group.wait(0, grace_ms=0)
            self.assertEqual(report.reason, ccl.Stop.TIMEOUT)
            self.assertGreater(report.workers[0].signal_number, 0)
        with ccl.Job.launch([worker("holding")], 22) as group:
            group.cancel()
            report = group.wait()
            self.assertEqual(report.reason, ccl.Stop.CANCELLED)
            self.assertFalse(report.success)
