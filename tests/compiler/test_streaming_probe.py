# SPDX-License-Identifier: Apache-2.0
"""Independent selected-point, checkpoint and command-line verification."""

from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import itertools
import json
import unittest

from aigpu_cc import InvalidIR, ir, rv64, streaming as st
from aigpu_cc.streaming import cli
from aigpu_sdk.weights import open_weights

from test_streaming import BATCH, DIAGONAL, GEMM, WIDTHS, Files


class Probes(Files):
    def test_all_positions(self):
        plan = st.Plan(DIAGONAL, {"i": 2, "j": 1}, gradients=True)
        self.execute(plan)
        queries = [st.Query(p.name, x) for p in plan.outputs
                   for x in itertools.product(*(range(n) for n in p.type.shape))]
        report = st.probe(plan, self.inputs, self.output, queries,
                          tolerance=rv64.Tolerance(atol=1.e-30)).require()
        for item in report.observations:
            if item.query.name == "dx0":
                i, j = item.query.point
                self.assertEqual(item.terms, 4 if i == j else 0)
            else:
                self.assertEqual(item.terms, 3)
        self.assertEqual(report.reads+report.hits, report.factors+len(queries))
        self.assertGreater(report.hits, 0)
        self.assertEqual(len(report.describe()["observations"]), 17)

    def test_quota(self):
        plan = st.Plan(BATCH, {"@0": 2, "k": 2}, gradients=True)
        self.execute(plan)
        queries = st.boundaries(plan)
        self.assertTrue(any(q.name == "dx1" for q in queries))
        self.assertEqual(len(queries), len(set(queries)))
        result = st.probe(plan, self.inputs, self.output, queries, limits=st.ProbeLimits(pages=1, page_bytes=7),
                          tolerance=rv64.Tolerance(atol=1.e-30)).require()
        self.assertLessEqual(result.peak_bytes, 7)
        for key in ("factors", "transferred", "reads"):
            with self.assertRaises(st.Exceeded):
                st.probe(plan, self.inputs, self.output, queries, limits=st.ProbeLimits(**{key: 1}))
        for q in ([], [queries[0]]*2, [st.Query("wrong", ())], [st.Query("dx0", (2,))]):
            with self.assertRaises(InvalidIR):
                st.probe(plan, self.inputs, self.output, q)

    def test_cross_partition_comparison(self):
        plan = st.Plan(GEMM, WIDTHS, gradients=True)
        other = st.Plan(GEMM, {"j": 1}, gradients=True, compensated=False)
        first = self.execute(plan)
        second = self.execute(other, output=self.root/"other")
        diff = st.compare(other, self.output, second.checkpoint.path, against=plan, chunk_bytes=7)
        self.assertTrue(diff.require().exact)
        self.assertEqual(diff.chunks_per_side, 47)
        self.assertEqual(diff.reference_trace, first.trace_sha256)
        with self.assertRaises(InvalidIR):
            st.compare(other, self.output, second.checkpoint.path)
        with self.assertRaises(st.Exceeded):
            st.compare(plan, self.output, self.output, max_bytes=16)
        with self.assertRaises(st.Exceeded):
            st.compare(plan, self.output, self.output, max_chunks=1)

    def test_corruption(self):
        plan = st.Plan(GEMM, WIDTHS, gradients=True)
        other = self.execute(plan, output=self.root/"other")
        self.execute(plan)
        with open_weights(self.output) as store:
            region = store.region("dx1")
        path = self.output/region.shard
        with path.open("r+b") as stream:
            stream.seek(region.offset+19*4)
            stream.write(b"\0\0\x80\x42")
        query = st.Query("dx1", (3, 4))
        with self.assertRaises(rv64.Mismatch):
            st.probe(plan, self.inputs, self.output, [query]).require()
        diff = st.compare(plan, other.checkpoint.path, self.output, chunk_bytes=12)
        mismatches = [item for item in diff.comparisons if not item.passed]
        self.assertEqual(mismatches[0].first_mismatch, query.point)
        self.assertEqual(mismatches[0].unacceptable, 1)

    def test_command_line(self):
        plan = st.Plan(GEMM, WIDTHS)
        self.execute(plan)
        request = self.root/"request"
        st.write_request(request, plan)
        source = ["--inputs", self.inputs, "--output", self.output]

        def run(op, *args, status=0):
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main([op, str(request), *map(str, args)])
            self.assertEqual(code, status, err.getvalue())
            return json.loads(out.getvalue()) if status == 0 else None

        self.assertEqual(run("plan")["plan_sha256"], plan.digest())
        self.assertEqual(run("tile", "--point", 0, 0, 0)["tile"]["index"], 0)
        run("compile", "--variant", 1, "-o", self.root/"graph")
        self.assertEqual(ir.load(self.root/"graph"), plan.variants[1].graph)
        self.assertGreater(run("estimate")["launches"], 0)
        self.assertTrue(run("probe", *source, "--at", "value:0,1")["passed"])
        self.assertTrue(run("probe", *source, "--boundaries", 2)["passed"])
        self.assertTrue(run("check", *source)["passed"])
        run("reference", "--inputs", self.inputs, "--output", self.root/"ref")
        self.assertTrue(run("compare", "--output", self.output, "--reference", self.root/"ref")["passed"])
        run("plan", "--plan-sha256", "", status=2)
        run("probe", *source, "--at", "value", status=2)
        run("run", *source, "--build", ".", "--cache", ".", "--atol", 1, status=2)

    def test_request_fields(self):
        request = json.loads(st.serialize(st.Plan(GEMM, WIDTHS)))
        for key, value in (("extra", {}), ("order", None), ("limits", {"maximum": 8}),
                           ("differentiation", {}), ("format", "x"), ("path", None), ("operands", [])):
            with self.assertRaises(InvalidIR):
                st.parse(json.dumps({**request, key: value}))


if __name__ == "__main__":
    unittest.main()
