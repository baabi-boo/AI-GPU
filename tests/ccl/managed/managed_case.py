# SPDX-License-Identifier: Apache-2.0
"""One private software board and one live AF_UNIX session per participating rank."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_drm as d
import aigpu_drm.tensor as t


def schema(fields):
    return t.Schema({name: t.Layout(array.shape, array.dtype) for name, array in fields.items()})


def tensors():
    return {
        "bias": np.arange(9, dtype=np.int8),
        "gain": np.array([0x7fc00001, 0x80000000, 0x7f800000], dtype="<u4").view("<f4"),
        "kernel": np.arange(2 * 3 * 9).reshape(2, 3, 9).astype("<f2"),
        "step": np.array(17, dtype="<i8"),
        "z": np.array([1 + 2j, -4j, 5.125j, 3.25 + 0j], dtype="<c16"),
    }


def equal(left, right):
    if left.keys() != right.keys():
        raise AssertionError(f"field list mismatch: {list(left)} vs {list(right)}")
    for name in left:
        a, b = left[name], right[name]
        if a.dtype != b.dtype or a.shape != b.shape or a.tobytes() != b.tobytes():
            raise AssertionError(f"bitwise mismatch for {name}: {a} vs {b}")


class Case(unittest.TestCase):
    def setUp(self):
        self.runtime = d.Runtime(os.environ["AIGPU_DRM_LIB"])
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.own = self.stack.enter_context
        self.path = Path(self.own(TemporaryDirectory()))

    def start(self, size=3, *, limits=c.Limits(), options=c.Options()):
        self.size = size
        self.sessions = [self.own(session) for session in c.Session.local(size, 117, limits=limits)]
        self.groups = [self.own(c.Group(session, options=options)) for session in self.sessions]
        self.boards = [self.own(self.runtime.mock()) for _ in range(size)]
        self.files = [self.own(board.open(1000+i)) for i, board in enumerate(self.boards)]
        self.leases = [self.own(file.reserve()) for file in self.files]
        self.pool = self.own(ThreadPoolExecutor(max_workers=size))

    def distribute(self, placement, arrays, *, bits=False):
        result = []
        for rank, lease in enumerate(self.leases):
            local = placement.local(rank)
            values = local.extract(arrays, bits=bits)
            result.append(self.own(local.upload(lease, values, bits=bits)))
        return result

    def run_ranks(self, fn):
        """Close any unexpectedly successful peer results before propagating a failure."""
        jobs = [self.pool.submit(fn, rank) for rank in range(self.size)]
        results = []
        errors = []
        for job in jobs:
            try:
                output = job.result(timeout=90)
                if hasattr(output, "close"):
                    self.stack.callback(output.close)
                results.append(output)
            except Exception as error:
                errors.append(error)
        if errors:
            raise errors[0]
        return results

    def reject(self, fn, expected):
        jobs = [self.pool.submit(fn, rank) for rank in range(self.size)]
        errors = []
        for job in jobs:
            error = job.exception(timeout=90)
            self.assertIsNotNone(error)
            self.assertIsInstance(error, (c.CollectiveError, *expected))
            errors.append(error)
        self.assertTrue(any(isinstance(e, expected) for e in errors), errors)
        self.assertTrue(all(s.progress.aborted for s in self.sessions))
        return errors

    def receipt(self, report, rank, tag):
        self.assertEqual(report.rank, rank)
        self.assertEqual(report.size, self.size)
        self.assertEqual(report.last - report.first + 1, len(report.stages))
        self.assertGreater(report.signature_bytes, 0)
        self.assertEqual(report.elapsed_ns, sum(s.report.elapsed_ns for s in report.stages))
        self.assertTrue(all(s.report.tag == tag for s in report.stages))
        self.assertEqual(report.last, self.sessions[rank].progress.completed)
        self.assertFalse(self.sessions[rank].progress.aborted)
        if self.size > 1:
            self.assertGreater(report.traffic.sent_frames, 0)
            self.assertGreater(report.traffic.received_frames, 0)
