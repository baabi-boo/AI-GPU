# SPDX-License-Identifier: Apache-2.0
"""Opt-in RV64F machine checks for pointwise maps and their reverse-mode gradients."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Builder, Tensor, autodiff as ad, reference, rv64, scalar
from aigpu_cc.rv64.cli import main as command


def expression(rows=43, explicit=False):
    """Exercise all eight map operators, broadcasts, branch fan-out and noncanonical storage."""
    b = Builder()
    x = b.input("x", (rows, 5), layout="column")
    y = b.input("y", (5,))
    u = b.input("u", (rows, 1))
    v = b.input("v", ())
    formula = scalar.Formula.build(4, [
        ("mul", 0, 1), ("div", 0, 2), ("add", 0, 3), ("sub", 0, 1),
        ("abs", 4), ("sqrt", 8), ("square", 5), ("neg", 6),
        ("mul", 9, 10), ("add", 11, 7), ("sub", 12, 13),
    ])
    build = formula.append if explicit else formula.expand
    graph = b.finish(build(b, x, y, u, v, name="result"))
    rng = np.random.default_rng(42)
    inputs = {k.name: Tensor.from_array(rng.uniform(.2, 1.4, size=k.type.shape), k.type)
              for k in graph.inputs}
    return graph, inputs


def wide():
    b = Builder("wide")
    operands = [b.input(f"x{i}", (71,)) for i in range(8)]
    steps = [(op, i, (i+1) % 8) for op in ("add", "sub") for i in range(8)]
    # All sixteen terms remain live at the first reduction.
    total = 8
    for new in range(9, 24):
        steps.append(("add", total, new))
        total = len(steps)+7
    result = scalar.Formula.build(8, steps).append(b, *operands)
    identity = scalar.Formula.build(1, [("neg", 0), ("neg", 1)]).append(b, operands[0])
    graph = b.finish(result, identity)
    rng = np.random.default_rng(51)
    inputs = {k.name: Tensor.from_array(rng.normal(size=k.type.shape), k.type) for k in graph.inputs}
    return graph, inputs


def training():
    g, _ = expression(rows=7, explicit=True)
    path = ad.vjp(g, ("x", "y", "u", "v"))
    values = {k.name: Tensor.splat(k.type, x) for k, x in zip(g.inputs, (1., .25, .5, .125))}
    seed = {"result": Tensor.splat(g.types["result"], .5)}
    return path.graph, path.feed(values, seed)


def invoke(case, env, session, folder, fixture, options):
    graph, inputs = fixture
    module = rv64.compile_native(graph, env, options, timeout_s=420)
    module.write(folder/"module")
    module = rv64.Module.read(folder/"module", expected_sha256=module.digest(), timeout_s=420)
    base = reference.evaluate(graph, inputs)
    result = session.run(module, inputs, folder/"run", timeout_s=420)
    verified = rv64.verify_scheduled_run(module, inputs, folder/"run", expected_sha256=result.digest())
    case.assertEqual(verified.result, result)
    case.assertTrue(all(c.exact for c in verified.comparisons))
    case.assertEqual(base, result.outputs)
    case.assertEqual(result.progress.failures, 0)
    trace = rv64.Profile(module, result).describe()
    records = [record["static_map"] for batch in trace["batches"] for record in batch["entries"]
               if "static_map" in record]
    maps = [stage.maps for stage in module.plan.stages if stage.maps]
    case.assertTrue(maps)
    case.assertEqual(len(verified.reference.maps), len(maps))
    case.assertEqual(len(records), len(maps))
    for static, program in zip(records, maps, strict=True):
        case.assertTrue(static["sites"])
        case.assertEqual(static["physical_registers"], program.used_registers)
        for site in static["sites"]:
            case.assertIn("out", site["bases"])
            case.assertEqual("scratch" in site["bases"], bool(program.local_bytes))
    print(json.dumps({
        "case": folder.name, "stages": len(module.plan.stages), "maps": len(maps),
        "outputs": len(result.outputs), "registers": max(len(p.used_registers) for p in maps),
        "local": max(p.local_bytes for p in maps), "transferred": sum(p.local_traffic for p in maps),
        "instructions": trace["simx_total_instructions"], "cycles": trace["simx_max_final_cycles"],
    }), flush=True)
    return module, maps


def cli(case, module, inputs, path):
    source = path/"inputs"
    source.mkdir()
    for key, value in inputs.items():
        (source/(key+".bin")).write_bytes(value.data)
    stream = StringIO()
    common = [str(path/"module"), "--sha256", module.digest()]
    with redirect_stdout(stream):
        case.assertEqual(command(["inspect", *common, "--format", "map-ir"]), 0)
    case.assertIn("fsqrt.s", stream.getvalue())
    stream = StringIO()
    with redirect_stdout(stream):
        case.assertEqual(command(["verify-scheduled", *common, "--inputs", str(source),
                                  "--run", str(path/"run")]), 0)
    receipt = json.loads(stream.getvalue())
    case.assertEqual(receipt["reference"], "scheduled-maps-replay")
    case.assertGreater(receipt["maps"][0]["receipt"]["spills"], 0)


def check(case, root, env, session):
    def folder(key):
        path = root/key
        path.mkdir()
        return path

    for mode, k, budget, layout in (("linear", 2, 192, "compact"),
                                    ("linear", 2, 4096, "interleave"),
                                    ("color", 3, 4096, "color")):
        policy = scalar.Policy(registers=k, order="source", algorithm=mode, max_local_bytes=budget)
        options = rv64.Options(block=16, max_blocks=2, maps=policy)
        data = expression()
        path = folder(layout)
        image, (program,) = invoke(case, env, session, path, data, options)
        case.assertEqual(program.allocation.algorithm, mode)
        case.assertGreater(program.allocation.cost.spills, 0)
        case.assertEqual(program.scratch.interleave, layout != "compact")
        if layout == "interleave":
            cli(case, image, data[1], path)
    options = rv64.Options(block=64, max_blocks=1, maps=scalar.Policy(registers=20, order="source"))
    _, (large, unchanged) = invoke(case, env, session, folder("wide"), wide(), options)
    case.assertGreaterEqual(len(large.used_registers), 16)
    case.assertEqual(large.local_bytes, 0)
    case.assertEqual(len(unchanged.words), 2)
    options = rv64.Options(block=8, max_blocks=2, mode="serial", maps=scalar.Policy(registers=4))
    _, derivatives = invoke(case, env, session, folder("gradient"), training(), options)
    case.assertGreater(len(derivatives), 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=env.build) as path, rv64.Session(env, build_timeout_s=420) as session:
        check(unittest.TestCase(), Path(path), env, session)


if __name__ == "__main__":
    main()
