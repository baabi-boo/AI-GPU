# SPDX-License-Identifier: Apache-2.0
"""Parent-controlled native session splits, membership rotation and failure isolation."""

from copy import copy, deepcopy
import json
from pathlib import Path

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.elastic as e
import aigpu_ccl.embedding as emb
import aigpu_ccl.managed as m
import aigpu_ccl.sparse as sp
import aigpu_ccl.training as tr
from managed_case import Case, equal, schema


def cohort(workers, arrays):
    layout = m.Placement.partition(schema(arrays), len(workers))
    return e.Cohort(tr.Optimizer(layout, tr.Parameters(tr.SGD(), .125)), workers)


class Cohorts(Case):
    def open(self):
        self.start(4)
        self.values = {"array": np.arange(7, dtype="f4")}
        self.team = cohort((1, 3), self.values)
        self.next = cohort((2, 1), self.values)
        self.runs = self.run_ranks(lambda i: e.Run(self.groups[i], self.team, 237, call=c.Call(21)))
        self.old = [run.group for run in self.runs]
        for i, run in enumerate(self.runs):
            self.receipt(run.ready, i, 21)
            self.assertEqual(run.worker, i)
            self.assertEqual(run.rank, self.team.rank(i))
            self.assertEqual(run.epoch, 237)
            self.assertEqual(run.cohort, self.team)
            self.assertFalse(run.closed)

        def initialize(i):
            run = self.runs[i]
            if run.group is None:
                return None
            plan = run.cohort.optimizer
            local = plan.placement.local(run.rank)
            with local.upload(self.leases[i], local.extract(self.values)) as piece:
                with plan.initialize(run.group, piece, self.leases[i]) as result:
                    return result.state.retain()
        self.states = self.run_ranks(initialize)
        self.move = self.team.transition(self.next, limits=e.Limits(window=37))

    def test_train_rotate(self):
        self.open()
        self.assertEqual(self.move.union, (1, 2, 3))
        self.assertIsNone(self.move.rank(0))
        self.assertIsNone(self.next.rank(3))
        self.assertEqual(self.move.storage(0), 0)
        self.assertEqual(self.move.storage(3), 0)
        self.assertGreater(self.move.storage(1), 0)
        self.assertEqual(self.move.arrays(0), 0)
        self.assertGreater(self.move.arrays(3), 0)
        results = self.run_ranks(lambda i: self.runs[i].advance(
            self.move, self.states[i], self.leases[i] if i in self.next.workers else None,
            call=c.Call(36)))
        for i, run in enumerate(self.runs):
            result = results[i]
            self.receipt(result.receipt, i, 36)
            self.assertEqual(run.epoch, 239)
            self.assertEqual(run.rank, self.next.rank(i))
            if self.old[i]:
                self.assertTrue(self.old[i].closed)
                self.assertTrue(self.old[i].session.closed)
                self.assertFalse(self.states[i].closed)
            self.assertEqual(result.handoff is None, i == 0)
            if result.handoff:
                self.assertEqual(result.handoff.member.physical, self.move.union.index(i))
            with copy(result) as clone:
                self.assertEqual(clone.state is None, run.rank is None)
                if clone.state is not None:
                    self.assertEqual(run.group.rank, run.rank)
                    self.assertEqual(run.group.session.epoch, 239)
                    self.assertEqual(clone.state.rank, run.rank)
        def train(i):
            run = self.runs[i]
            if run.group is None:
                return None
            opt = run.cohort.optimizer
            gradients = {"array": np.full_like(self.values["array"], i)}
            with opt.gradient(run.rank).upload(self.leases[i], gradients) as shard:
                return opt.step(run.group, results[i].state, shard, self.leases[i])
        final = self.run_ranks(train)
        for i in self.next.workers:
            equal(final[i].weights.arrays(), {"array": self.values["array"] - 1.5 * .125})
        for run in self.runs:
            run.close()
            self.assertTrue(run.closed)
            with self.assertRaises(RuntimeError):
                run.group
        self.run_ranks(lambda i: self.sessions[i].barrier())

    def test_unique_child_owner(self):
        self.open()
        for item in self.runs:
            with self.assertRaises(TypeError):
                copy(item)
            with self.assertRaises(TypeError):
                deepcopy(item)
            self.assertFalse(item.closed)
            if item.group is not None:
                self.assertFalse(item.group.closed)
                self.assertFalse(item.group.session.closed)
        self.run_ranks(lambda i: self.old[i].session.barrier() if self.old[i] else None)

    def test_fail_after_split(self):
        self.open()
        leases = [None, self.leases[1], self.leases[2], None]
        self.reject(lambda i: self.runs[i].advance(self.move, self.states[i], leases[i],
                                                   budget=m.Budget(arrays=1) if i == 1 else m.Budget()),
                    (ValueError,))
        for i, run in enumerate(self.runs):
            self.assertEqual(run.cohort, self.team)
            self.assertEqual(run.epoch, 237)
            self.assertIs(run.group, self.old[i])
            if self.states[i] is not None:
                self.assertTrue(self.states[i].inspect())
                self.assertFalse(run.group.closed)
        self.run_ranks(lambda i: self.old[i].session.barrier() if self.old[i] else None)

    def test_unexpected_standby_state(self):
        self.open()
        self.reject(lambda i: self.runs[i].advance(
            self.move, self.states[i] if i else self.states[1],
            self.leases[i] if i in self.next.workers else None), (ValueError,))

    def test_other_plan(self):
        self.open()
        other = self.team.transition(cohort((1, 2), self.values))
        self.reject(lambda i: self.runs[i].advance(
            self.move if i else other, self.states[i],
            self.leases[i] if i in self.next.workers else None), (ValueError,))

    def test_epoch_overflow(self):
        self.start(1)
        unit = cohort((0,), {"x": np.ones(1, "f4")})
        run = self.own(e.Run(self.groups[0], unit, 2**64 - 2))
        with self.assertRaises(ValueError):
            run.advance(unit.transition(unit), None, None)
        self.assertTrue(self.sessions[0].progress.aborted)

    def test_invalid_epoch(self):
        self.start(2)
        unit = cohort((1,), {"x": np.ones(1, "f4")})
        self.reject(lambda i: e.Run(self.groups[i], unit, self.sessions[i].epoch), (ValueError,))

    def test_inactive_group(self):
        self.start(2)
        unit = cohort((0, 3), {"x": np.ones(1, "f4")})
        self.reject(lambda i: e.Run(self.groups[i], unit, 271), (ValueError,))

    def test_invalid_members(self):
        plan = sp.Optimizer(emb.Table.balanced(8, 2, 3))
        for bad in ((1, 2), (0, 1, 128), (0, 0, 1), (0, 1, True)):
            with self.assertRaises((ValueError, TypeError)):
                e.Cohort(plan, bad)

    def test_live_processes(self):
        script = Path(__file__).with_name("elastic_worker.py")
        workers = []
        for worker in range(4):
            folder = self.path / str(worker)
            folder.mkdir()
            workers.append(c.Worker.python(script, directory=folder))
        with c.Job.launch(workers, epoch=209, socket_bytes=4096) as job:
            report = job.wait(timeout_ms=60000).check()
        records = []
        for rank in range(4):
            base = self.path / str(rank)
            record = json.loads((base / "receipt.json").read_text())
            self.assertEqual(record["pid"], report.workers[rank].pid)
            self.assertEqual(record["standby"], rank == 1)
            self.assertEqual(record["epoch"], 404)
            self.assertGreater(record["calls"], 10)
            records.append(record)
        self.assertEqual(len({item["calls"] for item in records}), 1)
        self.assertEqual(len({item["digest"] for item in records if item["digest"]}), 1)
        self.assertGreater(sum(item["bytes"] for item in records), 0)
        arrays = [np.load(self.path / str(rank) / "final.npz") for rank in (3, 0)]
        try:
            model = np.concatenate([a["master"] for a in arrays])
            last = np.concatenate([a["last"] for a in arrays])
            visits = np.concatenate([a["visits"] for a in arrays])
            before = np.arange(39, dtype="f4").reshape(13, 3)
            expected = np.ones(13, dtype="u8") * 3
            expected[5] = 0
            expected[11] = 0
            np.testing.assert_array_equal(last, expected)
            np.testing.assert_array_equal(visits, expected)
            before[expected != 0] -= .125 * (1 + 2 + 3)
            np.testing.assert_array_equal(model, before)
        finally:
            for image in arrays:
                image.close()
