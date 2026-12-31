# SPDX-License-Identifier: Apache-2.0
"""Opt-in measurement of hidden-band and column coverage on actual RV64 expert programs."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import rv64
import aigpu_triton as gpu
from aigpu_triton import tuning
from aigpu_triton.tuning.study import variant_name
from test_moe_schedule import application, compact, compressed


def tune(test, root, session):
    app, data, expected, corpus = application()
    folder = root / "expert-schedules"
    report = tuning.measure(session, corpus, folder, timeout_s=240)
    study = tuning.verify(corpus, folder, expected_sha256=report.digest(), timeout_s=240)
    test.assertEqual(set(study.board.order), {0, 1})
    items = []
    case = corpus.cases[0]
    for ordinal, observation in enumerate(study.board.observations):
        index = observation.trial.index
        profile = study.profile(ordinal, case, timeout_s=240)
        source = folder / variant_name(index) / observation.trial.location
        checked = rv64.verify_scheduled_run(profile.module, case.inputs, source,
                                            expected_sha256=observation.run_sha256)
        test.assertEqual(checked.result, profile.result)
        variant = app.design.compile(index)
        output = variant.outputs(checked.result.outputs)["result"].array()
        np.testing.assert_array_equal(output, expected)
        np.testing.assert_array_equal(data[6], -1000.)
        program = next(s.moe for s in profile.module.plan.stages if s.moe)
        receipt, = checked.reference.experts
        test.assertEqual(program.storage.cache_tokens, index == 1)
        test.assertEqual(receipt.receipt.products, program.cost.products)
        test.assertEqual(program.problem.tokens, 3)
        items.append({
            "variant": index, "hidden_tile": program.grid.hidden_tile,
            "columns": program.grid.columns, "cached_input": program.storage.cache_tokens,
            "stripes": program.grid.splits, "repeated_products": program.cost.repeated_products,
            "max_mcycle": observation.cycles, "sum_minstret": observation.instructions,
        })
    test.assertEqual(len(items), 2)
    test.assertTrue(tuning.load_winner(session, study).cache_hit)
    print(json.dumps({"winner": report.winner, "measurements": items}), flush=True)


def mapped(test, session):
    args, expected = compressed()
    variant = compact.compile(2, *args)
    candidate = gpu.Config(backend="moe", num_warps=2, hidden_tile=4, expert_columns=1)
    module = session.compile(variant, candidate.options(variant))
    inputs = dict(zip(("x", "up", "down", "mapping", "ids", "weights", "result"), args[:-1], strict=True))
    observed = session.run(module, inputs, timeout_s=240)
    program = next(s.moe for s in module.module.plan.stages if s.moe)
    test.assertEqual((program.problem.experts, program.problem.resident), (7, 2))
    test.assertEqual(program.problem.tokens, 4)
    replay = rv64.replay_scheduled(module.module.plan, variant.inputs(inputs))
    test.assertEqual(observed.result.outputs, replay.outputs)
    np.testing.assert_array_equal(observed.outputs["result"].array(), expected)
    print(json.dumps(replay.describe()), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    test = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as directory:
        root = Path(directory)
        with gpu.SimX(env, cache=root / "cache", build_timeout_s=240) as session:
            tune(test, root, session)
            mapped(test, session)


if __name__ == "__main__":
    main()
