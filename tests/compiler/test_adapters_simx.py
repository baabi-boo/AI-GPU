# SPDX-License-Identifier: Apache-2.0
"""Opt-in low-rank fine tuning, RV64 materialization and cross-model comparison."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import Builder, Tensor, adapters as a, autodiff as ad, rv64, simt, training as tr


def example():
    b = Builder("adapt")
    x = b.input("x", (2, 2), "fp16")
    w = b.input("base", (2, 2), "fp16")
    target = b.input("target", (2, 2))
    y = b.op("matmul", x, w, transpose_b=True, name="projection")
    loss = tr.regression(b, y, target, name="loss")
    graph = b.finish(y, loss)
    spec = a.Target(w, 1, precision="base")
    plan = a.Plan(graph, a.Recipe([spec]), {w: Tensor.splat(b.type(w), 0.)})
    layer = plan.layer(w)
    bank = plan.bind({layer.a: Tensor.from_array([[.5, -.5]], plan.parameters[layer.a]),
                      layer.b: Tensor.splat(plan.parameters[layer.b], 0.)})
    data = {x: Tensor.from_array([[1., 0.], [0., 1.]], b.type(x)),
            target: Tensor.from_array([[1., -1.], [-1., 1.]], b.type(target))}
    optimizer = tr.Recipe(loss, [tr.Group(tuple(plan.parameters), tr.Schedule(.25))],
                          policy=ad.Policy(low_precision_products=True))
    return plan, bank, data, plan.program(optimizer)


def run(t, root, env):
    plan, bank, data, program = example()
    options = rv64.Options(block=8, max_blocks=1, wmma=simt.WarpPolicy(staging="direct"))
    tolerance = rv64.Tolerance(rtol=1.e-5, atol=1.e-6)
    module = rv64.compile_native(program.graph, env, options, timeout_s=420)
    stages = sum(s.wmma is not None for s in module.plan.stages)
    t.assertGreaterEqual(stages, 4)
    state = bank.initial(program)
    stream = [data]*2
    with rv64.Session(env, build_timeout_s=300) as session:
        executor = tr.Native(module, session, compare=tolerance)
        training = tr.train(program, state, stream, executor, root / "training")
        tr.Criteria(min_updates=2, max_skips=0, min_loss_drop=.05).check(training.progress).require()
    verified = tr.replay(program, state, stream, root / "training", expected_sha256=training.digest,
                         module=module, compare=tolerance)
    t.assertEqual(training.state, verified.state)
    tuned = a.Bank.from_state(plan, program, verified.state)
    tuned.write(root / "factors")
    loaded = plan.read(root / "factors", expected_sha256=tuned.digest)
    t.assertNotEqual(bank.digest, loaded.digest)
    audit = a.run_native(loaded, data, env, root / "audit", options=options, timeout_s=420,
                         oracle=tolerance, tolerance=rv64.Tolerance(atol=.001))
    reopened = a.replay_native(loaded, data, root / "audit", expected_sha256=audit.digest,
                               timeout_s=420, oracle=tolerance, tolerance=rv64.Tolerance(atol=.001))
    t.assertTrue(reopened.passed)
    t.assertEqual(audit, reopened)
    t.assertEqual([r.wmma_stages for r in reopened.executions], [1, 3, 1])
    print(json.dumps({
        "program_sha256": program.digest, "training_stages": len(module.plan.stages),
        "training_wmma_stages": stages, "progress": verified.progress.describe(),
        "adapter_sha256": tuned.digest, "native_audit_sha256": audit.digest,
        "native": [{"phase": r.phase, "stages": r.stages, "wmma_stages": r.wmma_stages,
                    "instructions": r.instructions, "cycles": r.final_cycles,
                    "maximum_absolute_finite": max(c.max_absolute_finite for c in r.checks)}
                   for r in reopened.executions],
        "merge_comparison": reopened.comparison.describe(),
    }, allow_nan=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=env.build) as temp:
        run(unittest.TestCase(), Path(temp), env)
