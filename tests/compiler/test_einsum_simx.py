# SPDX-License-Identifier: Apache-2.0
"""Opt-in compiler and SimX checks against exact contractions and adjoints."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_cc import InvalidIR, autodiff as ad, rv64, simt, TensorType as T, Tensor
from aigpu_cc.passes import einsum as es


def examples():
    matrices = es.Equation("bhqd,bhkd->bhqk", [T((2,2,3,5), "fp16"), T((1,2,4,5), "fp16", "column")])
    chain = es.Equation("abc,bd,ce,def->af", [T((2,3,4), "bf16"), T((3,5), "fp32"), T((4,2), "fp16"), T((5,2,3), "fp16")])
    repeated = es.Equation("i...ji,i...j,bj->ib", [T((3,2,4,3), "fp16", "column"), T((3,1,4), "fp32"), T((2,4), "bf16")])
    warp = simt.WarpPolicy(staging="both", slots=2)
    yield "batched", matrices, rv64.Options(block=8, max_blocks=1, wmma=warp)
    yield "chain", chain, rv64.Options(block=16, max_blocks=1)
    yield "diagonal", repeated, rv64.Options(block=8, max_blocks=1)


def sample(equation):
    rng = np.random.default_rng(593)

    def value(spec):
        return Tensor.from_array(rng.integers(-4, 5, spec.shape)/4., spec)

    return es.Case(equation, *(value(t.type) for t in equation.terms), seed=value(equation.output.type))


def invoke(test, environment, session, root, tag, equation, options):
    plan = es.Plan(equation)
    case = sample(equation)
    policy = ad.Policy(low_precision_products=bool(options.wmma))
    program = es.Program(plan, gradients=True, differentiation=policy)
    inputs = program.feed(case)
    reference = program.interpret(case)
    test.assertTrue(program.check(case, reference).exact)
    module = rv64.compile_native(program.graph, environment, options, timeout_s=420)
    wmma = sum(bool(stage.wmma) for stage in module.plan.stages)
    test.assertEqual(wmma, 3 if options.wmma else 0)
    linked = sum(len(t.matrix_sites) for t in module.inventories)
    test.assertGreaterEqual(linked, wmma)
    result = session.run(module, inputs, root/tag, timeout_s=420)
    tolerance = rv64.Tolerance(atol=1.e-30)
    agreement = program.check(case, result.outputs, tolerance).require()
    test.assertEqual(len(agreement.comparisons), 1+len(equation.terms))
    replay = rv64.verify_run(module, inputs, root/tag, tolerance=tolerance, expected_sha256=result.digest())
    test.assertEqual(result.digest(), replay.result.digest())
    metrics = rv64.Profile(module, result).describe()
    print(json.dumps({
        "case": tag, "path": plan.winner.path, "path_sha256": plan.digest(),
        "stages": len(module.plan.stages), "wmma": wmma, "linked_matrix_sites": linked,
        "outputs": len(agreement.comparisons), "exact": sum(item.exact for item in agreement.comparisons),
        "max_error": max(item.max_absolute_finite for item in agreement.comparisons),
        "instructions": metrics["simx_total_instructions"], "cycles": metrics["simx_max_final_cycles"],
    }), flush=True)


def measurement(test, environment, session, root):
    _, equation, options = list(examples())[1]
    plan = es.Plan(equation)
    case = sample(equation)
    test.assertEqual(len(plan.frontier), 2)
    experiment = es.Benchmark(plan, gradients=True, options=options, repetitions=2)
    store = rv64.Cache(root/"builds", environment)
    archive = root/"run"
    measured = experiment.measure(case, archive, store, session, timeout_s=420)
    test.assertEqual(len(measured.accepted), 2)
    test.assertEqual(len({item.order for item in measured.measurements}), 2)
    with test.assertRaisesRegex(InvalidIR, "supplied digest"):
        experiment.replay(case, archive, expected_sha256="0"*64, timeout_s=420)
    checked = experiment.replay(case, archive, expected_sha256=measured.digest(), timeout_s=420)
    test.assertEqual(checked.digest(), measured.digest())
    test.assertEqual(checked.load(timeout_s=420).digest(), measured.best.module_sha256)
    extra = archive/"stray"
    extra.touch()
    with test.assertRaisesRegex(InvalidIR, "unexpected measurement member"):
        experiment.replay(case, archive, timeout_s=420)
    extra.unlink()
    with (archive/"contractions.json").open("ab") as stream:
        stream.write(b" ")
    with test.assertRaisesRegex(InvalidIR, "match replay"):
        experiment.replay(case, archive, timeout_s=420)
    print(json.dumps({
        "case": "paths", "winner": checked.best.variant.choice,
        "measurements": [item.order for item in measured.measurements],
        "invocations": experiment.describe()["invocations"],
        "report_sha256": checked.digest(),
    }), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--case", choices=tuple(name for name, _, _ in examples())+("paths",))
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    test = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as root, rv64.Session(env, build_timeout_s=420) as session:
        for tag, equation, options in examples():
            if not args.case or args.case == tag:
                invoke(test, env, session, Path(root), tag, equation, options)
        if not args.case or args.case == "paths":
            measurement(test, env, session, Path(root))


if __name__ == "__main__":
    main()
