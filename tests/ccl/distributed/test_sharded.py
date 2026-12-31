# SPDX-License-Identifier: Apache-2.0
"""Check sharded admission against scalar selection and the in-process routing plan."""

from dataclasses import fields
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import aigpu_ccl as ccl
from test_job import worker
from test_session import run_group


def reference(ids, gates, capacity, policy, normalize, values):
    chosen = {}
    for rank, (choices, weights) in enumerate(zip(ids, gates, strict=True)):
        for token in range(len(choices)):
            for lane in range(choices.shape[1]):
                expert = int(choices[token, lane])
                score = float(weights[token, lane])
                if score > 0:
                    chosen.setdefault(expert, []).append((rank, token, lane, score))
    results = [np.zeros((len(value), 2), dtype=np.float64) for value in values]
    totals = [np.zeros(len(value), dtype=np.float64) for value in values]
    for expert, occupants in chosen.items():
        if policy == "score":
            occupants.sort(key=lambda item: -item[3])
        for rank, token, _, score in occupants[:capacity[expert]]:
            a, b, c = map(float, values[rank][token])
            results[rank][token] += np.array([a + b + expert, c - b + expert]) * score
            totals[rank][token] += score
    if normalize:
        for data, row in zip(results, totals, strict=True):
            data[row > 0] /= row[row > 0, None]
    return [data.astype("f") for data in results]


def transform(expert, rows):
    a, b, c = rows.astype("f").T
    return np.stack([a + b + expert, c - b + expert], axis=1)


class Distributed(unittest.TestCase):
    def same_layout(self, left, right):
        for field in fields(left):
            first, second = getattr(left, field.name), getattr(right, field.name)
            if isinstance(first, np.ndarray):
                np.testing.assert_array_equal(first, second)
                self.assertFalse(first.flags.writeable)
                with self.assertRaises(ValueError):
                    first.flags.writeable = True
            else:
                self.assertEqual(first, second)

    def test_admission(self):
        rng = np.random.default_rng(56238)
        owners = [0, 1, 0, 3, 1, 3]
        sizes = [(6, 3), (0, 1), (7, 2), (2, 5)]
        ids = [np.empty((rows, width), dtype="u8") for rows, width in sizes]
        for choices in ids:
            for row in choices:
                row[:] = rng.permutation(len(owners))[:len(row)]
        gates = [rng.integers(0, 5, (rows, width)).astype("f") for rows, width in sizes]
        data = [rng.integers(-18, 18, (rows, 3)).astype("f2") for rows, _ in sizes]
        limits = [2, 0, 5, 1, 2, 4]
        for policy, normalize in (("first", False), ("score", False), ("score", True)):
            args = dict(capacity=limits, policy=policy, normalize=normalize)
            expected = reference(ids, gates, limits, policy, normalize, data)
            routing = ccl.ExpertRouting(owners, ids, gates, **args)

            def member(session):
                i = session.rank
                with ccl.Group(session) as group:
                    program = ccl.ExpertProgram.prepare(group, owners, ids[i], gates[i], **args)
                    self.assertEqual(program.outgoing, routing.counts[i])
                    self.assertEqual(program.incoming, tuple(row[i] for row in routing.counts))
                    self.assertEqual(program.report.counts.matrix, routing.counts)
                    self.assertEqual(program.sequence, 1)
                    self.assertEqual(program.report.counts.report.sequence, 6)
                    self.assertGreater(program.report.candidates.socket_bytes, 0)
                    self.same_layout(program.source, routing.sources[i])
                    self.same_layout(program.target, routing.targets[i])
                    for load in program.loads:
                        self.assertEqual(owners[load.expert], i)
                        self.assertEqual(load.requested, routing.requested[load.expert])
                        self.assertEqual(load.accepted, routing.accepted[load.expert])
                    prepared = program.dispatch(data[i])
                    self.assertEqual(len(prepared.rows), program.assigned_rows)
                    values = np.empty((len(prepared.rows), 2), dtype="f")
                    for part in program.target.slices:
                        for j in range(part.start, part.stop):
                            source = program.target.source_ranks[j]
                            index = program.target.source_rows[j]
                            np.testing.assert_array_equal(prepared.rows[j], data[source][index])
                        values[part.rows] = transform(part.expert, prepared.rows[part.rows])
                    returned = program.combine(values)
                    self.assertEqual(returned.ready.sequence, 11)
                    np.testing.assert_allclose(returned.output, expected[i], rtol=1e-6, atol=1e-6)
                    calls = []

                    def expert(code, rows):
                        self.assertEqual(owners[code], i)
                        self.assertGreater(len(rows), 0)
                        calls.append(code)
                        return transform(code, rows)

                    repeat = program.run(data[i], expert, output_shape=(2,), output_dtype="f")
                    np.testing.assert_array_equal(repeat.output, returned.output)
                    self.assertEqual(repeat.ready.sequence, 16)
                    self.assertEqual(calls, [load.expert for load in program.loads if load.accepted])
                    self.assertEqual(repeat.dispatch.totals, prepared.transfer.totals)
                    self.assertEqual(repeat.combine.totals, returned.transfer.totals)

            with self.subTest(policy=policy, normalize=normalize):
                run_group(4, member)

    def test_suppression(self):
        def member(session):
            n = session.rank * 2
            ids = np.zeros((n, 1), dtype=np.int32)
            gates = np.ones((n, 1), dtype=np.float32)
            data = np.ones((n, 2, 2), dtype=np.float32)
            with ccl.Group(session) as group:
                plan = ccl.ExpertProgram.prepare(group, [1], ids, gates, capacity=0)
                self.assertEqual(plan.assigned_rows, 0)
                result = plan.run(data, lambda *args: self.fail("unused expert"))
                np.testing.assert_array_equal(result.output, np.zeros_like(data))

        run_group(3, member)

    def test_bf16_return_and_snapshot(self):
        def member(session):
            ids = np.array([[0, 1]], dtype=np.int64)
            gates = np.array([[0.25, 0.75]], dtype=np.float32)
            values = np.full((1, 3), 0x3f80, dtype=np.uint16)
            with ccl.Group(session) as group:
                plan = ccl.ExpertProgram.prepare(group, [0, 1], ids, gates)
                ids.fill(0)
                gates.fill(0.)
                result = plan.run(values, lambda code, rows: rows + np.uint16(code * 128))
                np.testing.assert_array_equal(result.output, np.full((1, 3), 1.75, dtype="f"))

        run_group(2, member)

    def test_invalid_groups(self):
        for scenario in ("budget", "placement", "width", "duplicate", "score", "capacity",
                         "call", "shape", "callback", "nonfinite", "rank", "dtype",
                         "buffer", "different_sequence", "mixed_stage"):
            def member(session):
                i = session.rank
                owners = [0, 1]
                ids = np.array([[0, 1]], dtype="i4")
                weights = np.ones((1, 2), dtype="f")
                data = np.ones((1, 3), dtype="f")
                options = {}
                if scenario == "budget":
                    options["max_assignments"] = 3
                if scenario == "buffer":
                    options["buffer_bytes"] = 16
                if not i:
                    if scenario == "placement":
                        owners.reverse()
                    elif scenario == "duplicate":
                        ids.fill(0)
                    elif scenario == "score":
                        weights.fill(np.nan)
                    elif scenario == "capacity":
                        options["capacity"] = 1
                    elif scenario == "width":
                        ids = np.zeros((1, 0), dtype="i4")
                    elif scenario == "rank":
                        owners[0] = 3
                    elif scenario == "shape":
                        data = data[:0]

                def apply(_, rows):
                    if not i:
                        if scenario == "callback":
                            raise ArithmeticError("owner failure")
                        if scenario == "nonfinite":
                            return np.full_like(rows, np.nan)
                        if scenario == "dtype":
                            return rows.astype("f2")
                    return rows

                with ccl.Group(session) as group:
                    with self.assertRaises((ValueError, TypeError, ccl.CollectiveError, ArithmeticError)):
                        plan = ccl.ExpertProgram.prepare(group, owners, ids, weights, **options)
                        if scenario == "different_sequence":
                            another = ccl.ExpertProgram.prepare(group, owners, ids, weights)
                            if i:
                                plan = another
                        if scenario == "mixed_stage" and i:
                            plan.combine(np.ones((2, 3), dtype="f"))
                        else:
                            plan.run(data, None if scenario == "call" and i else apply)
                self.assertTrue(session.progress.aborted)

            with self.subTest(scenario=scenario):
                run_group(2, member)

    def test_process(self):
        with TemporaryDirectory() as root:
            workers = [worker("experts", root) for _ in range(3)]
            with ccl.Job.launch(workers, 480) as job:
                job.wait(60_000).check()
            for rank in range(3):
                rows = np.load(Path(root) / f"result-{rank}.npy", allow_pickle=False)
                if rank == 0:
                    np.testing.assert_array_equal(rows, [[1, 1, 1]])
                elif rank == 1:
                    np.testing.assert_array_equal(rows, [[4, 4, 4]])
                else:
                    np.testing.assert_array_equal(rows, [[0, 0, 0]])
