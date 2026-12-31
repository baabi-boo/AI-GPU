# SPDX-License-Identifier: Apache-2.0
"""Live compiler, command-line ELF round trip, ar interoperability and native selection."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from aigpu_cc import Tensor, elf, reference, rv64, scalar
from aigpu_cc.elf.assessment import MANIFEST
from aigpu_cc.elf.cli import main as invoke
from aigpu_cc.ir import InvalidIR
from test_scalar_simx import expression


def command(*args, code=0):
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = invoke([*map(str, args), "--timeout", "420"])
    if status != code:
        raise AssertionError((args, status, out.getvalue()[:512], err.getvalue()[:1024]))
    if code:
        return err.getvalue()
    return json.loads(out.getvalue())


def build(c, root, env, rows, registers, name):
    source, _ = expression(rows)
    policy = scalar.Policy(registers=registers, order="source", algorithm="linear") if registers else None
    module = rv64.compile_native(source, env, rv64.Options(maps=policy), timeout_s=420)
    path = root / (name + ".elf")
    if name == "fast":
        module.write(root/"module")
        report = command("emit", root/"module", "--sha256", module.digest(), "-o", path)
        program = elf.Program.read(path, expected_sha256=report["elf_sha256"], timeout_s=420)
        c.assertEqual(report, program.describe())
    else:
        program = elf.Program.from_module(module, timeout_s=420)
        program.write(path)
    c.assertEqual(program.data, path.read_bytes())
    c.assertEqual(program.module.vxbin, module.vxbin)
    c.assertEqual(program.loader, module.image.loader_bytes(module.vxbin))
    c.assertEqual(program.signature, elf.Signature.of(source))
    c.assertEqual(program.note["stage_count"], len(module.plan.stages))
    c.assertEqual(elf.encode(program.module), program.data)
    c.assertEqual(program.section(".aigpu.launch"), module.plan.descriptor())
    first = elf.Flow.stage(program, 1)
    pressure = elf.Pressure(first)
    for i, check in enumerate(module.inventories, 1):
        flow = elf.Flow.stage(program, i)
        c.assertEqual(flow.instructions, check.instructions)
        c.assertEqual(elf.Pressure(flow).peak().count > 0, True)
    c.assertTrue(first.reducible)
    c.assertFalse(first.unseen)
    if policy:
        c.assertEqual(pressure.describe()["entry_inputs"], ("x1", "x10"))
        c.assertFalse(pressure.unknown)
        c.assertFalse(pressure.external)
        c.assertLessEqual(pressure.peak("floating").count, registers)
    print(json.dumps({
        "program": name, "stages": len(module.plan.stages), "blocks": len(first.blocks),
        "fpr_peak": pressure.peak("floating").count, "bytes": len(program.data),
        "entry_words": program.footprint.entry_words, "spill_bytes": program.footprint.spill_bytes,
    }), flush=True)
    return program


def tools(c, root, library):
    image = root/"fast.elf"
    listed = subprocess.run(["readelf", "--lint", "-WhlsS", image], check=True,
                            capture_output=True, text=True, timeout=60)
    c.assertIn(".note.aigpu", listed.stdout)
    c.assertIn("__vx_kentry_aigpu_stage_1", listed.stdout)
    member_names = subprocess.check_output(["ar", "t", root/"variants.a"], text=True, timeout=60)
    c.assertEqual(member_names.splitlines(), ["aigpu.idx", *(entry.member for entry in library.entries)])
    for entry in library.entries:
        raw = subprocess.check_output(["ar", "p", root/"variants.a", entry.member], timeout=60)
        c.assertEqual(raw, library[entry.alias].data)


def corrupt(c, root, catalog):
    program = catalog["fast"]
    with c.assertRaises(InvalidIR):
        elf.Program(program.data, expected_sha256="0"*64, timeout_s=420)
    for key in (".aigpu.options", ".aigpu.graph", ".aigpu.identity", ".aigpu.launch",
                ".aigpu.simx", ".aigpu.transcript", ".aigpu.dump", ".text"):
        data = bytearray(program.data)
        region = program.directory.regions[key]
        data[region.offset+region.size//2] ^= 1
        with c.assertRaises(InvalidIR, msg=key):
            elf.Program(bytes(data), timeout_s=420)
    data = catalog.encode()
    with c.assertRaises(InvalidIR):
        elf.Library.decode(data, expected_sha256="0"*64, timeout_s=420)
    for offset in (0, 8, 60, data.index(b"aigpu.rv64x.library"), data.index(b"\x7fELF")):
        bad = bytearray(data)
        bad[offset] ^= 1
        with c.assertRaises(InvalidIR):
            elf.Library.decode(bytes(bad), timeout_s=420)
    with c.assertRaises(InvalidIR):
        elf.Library({"first": program, "alias": program})
    with c.assertRaises((OSError, InvalidIR)):
        program.write(root/"fast.elf")
    with c.assertRaises(InvalidIR):
        catalog.subset(("fast", "fast"))
    with c.assertRaises(InvalidIR):
        catalog.subset(("unknown",))


def packaging(c, root, catalog):
    path = root/"variants.a"
    args = []
    for name in reversed(catalog.programs):
        args.extend(["--program", name, root/(name+".elf")])
    report = command("pack", *args, "-o", path)
    c.assertEqual(report["library_sha256"], catalog.digest)
    c.assertEqual(path.read_bytes(), catalog.encode())
    restored = elf.Library.read(path, timeout_s=420, expected_sha256=catalog.digest)
    c.assertEqual(restored.entries, catalog.entries)
    c.assertEqual(restored.describe(), catalog.describe())
    c.assertEqual(len(restored.groups), 2)
    tools(c, root, catalog)
    image = root/"fast.elf"
    fast = restored["fast"]
    for kind, key in (("summary", "elf_sha256"), ("note", "graph_sha256"),
                      ("control", "block_count"), ("registers", "floating")):
        extra = ("--brief", "--stage", 1) if kind in ("control", "registers") else ()
        doc = command("inspect", image, "--sha256", fast.digest, "--format", kind, *extra)
        c.assertIn(key, doc)
    c.assertEqual(command("inspect", image, "--format", "sections"), fast.directory.describe())
    for where, form, content in (("--format", "vxbin", fast.module.vxbin),
                                 ("--format", "loader", fast.loader),
                                 ("--format", "launch", fast.module.plan.descriptor()),
                                 ("--section", ".aigpu.graph", fast.section(".aigpu.graph"))):
        target = root/form
        row = command("image", image, where, form, "-o", target)
        c.assertEqual(row["bytes"], len(content))
        c.assertEqual(target.read_bytes(), content)
    mini = root/"one.a"
    compact = command("subset", path, "fast", "-o", mini)
    c.assertEqual(compact["library_sha256"], catalog.subset(["fast"]).digest)
    c.assertEqual(command("list", mini), compact)
    c.assertEqual(command("extract", mini, "fast", "-o", root/"copy")["elf_sha256"], fast.digest)
    c.assertEqual((root/"copy").read_bytes(), fast.data)
    c.assertIn("unknown", command("extract", mini, "missing", "-o", root/"absent", code=1))
    c.assertFalse((root/"absent").exists())
    select = command("select", path, "--like", "slow", "--limit", "spill_bytes", 0,
                     "--priority", "launches", "-o", root/"chosen")
    c.assertEqual(select["selected"], "fast")
    c.assertEqual((root/"chosen").read_bytes(), fast.data)
    denied = command("select", mini, "--graph-sha256", fast.graph_sha256, "--limit", "launches", 0)
    c.assertIsNone(denied["selected"])
    return restored


def selection(c, library, source, cases):
    query = elf.Request.for_graph(source)
    decision = elf.Decision(library, query)
    c.assertEqual(decision.selected.alias, "fast")
    c.assertEqual({p.alias for p in decision.order}, {"fast", "spill", "slow"})
    c.assertIn(decision.selected, decision.frontier)
    c.assertNotIn(library["other"], [r.program for r in decision.order])
    narrow = elf.Decision(library, replace(query, aliases=["spill"]))
    c.assertEqual(narrow.selected.alias, "spill")
    denied = elf.Decision(library, replace(query, constraints=elf.Constraints(launches=0)))
    c.assertFalse(denied.order)
    with c.assertRaisesRegex(InvalidIR, "no admissible"):
        _ = denied.selected
    with c.assertRaisesRegex(InvalidIR, "different source"):
        elf.Decision(library, replace(query, aliases=["other"]))
    with c.assertRaises(InvalidIR):
        elf.Workload(decision, [cases[0], cases[0]])
    with c.assertRaises(InvalidIR):
        elf.Workload(decision, [elf.Case("wrong", {})])
    workload = elf.Workload(decision, cases)
    caps = {"invocations": workload.calls, "input_bytes": sum(case.nbytes for case in cases),
            "evidence_bytes": workload.evidence_bytes, "work": workload.work}
    limits = elf.Budget(**caps)
    for name, count in caps.items():
        with c.assertRaises(InvalidIR, msg=name):
            replace(workload, budget=replace(limits, **{name: count-1}))
    return replace(workload, budget=limits)


def measure(c, root, env, workload):
    folder = root/"matrix"
    cases = workload.cases
    with rv64.Session(env, build_timeout_s=420) as session:
        measured = elf.assess(workload, session, folder, timeout_s=420)
        offline = elf.verify(workload, folder, expected_sha256=measured.digest())
        c.assertEqual(offline.encode(), measured.encode())
        best = offline.best.alias
        for row in offline.evaluations:
            c.assertEqual(row.weighted_cycles, sum(r.cycles*k.weight for r, k in zip(row.results, cases)))
            for sample, data in zip(row.results, cases):
                c.assertEqual(sample.exact_outputs, sample.output_count)
                counters = offline.profile(data.name, row.candidate.alias).describe()
                c.assertEqual(sample.instructions, counters["simx_total_instructions"])
        rerun = offline.rerun(session, cases[1].name, timeout_s=420)
        c.assertEqual(rerun.outputs, reference.evaluate(workload.graph, cases[1].inputs))
        direct = workload.decision.run(session, cases[0].inputs, timeout_s=420)
        c.assertEqual(direct.outputs, reference.evaluate(workload.graph, cases[0].inputs))
        print(json.dumps({"native_calls": workload.calls+2, "selected": best,
                          "order": [v.candidate.alias for v in offline.ranking],
                          "weights": [k.weight for k in cases],
                          "instructions": [r.weighted_instructions for r in offline.ranking]}), flush=True)
    with c.assertRaises(InvalidIR):
        elf.verify(workload, folder, expected_sha256="0"*64)
    with c.assertRaises(InvalidIR):
        offline.profile("missing")
    with c.assertRaises(InvalidIR):
        offline.profile(cases[0].name, "other")
    with c.assertRaises(InvalidIR):
        elf.verify(replace(workload, cases=list(reversed(cases))), folder)
    report = folder/MANIFEST
    report.write_bytes(report.read_bytes()+b" ")
    with c.assertRaisesRegex(InvalidIR, "independent revalidation"):
        elf.verify(workload, folder)


def live_cli(c, root, env, inputs):
    directory = root/"inputs"
    directory.mkdir()
    for key, tensor in inputs.items():
        (directory/(key+".bin")).write_bytes(tensor.data)
    native = ("--build", env.build, "--runtime", env.runtime)
    common = ("--inputs", directory)
    fast = root/"fast.elf"
    record = command("run", fast, *native, *common, "-o", root/"run")
    verified = command("verify", fast, root/"run", *common, "--run-sha256", record["run_sha256"])
    c.assertTrue(all(row["exact"] for row in verified["comparisons"]))
    workload = (root/"one.a", "--only", "fast", "--like", "fast", *common, "--budget", "invocations", 1)
    measured = command("assess", *workload, *native, "-o", root/"study")
    pinned = ("--assessment-sha256", measured["assessment_sha256"])
    c.assertEqual(command("replay", *workload, root/"study", *pinned), measured)
    profile = command("replay", *workload, root/"study", *pinned, "--profile", "fast")
    c.assertGreater(profile["simx_total_instructions"], 0)
    error = command("replay", *workload, root/"study", *pinned, "--profile", "", code=1)
    c.assertIn("unmeasured kernel alias", error)
    print(json.dumps({"cli_native_calls": 2, "cli_selected": measured["selected"],
                      "cli_instructions": profile["simx_total_instructions"]}), flush=True)


def check(c, root, env):
    programs = {}
    for name, rows, registers in (("fast", 7, 8), ("spill", 7, 2), ("slow", 7, None), ("other", 17, 8)):
        programs[name] = build(c, root, env, rows, registers, name)
    catalog = elf.Library(programs)
    corrupt(c, root, catalog)
    source, inputs = expression(7)
    cases = (elf.Case("a", inputs), elf.Case("b", {k: Tensor.splat(t.type, 1.) for k, t in inputs.items()}, 3))
    restored = packaging(c, root, catalog)
    workload = selection(c, restored, source, cases)
    measure(c, root, env, workload)
    live_cli(c, root, env, inputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    environment = rv64.Environment.open(args.build, args.runtime)
    with TemporaryDirectory(dir=environment.build) as folder:
        check(unittest.TestCase(), Path(folder), environment)


if __name__ == "__main__":
    main()
