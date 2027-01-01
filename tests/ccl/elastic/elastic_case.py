# SPDX-License-Identifier: Apache-2.0
"""Distinct logical communicator lifetimes within a set of software board workers."""

from copy import copy

import aigpu_ccl as c
import aigpu_ccl.elastic as e
from managed_case import Case


class Elastic(Case):
    def team(self, members):
        sessions = [self.own(session) for session in c.Session.local(len(members), 319)]
        return [self.own(c.Group(session)) for session in sessions]

    def on(self, members, fn):
        futures = [self.pool.submit(fn, rank, physical) for rank, physical in enumerate(members)]
        results = []
        errors = []
        for future in futures:
            try:
                result = future.result(timeout=90)
                if hasattr(result, "close"):
                    self.stack.callback(result.close)
                results.append(result)
            except Exception as error:
                errors.append(error)
        if errors:
            raise errors[0]
        return results

    def distribute_at(self, plan, values, members, *, bits=False):
        result = [None] * self.size
        for rank, physical in enumerate(members):
            local = plan.local(rank)
            fields = local.extract(values, bits=bits)
            result[physical] = self.own(local.upload(self.leases[physical], fields, bits=bits))
        return result

    def check(self, plan, results, tag):
        bound = plan.ownership.limits.window
        traffic = [stage.report.traffic for item in results for stage in item.receipt.stages
                   if stage.totals is not None]
        payload = sum(report.sent_payload for report in traffic)
        self.assertEqual(payload, sum(report.received_payload for report in traffic))
        self.assertGreaterEqual(payload, plan.transferred)
        if self.groups[0].options.algorithm == "pairwise":
            self.assertEqual(payload, plan.transferred)
        for i, result in enumerate(results):
            self.assertIsInstance(result, e.Handoff)
            self.assertEqual(result.member, plan.bridge.member(i))
            self.assertEqual(result.work, plan.work(i))
            self.assertLessEqual(result.work.peak_send, bound)
            self.assertLessEqual(result.work.peak_receive, bound)
            self.receipt(result.receipt, i, tag)
            stages = result.receipt.stages
            self.assertEqual(sum(s.kind == "all_to_all" for s in stages), len(plan.windows))
            self.assertEqual(stages[-1].kind, "handoff")
            self.assertEqual(result.receipt.tensor_totals.combined_elements, 0)
            self.assertEqual(result.receipt.tensor_totals.payload_bytes, payload)
            self.assertEqual(result.output is None, result.member.leaving)
            with copy(result) as kept:
                self.assertEqual(kept.member, result.member)
                if kept.output is not None:
                    self.assertFalse(kept.output.closed)
            self.boards[i].audit()
