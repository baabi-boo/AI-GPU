# SPDX-License-Identifier: Apache-2.0
"""Exercise ctypes through a freshly built CCL shared object."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import ctypes as ct
import gc
import os
from pathlib import Path
import re
import subprocess
import threading
import unittest
from unittest.mock import patch
import weakref

import numpy as np

import aigpu_ccl as ccl
from aigpu_ccl import _abi

F32 = np.dtype(np.float32)
ALGORITHMS = ("automatic", "ring", "double_tree", "hierarchical", "pairwise")


class ApiTests(unittest.TestCase):
    def test_exports(self):
        library = _abi.library()
        listing = subprocess.check_output(["nm", "-D", "--defined-only", library.path], text=True)
        header = Path(__file__).resolve().parents[3] / "sw/ccl/include/aigpu/ccl.h"
        declarations = set(re.findall(r"\b(aigpuCcl\w+)\(", header.read_text()))
        symbols = set(re.findall(r"\b(aigpuCcl\w+)@@AIGPU_CCL_1", listing))
        self.assertEqual(symbols, declarations)
        functions = {f"aigpuCcl{name}" for name in vars(library) if name[0].isupper()}
        self.assertEqual(functions, declarations)
        self.assertEqual(library.Version(), 1)
        for status in ccl.Status:
            self.assertEqual(library.StatusName(status).decode(), status.name.lower())
        self.assertEqual(library.StatusName(9999), b"unknown")
        self.assertEqual(ct.sizeof(_abi.Handle), 8)
        print(f"verified {len(symbols)} CCL exports", flush=True)

    def test_explicit_library(self):
        path = os.environ["AIGPU_CCL_LIBRARY"]
        with patch.dict(os.environ, {"AIGPU_CCL_LIBRARY": ""}):
            with self.assertRaises(ImportError):
                ccl.Topology.uniform(3)
            with self.assertRaises(FileNotFoundError):
                ccl.Topology.uniform(2, library=path + ".missing")
            with ccl.Topology.uniform(1, library=path) as graph:
                values = [np.arange(4, dtype=F32)]
                result = ccl.all_reduce(values, topology=graph)
                np.testing.assert_array_equal(result[0], values[0])

    def test_topology(self):
        near = ccl.Profile("d2d", 1, 100)
        far = ccl.Profile("network", 10, 25)
        endpoints = [ccl.Endpoint(1, 2, die) for die in range(2)] + [ccl.Endpoint(3, 7)]
        links = [ccl.Link(1, 2, far, 7, 3), ccl.Link(2, 0, far, 8, 3),
                 ccl.Link(0, 1, near, 6)]
        with self.assertRaises(ccl.CollectiveError) as error:
            ccl.Topology.directed(endpoints, links[:-1])
        self.assertEqual(error.exception.status, ccl.Status.DISCONNECTED)
        with ccl.Topology.directed(endpoints, links) as graph:
            self.assertEqual((graph.info.ranks, graph.info.links, graph.info.groups), (3, 3, 2))
            self.assertEqual(graph.endpoint(2), endpoints[2])
            self.assertEqual(graph.rank(endpoints[0]), 0)
            self.assertEqual(graph.link(1), links[0])
            with self.assertRaises(ccl.CollectiveError):
                graph.subset([1, 2])
            with graph.subset([2, 1, 0]) as reverse:
                self.assertEqual(reverse.rank(endpoints[2]), 0)
        with ccl.Topology.grouped([1, 2, 5], near, far) as graph:
            self.assertEqual((graph.info.ranks, graph.info.groups), (8, 3))
            with graph.subset([1, 2, 7]) as sub:
                self.assertEqual(sub.info.groups, 2)
                self.assertEqual(sub.link(0).profile, near)
                self.assertEqual(sub.link(1).profile, far)
        self.assertTrue(graph.closed)
        graph.close()
        with self.assertRaises(ccl.CollectiveError):
            graph.endpoint(0)

    def test_snapshot(self):
        lengths = np.array([2, 0, 3], np.int64)
        request = ccl.Request("all_gather", np.float16, [11, 5], -1, lengths)
        lengths[0] = 0
        default = ccl.Options.defaults()
        self.assertEqual(default.algorithm, "automatic")
        self.assertGreater(default.packet_bytes, 16)
        with ccl.Topology.uniform(3, ccl.Profile("pcie", 500, 16000)) as graph:
            plan = ccl.Plan.compile(graph, request, ccl.Options(packet_bytes=10))
        with plan:
            plan.verify()
            self.assertEqual(plan.options.packet_bytes, 10)
            self.assertEqual(plan.request.lengths, (2, 0, 3))
            self.assertEqual(plan.request.axis, 1)
            self.assertEqual(plan.info.scalar, "f16")
            rank = plan.rank_info(1)
            self.assertEqual(rank.input.bytes, 0)
            self.assertEqual(rank.input.shape, (11, 0))
            self.assertEqual(rank.output.bytes, 110)
            self.assertEqual(rank.output.shape, (11, 5))
            self.assertEqual(rank.output.row_stride, 10)
            self.assertFalse(rank.output.contiguous)
            self.assertEqual(rank.output.regions, 2)
            route = plan.route(1, 2)
            self.assertEqual(route.latency_ns, 500)
            self.assertEqual(route.bottleneck_bytes_per_us, 16000)
            self.assertEqual(len(route.links), 1)
            summary = plan.info.estimate
            hops = [plan.link_stats(i) for i in range(plan.info.links)]
            self.assertEqual(sum(link.bytes for link in hops), summary.routed_bytes)
            choices = [plan.candidate(i) for i in range(plan.info.candidates)]
            self.assertEqual({item.algorithm for item in choices}, set(ALGORITHMS[1:]))
            self.assertEqual(min(c.estimate.estimated_ns for c in choices), summary.estimated_ns)
            rounds = [plan.round(i) for i in range(summary.rounds)]
            self.assertEqual(sum(r.count for r in rounds), summary.transfers)
            self.assertEqual(sum(r.estimated_ns for r in rounds), summary.estimated_ns)
            self.assertEqual(sum(r.payload_bytes for r in rounds), summary.payload_bytes)
            for index, r in enumerate(rounds):
                for event in range(r.first, r.first + r.count):
                    transfer = plan.transfer(event)
                    self.assertEqual(transfer.round, index)
                    self.assertEqual(transfer.action, "copy")
                    segment = plan.segment(transfer.segment)
                    self.assertIsNone(segment.destination)
                    self.assertIn(segment.source, (0, 2))
                    self.assertLessEqual(segment.wire_bytes, 10)
                    self.assertEqual(segment.wire_bytes, segment.elements * 2)
        with self.assertRaises(ccl.CollectiveError):
            plan.verify()

    def test_invalid(self):
        for value in (0, -1, 129, 1 << 80, False, 2.5, np.bool_(True)):
            with self.subTest(value=value), self.assertRaises((TypeError, ValueError)):
                ccl.Topology.uniform(value)
        for shape in ([], (True,), (1.5,), (1,) * 9, "12", (1 << 65,)):
            with self.subTest(shape=shape), self.assertRaises((TypeError, ValueError)):
                ccl.Request("all_reduce", F32, shape)
        for dtype in (np.float64, np.uint32, bool, object, ">f4", [("x", "f2")]):
            with self.assertRaises(TypeError):
                ccl.Request("all_reduce", dtype, (3, 5))
        with self.assertRaises(ValueError):
            ccl.Request("all_reduce", F32, (3,), reduction="mul")
        with self.assertRaises(ValueError):
            ccl.Request("all_to_all", F32, (0,), lengths=((1, 2), (0,)))
        with self.assertRaises(TypeError):
            ccl.Request("all_gather", F32, (1,), lengths=(True, 0))
        with self.assertRaises(ValueError):
            ccl.Request("reduce_scatter", F32, (3,), lengths=(1, 1))
        with self.assertRaises(ValueError):
            ccl.Request("broadcast", F32, (2, 2), axis=1)
        with self.assertRaises(ValueError):
            ccl.Topology.uniform(2, ccl.Profile("unknown", 100, 1))
        with self.assertRaises(TypeError):
            ccl.Plan()
        with ccl.Topology.uniform(3) as graph:
            with self.assertRaises(ccl.CollectiveError) as error:
                ccl.Plan.compile(graph, ccl.Request("all_reduce", F32, (5,)),
                                 ccl.Options(rank_bytes=0))
            self.assertEqual(error.exception.status, ccl.Status.RESOURCE_LIMIT)
            self.assertIn("no feasible", error.exception.detail)
            for option in (ccl.Options(algorithm="none"), ccl.Options(rank_bytes=-1)):
                with self.assertRaises(ValueError):
                    ccl.Plan.compile(graph, ccl.Request("all_reduce", F32, (3,)), option)


class TensorTests(unittest.TestCase):
    def test_quantization(self):
        rng = np.random.default_rng(17)
        data = rng.normal(size=(8, 7, 9)).astype(np.float32)
        bits = data.view(np.uint32)
        raw = ((bits + 0x7fff + ((bits >> 16) & 1)) >> 16).astype(np.uint16)
        np.testing.assert_array_equal(ccl.encode(data, np.uint16), raw)
        restored = (raw.astype(np.uint32) << 16).view(F32)
        np.testing.assert_array_equal(ccl.decode(raw), restored)
        for dtype in (np.float16, np.float32):
            converted = ccl.encode(data, dtype)
            self.assertEqual(converted.dtype, dtype)
            np.testing.assert_array_equal(converted, data.astype(dtype))
            np.testing.assert_array_equal(ccl.decode(converted), converted.astype(F32))
        values = np.array([-130, -128, -3.5, -1.5, 0.5, 2.5, 127, 128], F32)
        expected = np.clip(np.rint(values), -128, 127).astype(np.int8)
        np.testing.assert_array_equal(ccl.encode(values, np.int8), expected)
        with self.assertRaises(ccl.CollectiveError) as error:
            ccl.encode(values, np.int8, overflow="reject")
        self.assertEqual(error.exception.status, ccl.Status.OVERFLOW)
        with self.assertRaises(ccl.CollectiveError) as error:
            ccl.decode(np.array([0x7fc1], dtype=np.uint16))
        self.assertEqual(error.exception.status, ccl.Status.NON_FINITE)
        with self.assertRaises(TypeError):
            ccl.encode(values.astype(np.float64), F32)
        self.assertEqual(ccl.encode(np.empty((3, 0), F32), np.int8).shape, (3, 0))

    def test_reductions(self):
        rng = np.random.default_rng(24)
        matrices = rng.integers(-3, 5, size=(5, 3, 2, 7)).astype(F32)
        for mode, reducer in (("sum", np.sum), ("product", np.prod), ("mean", np.mean),
                              ("minimum", np.min), ("maximum", np.max)):
            expected = reducer(matrices.astype(np.float64), axis=0).astype(F32)
            for algorithm in ALGORITHMS:
                config = ccl.Options(algorithm, packet_bytes=48)
                values = ccl.all_reduce(matrices, mode, options=config)
                self.assertEqual(len(values), 5)
                for value in values:
                    np.testing.assert_array_equal(value, expected)
                np.testing.assert_array_equal(ccl.reduce(matrices, 3, mode, options=config), expected)
        for dtype in (np.float16, np.uint16, np.int8):
            items = [ccl.encode(x, dtype) for x in matrices]
            values = ccl.all_reduce(items)
            for value in values:
                self.assertEqual(value.dtype, dtype)
                np.testing.assert_array_equal(ccl.decode(value), np.sum(matrices, axis=0))

    def test_axis_collectives(self):
        rng = np.random.default_rng(100)
        shape = (5, 2, 11, 8)
        data = rng.standard_normal(shape, dtype=F32)
        for axis, extent in enumerate(shape):
            lengths = [0, 1, extent - 2, 1]
            shards = [item.copy() for item in np.split(data, np.cumsum(lengths)[:-1], axis)]
            replicas = ccl.all_gather(shards, axis=axis - len(shape))
            for result in replicas:
                np.testing.assert_array_equal(result, data)
            np.testing.assert_array_equal(ccl.gather(shards, 1, axis), data)
            scattered = ccl.scatter(data, 4, lengths, axis, 3)
            reduced = ccl.reduce_scatter(replicas, lengths, axis, "mean")
            for first, second, expected in zip(scattered, reduced, shards):
                np.testing.assert_array_equal(first, expected)
                np.testing.assert_array_equal(second, expected)
                self.assertTrue(first.flags.c_contiguous)
        equal = ccl.reduce_scatter([data, data])
        for actual, expected in zip(equal, np.split(data * 2, 2, axis=-1)):
            np.testing.assert_array_equal(actual, expected)
        np.testing.assert_array_equal(ccl.all_gather(ccl.scatter(data, 4))[0], data)

    def test_bit_copies(self):
        data = np.arange(65536, dtype=np.uint16).reshape(256, 256)
        results = ccl.broadcast(data, 4, 1)
        results.append(ccl.send_receive(data, 3, 2, 1))
        for item in results:
            np.testing.assert_array_equal(data, item)
            self.assertFalse(np.shares_memory(data, item))

    def test_variable_exchange(self):
        rng = np.random.default_rng(61)
        for ranks in (1, 3, 7):
            counts = rng.integers(0, 5, size=(ranks, ranks))
            if ranks > 1:
                counts[1, :] = 0
                counts[:, 0] = 0
            for axis in range(3):
                grid = []
                for row in counts:
                    parts = []
                    for length in row:
                        shape = [3, 5, 7]
                        shape[axis] = length
                        parts.append(rng.integers(-128, 128, size=shape, dtype=np.int8))
                    grid.append(parts)
                inputs = [np.concatenate(row, axis=axis) for row in grid]
                outputs = ccl.all_to_all_v(inputs, counts, axis=axis)
                for rank, actual in enumerate(outputs):
                    expected = np.concatenate([values[rank] for values in grid], axis=axis)
                    np.testing.assert_array_equal(actual, expected)
                recovered = ccl.all_to_all_v(outputs, counts.T, axis=axis)
                for actual, expected in zip(recovered, inputs):
                    np.testing.assert_array_equal(actual, expected)

    def test_malformed_inputs(self):
        data = np.ones((3, 4), F32)
        misaligned = np.ndarray(data.shape, F32, buffer=bytearray(data.nbytes + 1), offset=1)
        for items in ([], [None], [misaligned], [data.T], [data, data.astype("f2")],
                      [data, data.reshape(2, 6)], [np.zeros((), F32)]):
            with self.subTest(count=len(items)), self.assertRaises((ValueError, TypeError)):
                ccl.all_reduce(items)
        with self.assertRaises(ValueError):
            ccl.all_gather([data, data], axis=2)
        with self.assertRaises(ValueError):
            ccl.all_to_all_v([data, data], [[1, 2], [2, 0]])
        with self.assertRaises(ValueError):
            ccl.all_to_all_v([data, data], [[1, 2], [1, -1]])
        with self.assertRaises(ccl.CollectiveError):
            ccl.reduce_scatter([data, data], axis=0)
        with ccl.Topology.uniform(4) as graph:
            with self.assertRaises(ValueError):
                ccl.broadcast(data, 3, topology=graph)

    def test_alias_and_publication(self):
        with ccl.Topology.uniform(2) as topology:
            with ccl.Plan.compile(topology, ccl.Request("all_reduce", np.int8, (4,))) as plan:
                data = [np.array([120, -100, -1, 1], np.int8), np.array([10, -40, -8, 1], np.int8)]
                mirrored = plan.execute(data, outputs=reversed(data))
                self.assertIs(mirrored.outputs[0], data[1])
                self.assertEqual(mirrored.stats.saturated_elements, 4)
                self.assertEqual(mirrored.stats.combined_elements, 4)
                self.assertEqual(mirrored.stats.payload_bytes, plan.info.estimate.payload_bytes)
                for item in data:
                    np.testing.assert_array_equal(item, [127, -128, -9, 2])
            with ccl.Plan.compile(topology, ccl.Request("all_reduce", F32, (2, 4))) as plan:
                src = [np.zeros((2, 4), F32), np.ones((2, 4), F32)]
                dst = [np.full((2, 4), 41, F32), np.full((2, 4), 11, F32)]
                with self.assertRaises(ccl.CollectiveError):
                    plan.execute(src, outputs=[dst[0], dst[0]])
                src[1][1, 3] = np.inf
                with self.assertRaises(ccl.CollectiveError) as error:
                    plan.execute(src, outputs=dst)
                self.assertEqual(error.exception.status, ccl.Status.NON_FINITE)
                dst[0].flags.writeable = False
                with self.assertRaises(ValueError):
                    plan.execute(src, outputs=dst)
                np.testing.assert_array_equal(dst[0], 41)
                np.testing.assert_array_equal(dst[1], 11)


class ParticipantTests(unittest.TestCase):
    def test_progress(self):
        values = np.arange(3*4*10, dtype=F32).reshape(3, 4, 10)
        request = ccl.Request("reduce_scatter", F32, (4, 10), axis=1, lengths=[4, 0, 6])
        with ExitStack() as stack:
            with ccl.Topology.uniform(3) as graph:
                plan = ccl.Plan.compile(graph, request, ccl.Options("ring", packet_bytes=48))
            with plan:
                steps = [plan.transfer(i) for i in range(plan.info.estimate.transfers)]
                workers = [stack.enter_context(plan.begin(rank, data)) for rank, data in enumerate(values)]
            expected = np.split(np.sum(values, axis=0), [4, 4], axis=1)
            values.fill(0)
            for event, transfer in enumerate(steps):
                sender = workers[transfer.source]
                receiver = workers[transfer.destination]
                self.assertEqual(sender.next().direction, "send")
                self.assertEqual(sender.next().peer, receiver.rank)
                self.assertEqual(receiver.next().direction, "receive")
                self.assertEqual(receiver.next().peer, sender.rank)
                self.assertEqual(sender.next().event, event)
                with self.assertRaises(ccl.CollectiveError):
                    receiver.finish()
                with self.assertRaises(ccl.CollectiveError):
                    sender.send(event + 1)
                packet = sender.send(event)
                self.assertEqual(len(packet), receiver.next().bytes)
                with self.assertRaises(ccl.CollectiveError):
                    receiver.receive(event, packet[:-1])
                with self.assertRaises(TypeError):
                    receiver.receive(event, bytearray(packet))
                receiver.receive(event, packet)
            for rank, item in enumerate(workers):
                self.assertEqual(item.next().direction, "finish")
                result = item.finish(output=np.empty(expected[rank].shape, F32))
                np.testing.assert_array_equal(result.output, expected[rank])
                self.assertEqual(result.saturated_elements, 0)
                with self.assertRaises(ccl.CollectiveError):
                    item.finish()

    def test_corrupt(self):
        request = ccl.Request("all_reduce", F32, (103,))
        with ccl.Topology.uniform(4) as graph, ccl.Plan.compile(graph, request) as plan:
            rank = plan.transfer(0).destination
            with plan.begin(rank, np.ones(103, F32)) as worker:
                invalid = b"\xff" * worker.next().bytes
                with self.assertRaises(ccl.CollectiveError) as error:
                    worker.receive(0, invalid)
                self.assertEqual(error.exception.status, ccl.Status.CORRUPT_MESSAGE)
                with self.assertRaises(ccl.CollectiveError) as error:
                    worker.next()
                self.assertEqual(error.exception.status, ccl.Status.ABORTED)

    def test_lifetime(self):
        graph = ccl.Topology.uniform(4)
        old = graph._handle
        reference = weakref.ref(graph)
        del graph
        gc.collect()
        self.assertIsNone(reference())
        self.assertEqual(_abi.library().Retain(old), ccl.Status.INVALID_HANDLE)

        # Park a call after acquiring its native lease, then close the
        # Python owner and free the topology while the worker still uses it.
        graph = ccl.Topology.uniform(3)
        plan = ccl.Plan.compile(graph, ccl.Request("all_reduce", F32, (3,)))
        started = threading.Event()
        proceed = threading.Event()

        def inputs():
            started.set()
            if not proceed.wait(10):
                raise RuntimeError("test synchronization timed out")
            for i in range(3):
                yield np.full(3, i, F32)

        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(plan.execute, inputs())
            try:
                self.assertTrue(started.wait(5))
                graph.close()
                plan.close()
                with self.assertRaises(ccl.CollectiveError) as error:
                    plan.execute(inputs())
                self.assertEqual(error.exception.status, ccl.Status.INVALID_HANDLE)
            finally:
                proceed.set()
            result = future.result(5)
            np.testing.assert_array_equal(result.outputs[0], 3)
        self.assertEqual(_abi.library().Retain(plan._handle), ccl.Status.INVALID_HANDLE)

    def test_concurrent(self):
        request = ccl.Request("all_reduce", F32, (13, 16), reduction="mean")
        with ccl.Topology.uniform(4) as graph, ccl.Plan.compile(graph, request) as plan:
            def one(seed):
                src = np.random.default_rng(seed).standard_normal((4, 13, 16), dtype=F32)
                actual = plan.execute(src)
                expected = np.mean(src.astype(np.float64), axis=0).astype(F32)
                for item in actual.outputs:
                    np.testing.assert_array_equal(item, expected)
                return actual.stats

            with ThreadPoolExecutor(6) as pool:
                stats = list(pool.map(one, range(80)))
            self.assertEqual(len(set(stats)), 1)
