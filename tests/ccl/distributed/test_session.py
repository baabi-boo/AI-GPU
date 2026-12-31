# SPDX-License-Identifier: Apache-2.0
"""Exercise the C17 process ABI from independent Python rank threads."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import re
import socket
import subprocess
import time
import unittest

import numpy as np

import aigpu_ccl as ccl
from aigpu_ccl import _shapes, _transport


def run_group(size, target, *, limits=ccl.Limits(), socket_bytes=0):
    sessions = ccl.Session.local(size, 134, limits=limits, socket_bytes=socket_bytes)

    def member(session):
        with session:
            try:
                return target(session)
            except BaseException:
                if not session.closed:
                    session.abort()
                raise

    with ThreadPoolExecutor(max_workers=size) as pool:
        return tuple(pool.map(member, sessions))


def active(session):
    deadline = time.monotonic() + 5
    while not session.progress.active:
        if time.monotonic() > deadline:
            raise AssertionError("peer call did not start")


class Basic(unittest.TestCase):
    def test_exports(self):
        library = _transport.library(None)
        listing = subprocess.check_output(["nm", "-D", "--defined-only", library.path], text=True)
        include = Path(__file__).resolve().parents[3] / "sw/ccl/include/aigpu"
        declarations = set()
        for header in ("ccl.h", "ccl_transport.h"):
            declarations.update(re.findall(r"\b(aigpuCcl\w+)\(", (include / header).read_text()))
        symbols = set(re.findall(r"\b(aigpuCcl\w+)@@AIGPU_CCL_1", listing))
        bindings = {f"aigpuCcl{name}" for name in vars(library) if name[0].isupper()}
        self.assertEqual(symbols, declarations)
        self.assertEqual(bindings, declarations)
        self.assertEqual(library.Version(), 1)
        self.assertEqual(library.TransportVersion(), 1)
        print(f"verified {len(symbols)} distributed CCL exports", flush=True)

    def test_rejections(self):
        self.assertEqual(ccl.Limits.defaults(), ccl.Limits())
        self.assertEqual(ccl.Call.defaults(), ccl.Call())
        for invalid in (ccl.Session, ccl.Program, ccl.Job):
            with self.assertRaises(TypeError):
                invalid()
        for method in (
                lambda: ccl.Session.local(True, 1), lambda: ccl.Session.local(2, 0),
                lambda: ccl.Session.local(129, 10), lambda: ccl.Session.local(2, 1 << 64),
                lambda: ccl.Session.local(1, 1, limits={}), lambda: ccl.Call(tag=1 << 64),
                lambda: ccl.Limits(metadata_bytes=0), lambda: ccl.Limits(packet_bytes=1 << 32),
                lambda: ccl.Call(timeout_ms=0), lambda: ccl.Call(timeout_ms=86_400_001),
                lambda: ccl.Session.attach(1, [-1], 3), lambda: ccl.Session.join("bad\0field")):
            with self.assertRaises((TypeError, ValueError)):
                method()
        with self.assertRaises(ccl.CollectiveError):
            ccl.Session.join("wrong")
        with ccl.Session.local(1, 91)[0] as rank:
            self.assertEqual(rank.epoch, 91)
            with self.assertRaises(ValueError):
                rank.counts([1, 2])
            with self.assertRaises(TypeError):
                rank.gather_records("data")
            self.assertEqual(rank.progress, ccl.Progress(0, False, False))
            self.assertEqual(rank.gather_records(b"").records, (b"",))
            self.assertEqual(rank.barrier(call=ccl.Call(tag=17)).tag, 17)
        self.assertTrue(rank.closed)
        rank.close()
        with self.assertRaises(ccl.CollectiveError) as caught:
            rank.barrier()
        self.assertEqual(caught.exception.status, ccl.Status.INVALID_HANDLE)

    def test_manual_mesh(self):
        with ExitStack() as stack:
            left, right = socket.socketpair()
            try:
                a = stack.enter_context(ccl.Session.attach(0, [-1, left.fileno()], 99))
                b = stack.enter_context(ccl.Session.attach(1, [right.fileno(), -1], 99))
            finally:
                left.close()
                right.close()
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(a.barrier)
                active(a)
                with self.assertRaises(ccl.CollectiveError) as caught:
                    a.barrier()
                self.assertEqual(caught.exception.status, ccl.Status.INVALID_ORDER)
                self.assertEqual(b.barrier().sequence, future.result().sequence)
                future = pool.submit(a.barrier)
                active(a)
                a.abort()
                with self.assertRaises(ccl.CollectiveError) as caught:
                    future.result()
                self.assertEqual(caught.exception.status, ccl.Status.ABORTED)
                self.assertTrue(a.progress.aborted)
                with self.assertRaises(ccl.CollectiveError):
                    b.barrier()
                self.assertTrue(b.progress.aborted)

    def test_metadata_and_split(self):
        def member(session):
            i = session.rank
            count = session.size
            record = bytes([i, 0, 7]) * (i * 600)
            data = session.gather_records(record, call=ccl.Call(41))
            self.assertEqual(data.records, tuple(bytes([r, 0, 7]) * (r * 600) for r in range(count)))
            self.assertEqual(data.report.sequence, 1)
            self.assertGreater(data.report.traffic.sent_frames, 0)
            self.assertGreater(data.report.traffic.received_frames, 0)
            self.assertEqual(data.report.traffic.received_payload, 0)
            self.assertEqual(session.lengths(i * i).lengths, (0, 1, 4, 9, 16))
            rows = session.counts([i * 5 + j for j in range(count)])
            self.assertEqual(rows.incoming(3), (3, 8, 13, 18, 23))
            self.assertEqual(rows.matrix[0], (0, 1, 2, 3, 4))
            split = session.split(135, i % 2 if i != 1 else None, count - i)
            self.assertEqual(split.report.sequence, 4)
            if i == 1:
                self.assertIsNone(split.child)
                self.assertEqual(split.members, ())
            else:
                with split.child as child:
                    self.assertEqual(split.members, (3,) if i == 3 else (4, 2, 0))
                    self.assertEqual(child.epoch, 135)
                    self.assertEqual(child.rank, split.members.index(i))
                    with ccl.Group(child) as group:
                        result = group.all_reduce(np.array([i], dtype=np.int8))
                        self.assertEqual(result.output[0], sum(split.members))
            self.assertEqual(session.barrier().sequence, 5)

        run_group(5, member, socket_bytes=1024)

    def test_timeout_recovery(self):
        a, b = ccl.Session.local(2, 123)
        with a, b:
            with self.assertRaises(ccl.CollectiveError) as caught:
                a.barrier(call=ccl.Call(timeout_ms=10))
            self.assertEqual(caught.exception.status, ccl.Status.TIMEOUT)
            self.assertTrue(a.progress.aborted)
            with self.assertRaises(ccl.CollectiveError):
                a.barrier()
        self.assertEqual(run_group(2, lambda rank: rank.barrier().sequence), (1, 1))

    def test_metadata_limits(self):
        with ccl.Session.local(1, 77, limits=ccl.Limits(metadata_bytes=3))[0] as rank:
            with self.assertRaises(ccl.CollectiveError) as caught:
                rank.gather_records(b"abcd")
            self.assertEqual(caught.exception.status, ccl.Status.RESOURCE_LIMIT)
            self.assertTrue(rank.progress.aborted)

    def test_program_lifetime_and_aliasing(self):
        with ccl.Topology.uniform(3) as topology:
            request = ccl.Request("all_reduce", np.float32, (2, 131))
            with ccl.Plan.compile(topology, request, ccl.Options(packet_bytes=128)) as plan:
                program = ccl.Program.prepare(plan)
                self.assertEqual(program.info.size, 3)
                self.assertGreater(program.info.agreement_bytes, 0)
                self.assertEqual(program.plan_info, plan.info)
                self.assertEqual(program.rank_info(2), plan.rank_info(2))
                self.assertLessEqual(program.info.largest_packet, 128)
                with self.assertRaises(ccl.CollectiveError):
                    ccl.Program.prepare(plan, max_bytes=4)

        def member(session):
            value = np.full((2, 131), session.rank, dtype="f")
            with self.assertRaises(ValueError):
                session.execute(program, value[:1])
            self.assertEqual(session.progress.completed, 0)
            result = session.execute(program, value, output=value)
            self.assertEqual(result.report.sequence, 1)
            self.assertEqual(result.local_saturated, 0)
            self.assertEqual(result.totals.combined_elements, 524)
            self.assertIs(result.output, value)
            np.testing.assert_array_equal(value, np.full_like(value, 3))
            data = session.execute(program, value, call=ccl.Call(26))
            self.assertEqual(data.report.tag, 26)
            self.assertEqual(data.report.sequence, 2)
            np.testing.assert_array_equal(data.output, np.full_like(value, 9))
            return data.totals

        with program:
            results = run_group(3, member)
            self.assertEqual(len(set(results)), 1)

    def test_rank_validation(self):
        with ccl.Session.local(1, 11)[0] as rank, ccl.Topology.uniform(2) as topo:
            with self.assertRaises(ValueError):
                ccl.Group(rank, topology=topo)
            with ccl.Plan.compile(topo, ccl.Request("all_reduce", "f", (3,))) as plan:
                with ccl.Program.prepare(plan) as program:
                    with self.assertRaises(ValueError):
                        rank.execute(program, np.zeros(3, dtype="f"))
        with self.assertRaises(ccl.CollectiveError):
            ccl.Group(rank)


class Dynamic(unittest.TestCase):
    def test_all_operations(self):
        source = np.arange(42, dtype="f").reshape(2, 3, 7)
        pieces = tuple(np.ascontiguousarray(item) for item in np.split(source, (2, 2), axis=2))
        parts = (2, 0, 5)

        def member(session):
            rank = session.rank
            item = source + rank
            with ccl.Topology.uniform(3) as topology:
                group = ccl.Group(session, topology=topology, options=ccl.Options(packet_bytes=80))
            with group:
                first = group.all_reduce(item, call=ccl.Call(1204))
                np.testing.assert_array_equal(first.output, source * 3 + 3)
                self.assertEqual((first.metadata.tag, first.metadata.sequence), (1204, 1))
                self.assertEqual(first.result.report.sequence, 2)
                self.assertGreater(first.traffic_bytes, first.result.report.traffic.sent_payload)
                mean = group.all_reduce(item, "mean")
                np.testing.assert_array_equal(mean.output, source + 1)
                result = group.reduce(item, 1, "maximum")
                if rank == 1:
                    np.testing.assert_array_equal(result.output, source + 2)
                else:
                    self.assertIsNone(result.output)
                root = source if rank == 2 else None
                np.testing.assert_array_equal(group.broadcast(root, 2).output, source)
                reduced = group.reduce_scatter(item, parts)
                np.testing.assert_array_equal(reduced.output, pieces[rank] * 3 + 3)
                gathered = group.all_gather(pieces[rank], axis=-1)
                np.testing.assert_array_equal(gathered.output, source)
                self.assertEqual(gathered.request.lengths, parts)
                gathered = group.gather(pieces[rank], root=0)
                if rank == 0:
                    np.testing.assert_array_equal(gathered.output, source)
                else:
                    self.assertIsNone(gathered.output)
                np.testing.assert_array_equal(group.scatter(root, parts, root=2).output, pieces[rank])
                transfer = group.send_receive(root, 2, 1)
                if rank == 1:
                    np.testing.assert_array_equal(transfer.output, source)
                else:
                    self.assertIsNone(transfer.output)
                counts = ((1, 0, 3), (2, 2, 1), (3, 2, 0))
                values = [np.arange(sum(row) * 4, dtype="f").reshape(-1, 4) + i * 100
                          for i, row in enumerate(counts)]
                dispatched = group.all_to_all_v(values[rank], counts[rank])
                expected = [np.split(value, np.cumsum(row)[:-1], axis=0)[rank]
                            for value, row in zip(values, counts)]
                np.testing.assert_array_equal(dispatched.output, np.concatenate(expected))
                self.assertEqual(dispatched.request.lengths, counts)
                inverse = group.all_to_all_v(dispatched.output, [row[rank] for row in counts])
                np.testing.assert_array_equal(inverse.output, values[rank])
            self.assertEqual(group.cache.entries, 0)
            self.assertTrue(group.closed)
            with self.assertRaises(ccl.CollectiveError):
                group.all_reduce(source)
            self.assertFalse(session.progress.aborted)
            self.assertEqual(session.progress.completed, 22)

        run_group(3, member)

    def test_dtype_and_empty(self):
        def member(session):
            i = session.rank
            with ccl.Group(session) as group:
                bits = np.full((2, 3), 0x3f80, dtype=np.uint16)
                combined = group.all_reduce(bits)
                np.testing.assert_array_equal(combined.output, np.full_like(bits, 0x4000))
                half = np.full((3,), 2 + i, dtype=np.float16)
                np.testing.assert_array_equal(group.all_reduce(half, "product").output, 6)
                raw = np.array([0x7fc01122, 0x7fc04455], dtype=np.uint32).view(np.float32)
                passed = group.broadcast(raw if not i else None)
                self.assertEqual(passed.output.tobytes(), raw.tobytes())
                counts = (0, 0)
                empty = np.empty((3, 0), dtype=np.int8)
                self.assertEqual(group.all_to_all_v(empty, counts, axis=1).output.shape, (3, 0))
                saturated = group.all_reduce(np.array([115, -125], dtype=np.int8))
                np.testing.assert_array_equal(saturated.output, [127, -128])
                self.assertEqual(saturated.result.local_saturated, 2)
                self.assertEqual(saturated.result.totals.saturated_elements, 4)

        run_group(2, member)

    def test_lru_and_bypass(self):
        with ccl.Session.local(1, 17)[0] as session:
            small = np.ones(4, dtype="f")
            with ccl.Group(session, cache_entries=2) as group:
                for width in (1, 2, 1, 3, 1, 2):
                    group.all_reduce(small[:width])
                self.assertEqual(group.cache.entries, 2)
                self.assertEqual(group.cache.evictions, 2)
                self.assertEqual(group.cache.hits, 2)
                self.assertEqual(group.cache.misses, 4)
                self.assertGreater(group.cache.manifest_bytes, 0)
                group.trim()
                self.assertEqual(group.cache.manifest_bytes, 0)
            for options in ({"cache_entries": 0}, {"manifest_bytes": 1}):
                with ccl.Group(session, **options) as group:
                    group.all_reduce(small)
                    self.assertEqual(group.cache, ccl.CacheStats(0, 0, 0, 1, 0, 1))

    def test_reject_before_publication(self):
        def member(session):
            with ccl.Group(session) as group:
                dst = np.full(2, 19, dtype=np.int8)
                with self.assertRaises(ccl.CollectiveError):
                    group.all_reduce(np.full(2, 100, dtype=np.int8), output=dst, overflow="reject")
                np.testing.assert_array_equal(dst, [19, 19])
                self.assertTrue(session.progress.aborted)

        run_group(2, member)

    def test_mismatches_abort(self):
        for scenario in ("dtype", "axis", "shape", "root", "count", "lengths", "source", "local"):
            def member(session):
                i = session.rank
                with ccl.Group(session) as group:
                    data = np.ones((2, 2), dtype="f")
                    with self.assertRaises((ValueError, TypeError, ccl.CollectiveError)):
                        if scenario == "dtype":
                            group.all_reduce(data if i else data.astype("f2"))
                        elif scenario == "axis":
                            group.gather(data, axis=i)
                        elif scenario == "shape":
                            group.all_reduce(data[:1] if i else data)
                        elif scenario == "root":
                            group.reduce(data, root=i)
                        elif scenario == "count":
                            group.all_to_all_v(data, (1, i))
                        elif scenario == "lengths":
                            group.reduce_scatter(data, (i, 2 - i))
                        elif scenario == "source":
                            group.broadcast(data, root=0)
                        else:
                            group.all_reduce(data[:, ::-1] if i else data)
                    self.assertTrue(session.progress.aborted)

            with self.subTest(scenario=scenario):
                run_group(2, member)

    def test_malformed_records(self):
        desc = _shapes.describe("all_reduce", 0, 2, np.arange(2, dtype="f"))
        raw = desc.encode()
        for invalid in (raw[:-1], raw + b"\0", b"", b"bad!" + raw[4:]):
            with self.assertRaises(ValueError):
                _shapes.infer(desc, (raw, invalid))
