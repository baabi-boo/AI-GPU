# SPDX-License-Identifier: Apache-2.0
"""Qualify the held second-read failure against a verified source-window sibling."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import random
import re
import runpy
import shlex
import stat
import subprocess

HOME = Path(__file__).resolve().parent
ROOT = HOME.parents[2]
PREV = runpy.run_path(str(HOME / "test_dxa_cold_kpair_second_source_windows.py"))
TMEM = runpy.run_path(str(HOME / "test_dxa_cold_kpair_second_tmem_lease_retire.py"))
HOST = runpy.run_path(str(HOME / "test_dxa_cold_kpair_second_host_result.py"))
_, i32, encode, decode, events, fixtures = HOST["get_sources"](HOME)
need, regular, sha, load, number = (PREV[k] for k in ("need", "regular", "sha", "load", "number"))
SUPERVISOR = ROOT / "sw/common/dxa_process.py"
OWNER = "hw/rtl/dxa/v2/VX_dxa_v2_second_read_failure_owner.sv"
EXTRA = HOME / "product-read-failure-rtl.json"
ORDER_SHA = "d9bfc7a650966a3976421c4059c3284e890863381842c8585ad49317be4f7511"
SPLIT_SHA = "e694b178e0b040bcbe5d8e90a1d717619af90ce2abe2f256c5c384e482fda880"
TOP = "VX_dxa_v2_guarded_cold_kpair_tile"
MODEL = "V" + TOP
HOST_PATH = ROOT / "sw/common/dxa_cold_product.py"
HOST_SHA256 = sha(HOST_PATH)
HOST_ROLES = runpy.run_path(str(HOST_PATH))
SOURCES = tuple(ROOT / path for path in HOST_ROLES["CPP_UNITS"])
PROFILES = {"strict": 900, "serial-extended": 1350}
CASE_LIMIT = 90
CASE_COUNT = 45
INPUT_COUNT = 6
CAPTURE = runpy.run_path(str(HOME / "cold_pair_file_proof.py"))["capture_model"]
FEATURES = ("paid_lease_retire paid_source_retire paid_boot_rearm second_stock_lease second_import "
            "second_readback second_compute second_writeback second_result_readback second_result_auth "
            "second_result_write second_result_verify second_result_write_close second_host_result "
            "second_tmem_lease_retire second_source_windows").split()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def bounded(path, limit):
    with regular(path).open("rb") as stream:
        data = stream.read(limit + 1)
    need(len(data) <= limit, f"oversize input: {path}")
    return data


def receipt(path):
    need(regular(path).stat().st_size <= 4 << 20, f"oversize receipt: {path}")
    return load(path)


def equal(left, right):
    # Python normally equates True and 1 in maps.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def within_limit(elapsed_ns, seconds):
    return type(elapsed_ns) is int and 0 < elapsed_ns <= seconds * 1_000_000_000


def pinned_frontend(ver, version):
    """Check the installation against the source pins without running the wrapper."""
    need(ver.name == "verilator" and ver.parent.name == "bin" and os.access(ver, os.X_OK)
         and version == HOST_ROLES["VERILATOR_VERSION"] and sha(ver) == HOST_ROLES["VERILATOR_WRAPPER"],
         "expected the pinned Verilator wrapper and exact version")
    inputs = {}
    for role, expected in HOST_ROLES["VERILATOR_INPUTS"].items():
        path = ver.parent.parent / role
        need(sha(path) == expected, "changed pinned Verilator input: " + role)
        inputs[str(path)] = expected
    return inputs


def roles(paths):
    return {str(p.relative_to(ROOT)): sha(p) for p in paths}


def recipe(directory, tools, include, features, roster):
    """Reconstruct every literal invocation, including assertions and split mode."""
    ver, cfg = tools
    rtl, obj = ROOT / "hw/rtl", directory / "obj"
    parms = ["-GENABLE_HOST_RESULT=1'b1", *(f"-GENABLE_{k.upper()}=1'b1" for k in features)]
    parms.insert(5, "-GREQUIRE_IMPORT_WRITE_ORIGIN=1'b1")
    defines = ["-DAIGPU_DXA_PAID_RESULT=1", *(f"-DAIGPU_DXA_{k.upper()}=1" for k in features),
               "-DAIGPU_DXA_RAW_PROFILE=3"]
    front = [
        ver, "--cc", "--assert", "--language", "1800-2012", "--x-initial", "unique", "--x-assign", "unique",
        "-Wall", "-DASSERTIONS", "-DSIMULATION", "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64",
        *("-I" + str(path) for path in (cfg / "hw", rtl, rtl / "libs", rtl / "tmem", rtl / "tcu/v2")),
        ROOT / "hw/unittest/verilator.vlt.in", "--Mdir", obj, "--top-module", TOP, *parms,
        "-GRAW_RECORD_PROFILE=3", "--output-split", "20000", *(ROOT / name for name in roster),
    ]
    archive, runtime = obj / (MODEL + "__ALL.a"), obj / "libverilated.a"
    stages = {
        "verilator-version": [ver, "--version"],
        "product-translate": front,
        "compile-product-rtl": [
            "/usr/bin/make", "-C", obj, "-j1", "-f", MODEL + ".mk", "-f", directory / "split-no-pch.mk",
            "VM_DEFAULT_RULES=0", "VM_PARALLEL_BUILDS=1", "OBJCACHE=", "CXX=/usr/bin/g++",
            "LINK=/usr/bin/g++", "AR=/usr/bin/ar --thin", "OPT_FAST=-O0", "OPT_SLOW=-O0",
            archive.name, runtime.name,
        ],
        "model-members": ["/usr/bin/ar", "t", archive.relative_to(directory)],
        "runtime-members": ["/usr/bin/ar", "t", runtime.relative_to(directory)],
    }
    compiled = []
    for source in SOURCES:
        target = directory / (source.stem + ".o")
        stages["compile-" + source.stem] = [
            "/usr/bin/g++", "-std=c++17", "-O0", "-Wall", "-Wextra", "-Werror", "-pedantic",
            *defines, "-I" + str(obj), "-I" + str(ROOT / HOST_ROLES["CLIENT_INCLUDE"]),
            "-isystem", include, "-isystem", include / "vltstd", "-c", source, "-o", target,
        ]
        compiled.append(regular(target))
    stages["link"] = ["/usr/bin/g++", *compiled, archive, runtime, "-pthread", "-lpthread", "-latomic",
                      "-o", directory / "dxa-cold-kpair-sim"]
    return {name: list(map(str, argv)) for name, argv in stages.items()}


def inspect_generated(directory, commands, opens):
    obj = directory / "obj"
    meta = obj / (MODEL + "__verFiles.dat")
    observed, invocation = {}, []
    for line in bounded(meta, 4 << 20).decode().splitlines():
        if line.startswith("S "):
            fields = shlex.split(line)
            role = regular(Path(fields[-1]))
            need(str(role) not in observed and role.stat().st_size == number(fields[1]),
                 "duplicate open or unexpected byte count")
            observed[str(role)] = sha(role)
        elif line.startswith("C "):
            invocation.append(shlex.split(line))
    need(observed == opens and invocation == [["C", " ".join(commands["product-translate"][1:])]],
         "generated source records disagree with exact opens or literal invocation")
    return inspect_archives(directory, commands)


def inspect_archives(directory, commands):
    obj = directory / "obj"
    include = Path(commands["verilator-version"][0]).parents[1] / "share/verilator/include"
    classes = bounded(obj / (MODEL + "_classes.mk"), 4 << 20).decode()
    expected = HOST_ROLES["split_objects"](classes, MODEL)
    members, contents = {}, set()
    for label in ("model", "runtime"):
        argv = commands[label + "-members"]
        with regular(directory / argv[-1]).open("rb") as archive:
            need(archive.read(8) == b"!<thin>\n", "expected the split thin archive")
        listing = bounded(directory / (label + "-members.log"), 4 << 20)
        need(listing == "".join(name + "\n" for name in expected[label]).encode(),
             label + " archive members differ from generated classes")
        need(subprocess.check_output(argv, cwd=directory, timeout=30) == listing,
             "archive contents differ from retained inventory")
        for name in expected[label]:
            obj_file = regular(directory / name)
            need(obj_file.parent == obj and obj_file.suffix == ".o" and name not in members
                 and name == str(obj_file.relative_to(directory)), "invalid linked object")
            dependency = obj_file.with_suffix(".d")
            unit = obj_file.with_suffix(".cpp").name
            source = unit if label == "model" else str(include / unit)
            HOST_ROLES["check_split_object"](obj_file, bounded(dependency, 4 << 20).decode(), source, contents)
            members[name] = sha(dependency)
    return members


def linkage_digest(directory, members):
    """Include each object payload, since a thin archive records paths only."""
    names = [*members, *(p.stem + ".o" for p in SOURCES), "obj/" + MODEL + "__ALL.a", "obj/libverilated.a"]
    return digest("".join(f"{sha(directory / name)}  {name}\n" for name in sorted(names)).encode())


def inspect_build(binary, record, ident, active, *, revoke=False):
    directory = binary.parent
    # Check directory entries directly. A dangling symlink still marks a failed build.
    need(binary.name == "dxa-cold-kpair-sim" and record == directory / "build-receipt.json"
         and directory / "build-failure.json" not in directory.iterdir(), "expected adjacent successful build")
    with regular(binary).open("rb") as executable:
        need(executable.read(4) == b"\x7fELF" and os.access(binary, os.X_OK)
             and not binary.stat().st_mode & (stat.S_ISUID | stat.S_ISGID), "expected executable model ELF")
    data = receipt(record)
    stages = data["commands"]
    profile = data["resource_profile"]
    need(profile in PROFILES, "invalid serial build profile")
    ver = regular(Path(stages["verilator-version"]["argv"][0]))
    version = bounded(directory / "verilator-version.log", 4096)
    tool_inputs = pinned_frontend(ver, version)
    include = (ver.parent / "../share/verilator/include").resolve(strict=True)
    cfg_arg = stages["product-translate"]["argv"][14]
    cfg = Path(cfg_arg.removeprefix("-I")).parent
    config = bounded(cfg / "config.mk", 1 << 20).decode()
    for name, value in (("VORTEX_HOME", ROOT), ("PROFILE", "aigpu-b2-tile"), ("XLEN", "64")):
        need(re.findall(r"^" + name + r"\s*[:+?]?=\s*(\S+)\s*$", config, re.M) == [str(value)],
             "configured candidate mismatch: " + name)
    manifest = HOME / "product-rtl.json"
    table = receipt(manifest)
    features = list(FEATURES)
    if active:
        need(receipt(EXTRA) == [[OWNER, sha(ROOT / OWNER)]], "changed companion role")
        table.insert(-1, [OWNER, sha(ROOT / OWNER)])
        features.append("second_read_failure")
    if revoke:
        need(active, "error-side revocation requires the second read failure observer")
        features.append("second_source_error_revoke")
    roster = [name for name, _ in table]
    need(len(set(roster)) == len(roster) == 133 + int(active)
         and digest(("\n".join(roster) + "\n").encode()) == (ORDER_SHA if active else PREV["ROLE_SHA"]),
         "wrong ordered product manifest")
    opens = {str(ROOT / name): want for name, want in table}
    for path in (ROOT / "hw/rtl/VX_scope.vh", ROOT / "hw/rtl/VX_platform.vh", ROOT / "hw/unittest/verilator.vlt.in"):
        opens[str(path)] = sha(path)
    opens.update(tool_inputs)
    expected = recipe(directory, (ver, cfg), include, features, roster)
    need(set(stages) == set(expected) and sha(directory / "split-no-pch.mk") == SPLIT_SHA,
         "wrong build stages or split recipe")
    limits = {"compile-product-rtl": PROFILES[profile], "product-translate": 230}
    metrics = ("elapsed_ns", "peak_child_kib_so_far", "disk_free_after")
    for name, argv in expected.items():
        stage = stages[name]
        log = regular(directory / (name + ".log"))
        limit = limits.get(name, 180)
        need(log.stat().st_size <= 32 << 20 and all(type(stage[key]) is int and stage[key] > 0 for key in metrics)
             and within_limit(stage["elapsed_ns"], limit)
             and equal(stage, dict(argv=argv, exit_code=0, output_sha256=sha(log),
                                   timeout_seconds=limit, **{k: stage[k] for k in metrics})),
             "wrong invocation, status or build log: " + name)
    need(not re.search(rb"(?im)^\s*%(?:warning|error)", bounded(directory / "product-translate.log", 32 << 20)),
         "unresolved product translation diagnostics")
    required = dict(source_head=ident[0], source_tree=ident[1], result_egress=True, write_error_close=False,
                    second_slot=False, raw_profile=3, require_import_write_origin=True,
                    resource_profile=profile, supervisor_sha256=sha(SUPERVISOR),
                    manifest_sha256=sha(manifest), ordered_rtl=roster, actual_opens=opens, cpp_roles=roles(SOURCES),
                    model_members=inspect_generated(directory, expected, opens),
                    header_sha256=sha(directory / "obj" / (MODEL + ".h")), elf_sha256=sha(binary), commands=stages,
                    second_host_egress_headers=roles([HOME / "dxa_cold_kpair_second_host_frame.h",
                                                      HOME / "dxa_cold_kpair_sim_runner.h"]),
                    second_tmem_evidence_header=roles([HOME / "dxa_cold_kpair_second_tmem_evidence.h"]),
                    second_source_evidence_header=roles([HOME / "dxa_cold_kpair_second_source_evidence.h"]),
                    **dict.fromkeys(features, True))
    HOST_ROLES["check_compiler_logs"](directory, MODEL, ver)
    required["compile_inputs_sha256"] = HOST_ROLES["compiler_inputs"](directory, MODEL, required["model_members"])
    if active:
        required["second_read_failure_manifest_sha256"] = sha(EXTRA)
    need(equal(data, required), "unexpected or missing build evidence")
    return dict(elf_sha256=data["elf_sha256"], build_sha256=sha(record), profile=profile,
                configured_sha256=sha(cfg / "config.mk"), tool_sha256=sha(ver.with_name("verilator_bin")),
                generated_sha256=sha(directory / "obj" / (MODEL + "__verFiles.dat")),
                linkage_sha256=linkage_digest(directory, data["model_members"]),
                roles=len(roster), opens=len(opens), members=len(data["model_members"]))


REPORT = "--second-read-failure"
DENY = "--second-read-failure-deny-control"
COLLATERAL = "--second-read-failure-collateral-control"
LATE = "--second-read-failure-held-fault-control"
INJECT = "--fail-second-result-read"
WINDOWS = "--second-source-windows"
FRAME = "--framed-results"
RAW = "--binary-result"
AUDITS = ("--audit-second-host-pins", "--audit-second-verify-pins", "--audit-second-write-pins")
TERMINAL = "SECOND_READ_FAILURE"
PREFIX = b"DXA_COLD_KPAIR_"
FULL = ("paired_frame", "first_raw_with_pair", "result_read_media_error")
PAIR_EVENTS = (
    "SIM LEASE_CLOSE SOURCE_CLOSE BOOT_REARM SECOND_LEASE SECOND_IMPORT SECOND_READBACK SECOND_WRITEBACK "
    "SECOND_RESULT_READBACK SECOND_RESULT_AUTH SECOND_RESULT_WRITE_PHY SECOND_RESULT_WRITE SECOND_RESULT_VERIFY "
    "SECOND_VERIFY_INSTALL SECOND_VERIFY_REVOKE SECOND_VERIFY_PHY SECOND_WRITE_CLOSE_INSTALL SECOND_WRITE_CLOSE_REVOKE "
    "SECOND_RESULT_WRITE_CLOSE SECOND_HOST SECOND_HOST_DATA SECOND_TMEM_LEASE_RETIRE SECOND_TMEM_STOCK "
    "SECOND_SOURCE SECOND_SOURCE_CFG SECOND_SOURCE_GUARD SECOND_SOURCE_FEED SECOND_SOURCE_PHY IMPORT PAYLOAD"
).split()


def command(binary, first, second=None, mode=None, options=()):
    pair = ["--second-gzip-input", str(second)] if second else []
    return [str(binary), *([mode] if mode else []), "--codec", "gzip", *pair, *options, str(first)]


def stored_cases(on, off, first, second):
    # Source-window evidence extends the retirement command by one flag.
    result = {}
    flags = ["--second-tmem-lease-retire", *AUDITS]
    for label, exe in (("on", on), ("off", off)):
        result["ordinary_first_" + label] = (command(exe, first), 0)
        result["raw_first_" + label] = (command(exe, first, mode=RAW), 0)
    for name, mode, extra, program, code in (
        (FULL[0], FRAME, [], on, 0),
        (FULL[1], RAW, [], on, 0),
        (FULL[2], FRAME, [INJECT], on, 2),
        ("compiled_off_refuses_source_windows", FRAME, [], off, 1),
    ):
        result[name] = (command(program, first, second, mode, [*flags, *extra, WINDOWS]), code)
    return result


def previous_proof(binary, record, ident):
    """Require P246, its raw cases and its same-candidate P245 proof before launching."""
    directory = binary.parent / "file-proof"
    proof_path = directory / "receipt.json"
    proof = receipt(proof_path)
    old = regular(Path(proof["cases"]["raw_first_off"]["argv"][0]))
    old_record = old.parent / "build-receipt.json"
    _, _, _, _, compiled, prior, reference, p245 = PREV["bind"](binary, record, old, old_record, ROOT)
    need(HOST["verify_build"](binary, record, True, sha, HOME, second_tmem=True, second_source=True) == compiled
         and HOST["verify_build"](old, old_record, True, sha, HOME, second_tmem=True) == prior,
         "predecessor failed independent build verification")
    first, second = directory / "first.input", directory / "second.input"
    raw = fixtures("lz4")[0]
    changed = bytes(byte ^ ((69 * i + 157) & 255) for i, byte in enumerate(raw))
    for path, expected in ((first, raw), (second, changed)):
        need(sha(path) == p245[path.stem + "_input_sha256"] == sha(reference.parent / path.name)
             and gzip.decompress(bounded(path, 161)) == expected, "changed predecessor input")
    cases, evidence = {}, {}
    for name, (argv, status) in stored_cases(binary, old, first, second).items():
        out, log = directory / (name + ".output"), directory / (name + ".log")
        output, stderr = bounded(out, 65536), bounded(log, 65536)
        cases[name] = dict(argv=argv, exit_code=status, stdout_sha256=sha(out), stderr_sha256=sha(log))
        need(not status or not output, "failed predecessor emitted a payload")
        if name == FULL[2]:
            evidence[name] = PREV["read_media_evidence"](stderr, second.read_bytes())
        elif name in FULL[:2]:
            evidence[name] = PREV["clean_evidence"](stderr, second.read_bytes(), TMEM["exact_stock_trace"])
        elif status:
            need(stderr == PREV["USAGE"], "missing P245 compiled-off refusal")
    need(equal(proof, dict(source_head=ident[0], source_tree=ident[1], manifest_sha256=compiled["manifest_sha256"],
                           on_elf_sha256=sha(binary), off_elf_sha256=sha(old), on_build_sha256=sha(record),
                           off_build_sha256=sha(old_record), predecessor_file_proof_sha256=sha(reference),
                           first_input_sha256=sha(first), second_input_sha256=sha(second), cases=cases,
                           actual_source_evidence=evidence)), "changed P246 proof, invocation or retained raw bytes")
    return sha(proof_path)


def bind(on, on_record, off, off_record):
    ident = PREV["source_ident"](ROOT)
    need(sha(HOST_PATH) == HOST_SHA256 and len(SOURCES) == len(set(SOURCES)) == 4,
         "changed shared host compilation roles")
    enabled = inspect_build(on, on_record, ident, True)
    disabled = inspect_build(off, off_record, ident, False)
    need(enabled["elf_sha256"] != disabled["elf_sha256"]
         and all(enabled[k] == disabled[k] for k in ("configured_sha256", "tool_sha256", "profile")),
         "expected independent sibling builds under the same configuration and tools")
    return dict(source_head=ident[0], source_tree=ident[1], on=enabled, off=disabled,
                on_elf_sha256=enabled["elf_sha256"], off_elf_sha256=disabled["elf_sha256"],
                on_build_sha256=enabled["build_sha256"], off_build_sha256=disabled["build_sha256"],
                predecessor_file_proof_sha256=previous_proof(off, off_record, ident),
                supervisor_sha256=sha(SUPERVISOR), host_roles_sha256=HOST_SHA256,
                checker_sha256=sha(Path(__file__).resolve()))


def run_case(supervisor, seen, directory, name, argv, expected):
    """Retain separate bounded streams and insist on a clean child tree."""
    need(name not in seen, "repeated case")
    out, log = directory / (name + ".output"), directory / (name + ".log")
    process, elapsed = CAPTURE(supervisor, directory, name, argv)
    need(process.returncode == expected, f"{name}: got exit {process.returncode}, wanted {expected}")
    output, stderr = process.stdout, process.stderr
    need(not expected or not output, name + ": failed run emitted stdout")
    seen[name] = dict(argv=argv, exit_code=process.returncode, stdout_sha256=sha(out), stderr_sha256=sha(log),
                      elapsed_ns=elapsed)
    return output, stderr


def payload(bytes_out, trace, first, second):
    left, right = HOST["decode_frame"](bytes_out)
    a, b = trace["PAYLOAD"], trace["SECOND_HOST"]
    need(left == dict(slot=1, desc=number(a["descriptor"]), install=0, write=number(a["export_tag"]),
                      read=number(a["verify_tag"]), close=0, epoch=number(a["epoch"]), prepare=0, dst=768,
                      data=i32(first).hex()) and a["paid"] == "1" and a["dst"] == "768",
         "first result does not match the paid identity and independent I32 result")
    need(right == dict(slot=2, desc=number(b["desc"]), install=number(b["install_tag"]),
                       write=number(b["write_tag"]), read=number(b["read_tag"]), close=number(b["close_tag"]),
                       epoch=number(b["epoch"]), prepare=number(b["prepare_id"]), dst=832, data=i32(second).hex())
         and 0 < left["epoch"] < right["epoch"] and right["prepare"] > 0
         and right["close"] == right["install"] ^ 0x3D and b["paid"] == b["visible"] == "1"
         and b["held"] == "11" and b["dst"] == "832"
         and trace["SECOND_HOST_DATA"] == dict(visible=right["data"], paid=right["data"]),
         "second result does not match the paid identity and independent I32 result")
    return [digest(bytes.fromhex(record["data"])) for record in (left, right)]


def first_payments(trace):
    """The file runner fixes the first identity, even when a later failure suppresses stdout."""
    epoch, prepare = 0x15E09031, 0x1E2A0BEA
    next_epoch, next_prepare = str(epoch + 1), str(prepare + 1)
    packet = dict(paid="1", held="11", epoch=str(epoch), descriptor=str(0x72))
    need(trace["IMPORT"] == dict(status="0", de_status="0", gzip_status="0", tmem_paid="3", rows="3")
         and trace["PAYLOAD"] == dict(**packet, dst="768", export_tag=str(0x9B), verify_tag=str(0x87)),
         "wrong first import or host payment")
    need(trace["LEASE_CLOSE"] == dict(**packet, prepare_id=str(prepare), status="0", stock_seen="3",
                                      live_payload_samples="12", boundary_live="1", early_departure="0",
                                      close_timeout="0")
         and trace["SOURCE_CLOSE"] == dict(paid="1", held="11", boot_id=str(epoch), epoch=str(epoch),
                                            lease_boundary_live="1", early_departure="0", timeout="0")
         and trace["BOOT_REARM"] == dict(accepted="1", paid="1", raw_paid="1", raw_boot_id=next_epoch,
                                          held="11", boot_id=next_epoch, committed="3", verified="3",
                                          timeout="0", early_blocked="12"),
         "missing first lease, source or rearm payment")
    return next_epoch, next_prepare


def wire_event(name, fields):
    return PREFIX + name.encode() + b" " + " ".join(f"{k}={v}" for k, v in fields.items()).encode() + b"\n"


def feeder_reads(size, first):
    """The first frame at 0x25f needs one byte before alignment. The second starts at 0x240."""
    need(0 < size <= 161, "invalid gzip frame span")
    prefix = 1 if first else 0
    words, tail = divmod(size - prefix, 8)
    return prefix + words + tail.bit_count()


def result_token(first_size, second_size):
    """Count channel-one requests before the second verify response in this file runner."""
    def odd_fragments(size, first):
        # Only beats 9 and 11 use this channel. The first frame skips
        # 31 bytes of beat 9. No aligned access crosses a beat boundary.
        initial = 33 if first else 64
        last = size - initial - 64
        return feeder_reads(min(size, initial), first) + (feeder_reads(last, False) if last > 0 else 0)

    # Two boots write and verify both odd beats. Beat 13 contributes
    # the result write and read. The two descriptors cannot overlap
    # odd beats and equal addresses serialize, so slot zero is reused.
    generation = 8 + 2 + odd_fragments(first_size, True) + odd_fragments(second_size, False)
    return str((generation % 8) << 3)


def file_schedule(trace, source, size, failed):
    """Specialize P246's validated lanes and tags to the fixed media and always-ready file driver."""
    rows = PREV["trace_rows"](trace["SECOND_SOURCE_GUARD"], 5)
    takes = [(tick, lane, tag, beat) for tick, lane, reply, tag, beat in rows if not reply]
    paid = {(lane, tag): tick for tick, lane, reply, tag, _ in rows if reply}
    feed, stock = trace["SECOND_SOURCE_FEED"], trace["SECOND_TMEM_STOCK"]
    consume = source["consume"]
    last, terminal = number(feed["last_cycle"]), number(feed["terminal_cycle"])
    need(source["install_paid"] + 2 <= consume and last + 2 <= terminal and terminal + 2 <= source["handoff"],
         "file source install, terminal or handoff too early")

    # Four issue edges, eight medium ticks and four response edges
    # even on a row hit. A beat frees two edges before Guard payment.
    minimum = 4 + 8 + 4
    previous, drained = {}, 0
    words, tail = divmod(size, 8)
    widths = [8] * words + [part for part in (4, 2, 1) if part & tail]
    need(len(takes) == len(widths), "file source admission count")
    for index, (tick, lane, tag, beat) in enumerate(takes):
        need(lane == index % 2 and (index >= 2 or tick == consume + 3 + index),
             "unexpected file source admission order or initial cycle")
        payment = paid[lane, tag]
        need(payment >= tick + minimum, "file source response before the minimum media latency")
        need(beat not in previous or payment >= previous[beat] + minimum - 2,
             "file source same-beat payment too early")
        previous[beat] = payment

        # Reissuing a slot exposes the load three cycles earlier. The
        # last slots have no reissue. Carry their earliest possible
        # loads forward and require the whole stream to fit by last.
        ready = max(payment + 2, drained)
        load = takes[index + 2][0] - 3 if index + 2 < len(takes) else ready
        need(load >= ready and (index != 0 or load == ready), "impossible file source serializer load")
        drained = load + widths[index]
    need(drained <= last, "file serializer missed the last byte")

    # Four held reports precede C2. Both the write and C3 read must
    # traverse the Guard. Success still owes write close and host pay.
    held = 11
    write = terminal + 4 * (held + 1) + 1
    after_write = write + 2 + minimum + 2 + held + 1
    earliest = max(after_write, source["handoff"]) + 4 + minimum + 4 + held
    latest = number(trace["SIM"]["cycles"]) if failed else number(stock["second_host_cycle"]) - (5 + 2 + 2 * held)
    need(earliest <= latest, "file verification before result transfer")


def traffic(trace, first, second, failed):
    """Count 8/4/2/1-byte feeder reads plus boot and result beats for both images."""
    total = trace["SIM"]
    cycles = number(total["cycles"])
    fixed = 2 * (3 + 1)
    second_reads = feeder_reads(len(second), False)
    requests = fixed + feeder_reads(len(first), True) + second_reads
    need(0 < cycles < 20000 and total == dict(
            outcome="device_failure" if failed else "complete", cycles=str(cycles),
            commands="24" if failed else "28", phy_writes=str(fixed), phy_reads=str(requests),
            phy_paid=str(requests + fixed), media_idle="1", host_paid="17" if failed else "21",
            undrained="0", verified_bytes="0" if failed else "64", write_closed="1",
            prepare_held="11", boot_held="11", verify_held="11", timed_out="0"),
         "ordinary paired outcome, traffic, timeout or response debt")
    guard = trace["SECOND_SOURCE_GUARD"]
    guard_rows = PREV["trace_rows"](guard, 5)
    cfg = PREV["trace_rows"](trace["SECOND_SOURCE_CFG"], 11)
    source = trace["SECOND_SOURCE"]
    need(number(trace["SECOND_SOURCE_PHY"]["source_reads"]) == second_reads
         and all(PREV["ledger"](guard[f"retired{lane}"]) == {0xD0} for lane in (0, 1))
         and [(r[1], r[3]) for r in cfg[:2]] == [(0, 0xA1), (1, 0xC1)]
         and guard_rows and number(source["consume"]) < guard_rows[0][0]
         < number(trace["SECOND_SOURCE_FEED"]["terminal_cycle"]) < number(source["handoff"]),
         "wrong feeder count, retired tags or first two stock CFG takes")


def paid_tail(trace, identity, failed):
    """Require the full release sequence on success, and each explicit zero on failure."""
    stock = trace["SECOND_TMEM_STOCK"]
    quiet = dict(phy_reads="0", phy_writes="0", phy_paid="0", fault_retired="0", probe="0")
    tags = dict(install_tag=str(0xB5), write_tag=str(0x62), read_tag=str(0x55), close_tag=str(0xB5 ^ 0x3D))
    maintenance = trace["SECOND_RESULT_WRITE_CLOSE"]["maintenance"]
    expected = {
        "SECOND_WRITE_CLOSE_REVOKE": dict(paid="1", status="1", tag=tags["close_tag"],
                                          enable="0", read="0", write="0", base="0", end="0"),
        "SECOND_RESULT_WRITE_CLOSE": dict(**identity, **quiet, **tags, base="832", end="896", cfg_paid="1",
                                          cfg_status="1", fenced="1", closed="1", allocation_live="1",
                                          maintenance=maintenance, host_packets="0"),
        "SECOND_HOST": dict(**{k: v for k, v in identity.items() if k != "status"}, **quiet, **tags, dst="832",
                            visible="1", read_revoke_paid="1", write_revoke_paid="1", write_close_paid="1",
                            allocation_live="1", replay_blocked="4", alias_denied="0"),
        "SECOND_TMEM_LEASE_RETIRE": dict(**identity, **quiet, region="1", owner="2", stock_seen="3",
                                         lower_paid="1", fenced="1", stock_empty="1", reuse="1", allocation_live="0",
                                         lease_confirmed="0", alias_denied="0", repeat_retire_blocked="4",
                                         third_setup_blocked="4", third_host_blocked="4"),
    }
    for key, row in expected.items():
        need(trace[key] == (dict.fromkeys(row, "0") if failed else row), "unowned release or visibility: " + key)
    lower = ("second_host_cycle", "retire_cmd_cycle", "lower_cmd_cycle", "lower_cmd_id", "lower_paid_cycle",
             "lower_rsp_id", "lower_status", "lower_stock_seen", "public_paid_cycle", "reuse_cycle")
    header = ("first_host_cycle setup_cmd_cycle setup_paid_cycle replay_probe_cycle row_fault_cycle replay_denied "
              "replay_epoch replay_prepare_id replay_desc replay_tag fresh_cookie_ready stale_cookie "
              "stale_cookie_denied native_lease_fault_samples raw_access_samples").split()
    need(set(stock) == {*header, *lower, "setup", "retire"}, "unrecognized allocator trace")
    if failed:
        need(trace["SECOND_HOST_DATA"] == dict(visible="", paid="") and stock["retire"] == ""
             and all(stock[k] == "0" for k in lower), "failed read emitted data or allocator traffic")
    else:
        clocks = TMEM["exact_stock_trace"](stock["retire"], True)
        need(number(maintenance) <= number(trace["SIM"]["cycles"])
             and stock["lower_cmd_id"] == stock["lower_rsp_id"] == identity["prepare_id"]
             and number(trace["SECOND_SOURCE"]["handoff"]) < number(stock["second_host_cycle"])
             < number(stock["retire_cmd_cycle"]) < number(stock["lower_cmd_cycle"]) < clocks[0]
             and number(trace["SECOND_SOURCE"]["ack"]) + 4 == number(trace["SIM"]["cycles"]),
             "unowned write revoke, host consumption or retirement")


def audit_pair(result, first_gz, second_gz, failed):
    """Check retained physical events and identities before using a differential trace."""
    output, log = result
    trace = events(log)
    need(list(trace) == PAIR_EVENTS and log == b"".join(wire_event(k, v) for k, v in trace.items()),
         "missing, extra or noncanonical unselected event")
    first, second = gzip.decompress(first_gz), gzip.decompress(second_gz)
    expected = i32(second)
    data = encode(expected)
    total = trace["SIM"]
    epoch, prepare = first_payments(trace)
    traffic(trace, first_gz, second_gz, failed)
    setup, stock = trace["SECOND_LEASE"], trace["SECOND_TMEM_STOCK"]
    clocks = TMEM["exact_stock_trace"](stock["setup"], False)
    need(0 < number(stock["first_host_cycle"]) < number(stock["setup_cmd_cycle"]) < clocks[0]
         < clocks[-1] < number(stock["setup_paid_cycle"]) and setup["live"] == setup["paid"] == "1"
         and trace["PAYLOAD"]["paid"] == "1", "missing paid first packet or second stock lease")
    if failed:
        source = PREV["read_media_evidence"](log, second_gz)["summary"]
        need(not output and all(source[k] == 0 for k in ("fault", "timeout", "close_held", "quiet_tail_samples"))
             and source["install_held"] == 11 and source["consume"] < source["handoff"] < number(total["cycles"]),
             "ordinary failure must follow a successful spent source")
        digests = []
    else:
        source = PREV["clean_evidence"](log, second_gz, TMEM["exact_stock_trace"])["summary"]
        digests = payload(output, trace, first, second)
    file_schedule(trace, source, len(second_gz), failed)
    auth, write, pins = (trace[key] for key in ("SECOND_RESULT_AUTH", "SECOND_RESULT_WRITE", "SECOND_RESULT_WRITE_PHY"))
    need(number(stock["setup_paid_cycle"]) < source["install_cmd"]
         and str(source["epoch"]) == epoch and str(source["prepare_id"]) == prepare
         and source["source_tag"] == (0xE3 ^ 0x40)
         and setup == dict(paid="1", raw_paid="1", raw_prepare_id=prepare, live="1", held="11",
                           prepare_id=prepare, status="0", stock_seen="3", alloc="0", query="0", timeout="0")
         and trace["SECOND_IMPORT"] == dict(accepted="1", paid="1", held="11", epoch=epoch,
                                            tag=str(source["source_tag"]), status="0", tmem_paid="3",
                                            write_mask="65535", timeout="0", lease_live="1"),
         "source, new lease or paid second import does not match")
    identity = dict(accepted="1", paid="1", held="11", epoch=epoch, status="0", timeout="0")
    desc = str(0x24)
    need(trace["SECOND_READBACK"] == dict(**identity, prepare_id=prepare, tag=str(0x40),
                                         stock_paid="3", corrected="0", rows=second.hex())
         and trace["SECOND_WRITEBACK"] == dict(**identity, desc=desc, st_paid="1", st_status="0",
                                               mask="255", tile=expected.hex())
         and trace["SECOND_RESULT_READBACK"] == dict(**identity, prepare_id=prepare, desc=desc,
                 tag=str(0x52), ld_paid="1", ld_status="0", ce="0", ue="0",
                 row=expected.hex()), "paid stock rows or writeback differ from independent operands and result")
    need(auth == dict(**identity, prepare_id=prepare, desc=desc, tag=str(0xB5), cfg_paid="1", cfg_status="0")
         and trace["SECOND_WRITE_CLOSE_INSTALL"] == dict(paid="1", status="0", tag=auth["tag"],
                                                        enable="1", read="0", write="1", base="832", end="896")
         and write == dict(**identity, prepare_id=prepare, desc=desc, tag=str(0x62), dst="832",
                           write_paid="1", write_status="0", primary_commits="1", second_accepted="1",
                           second_commits="1", second_errors=str(int(failed))), "unowned C2 authorization or write")
    need(pins == dict(beat="13", captured="1", paid_writes="1", paid_reads="1", injected_write_errors="0",
                      scope_probe="0", fault_retired="0", codeword=data.hex()) and decode(data) == expected,
         "paid native WRITE not bound to computed second payload")
    verify, phy = trace["SECOND_RESULT_VERIFY"], trace["SECOND_VERIFY_PHY"]
    err = str(int(failed))
    read = 0x55
    need(verify == dict(accepted="1", paid="1", held="11", epoch=epoch, prepare_id=prepare,
                        desc=write["desc"], write_tag=write["tag"], read_tag=str(read), dst="832", status=err,
                        cfg_install_paid="1", read_paid="1", cfg_revoke_paid="1", read_status="5" if failed else "0",
                        corrected="0", verified_bytes="0" if failed else "64", timeout="0", alias_denied="0",
                        fault_retired="0", data="" if failed else expected.hex()), "wrong paid read verification")
    need(trace["SECOND_VERIFY_INSTALL"] == dict(paid="1", status="0", tag=str(read ^ 0x40),
                                                              enable="1", read="1", write="0", base="832", end="896")
         and trace["SECOND_VERIFY_REVOKE"] == dict(paid="1", status="1", tag=str(read ^ 0x20),
                                                  enable="0", read="0", write="0", base="0", end="0"),
         "wrong C3 install or revoke")
    token = result_token(len(first_gz), len(second_gz))
    need(phy == dict(issued="1", paid="1", beat="13", lane="1", bank="0", row="0", column="6",
                     token=token, return_token=token, read_error=err, accepted_reads="1",
                     paid_reads="1", committed_writes="1", injected_read_errors=err,
                     codeword=(bytes(72) if failed else data).hex()),
         "wrong C3 physical read request or paid completion")
    TMEM["exact_retire_fault_observation"]("read_media_error" if failed else "framed", stock, trace)
    paid_tail(trace, dict(**identity, prepare_id=prepare, desc=desc), failed)
    return dict(total=total, result_sha256=digests, source=source, verify=verify, phy=phy)


def terminal(before, after, denied, fault=None):
    """Predict the entire stream, including the exact edge at which any extra fault appears."""
    legacy = events(before)
    total = legacy["SIM"]
    verify = legacy["SECOND_RESULT_VERIFY"]
    source = legacy["SECOND_SOURCE"]
    cycle = number(total["cycles"])
    held = 128 if denied else 11
    paid_cycle = 0 if denied else cycle + 1 + held
    tail = 0 if denied else 64
    values = dict(epoch=number(verify["epoch"]), prepare_id=number(verify["prepare_id"]),
                  source_tag=number(source["source_tag"]), desc=number(verify["desc"]),
                  write_tag=number(verify["write_tag"]), read_tag=number(verify["read_tag"]),
                  dst=832, op=0, read_status=5, installed=3, revoked=0, cfg_owed=0, guard_owed=0,
                  verify_owed=0, data_fenced=1, read_revoked=1, write_grant_live=1, host_visible=0,
                  tmem_live=1, reuse=0, reset_required=1, ownership_known=1, cleanup_fault=0,
                  verify_cycle=cycle, offer_cycle=cycle + 1, paid_cycle=paid_cycle, held=held,
                  paid=int(not denied), timeout=int(denied), quiet_tail_samples=tail)
    total["cycles"] = str(cycle + held if denied else paid_cycle + tail)
    if denied:
        total.update(outcome="protocol_fault", undrained="1", timed_out="1")

    expected = before.splitlines(keepends=True)
    need(expected[0].startswith(PREFIX + b"SIM ") and TERMINAL not in legacy, "bad legacy baseline")
    extra = {}
    if fault is not None:
        need(not denied and fault in ("collateral", "late_fault"), "invalid independent fault case")
        late = fault == "late_fault"
        first_stall = cycle + 1 if late else cycle - number(verify["held"])
        replay = first_stall + 1
        extra = dict(replay_cycle=replay, replay_tag=number(legacy["SECOND_RESULT_READBACK"]["tag"]),
                     row_fault_cycle=replay + 1, owner_fault_cycle=replay + 2, late=int(late),
                     write_grant_live=0, write_revoked=0, tmem_live=1, reuse=0)
        total["outcome"] = "protocol_fault"
        if not late:
            values.update(write_grant_live=0, ownership_known=0, cleanup_fault=1)
            verify["fault_retired"] = "1"
            expected[list(legacy).index("SECOND_RESULT_VERIFY")] = wire_event("SECOND_RESULT_VERIFY", verify)
    expected[0] = wire_event("SIM", total)
    position = list(legacy).index("SECOND_SOURCE_PHY") + 1
    expected.insert(position, wire_event(TERMINAL, values))
    if extra:
        expected.insert(position + 1, wire_event(TERMINAL + "_FAULT", extra))
    need(after == b"".join(expected), "diagnostic or inherited trace does not match the paid failure")
    return dict(terminal=values, fault=extra) if extra else values


def tamper_controls(before, after, evidence, fault=None):
    """Each substitution is an in-memory checker control, never an RTL execution."""
    name = TERMINAL + ("_FAULT" if fault else "")
    original = next(row for row in after.splitlines(keepends=True) if row.startswith(PREFIX + name.encode() + b" "))
    changes = dict(missing=b"", duplicate=original * 2)
    keys = ("epoch", "prepare_id", "source_tag", "write_tag", "read_tag", "dst", "read_status",
            "revoked", "verify_owed", "reuse", "reset_required", "ownership_known", "offer_cycle",
            "paid_cycle", "held", "paid", "timeout", "quiet_tail_samples")
    for key in (evidence if fault else keys):
        value = evidence[key]
        change = value ^ (128 if key.endswith("_tag") else 1)
        changes[key] = original.replace(f" {key}={value}".encode(), f" {key}={change}".encode())
    for key, substitute in changes.items():
        need(original != substitute, "inactive evidence mutation")
        try:
            terminal(before, after.replace(original, substitute), False, fault)
        except ValueError as exc:
            need(str(exc) == "diagnostic or inherited trace does not match the paid failure", "wrong refusal")
        else:
            raise ValueError("accepted altered diagnostic: " + key)
    return sorted(changes)


def file_controls(before, after, first, second):
    """Edit both inherited streams identically so the selected-only comparison still passes."""
    original = events(before)
    token = number(original["SECOND_VERIFY_PHY"]["token"])
    guard = original["SECOND_SOURCE_GUARD"]
    rows = PREV["trace_rows"](guard, 5)
    cycle, *rest = rows[1]
    rows[1] = (cycle + 1, *rest)
    late = ",".join(":".join(map(str, row)) for row in rows)
    refused = []
    for name, role, fields, reason in (
            ("generation", "SECOND_VERIFY_PHY", dict(token=token ^ 8, return_token=token ^ 8), "wrong C3 physical"),
            ("slot", "SECOND_VERIFY_PHY", dict(token=token ^ 1, return_token=token ^ 1), "wrong C3 physical"),
            ("admission", "SECOND_SOURCE_GUARD", dict(trace=late), "unexpected file source admission"),
            ("handoff", "SECOND_SOURCE", dict(handoff=number(original["SIM"]["cycles"]) - 34),
             "file verification before result transfer")):
        old = wire_event(role, original[role])
        changed = wire_event(role, original[role] | fields)
        need(old != changed and before.count(old) == after.count(old) == 1, "inactive paired file control")
        edited = before.replace(old, changed)
        terminal(edited, after.replace(old, changed), False)
        try:
            audit_pair((b"", edited), first, second, True)
        except ValueError as exc:
            need(str(exc).startswith(reason), name + ": unintended paired file refusal: " + str(exc))
            refused.append(name)
        else:
            raise ValueError("accepted coupled file mutation: " + name)
    return refused


def paired_controls(before, after, first, second):
    """Challenge both traces together. Comparing the selected delta alone cannot catch these."""
    def replace(stream, role, key, replacement):
        row = events(stream)[role]
        old = wire_event(role, row)
        row[key] = str(replacement)
        new = wire_event(role, row)
        need(old != new and stream.count(old) == 1, "inactive paired mutation")
        return stream.replace(old, new)

    refused = []
    for role, key, replacement in (
            ("SECOND_RESULT_READBACK", "tag", 0xD2), ("SECOND_READBACK", "tag", 0xC0),
            ("IMPORT", "tmem_paid", 0), ("PAYLOAD", "held", 0), ("LEASE_CLOSE", "paid", 0),
            ("SOURCE_CLOSE", "paid", 0), ("BOOT_REARM", "paid", 0), ("SECOND_TMEM_STOCK", "lower_cmd_id", 1),
            ("SIM", "host_paid", 18)):
        raw = replace(before, role, key, replacement)
        selected = replace(after, role, key, replacement)
        if role == "SECOND_RESULT_READBACK":
            selected = replace(selected, TERMINAL + "_FAULT", "replay_tag", replacement)
        try:
            audit_pair((b"", raw), first, second, True)
            terminal(raw, selected, False, "collateral")
        except ValueError:
            refused.append(role + "." + key)
        else:
            raise ValueError("accepted coupled unselected and selected mutation: " + role + "." + key)
    return sorted(refused)


def exercise(run, name, on, off, first, second, predecessor=None):
    """Run each ELF with diagnostics unselected, then select the new payment."""
    cases = stored_cases(off, off, first, second)
    pair, _, failure = FULL
    if predecessor is not None:
        labels = ("ordinary_first_on", "raw_first_on", *FULL)
    else:
        labels = (pair, failure)
        for case, extra, code in ((pair, [], 0), (failure, [INJECT], 2)):
            cases[case] = (command(off, first, second, FRAME, [WINDOWS, *AUDITS, *extra]), code)
    raw, checks = {}, {}
    for case in labels:
        argv, status = cases[case]
        before = run(name + "_off_" + case, argv, status)
        after = run(name + "_on_" + case, [str(on), *argv[1:]], status)
        need(after == before, case + ": compile option changed the inactive result or trace")
        if predecessor is not None:
            want = tuple((predecessor / (case + suffix)).read_bytes() for suffix in (".output", ".log"))
            need(before == want, case + ": previous paid result or trace no longer reproducible")
        raw[case] = before
        if case in (pair, failure):
            checks[case] = audit_pair(before, first.read_bytes(), second.read_bytes(), case == failure)
    need(all(checks[pair]["total"][key] == checks[failure]["total"][key]
             for key in ("phy_writes", "phy_reads", "phy_paid")), "unpaid or additional failure PHY traffic")
    need(all(number(checks[pair]["total"][key]) == number(checks[failure]["total"][key]) + 4
             for key in ("commands", "host_paid")), "wrong write-close, egress, retirement and source-close delta")
    for case, denied in ((pair, False), (failure, False), (failure, True)):
        argv, status = cases[case]
        opts = [REPORT, DENY] if denied else [REPORT]
        label = "denied" if denied else ("paid" if status else "success")
        selected = [str(on), *argv[1:-1], *opts, argv[-1]]
        observed = run(name + "_" + label, selected, 1 if denied else status)
        if not status:
            need(observed == raw[case], "active diagnostic changed the healthy paired result or trace")
        else:
            checks[label] = terminal(raw[case][1], observed[1], denied)
            if not denied:
                checks["rejected_trace_mutations"] = tamper_controls(raw[case][1], observed[1], checks[label])
                checks["rejected_file_mutations"] = file_controls(
                    raw[case][1], observed[1], first.read_bytes(), second.read_bytes())
        if predecessor is None:
            compact = run(name + "_compact_" + label, [x for x in selected if x not in AUDITS],
                          1 if denied else status)
            optional = ("SECOND_RESULT_WRITE_PHY", "SECOND_VERIFY_INSTALL", "SECOND_VERIFY_REVOKE",
                        "SECOND_VERIFY_PHY", "SECOND_HOST_DATA")
            prefixes = tuple(PREFIX + key.encode() + b" " for key in optional)
            want = b"".join(row for row in observed[1].splitlines(keepends=True) if not row.startswith(prefixes))
            need(compact == (observed[0], want), "compact CLI changed result or non-audit behavior")
    if predecessor is not None:
        argv, _ = cases[failure]
        for label, flag in (("collateral", COLLATERAL), ("late_fault", LATE)):
            choice = [str(on), *argv[1:-1], REPORT, flag, argv[-1]]
            _, observed = run(name + "_" + label, choice, 1)
            checks[label] = terminal(raw[failure][1], observed, False, label)
            checks[label]["rejected_trace_mutations"] = tamper_controls(
                raw[failure][1], observed, checks[label]["fault"], label)
            if label == "collateral":
                checks["rejected_paired_mutations"] = paired_controls(
                    raw[failure][1], observed, first.read_bytes(), second.read_bytes())
    return checks


def refuse(run, on, off, first, second):
    usage = PREV["USAGE"]
    missing = b"second read failure reporting requires paired source windows and framed results\n"
    pairing = b"second source windows build requires --second-source-windows with --second-gzip-input\n"
    denial = b"denial control requires the paired failure report and injected second read error\n"
    fault = b"fault control requires the paired failure report, injected second read error and enabled consumer\n"
    for label, exe, other, mode, flags, expected in (
        ("off_report", off, second, FRAME, [WINDOWS, REPORT, INJECT], usage),
        ("off_control", off, second, FRAME, [WINDOWS, DENY], usage),
        ("needs_pair", on, None, FRAME, [REPORT], missing),
        ("needs_windows", on, second, FRAME, [REPORT], pairing),
        ("needs_frames", on, second, RAW, [WINDOWS, REPORT], missing),
        ("needs_injection", on, second, FRAME, [WINDOWS, REPORT, DENY], denial),
        ("needs_report", on, second, FRAME, [WINDOWS, INJECT, DENY], denial),
        ("duplicate", on, second, FRAME, [WINDOWS, REPORT, REPORT], usage),
        ("collateral_without_injection", on, second, FRAME, [WINDOWS, REPORT, COLLATERAL], fault),
        ("late_with_deny", on, second, FRAME, [WINDOWS, REPORT, INJECT, DENY, LATE], fault),
    ):
        got = run("invalid_" + label, command(exe, first, other, mode, flags), 1)
        need(got == (b"", expected), label + ": unexpected startup refusal")


def collect(on, off, out, bound, saved=None):
    """Generate the same command and check set for a live run and for retained evidence."""
    if saved is None:
        supervisor = runpy.run_path(str(SUPERVISOR))
        need(sha(SUPERVISOR) == bound["supervisor_sha256"], "changed child supervisor")
    original = off.parent / "file-proof"
    seed = 247_025
    rng = random.Random(seed)
    inputs, results, cases = {}, {}, {}

    def run(name, argv, status):
        if saved is None:
            try:
                return run_case(supervisor, cases, out, name, argv, status)
            except Exception as exc:
                failed = dict(argv=argv, reason=str(exc), completed=cases)
                (out / "failure.json").write_text(json.dumps(failed, indent=2) + "\n")
                raise
        elapsed = saved["cases"][name]["elapsed_ns"]
        need(within_limit(elapsed, CASE_LIMIT) and name not in cases, "invalid retained case timing or name")
        stdout = bounded(out / (name + ".output"), 65536)
        stderr = bounded(out / (name + ".log"), 65536)
        need(not status or not stdout, name + ": retained failure leaked stdout")
        cases[name] = dict(argv=argv, exit_code=status, elapsed_ns=elapsed,
                           stdout_sha256=digest(stdout), stderr_sha256=digest(stderr))
        need(equal(cases[name], saved["cases"][name]), name + ": changed command, result or raw digest")
        return stdout, stderr

    for name in ("prior", "fresh", "compressed"):
        paths = []
        for slot in ("first", "second"):
            path = out / f"{name}_{slot}.input"
            if name == "prior":
                data = bounded(original / (slot + ".input"), 161)
            elif name == "fresh":
                data = gzip.compress(rng.randbytes(128), compresslevel=0, mtime=0)
            else:
                data = gzip.compress(rng.randbytes(64) * 2, compresslevel=9, mtime=0)
                need(64 < len(data) < 128, "compressed control must use both physical source slots")
            need(len(data) <= 161 and len(gzip.decompress(data)) == 128, "wrong gzip fixture")
            if saved is None:
                path.write_bytes(data)
            else:
                need(bounded(path, 161) == data, "retained input differs from reconstructed fixture")
            inputs[path.name] = digest(data)
            paths.append(path)
        results[name] = exercise(run, name, on, off, *paths, original if name == "prior" else None)
    refuse(run, on, off, *paths)
    need(len(cases) == CASE_COUNT and len(inputs) == INPUT_COUNT, "incomplete P247 case inventory")
    need(len(set(inputs.values())) == INPUT_COUNT, "fresh gzip vectors must differ from one another and the originals")
    need(all(sha(out / name) == want for name, want in inputs.items()), "fixture changed")
    need(all(sha(out / (case + suffix)) == row[key] for case, row in cases.items()
             for suffix, key in ((".output", "stdout_sha256"), (".log", "stderr_sha256"))), "changed raw evidence")
    names = set(inputs) | {c + ext for c in cases for ext in (".log", ".output")}
    if saved is not None:
        names.add("receipt.json")
    need({p.name for p in out.iterdir()} == names, "unexpected raw proof population")
    return dict(**bound, seed=seed, inputs=inputs, cases=cases, evidence=results)


def verify_saved(on, off):
    """Revalidate both builds and their raw evidence without executing the models."""
    out = on.parent / "file-proof"
    bound = bind(on, on.parent / "build-receipt.json", off, off.parent / "build-receipt.json")
    proof = receipt(out / "receipt.json")
    checked = collect(on, off, out, bound, proof)
    need(equal(proof, checked), "changed retained proof or scenario inventory")
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for arg in ("binary", "build-receipt", "failure-off-binary", "failure-off-build-receipt", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true", help="check retained files without model launches")
    args = parser.parse_args()
    on, on_record, off, off_record = (p.absolute() for p in (
        args.binary, args.build_receipt, args.failure_off_binary, args.failure_off_build_receipt))
    out = args.output.absolute()
    need(out == on.parent / "file-proof" and not out.is_relative_to(ROOT)
         and on_record == on.parent / "build-receipt.json" and off_record == off.parent / "build-receipt.json",
         "expected adjacent receipts and file-proof")
    if args.verify_only:
        proof = verify_saved(on, off)
        print(f"P247_SECOND_READ_FAILURE_RETAINED_PASS cases={len(proof['cases'])} invocations=0")
        return
    bound = bind(on, on_record, off, off_record)
    out.mkdir()
    proof = collect(on, off, out, bound)
    need(equal(bound, bind(on, on_record, off, off_record)), "compiled input or source identity changed")
    with (out / "receipt.json").open("x") as stream:
        stream.write(json.dumps(proof, sort_keys=True, indent=2) + "\n")
    print(f"P247_SECOND_READ_FAILURE_FILE_PASS invocations={len(proof['cases'])} held=11 paid=1 tail=64 denied=128")


if __name__ == "__main__":
    main()
