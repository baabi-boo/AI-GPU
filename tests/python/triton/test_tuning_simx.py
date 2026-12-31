# SPDX-License-Identifier: Apache-2.0
"""Exercise measured JIT races, exact replay and deployment on a configured SimX tile."""

from __future__ import annotations

import argparse
import contextlib
from dataclasses import replace
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from aigpu_cc import InvalidIR, rv64
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.passes import CapacityError
import aigpu_triton as gpu
from aigpu_triton import tuning as t
from aigpu_triton.tuning import cli
from test_examples import counts, grid, histogram, matmul, product, saxpy


def command(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        status = cli.main(list(map(str, args)))
    if status:
        raise AssertionError(f"command failed with {status} {args}")
    return json.loads(out.getvalue())


def show(study):
    brief = study.summary()
    print(json.dumps({k: brief[k] for k in (
        "study_sha256", "runs", "selected", "finalists", "winner", "sites", "warmups",
        "simx_max_core_mcycle", "simx_sum_minstret",
    )}), flush=True)


def matrix(case, device, root):
    choices = [
        gpu.Config(num_warps=2, max_blocks=2, backend="shared"),
        gpu.Config(num_warps=2, max_blocks=2, backend="wmma", staging="both", producers=1),
    ]
    policy = t.Policy(t.Budget(builds=2, repetitions=1))
    tuned = gpu.autotune(choices, ["M", "N", "K"], policy=policy)(matmul)
    args, gold = product(m=7, n=8, k=11)
    args[3].fill(-1)
    bound = tuned.bind(grid, *args)
    data = t.Case.snapshot(bound.design, bound.arguments, expected={"result": gold})
    corpus = t.Corpus(bound.design, [data])
    path = root / "matrix"
    study = t.measure(device, corpus, path, timeout_s=240)
    show(study)
    np.testing.assert_array_equal(args[3], -np.ones_like(gold))
    case.assertEqual(set(study.board.order), {0, 1})
    case.assertGreaterEqual(dict(study.image(1).inventory)["wmma"], 1)
    case.assertEqual(dict(study.image(0).inventory)["wmma"], 0)
    for image in study.modules:
        case.assertGreaterEqual(dict(image.inventory)["dxa"], 2)
    case.assertEqual(t.verify(corpus, path, expected_sha256=study.digest()).digest(), study.digest())
    checks = t.Contrast.compare(study, 0, 1)
    case.assertEqual(checks.pairs, checks.same_readbacks)
    case.assertEqual(checks.pairs, 1)
    case.assertGreater(len(study.profile(0, data).describe()["batches"]), 0)
    case.assertTrue(t.load_winner(device, study).cache_hit)
    analysis = t.Analysis.compute(study)
    case.assertEqual(analysis.choose().index, study.winner)
    case.assertTrue(analysis.frontier)
    case.assertEqual(len(analysis.eligible), 2)
    for objective in ("cycles", "tail", "instructions", "balanced"):
        result = t.Analysis.compute(study, objective=objective)
        case.assertGreater(len(result.describe()["points"]), 0)
        case.assertEqual(result.contrasts[0].objective, objective)
        case.assertGreaterEqual(result.agreement[0].relative_cost, 1)
    impossible = t.Analysis.compute(study, envelope=t.Envelope(max_cycles=1))
    with case.assertRaises(CapacityError):
        impossible.choose()
    smallest = min(image.image_bytes for image in study.modules)
    demand = t.Workload(study)
    with case.assertRaises(CapacityError):
        t.Portfolio.solve([demand], t.Storage(smallest-1))
    portfolio = t.Portfolio.solve([demand], t.Storage(smallest))
    table = t.DispatchTable.build(portfolio)
    case.assertEqual(table.nbytes, smallest)
    dispatch = table.dispatch(device, bound, writeback=True, expected={"result": gold})
    case.assertTrue(dispatch.report.copied)
    np.testing.assert_array_equal(args[3], gold)
    other = tuned.bind(grid, *product(m=7, n=8, k=12)[0])
    with case.assertRaises(t.MissingDecision):
        table.dispatch(device, other)
    stale = replace(table.entries[0], module_sha256="1"*64)
    with case.assertRaises(InvalidIR):
        stale.load(device, bound.design)
    # Measurements include all runner receipts, not only the winner.
    target = path / "variant-00/run-000/metrics.bin"
    original = target.read_bytes()
    target.write_bytes(original[:-1] + bytes((original[-1] ^ 1,)))
    with case.assertRaises(InvalidIR):
        t.verify(corpus, path)
    target.write_bytes(original)
    manifest = path / "study.json"
    original = manifest.read_bytes()
    record = decode_json(original)
    record["scores"]["observations"][0]["simx_sum_minstret"] += 1
    manifest.write_bytes(encode_json(record))
    with case.assertRaisesRegex(InvalidIR, "differs"):
        t.verify(corpus, path)
    manifest.write_bytes(original)
    (path / "variant-00/unknown").touch()
    with case.assertRaisesRegex(InvalidIR, "unexpected"):
        t.verify(corpus, path)


def atomic(case, device, root):
    choices = [gpu.Config({"width": 8}, num_warps=1), gpu.Config({"width": 16}, num_warps=2)]
    policy = t.Policy(t.Budget(builds=2, warmups=1, repetitions=2), t.Race(cuts=(1,)))
    tuned = gpu.autotune(choices, ["count"], policy=policy)(histogram)
    store = t.Store(root / "signatures")
    launcher = tuned[lambda m: (gpu.cdiv(m["count"], m["width"]),)]

    def arguments(seed):
        params, (total, previous) = counts(seed, 5, 14)
        return params, {"initial": total, "previous": np.array(previous, dtype=np.int32)}

    def launch(seed, **kwargs):
        args, expected = arguments(seed)
        backend = gpu.Tune(device, store, reuse="signature", timeout_s=240,
                           expected=expected, writeback=True, **kwargs)
        report = launcher(*args, bins=5, count=14, launch=backend)
        case.assertTrue(report.final.report.copied)
        np.testing.assert_array_equal(args[0], expected["initial"])
        np.testing.assert_array_equal(args[2], expected["previous"])
        case.assertEqual(report.outputs, report.final.report.outputs)
        case.assertEqual(report.config, report.decision.study.config)
        case.assertEqual(report.profile.describe()["simx_total_instructions"],
                         report.final.report.result.metrics.describe()["sum_minstret"])
        return report

    with case.assertRaises(t.MissingDecision):
        launch(13, require_measured=True)
    first = launch(81)
    case.assertFalse(first.decision.hit)
    study = first.decision.study
    show(study)
    case.assertEqual(study.summary()["warmups"], 2)
    second = launch(82, require_measured=True, expected_sha256=study.digest())
    case.assertTrue(second.decision.hit)
    case.assertFalse(second.decision.same_cases)
    case.assertEqual(second.decision.study.digest(), study.digest())
    case.assertTrue(second.describe()["decision"]["hit"])
    case.assertEqual(store.inventory().entries[0].study_sha256, study.digest())
    case.assertEqual(command("inventory", store.directory)["nbytes"], store.inventory().nbytes)
    audited = command("audit", store.directory, first.decision.key, "--sha256", study.digest())
    case.assertEqual(audited["study_sha256"], study.digest())
    with case.assertRaisesRegex(InvalidIR, "digest"):
        launch(81, expected_sha256="0"*64)
    args, expected = arguments(81)
    before = args[0].copy()
    expected["initial"][:] = 0
    backend = gpu.Tune(device, store, reuse="signature", expected=expected, writeback=True)
    with case.assertRaises(t.Disagreement):
        launcher(*args, bins=5, count=14, launch=backend)
    np.testing.assert_array_equal(args[0], before)
    np.testing.assert_array_equal(args[2], np.zeros_like(args[2]))
    marker = study.directory / "study.json"
    marker.write_bytes(marker.read_bytes() + b" ")
    with case.assertRaisesRegex(InvalidIR, "digest"):
        launch(81)


def design_files(root):
    source, request = root / "vec.py", root / "space.json"
    source.write_text(saxpy.source.code)
    configs = [t.Config({"BLOCK": 8}, num_warps=1), t.Config({"BLOCK": 16}, num_warps=2)]
    policy = t.Policy(t.Budget(builds=2, repetitions=2), t.Race(cuts=(1,)))
    kernel = gpu.autotune(configs, ["alpha"], policy=policy)(saxpy)
    x = np.arange(13, dtype=np.float32)
    bound = kernel.bind(lambda m: (gpu.cdiv(m["count"], m["BLOCK"]),),
                        x, x.copy(), np.empty_like(x), 3, len(x))
    bound.design.request.write(request)
    design = t.read_design(source, request)
    jobs = []
    for i, alpha in enumerate((3., 7.)):
        name = f"workload_{i}"
        values = {**bound.arguments, "alpha": alpha}
        ex = {"result": x * (alpha+1)}
        data = t.Case.snapshot(design, values, expected=ex)
        inputs, expected = f"input-{i}", f"expected-{i}"
        write_checkpoint(root / inputs, data.inputs).verify()
        write_checkpoint(root / expected, data.expected).verify()
        jobs.append({
            "name": name, "weight": 3-i, "source": source.name, "request": request.name,
            "cases": [{"name": "main", "inputs": inputs, "expected": expected}],
        })
    path = root / "campaign.json"
    path.write_bytes(encode_json({
        "format": "aigpu.jit.campaign.v1", "storage": {"max_bytes": 1 << 20},
        "jobs": jobs, "quota": {"builds": 4, "invocations": 8},
    }))
    return source, request, path


def multi(case, device, root):
    files = root / "commands"
    files.mkdir()
    source, request, declaration = design_files(files)
    campaign = t.Campaign.read(declaration)
    path = root / "campaign-result"
    outcome = campaign.measure(device, path, timeout_s=300)
    for study in outcome.studies:
        show(study)
    verified = campaign.verify(path, expected_sha256=outcome.digest())
    case.assertEqual(verified.digest(), outcome.digest())
    case.assertEqual(verified.table.digest(), outcome.table.digest())
    case.assertEqual(len(outcome.table.entries), 2)
    case.assertEqual(outcome.table.nbytes, sum(outcome.table.images.values()))
    job = campaign.jobs[0]
    study = outcome.studies[0]
    design = job.corpus.design
    sample = job.corpus.cases[0]
    deployed = path / "deployment"
    table = t.DispatchTable.read(deployed / "dispatch.json", expected_sha256=outcome.table.digest())
    application = t.run_application(device, table, design, sample, root / "app", timeout_s=240)
    replay = t.verify_application(table, design, sample, root / "app",
                                  expected_sha256=application.digest())
    case.assertEqual(replay.digest(), application.digest())
    case.assertEqual(replay.outputs, sample.expected)
    drift = replay.drift(study, job.corpus, 0)
    case.assertEqual(drift.rounds, design.policy.budget.repetitions)
    case.assertEqual(drift.describe()["cycles"], application.cycles)
    with case.assertRaisesRegex(InvalidIR, "different study"):
        replay.drift(outcome.studies[1], campaign.jobs[1].corpus, 0)
    with case.assertRaisesRegex(InvalidIR, "digest"):
        t.verify_application(table, design, sample, root / "app", expected_sha256="0"*64)
    with case.assertRaisesRegex(InvalidIR, "digest"):
        t.DispatchTable.read(deployed / "dispatch.json", expected_sha256="f"*64)
    # An exact store does not retain a separate calibration archive.
    exact = t.Store(root / "exact")
    result = exact.resolve(device, job.corpus, require_cached=True)
    case.assertFalse(result.hit)
    case.assertFalse((result.study.directory.parent / "calibration").exists())
    hit = exact.resolve(device, job.corpus, require_measured=True)
    case.assertTrue(hit.same_cases and hit.hit)
    with case.assertRaisesRegex(InvalidIR, "original"):
        exact.audit(hit.key)
    checked = exact.audit(hit.key, corpus=job.corpus, target=device.environment)
    case.assertEqual(checked.digest(), hit.study.digest())
    archive = root / "exact-payload"
    t.save_calibration(job.corpus, archive)
    audited = command("audit", exact.directory, hit.key, "--calibration", archive)
    case.assertEqual(audited["study_sha256"], hit.study.digest())
    with case.assertRaises(t.MissingDecision):
        exact.resolve(device, campaign.jobs[1].corpus, require_measured=True)
    with case.assertRaises(CapacityError):
        t.Store(exact.directory, max_entries=1).resolve(device, campaign.jobs[1].corpus)
    # Offline commands use the original calibration checkpoint for replay.
    checkpoints = ("--inputs", files / "input-0", "--expected", files / "expected-0")
    verify_args = ("--sha256", study.digest(), *checkpoints)
    summary = command("verify", study.directory, *verify_args)
    case.assertEqual(summary["winner"], study.winner)
    report = command("analyze", study.directory, *verify_args, "--objective", "balanced")
    case.assertEqual(report["objective"], "balanced")
    case.assertEqual(report["study_sha256"], study.digest())
    pair = command("compare", study.directory, 0, 1, *verify_args)
    case.assertEqual(pair["same_readbacks"], pair["pairs"])
    with patch.object(rv64.Module, "read", wraps=rv64.Module.read) as reader:
        trace = command("profile", study.directory, 0, *verify_args, "--format", "trace",
                        "--timeout", 237)
    # Reopening the requested trial must honor the same deadline as study validation.
    case.assertEqual(reader.call_count, len(study.modules) + 1)
    for call in reader.call_args_list:
        case.assertEqual(call.kwargs.get("timeout_s"), 237)
    case.assertTrue(trace["traceEvents"])
    table_args = (deployed / "dispatch.json", "--table-sha256", table.digest())
    description = command("table", *table_args, "--audit", deployed)
    case.assertEqual(description["audit"]["verified_bytes"], table.nbytes)
    receipt = command("verify-run", source, request, *table_args, root / "app", *checkpoints)
    case.assertEqual(receipt["application_sha256"], application.digest())
    checked = command("verify-campaign", declaration, path, "--sha256", outcome.digest())
    case.assertEqual(checked["dispatch_sha256"], table.digest())
    # A damaged transport payload is never used for native dispatch.
    first = next(deployed.glob("*.vxbin"))
    first.write_bytes(b"")
    with case.assertRaises((InvalidIR, OSError)):
        table.audit(deployed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with TemporaryDirectory(dir=env.build) as tmp:
        root = Path(tmp)
        with gpu.SimX(env, cache=root / "cache", build_timeout_s=300) as device:
            matrix(case, device, root)
            atomic(case, device, root)
            multi(case, device, root)
    print("Measured races, persistent reuse, exact deployment and replay passed", flush=True)


if __name__ == "__main__":
    main()
