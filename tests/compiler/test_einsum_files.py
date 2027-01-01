# SPDX-License-Identifier: Apache-2.0
"""Serialization, analysis commands and preflight without compiling a native image."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType
from aigpu_cc.frontend import read_checkpoint, write_checkpoint
from aigpu_cc.ir import load
from aigpu_cc.passes import einsum as es
from aigpu_cc.passes.einsum.cli import main

from test_einsum import example
from test_einsum_simx import examples, sample


class Files(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        _, self.equation, self.options = list(examples())[1]
        self.plan = es.Plan(self.equation)
        self.case = sample(self.equation)
        self.request = self.root/"equation.json"
        self.inputs = self.root/"vectors"
        es.write_request(self.request, self.plan)
        write_checkpoint(self.inputs, self.case.inputs)

    def cli(self, command, *args, status=0):
        out = StringIO()
        err = StringIO()
        argv = (command, self.request, *args)
        with redirect_stdout(out), redirect_stderr(err):
            result = main(list(map(str, argv)))
        self.assertEqual(result, status, err.getvalue())
        if status == 2:
            self.assertEqual(out.getvalue(), "")
            return err.getvalue()
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())

    def test_request(self):
        self.assertEqual(es.read_request(self.request), self.plan)
        pinned = es.parse(es.serialize(self.plan, choice=1))
        self.assertTrue(pinned.specified)
        self.assertEqual(pinned.digest(), self.plan.digest(1))
        self.assertEqual(es.parse(es.serialize(pinned)), pinned)
        case = es.Case.load(self.equation, self.inputs, gradients=True)
        self.assertEqual(case, self.case)
        with self.assertRaises(FileExistsError):
            es.write_request(self.request, self.plan)
        with self.assertRaises(InvalidIR):
            es.Case.load(self.equation, self.inputs, gradients=True, max_bytes=1)
        with self.assertRaises(InvalidIR):
            es.Case.load(self.equation, self.inputs, gradients=False)

    def test_minimal(self):
        spec = {"format": "aigpu.einsum.request.v1", "expression": "a",
                "operands": [{"shape": [4], "dtype": "bf16"}]}
        expected = es.Equation("a", [TensorType((4,), "bf16")])
        self.assertEqual(es.parse(json.dumps(spec)).equation, expected)
        for change in (
                {"unexpected": 1}, {"format": False}, {"path": None}, {"policy": {"size": 1}},
                {"policy": {"limits": {"": 1}}}, {"policy": {"strategy": None}},
                {"operands": None}, {"operands": [{"shape": [4]}]}):
            with self.subTest(change=change), self.assertRaises(InvalidIR):
                es.parse(json.dumps({**spec, **change}))
        for malformed in (b"x"*65537, b'{"a":true,"a":true}', b"[]"):
            with self.assertRaises(InvalidIR):
                es.parse(malformed)

    def test_plan_and_route(self):
        frozen = self.root/"selected.json"
        details = self.cli("plan", "--details", "--choice", 1, "--freeze", frozen)
        self.assertEqual(details["tree_sha256"], self.plan.digest(1))
        self.assertEqual(details["steps"][-1]["actions"][-1]["output"]["shape"], [2, 3])
        self.assertEqual(es.read_request(frozen).digest(), self.plan.digest(1))
        self.assertIn("digest", self.cli("plan", "--tree-sha256", "", status=2))
        self.assertIn("index", self.cli("plan", "--choice", -1, status=2))
        record = self.cli("route", 3, "--summand", 5)
        addresses = es.Routing(self.equation).trace(3, 5).factors
        self.assertEqual([f["byte"] for f in record["point"]["factors"]], [a.byte for a in addresses])
        self.assertIn("summand", self.cli("route", 0, "--summand", -1, status=2))

    def test_compile(self):
        path = self.root/"program.json"
        report = self.cli("compile", "--gradients", "--tree-sha256", self.plan.digest(), "-o", path)
        self.assertEqual(report["gradients"]["graph_sha256"], report["graph_sha256"])
        self.assertEqual(load(path), es.Program(self.plan, gradients=True).graph)
        assembly = self.root/"program.txt"
        self.cli("compile", "-o", assembly, "--text", "--gradients", "--reduced-gradients")
        self.assertIn("matmul", assembly.read_text())
        self.assertIn("requires --gradients", self.cli("compile", "--reduced-gradients", "-o", path, status=2))

    def test_verify(self):
        output = self.root/"out"
        flags = ("--inputs", self.inputs, "--gradients")
        report = self.cli("reference", *flags, "-o", output, "--case-sha256", self.case.digest())
        self.assertTrue(report["verification"]["raw_exact"])
        program = es.Program(self.plan, gradients=True)
        expected = program.public(program.interpret(self.case))
        witness = Builder()
        for key, value in expected.items():
            witness.input(key, value.type)
        self.assertEqual(expected, read_checkpoint(witness.finish(*expected), output))
        for name, value in (("--oracle-bytes", 3), ("--read-bytes", 1), ("--oracle-work", 12),
                            ("--case-sha256", ""), ("--rtol", "inf")):
            with self.subTest(key=name):
                self.assertIn("einsum:", self.cli("reference", *flags, name, value, status=2))

    def test_mismatch_withholds_checkpoint(self):
        equation = example("i->", (3,))
        vector = Tensor.from_array([2.**100, 1., -2.**100], dtype="fp32")
        self.request = self.root/"sum.json"
        es.write_request(self.request, es.Plan(equation))
        source = self.root/"diff"
        write_checkpoint(source, {"x0": vector})
        destination = self.root/"partial"
        report = self.cli("reference", "--inputs", source, "-o", destination, status=3)
        self.assertFalse(destination.exists())
        self.assertFalse(report["verification"]["passed"])
        self.assertEqual(report["case"]["oracle"]["worst"]["lost_bits"], 101)

    def test_estimate(self):
        report = self.cli("estimate", "--choices", 1, "--gradients", "--block", 16, "--max-blocks", 1)
        self.assertEqual(report, json.loads(json.dumps(es.Benchmark(
            self.plan, choices=[1], gradients=True, options=self.options).describe())))
        self.assertIn("quota", self.cli("estimate", "--paths", 1, status=2))
        self.assertIn("quota", self.cli("estimate", "--arena-bytes", 64, status=2))
        self.assertIn("quota", self.cli("estimate", "--work", 3, status=2))
        self.assertIn("scheduled twice", self.cli("estimate", "--choices", 1, 1, status=2))

    def test_preflight(self):
        design = es.Benchmark(self.plan, repetitions=2)
        self.assertEqual(design.describe()["invocations"], 4)
        quota = es.Quota(paths=2, invocations=4, estimated_work=design.estimated_work,
                         arena_bytes=design.arena_bytes)
        self.assertEqual(es.Benchmark(self.plan, repetitions=2, quota=quota).variants, design.variants)
        for key in quota.__slots__:
            reduced = replace(quota, **{key: getattr(quota, key)-1})
            with self.subTest(name=key), self.assertRaises(InvalidIR):
                es.Benchmark(self.plan, repetitions=2, quota=reduced)
        with self.assertRaises(InvalidIR):
            es.Benchmark(self.plan, choices=[])
        with self.assertRaises(InvalidIR):
            es.Benchmark(self.plan, options={})
        with self.assertRaises(InvalidIR):
            es.Benchmark(self.plan, tolerance=0)
        with self.assertRaises(InvalidIR):
            es.Benchmark(self.plan, choices=[-1])
        with self.assertRaises(InvalidIR):
            es.Benchmark(es.Plan(example("i", (2,))))
        with self.assertRaises(InvalidIR):
            design.replay(self.case, self.root)
        checked = es.Benchmark(self.plan, gradients=True)
        with self.assertRaises(InvalidIR):
            checked.measure(self.case, self.root, {}, None)
        with self.assertRaises(InvalidIR):
            checked.replay(self.case, self.root)
