# SPDX-License-Identifier: Apache-2.0
"""Opt-in linked prefix networks, scheduled replay, gradients and integer faults."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, autodiff as ad, reference, rv64, scan
from aigpu_cc.rv64.cli import main as command
from aigpu_cc.rv64.experiment import Budget, Design, sweep
from aigpu_cc.rv64.tune import tune, verify_measurement


def mixed(width=51, kinds=("fp32", "i32", "fp16", "bf16", "i8", "u8")):
    b = Builder("prefix_networks")
    rng = np.random.default_rng(3194)
    h = b.input("reset", (1, width, 1), "bool")
    flags = rng.random((1, width, 1)) < .09
    flags[0, 2::19, 0] = True
    inputs = {h: Tensor.from_array(flags, b.type(h))}
    values = []
    for dtype in kinds:
        x = b.input(dtype, (3, width, 2), dtype, "column")
        spec = b.type(x)
        carry = b.input("seed_"+dtype, (3, 1), spec.dtype.accumulator, "column")
        if spec.dtype.floating:
            data = rng.normal(size=spec.shape)
            if width > 20 and dtype == "fp32":
                data[0, 15:19, 0] = [1.e12, 1., -1.e12, 2.]
        else:
            data = rng.integers(0 if dtype == "u8" else -9, 8, spec.shape)
        inputs[x] = Tensor.from_array(data, spec)
        inputs[carry] = Tensor.from_array([[9], [0], [-2]], b.type(carry))
        values.extend((
            b.op("segmented_sum", x, h, carry, axis=1, exclusive=True, reverse=True),
            b.op("segmented_sum", x, h, axis=1),
            b.op("cumsum", x, axis=1, reverse=True),
        ))
    return b.finish(*values), inputs


def gradient():
    b = Builder("packed_means")
    partition = scan.Partition((0, 4, 2, 0, 1, 0, 8))
    x = b.input("x", (2, partition.samples, 2), "fp16", "column")
    packed = partition.bind(b, x, axis=1)
    mean = packed.mean()
    seed = b.input("seed", (2,))
    heads = b.input("heads", (1, partition.samples, 1), "bool")
    dynamic = b.op("segmented_sum", x, heads, seed, axis=1, exclusive=True, reverse=True)
    pb = ad.vjp(b.finish(dynamic, mean), (x, seed))
    flags = np.arange(partition.samples) % 5 == 0
    data = {
        x: Tensor.from_array(np.arange(60).reshape(b.type(x).shape)-22, b.type(x)),
        seed: Tensor.from_array([1., -3.], b.type(seed)),
        heads: Tensor.from_array(flags[None, :, None], b.type(heads)),
    }
    return pb.graph, pb.feed(data, ad.directions(pb.seed_types, seed=410))


def verify(case, env, session, root, tag, pair, options):
    graph, inputs = pair
    module = rv64.compile_native(graph, env, options, timeout_s=420)
    path = root/tag
    path.mkdir()
    module.write(path/"module")
    module = rv64.Module.read(path/"module", expected_sha256=module.digest(), timeout_s=420)
    result = session.run(module, inputs, path/"run", timeout_s=420)
    checked = rv64.verify_scheduled_run(module, inputs, path/"run", expected_sha256=result.digest())
    case.assertTrue(all(test.exact for test in checked.comparisons))
    profile = rv64.Profile(module, result).describe()
    networks = [entry["static_scan"] for batch in profile["batches"] for entry in batch["entries"]
                if "static_scan" in entry]
    case.assertEqual(len(networks), len(checked.reference.scans))
    sites = 0
    for event, schedule in zip(networks, checked.reference.scans, strict=True):
        program = module.plan.stages[schedule.stage-1].scan
        count = program.up_sites+program.index_sites
        case.assertEqual(len(event["sites"]), count)
        case.assertEqual(event["estimate"]["work"], program.cost.work)
        sites += count
    expected = reference.evaluate(graph, inputs)
    for name in graph.outputs:
        if tag == "gradient" or graph.types[name].dtype.integral:
            case.assertEqual(expected[name], result.outputs[name])
    if tag == "wide":
        out = StringIO()
        with redirect_stdout(out):
            code = command(["inspect", str(path/"module"), "--format", "scan-ir"])
        case.assertEqual(code, 0)
        case.assertIn("shuffle_index", out.getvalue())
    print(json.dumps({
        "case": tag, "exact": len(checked.comparisons), "networks": len(networks),
        "launches": len(module.plan.stages), "shuffle_sites": sites,
        "instructions": profile["simx_total_instructions"], "cycles": profile["simx_max_final_cycles"],
    }), flush=True)


def overflow(case, env, session, root):
    b = Builder("overflow")
    x = b.input("x", (7, 37), "i32")
    h = b.input("heads", (37,), "bool")
    s = b.input("s", (7,), "i32")
    graph = b.finish(b.op("segmented_sum", x, h, s, axis=1))
    options = rv64.Options(block=24, max_blocks=1, scan=scan.Policy(chunk=2))
    module = rv64.compile_native(graph, env, options, timeout_s=420)
    values = np.zeros((7, 37), dtype=np.int32)
    values[6, 23] = 1
    heads = np.arange(37) == 24
    inputs = {x: Tensor.from_array(values), h: Tensor.from_array(heads),
              s: Tensor.splat(b.type(s), (1 << 31)-1)}
    with case.assertRaises(scan.Overflow) as host:
        rv64.replay_scheduled(module.plan, inputs)
    with case.assertRaises(rv64.DeviceError) as device:
        session.run(module, inputs, root/"failed", timeout_s=420)
    error = device.exception.progress.first_fault
    case.assertEqual(error.code, rv64.Fault.INTEGER_OVERFLOW)
    task = error.cooperative_item(module.plan)
    case.assertEqual(task, host.exception.route.task)
    case.assertEqual((task.row, task.lane), (6, 3))
    details = json.loads((root/"failed/failure.json").read_text())
    case.assertEqual(details["first_fault_item"], task.describe())
    case.assertFalse((root/"failed/outputs").exists())
    inputs[s] = Tensor.splat(b.type(s), (1 << 31)-2)
    recovered = session.run(module, inputs, timeout_s=420)
    case.assertEqual(reference.evaluate(graph, inputs), recovered.outputs)
    print("Integer fault in wave 1, checked completion, withheld outputs and recovery passed", flush=True)


def measure(case, env, session, root):
    graph, inputs = mixed(17, ("i8",))
    variants = sweep(rv64.Options(scan=scan.Policy()), scan_chunks=(1, 4))
    design = Design(graph, variants, Budget(compile_count=2))
    path = root/"trials"
    selected = tune(design, inputs, rv64.Cache(root/"cache", env), session, path, timeout_s=420)
    verified = verify_measurement(design, inputs, path, expected_sha256=selected.digest(), timeout_s=420)
    case.assertEqual({m.index for m in verified.ordered}, {0, 1})
    case.assertIn(verified.load(timeout_s=420).plan.stages[0].scan.grid.chunk, (1, 4))
    print(json.dumps(verified.summary()), flush=True)


def stream(case, env, session, root):
    from test_scan_stream import check_stream

    spec = scan.Stream(2, 16, 3, chunk=2, reverse=True, both=True)
    module = rv64.compile_native(spec.graph, env, spec.options(block=24), timeout_s=420)

    def launch(request):
        tag = root/f"window-{request.cursor.consumed}"
        prefixes, result = request.execute(module, session, tag, timeout_s=420)
        verified = rv64.verify_scheduled_run(module, request.arguments, tag, expected_sha256=result.digest())
        case.assertTrue(all(x.exact for x in verified.comparisons))
        return prefixes

    with case.assertRaisesRegex(InvalidIR, "packet policy"):
        scan.Stream(2, 16, 3, chunk=1, reverse=True, both=True).check_module(module)
    done = check_stream(case, spec, 47, launch)
    case.assertEqual(done.windows, 3)
    print("Reverse stream, three windows, six exact prefixes and checkpoints verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("mixed", "wide", "one", "gradient", "overflow", "measure", "stream"))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp, rv64.Session(env, build_timeout_s=420) as session:
        root = Path(tmp)
        for tag, fixture, block, chunk, wide in (
                ("mixed", mixed, 32, 2, False),
                ("wide", lambda: mixed(77, ("fp32", "bf16", "i32")), 24, 8, True),
                ("one", lambda: mixed(1, ("fp16", "u8")), 64, 4, False),
                ("gradient", gradient, 16, 1, False)):
            if args.case in (None, tag):
                options = rv64.Options(block=block, max_blocks=1, scan=scan.Policy(chunk, wide))
                verify(case, env, session, root, tag, fixture(), options)
        if args.case in (None, "overflow"):
            overflow(case, env, session, root)
        if args.case in (None, "measure"):
            measure(case, env, session, root)
        if args.case in (None, "stream"):
            stream(case, env, session, root)


if __name__ == "__main__":
    main()
