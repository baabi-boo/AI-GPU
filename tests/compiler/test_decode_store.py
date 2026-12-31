# SPDX-License-Identifier: Apache-2.0
"""Ownership, prefix publication, version races and stale KV rejection."""

from concurrent.futures import ThreadPoolExecutor
from copy import copy, deepcopy
from dataclasses import replace
from threading import Barrier
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import InvalidIR, Tensor, TensorType, decode as d, kv
from test_decode_simx import POLICY, chain, draw


class History(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schedule = chain()
        cls.responses = cls.schedule.verify().steps
        cls.first = cls.responses[0].after
        cls.model = cls.schedule.turns[0].model
        cls.new = cls.schedule.turns[-1].model
        cls.plan = cls.schedule.plan

    def test_explicit_inheritance(self):
        # Within a single turn, a child can inherit a parent's old
        # history even when the parent starts a new sequence at once.
        clone = d.Request("kid", "red", None, "fork", parent="alice", position=1)
        reset = d.Request("alice", "blue", None, "reset", position=200)
        turn = d.Turn(self.model, [reset, clone], retire=("bob",))
        reply = d.check(d.Step(self.first, turn))
        history = reply.after
        self.assertEqual(history.cache.position, (200, 1, 0))
        self.assertEqual(history.cache.origin, (200, 0, 0))
        self.assertEqual(history.cache.valid, (0, 1, 0))
        self.assertEqual(reply.contexts(), {})
        for name in ("past_key", "past_value"):
            self.assertEqual(history.view("alice", name).shape, (2, 0, 2))
            np.testing.assert_array_equal(history.view("kid", name), self.first.view("alice", name))
        self.assertEqual(history.incompatible(self.new), ("kid",))
        self.assertEqual(d.audit(reply).for_key("kid")[0].action, "fork")
        with self.assertRaises(d.Conflict):
            history.index("bob")
        with self.assertRaises(InvalidIR):
            history.retain(["kid", "kid"])
        with self.assertRaises(d.Conflict):
            history.retain(["bob"])

    def test_loading_replacement_cannot_relabel_history(self):
        old_epoch = self.first.digest
        same_weights = self.model.replace({"blue": self.model.banks["red"]})
        for model, label, error in ((self.model, "base", "adapter changed"),
                                     (self.new, "red", "payload changed"),
                                     (same_weights, "blue", "adapter changed")):
            for action in ("fork", "continue"):
                inherited = (d.Request("child", label, None, "fork", parent="alice")
                             if action == "fork" else d.Request("alice", label, None))
                turn = d.Turn(model, [inherited], retire=("alice", "bob") if action == "fork" else ("bob",))
                with patch.object(kv.State, "remap", side_effect=AssertionError("copied stale history")):
                    with self.assertRaisesRegex(d.Conflict, error):
                        d.Step(self.first, turn)
                    with self.assertRaisesRegex(d.Conflict, error):
                        d.Schedule(self.first, (turn,))
        self.assertEqual(self.first.digest, old_epoch)
        self.assertEqual(self.first.incompatible(same_weights), ("bob",))
        self.assertEqual(self.first.incompatible(self.new), ("alice",))
        self.assertEqual(self.responses[3].after.incompatible(self.model), ("alice",))
        self.assertEqual(self.responses[3].after.incompatible(self.new), ())

    def test_duplicate_or_unknown_sequence(self):
        bob = d.Request("bob", "blue", None)
        for rows, retired in (([bob, bob], []), ([bob], ["bob"]), ([bob], ["alice", "alice"])):
            with self.assertRaises(d.Conflict):
                d.Turn(self.model, rows, retire=retired)
        for request, retired, message in (
            (bob, (), "explicitly retire"),
            (bob, ("alice", "eve"), "inactive"),
            (replace(bob, position=20), ("alice",), "next token"),
            (replace(bob, action="start"), ("alice",), "existing sequence"),
            (replace(bob, key="eve"), ("alice", "bob"), "no sequence"),
            (d.Request("eve", "red", None, "fork", parent="dan"), ("alice", "bob"), "missing parent"),
        ):
            with self.assertRaisesRegex(d.Conflict, message):
                d.Step(self.first, d.Turn(self.model, [request], retire=retired))
        with self.assertRaisesRegex(d.Conflict, "unknown decoder adapter"):
            d.Turn(self.model, [replace(bob, adapter="unknown")])
        with self.assertRaises(InvalidIR):
            d.Snapshot()

    def test_shapes_and_nonfinites(self):
        a = d.Request("alice", "red", None)
        for opts in (dict(action=""), dict(action="fork"), dict(parent="dan"), dict(accept=1),
                     dict(action="fork", parent="alice"), dict(key="__metadata__"), dict(position=False),
                     dict(accept=False), dict(tokens=draw(10, (4,))), dict(tokens="payload")):
            with self.assertRaises(InvalidIR):
                replace(a, **opts)
        for tensor in (draw(1, (3, 4)), draw(2, (1, 3)), draw(3, (1, 4), dtype="fp32"),
                       Tensor.splat(TensorType((2, 4), "fp16", "column"), 1.)):
            with self.assertRaises(InvalidIR):
                d.Turn(self.model, [replace(a, tokens=tensor)])
        bad = Tensor.from_array(np.array([[1., 2., np.nan, 0.]]), dtype="fp16")
        req = replace(a, tokens=bad)
        with self.assertRaisesRegex(InvalidIR, "finite"):
            d.Step(self.first, d.Turn(self.model, [req], retire=["bob"]))
        with self.assertRaises(InvalidIR):
            d.Turn(self.model, [])
        with self.assertRaises(InvalidIR):
            d.Turn(self.model, [a, a, a, a])

    def test_end_position_is_bounded_including_rejected_rows(self):
        req = d.Request("a", "blue", draw(1, (1, 4)), "start", position=kv.MAX_POSITION-1)
        out = d.check(d.Step(self.plan.empty(), d.Turn(self.model, [req])), policy=POLICY)
        self.assertEqual(out.after.lane("a").position, kv.MAX_POSITION)
        again = d.Request("a", "blue", req.tokens, accept=0)
        with self.assertRaises(InvalidIR):
            d.Step(out.after, d.Turn(self.model, [again]))
        with self.assertRaises(InvalidIR):
            d.Prompt(out.after, self.model, [again])

    def test_reorder_rewind_and_eviction(self):
        old = self.responses[1].after
        compact = old.retain(["alice", "bob"])
        restored = compact.rewind({"alice": 2, "bob": 1})
        self.assertEqual(restored, self.first)
        self.assertEqual(old.retain(["bob", "carol", "alice"]), old)
        with self.assertRaisesRegex(InvalidIR, "evicted"):
            self.responses[-1].after.rewind({"bob": 1})
        for invalid in ({}, {"eve": 0}, {"alice": 4}, {"alice": -1}):
            with self.assertRaises(InvalidIR):
                old.rewind(invalid)

    def test_one_winner_per_publication(self):
        store = d.Store(self.plan, self.model)
        start = store.read()
        pending = store.prepare(start, self.schedule.turns[0].requests)
        result = d.check(pending.step, policy=POLICY)
        ready = Barrier(6)

        def commit(_):
            ready.wait(timeout=20)
            try:
                return store.commit(pending, result)
            except d.Stale:
                return None

        with ThreadPoolExecutor(max_workers=6) as pool:
            winners = list(filter(None, pool.map(commit, range(6))))
        self.assertEqual(winners, [store.read()])
        self.assertEqual(winners[0].state, self.first)
        self.assertEqual(winners[0].epoch, 1)
        with self.assertRaises(d.Stale):
            store.prepare(start, self.schedule.turns[0].requests)
        for factory in (copy, deepcopy):
            with self.assertRaises(TypeError):
                factory(store)

    def test_revert_payload_invalidates_inflight_step(self):
        store = d.Store(self.plan, self.model, state=self.first)
        start = store.read()
        old = store.prepare(start, self.schedule.turns[1].requests)
        first = store.replace(start, {"red": self.new.banks["red"]})
        self.assertEqual(first.needs_reset, ("alice",))
        with self.assertRaises(d.Conflict):
            store.prepare(first, self.schedule.turns[1].requests)
        response = d.check(old.step, policy=POLICY)
        reset = store.replace(first, {"red": self.model.banks["red"]})
        self.assertEqual(reset.needs_reset, ())
        self.assertEqual(reset.model.digest, start.model.digest)
        with self.assertRaises(d.Stale):
            store.commit(old, response)
        with self.assertRaises(d.Stale):
            store.replace(first, {"red": self.new.banks["red"]})
        fresh = store.prepare(reset, self.schedule.turns[1].requests)
        with self.assertRaises(InvalidIR):
            store.commit(fresh, response)
        with self.assertRaises(InvalidIR):
            d.Pending(reset, old.step)
        self.assertEqual(store.read().describe()["epoch"], 2)
        committed = store.commit(fresh, d.check(fresh.step, policy=POLICY))
        self.assertEqual(committed.state, response.after)
        projected = store.retain(committed, ["alice", "bob"])
        self.assertEqual(store.rewind(projected, {"alice": 2, "bob": 1}).state, self.first)
        with self.assertRaises(d.Stale):
            store.retain(committed, ["bob"])

    def test_publish_only_durable_part(self):
        store = d.Store(self.plan, self.model)
        head = store.read()
        payload = d.Request("a", "red", draw(3, (8, 4)), action="start", accept=0)
        pending = store.prepare_prompt(head, [payload], policy=POLICY)
        reply = pending.step.verify()
        self.assertEqual(reply.results.final.lane("a").position, 8)
        self.assertEqual(reply.accepted(), {})
        with self.assertRaises(InvalidIR):
            store.commit(pending, reply.results.steps[-1])
        self.assertIs(store.read(), head)
        after = store.commit(pending, reply)
        self.assertEqual(after.state.lane("a").position, 0)
        self.assertEqual(after.state.view("a", "past_key").size, 0)

    def test_failed_replacement_does_not_publish(self):
        store = d.Store(self.plan, self.model)
        head = store.read()
        with self.assertRaises(InvalidIR):
            store.replace(head, {"base": self.model.banks["red"]})
        with self.assertRaises(InvalidIR):
            store.replace(head, {})
        self.assertIs(store.read(), head)
        foreign = d.Store(self.plan, self.model)
        with self.assertRaises(d.Stale):
            foreign.prepare(head, self.schedule.turns[0].requests)
        with self.assertRaises(InvalidIR):
            d.Store(replace(self.plan, packing=d.Packing()), self.model, state=self.first)

    def test_atomic_replacement_and_first_prompt(self):
        old = self.responses[1].after
        store = d.Store(self.plan, self.model, state=old)
        pub = store.read()
        changes = {"red": self.new.banks["red"]}
        blocked = [d.Request("alice", "red", None), d.Request("bob", "blue", None)]
        with self.assertRaises(d.Conflict):
            store.prepare_switch(pub, changes, blocked, retire=("carol",))
        req = self.schedule.turns[2].requests
        switch = store.prepare_switch(pub, changes, req, policy=POLICY)
        self.assertIs(store.read(), pub)
        self.assertEqual(switch.affected, ("carol", "alice"))
        self.assertEqual(switch.changed_slots, ("red",))
        self.assertEqual(switch.describe()["reset"], ["alice", "carol"])
        alternate = store.prepare_switch(pub, changes, [req[0], req[2]], retire=["carol"], policy=POLICY)
        self.assertEqual(alternate.describe()["retired"], ["carol"])
        result = switch.step.verify()
        with self.assertRaises(InvalidIR):
            store.commit(alternate, result)
        self.assertIs(store.read(), pub)
        advanced = store.commit(switch, result)
        self.assertEqual(advanced.model, self.new)
        self.assertEqual(advanced.epoch, 1)
        self.assertEqual(advanced.needs_reset, ())
        self.assertEqual(advanced.state, self.responses[2].after)
        with self.assertRaises(d.Stale):
            store.commit(alternate, alternate.step.verify())
        self.assertIs(store.read(), advanced)

    def test_switch_requires_distinct_replacement_on_current_plan(self):
        store = d.Store(self.plan, self.model, state=self.first)
        pub = store.read()
        pending = store.prepare_prompt(pub, self.schedule.turns[1].requests, policy=POLICY)
        with self.assertRaises(InvalidIR):
            d.Switch(pub, pending.step)
        with self.assertRaises(InvalidIR):
            d.Switch(pub, self.responses[0].step)
