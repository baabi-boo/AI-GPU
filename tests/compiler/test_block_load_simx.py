# SPDX-License-Identifier: Apache-2.0
"""Opt-in live ABI, rank, tail, fault, DCR slot replacement and recovery tests."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from aigpu_cc import Tensor, rv64
from aigpu_cc.ir.dxa import Descriptor
from aigpu_cc.reference import evaluate
from test_block_load import mixed, pressure, ring_pressure


def check_abi(case, env):
    directory = Path(__file__).resolve().parent
    root = directory.parents[1]
    with tempfile.TemporaryDirectory(dir=env.build) as tmp:
        binary = Path(tmp, "abi")
        subprocess.run([
            "g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
            f"-I{env.build / 'sw'}", f"-I{root / 'sw/runtime/include'}", f"-I{root / 'sw/common'}",
            str(directory / "dxa_abi.cpp"), "-o", str(binary),
        ], cwd=tmp, check=True, timeout=60)
        output = subprocess.check_output([str(binary)], cwd=tmp, text=True, timeout=10)
    observed = [tuple(map(int, line.split())) for line in output.splitlines()]
    expected = []
    for width in (1, 2, 4, 8):
        for rank, slot in enumerate((0, 2, 8, 14, 15), 1):
            desc = Descriptor((13, 17, 4, 5, 7)[:rank], (128, 2304, 10000, 60000)[:rank-1],
                              (9, 5, 2, 3, 4)[:rank], width)
            writes = desc.encode((1 << 40) + 64, slot)
            expected.extend((w.address, w.value) for w in writes)
    case.assertEqual(observed, expected)
    print(json.dumps({"host_program_Nd_registers": len(expected)}))


def check_run(case, session, module, supplied, direct):
    result = session.run(module, supplied, timeout_s=240)
    case.assertEqual(result.outputs, direct)
    case.assertEqual(result.progress.failures, 0)
    profile = rv64.Profile(module, result).describe()
    entries = [entry for batch in profile["batches"] for entry in batch["entries"]]
    case.assertEqual(len(entries), len(module.plan.stages))
    case.assertTrue(all(entry["static_dxa"] for entry in entries))
    case.assertTrue(all(entry["dxa"]["expected_instruction"] == site["word"]
                        for entry in entries for site in entry["static_dxa"]))
    print(json.dumps({
        "kernel": module.plan.graph.name,
        "mode": module.plan.options.mode,
        "verified_outputs": len(direct),
        "dcr_writes": sum(entry["dxa"]["dcr_writes"] for entry in entries),
        "issue_sites": sum(len(entry["static_dxa"]) for entry in entries),
        "instructions": profile["simx_total_instructions"],
        "threads": result.progress.threads,
    }), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = rv64.Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    check_abi(case, env)
    with rv64.Session(env, build_timeout_s=180) as session:
        graph, supplied, direct = mixed()
        opts = rv64.Options(block=24, max_blocks=2)
        module = rv64.compile_native(graph, env, opts, timeout_s=240)
        check_run(case, session, module, supplied, direct)
        bad = dict(supplied)
        bad["indices3"] = Tensor.splat(supplied["indices3"].type, -1)
        with case.assertRaises(rv64.DeviceError) as caught:
            session.run(module, bad, timeout_s=240)
        case.assertEqual(caught.exception.progress.first_fault.code, rv64.Fault.INDEX_BOUNDS)
        case.assertEqual(caught.exception.progress.failures, 48)
        check_run(case, session, module, supplied, direct)
        graph, supplied = pressure()
        opts = rv64.Options(block=8, schedules=("source",), mode="serial")
        module = rv64.compile_native(graph, env, opts, timeout_s=240)
        check_run(case, session, module, supplied, evaluate(graph, supplied))
        for ranks, mode in (([5]*44 + [2], "grouped"), ([5]*48, "serial")):
            graph, supplied = ring_pressure(ranks)
            opts = rv64.Options(block=8, mode=mode)
            module = rv64.compile_native(graph, env, opts, timeout_s=240)
            check_run(case, session, module, supplied, evaluate(graph, supplied))


if __name__ == "__main__":
    main()
