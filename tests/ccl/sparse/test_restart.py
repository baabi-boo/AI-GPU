# SPDX-License-Identifier: Apache-2.0
"""Publication, resharding and rejection of inconsistent trusted sparse checkpoints."""

import json
from pathlib import Path

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as emb
import aigpu_ccl.sparse as sp
import aigpu_drm.tensor as t
from managed_case import equal
from sparse_case import Sparse
from sparse_worker import graph, initial


def expected(count):
    weights = initial().astype("f8")
    source, target, y = graph()
    velocity = np.zeros_like(weights)
    for _ in range(count):
        gradient = np.zeros_like(weights)
        for left, right, truth in zip(source, target, y):
            diff = (weights[left] @ weights[right] - truth) / len(source)
            gradient[left] += weights[right] * diff
            gradient[right] += weights[left] * diff
        velocity = .5 * velocity + gradient
        weights -= .125 * velocity
    return weights


class Restart(Sparse):
    def test_private_processes(self):
        script = Path(__file__).with_name("sparse_worker.py")
        for mode, size, epoch, updates in (("first", 3, 54, 2), ("second", 2, 55, 4)):
            worker = c.Worker.python(script, (mode, self.path))
            with c.Job.launch([worker] * size, epoch) as job:
                report = job.wait(90000).check()
            target = expected(updates)
            covered = np.zeros(9)
            identities = set()
            for rank in range(size):
                path = self.path / f"{mode}-{rank}.json"
                record = json.loads(path.read_text(encoding="ascii"))
                identities.add(record["identity"])
                self.assertEqual(record["steps"], updates)
                self.assertGreater(record["calls"], 10)
                self.assertEqual(record["pid"], report.workers[rank].pid)
                lo, hi = record["interval"]
                covered[lo:hi] += 1
                with np.load(path.with_suffix(".npz")) as fields:
                    np.testing.assert_allclose(fields["master"], target[lo:hi], atol=2e-7, rtol=1e-6)
                    visits = np.asarray([updates] * 8 + [0], dtype="u8")[lo:hi]
                    np.testing.assert_array_equal(fields["visits"], visits)
                    np.testing.assert_array_equal(fields["last"], visits)
            self.assertEqual(len(identities), 1)
            np.testing.assert_array_equal(covered, 1)

    def test_history(self):
        before = self.begin(sp.AdamW(.5, .75, amsgrad=True))
        self.save(before, label="initial")
        first = self.step(before, self.lookup(before, [[1, 1], [2], [5]]))
        self.save(first, label="first", expected=1, root=1)
        branch = self.run_ranks(lambda i: self.restore(i, revision="initial"))
        self.assertEqual(branch[0].state.identity, before[0].state.identity)
        second = self.step(first, self.lookup(first, [[4], [], [1, 7]]))
        reference = self.fields(second)
        table = emb.Table.split([0, 9], 3, name="words")
        self.plan = sp.Optimizer(table, self.plan.policy, padding=0)
        self.start(2)
        restart = self.run_ranks(lambda i: self.restore(i, revision="first", root=1))
        self.assertEqual(restart[0].restored.label, "first")
        self.assertEqual(restart[0].state.updates, 1)
        next_result = self.step(restart, self.lookup(restart, [[1, 7], [4]]))
        equal(reference, self.fields(next_result))
        self.save(next_result, expected=2)
        self.assertEqual(self.store.audit().revisions, 3)

    def test_changed_policy(self):
        start = self.begin(rate=.25)
        self.save(start)
        self.plan = sp.Optimizer(self.plan.table, sp.Policy(rate=.75), padding=0)
        self.reject(self.restore, (ValueError,))

    def invalid(self, modify):
        start = self.begin(sp.AdamW(.5, .5, amsgrad=True))
        item = self.step(start, self.lookup(start, [[1], [], []]))
        self.save(item)
        with self.store.read() as image:
            fields = image.arrays()
        modify(fields)
        with t.Bundle.from_arrays(self.leases[0], fields) as bundle:
            self.store.capture(bundle, expected=1, incremental=False)
        self.assertEqual(self.store.audit().revisions, 2)
        self.reject(self.restore, (ValueError,))

    def test_wrong_generation(self):
        def modify(fields):
            fields["control"][-8] = 2
        self.invalid(modify)

    def test_corrupt_moments(self):
        def modify(fields):
            fields["maximum"][1] = 0
        self.invalid(modify)

    def test_nonfinite(self):
        def modify(fields):
            fields["master"][-1, -1] = np.nan
        self.invalid(modify)

    def test_padding_history(self):
        def modify(fields):
            fields["visits"][0] = 1
            fields["last"][0] = 1
        self.invalid(modify)

    def test_dormant(self):
        def modify(fields):
            fields["first"][-1] = 1
        self.invalid(modify)

    def test_events(self):
        def modify(fields):
            fields["visits"][1] = 2
        self.invalid(modify)
