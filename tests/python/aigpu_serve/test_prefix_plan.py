# SPDX-License-Identifier: Apache-2.0
"""Independent ram-aware subset enumeration and live decoder replay."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

from aigpu_serve import InvalidRequest, Request, ResourceLimit, Sampling
from aigpu_serve.cli import main
from aigpu_serve.kv_io import InvalidArchive
from aigpu_serve.prefill import PrefixCatalog, PrefillWorker, Receiver
from aigpu_serve.prefix_plan import (Budget, Observation, ProfileLimits, SearchLimit, SearchLimits,
                                     Workload, plan)
from aigpu_serve.prefix_plan.command import observation

from test_prefill import decoder, issue


def job(prefix, namespace="default", name="test"):
    return Request(name, (*prefix, 4), Sampling(max_tokens=1), namespace=namespace)


def enumerate_subsets(records, observed, saving):
    """Brute force token comparison. Do not use the radix or solver scoring logic."""
    table = []
    for mask in range(1 << len(records)):
        chosen = [pair for i, pair in enumerate(records) if mask & (1 << i)]
        projected = reads = 0
        for sample in observed:
            eligible = [t for t, ids in chosen if t.namespace == sample.scope
                        and len(ids) < len(sample.prompt) and sample.prompt[:len(ids)] == ids]
            winner = max(eligible, key=lambda t: t.tokens, default=None)
            if winner and winner.tokens - sample.cached_tokens >= saving:
                projected += sample.frequency * (winner.tokens - sample.cached_tokens)
                reads += sample.frequency * winner.wire_bytes
        table.append((-projected, sum(t.wire_bytes for t, _ in chosen), len(chosen), mask, reads))
    return table


class Placement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = cls.enterClassContext(decoder())
        cls.dir = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.index = cls.dir / "source.json"
        cls.observed = {}
        paths = []
        with PrefillWorker(cls.source, pages=4) as worker:
            for i, prefix in enumerate((
                (1, 7), (1, 7, 4, 3), (1, 7, 4, 3, 6), (1, 7, 4, 5, 9),
                (1, 7, 2), (1, 9, 2), (2, 6, 3, 4, 9), (4,), (1, 7, 4, 3),
            )):
                scope = "default" if i < 8 else "tenant"
                path = cls.dir / f"prompt-{i}.kv"
                ticket = issue(worker, job(prefix, scope), path)
                paths.append(path.name)
                cls.observed[ticket] = prefix
        cls.catalog = PrefixCatalog.build(cls.dir, reversed(paths))
        cls.catalog.write(cls.index)
        cls.all = [Observation((*p, 1), t.namespace, i + 1)
                   for i, (t, p) in enumerate(cls.observed.items())]
        cls.profile = Workload.collect(cls.catalog, cls.all)

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def test_exact_against_exhaustive_subsets(self):
        rng = Random(723)
        for seed in range(10):
            rows = []
            for _ in range(20):
                ticket, prefix = rng.choice(tuple(self.observed.items()))
                prompt = prefix + (rng.randrange(1, 10),) * rng.randrange(3)
                rows.append(Observation(prompt, ticket.namespace, rng.randint(1, 30),
                                        rng.randrange(len(prompt))))
            minimum = rng.randint(1, 3)
            profile = Workload.collect(self.catalog, iter(rows), minimum_saving=minimum)
            records = [(p.ticket, self.observed[p.ticket]) for p in profile.prefixes]
            truth = enumerate_subsets(records, rows, minimum)
            for slots in (None, 0, 1, 3, 8):
                size = rng.randrange(profile.total_bytes)
                budget = Budget(size, slots)
                best = min(item for item in truth
                           if item[1] <= size and (slots is None or item[2] <= slots))
                with self.subTest(seed=seed, slots=slots, size=size):
                    exact = plan(profile, budget, algorithm="exact")
                    self.assertEqual(exact.search.choice.order, best[:4])
                    self.assertEqual(exact.summary()["projection"]["read_bytes"], best[4])
                    self.assertTrue(exact.optimal)
                    approximate = plan(profile, budget, algorithm="greedy")
                    self.assertGreaterEqual(approximate.search.bound, -best[0])
                    self.assertLessEqual(approximate.saved_tokens, -best[0])
                    expected = truth[approximate.search.choice.mask]
                    self.assertEqual(approximate.search.choice.order, expected[:4])
                    self.assertEqual(approximate.summary()["projection"]["read_bytes"], expected[4])

    def test_profiles_are_aggregated_without_order_dependence(self):
        reversed_work = Workload.collect(self.catalog, reversed(self.all))
        self.assertEqual(self.profile.prefixes, reversed_work.prefixes)
        self.assertEqual(self.profile.requests, sum(range(1, 10)))
        self.assertEqual(self.profile.matching_requests, self.profile.requests)
        result = plan(self.profile, Budget(self.profile.total_bytes))
        self.assertEqual(result.saved_tokens, self.profile.input_tokens - self.profile.requests)
        self.assertEqual(len(result.usage), len(self.observed))
        self.assertEqual(result.summary()["projection"]["remaining_prefill_tokens"], self.profile.requests)
        self.assertEqual(result.materialize(self.catalog).digest, self.catalog.digest)
        with self.assertRaises(InvalidRequest):
            self.catalog.subset([result.usage[0].ticket] * 2)
        with self.assertRaises(InvalidRequest):
            result.materialize(self.catalog.subset([result.usage[0].ticket]))

    def test_minimum_ram_and_unmatched(self):
        rows = [
            Observation.from_ids([1, 7, 4, 3, 5], cached_tokens=3),
            Observation.from_ids([1, 7, 4, 3, 5], cached_tokens=1, frequency=2),
            Observation.from_ids([1, 7, 4, 3]),  # must omit at least one input
            Observation.from_ids([14, 14, 14], frequency=5),
            Observation.from_ids([1, 7, 4, 3, 6, 8], namespace="missing"),
        ]
        profile = Workload.collect(self.catalog, rows, minimum_saving=2)
        self.assertEqual(profile.matching_requests, 4)
        self.assertEqual(profile.available, 8)
        result = plan(profile, Budget(profile.total_bytes))
        self.assertEqual(len(result.usage), 2)
        detail = result.summary(inventory=True)
        self.assertEqual(detail["projection"]["archive_reads"], 3)
        self.assertEqual(detail["projection"]["remaining_prefill_tokens"], profile.input_tokens - 5 - 8)
        self.assertNotIn(str(self.dir), str(detail))
        self.assertNotIn("token_ids", str(detail))

    def test_deterministic_resource_bounds(self):
        budget = Budget(self.profile.total_bytes // 2)
        for controls in (SearchLimits(combinations=2), SearchLimits(states=1), SearchLimits(frontier=1)):
            with self.assertRaises(SearchLimit):
                plan(self.profile, budget, algorithm="exact", limits=controls)
            fallback = plan(self.profile, budget, limits=controls)
            greedy = plan(self.profile, budget, algorithm="greedy")
            self.assertEqual(fallback.usage, greedy.usage)
            self.assertTrue(fallback.search.fallback)
            self.assertEqual(fallback.search.algorithm, "greedy")
        with self.assertRaises(SearchLimit):
            plan(self.profile, budget, algorithm="greedy", limits=SearchLimits(demand_visits=1))
        for limits in (ProfileLimits(rows=2), ProfileLimits(input_tokens=3), ProfileLimits(candidates=1)):
            with self.assertRaises(ResourceLimit):
                Workload.collect(self.catalog, self.all, limits=limits)

    def test_no_invented_savings_or_empty_publication(self):
        no_hit = Workload.collect(self.catalog, [Observation.from_ids([0, 4, 3])])
        for profile, bytes_ in ((self.profile, 0), (no_hit, 10000)):
            for algo in ("exact", "greedy"):
                result = plan(profile, Budget(bytes_), algorithm=algo)
                self.assertEqual(result.usage, ())
                self.assertEqual(result.saved_tokens, 0)
                self.assertTrue(result.optimal)
                with self.assertRaises(InvalidRequest):
                    result.materialize(self.catalog)
        with self.assertRaises(InvalidRequest):
            Workload.collect(self.catalog, [])
        with self.assertRaises(InvalidRequest):
            Workload.collect(self.catalog, [Observation.from_ids([self.source.vocab])])

    def test_lazy_prunes_unused_ancestor(self):
        profile = Workload.collect(self.catalog, [Observation.from_ids([1, 7, 4, 3, 6, 2])])
        result = plan(profile, Budget(profile.total_bytes), algorithm="greedy")
        self.assertEqual(result.saved_tokens, 5)
        self.assertEqual(len(result.usage), 1)

    def test_validate_observations(self):
        for row in ({"ids": []}, {"ids": [3], "frequency": 0}, {"ids": [True]}, {"ids": [3], "unknown": 2},
                    {"ids": [1], "cached_tokens": True}, {"ids": [3], "cached_tokens": 1},
                    {"ids": [1], "scope": "example", "namespace": "default"}):
            with self.assertRaises(InvalidRequest):
                observation(row)
        with self.assertRaises(InvalidRequest):
            Observation.from_request(Request("test", (1,), adapter="route"))
        self.assertEqual(observation({"ids": [1, 7, 4]}), Observation.from_request(job([1, 7])))
        with self.assertRaises(InvalidRequest):
            self.profile.usage(1 << len(self.profile.prefixes))

    def test_reverify_before_publishing(self):
        with PrefillWorker(self.source, pages=4) as worker:
            record = issue(worker, job([1, 7]), self.folder / "new.kv")
            small = PrefixCatalog.build(self.folder, ["new.kv"])
            profile = Workload.collect(small, self.all)
            result = plan(profile, Budget(record.wire_bytes))
            issue(worker, job([1, 3]), record.path)
            with self.assertRaises(InvalidArchive):
                result.materialize(small)

    def test_replay_projected_usage_on_a_decoder(self):
        work = [job(prompt, name=str(i)) for i, prompt in enumerate(self.observed.values())]
        rows = [Observation.from_request(r) for r in work]
        profile = Workload.collect(self.catalog, rows)
        result = plan(profile, Budget(profile.total_bytes // 2, slots=3))
        library = result.materialize(self.catalog)
        receiver = Receiver(self.source, catalog=library)
        with self.source.engine(pages=8, audit=True) as cold, \
                self.source.engine(pages=8, receiver=receiver, audit=True) as warm:
            for item in work:
                gold, = cold.generate([item])
                actual, = warm.generate([item])
                self.assertEqual(gold.require_success().tokens, actual.require_success().tokens)
            counters = warm.snapshot()["counters"]
            forecast = result.summary()["projection"]
            self.assertEqual(counters["prefix_imports"], forecast["archive_reads"])
            self.assertEqual(counters["prefix_import_tokens"], forecast["additional_cached_tokens"])
            self.assertEqual(counters["prefix_import_bytes"], forecast["read_bytes"])
            self.assertEqual(counters["prefill_inputs"], forecast["remaining_prefill_tokens"])

    def cli(self, source, *args, expected=0):
        output = io.StringIO()
        errors = io.StringIO()
        argv = ["prefix-plan", self.index, source, "--budget", self.profile.total_bytes, *args]
        with redirect_stdout(output), redirect_stderr(errors):
            code = main(list(map(str, argv)))
        self.assertEqual(code, expected, (output.getvalue(), errors.getvalue()))
        if expected:
            self.assertFalse(output.getvalue())
            return json.loads(errors.getvalue())["error"]
        self.assertFalse(errors.getvalue())
        return json.loads(output.getvalue())

    def test_cli_plan_publish_and_reopen(self):
        data = self.folder / "profile.jsonl"
        data.write_text('{"ids":[1,7,4,3,5],"frequency":9}\n{"ids":[1,7,2,6,7]}\n')
        selected = self.dir / "selected.json"
        result = self.cli(data, "--slots", 1, "--output", selected, "--durable", "--inventory")
        rebased = PrefixCatalog.open(selected, expected_digest=result["published_sha256"])
        self.assertEqual(rebased.shape.entries, 1)
        self.assertEqual(result["selected"][0]["saved_tokens"], 36)
        self.assertTrue(result["optimal_saving"])
        self.assertEqual(self.cli(data, "--max-rows", 1)["profile"]["requests"], 9)
        for args in (("--slots", 0, "--output", self.dir / "empty.json"),
                     ("--algorithm", "greedy", "--combinations", 2_000_000),
                     ("--index-sha256", "0"*64), ("--durable",), ("--algorithm", "exact", "--combinations", 1)):
            self.cli(data, *args, expected=2)
        data.write_text('\n{"ids":"bad"}\n')
        self.assertIn("line 2", self.cli(data, expected=2)["message"])


if __name__ == "__main__":
    unittest.main()
