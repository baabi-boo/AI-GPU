# SPDX-License-Identifier: Apache-2.0
"""Reject malformed queries, incompatible manifests, stale identities and invalid rankings."""

import numpy as np

import aigpu_ccl.managed as m
import aigpu_ccl.retrieval as r
from aigpu_ccl.retrieval.exchange import PAIR
from aigpu_ccl.retrieval.ranking import _merge_owner
from retrieval_case import Retrieval


class Protocol(Retrieval):
    def bad(self, *, replace=None, index=None, **kwargs):
        self.begin()
        def worker(i):
            plan, q = self.index, np.ones((1, 3), "f4")
            if i == 1:
                plan = index(self.table) if index else self.index
                q = q if replace is None else replace
            return plan.search(self.groups[i], self.shards[i], q, **(kwargs if i == 1 else {}))
        self.reject(worker, (TypeError, ValueError))

    def test_bad_offsets(self):
        self.bad(exclude=(np.array([0, 0]), np.array([1])))

    def test_negative_exclusion(self):
        self.bad(exclude=(np.array([0, 1]), np.array([-2])))

    def test_product_limit(self):
        self.begin()
        def request(i):
            return self.index.search(self.groups[i], self.shards[i], np.ones((2, 3), "f4"),
                                     limits=r.Limits(products=50))
        self.reject(request, (ValueError,))

    def test_budget(self):
        self.bad(budget=m.Budget(arrays=80))

    def test_metrics(self):
        self.bad(index=lambda t: r.Index(t, 3, "l2", padding=0))

    def test_query_agreement(self):
        self.bad(limits=r.Limits(queries=2))

    def test_nonfinite(self):
        self.bad(replace=np.array([[1, 0, -np.inf]], "f4"))

    def test_wrong_width(self):
        self.bad(replace=np.ones((1, 4), dtype="f4"))

    def test_wrong_dtype(self):
        self.bad(replace=np.ones((1, 3), dtype="f2"))

    def test_changed_context(self):
        self.bad(context=b"new")

    def test_training_metric(self):
        self.begin()
        history = self.state()
        cosine = r.Index(self.table, 2, "cosine", padding=0)
        self.reject(lambda i: cosine.train(self.groups[i], history[i].state,
                                           np.ones((1, 3), "f4"), np.array([1])), (ValueError,))

    def test_target_padding(self):
        self.begin()
        history = self.state()
        self.reject(lambda i: self.index.train(self.groups[i], history[i].state,
                                               np.ones((1, 3), "f4"), np.array([i])),
                    (ValueError,))

    def test_temperature_disagreement(self):
        self.begin()
        history = self.state()
        self.reject(lambda i: self.index.train(self.groups[i], history[i].state,
                                               np.ones((1, 3), "f4"), np.array([1]),
                                               temperature=1 + i), (ValueError,))

    def test_reject_candidate(self):
        self.begin()
        for records in ([(2, 2.), (1, 1.)], [(2, 1.), (4, 2.)], [(2, 2.), (2, 1.)],
                        [(2, np.inf), (4, 1.)], [(2, 1.), (-1, -np.inf)],
                        [(2, 1.), (3, 1.)], [(5, 1.), (4, 1.)]):
            with self.assertRaises(ValueError):
                _merge_owner(self.index, [], np.asarray(records, dtype=PAIR), 2, 6,
                             np.array([3], "u4"))
