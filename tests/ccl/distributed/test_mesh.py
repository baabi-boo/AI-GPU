# SPDX-License-Identifier: Apache-2.0
"""Verify Cartesian ordering, independent progress and direct shard movement."""

from concurrent.futures import ThreadPoolExecutor
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import aigpu_ccl as ccl
from test_job import worker
from test_session import run_group


MESH = ccl.MeshLayout(["dp", "tp"], (2, 3), [4, 1, 0, 5, 2, 3])


class Cartesian(unittest.TestCase):
    def test_layout(self):
        self.assertEqual(MESH.dimension("tp"), 3)
        self.assertEqual(MESH.rank([0, 1]), 1)
        self.assertEqual(MESH.coordinates(3), (1, 2))
        self.assertEqual(MESH.line(2, "tp"), ccl.Line(("tp",), (5, 2, 3), 1, 1))
        self.assertEqual(MESH.line(5, "dp"), ccl.Line(("dp",), (4, 5), 0, 1))
        self.assertEqual(MESH.line(0, ["tp", "dp"]),
                         ccl.Line(("tp", "dp"), (4, 5, 1, 2, 0, 3), 0, 4))
        for rank in range(MESH.size):
            self.assertEqual(rank, MESH.rank(MESH.coordinates(rank)))
            for axes in ("tp", "dp", ("tp", "dp"), ("dp", "tp")):
                line = MESH.line(rank, axes)
                self.assertEqual(rank, line.members[line.key])
        for invalid in (
                lambda: ccl.MeshLayout(["9"], [2]),
                lambda: ccl.MeshLayout(["d", "d"], [1, 1]),
                lambda: ccl.MeshLayout(["x"], [2], [1, 1]),
                lambda: ccl.MeshLayout(["d", "t"], [65, 2]),
                lambda: ccl.MeshLayout(["x"], [True]),
                lambda: MESH.line(0, ["tp", "tp"]), lambda: MESH.line(1, "pp"),
                lambda: MESH.rank((0, -1)), lambda: MESH.coordinates(6)):
            with self.assertRaises((TypeError, ValueError)):
                invalid()

    def test_parallel_lines(self):
        def member(session):
            keys = ("dp", "tp", ("tp", "dp"))
            with ccl.ProcessMesh(session, MESH, 211, axes=keys, call=ccl.Call(tag=17)) as mesh:
                self.assertEqual(mesh.rank, session.rank)
                self.assertEqual(mesh.coordinates, MESH.coordinates(session.rank))
                self.assertEqual(mesh.groups, (("dp",), ("tp",), ("tp", "dp")))
                self.assertEqual(mesh.ready.sequence, 5)
                self.assertEqual(mesh.ready.tag, 17)
                self.assertEqual(mesh.layout, MESH)
                with self.assertRaises(KeyError):
                    mesh["dp", "tp"]

                def call(k):
                    entry = mesh[keys[k]]
                    self.assertEqual(entry.split.sequence, k + 2)
                    self.assertEqual(entry.session.epoch, 211 + k)
                    self.assertEqual(entry.group.rank, entry.line.key)
                    data = np.array([mesh.rank], dtype=np.int8)
                    result = entry.group.all_gather(data)
                    np.testing.assert_array_equal(result.output, entry.line.members)
                    self.assertEqual(result.result.report.sequence, 2)

                with ThreadPoolExecutor(max_workers=3) as pool:
                    done = [pool.submit(call, item) for item in range(3)]
                    session.barrier()
                    for future in done:
                        future.result()
                line = mesh["tp"]
            self.assertTrue(mesh.closed)
            self.assertTrue(line.group.closed)
            self.assertTrue(line.session.closed)
            with self.assertRaises(ccl.CollectiveError):
                mesh["tp"]
            mesh.close()
            return session.barrier().sequence

        self.assertEqual(run_group(6, member, socket_bytes=1024), (7,) * 6)

    def test_disagreement(self):
        def member(session):
            layout = ccl.MeshLayout(("row", "col"), (2, 1))
            axes = ("row", "col") if session.rank else ("col", "row")
            with self.assertRaises((ValueError, ccl.CollectiveError)):
                ccl.ProcessMesh(session, layout, 205, axes=axes)
            return session.progress.aborted

        self.assertEqual(run_group(2, member), (True, True))
        with ccl.Session.local(1, 32)[0] as session:
            with self.assertRaises(ValueError):
                ccl.ProcessMesh(session, ccl.MeshLayout(["x", "y"], [1, 1]), 31)
            self.assertTrue(session.progress.aborted)

    def test_induced_topology(self):
        nodes = [ccl.Endpoint(0, i) for i in range(4)]
        # Both rows are connected. The first column cannot communicate
        # unless it routes through ranks omitted by the split.
        pairs = [(0, 1), (1, 3), (3, 2)]
        paths = [ccl.Link(src, dst) for a, b in pairs for src, dst in ((a, b), (b, a))]
        layout = ccl.MeshLayout(["y", "x"], [2, 2])

        def member(session):
            with ccl.Topology.directed(nodes, paths) as topology:
                with self.assertRaises(ccl.CollectiveError):
                    ccl.ProcessMesh(session, layout, 205, topology=topology, axes=["x", "y"])
                self.assertFalse(topology.closed)
            return session.progress.aborted

        self.assertTrue(all(run_group(4, member)))

    def test_subgroup_failure_isolation(self):
        layout = ccl.MeshLayout(["x", "y"], [2, 2])

        def member(session):
            with ccl.ProcessMesh(session, layout, 311) as mesh:
                mesh["x"].session.abort()
                data = np.array([session.rank], dtype=np.float32)
                result = mesh["y"].group.all_reduce(data)
                self.assertEqual(result.output[0], sum(mesh["y"].line.members))
                return session.barrier().sequence

        self.assertEqual(run_group(4, member), (5,) * 4)


class Shards(unittest.TestCase):
    def test_regions(self):
        a = ccl.Box((2, 5), (3, 8))
        b = ccl.Box((4, 0), (4, 9))
        shared = a.intersection(b)
        self.assertEqual(shared, ccl.Box((4, 5), (1, 4)))
        self.assertEqual(shared.relative_to(a), ccl.Box((2, 0), (1, 4)))
        self.assertEqual(shared.relative_to(b), ccl.Box((0, 5), (1, 4)))
        self.assertIsNone(a.intersection(ccl.Box((5, 6), (1, 1))))
        self.assertIsNone(a.intersection(ccl.Box((3, 5), (0, 8))))
        shape = (6, 7)
        split = ccl.ShardMap.split(shape, 0, (2, 4))
        for invalid in (
                lambda: ccl.Box((5,), (np.iinfo(np.intp).max,)),
                lambda: ccl.Box((0,), (8, 8)), lambda: a.relative_to(b),
                lambda: b.relative_to(a), lambda: a.intersection(ccl.Box((0,), (1,))),
                lambda: ccl.ShardMap((8, 13), (a, b)),
                lambda: ccl.ShardMap((8, 13), (a,)),
                lambda: ccl.ShardMap((8, 8), (a,)),
                lambda: ccl.ShardMap.split(shape, -1, (3, 3)),
                lambda: ccl.ShardMap.tiled(shape, MESH, [0, -2]),
                lambda: ccl.ShardMap.tiled(shape, MESH, [0]),
                lambda: split.local(2),
                lambda: ccl.Redistribution(split, ccl.ShardMap.root(shape, 3)),
                lambda: ccl.Redistribution(split, split, [1, 0])):
            with self.assertRaises(ValueError):
                invalid()

    def test_irregular(self):
        transposition = (2, 0, 1)
        src = ccl.ShardMap.tiled((5, 4, 7), MESH, (0, 2),
                                 partitions=((3, 2), (0, 3, 4)))
        dst = ccl.ShardMap.split((7, 5, 4), -1, (1, 0, 0, 2, 1, 0))
        self.assertEqual(src.local(3), ccl.Box((3, 0, 3), (2, 4, 4)))
        self.assertEqual(dst.local(3), ccl.Box((0, 0, 1), (7, 5, 2)))
        direct = ccl.Redistribution(src, dst, transposition)
        back = direct.inverse()
        self.assertEqual(back.order, (1, 2, 0))
        self.assertEqual(direct, back.inverse())
        self.assertEqual(direct.counts[3], (8, 0, 0, 16, 8, 0))
        self.assertEqual(tuple(zip(*direct.counts)), back.counts)
        full = np.arange(prod(src.shape), dtype=np.uint16).reshape(src.shape)

        def member(session):
            rank = session.rank
            load = direct.work(rank, full.dtype)
            inp = src.extract(full, rank)
            out = np.empty(dst.local(rank).shape, dtype=full.dtype)
            self.assertEqual(load.outbound, inp.nbytes - load.retained)
            self.assertEqual(load.inbound, out.nbytes - load.retained)
            with ccl.Group(session) as group:
                result = direct.run(group, inp, output=out, buffer_bytes=load.staging)
                self.assertEqual(result.work, load)
                self.assertIs(result.output, out)
                self.assertEqual(result.geometry.sequence, 1)
                self.assertEqual(result.exchange.sequence, 2)
                self.assertEqual(result.ready.sequence, 3)
                expected = full.transpose(transposition)[dst.local(rank).slices]
                np.testing.assert_array_equal(out, expected)
                recovered = back.run(group, out)
                np.testing.assert_array_equal(recovered.output, inp)
                # Ring forwarding can take different paths in the two directions.
                required = sum(direct.work(i, full.dtype).outbound for i in range(6))
                self.assertGreaterEqual(recovered.totals.payload_bytes, required)
                self.assertGreaterEqual(result.totals.payload_bytes, required)
                return load.retained + load.outbound

        self.assertEqual(sum(run_group(6, member)), full.nbytes)

    def test_root_and_in_place(self):
        layout = ccl.MeshLayout(["x", "y"], [2, 2])
        tiled = ccl.ShardMap.tiled((8, 8), layout, [1, 0])
        root = ccl.ShardMap.root((8, 8), 4, 1)
        spread = ccl.Redistribution(root, tiled)
        flip = ccl.Redistribution(tiled, tiled, [1, 0])
        full = np.arange(64, dtype=np.float16).reshape(8, 8)

        def member(session):
            rank = session.rank
            with ccl.Group(session) as group:
                part = spread.run(group, root.extract(full, rank)).output
                first = flip.run(group, part, output=part)
                self.assertIs(first.output, part)
                np.testing.assert_array_equal(part, full.T[tiled.local(rank).slices])
                flip.run(group, part, output=part)
                self.assertGreaterEqual(group.cache.hits, 1)
                restored = spread.inverse().run(group, part)
                np.testing.assert_array_equal(restored.output, root.extract(full, rank))

        run_group(4, member)

    def test_empty(self):
        src = ccl.ShardMap.root((0, 2), 2)
        dst = ccl.ShardMap.split((2, 0), 0, (1, 1))
        move = ccl.Redistribution(src, dst, (1, 0))

        def member(session):
            with ccl.Group(session) as group:
                data = np.empty(src.local(session.rank).shape, np.int8)
                result = move.run(group, data, buffer_bytes=0)
                self.assertEqual(result.output.shape, (1, 0))
                self.assertEqual(result.totals.transfers, 0)

        run_group(2, member)

    def test_rollback(self):
        left = ccl.ShardMap.split((4, 4), 0, [2, 2])
        keep = ccl.Redistribution(left, left)
        # A geometry mismatch must be detected even if local shapes are equal.
        reverse = ccl.Redistribution(left, ccl.ShardMap(left.shape, left.boxes[::-1]))

        def member(session):
            source = np.full((2, 4), session.rank, dtype=np.int8)
            dest = np.full_like(source, -4)
            move = reverse if mismatch and not session.rank else keep
            with ccl.Group(session) as group:
                with self.assertRaises((ValueError, ccl.CollectiveError)):
                    move.run(group, source, output=dest, buffer_bytes=24 if mismatch else 23)
                np.testing.assert_array_equal(dest, -4)
            return session.progress.aborted

        for mismatch in (False, True):
            self.assertTrue(all(run_group(2, member)))

    def test_worker(self):
        with TemporaryDirectory() as path:
            with ccl.Job.launch([worker("mesh", path)] * 3, 551) as job:
                job.wait(60_000).check()
            actual = np.load(Path(path) / "gathered.npy", allow_pickle=False)
            full = np.repeat(np.array([0, 1, 2], dtype=np.float32), [1, 2, 3])
            np.testing.assert_array_equal(actual, np.broadcast_to(full, (5, 6)))
