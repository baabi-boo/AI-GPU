# SPDX-License-Identifier: Apache-2.0
"""Portable shared-base archives, exact checkpoint ingestion and command-line workflows."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, adapters as a, routing as r
from aigpu_cc.frontend import read_checkpoint, write_checkpoint
from aigpu_cc.ir import load
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.routing.cli import main
from aigpu_cc.training.data import signature
from test_adapters import dense, random_bank
from test_routing_batch import client, make
from test_routing_simx import examples


class Files(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.deploy = self.root/"deployment"
        self.model, self.inputs, self.routes, self.replacement = examples()

    def invoke(self, *options, success=True):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(v) for v in options])
        self.assertEqual(code, 0 if success else 1, err.getvalue())
        if not success:
            self.assertFalse(out.getvalue())
            return err.getvalue()
        self.assertFalse(err.getvalue())
        return json.loads(out.getvalue())


class Deployment(Files):
    def test_dedup_and_recompile(self):
        bank, _ = dense(layout="column", dtype="bf16", precision="base")
        second = random_bank(bank.plan, seed=98)
        model = r.Model.build({"second": second, "first": bank},
                              groups={"y": "customer"}, reserves={"head.weight": 3})
        archive = r.Archive(model)
        digest = archive.write(self.deploy)
        restored = r.Archive.read(self.deploy, expected_sha256=digest)
        self.assertEqual(archive, restored)
        self.assertEqual(model.parameters, restored.model.parameters)
        self.assertEqual(restored.model.plan.controls[0].name, "customer")
        base = bank.plan.base["head.weight"]
        self.assertEqual((self.deploy/"base.bin").read_bytes(), base.data)
        self.assertEqual((self.deploy/"slots.bin").stat().st_size, 2*bank.plan.parameter_bytes)
        self.assertEqual(restored.expanded_bytes, 2*(bank.plan.parameter_bytes+len(base.data)))
        with self.assertRaises(FileExistsError):
            archive.write(self.deploy)
        with self.assertRaises(InvalidIR):
            r.Archive.read(self.deploy, expected_sha256="0"*64)

    def test_replaced_archive_narrower(self):
        updated = self.model.replace({"large": self.model.banks["small"]})
        r.Archive(updated).write(self.deploy)
        result = r.Archive.read(self.deploy)
        self.assertEqual(result.model.plan, self.model.plan)
        self.assertEqual(result.model.plan.tables[0].rank, 2)
        self.assertEqual(result.model, updated)

    def test_resigned_tampering(self):
        r.Archive(self.model).write(self.deploy)
        path = self.deploy/"slots.bin"
        record = self.deploy/"deployment.json"
        data = path.read_bytes()
        original = json.loads(record.read_bytes())
        for changed in (data[:-1], data+b"additional", bytes([data[0]^1])+data[1:]):
            envelope = dict(original)
            envelope["files"]["slots.bin"] = {
                "bytes": len(changed), "sha256": hashlib.sha256(changed).hexdigest(),
            }
            path.write_bytes(changed)
            record.write_bytes(encode_json(envelope))
            with self.assertRaises(InvalidIR):
                r.Archive.read(self.deploy)
        (self.deploy/"unexpected").touch()
        with self.assertRaisesRegex(InvalidIR, "unexpected"):
            r.Archive.read(self.deploy)

    def test_input_budgets(self):
        high = r.Model.build(self.model.banks, policy=r.Policy(max_slots=129))
        with self.assertRaisesRegex(InvalidIR, "cannot increase"):
            r.Archive(high)
        for bad in ({"base": self.deploy}, {}, {"bad-name": self.deploy}):
            with self.assertRaises(InvalidIR):
                r.load_packages(bad)
        with self.assertRaises(InvalidIR):
            r.load_packages({"a": self.deploy}, pins={"b": "0"*64})
        plan = self.model.plan
        source = self.root/"source"
        write_checkpoint(source, self.inputs)
        with self.assertRaisesRegex(InvalidIR, "byte limit"):
            r.read_request(self.model, source, "base", max_bytes=plan.request_bytes-1)
        with self.assertRaises(InvalidIR):
            r.read_request(self.model, None, "base")
        req = r.read_request(self.model, source, self.routes, max_bytes=plan.request_bytes)
        self.assertEqual(req, self.model.request(self.inputs, self.routes))

    def test_constant_only(self):
        b = Builder()
        inputs = Tensor.from_array(np.eye(3), dtype="fp32")
        x = b.constant("x", inputs)
        w = b.constant("w", inputs)
        y = b.op("matmul", x, w)
        plan = a.Plan(b.finish(y), a.Recipe([a.Target(w, 1)]))
        model = r.Model.build({"slot": plan.initialize()})
        req = r.read_request(model, None, "slot")
        r.check(req).require()
        with self.assertRaises(InvalidIR):
            r.read_request(model, self.root, "slot")


class CommandLine(Files):
    def create(self):
        options = []
        for label, bank in self.model.banks.items():
            path = self.root/label
            digest = a.Package(bank).write(path)
            options.extend(("--package", f"{label}={path}", "--pin", f"{label}={digest}"))
        summary = self.invoke("create", *options, "--group", "y=y", "--reserve", "w=2", "-o", self.deploy)
        self.assertEqual(summary["model_sha256"], self.model.digest)
        return summary

    def test_manage(self):
        summary = self.create()
        status = self.invoke("status", self.deploy, "--sha256", summary["archive_sha256"])
        self.assertEqual(status["plan"]["labels"], ["base", "large", "small"])
        proof = self.invoke("prove", self.deploy)
        self.assertEqual(proof["proof"]["capacity"], 3)
        new = self.root/"second"
        slot = self.root/"replacement"
        a.Package(self.replacement).write(slot)
        change = self.invoke("replace", self.deploy, "--package", f"small={slot}", "-o", new)
        self.assertEqual(change["graph_sha256"], summary["graph_sha256"])
        self.assertNotEqual(change["model_sha256"], summary["model_sha256"])
        self.assertEqual(r.Archive.read(new).model.banks["small"], self.replacement)
        with self.assertRaises(InvalidIR):
            r.Archive.read(new, expected_sha256=summary["archive_sha256"])

    def test_export_bind_check(self):
        self.create()
        for name, graph in (("graph", self.model.plan.graph), ("specialized", self.model.specialized())):
            path = self.root/(name+".json")
            self.invoke("export", self.deploy, "--member", name, "-o", path)
            self.assertEqual(load(path), graph)
        tables = self.root/"tables"
        self.invoke("export", self.deploy, "--member", "tables", "-o", tables)
        self.assertEqual(read_checkpoint(signature(self.model.plan.parameters), tables), self.model.parameters)
        extracted = self.root/"member"
        self.invoke("export", self.deploy, "--member", "slot", "--slot", "small", "-o", extracted)
        self.assertEqual(a.Package.read(extracted).bank, self.model.banks["small"])
        source, routes = self.root/"x", self.root/"routing.json"
        write_checkpoint(source, self.inputs)
        routes.write_text(json.dumps(self.routes))
        options = self.deploy, "--source", source, "--routes", routes
        req = self.model.request(self.inputs, self.routes)
        arguments = self.root/"inputs"
        bound = self.invoke("bind", *options, "-o", arguments)
        self.assertEqual(req.digest, bound["request_sha256"])
        self.assertEqual(read_checkpoint(req.graph, arguments), req.inputs)
        partial = self.root/"partial"
        self.invoke("bind", *options, "--without-tables", "-o", partial)
        self.assertEqual(read_checkpoint(self.model.specialized(), partial), {**req.arguments, **req.routes})
        self.invoke("bind", *options, "--fixed-indices", "-o", self.root/"fixed.json")
        self.assertEqual(load(self.root/"fixed.json"), req.freeze_indices())
        results = self.root/"results"
        report = self.invoke("check", *options, "--results", results)
        self.assertTrue(report["passed"])
        self.assertEqual(report["tensors"].keys(), req.reference().keys())
        self.assertTrue(self.invoke("check", self.deploy, "--source", source, "--label", "base")["passed"])

    def test_invalid(self):
        self.create()
        self.invoke("export", self.deploy, "--member", "tables", "--slot", "bogus",
                    "-o", self.root/"not_there", success=False)
        self.assertFalse((self.root/"not_there").exists())
        self.invoke("check", self.deploy, "--label", "unused", success=False)
        self.invoke("status", self.deploy, "--sha256", "0"*64, success=False)
        self.invoke("replace", self.deploy, "--package", "z=a", "--package", "z=b",
                    "-o", self.root/"other", success=False)
        self.invoke("create", "--package", f"a={self.root/'small'}", "--pin", "a=wrong",
                    "-o", self.root/"extra", success=False)
        routes = self.root/"bad.json"
        routes.write_text('{"y":"large","y":"small"}')
        self.assertIn("duplicate", self.invoke("check", self.deploy, "--routes", routes, success=False))

    def test_clients(self):
        model = make(4, shared=True, dtype="bf16", column=True)
        r.Archive(model).write(self.deploy)
        batcher = r.Batcher(model.plan, shared=["bias"])
        paths, assignments, options = {}, {}, []
        expected = []
        for i in (1, 2, 3):
            name = f"c{i}"
            item = client(batcher, i, name)
            paths[name] = self.root/name
            write_checkpoint(paths[name], item.arguments)
            assignments[name] = {"y": ["alt" if j%2 == 0 else "base" for j in range(i)]}
            options.extend(("--client", f"{name}={paths[name]}"))
            expected.append(item)
        items = r.read_clients(batcher, paths, assignments)
        self.assertEqual(items, tuple(expected))
        with self.assertRaisesRegex(InvalidIR, "aggregate"):
            r.read_clients(batcher, paths, assignments, max_bytes=sum(i.nbytes for i in items)-1)
        with self.assertRaises(InvalidIR):
            r.read_clients(batcher, paths, {})
        raw = self.root/"assignments.json"
        raw.write_text(json.dumps(assignments))
        common = (self.deploy, *options, "--shared", "bias", "--assignments", raw, "--strategy", "exact")
        plan = self.invoke("schedule", *common)
        self.assertEqual(plan["calls"], 2)
        self.invoke("simulate", *common, success=False)
        bias = self.root/"shared"
        write_checkpoint(bias, {"bias": Tensor.splat(batcher.shared["bias"], .125)})
        comparison = self.invoke("simulate", *common, "--shared-data", bias, "--atol", "1.e-6")
        self.assertEqual(set(comparison["outputs"]), set(paths))
        self.assertEqual(comparison["schedule"], plan)
