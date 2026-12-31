# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace

import numpy as np

from aigpu_ccl import checkpoint, embedding as e, ranker as r, sparse as s
from managed_case import equal
from ranker_case import ALL, DATA, Ranks, SCHEME


class Recovery(Ranks):
    def setUp(self):
        super().setUp()
        self.vault = checkpoint.Vault.create(self.path / "vault")
        self.start(2)

    def save(self, plan, states, expected):
        saved = self.run_ranks(
            lambda i: plan.save(self.groups[i], states[i], self.vault, expected=expected,
                                encoding=checkpoint.Encoding(4096), leader=self.size - 1))
        entry = saved[0].entry
        for rank, record in enumerate(saved):
            self.receipt(record.receipt, rank, 0)
            self.assertEqual(record.entry, entry)
        self.assertEqual(entry.ranks, self.size)
        self.assertEqual(entry.label, plan.label(states[0].updates))
        self.assertEqual(entry.kind, "sparse")
        self.assertEqual(entry.number, expected + 1)
        self.assertEqual(self.vault.catalog().lookup(entry.label), entry)
        return entry

    def restore(self, plan, updates, entry):
        records = self.run_ranks(lambda i: plan.restore(
            self.groups[i], self.leases[i], self.vault, updates=updates, leader=1))
        self.assertEqual(sum(item.cost.logical for item in records), entry.logical)
        for rank, record in enumerate(records):
            self.receipt(record.receipt, rank, 0)
            self.assertEqual(record.entry, entry)
            self.assertEqual(record.output.updates, updates)
            self.assertEqual(record.output.identity, records[0].output.identity)
        return [item.output for item in records]

    def test_resumed_global_batch(self):
        original = self.trainer()
        first = self.initial(original)
        warm = [part.state for part in self.step(original, first)]
        entry = self.save(original, warm, 0)
        validation = self.run_ranks(
            lambda i: original.evaluate(self.groups[i], warm[i], cutoffs=(1, 2, 4), keep=True))
        before = self.fields(warm)
        expected = self.step(original, warm)
        expected_fields = self.fields([part.state for part in expected])
        next_ids = np.concatenate([item.negatives.ids for item in expected])
        self.start(4)
        reassigned = self.trainer(table=e.Table.split((3, 0, 2, 1), 4).permute((2, 0, 1, 3)))
        self.assertEqual(original.identity, reassigned.identity)
        resumed = self.restore(reassigned, 1, entry)
        self.assertNotEqual(resumed[0].identity, warm[0].identity)
        equal(before, self.fields(resumed))
        check = self.run_ranks(lambda i: reassigned.evaluate(
            self.groups[i], resumed[i], cutoffs=(1, 2, 4), keep=True, capacity=2))
        self.assertEqual(check[0].report, validation[0].report)
        for key in ("ids", "scores"):
            old = np.concatenate([getattr(part.matches, key) for part in validation])
            changed = np.concatenate([getattr(part.matches, key) for part in check])
            np.testing.assert_equal(changed, old)
        actual = self.step(reassigned, resumed)
        self.assertEqual(actual[0].counts, expected[0].counts)
        self.assertAlmostEqual(actual[0].mean, expected[0].mean, places=14)
        np.testing.assert_equal(np.concatenate([item.negatives.ids for item in actual]), next_ids)
        fields = self.fields([part.state for part in actual])
        for key, values in expected_fields.items():
            np.testing.assert_allclose(fields[key], values, rtol=1e-6, atol=1e-8)
        current = [part.state for part in actual]
        final = self.save(reassigned, current, 1)
        self.start(3)
        restored = self.restore(self.trainer(), 2, final)
        equal(fields, self.fields(restored))
        continued = self.step(self.trainer(), restored)
        self.assertEqual(continued[0].window.epoch, 1)
        self.assertEqual(continued[0].state.updates, 3)

    def test_identity_guards(self):
        original = self.trainer()
        alternatives = (
            self.trainer(replace(SCHEME, context=replace(SCHEME.context, width=2))),
            self.trainer(replace(SCHEME, context=replace(SCHEME.context, decay=.75))),
            self.trainer(replace(SCHEME, margin=0)),
            self.trainer(replace(SCHEME, batch_size=6)),
            self.trainer(replace(SCHEME, temperature=2)),
            self.trainer(replace(SCHEME, seed=None)),
            self.trainer(replace(SCHEME, negatives=1)),
            self.trainer(corpus=r.Sessions.from_sequences(DATA, 6, minimum=2)),
            self.trainer(policy=s.Policy(s.Lion())),
            self.trainer(padding=None),
            self.trainer(table=e.Table.balanced(6, 5, 2)),
            self.trainer(table=e.Table.balanced(6, 4, 2, dtype="float16")),
        )
        labels = {t.label(i) for t in (original, *alternatives) for i in range(2)}
        self.assertEqual(len(labels), 2 * (len(alternatives) + 1))
        self.assertTrue(all(len(label) <= 63 for label in labels))
        before = self.initial(original)
        self.save(original, before, 0)
        self.reject(lambda i: alternatives[0].restore(
            self.groups[i], self.leases[i], self.vault, updates=0), (KeyError,))

    def test_wrong_label(self):
        # A trusted user can manually assign labels through the
        # lower-level repository API. The state clock still wins.
        plan = self.trainer()
        states = self.initial(plan)
        self.run_ranks(lambda i: self.vault.save(
            self.groups[i], plan.optimizer, states[i], expected=0, label=plan.label(17)))
        self.reject(lambda i: plan.restore(self.groups[i], self.leases[i], self.vault, updates=17),
                    (ValueError,))

    def test_overlap(self):
        plan = self.trainer()
        first = self.initial(plan)
        saved = self.save(plan, first, 0)
        self.reject(lambda i: plan.save(self.groups[i], first[i], self.vault, expected=1),
                    (checkpoint.Conflict,))
        self.assertEqual(self.vault.catalog().lookup(), saved)
        self.assertFalse(self.vault.collect())

    def test_different_members(self):
        plan = self.trainer()
        states = self.initial(plan)
        self.save(plan, states, 0)
        self.start(3)
        changed = self.trainer(corpus=r.Sessions.from_sequences(DATA[::-1], ALL.rows))
        same = self.trainer()
        self.reject(lambda i: (changed if i else same).restore(
            self.groups[i], self.leases[i], self.vault, updates=0), (ValueError,))

    def test_restored_generation_guard(self):
        plan = self.trainer()
        self.save(plan, self.initial(plan), 0)
        self.reject(lambda i: plan.restore(
            self.groups[i], self.leases[i], self.vault, updates=0, generation=0),
            (checkpoint.Conflict,))
