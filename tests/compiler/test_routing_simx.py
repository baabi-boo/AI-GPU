# SPDX-License-Identifier: Apache-2.0
"""Execute two named adapter sets without recompiling either dense or convolution routing."""

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import ArithmeticFault, Builder, Tensor, adapters as a, conv, routing as r, rv64, simt
from aigpu_cc.reference import evaluate


def examples(spatial=False):
    b = Builder("switch")
    rng = np.random.default_rng(188)

    def draw(shape, dtype="fp16"):
        return Tensor.from_array(rng.integers(-4, 5, size=shape)*.125, dtype=dtype)

    weight = draw((4, 2, 2, 2) if spatial else (4, 4))
    data = draw((3, 4, 3, 3) if spatial else (3, 4))
    x = b.input("x", data.type)
    w = b.constant("w", weight)
    bias = b.constant("bias", draw((4,), "fp32"))
    if spatial:
        y = b.op("conv2d", x, w, bias, groups=2, name="y")
    else:
        y = b.op("matmul", x, w, bias, transpose_b=True, name="y")
    graph = b.finish(y)

    def variant(rank):
        spec = a.Target("w", rank, alpha=1., precision="base")
        plan = a.Plan(graph, a.Recipe([spec]))
        return plan.bind({name: draw(t.shape) for name, t in plan.parameters.items()})

    model = r.Model.build({"small": variant(1), "large": variant(2)})
    return model, {"x": data}, {"y": ["base", "small", "large"]}, variant(2)


def run_clients(t, root, model, arguments, routes, module, session, expected):
    batcher = r.Batcher(model.plan)
    items = []
    for i in range(4):
        row = i % 3
        value = Tensor.from_array(arguments["x"].array()[[row]], dtype="fp16")
        items.append(batcher.item(f"client{i}", {"x": value}, routes["y"][row]))
    schedule = batcher.schedule(items, strategy="exact")
    result = schedule.run(model, module, session, root/"clients", timeout_s=420)
    replayed = schedule.replay(model, module, root/"clients", expected_sha256=result.digest)
    t.assertEqual(result.digest, replayed.digest)
    t.assertEqual(result.outputs, replayed.outputs)
    with t.assertRaisesRegex(ValueError, "pinned"):
        schedule.replay(model, module, root/"clients", expected_sha256="0"*64)
    with t.assertRaisesRegex(ValueError, "packing"):
        shuffled = batcher.schedule(items[::-1], strategy="exact")
        shuffled.replay(model, module, root/"clients", expected_sha256=result.digest)
    with t.assertRaisesRegex(ValueError, "client response"):
        schedule.replay(model, module, root/"clients", expected_sha256=result.digest,
                        tolerance=rv64.Tolerance(atol=.01))
    t.assertEqual(len(result.checks), 2)
    t.assertEqual(schedule.padding, 2)
    for i in range(4):
        y = result.outputs[f"client{i}"]["y"]
        np.testing.assert_array_equal(y.array(), expected[[i % 3]])
    for i, check in enumerate(result.checks):
        actual = r.replay(check.request, module, root/"clients"/f"batch-{i}",
                          expected_sha256=check.run_sha256)
        t.assertEqual(check, actual)
    with t.assertRaises(ValueError):
        schedule.run(model, module, session, root/"clients")
    print(json.dumps({"verified_clients": len(items), "launches": len(result.checks),
                      "padding": schedule.padding, "outputs": result.describe()["outputs"],
                      "response_sha256": result.digest}), flush=True)


def run_cli(t, root, env, model, arguments, routes, module):
    from aigpu_cc.frontend import write_checkpoint
    from aigpu_cc.routing.cli import main

    def invoke(*args):
        out = io.StringIO()
        with redirect_stdout(out):
            t.assertEqual(main([str(v) for v in args]), 0)
        return json.loads(out.getvalue())

    deployment = root/"packed"
    digest = r.Archive(model).write(deployment)
    write_checkpoint(root/"source", arguments)
    module.write(root/"image")
    (root/"routes.json").write_text(json.dumps(routes))
    shared = (deployment, "--sha256", digest, "--source", root/"source", "--routes", root/"routes.json",
              "--module", root/"image", "--module-sha256", module.digest(), "--timeout", 420)
    first = invoke("run", *shared, "--build", env.build, "--runtime", env.runtime, "-o", root/"direct")
    replay = invoke("verify", *shared, "--run", root/"direct", "--run-sha256", first["run_sha256"])
    t.assertEqual(first, replay)
    t.assertTrue(replay["passed"])
    print(json.dumps({"cli": replay["target"], "run_sha256": replay["run_sha256"]}), flush=True)


def run_case(t, root, env, session, spatial):
    model, arguments, routes, replacement = examples(spatial)
    policy = simt.WarpPolicy(staging="direct")
    extra = {"conv": conv.Policy(policy)} if spatial else {"wmma": policy}
    options = rv64.Options(block=8, max_blocks=1, **extra)
    module = rv64.compile_native(model.plan.graph, env, options, timeout_s=420)
    stages = len(module.plan.stages)
    matrix = sum(s.wmma is not None or s.conv is not None for s in module.plan.stages)
    t.assertEqual(matrix, 3)
    registry = r.Registry(model)
    first = registry.read()
    second = registry.replace(first, {"small": replacement})
    results = []
    for revision in (first, second):
        request = revision.model.request(arguments, routes)
        archive = root / f"revision-{revision.generation}"
        result = r.execute(request, module, session, archive, timeout_s=420).require()
        verified = r.replay(request, module, archive, expected_sha256=result.run_sha256)
        t.assertEqual(result, verified)
        t.assertTrue(result.selection.exact)
        verify = rv64.verify_scheduled_run if spatial else rv64.verify_run
        schedule = verify(module, request.inputs, archive, expected_sha256=result.run_sha256)
        t.assertTrue(all(item.exact for item in schedule.comparisons))
        profile = rv64.Profile(module, schedule.result).describe()
        print(json.dumps({
            "model": "spatial" if spatial else "dense", "revision": revision.describe(),
            "packed_and_unpacked_exact": result.selection.exact, "scheduled_exact": True if spatial else None,
            "module_sha256": result.module_sha256, "run_sha256": result.run_sha256,
            "stages": stages, "matrix_stages": matrix, "issued": schedule.reference.issued if spatial else None,
            "instructions": profile["simx_total_instructions"], "cycles": profile["simx_max_final_cycles"],
        }), flush=True)
        results.append(result.outputs["y"].array())
    before, after = results
    np.testing.assert_array_equal(before[[0, 2]], after[[0, 2]])
    t.assertFalse(np.array_equal(before[1], after[1]))
    run_clients(t, root, model, arguments, routes, module, session, before)
    if not spatial:
        run_cli(t, root, env, model, arguments, routes, module)
    with t.assertRaises(ValueError):
        r.replay(model.request(arguments, routes), module, archive, expected_sha256=result.run_sha256)
    with t.assertRaises(ValueError):
        r.replay(request, module, archive, expected_sha256="0"*64)
    # Submit a malformed raw control past the higher-level request
    # validation and ensure the device rejects its first bad gather.
    ids = model.plan.controls[0]
    bad = {**request.inputs, ids.input: Tensor.splat(ids.type, len(model.plan.labels))}
    with t.assertRaises(ArithmeticFault):
        evaluate(request.graph, bad)
    with t.assertRaises(rv64.DeviceError) as caught:
        session.run(module, bad, root / "bad", timeout_s=420)
    t.assertEqual(caught.exception.progress.first_fault.code, rv64.Fault.INDEX_BOUNDS)
    t.assertFalse((root / "bad" / "outputs").exists())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=("dense", "spatial"))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with rv64.Session(env, build_timeout_s=420) as session:
        for key in ("dense", "spatial"):
            if args.case is None or args.case == key:
                with TemporaryDirectory(dir=env.build) as root:
                    run_case(unittest.TestCase(), Path(root), env, session, key == "spatial")
