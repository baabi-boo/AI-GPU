# SPDX-License-Identifier: Apache-2.0
"""Opt-in end-to-end tuning against a read-only tile simulator and a private app cache."""

import argparse
import json
from pathlib import Path
import tempfile
import unittest

from aigpu_cc import InvalidIR, Tensor, rv64, tile
from aigpu_cc.rv64.experiment import Budget, Design, sweep
from aigpu_cc.rv64.tune import MANIFEST, tune, verify_measurement
from test_rv64 import projection


def check(case, env, root):
    graph, inputs = projection()
    base = rv64.Options(tiling=tile.TilePolicy(), max_blocks=2)
    candidates = sweep(base, widths=(8, 16))
    design = Design(graph, candidates, Budget(compile_count=2, repetitions=2))
    cache = rv64.Cache(root / "cache", env)
    report_path = root / "measured"
    with rv64.Session(env, build_timeout_s=180) as session:
        report = tune(design, inputs, cache, session, report_path, timeout_s=180)
        case.assertEqual(len(cache.inventory().entries), 2)
        case.assertEqual(len(report.ordered), 2)
        case.assertLessEqual(report.ordered[0].ranking, report.ordered[1].ranking)
        case.assertTrue(all(r.exact == r.outputs for m in report.ordered for r in m.samples))
        selected = report.load()
        case.assertEqual(selected.plan.options, candidates[report.best.index])
        case.assertEqual(selected, cache.compile(graph, selected.plan.options, require_cached=True,
                                                expected_sha256=selected.digest()).module)
        checked = verify_measurement(design, inputs, report_path, expected_sha256=report.digest())
        case.assertEqual(checked, report)
        again = session.run(selected, inputs)
        case.assertEqual(again.outputs["out"].data, bytes([7, 8, 8, 8] * 3))
        case.assertEqual(len(report.best.cycles), 2)
        print(json.dumps(report.summary()), flush=True)
        with case.assertRaises(FileExistsError):
            tune(design, inputs, cache, session, report_path)
        with case.assertRaisesRegex(InvalidIR, "digest"):
            verify_measurement(design, inputs, report_path, expected_sha256="a" * 64)
        wrong = dict(inputs)
        wrong["a"] = Tensor.splat(inputs["a"].type, 3)
        with case.assertRaisesRegex(InvalidIR, "arena"):
            verify_measurement(design, wrong, report_path)
        manifest = report_path / MANIFEST
        record = json.loads(manifest.read_bytes())
        record["best"] = report.ordered[1].index
        manifest.write_text(json.dumps(record))
        with case.assertRaisesRegex(InvalidIR, "differs from checked"):
            verify_measurement(design, inputs, report_path)
        manifest.write_bytes(report.serialize())
        (report_path / "unexpected").touch()
        with case.assertRaisesRegex(InvalidIR, "unexpected measurement"):
            verify_measurement(design, inputs, report_path)
        wider = Design(graph, sweep(base, widths=(8, 16, 32)))
        with case.assertRaises(rv64.CacheMiss):
            tune(wider, inputs, cache, session, root / "partial", require_cached=True)
        case.assertFalse((root / "partial" / MANIFEST).exists())
        print("measurement replay, cache enforcement and corruption controls passed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", default=Path.cwd(), type=Path)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    with tempfile.TemporaryDirectory(dir=env.build) as temp:
        check(unittest.TestCase(), env, Path(temp))


if __name__ == "__main__":
    main()
