# SPDX-License-Identifier: Apache-2.0
"""Compare measured WMMA, WGMMA SS and WGMMA RS for a DSL projection."""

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
from test_wgmma_schedule import application


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as temp:
        root = Path(temp)
        bound, arguments, expected, corpus = application()
        with gpu.SimX(env, cache=root / "cache", build_timeout_s=180) as session:
            path = root / "experiments"
            study = tuning.measure(session, corpus, path, timeout_s=240)
            reopened = tuning.verify(corpus, path, expected_sha256=study.digest(), timeout_s=240)
            case.assertEqual(reopened.digest(), study.digest())
            case.assertEqual(set(study.board.order), {0, 1, 2})
            baseline = dict(study.image(0).inventory)
            case.assertGreaterEqual(baseline["wmma"], 2)
            case.assertNotIn("wgmma", baseline)
            observations = []
            sample = corpus.cases[0]
            for ordinal, item in enumerate(study.board.observations):
                index = item.trial.index
                if index == 0:
                    continue
                compare = tuning.Contrast.compare(study, 0, index)
                case.assertEqual(compare.same_readbacks, 1)
                inventory = dict(study.image(index).inventory)
                case.assertGreaterEqual(inventory["wgmma"], 2)
                case.assertEqual(inventory["wmma"], 0)
                profile = reopened.profile(ordinal, sample, timeout_s=180)
                policy = profile.module.plan.options.wgmma
                case.assertEqual(policy.accumulators, 8*index)
                path_to_run = path / variant_name(index) / item.trial.location
                checked = rv64.verify_tfr_run(profile.module, sample.inputs, path_to_run,
                                              expected_sha256=item.run_sha256)
                case.assertEqual(profile.result, checked.result)
                outputs = bound.design.compile(index).outputs(checked.result.outputs)
                np.testing.assert_array_equal(outputs["result"].array(), expected)
                np.testing.assert_array_equal(arguments[3], np.full_like(expected, -1))
                observations.append({
                    "candidate": index,
                    "accumulators": policy.accumulators,
                    "a_source": policy.left.value,
                    "linked_sites": inventory["wgmma"],
                    "replayed_issues": checked.reference.issued,
                    "sum_minstret": item.instructions,
                    "max_mcycle": item.cycles,
                })
            case.assertEqual(len(observations), 2)
            case.assertTrue(tuning.load_winner(session, reopened).cache_hit)
            print(json.dumps({"winner": study.winner, "wgmma": observations}), flush=True)


if __name__ == "__main__":
    main()
