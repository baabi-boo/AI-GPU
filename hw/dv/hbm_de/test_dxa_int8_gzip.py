#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Replay matrix-client members on the stock VX_de_gzip leaf with independent backpressure."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import resource
import runpy
import shlex
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TOP = "VX_de_gzip"
CPP = HERE / "tb_dxa_int8_gzip.cpp"
RTL = tuple("hw/rtl/de/VX_de_" + suffix + ".sv" for suffix in ("lz_parser", "deflate_parser", "top", "gzip"))
sys.path.insert(0, str(HERE))
# -B still reads old caches. No bytecode cache can exist under a regular file.
previous_cache, previous_write = sys.pycache_prefix, sys.dont_write_bytecode
try:
    sys.pycache_prefix = str(Path(__file__).resolve())
    sys.dont_write_bytecode = True
    from dxa_int8_cases import check_member, check_packed, directed, need, random_cases, sha, smoke
    from run_de_gzip import VERILATOR_TOOL_SHA256, digest
finally:
    sys.pycache_prefix, sys.dont_write_bytecode = previous_cache, previous_write


def corpus(path, *, tail=False):
    from dxa_gemm.tiles import Shape, gzip_member, pack
    cases = [*smoke(), *directed(), *random_cases(8)]
    jobs = []
    labels = []
    stream = bytearray()
    small = large = mixed = None
    codecs = ("stored", "fixed", "tail") if tail else ("stored", "fixed")
    forms = set()

    def append(member, image, status, label):
        need(20 <= len(member) <= 161, "member length outside file contract")
        stream.extend(bytes([len(member)]) + member)
        jobs.append((len(member), image.hex() if image else "-", status))
        labels.append(dict(case=label, bytes=len(member), member_sha256=sha(member),
                           expected_output_sha256=sha(image), expected_status=status))

    for case in cases:
        shape = Shape(*case.dims)
        positions = case.positions()
        if len(positions) % 2:
            positions.append(None)
        for tile, origin in zip(shape.plan(), positions, strict=True):
            image = pack(shape, case.a, case.b, tile)
            check_packed(case, origin, image)
            for codec in codecs:
                member = gzip_member(image, codec)
                blocks = tuple(check_member(image, member, codec))
                append(member, image, 0, (case.name, origin, codec))
                if case.name == "fixed-repeat" and codec == "fixed":
                    small = member, image
                if case.name == "columns" and codec == "stored":
                    large = member, image
                if codec == "tail":
                    forms.add(blocks)
                    if len(blocks) == 2:
                        mixed = member, image
    need(len(small[0]) < 151 and small[0][10] & 7 == 3, "missing compressed fixed block")
    controls = [("stored", large), ("fixed", small)]
    if tail:
        need(forms == {("stored",), ("fixed",), ("stored", "fixed")}, "incomplete tail control coverage")
        controls.append(("tail", mixed))
    for codec, (member, image) in controls:
        for index, status, label in ((0, 2, "magic"), (3, 3, "flags"), (-8, 5, "crc"), (-4, 6, "isize")):
            bad = bytearray(member)
            bad[index] ^= 1
            append(bad, image if index < 0 else b"", status, ("invalid-" + label, codec))
            append(member, image, 0, ("recovery-" + label, codec))
    path.write_bytes(stream)
    path.with_suffix(".json").write_text(json.dumps(labels, indent=2) + "\n")
    return jobs


def verify_trace(raw, jobs, *, tail=False):
    lines = raw.decode("ascii").splitlines()
    need(len(lines) == len(jobs), "missing or extra gzip terminal")
    counts = Counter()
    for i, (line, (size, image, expected)) in enumerate(zip(lines, jobs, strict=True)):
        fields = line.split(" ")
        need(len(fields) == 10 and all(re.fullmatch("0|[1-9][0-9]*", s) for s in fields[:9]),
             f"ambiguous gzip response {i}")
        index, cycles, sent, stalled, blocked, last, held, status, raw_error = map(int, fields[:9])
        need(index == i and 0 < cycles <= 8192 and sent == size and held == 11 and raw_error == 0
             and status == expected, f"gzip payment {i}: {fields[:9]} expected status={expected} size={size}")
        need(fields[9] == image, f"gzip bytes differ on member {i}")
        # The first input follows the request. At most its final byte can
        # overlap the first response edge. No output overlaps a response.
        provisional = 128 if image != "-" else 0
        need(1 + sent + stalled + held <= cycles, f"impossible input occupancy {i}")
        need(provisional + blocked + held + 1 <= cycles, f"impossible output occupancy {i}")
        need(7 <= last <= blocked < cycles if image != "-" else blocked == last == 0,
             f"missing LAST stall or data after bad header on {i}")
        # out_ready has two consecutive low phases out of seven. A denied
        # byte stays valid. LAST alone also has seven compulsory holds.
        need(last <= 9 and blocked-last <= 2*127, f"impossible output stall schedule {i}")
        counts.update(request_cycles=cycles, input_bytes=sent, input_stalls=stalled, output_stalls=blocked,
                      last_stalls=last, terminal_stalls=held, paid=1, successful=int(status == 0),
                      provisional_bytes=provisional, verified_bytes=128 if status == 0 else 0)
    errors = 12 if tail else 8
    need(counts["input_stalls"] > 0 and counts["successful"] == len(jobs)-errors, "missing stall or rejection")
    return dict(counts)


def counter_controls(raw, jobs, *, tail):
    """Alter one field of the first successful transfer in memory, keeping the native log intact."""
    first, rest = raw.split(b"\n", 1)
    fields = first.split(b" ")
    cycles, sent, _, blocked, last, held = map(int, fields[1:7])
    probes = (
        ("cycles", 1, blocked+1, "impossible input occupancy 0"),
        ("input_stalls", 3, cycles-sent-held, "impossible input occupancy 0"),
        ("output_stalls", 4, cycles-128-held, "impossible output occupancy 0"),
        ("last_stalls", 5, 10, "impossible output stall schedule 0"),
        ("output_stalls", 4, last+255, "impossible output stall schedule 0"),
    )
    checked = []
    for field, index, value, reason in probes:
        changed = fields.copy()
        changed[index] = str(value).encode("ascii")
        transcript = b" ".join(changed) + b"\n" + rest
        try:
            verify_trace(transcript, jobs, tail=tail)
        except AssertionError as error:
            need(str(error) == reason, f"unexpected rejection of {field}: {error}")
        else:
            raise AssertionError(f"accepted impossible {field}")
        checked.append(dict(field=field, original=int(fields[index]), substituted=value, reason=reason,
                            altered_sha256=sha(transcript)))
    return checked


def verify_inputs(obj, command, expected):
    manifest = obj / ("V" + TOP + "__verFiles.dat")
    inputs, calls = {}, []
    for line in manifest.read_text().splitlines():
        if line.startswith("S "):
            tokens = shlex.split(line)
            path = Path(tokens[-1])
            need(path.resolve(strict=True) == path and path not in inputs
                 and path.stat().st_size == int(tokens[1]), "wrong Verilator source path")
            inputs[path] = digest(path)
        elif line.startswith("C "):
            calls.append(shlex.split(line))
    need(inputs == expected and calls == [["C", " ".join(command[1:])]],
         "actual elaboration inputs or assertion-enabled command differ")
    return digest(manifest)


def check_launcher(path, contract, table):
    need(digest(table) == contract["host_roles_sha256"], "client host role table changed")
    roles = runpy.run_path(str(table))
    pins = {str(Path(k).relative_to("verilator")): v for k, v in VERILATOR_TOOL_SHA256.items()}
    need(pins == roles["VERILATOR_INPUTS"] == contract["verilator_inputs"], "Verilator input sets differ")
    need(digest(path) == roles["VERILATOR_WRAPPER"], "unpinned Verilator launcher")
    return roles["VERILATOR_VERSION"]


def run(args, receipt):
    from dxa_gemm.model import CONTRACT
    from dxa_process import run_logged
    out = args.out
    obj = out / "obj"
    ver = args.verilator
    table = ROOT / "sw/common/dxa_cold_product.py"
    pinned_version = check_launcher(ver, CONTRACT, table)
    expected = {ROOT / role: dict(CONTRACT["manifest"]["rows"])[role] for role in RTL}
    expected.update({ver.parents[1] / Path(path).relative_to("verilator"): h
                     for path, h in VERILATOR_TOOL_SHA256.items()})
    git = ["git", "--no-replace-objects", "-C", str(ROOT)]
    head, tree = subprocess.check_output([*git, "rev-parse", "HEAD", "HEAD^{tree}"], text=True).splitlines()
    receipt.update(source_head=head, source_tree=tree,
                   dirty=bool(subprocess.check_output([*git, "status", "--porcelain", "-uall"])))
    sources = {path: digest(path) for path in (ver, table, CPP, Path(__file__), HERE / "dxa_int8_cases.py",
                                              HERE / "run_de_gzip.py", args.tool,
                                              Path("/usr/bin/make"), Path("/usr/bin/g++").resolve())}
    need(all(digest(path) == h for path, h in expected.items()), "unpinned decoder RTL or Verilator inputs")
    receipt.update(client_build={k: CONTRACT[k] for k in ("source_head", "source_tree", "dirty")},
                   input_sha256={str(p): h for p, h in (expected | sources).items()})
    frames = out / "members.bin"
    jobs = corpus(frames, tail=args.tail)
    if args.tail:
        need(len(jobs) == 702, "unexpected number of extended gzip members")
        receipt["tail"] = True
    receipt.update(corpus_sha256=digest(frames), cases_sha256=digest(frames.with_suffix(".json")),
                   members_per_run=len(jobs))

    def step(label, command, timeout):
        argv = list(map(str, command))
        log = out / (label + ".log")
        start = time.monotonic_ns()
        code, failure = run_logged(argv, cwd=out, output=log, timeout=timeout,
                                  env={"PATH": os.defpath, "LC_ALL": "C", "CCACHE_DISABLE": "1", "TMPDIR": str(out)})
        receipt["stages"][label] = dict(argv=argv, exit_code=code, failure=failure, log_sha256=digest(log),
                                        elapsed_ns=time.monotonic_ns()-start, disk_free=shutil.disk_usage(out).free)
        need(code == 0 and failure is None, f"failed {label} ({code}, {failure}), see {log}")
        return log.read_bytes()

    version = step("version", [ver, "--version"], 10)
    need(version == pinned_version, "expected pinned Verilator 5.050")
    command = list(map(str, [ver, "--assert", "-DASSERTIONS", "-Wall", "--top-module", TOP,
                             "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                             "-CFLAGS", "-std=c++17", *(ROOT / name for name in RTL), CPP]))
    transcript = step("translate", command, 180)
    need(not re.search(rb"(?im)^\s*%(warning|error)", transcript), "unexpected translation diagnostics")
    receipt["manifest_sha256"] = verify_inputs(obj, command, expected)
    step("compile", ["/usr/bin/make", "-j1", "-C", obj, "-f", "V" + TOP + ".mk", "OBJCACHE=",
                     "VM_PARALLEL_BUILDS=0", "CXX=/usr/bin/g++", "LINK=/usr/bin/g++",
                     "OPT_FAST=-O0", "OPT_SLOW=-O0"], 180)
    binary = obj / ("V" + TOP)
    receipt["elf_sha256"] = digest(binary)
    receipt["counter_controls"] = {}
    for seed in (17, 246):
        log = step(f"simulate-{seed}", [binary, frames, seed], 60)
        receipt["runs"].append(dict(stall_seed=seed, reset_edges=4, quiet_edges_per_request=4,
                                    **verify_trace(log, jobs, tail=args.tail)))
        receipt["counter_controls"][str(seed)] = counter_controls(log, jobs, tail=args.tail)
    need(receipt["stages"]["simulate-17"]["log_sha256"] != receipt["stages"]["simulate-246"]["log_sha256"],
         "stall schedules did not differ")
    need(all(digest(p) == h for p, h in (expected | sources).items()) and digest(binary) == receipt["elf_sha256"]
         and digest(frames) == receipt["corpus_sha256"]
         and digest(frames.with_suffix(".json")) == receipt["cases_sha256"]
         and verify_inputs(obj, command, expected) == receipt["manifest_sha256"]
         and subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() == head,
         "decoder inputs changed during the run")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--tail", action="store_true", help="also exercise mixed blocks and their error recovery")
    for name in ("tool", "verilator", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    args.tool = args.tool.resolve(strict=True)
    args.verilator = args.verilator.resolve(strict=True)
    args.out = args.out.resolve()
    need(not args.out.is_relative_to(ROOT), "use a new output directory in the configured build tree")
    args.out.mkdir(mode=0o700)
    sys.path.insert(0, str(args.tool))
    receipt = dict(scope="VX_de_gzip leaf RTL only", argv=sys.argv, stages={}, runs=[], outcome="failed")
    start = time.monotonic_ns()
    try:
        run(args, receipt)
        receipt["outcome"] = "passed"
        print(f"gzip leaf RTL only: {receipt['members_per_run']} members per run, {len(receipt['runs'])} stall seeds")
    except BaseException as error:
        receipt.update(error=f"{type(error).__name__}: {error}")
        raise
    finally:
        receipt.update(elapsed_ns=time.monotonic_ns()-start,
                       peak_child_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        (args.out / "receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
