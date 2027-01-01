# SPDX-License-Identifier: Apache-2.0

import json
from pathlib import Path

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.checkpoint as v
import aigpu_ccl.embedding as emb
import aigpu_ccl.managed as m
import aigpu_ccl.sparse as sp
import aigpu_ccl.training as tr
from managed_case import equal, schema
from sparse_owner import initial, step_rows
from vault_case import Local


class Optimizers(Local):
    def initialize(self, plan, fields):
        inputs = self.distribute(plan.layout.placement, fields)
        results = self.run_ranks(lambda i: plan.initialize(self.groups[i], inputs[i], self.leases[i]))
        return [item.state for item in results]

    def step(self, plan, states, value):
        def run(i):
            local = plan.gradient(i)
            values = {name: np.full(spec.shape, value, dtype="f4")
                      for name, spec in local.layouts.items()}
            with local.upload(self.leases[i], values) as gradient:
                return plan.step(self.groups[i], states[i], gradient, self.leases[i])
        return self.run_ranks(run)

    def test_accumulation_pending(self):
        self.start(3)
        fields = {"mix": np.arange(42 * 19, dtype="f4").reshape(42, 19) / 16,
                  "scale": np.array(4.5, dtype="f2")}
        options = dict(parameters=tr.Parameters(tr.AdamW(amsgrad=True), .125),
                       ema=.875, accumulation=2, scale=tr.Scale(2, 1, 8, 2))
        before = tr.Optimizer(m.Placement.partition(schema(fields), self.size), **options)
        states = self.initialize(before, fields)
        for value in (.5, 2, -.5):
            steps = self.step(before, states, value)
            states = [item.state for item in steps]
        self.assertEqual(states[0].clock.pending, 1)
        self.save(before, states, expected=0)
        expected = self.step(before, states, 1)
        same = self.restore(before)
        for item, original in zip(same, states):
            self.assertEqual(item.identity, original.identity)
            self.assertEqual(item.clock, original.clock)
        self.start(2)
        target = m.Placement.partition(schema(fields), 2, {"mix": 1}, root=1)
        after = tr.Optimizer(target, **options)
        loaded = self.restore(after)
        self.assertNotEqual(loaded[0].identity, states[0].identity)
        evaluation = self.run_ranks(lambda i: after.evaluate(self.groups[i], loaded[i], self.leases[i]))
        for item in evaluation:
            equal(item.weights.arrays(), steps[0].weights.arrays())
        actual = self.step(after, loaded, 1)
        for item in actual:
            equal(item.weights.arrays(), expected[0].weights.arrays())
            self.assertEqual(item.clock, expected[0].clock)
            self.assertEqual(item.clock.updates, 2)
            self.assertEqual(item.clock.scale, 4)
        self.save(after, [item.state for item in actual], expected=1)
        self.start(3)
        self.run_ranks(lambda i: self.vault.rewrite(
            self.groups[i], before, revision=2, expected=2, encoding=v.Encoding(4096, 0)))
        self.assertTrue(self.vault.compare(2, 3).equal)
        self.assertFalse(self.vault.compare(1, 2).equal)
        self.assertEqual(self.vault.inspect(3).identity, expected[0].state.identity)
        final = self.restore(before, revision=3)
        for candidate, reference in zip(final, expected):
            self.assertEqual(candidate.identity, reference.state.identity)
            for key, slots in candidate.inspect().items():
                equal(slots, reference.state.inspect()[key])

    def test_different_history(self):
        self.start(3)
        values = {"data": np.arange(21, dtype="f4").reshape(7, 3)}
        plan = tr.Optimizer(m.Placement.partition(schema(values), self.size))
        states = self.initialize(plan, values)
        updates = self.step(plan, states, 1)
        mixed = [states[0], updates[1].state, states[2]]
        errors = self.reject(lambda i: self.vault.save(self.groups[i], plan, mixed[i], expected=0),
                             (ValueError,))
        self.assertTrue(any("identity" in str(error) for error in errors))
        self.assertEqual(self.vault.catalog().latest, 0)
        self.assertEqual(len(self.vault.collect(remove=True)), self.size)
        for state in mixed:
            self.assertTrue(state.inspect())

    def test_empty_owner_and_model_recovery(self):
        self.start()
        table = emb.Table.split((0, 15, 8), 4)
        method = sp.Policy(sp.AdamW(amsgrad=True), .125)
        sparse = sp.Optimizer(table, method)
        values = {table.name: np.arange(23 * 4, dtype="f4").reshape(23, 4)}
        states = self.initialize(sparse, values)
        self.save(sparse, states)
        self.assertEqual(self.vault.inspect().identity, states[0].identity)
        restored = self.restore(sparse)
        self.assertFalse(restored[0].inspect())
        for i, item in enumerate(restored):
            equal(item.inspect(), states[i].inspect())
            with item.model() as model:
                equal(model.arrays(), table.local(i).extract(values))
        self.start(4)
        changed = sp.Optimizer(emb.Table.split((13, 0, 0, 10), 4), method)
        self.run_ranks(lambda i: self.vault.rewrite(self.groups[i], changed, expected=1))
        self.assertEqual(list(self.vault.catalog().lookup().parts()), [0, 3])
        self.assertTrue(self.vault.compare(1).equal)
        loaded = self.restore(changed)
        self.assertFalse(loaded[1].inspect())
        self.assertFalse(loaded[2].inspect())
        self.assertEqual(loaded[3].identity, self.vault.inspect().identity)

    def test_wrong_program(self):
        self.start()
        table = emb.Table.balanced(9, 2, self.size)
        target = sp.Optimizer(table, padding=3)
        values = {table.name: np.ones((9, 2), dtype="f4")}
        states = self.initialize(target, values)
        self.save(target, states)
        for plan in [sp.Optimizer(table), tr.Optimizer(table.placement), target.layout.storage]:
            self.reconnect()
            self.reject(lambda i: self.vault.restore(
                self.groups[i], plan, self.leases[i]), (ValueError,))
        self.reconnect()
        self.reject(lambda i: self.vault.save(self.groups[i], target, states[i], expected=1,
                                              versions={}), (ValueError,))
        self.assertEqual(self.vault.audit().catalog.latest, 1)

    def test_live_process_restart(self):
        script = Path(__file__).with_name("sparse_owner.py")
        reference = initial().astype("f4")
        visits = np.zeros(200, dtype="u8")
        last = np.zeros_like(visits)
        for epoch, count in enumerate((2, 4, 3), start=1):
            worker = c.Worker.python(script, (self.vault.path, str(epoch)))
            with c.Job.launch([worker] * count, epoch + 42, socket_bytes=4096) as job:
                result = job.wait(90000).check()
            manifest = self.vault.inspect(f"epoch-{epoch}")
            self.assertEqual(manifest.schema.size, count)
            touched = step_rows(epoch)[1:]
            np.add.at(reference, touched, -epoch * .125)
            visits[np.unique(touched)] += 1
            last[touched] = epoch
            covered = np.zeros(len(visits))
            verified = []
            for rank in range(count):
                report = json.loads((self.path / f"report-{rank}.json").read_text())
                self.assertEqual(report["pid"], result.workers[rank].pid)
                self.assertGreater(report["calls"], 16)
                self.assertEqual(report["identity"], manifest.identity.hex())
                self.assertEqual(report["updates"], epoch)
                self.assertEqual(report["payload"], 0)
                verified.extend(report["files"])
                lo, hi = report["range"]
                covered[lo:hi] += 1
                with np.load(self.path / f"fields-{rank}.npz") as fields:
                    np.testing.assert_array_equal(fields["master"], reference[lo:hi])
                    np.testing.assert_array_equal(fields["visits"], visits[lo:hi])
                    np.testing.assert_array_equal(fields["last"], last[lo:hi])
            np.testing.assert_array_equal(covered, 1)
            self.assertEqual(sorted(verified), list(range(count)))
        self.assertEqual(self.vault.audit().files, 9)
