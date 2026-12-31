# SPDX-License-Identifier: Apache-2.0

from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import replace
from threading import Barrier
import unittest

from aigpu_serve import (Closed, Conflict, InvalidModel, InvalidRequest, ModelConfig,
                         NotFound, ResourceLimit)
from aigpu_serve.adapters import (AdapterBank, AdapterLimits, Publication, Reference,
                                  Selection)
from aigpu_serve.adapters.catalog import base_namespace

from adapter_fixture import make_adapter
from model_fixture import base


class Catalog(unittest.TestCase):
    def setUp(self):
        self.config = ModelConfig.from_dict(base())
        self.left = make_adapter(self.config, seed=1)
        self.right = make_adapter(self.config, seed=2)
        self.bank = AdapterBank(self.config)
        self.addCleanup(self.bank.close)

    def test_compare_and_swap(self):
        initial, second = self.bank.commit([Publication("left", self.left),
                                            Publication("right", self.right)])
        self.assertEqual(self.bank.list(), (initial, second))
        self.assertEqual(initial.nbytes, self.left.nbytes)
        stale = self.bank.resolve(Selection.one("left"))
        previous = self.bank.snapshot()
        with self.assertRaises(Conflict):
            self.bank.commit([Publication("left", self.right, initial.version),
                              Publication("right", self.left, initial.version)])
        self.assertEqual(previous, self.bank.snapshot())
        self.assertEqual(self.bank.get("left"), initial)
        self.assertEqual(self.bank.get("right"), second)
        current = self.bank.publish("left", self.right, expected=initial.version)
        self.assertEqual(current.version, second.version + 1)
        with self.assertRaises(Conflict):
            self.bank.acquire([stale])
        with self.assertRaises(Conflict):
            self.bank.publish("left", self.left)
        with self.assertRaises(Conflict):
            self.bank.remove("left", expected=initial.version)
        self.bank.remove("left", expected=current.version)
        with self.assertRaises(NotFound):
            self.bank.get("left")
        self.assertEqual(self.bank.snapshot().resident_bytes, self.right.nbytes)
        self.bank.audit()

    def test_lease_retirement(self):
        original = self.bank.publish("a", self.left)
        b = self.bank.publish("b", self.right)
        both = Selection((original.reference(coefficient=-2), b.reference()))
        first, second = self.bank.acquire([both, both])
        self.assertEqual(first.revisions, (original, b))
        self.assertIs(first.blend, second.blend)
        self.assertEqual(self.bank.snapshot().references, 4)
        now = self.bank.publish("a", self.right, expected=original.version)
        self.bank.remove("b", expected=b.version)
        self.assertEqual(first.blend.terms, ((self.left, -2), (self.right, 1)))
        self.assertEqual(self.bank.list(), (now,))
        self.assertEqual(self.bank.snapshot().retired, 2)
        self.bank.release(first)
        self.assertEqual(self.bank.snapshot().references, 2)
        self.bank.close()
        self.bank.close()
        self.bank.audit()
        self.assertEqual(self.bank.snapshot().retired_bytes, self.left.nbytes + self.right.nbytes)
        with self.assertRaises(Closed):
            self.bank.acquire([both])
        with self.assertRaises(Closed):
            self.bank.publish("a", self.left)
        self.bank.release(second)
        self.assertEqual(self.bank.snapshot().resident_bytes, 0)
        with self.assertRaises(Conflict):
            self.bank.release(second)
        self.bank.audit()

    def test_capacity_includes_retired(self):
        for params in ({"slots": 1}, {"byte_limit": self.left.nbytes + self.right.nbytes - 1}):
            with AdapterBank(self.config, **params) as bank:
                old = bank.publish("a", self.left)
                lease, = bank.acquire([Selection.one("a")])
                previous = bank.snapshot()
                with self.assertRaises(ResourceLimit):
                    bank.publish("a", self.right, expected=old.version)
                self.assertEqual(bank.snapshot(), previous)
                with self.assertRaises(Conflict):
                    self.bank.release(lease)
                bank.release(lease)
                result, _ = bank.commit([Publication("b", self.right),
                                         Publication("a", None, old.version)])
                self.assertEqual(bank.list(), (result,))
                bank.audit()

    def test_group_limit_and_failure_atomicity(self):
        with AdapterBank(self.config, max_bindings=2, limits=AdapterLimits(max_mix=1)) as bank:
            bank.publish("a", self.left)
            a = Selection.one("a")
            b = Selection.one("b")
            with self.assertRaises(NotFound):
                bank.acquire([a, b])
            self.assertEqual(bank.snapshot().references, 0)
            bank.publish("b", self.right)
            with self.assertRaises(ResourceLimit):
                bank.resolve(Selection(a.terms + b.terms))
            with self.assertRaises(ResourceLimit):
                bank.acquire([a, b, a])
            lease, = bank.acquire([a])
            with self.assertRaises(ResourceLimit):
                bank.acquire([a, b])
            bank.release(lease)
            bank.audit()

    def test_isolation(self):
        original = self.bank.publish("a", self.left)
        self.bank.publish("b", self.left)
        refs = (Selection.one("a"), Selection.one("b"), Selection.one("a", coefficient=-1),
                Selection((Reference("a"), Reference("b"))),
                Selection((Reference("b"), Reference("a"))))
        leases = self.bank.acquire(refs)
        scopes = {lease.namespace("x") for lease in leases}
        self.assertEqual(len(scopes), len(refs))
        self.assertNotIn(base_namespace(leases[0].namespace("x")), scopes)
        self.assertNotIn(leases[0].namespace("X"), scopes)
        self.bank.publish("a", self.left, expected=original.version)
        new, = self.bank.acquire(refs[:1])
        self.assertNotIn(new.namespace("x"), scopes)
        for item in (*leases, new):
            self.bank.release(item)

    def test_malformed(self):
        for value in ("", "x" * 129, True, "new\nline"):
            with self.assertRaises(InvalidRequest):
                Reference(value)
        for value in (0, False, float("inf"), 1e8):
            with self.assertRaises(InvalidRequest):
                Reference("a", value)
        for terms in ((), (1,), (Reference("x"), Reference("x"))):
            with self.assertRaises(InvalidRequest):
                Selection(terms)
        with self.assertRaises(InvalidRequest):
            Publication("x", None)
        with self.assertRaises(InvalidRequest):
            self.bank.commit([])
        with self.assertRaises(Conflict):
            self.bank.commit([Publication("x", self.left)] * 2)
        for func in (copy.copy, copy.deepcopy):
            with self.assertRaises(TypeError):
                func(self.bank)

    def test_correct_base(self):
        with AdapterBank(self.config, base_model="a") as bank:
            with self.assertRaises(InvalidModel):
                bank.publish("left", self.left)
            with self.assertRaises(InvalidModel):
                bank.publish("left", make_adapter(replace(self.config, context=64), base_model="a"))
            bank.publish("left", make_adapter(self.config, base_model="a"))
            bank.audit()

    def test_racing_publication(self):
        old = self.bank.publish("tenant", self.left)
        workers = 8
        start = Barrier(workers, timeout=10)

        def replace_one(i):
            start.wait()
            try:
                data = self.right if i % 2 else self.left
                return self.bank.publish("tenant", data, expected=old.version)
            except Conflict:
                return None

        with ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(replace_one, range(workers)))
        self.assertEqual([r for r in results if r], list(self.bank.list()))
        self.assertEqual(self.bank.snapshot().sequence, 2)
        self.bank.audit()

    def test_reader_cannot_see_half_an_update(self):
        self.bank.commit([Publication("left", self.left), Publication("right", self.right)])
        selected = Selection((Reference("left"), Reference("right")))
        start = Barrier(3, timeout=10)

        def reader():
            start.wait()
            for _ in range(100):
                binding, = self.bank.acquire([selected])
                left, right = binding.revisions
                self.assertEqual(left.version + 1, right.version)
                self.assertNotEqual(left.fingerprint, right.fingerprint)
                self.bank.release(binding)

        with ThreadPoolExecutor(2) as pool:
            readers = [pool.submit(reader) for _ in range(2)]
            start.wait()
            for i in range(100):
                a, b = (self.left, self.right) if i % 2 else (self.right, self.left)
                x, y = self.bank.list()
                self.bank.commit([Publication("left", a, x.version), Publication("right", b, y.version)])
            for worker in readers:
                worker.result()
        self.bank.audit()
        self.assertEqual(self.bank.snapshot().retired, 0)
        self.assertEqual(self.bank.snapshot().leased, 0)


if __name__ == "__main__":
    unittest.main()
