# SPDX-License-Identifier: Apache-2.0
"""Durable optimizer restart, including resharding into new native AF_UNIX processes."""

import json
from pathlib import Path

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.managed as m
import aigpu_ccl.replicated as rp
import aigpu_ccl.training as tr
import aigpu_drm.store as st
import aigpu_drm.tensor as t
from managed_case import equal, schema
from restart_worker import dataset, initial
from train_case import Train


def reference():
    x, target = dataset()
    model = initial()
    velocity = {k: np.zeros_like(v) for k, v in model.items()}
    for batch in range(0, len(x), 2):
        design = x[batch:batch + 2].reshape(-1, 4).astype("f8")
        truth = target[batch:batch + 2].reshape(-1, 2).astype("f8")
        error = design @ model["kernel"] + model["bias"] - truth
        gradient = {"bias": error.mean(axis=0), "kernel": design.T @ error / len(design)}
        for key in model:
            velocity[key] = (.5 * velocity[key] + gradient[key]).astype("f4")
            model[key] = (model[key] - .125 * velocity[key]).astype("f4")
    return model


class Restart(Train):
    def begin(self):
        self.rules = tr.Parameters(tr.AdamW(.5, .75, amsgrad=True), .125)
        self.options = dict(accumulation=2, ema=.5, scale=tr.Scale(4, 2, 16, 1))
        self.values = {"x": np.arange(20, dtype="f2").reshape(4, 5)}
        return self.open(self.values, self.rules, **self.options)

    def gradients(self, value):
        row = {"x": np.full((4, 5), value, dtype="f4")}
        return [row] * self.size

    def test_branch_and_remap(self):
        start = self.begin()
        pending = self.step(start, self.gradients(2), status="accumulated")
        before = self.save(pending, label="half")
        first = self.step(pending, self.gradients(6))
        self.save(first, expected=1, label="one", root=2)
        partial = self.step(first, self.gradients(1), status="accumulated")
        expected = self.step(partial, self.gradients(3))
        self.save(partial, expected=2, label="next")
        same = self.run_ranks(lambda i: self.restore(i, revision="half", generation=3))
        self.checked(same, "restored", 0)
        self.assertEqual(same[0].state.identity, pending[0].state.identity)
        self.assertEqual(same[0].restored.checksum, before.checksum)
        again = self.step(same, self.gradients(6))
        self.assertEqual(again[0].state.identity, first[0].state.identity)
        full_expected = self.inspect(expected)
        self.start(2)
        placement = m.Placement.partition(schema(self.values), self.size, {"x": -1})
        self.plan = tr.Optimizer(placement, self.rules, limits=rp.BucketLimits(bytes=20),
                                 **self.options)
        restored = self.run_ranks(lambda i: self.restore(i, root=1))
        self.checked(restored, "restored", 0)
        self.assertEqual(restored[0].clock, partial[0].clock)
        self.assertNotEqual(restored[0].state.identity, partial[0].state.identity)
        self.assertEqual(restored[0].restored.label, "next")
        actual = self.step(restored, self.gradients(3))
        equal(self.inspect(actual)["x"], full_expected["x"])
        equal(actual[1].weights.arrays(), expected[0].weights.arrays())
        self.assertEqual(actual[0].clock, expected[1].clock)
        self.save(actual, expected=3)
        self.assertEqual(self.store.audit().revisions, 4)

    def test_different_rules(self):
        begin = self.begin()
        self.save(begin)
        changed = tr.Parameters(self.rules.method, .375)
        self.plan = tr.Optimizer(self.plan.placement, changed, **self.options)
        errors = self.reject(self.restore, (ValueError,))
        self.assertIn("configuration", str(errors[0]))

    def test_rejected_save_has_no_tip(self):
        begin = self.begin()
        second = self.step(begin, self.gradients(1), status="accumulated")

        def mixed(i):
            state = (second if i else begin)[i].state
            options = {} if i else {"store": self.store, "scratch": self.leases[0]}
            return self.plan.save(self.groups[i], state, expected=0, **options)
        self.reject(mixed, (ValueError,))
        self.assertEqual(self.store.audit().revisions, 0)

    def test_failed_acknowledgement(self):
        begin = self.begin()
        rank = 1
        session = self.sessions[rank]

        class LostAck(st.Store):
            def capture(self, bundle, **options):
                publication = super().capture(bundle, **options)
                session.abort()
                return publication

        target = LostAck(self.runtime, self.path / "history")
        def attempt(i):
            options = {"store": target, "scratch": self.leases[i]} if i == rank else {}
            return self.plan.save(self.groups[i], begin[i].state, expected=0, root=rank, **options)
        errors = self.reject(attempt, (m.Published,))
        self.assertEqual(errors[rank].publication.latest.number, 1)
        self.start()
        restored = self.run_ranks(self.restore)
        self.assertEqual(restored[0].state.identity, begin[0].state.identity)

    def invalid(self, name, value):
        begin = self.begin()
        self.save(begin)
        with self.store.read() as image:
            fields = image.arrays()
        fields[name].flat[-1] = value
        with t.Bundle.from_arrays(self.leases[0], fields) as bundle:
            self.store.capture(bundle, expected=1, incremental=False)
        self.assertEqual(self.store.audit().revisions, 2)
        self.reject(self.restore, (ValueError,))

    def test_negative_second_moment(self):
        self.invalid("second_0000", -1)

    def test_bad_clock(self):
        self.invalid("control", 1)

    def test_unexpected_pending_gradient(self):
        self.invalid("pending_0000", .001)

    def test_nonfinite_master(self):
        self.invalid("master_0000", np.inf)

    def test_world_size_restart(self):
        script = Path(__file__).with_name("restart_worker.py")
        target = reference()
        for mode, size, epoch in (("begin", 3, 8), ("resume", 2, 9)):
            worker = c.Worker.python(script, (mode, self.path))
            with c.Job.launch([worker] * size, epoch) as job:
                report = job.wait(90000).check()
            identities = set()
            for rank in range(size):
                path = self.path / f"result-{mode}-{rank}.json"
                info = json.loads(path.read_text(encoding="ascii"))
                identities.add(info["identity"])
                self.assertEqual(info["pid"], report.workers[rank].pid)
                self.assertGreater(info["calls"], 10)
                expected_steps = 1 if mode == "begin" else 3
                self.assertEqual(info["clock"]["updates"], expected_steps)
                self.assertEqual(info["clock"]["pending"], int(mode == "begin"))
                with np.load(self.path / f"{mode}-{rank}.npz") as weights:
                    for key, actual in weights.items():
                        if mode == "resume":
                            np.testing.assert_allclose(actual, target[key], rtol=2e-6, atol=1e-7)
            self.assertEqual(len(identities), 1)
