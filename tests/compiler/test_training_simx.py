# SPDX-License-Identifier: Apache-2.0
"""Opt-in B2 SimX training, mixed weights, skipped windows and mid-window checkpoint resume."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import Builder, Tensor, autodiff as ad, rv64, simt, training as tr


def fit():
    b = Builder("learn")
    x = b.input("samples", (2, 2), "fp16")
    w = b.input("weights", (2, 1), "fp16")
    y = b.input("target", (2, 1))
    penalty = b.input("penalty", ())
    prediction = b.op("matmul", x, w, name="prediction")
    residual = b.op("sub", prediction, y)
    error = b.op("mean", b.op("square", residual))
    loss = b.op("add", error, penalty, name="loss")
    group = tr.Group((w,), tr.Schedule(.125), tr.AdamW(.5, .75, .125, amsgrad=True))
    recipe = tr.Recipe(loss, [group], accumulation=2, clip_norm=.75,
                       scaling=tr.Scaling(8., 1., 32., 2), policy=ad.Policy(low_precision_products=True))
    program = tr.Program(b.finish(loss, prediction), recipe)
    state = program.initial({w: Tensor.splat(b.type(w), 0.)})
    batch = {
        x: Tensor.from_array([[1., .5], [.5, 1.]], b.type(x)),
        y: Tensor.from_array([[1.], [-1.]], b.type(y)),
        penalty: Tensor.splat(b.type(penalty), 0.),
    }
    return program, state, batch


def exercise(t, program, start, batch, execute, root):
    trainer = tr.Trainer(program, start)
    losses, observed = [], []
    for index in range(8):
        inputs = batch
        if index == 1:
            inputs = {**batch, "penalty": Tensor.splat(batch["penalty"].type, float("inf"))}
        before = trainer.state
        result = execute(trainer, inputs, index)
        observed.append(result)
        step = result.step
        if index == 1:
            t.assertIs(step.action, tr.Action.SKIPPED)
            t.assertEqual(step.state.parameters, start.parameters)
            t.assertEqual(step.state.clock.pending, 0)
            t.assertEqual(step.state.clock.scale, 4.)
        else:
            losses.append(step.loss)
            if index % 2:
                t.assertIs(step.action, tr.Action.APPLIED)
                t.assertNotEqual(step.state.parameters, before.parameters)
            else:
                t.assertIs(step.action, tr.Action.ACCUMULATED)
                t.assertEqual(step.state.parameters, before.parameters)
        if index == 2:
            dest = root / "checkpoint"
            trainer.state.write(dest, max_shard_bytes=8)
            restored = program.read(dest, expected_sha256=trainer.state.digest)
            t.assertEqual(trainer.state, restored)
            trainer = tr.Trainer(program, restored)
    t.assertLess(losses[-1], losses[0])
    t.assertEqual(trainer.state.clock, tr.Clock(8, 3, 1, 0, 1, 8.))
    return trainer.state, observed


def run(t, root, env):
    program, start, batch = fit()
    options = rv64.Options(block=8, max_blocks=1, wmma=simt.WarpPolicy(staging="direct"))
    module = rv64.compile_native(program.graph, env, options, timeout_s=420)
    t.assertEqual(sum(s.wmma is not None for s in module.plan.stages), 2)
    tolerance = rv64.Tolerance(rtol=1.e-5, atol=2.e-6)
    with rv64.Session(env, build_timeout_s=300) as session:
        executor = tr.Native(module, session, compare=tolerance, timeout_s=300)

        def execute(trainer, data, step):
            launch = root / f"step{step}"
            before = trainer.begin(data)
            observation = trainer.train(data, executor, directory=launch)
            offline = tr.Native.inspect(before, module, launch, expected_sha256=observation.result_sha256,
                                        compare=tolerance)
            t.assertEqual(observation, offline)
            t.assertTrue(observation.instructions and observation.launches and observation.checked)
            return observation

        state, history = exercise(t, program, start, batch, execute, root)
        chain = tr.train(program, state, [batch, batch], executor, root / "chain")
        tr.Criteria(max_absolute_error=2.e-6, require_boundary=True).check(chain.progress).require()
        t.assertEqual(chain.cost.launches, 2*len(module.plan.stages))
    replayed = tr.replay(program, state, [batch, batch], root / "chain",
                         expected_sha256=chain.digest, module=module, compare=tolerance)
    t.assertEqual(chain, replayed)
    print(json.dumps({
        "training_sha256": program.digest, "module_sha256": module.digest(),
        "stages": len(module.plan.stages), "wmma_stages": 2,
        "actions": [r.step.action.value for r in history],
        "losses": [r.step.describe()["loss"] for r in history],
        "max_absolute_finite": max(r.max_error for r in history),
        "state": state.describe(), "sum_minstret": sum(r.instructions for r in history),
        "max_mcycle": max(r.final_cycles for r in history),
        "resumed_segment": replayed.describe(),
    }, allow_nan=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=env.build) as root:
        run(unittest.TestCase(), Path(root), env)


if __name__ == "__main__":
    main()
