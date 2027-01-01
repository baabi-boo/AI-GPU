# SPDX-License-Identifier: Apache-2.0
"""Source linking, static device calls, accounting, archive replay and map pressure."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import hashlib
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import TensorType, rv64, scalar
from aigpu_cc.ir.codec import encode_json
import aigpu_triton as gpu
from aigpu_triton import tuning
from aigpu_triton.cli import main
import aigpu_triton.language as tl

from test_inline_simx import row_scores, values


MODEL = """@inline(effects="pure")
def transform(x: tl.float32, *, degree: tl.constexpr = 2):
    u = x
    for i in tl.static_range(1,degree):
        u = u*x
    return u, x+1.

@inline(effects="read")
def read_pair(src, offsets):
    return transform(tl.load(src+offsets))

@inline
def write(dst, offsets, pair):
    x, y = pair
    tl.store(dst+offsets,x*y)

def main(src, dst, n: tl.constexpr):
    offsets = tl.program_id(0)*n + tl.arange(0,n)
    pair = read_pair(src, offsets)
    write(dst,offsets,pair)
"""

BUFFER = TensorType((3, 7), "fp32")
ARGS = (3, BUFFER, BUFFER, 7)


def launch(kernel):
    x = np.arange(21, dtype="f4").reshape(3, 7)
    return kernel[3](x, np.zeros_like(x), 7, launch=gpu.Reference()).outputs["dst"].array()


def invoke(*cmd, expected=0):
    with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
        actual = main(list(map(str, cmd)))
    if actual != expected:
        raise AssertionError((actual, out.getvalue(), err.getvalue()))
    return err.getvalue() if actual else json.loads(out.getvalue())


@gpu.inline(effects="pure")
def inc(x):
    return x+1.


def builder(inc):
    # The closure has precedence over the module binding of inc.
    @gpu.inline(effects="read")
    def read(x, i):
        return inc(tl.load(x+i))

    @gpu.jit
    def apply(src, dst, n: tl.constexpr):
        offset = tl.arange(0, n) + tl.program_id(0)*n
        tl.store(dst+offset, read(src, offset))

    return apply


class DeviceFunctions(unittest.TestCase):
    def setUp(self):
        self.model = gpu.from_source(MODEL, filename="scores.py", first_line=89)
        self.compiled = self.model.compile(*ARGS)
        self.tree = self.compiled.calls

    def test_specialization(self):
        parts = self.tree.package
        self.assertEqual(parts.depth, 2)
        self.assertEqual([u.source.name for u in parts.units], ["transform", "read_pair", "write", "main"])
        self.assertIs(parts.locate(self.model.source), parts.entry)
        self.assertEqual(self.compiled.source.first_line, 89+MODEL[:MODEL.index("def main")].count("\n"))
        self.assertIs(self.model.compile(*ARGS), self.compiled)
        self.assertEqual(self.model.cache.statistics().hits, 1)
        x = np.arange(21, dtype="f4").reshape(3, 7)
        np.testing.assert_array_equal(launch(self.model), x*x*(x+1.))

    def test_tree(self):
        calls = self.tree.calls
        self.assertEqual(self.tree.effects, (0, 2))
        self.assertEqual([call.alias for call in self.tree.children()], ["read_pair", "write"])
        self.assertEqual(self.tree.children(0), (calls[1],))
        self.assertEqual(self.tree.path(1), calls[:2])
        self.assertEqual(self.tree.explain_effect(1), (calls[2],))
        self.assertEqual(self.tree.exclusive(0).memory_sites, 1)
        self.assertEqual(self.tree.exclusive(1).loop_iterations, 1)
        self.assertEqual(self.tree.exclusive().memory_sites, 0)
        self.assertEqual(len(self.tree.definitions), self.compiled.usage.definitions)
        self.assertIn(1, self.tree.definitions)
        self.assertEqual(calls[0].inputs[0][1].buffer, "src")
        self.assertEqual(calls[0].output.kind, "tuple")
        self.assertEqual(calls[0].output.children[0].shape, (7,))
        self.assertEqual(calls[2].output.kind, "none")
        for key, expected in self.compiled.usage.describe().items():
            self.assertEqual(sum(getattr(item.direct, key) for item in self.tree.summaries), expected)
        with self.assertRaises(ValueError):
            self.tree.path(-1)
        with self.assertRaises(ValueError):
            self.tree.explain_effect(2)

    def test_capture_and_alias(self):
        twice = gpu.inline_source('@inline(effects="pure")\ndef factor(x): return x*2.')
        self.assertEqual((twice.name, twice.effects, twice.parameters[0].name), ("factor", "pure", "x"))
        with self.assertRaisesRegex(gpu.LanguageError, "only"):
            twice(7)
        first, second = builder(inc), builder(twice)
        x = np.arange(21, dtype="f4").reshape(3, 7)
        np.testing.assert_array_equal(launch(first), x+1.)
        np.testing.assert_array_equal(launch(second), x*2.)
        self.assertNotEqual(first.compile(*ARGS).key(), second.compile(*ARGS).key())
        with self.assertRaisesRegex(gpu.Diagnostic, "unbound"):
            builder(lambda x: 1.)
        entry = """def kernel(src,dst,n: tl.constexpr):
    i = tl.program_id(0)*n+tl.arange(0,n)
    tl.store(dst+i, a(b(tl.load(src+i))))"""
        pair = gpu.from_source(entry, helpers={"a": twice, "b": twice})
        np.testing.assert_array_equal(launch(pair), 4.*x)
        tree = pair.compile(*ARGS).calls
        self.assertEqual(len(tree.package.units), 2)
        self.assertEqual(tree.summaries[0].count, 2)
        self.assertEqual([item.alias for item in tree.calls], ["b", "a"])
        self.assertEqual(tree.effects, (None, None))

    def test_aliases_and_block_pointers(self):
        helper = gpu.inline_source("""@inline(effects='read')
def take(block):
    return lang.load(block)
""", aliases=("lang",))
        k = gpu.from_source("""def apply(src, dst, n: tl.constexpr):
    offset = tl.program_id(0)*n
    block = tl.make_block_ptr(src, (3*n,), (1,), (offset,), (n,), (0,))
    tl.store(dst+offset+tl.arange(0,n), get(block))
""", helpers={"get": helper})
        np.testing.assert_array_equal(launch(k), np.arange(21).reshape(3, 7))
        arg = k.compile(*ARGS).calls.calls[0].inputs[0][1]
        self.assertEqual((arg.kind, arg.shape, arg.buffer), ("block_pointer", (7,), "src"))

    def test_effects(self):
        for original, bad, match in (('"read"', '"pure"', "uses load"), ("@inline\ndef write",
                                          '@inline(effects="read")\ndef write', "uses store")):
            with self.assertRaisesRegex(gpu.Diagnostic, match):
                gpu.from_source(MODEL.replace(original, bad)).compile(*ARGS)
        inner = """@inline
def read_word(x):
    return tl.load(x)
@inline(effects="pure")
def fold(x):
    return read_word(x)
def launch_all(src,dst):
    tl.store(dst, fold(src))
"""
        with self.assertRaisesRegex(gpu.Diagnostic, "fold declares pure"):
            gpu.from_source(inner).compile(1, BUFFER, BUFFER)
        for op, issue in [("tl.store(dst, x)", "overlapping ordinary"),
                          ("tl.atomic_add(dst, x)", "uses atomic")]:
            code = f"""@inline(effects='read')
def scatter(dst,x):
    {op}
def conflict(src,dst):
    scatter(dst,tl.load(src+tl.program_id(0)))
"""
            with self.subTest(op=op), self.assertRaisesRegex(gpu.LanguageError, issue):
                gpu.from_source(code).compile(2, BUFFER, BUFFER)

    def test_link_errors(self):
        for code, message in [
            (MODEL.replace("u = x", "u = transform(x)"), "unbound"),
            (MODEL.replace("u = x", "u = read_pair(x,0)"), "unbound"),
            (MODEL.replace("return transform", "transform = 1\n    return transform"), "shadowed"),
            (MODEL.replace("pair = read_pair(src, offsets)", "pair = (1.,2.)"), "unused"),
            (MODEL.replace("def write", "def transform"), "duplicate"),
            (MODEL.replace('effects="pure"', 'effects="None"'), "effects"),
            (MODEL.replace("def transform", "def len"), "reserved"),
            (MODEL.replace("@inline\n", "@other\n"), "@inline"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(gpu.LanguageError, message):
                gpu.from_source(code)
        with self.assertRaisesRegex(gpu.LanguageError, "captured"):
            gpu.from_source("def x(): pass", helpers={"a": str})
        for edit, message in [
            ("1", "fp32"),
            ("tl.load(src+offsets), 4", "positional"),
            ("tl.load(src+offsets), degree=offsets", "compile-time"),
        ]:
            with self.subTest(edit=edit), self.assertRaisesRegex(gpu.Diagnostic, message):
                gpu.from_source(MODEL.replace("transform(tl.load(src+offsets))",
                                              f"transform({edit})")).compile(*ARGS)

    def test_diagnostics(self):
        source = MODEL.replace("u = u*x", "tl.static_assert(i != 1)")
        with self.assertRaises(gpu.Diagnostic) as caught:
            gpu.from_source(source, filename="filter.tl", first_line=45).compile(*ARGS)
        issue = caught.exception
        self.assertEqual(issue.stack, (("i", 1),))
        self.assertEqual(issue.site.filename, "filter.tl")
        self.assertEqual(issue.site.line, 49)
        self.assertEqual([name for name, _ in issue.calls], ["read_pair", "transform"])
        self.assertIn("called transform at filter.tl:", str(issue))

    def test_budgets(self):
        exact = gpu.Limits(inline_depth=2, inline_calls=3, inline_values=self.tree.values,
                           syntax_nodes=self.tree.package.syntax_nodes)
        self.assertEqual(gpu.from_source(MODEL, limits=exact).compile(*ARGS).key(), self.compiled.key())
        for key in ("inline_depth", "inline_calls", "inline_values", "syntax_nodes"):
            quota = replace(exact, **{key: getattr(exact, key)-1})
            with self.subTest(key=key), self.assertRaises(gpu.LanguageError):
                gpu.from_source(MODEL, limits=quota).compile(*ARGS)
        helper = gpu.inline_source("@inline\ndef f(x): return x+1")
        text = "def run(x): tl.store(x,func(tl.load(x)))"
        with self.assertRaisesRegex(gpu.ResourceError, "linked source"):
            gpu.from_source(text, helpers={"func": helper}, limits=replace(exact, source_bytes=len(text)))
        self.assertGreaterEqual(self.compiled.payload_bytes, len(encode_json(self.tree.describe())))
        k = gpu.from_source(MODEL, filename="scores.py", first_line=89, payload_bytes=self.compiled.payload_bytes-1)
        k.compile(*ARGS)
        self.assertEqual(k.cache.statistics().skipped, 1)

    def test_recompile(self):
        archive = gpu.Archive(self.compiled)
        self.assertEqual(gpu.Archive.decode(archive.encode()).encode(), archive.encode())
        self.assertEqual(json.loads(archive.encode())["content"]["format"], "aigpu.jit.archive.v2")
        for quota in (gpu.Limits(source_bytes=self.tree.package.source_bytes-1),
                      gpu.Limits(syntax_nodes=self.tree.package.syntax_nodes-1),
                      gpu.Limits(inline_depth=1)):
            with self.assertRaises(gpu.ResourceError):
                gpu.Archive.decode(archive.encode(), limits=quota)
        cases = [
            (lambda units: units[1]["bindings"].update(transform=1), "earlier"),
            (lambda units: units[-1]["bindings"].update(unused=1), "unused"),
            (lambda units: units[-1]["bindings"].update(write=True), "earlier"),
            (lambda units: units.insert(-1, units[0]), "unreachable"),
            (lambda units: units[1].update(filename="new_file.py"), "recompilation"),
        ]
        for change, issue in cases:
            body = json.loads(archive.encode())["content"]
            change(body["source"]["units"])
            digest = hashlib.sha256(encode_json(body)).hexdigest()
            with self.subTest(issue=issue), self.assertRaisesRegex(gpu.LanguageError, issue):
                gpu.Archive.decode(encode_json({"sha256": digest, "content": body}))


class MapPressure(unittest.TestCase):
    def test_estimates(self):
        args, expected = values(3, 39)
        report = row_scores[3](*args, launch=gpu.Reference())
        np.testing.assert_array_equal(report.outputs["out"].array(), expected)
        c = report.compilation
        config = gpu.Config(backend="map", map_order="source", map_allocator="linear", map_registers=2)
        plan = rv64.lower(c.graph, config.options(c))
        estimate = tuning.RegisterEstimate.inspect(plan, samples=1024)
        self.assertTrue(estimate.exhaustive)
        self.assertFalse(tuning.RegisterEstimate.inspect(plan, samples=2).exhaustive)
        self.assertEqual(estimate.registers, 2)
        self.assertGreater(estimate.max_frame, 0)
        self.assertGreater(estimate.local_passes, 0)
        lines = 0
        for stage in plan.stages:
            if not stage.maps:
                continue
            op = stage.operation
            offsets = plan.scheduled.plan.storage
            bases = scalar.Addresses.bind(stage.maps, {k: offsets[k].offset for k in (*op.inputs, op.name)})
            lines += sum(len(req.cache_lines(32)) for req in scalar.requests(stage.maps, bases=bases, local=False))
        self.assertEqual(lines, estimate.global_sectors)
        unspilled = rv64.lower(c.graph, replace(config, map_registers=8).options(c))
        self.assertEqual(tuning.RegisterEstimate.inspect(unspilled).local_bytes, 0)
        self.assertGreater(estimate.local_bytes, 0)
        with self.assertRaisesRegex(gpu.LanguageError, "no scalar"):
            tuning.RegisterEstimate.inspect(rv64.lower(c.graph))

    def test_source_cli(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config, code, archive = root/"signature.json", root/"kernel.py", root/"out.json"
            code.write_text(MODEL)
            variant = gpu.from_source(MODEL).compile(*ARGS)
            config.write_text(json.dumps(gpu.Recipe.from_compilation(variant).describe()))
            summary = invoke("compile", code, config, "-o", archive)
            tree = invoke("inspect", archive, "--format", "calls", "--sha256", summary["archive_sha256"])
            self.assertEqual(len(tree["calls"]), 3)
            self.assertIn("no specialized", invoke("inspect", archive, "--format", "networks", expected=1))
            self.assertIn("require", invoke("plan", archive, "--map-registers", 2, expected=1))
            regs = invoke("plan", archive, "--scalar-map", "--map-registers", 2, "--format", "registers")
            self.assertGreater(regs["global_bytes"], 0)
            self.assertEqual(regs["peak_registers"], 2)


if __name__ == "__main__":
    unittest.main()
