# SPDX-License-Identifier: Apache-2.0

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import struct
from time import perf_counter_ns
import unittest

import numpy as np

from aigpu_ccl import Call, Group, Session
from aigpu_ccl.managed import Budget
from aigpu_ccl.managed.protocol import Transaction
from aigpu_ccl.rankbench import Boundary, continuity, results, telemetry


def independent(source, width):
    raw = source.tobytes()
    root = hashlib.sha256(b"ag\x00" + struct.pack("<QQ", len(source), width))
    blocks = 0
    for start in range(0, len(raw), 8192):
        root.update(hashlib.sha256(raw[start:start + 8192]).digest())
        blocks += 1
    return root.digest(), blocks


def exchange(field, source):
    """Hash the owners' local slices over fresh private sockets."""
    count = len(field.intervals)

    def worker(session):
        with Group(session) as group, group._transaction() as comm:
            tx = Transaction(group, comm, Call(), Budget(), group.size)
            first, last = field.intervals[tx.rank]
            view = source[first:last]
            root = hashlib.sha256()
            field.append(tx, root, view)
            return root.digest(), tx.receipt()

    with ExitStack() as stack:
        sessions = Session.local(count, 17, socket_bytes=4096)
        for session in sessions:
            stack.enter_context(session)
        with ThreadPoolExecutor(max_workers=count) as pool:
            return tuple(pool.map(worker, sessions))


class DistributedDigests(unittest.TestCase):
    def compare(self, shape, intervals):
        rows, width = shape
        source = np.arange(rows * width, dtype=np.uint8).reshape(shape)
        field = continuity.Field("ag", intervals, rows, width)
        expected, count = independent(source, width)
        packets = list(field.segments())
        for value, receipt in exchange(field, source):
            self.assertEqual(value, expected)
            self.assertEqual(receipt.last, len(packets))
            self.assertEqual(receipt.first, 1)
        self.assertLessEqual(field.packet_bytes, rows * width)
        self.assertGreaterEqual(count, 1)
        self.assertTrue(all(item.packet_bytes <= continuity.FRAME for item in packets))
        self.assertEqual(sum(item.length for item in packets), rows * width)
        return field

    def test_fragmented(self):
        self.compare((29, 9), ((22, 29), (9, 22), (0, 0), (0, 9)))
        self.compare((5130, 16), ((0, 512), (5120, 5130), (512, 5120)))
        self.compare((1882, 23), ((1777, 1882), (0, 33), (33, 1777)))

    def test_many_blocks(self):
        field = self.compare((1025, 8192), ((0, 1025),))
        self.assertEqual(field.packet_bytes, 1025 * 32)
        self.assertEqual([segment.packet_bytes for segment in field.segments()], [16384, 16384, 32])

    def test_boundary_cases(self):
        for rows in (8191, 8192, 8193, 16383, 16384, 16385):
            field = self.compare((rows, 1), ((119, rows), (0, 119)))
            self.assertEqual(field.packet_bytes, rows if rows < 16384 else rows - 8192 + 32)

    def test_invalid(self):
        for partitions in (((0, 1), (0, 2)), ((0, 1), (2, 3)), ((1, 3),), ((0, 2),), ((0, 4),)):
            with self.assertRaises(ValueError):
                continuity.Field("bad", partitions, 3, 1)
        field = continuity.Field("ag", ((0, 0), (0, 3)), 3, 1)
        with self.assertRaises(ValueError):
            field._bytes(0, np.arange(3, dtype=np.uint8))
        with self.assertRaises(ValueError):
            field._bytes(1, np.array([None, None], dtype=object))
        with self.assertRaises(ValueError):
            field._bytes(1, np.arange(3, dtype=np.uint32))
        with self.assertRaises(ValueError):
            next(field.segments()).packet(memoryview(b"xx"))

    def test_boundary_validation(self):
        for invalid in (None, "", b"x" * 64, "a" * 63, "0" * 65, "x" * 64, "F" * 64):
            with self.assertRaises(ValueError):
                Boundary("0" * 64, invalid)


class Counters(unittest.TestCase):
    def test_quantiles(self):
        self.assertEqual(telemetry.distribution([5, 9, 2, 4, 2]),
                         dict(count=5, total_ns=22, min_ns=2, p50_ns=4, p95_ns=9, max_ns=9))
        observed = telemetry.distribution(range(100, 0, -1))
        self.assertEqual(observed["p50_ns"], 50)
        self.assertEqual(observed["p95_ns"], 95)
        with self.assertRaises(ValueError):
            telemetry.distribution([])

    def test_stale_receipt(self):
        session, = Session.local(1, 24)
        with session, Group(session) as group:
            recorder = telemetry.Recorder(session)
            start = perf_counter_ns()
            with group._transaction() as comm:
                tx = Transaction(group, comm, Call(), Budget(), 1)
                tx.agree(b"AUTH", b"step")
                tx.barrier()
                receipt = tx.receipt()
            recorder.record("round", receipt, start)
            actual = recorder.finish()
            totals = results._counts("round", [actual["round"]], 1, 1)
            self.assertEqual(totals["calls"], session.progress.completed)
            with self.assertRaisesRegex(ValueError, "out of sequence"):
                recorder.record("round", receipt, start)

    def test_missing_or_unbalanced_receipt(self):
        session, = Session.local(1, 70)
        with session, Group(session) as group:
            recorder = telemetry.Recorder(session)
            start = perf_counter_ns()
            with group._transaction() as comm:
                tx = Transaction(group, comm, Call(), Budget(), 1)
                tx.agree(b"OBS1", b"wire")
                receipt = tx.receipt()
            with self.assertRaisesRegex(RuntimeError, "accounted"):
                recorder.finish()
            recorder.record("op", receipt, start)
            data = recorder.finish()["op"]
            data["traffic"]["sent_bytes"] += 1
            with self.assertRaisesRegex(ValueError, "socket bytes"):
                results._counts("op", [data], 1, 1)
