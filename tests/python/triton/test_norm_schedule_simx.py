# SPDX-License-Identifier: Apache-2.0
"""Exercise affine row quantization through the measured RV64 JIT on SimX."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import aigpu_triton as gpu
from aigpu_triton import tuning
from aigpu_triton.tuning.study import variant_name
from aigpu_cc import norm, rv64
from test_norm_schedule import application, residual_pack


def packed(check, session):
    """A multi-axis normalized row with an affine parameter at a nonzero address."""
    x = np.random.default_rng(732).normal(size=(3, 2, 15)).astype("f4")
    gain = np.linspace(-1., 2., 31, dtype="f4")
    codes = np.zeros((3, 2, 8), "u1")
    scales = np.zeros((3, 2, 1), "u1")
    arguments = x, gain, codes, scales
    expected = x, gain, codes.copy(), scales.copy()
    residual_pack[3](*expected, launch=gpu.Reference(writeback=True))
    config = gpu.Config(num_warps=2, backend="norm", row_warps=2, norm_order="tree", norm_cache="both")
    variant = residual_pack.compile(3, *arguments)
    opts = config.options(variant)
    compiled = session.compile(variant, opts)
    module = compiled.module
    feeds = dict(zip(("x", "weight", "values", "scales"), arguments))
    actual = session.run(compiled, feeds, timeout_s=240)
    replay = rv64.replay_scheduled(module.plan, variant.inputs(feeds))
    check.assertEqual(actual.result.outputs, replay.outputs)
    program = next(stage.norm for stage in module.plan.stages if stage.norm)
    check.assertIs(program.problem.output, norm.Output.DYNAMIC)
    check.assertEqual(program.problem.lines, 2)
    check.assertEqual(program.problem.rows, 3)
    np.testing.assert_array_equal(actual.outputs["values"].array(), expected[2])
    np.testing.assert_array_equal(actual.outputs["scales"].array(), expected[3])
    print(json.dumps(replay.describe()), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    check = unittest.TestCase()
    app, arguments, expected, corpus = application()
    sample = corpus.cases[0]
    with TemporaryDirectory(dir=env.build) as temp:
        root = Path(temp)
        with gpu.SimX(env, cache=root / "cache", build_timeout_s=240) as session:
            directory = root / "trials"
            study = tuning.measure(session, corpus, directory, timeout_s=240)
            saved = tuning.verify(corpus, directory, expected_sha256=study.digest(), timeout_s=240)
            check.assertEqual(study.digest(), saved.digest())
            check.assertEqual(set(saved.board.order), {0, 1})
            measured = []
            for i, item in enumerate(study.board.observations):
                index = item.trial.index
                profile = saved.profile(i, sample, timeout_s=180)
                module = profile.module
                run = directory / variant_name(index) / item.trial.location
                verified = rv64.verify_scheduled_run(module, sample.inputs, run,
                                                     expected_sha256=item.run_sha256)
                check.assertEqual(verified.result, profile.result)
                variant = app.design.compile(index)
                output = variant.outputs(verified.result.outputs)["result"]
                np.testing.assert_array_equal(output.array(), expected)
                np.testing.assert_array_equal(arguments[5], np.full_like(expected, -1))
                sites = dict(study.image(index).inventory)["butterfly"]
                check.assertGreaterEqual(sites, 6)
                schedule = next(s.norm for s in module.plan.stages if s.norm)
                p = schedule.problem
                check.assertTrue(p.residual)
                check.assertEqual(p.warps, index+1)
                check.assertEqual(p.algorithm, verified.reference.normalization[0].algorithm)
                measured.append({
                    "schedule": index, "butterfly_sites": sites, "warps_per_row": p.warps,
                    "algorithm": p.algorithm.value, "logical_requests": norm.counts(schedule).total,
                    "sum_minstret": item.instructions, "max_mcycle": item.cycles,
                })
            check.assertEqual(len(measured), 2)
            check.assertTrue(tuning.load_winner(session, saved).cache_hit)
            print(json.dumps({"winner": saved.winner, "observations": measured}), flush=True)
            packed(check, session)


if __name__ == "__main__":
    main()
