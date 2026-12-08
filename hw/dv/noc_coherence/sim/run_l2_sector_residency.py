#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh asserted P116 sector-residency evidence on the real stock SRAM bank.

Only the optional fixed 4-set/4-way/2-bank leaf and passive board are in
scope. Native media acknowledgments are boundary stimuli, not mounted P2,
RS/HBM, full coherence, rollback, physical or hardware qualification.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
from types import ModuleType

RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[4]
DV = "hw/dv/noc_coherence/sim"
TOP = "tb_l2_sector_residency_top"
MODEL = "V" + TOP
RTL = "hw/rtl/coherence/l2_slc/VX_l2_sector_residency.sv"
BOARD = f"{DV}/{TOP}.sv"
DRIVER = f"{DV}/tb_l2_sector_residency.cpp"
GOLD, GOLD_HEADER = (f"{DV}/p2_golden_ref.{suffix}" for suffix in ("cpp", "h"))
WORKFLOW = "hw/dv/hbm_de/run_hbm3e_p2_response_owner.py"
WORKFLOW_SHA = "51843e56694686e736ba24c9e8d2f161ff880d67664a9a23eda34ffee8903e34"
PARENT = "cc1b219ab499f05bb782a097be6df49ef2832a8c"
PINS = {
    "hw/rtl/noc/VX_noc_pkg.sv": "cff63bc554d2a11e93242e5d069880909dc67b23d8aa827bfe74a07df4150085",
    "hw/rtl/coherence/VX_l2_moesi_pkg.sv": "0f3b1e303e053d614233aa0e58970f72ab4bad884d9b6f30794f868b31c5eeae",
    "hw/rtl/ucie/VX_ucie_pkg.sv": "5c32dcf08ec081547bb45e7f9c5d483928650f6498dde9d9413b8d94885458e9",
    "hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv": "b5a51615856191ef68f54ca70f7e44f1dd46f94378e639d6cf8c6c4851d607a8",
    "hw/rtl/libs/VX_sp_ram.sv": "2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad",
    "hw/rtl/coherence/l2_slc/VX_l2_data_bank.sv": "4487b78dcc3038752255c9145a8c2ea8fc28c63455a62f1937b8cba762c704ec",
    "hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv": "5f42f827ca2283e42e7c508f5ee5f7ae949a3abbe291641718d943db48f3366a",
    "hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv": "e300783dce05434a452d12dc61c87898db36c6dc03c71a89d3c0736bf34d43f7",
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    GOLD: "8f9681ca24c22953e34689c75e6271665cea4cf390e7653ad58fd5558d546852",
    GOLD_HEADER: "bdaad94d8386a7795659882f9b933439ac5a4e8bc598961027849bca5e28de22",
    WORKFLOW: WORKFLOW_SHA,
}
# The direct reference compiled these exact original overlays in private
# paths. The canonical snapshot describes the same bytes; the named run
# separately binds its actual tracked checkout/opens/compiler graph.
DIRECT = {
    "scope": "isolated-fresh-native",
    "parent": "cc1b219ab499f05bb782a097be6df49ef2832a8c",
    "base_tree": "fbdc250739e574c2ca51d1f56df6e7558e349aa1",
    "canonical_snapshot_source": "750817817185bce8fde080cb164eb6f746f27ea6",
    "canonical_snapshot_tree": "59383f50d262e47bb2b92f4afbd219d191443122",
    "source_mode": "Private direct paths carried exact source bytes; canonical snapshot identifies those three matched source blobs.",
    "overlay_blobs": {
        "hw/rtl/coherence/l2_slc/VX_l2_sector_residency.sv": "6b846a9e3bcbd41087623f1ad885d69eeec6f918",
        "hw/dv/noc_coherence/sim/tb_l2_sector_residency_top.sv": "10decebd0b44249bf1dd6132077129c72454335f",
        "hw/dv/noc_coherence/sim/tb_l2_sector_residency.cpp": "9f154484dffeb11c5a68158e70585c8a716f54f6"
    },
    "product_sha256": "bf50d30b01e9a2061917aedb796b4bbd0ff175d643809d69b77254a60b18db6d",
    "board_sha256": "032df6fc100372facd5146cc0308c9c1a8b8f9af08d8e450abf5ea2a774b1784",
    "driver_sha256": "bd522a4e5853785be29b3066762ee7f02d1103c124b68a48eba0a54a7125916e",
    "header_sha256": "93281351fde37a77de6a8152da4d4f5dc35846bf0f0b07f3fff266f5ba14623c",
    "hdl_ledger_sha256": "7ee466d6a67792a9e681cbd3fdace3e8d676f5b52634b2be5a8a1b65d6ed4c6c",
    "ordered_hdl_sha256": "5780577867825f7699e0824c0192c671d02115d471e614dd93e188934e690614",
    "opened_ledger_sha256": "6d9785a05da0f3ec386244e9d3d9307e78ba3207febbfd81998f98e95520020d",
    "compiler_prerequisite_ledger_sha256": "89d3a3c3f06fbbfb062e7b0c7f67313d489435fe7a116fd6a19900376a87cc72",
    "actual_verfiles_sha256": "3bfa406a8a3f4dab38cbf2e8e26bdd8196d3ef7a7382f4575494dfeedc87d07f",
    "binary_sha256": "f26ff8a33f2c349c7c109a2d88234ac4dad0ac96670b9bdf0c42264b925bb8be",
    "bound_native_receipt_sha256": "8ec33e6dada7f5f754cfe397018b67369fd9019f03497ba5a60b8c50cb300158",
    "archive_sha256": "c4fbc408bc047a21ddf932d96bb60a1cdaae8e6d96ea3683d8aad3cab25e12ac",
    "model_archived_members": 27,
    "model_archived_ledger_sha256": "5d74ff757f9f9321aedb3f450c45d404dd4312d2d8388fe610e3aece8e6fc097",
    "compiler_graph_role_counts": {
        "tb_l2_sector_residency": 8,
        "p2_golden_ref": 2,
        "Vtb_l2_sector_residency_top__ALL": 16,
        "verilated": 12,
        "verilated_threads": 7
    },
    "direct_raw_transcript_sha256": {
        "compile.log": "f6af4ff81da0cef4cbe9194c8d4470c0276295eb5c0dac29787740c5bf752014",
        "translate.log": "78f74af3dc1efbd0de39b45a8a01a9d1a0fca02bb031bf818d2901ffa66e0723",
        "strict-driver.log": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    },
    "storage_samples": 93,
    "max_sampled_artifacts_bytes": 2920448,
    "min_sampled_available_bytes": 11324227584,
    "native_checks": 5256,
    "modes": {
        "native": {
            "argv": [],
            "counts": {
                "checks": 1738,
                "cycles": 117,
                "commands": 23,
                "results": 23,
                "bank_read": 9,
                "bank_write": 7,
                "bank_ack": 16,
                "commits": 7,
                "wb_lower": 0,
                "wb_upper": 1,
                "wb_accept": 1,
                "receipt_clean": 1,
                "receipt_fail": 0,
                "refused": 0,
                "wb_hold": 6,
                "wait_receipt": 6,
                "rsp_hold": 18
            },
            "stdout_sha256": "b4d75e6a91936d035bd0cbe046fa5eced130e33f3df984fa1a1ab3c6ce77ee55"
        },
        "both_dirty": {
            "argv": [
                "--both-dirty"
            ],
            "counts": {
                "checks": 1100,
                "cycles": 74,
                "commands": 8,
                "results": 8,
                "bank_read": 3,
                "bank_write": 5,
                "bank_ack": 8,
                "commits": 5,
                "wb_lower": 1,
                "wb_upper": 1,
                "wb_accept": 2,
                "receipt_clean": 2,
                "receipt_fail": 0,
                "refused": 0,
                "wb_hold": 12,
                "wait_receipt": 12,
                "rsp_hold": 6
            },
            "stdout_sha256": "437a387a2f9cec0dc4b12fbc963a713381362170ed9c04a50abe16cf9d4c0f55"
        },
        "second_write_failure": {
            "argv": [
                "--second-write-failure"
            ],
            "counts": {
                "checks": 1024,
                "cycles": 69,
                "commands": 5,
                "results": 5,
                "bank_read": 2,
                "bank_write": 4,
                "bank_ack": 6,
                "commits": 4,
                "wb_lower": 1,
                "wb_upper": 1,
                "wb_accept": 2,
                "receipt_clean": 1,
                "receipt_fail": 1,
                "refused": 0,
                "wb_hold": 12,
                "wait_receipt": 12,
                "rsp_hold": 6
            },
            "stdout_sha256": "29e4abd57e0fd03b51c579056c6bdd398ba119487373ccd4028da2727b6049c0"
        },
        "early_receipt": {
            "argv": [
                "--early-receipt"
            ],
            "counts": {
                "checks": 702,
                "cycles": 50,
                "commands": 5,
                "results": 4,
                "bank_read": 1,
                "bank_write": 4,
                "bank_ack": 5,
                "commits": 4,
                "wb_lower": 1,
                "wb_upper": 0,
                "wb_accept": 1,
                "receipt_clean": 0,
                "receipt_fail": 0,
                "refused": 12,
                "wb_hold": 12,
                "wait_receipt": 0,
                "rsp_hold": 0
            },
            "stdout_sha256": "a28f9617afcff450c23325ecb2b0533eec2e9cf6079ad88b4b5591e20715785d"
        },
        "wrong_sector_receipt": {
            "argv": [
                "--wrong-sector-receipt"
            ],
            "counts": {
                "checks": 692,
                "cycles": 50,
                "commands": 5,
                "results": 4,
                "bank_read": 1,
                "bank_write": 4,
                "bank_ack": 5,
                "commits": 4,
                "wb_lower": 1,
                "wb_upper": 0,
                "wb_accept": 1,
                "receipt_clean": 0,
                "receipt_fail": 0,
                "refused": 6,
                "wb_hold": 6,
                "wait_receipt": 6,
                "rsp_hold": 0
            },
            "stdout_sha256": "97bd9d2d9b099b0fcce35806cf56829d02f632b8ce93fdb86fceede8aea196f8"
        }
    }
}
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")
MODES = {
    "native": (),
    "both_dirty": ("--both-dirty",),
    "second_write_failure": ("--second-write-failure",),
    "early_receipt": ("--early-receipt",),
    "wrong_sector_receipt": ("--wrong-sector-receipt",),
}
HDL = (*(role for role in PINS if role.endswith(".sv")), RTL, BOARD)
IMPLICIT = tuple(role for role in PINS if role.endswith(".vh"))
ASSERTIONS = ("-DSIMULATION", "-DASSERTIONS", "--assert")
PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "git-index-before",
    "verilator-version", "lint", "translate", "strict-driver", "compile",
    *("simulate-" + mode.replace("_", "-") for mode in MODES),
    "git-root-after", "git-head-after", "git-status-after", "git-index-after",
)
CAP = 64 << 20


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def workflow():
    path = ROOT / WORKFLOW
    data = path.read_bytes()
    require(path.resolve(strict=True) == path and hashlib.sha256(data).hexdigest() == WORKFLOW_SHA,
            "changed published P113 process helper")
    scope = ModuleType("_isolated_p113_process_helper_for_p116")
    scope.__file__ = str(path)
    exec(compile(data, str(path), "exec", dont_inherit=True), vars(scope))
    require(scope.ROOT == ROOT and scope.RUNNER == path, "wrong rooted process workflow")
    # Instantiate an independent P91 tool/disk policy; preserve all three
    # free-space bars, use the measured smaller isolated receipt ceiling.
    span = scope.policy(scope.VERILATOR_POLICY)
    require(span.FLOOR == 10 << 30 and span.START == (10 << 30) + (256 << 20)
            and span.ABORT == (10 << 30) + (128 << 20) and span.CAP == 128 << 20,
            "changed inherited free-space/resource policy")
    span.CAP = CAP
    scope.PLAN = PLAN
    return scope, span


def files_and_pins(scope, direct):
    selected = {**PINS, scope.VERILATOR_POLICY: scope.PINS[scope.VERILATOR_POLICY],
                RTL: direct["product_sha256"], BOARD: direct["board_sha256"], DRIVER: direct["driver_sha256"]}
    paths = {role: scope.regular(ROOT / role) for role in (*selected, RUNNER.relative_to(ROOT).as_posix())}
    observed = scope.stamp(paths)
    require({role: observed[role] for role in selected} == selected
            and all(SAFE.fullmatch(str(path)) for path in paths.values())
            and {role: scope.blob(paths[role]) for role in (RTL, BOARD, DRIVER)} == direct["overlay_blobs"],
            "wrong committed P116 source bytes or nondeterministic path dialect")
    return paths, observed


def commands(paths):
    assert_flags = ("--language", "1800-2012", *ASSERTIONS, "-Wall", "--top-module", TOP,
                    "-I" + str(ROOT / "hw/rtl"))
    hdl = tuple(paths[role] for role in HDL)
    cpp_flags = "-std=c++17 -I" + str(ROOT / DV) + " -g0"
    return (("--lint-only", *assert_flags, "--Mdir", "lint.obj", *hdl),
            ("--cc", "--exe", "--output-split", "0", *assert_flags, "--Mdir", "obj", "-CFLAGS",
             cpp_flags, *hdl, paths[DRIVER], paths[GOLD]))


def verify_opens(scope, span, raw, translate, paths, tools, pins, expected):
    rows = raw.splitlines()
    require([row for row in rows if re.match(r"^C\b", row)] ==
            ['C "' + " ".join(map(str, translate)) + '"'], "unbound actual Verilator options/HDL/C++")
    contract = {str(paths[k]): (k, pins[k]) for k in (*HDL, *IMPLICIT)}
    contract.update({str(tools["verilator/" + k]): ("verilator/" + k, value)
                     for k, value in span.VERILATOR_OPENED.items()})
    found = {}
    for line in rows:
        if not re.match(r"^S\b", line):
            continue
        row = shlex.split(line)
        require(len(row) == 9 and row[0] == "S" and all(f.isdecimal() for f in row[1:7])
                and row[-1] in contract, "unexpected or malformed frontend open")
        role, digest = contract[row[-1]]
        path = scope.regular(Path(row[-1]))
        require(role not in found and path.stat().st_size == int(row[1]) and scope.sha(path) == digest,
                "duplicate or altered actual frontend input")
        found[role] = path
    require(len(found) == len(contract) == 15 and span.manifest_sha(scope.stamp(found)) == expected,
            "changed actual 15-role Verilator open inventory")
    return found


def dependency_graph(scope, obj, sources, tools):
    names = (Path(DRIVER).stem, Path(GOLD).stem, MODEL + "__ALL", "verilated", "verilated_threads")
    require({p.stem for p in obj.glob("*.o")} == set(names)
            and {p.stem for p in obj.glob("*.d")} == {*names, MODEL + "__ver"},
            "wrong full native driver/reference/runtime/unity dependency set")
    lookup = {str(sources[role]): (role, sources[role]) for role in (DRIVER, GOLD, GOLD_HEADER)}
    lookup.update({str(path): (role, path) for role, path in tools.items()
                   if role.startswith("verilator/") and path.suffix in (".cpp", ".h")})
    lookup.update({path.name: ("obj/" + path.name, path) for path in obj.iterdir() if path.suffix in (".cpp", ".h")})
    rows, watched = {}, {}
    for name in names:
        dep = scope.regular(obj / (name + ".d"))
        words = shlex.split(dep.read_bytes().decode().replace("\\\n", " "))
        require(words[:1] == [name + ".o:"] and len(words) >= 3 and len(words[1:]) == len(set(words[1:]))
                and all(word in lookup for word in words[1:]), f"unbound compiler prerequisites: {name}")
        row = [lookup[word][0] for word in words[1:]]
        first = {Path(DRIVER).stem: DRIVER, Path(GOLD).stem: GOLD, MODEL + "__ALL": "obj/" + MODEL + "__ALL.cpp"}
        require(row[0] == first.get(name, "verilator/share/verilator/include/" + name + ".cpp")
                and (GOLD_HEADER in row) == (name in (Path(DRIVER).stem, Path(GOLD).stem)),
                f"wrong primary source or golden reference lineage: {name}")
        rows[name] = row
        watched.update({role: scope.regular(path) for role, path in (lookup[word] for word in words[1:])})
        watched["obj/" + dep.name] = dep
        watched["obj/" + name + ".o"] = scope.regular(obj / (name + ".o"))
    data = (json.dumps(rows, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    return rows, scope.digest(data), watched


def native_result(scope, mode, raw, direct):
    start = "PASS l2_sector_residency_" + mode + " "
    require(raw.startswith(start) and raw.endswith("\n"), f"{mode}: wrong receipt start/end")
    fields = raw[len(start):-1].split(" ")
    require(all(re.fullmatch(r"[a-z0-9_]+=(?:0|[1-9][0-9]*)", word) for word in fields),
            f"{mode}: noncanonical result counter")
    counts = {k: int(v) for k, v in (word.split("=", 1) for word in fields)}
    need = direct["modes"][mode]
    require(len(counts) == len(fields) and counts == need["counts"]
            and scope.digest(raw.encode()) == need["stdout_sha256"], f"{mode}: exact fresh native receipt changed")
    return counts


def archive_objects(scope, gate, out, obj):
    # No second model tree: create a small portable stream and read it back
    # without extracting. Every object/build-manifest/ELF byte stays bound.
    files = {f"obj/{file.name}": scope.regular(file) for file in obj.iterdir() if file.is_file()}
    frozen = scope.stamp(files)
    archive = out / "native-objects.tar.gz"
    with tarfile.open(archive, "x:gz", compresslevel=1) as stream:
        for role, path in sorted(files.items()):
            stream.add(path, arcname=role, recursive=False)
            gate.sample()
    confirmed = {}
    with tarfile.open(archive, "r:gz") as stream:
        for member in stream:
            require(member.isfile() and member.name in files and member.name not in confirmed,
                    "unknown or duplicated native archive member")
            with stream.extractfile(member) as payload:
                confirmed[member.name] = hashlib.file_digest(payload, "sha256").hexdigest()
    require(confirmed == frozen and scope.stamp(files) == frozen, "native archive is not byte-identical")
    return archive, frozen


def verify(args, out, report, direct, scope, span):
    gate = scope.Run(out, span, None, report)
    paths, pins = files_and_pins(scope, direct)
    (verilator, make, cxx, git, _), tools, tool_pins = span.configure_tools(args)
    vr = verilator.parent.parent
    extra_runtime = {role: scope.regular(vr / role.removeprefix("verilator/")) for role in scope.RUNTIME}
    require(span.fingerprints(extra_runtime) == scope.RUNTIME and not (extra_runtime.keys() & tools.keys()),
            "changed native implementation/runtime header")
    tools.update(extra_runtime)
    tool_pins.update(scope.RUNTIME)
    require(len(HDL) == 10 and span.manifest_sha({k: pins[k] for k in HDL}) == direct["hdl_ledger_sha256"]
            and scope.digest("".join(f"{k}\t{pins[k]}\n" for k in HDL).encode()) ==
            direct["ordered_hdl_sha256"], "wrong isolated contextual RTL closure")
    head = scope.checkout(gate, git, paths, "before")
    report.update(checkout_head=head, scope_profile="four logical sets / four logical ways / two physical banks",
                  source_sha256=pins, tool_sha256=tool_pins, ordered_hdl=list(HDL))
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) ==
            span.VERILATOR_VERSION + "\n", "wrong actual Verilator release")
    lint, translate = commands(paths)
    gate.step("lint", (verilator, *lint), timeout=35)
    gate.step("translate", (verilator, *translate), timeout=50)
    obj = out / "obj"
    model = {key: scope.regular(obj / key) for key in
             (MODEL + ".h", MODEL + ".mk", MODEL + "_classes.mk", MODEL + "__verFiles.dat")}
    model_pins = scope.stamp(model)
    require(model_pins[MODEL + ".h"] == direct["header_sha256"]
            and re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model[MODEL + "_classes.mk"].read_bytes()) == [b"0"],
            "wrong generated ABI or non-unity build profile")
    manifest = model[MODEL + "__verFiles.dat"].read_bytes().decode()
    opened = lambda text: verify_opens(scope, span, text, translate, paths, tools, pins, direct["opened_ledger_sha256"])
    real_opens = opened(manifest)
    actual = scope.stamp(real_opens)
    sample = next(line for line in manifest.splitlines(keepends=True) if line.startswith("S "))
    report.update(verilator_version=span.VERILATOR_VERSION, generated_model_sha256=model_pins,
                  actual_opened_sources=actual, assertions=list(ASSERTIONS), warning_count=0,
                  rejected_open_controls=scope.rejected(opened, {
                      "no_assertions": manifest.replace(" --assert ", " ", 1),
                      "duplicate_open": manifest + sample,
                      "missing_open": manifest.replace(sample, "", 1),
                  }))
    std = vr / "share/verilator/include"
    require(gate.step("strict-driver", (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic",
                                       "-fsyntax-only", "-isystem", std, "-isystem", std / "vltstd", "-I" + str(obj),
                                       "-I" + str(ROOT / DV), paths[DRIVER]), timeout=30) == "",
            "strict driver syntax check was not silent")
    cxxarg = shlex.quote(str(cxx))
    compiler = gate.step("compile", (make, "-j1", "-f", MODEL + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                                     "CXX=" + cxxarg, "LINK=" + cxxarg), cwd=obj, timeout=100)
    require(scope.stamp(model) == model_pins and not any(p.suffix in (".gch", ".pch") for p in obj.iterdir()),
            "generated model changed or precompiled headers were used")
    compiler_stems = []
    for line in compiler.splitlines():
        if line.startswith(str(cxx) + " "):
            words = shlex.split(line)
            if "-c" in words:
                require("-MMD" in words and "-std=c++17" in words and words.count("-o") == 1,
                        "actual compiler did not use explicit pinned flags/dependencies")
                compiler_stems.append(words[words.index("-o") + 1])
    deps, prereqs, used = dependency_graph(scope, obj, paths, tools)
    require(len(compiler_stems) == len(set(compiler_stems)) == len(deps) == 5
            and set(compiler_stems) == {name + ".o" for name in deps}
            and prereqs == direct["compiler_prerequisite_ledger_sha256"]
            and {name: len(row) for name, row in deps.items()} == direct["compiler_graph_role_counts"],
            "wrong actual native compiler graph")
    binary = scope.regular(obj / MODEL)
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not a generated native ELF")
    binary_sha = scope.sha(binary)
    watch = {**model, **used, "binary": binary}
    before = scope.stamp(watch)
    report.update(binary_sha256=binary_sha, compiler_prerequisite_ledger_sha256=prereqs,
                  compiler_prerequisite_roles=deps, compiler_object_count=len(compiler_stems))
    for name, argv in MODES.items():
        require(scope.sha(binary) == binary_sha, "native binary changed")
        label = "simulate-" + name.replace("_", "-")
        raw = gate.step(label, (binary, *argv), timeout=25)
        counts = native_result(scope, name, raw, direct)
        report["modes"][name] = {"counts": counts, "argv": list(argv), "binary_sha256": binary_sha,
                                 "stdout_sha256": gate.steps[label]["log_sha256"],
                                 "rejected_output_controls": scope.rejected(
                                     lambda log: native_result(scope, name, log, direct),
                                     {"extra_record": raw + raw,
                                      "changed_total": raw.replace(f" checks={counts['checks']}",
                                                                   f" checks={counts['checks'] + 1}", 1)})}
    total = sum(row["counts"]["checks"] for row in report["modes"].values())
    require(tuple(report["modes"]) == tuple(MODES) and total == direct["native_checks"] and
            scope.checkout(gate, git, paths, "after") == head and tuple(gate.steps) == PLAN,
            "incomplete named scenario receipts or changed checkout")
    archive, archive_pins = archive_objects(scope, gate, out, obj)
    require(scope.stamp(paths) == pins and span.fingerprints(tools) == tool_pins and scope.stamp(watch) == before
            and scope.stamp(real_opens) == actual and all(scope.sha(out / row["log"]) == row["log_sha256"]
                                                         for row in gate.steps.values()),
            "exact source, host tools, native model or process receipt changed")
    report.update(assertions_enabled=True, native_checks=total, native_archive_sha256=scope.sha(archive),
                  native_archive=archive.name, archive_members=archive_pins,
                  named_source={"checkout": head, "scope": "fresh configured committed sources, not direct paths"})
    gate.sample()


def sealed():
    require(isinstance(DIRECT, dict), "P116 exact fresh direct native receipts are not sealed")
    keys = ("product_sha256", "board_sha256", "driver_sha256", "header_sha256", "hdl_ledger_sha256",
            "ordered_hdl_sha256", "opened_ledger_sha256", "compiler_prerequisite_ledger_sha256",
            "binary_sha256", "actual_verfiles_sha256", "archive_sha256", "model_archived_ledger_sha256",
            "bound_native_receipt_sha256")
    require(DIRECT.get("parent") == PARENT and DIRECT.get("scope") == "isolated-fresh-native"
            and all(HEX.fullmatch(DIRECT.get(k, "")) for k in keys)
            and all(OID.fullmatch(DIRECT.get(k, "")) for k in
                    ("base_tree", "canonical_snapshot_source", "canonical_snapshot_tree"))
            and DIRECT["model_archived_members"] == 27
            and 0 < DIRECT["max_sampled_artifacts_bytes"] < CAP
            and DIRECT["min_sampled_available_bytes"] >= (10 << 30) + (128 << 20)
            and set(DIRECT.get("overlay_blobs", {})) == {RTL, BOARD, DRIVER}
            and all(OID.fullmatch(x) for x in DIRECT["overlay_blobs"].values())
            and tuple(DIRECT.get("modes", {})) == tuple(MODES)
            and all(HEX.fullmatch(row["stdout_sha256"]) and row["counts"]["checks"] > 0
                    and row["argv"] == list(MODES[key]) for key, row in DIRECT["modes"].items())
            and DIRECT["native_checks"] == sum(row["counts"]["checks"] for row in DIRECT["modes"].values()),
            "unsealed or contradictory native baseline")
    return DIRECT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = None
    report = {"schema_version": 1, "outcome": "fail", "steps": {}, "modes": {}, "storage": {},
              "scope": "Isolated opt-in production leaf with actual stock data bank, 576-bit SRAM and ECC codeword path.",
              "bound_process_workflow_sha256": WORKFLOW_SHA}
    try:
        direct = sealed()
        scope, span = workflow()
        require(not args.out_dir.is_symlink(), "symbolic output alias")
        target = args.out_dir.resolve()
        require(SAFE.fullmatch(str(target)) and not target.is_relative_to(ROOT), "safely external output required")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "fresh empty named output required")
        out = target
        report["bound_direct"] = direct
        report["storage"].update(free_floor_bytes=span.FLOOR, required_initial_free_bytes=span.START,
                                 sampled_abort_bytes=span.ABORT, artifact_cap_bytes=span.CAP,
                                 sample_interval_seconds=span.POLL_SECONDS)
        verify(args, out, report, direct, scope, span)
        report["outcome"] = "pass"
        raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        files = {f.name: scope.regular(f) for f in out.iterdir() if f.is_file()}
        pins = scope.stamp(files)
        ledger = {**pins, "summary.json": scope.digest(raw)}
        scope.write(out / "verification.sha256",
                    "".join(f"{v}  {k}\n" for k, v in sorted(ledger.items())).encode())
        require(scope.stamp(files) == pins, "retained named receipt readback failed")
        scope.write(out / "summary.json", raw)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        report.update(outcome="fail", error=str(error))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as file:
                    file.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
            except OSError as write_error:
                print(f"P116 failure receipt: {write_error}", file=sys.stderr)
        print(f"P116 sector residency: {error}", file=sys.stderr)
        return 1
    print("P116 sector residency PASS: five exact isolated stock-bank modes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
