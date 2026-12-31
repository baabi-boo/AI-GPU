# SPDX-License-Identifier: Apache-2.0
"""Opt-in live RV64 compiler integration. Invoke this file from a configured build root."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from aigpu_cc import Builder, InvalidIR, Tensor
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64 import (
    Cache, CacheMiss, DeviceError, Environment, Family, Fault, Mismatch, Module, Options,
    Profile, Session, Tolerance, compile_native, read_run, verify_run,
)
from aigpu_cc.rv64.audit import audit
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.elf import inspect_image
from aigpu_cc.rv64.metrics import decode_metrics, decode_progress
from aigpu_cc.rv64.process import Deadline
from aigpu_cc.shapes import Dim, ShapeTemplate

from test_rv64 import expanded, projection, suite


def corrupt(raw, offset):
    changed = bytearray(raw)
    changed[offset] ^= 1
    return bytes(changed)


def check_archive(t, root, module):
    path = root / "archive"
    module.write(path)
    t.assertEqual(module, Module.read(path, expected_sha256=module.digest()))
    with t.assertRaises(FileExistsError):
        module.write(path)
    with t.assertRaisesRegex(InvalidIR, "supplied digest"):
        Module.read(path, expected_sha256="0" * 64)
    with t.assertRaisesRegex(InvalidIR, "runtime|configuration|defines|compiler|flag"):
        changed = module.records.application.replace(b"-DWGMMA_RS", b"-DWGMMA_SS")
        replace(module.records, application=changed).verify(Deadline.after(30))
    for name in ("device.cpp", "records/model.stamp", "kernel.vxbin", "kernel.elf"):
        original = module.files[name]
        (path / name).write_bytes(corrupt(original, 0))
        with t.assertRaisesRegex(InvalidIR, "digest mismatch"):
            Module.read(path)
        (path / name).write_bytes(original)
    record = module.describe()
    record["content"]["plan"]["estimated_work"] += 1
    (path / "module.json").write_bytes(encode_json(record))
    with t.assertRaisesRegex(InvalidIR, "compiler plan"):
        Module.read(path)
    t.assertNotEqual(module.describe(), record)


def check_images(t, m):
    entries = tuple(e.name for e in m.image.entries)
    elf = m.files["kernel.elf"]
    packed = m.vxbin
    t.assertEqual(inspect_image(elf, packed, entries), m.image)
    for offset in (0, 4, 18, 24, 48, 54):
        with t.assertRaises(InvalidIR):
            inspect_image(corrupt(elf, offset), packed, entries)
    for offset in (0, 8, 16, -1, -12, -13, -20, -21, -23, -28):
        with t.assertRaises(InvalidIR):
            inspect_image(elf, corrupt(packed, offset), entries)
    with t.assertRaises(InvalidIR):
        inspect_image(elf, packed, entries[:-1])
    t.assertEqual((len(m.image.loader_bytes(packed)) - 12) % 8, 0)
    with t.assertRaises(InvalidIR):
        m.image.loader_bytes(packed[:-1])
    dump = m.files["kernel.dump"]
    first = f"{m.image.entry_points[0]:x}: ".encode("ascii")
    position = dump.index(first) + len(first)
    with t.assertRaisesRegex(InvalidIR, "disassembly"):
        audit(m.image, packed, corrupt(dump, position))
    with t.assertRaisesRegex(InvalidIR, "disassembly"):
        audit(m.image, packed, dump[:position])
    t.assertEqual(sum(e.size for e in m.image.entries), 4 * sum(s.instructions for s in m.inventories))


def check_transcript(t, path, module, supplied, result):
    t.assertEqual(read_run(module, supplied, path, expected_sha256=result.digest()), result)
    with t.assertRaises(InvalidIR):
        read_run(module, supplied, path, expected_sha256="0" * 64)
    supplied = dict(supplied)
    supplied["a"] = Tensor.splat(supplied["a"].type, 3)
    with t.assertRaisesRegex(InvalidIR, "arena"):
        read_run(module, supplied, path)
    data = (path / "metrics.bin").read_bytes()
    for offset in (0, 4, 8, 12, 16, 20, 24, 28, 32, 56, 64, 72, 76):
        with t.assertRaises(InvalidIR):
            decode_metrics(module.plan, module.image, corrupt(data, offset))
    done = (path / "done.bin").read_bytes()
    for offset in (0, 3, 6, 8, 12, -1):
        with t.assertRaises(InvalidIR):
            decode_progress(module.plan, corrupt(done, offset))
    report = result.describe()
    changed = corrupt((path / "outputs/out.bin").read_bytes(), -1)
    (path / "outputs/out.bin").write_bytes(changed)
    report["files"]["outputs/out.bin"]["sha256"] = sha256(changed)
    (path / "run.json").write_bytes(encode_json(report))
    supplied["a"] = Tensor.splat(supplied["a"].type, 2)
    with t.assertRaisesRegex(InvalidIR, "differs from device readback"):
        read_run(module, supplied, path)


def check_inventory(t, env, root, session):
    graph, values = suite()
    m = compile_native(graph, env, expanded(), timeout_s=300)
    check_images(t, m)
    check_archive(t, root, m)
    path = root / "all-ops"
    result = session.run(m, values, path, timeout_s=240)
    verify = verify_run(m, values, path, tolerance=Tolerance(rtol=2e-5, atol=1e-6))
    t.assertEqual(len(verify.comparisons), len(graph.outputs))
    t.assertTrue(all(c.passed for c in verify.comparisons))
    t.assertEqual(verify.result, result)
    if any(not c.exact for c in verify.comparisons):
        with t.assertRaises(Mismatch):
            verify_run(m, values, path)
    t.assertEqual(result.progress.items, sum(stage.items for stage in m.plan.stages))
    t.assertEqual(result.progress.failures, 0)
    profile = Profile(m, result)
    batches = profile.describe()["batches"]
    t.assertEqual(len(batches), 1)
    t.assertEqual(len(batches[0]["entries"]), len(graph.nodes))
    t.assertGreater(batches[0]["simx_sum_minstret_delta"], 0)
    t.assertEqual(len(profile.trace()["traceEvents"]), 5)
    print(json.dumps({
        "stages": len(m.plan.stages),
        "outputs": len(result.outputs),
        "bit_exact": sum(c.exact for c in verify.comparisons),
        "items": result.progress.items,
        "threads": result.progress.threads,
        "sum_minstret": batches[0]["simx_sum_minstret_delta"],
        "max_mcycle": batches[0]["simx_max_mcycle_delta"],
    }), flush=True)
    return m


def check_cache(t, env, root, session):
    graph, supplied = projection()
    cache = Cache(root / "cache", env, max_entries=1)
    options = Options(mode="serial", block=24)
    with t.assertRaises(CacheMiss):
        cache.compile(graph, options, require_cached=True)
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: cache.compile(graph, options), range(2)))
    t.assertEqual(sorted(item.hit for item in results), [False, True])
    t.assertEqual(results[0].module, results[1].module)
    t.assertEqual(cache.inventory().entries, (results[0].entry,))
    t.assertEqual(cache.inventory().remaining_entries, 0)
    t.assertGreater(cache.inventory().remaining_bytes, 0)
    module = results[0].module
    with t.assertRaises(CapacityError):
        cache.compile(graph)
    with t.assertRaises(InvalidIR):
        cache.compile(graph, options, expected_sha256="0" * 64)
    template = ShapeTemplate(graph, {"a": {0: Dim("batch", 3, 3)}})
    family = Family(template, cache, options)
    warmed, = list(family.warm())
    t.assertTrue(warmed.hit)
    t.assertEqual(warmed.dimensions, (("batch", 3),))
    path = root / "serial"
    result = family.run(session, supplied, path, expected_sha256=module.digest())
    t.assertEqual(result.variant, warmed)
    t.assertEqual(result.result.outputs["out"].data, bytes([7, 8, 8, 8] * 3))
    t.assertTrue(verify_run(module, supplied, path).comparisons[0].exact)
    t.assertEqual(len(result.result.metrics.batches), 2)
    t.assertEqual(len(Profile(module, result.result).trace()["traceEvents"]), 8)
    check_transcript(t, path, module, supplied, result.result)
    (cache.directory / warmed.entry.key / "kernel.vxbin").write_bytes(b"")
    with t.assertRaises(InvalidIR):
        cache.compile(graph, options)
    print("serial projection, independent replay and native variant cache passed", flush=True)


def check_faults(t, env, root, session):
    b = Builder("faults")
    inputs = {}
    for name, dtype in (("a", "i32"), ("b", "i32"), ("indices", "i32"), ("x", "fp32"),
                        ("scale", "fp32"), ("cast", "fp32"), ("top", "fp32")):
        b.input(name, (9,), dtype)
        inputs[name] = Tensor.splat(b.type(name), 1)
    graph = b.finish(
        b.op("add", "a", "b"),
        b.op("floor_div", "a", "b"),
        b.op("gather", "a", "indices", axis=0),
        b.op("quantize", "x", "scale"),
        b.op("cast", "cast", dtype="i32"),
        b.op("topk_indices", "top", axis=0, k=2),
    )
    module = compile_native(graph, env, Options(block=8, max_blocks=1), timeout_s=180)
    for name, value, expected in (
        ("a", 2147483647, Fault.INTEGER_OVERFLOW),
        ("b", 0, Fault.DIVISION_BY_ZERO),
        ("indices", 9, Fault.INDEX_BOUNDS),
        ("scale", 0.0, Fault.INVALID_SCALE),
        ("cast", float("inf"), Fault.NONFINITE_CAST),
        ("top", float("nan"), Fault.UNORDERED),
    ):
        args = dict(inputs)
        args[name] = Tensor.from_array([1] * 8 + [value], b.type(name))
        target = root / f"fault-{name}"
        with t.assertRaises(DeviceError) as error:
            session.run(module, args, target)
        fault = error.exception.progress.first_fault
        t.assertEqual(fault.code, expected)
        t.assertEqual(fault.item, 0 if name == "top" else 8)
        t.assertEqual(fault.thread, 0)
        t.assertFalse((target / "run.json").exists())
        t.assertFalse((target / "outputs").exists())
        t.assertFalse((target / "returned.bin").exists())
        detail = json.loads((target / "failure.json").read_bytes())
        t.assertEqual(detail["progress"]["first_fault"]["code"], expected.name)
    t.assertEqual(session.run(module, inputs).progress.failures, 0)
    print("all six device fault codes and post-fault invocation passed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", default=Path.cwd(), type=Path)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    env = Environment.open(args.build, args.runtime)
    case = unittest.TestCase()
    with tempfile.TemporaryDirectory(dir=env.build) as directory:
        root = Path(directory)
        with Session(env, build_timeout_s=180) as session:
            check_faults(case, env, root, session)
            check_cache(case, env, root, session)
            module = check_inventory(case, env, root, session)
        with case.assertRaises(RuntimeError):
            session.run(module, {})


if __name__ == "__main__":
    main()
