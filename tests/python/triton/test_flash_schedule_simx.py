# SPDX-License-Identifier: Apache-2.0
"""Opt-in online GQA JIT tuning and artifact verification on the RV64 SimX tile."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import aigpu_triton as gpu
from aigpu_triton import tuning
from aigpu_triton.tuning.study import variant_name
from aigpu_cc import rv64
from test_flash_schedule import application


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    bound, arguments, expected, corpus = application()
    sample = corpus.cases[0]
    with TemporaryDirectory(dir=env.build) as temp:
        root = Path(temp)
        with gpu.SimX(env, cache=root / "cache", build_timeout_s=210) as session:
            directory = root / "trials"
            study = tuning.measure(session, corpus, directory, timeout_s=240)
            saved = tuning.verify(corpus, directory, expected_sha256=study.digest(), timeout_s=240)
            case.assertEqual(study.digest(), saved.digest())
            case.assertEqual(set(saved.board.order), {0, 1})
            measured = []
            for i, item in enumerate(study.board.observations):
                index = item.trial.index
                profile = saved.profile(i, sample, timeout_s=180)
                module = profile.module
                run = directory / variant_name(index) / item.trial.location
                checked = rv64.verify_flash_run(module, sample.inputs, run,
                                                expected_sha256=item.run_sha256)
                case.assertEqual(checked.result, profile.result)
                compiled = bound.design.compile(index)
                observed = compiled.outputs(checked.result.outputs)["result"]
                np.testing.assert_allclose(observed.array(), expected, rtol=2e-5, atol=1e-6)
                np.testing.assert_array_equal(arguments[4], np.full_like(expected, -1.))
                sites = dict(study.image(index).inventory)["butterfly"]
                case.assertGreaterEqual(sites, 3)
                program = next(s.flash for s in module.plan.stages if s.flash)
                case.assertEqual(program.storage.slots, 2*index+1)
                case.assertEqual(program.grid.dot_count, checked.reference.attention[0].receipt.scores)
                measured.append({
                    "schedule": index, "butterfly_sites": sites,
                    "scores": program.grid.dot_count, "slots": program.storage.slots,
                    "sum_minstret": item.instructions, "max_mcycle": item.cycles,
                })
            case.assertEqual(len(measured), 2)
            case.assertTrue(tuning.load_winner(session, saved).cache_hit)
            print(json.dumps({"winner": saved.winner, "observations": measured}), flush=True)


if __name__ == "__main__":
    main()
