# SPDX-License-Identifier: Apache-2.0
"""Compare two-way routed batches to a direct token-by-token computation."""

import unittest

import numpy as np

import aigpu_ccl as ccl


def reference(ids, weights, owners, capacities, policy, normalize, inputs):
    ranks = len(ids)
    requests = [[] for _ in owners]
    for rank in range(ranks):
        rows, lanes = ids[rank].shape
        for row in range(rows):
            for lane in range(lanes):
                value = float(weights[rank][row, lane])
                if value > 0:
                    requests[ids[rank][row, lane]].append((rank, row, lane, value))
    counts = [[0] * ranks for _ in ids]
    routes = [[] for _ in ids]
    fanout = [[0] * len(x) for x in ids]
    surviving = set()
    for expert, candidates in enumerate(requests):
        if policy == "score":
            candidates.sort(key=lambda entry: -entry[3])
        target = owners[expert]
        for rank, row, lane, weight in sorted(candidates[:capacities[expert]]):
            counts[rank][target] += 1
            fanout[rank][row] += 1
            routes[target].append((expert, rank, row, lane))
            surviving.add((rank, row, lane))
    outputs = []
    for rank, choices in enumerate(ids):
        result = np.zeros((len(choices), 4), dtype=np.float64)
        for row, indices in enumerate(choices):
            selected = [(int(e), float(weights[rank][row, k])) for k, e in enumerate(indices)
                        if (rank, row, k) in surviving]
            norm = sum(w for _, w in selected) if normalize else 1.
            for expert, weight in selected:
                x, y, z = map(float, inputs[rank][row])
                value = np.array([x + expert, y * (1 + expert), z - expert, x + y + z])
                result[row] += value * (weight / norm)
        outputs.append(result.astype(np.float32))
    return requests, counts, routes, fanout, outputs


def transform(rank, expert, rows):
    x, y, z = rows.T
    return np.column_stack([x + expert, y * (expert + 1), z - expert, x + y + z])


class ExpertTests(unittest.TestCase):
    def test_routes(self):
        rng = np.random.default_rng(803)
        owners = [2, 0, 3, 0, 3, 2, 2]
        sizes = [(13, 3), (5, 1), (0, 4), (16, 2)]
        ids = [np.array([rng.choice(len(owners), k, replace=False) for _ in range(n)],
                        dtype=np.int32).reshape(n, k) for n, k in sizes]
        weights = [rng.integers(0, 5, size=shape).astype(np.float32) / 4 for shape in sizes]
        inputs = [rng.integers(-9, 9, size=(n, 3)).astype(np.float32) for n, _ in sizes]
        graph = ccl.Topology.grouped([2, 2], ccl.Profile("d2d", 2, 100),
                                    ccl.Profile("pcie", 100, 20))
        self.addCleanup(graph.close)
        options = ccl.Options(packet_bytes=17)
        for policy in ("score", "first"):
            for normalize in (True, False):
                for capacities in ([1000]*7, [2, 4, 0, 3, 5, 2, 1], [0]*7):
                    with self.subTest(policy=policy, normalize=normalize, capacity=capacities):
                        expected = reference(ids, weights, owners, capacities, policy, normalize, inputs)
                        requested, counts, targets, fanout, results = expected
                        route = ccl.ExpertRouting(owners, ids, weights, capacity=capacities,
                                                  policy=policy, normalize=normalize)
                        self.assertEqual(route.counts, tuple(map(tuple, counts)))
                        self.assertEqual(route.requested, tuple(map(len, requested)))
                        self.assertEqual(route.accepted,
                                         tuple(min(len(x), y) for x, y in zip(requested, capacities)))
                        self.assertEqual(route.dropped, sum(map(len, requested)) - sum(map(sum, counts)))
                        with ccl.ExpertExchange(graph, route, (3,), output_shape=(4,),
                                                options=options) as operation:
                            dispatch = operation.dispatch(inputs)
                            self.assertEqual(operation.dispatch_info.estimate.payload_bytes,
                                             dispatch.stats.payload_bytes)
                            for rank, data in enumerate(dispatch.outputs):
                                np.testing.assert_array_equal(route.sources[rank].fanout, fanout[rank])
                                target = route.targets[rank]
                                self.assertEqual(len(data), len(targets[rank]))
                                for part in target.slices:
                                    self.assertEqual(owners[part.expert], rank)
                                    self.assertEqual(route.accepted[part.expert], part.stop - part.start)
                                    for j in range(part.start, part.stop):
                                        expected_expert, source, row, lane = targets[rank][j]
                                        self.assertEqual(expected_expert, part.expert)
                                        self.assertEqual(source, target.source_ranks[j])
                                        self.assertEqual(row, target.source_rows[j])
                                        self.assertEqual(lane, target.source_lanes[j])
                                        np.testing.assert_array_equal(data[j], inputs[source][row])
                            visited = []

                            def expert(rank, index, rows):
                                visited.append(index)
                                self.assertEqual(rank, owners[index])
                                return transform(rank, index, rows)

                            execution = operation.run(inputs, expert)
                            self.assertEqual(sorted(visited),
                                             [i for i, v in enumerate(route.accepted) if v])
                            self.assertEqual(operation.return_info.estimate.payload_bytes,
                                             execution.combine.payload_bytes)
                            for expected, actual in zip(results, execution.outputs):
                                np.testing.assert_array_equal(actual, expected)
                        self.assertTrue(operation.closed)

    def test_snapshot_and_ties(self):
        ids = [np.array([[0, 1], [0, 1]], np.int64) for _ in range(2)]
        weights = [np.array([[.25, .75], [.5, .5]], np.float32) for _ in range(2)]
        route = ccl.ExpertRouting([1, 0], ids, weights, capacity=1)
        self.assertEqual(route.accepted, (1, 1))
        self.assertEqual(route.counts, ((1, 1), (0, 0)))
        weights[0][:] = 0
        ids[0][:] = 0
        with self.assertRaises(ValueError):
            route.sources[0].weights[0] = .1
        with ccl.Topology.uniform(2) as graph:
            exchange = ccl.ExpertExchange(graph, route, (2, 3), dtype=np.uint16,
                                          output_dtype=np.float16)
        original = np.arange(12, dtype=np.float32).reshape(2, 2, 3)
        inputs = [ccl.encode(original, np.uint16)] * 2
        with exchange:
            result = exchange.run(inputs, lambda r, i, x: ccl.decode(x).astype(np.float16))
            np.testing.assert_array_equal(result.outputs[0][0], original[0] * .75)
            np.testing.assert_array_equal(result.outputs[0][1], original[1] * .5)
            np.testing.assert_array_equal(result.outputs[1], 0)
        with self.assertRaises(ccl.CollectiveError):
            exchange.dispatch(inputs)

    def test_invalid_routes(self):
        ids = np.array([[0, 1]], np.uint64)
        weights = np.ones((1, 2), np.float32)
        for who, experts, values in (
                ([0], [ids], [weights]),
                ([0, 1], [ids], [weights]),
                ([0, 0], [ids.astype(np.float32)], [weights]),
                ([0, 0], [ids], [weights.astype(np.float64)]),
                ([0, 0], [np.array([[1, 1]])], [weights]),
                ([0, 0], [np.array([[-1, 0]])], [weights]),
                ([0, 0], [np.array([[2**64 - 1, 0]], np.uint64)], [weights]),
                ([0, 0], [ids], [-weights]),
                ([0, 0], [ids], [weights * np.nan]),
                ([0, 0], [ids], [weights.T]),
                ([0, 0], [ids], [])):
            with self.assertRaises((ValueError, TypeError)):
                ccl.ExpertRouting(who, experts, values)
        for config in (dict(capacity=-1), dict(capacity=[1]), dict(normalize=1),
                       dict(policy="random"), dict(max_assignments=1)):
            with self.assertRaises((ValueError, TypeError)):
                ccl.ExpertRouting([0, 0], [ids], [weights], **config)

    def test_execution_failures(self):
        ids = [np.array([[0, 1]], np.int32)]
        weights = [np.array([[.75, .75]], np.float32)]
        route = ccl.ExpertRouting([0, 0], ids, weights)
        with ccl.Topology.uniform(1) as graph:
            with self.assertRaises(ValueError):
                ccl.ExpertExchange(graph, route, (5,), result_bytes=19)
            with ccl.ExpertExchange(graph, route, (5,)) as exchange:
                inputs = [np.ones((1, 5), np.float32)]
                with self.assertRaises(TypeError):
                    exchange.run(inputs, lambda r, e, x: x.astype(np.float64))
                with self.assertRaises(ValueError):
                    exchange.run(inputs, lambda r, e, x: x[:0])
                with self.assertRaises(ValueError):
                    exchange.combine(inputs)
                with self.assertRaises(ccl.CollectiveError) as error:
                    exchange.run(inputs, lambda r, e, x: x * np.finfo(np.float32).max)
                self.assertEqual(error.exception.status, ccl.Status.OVERFLOW)
                with self.assertRaises(ccl.CollectiveError) as error:
                    exchange.run(inputs, lambda r, e, x: x * np.inf)
                self.assertEqual(error.exception.status, ccl.Status.NON_FINITE)
                good = exchange.run(inputs, lambda r, e, x: x)
                np.testing.assert_array_equal(good.outputs[0], 1.5)
                np.testing.assert_array_equal(inputs[0], 1)

    def test_all_empty(self):
        ids = [np.empty((0, 1), np.int32)] * 3
        scores = [np.empty((0, 1), np.float32)] * 3
        table = ccl.ExpertRouting([2], ids, scores)
        with ccl.Topology.uniform(3) as graph, ccl.ExpertExchange(graph, table, (32,)) as operation:
            data = [np.empty((0, 32), np.float32)] * 3
            result = operation.run(data, lambda *_: self.fail("called empty expert"))
            self.assertEqual(result.combine.payload_bytes, 0)
            for item in result.outputs:
                self.assertEqual(item.shape, (0, 32))
