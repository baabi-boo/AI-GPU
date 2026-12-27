#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build and verify the paid cold K-pair sequence, retaining an exact resumable prefix."""

import argparse
from dataclasses import dataclass
from typing import Callable
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import struct
import stat
import subprocess
import sys
import tempfile
import time
import zlib


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REFERENCE = runpy.run_path(str(HERE / "cold_pair_reference.py"))
BUILDER = runpy.run_path(str(HERE / "build_dxa_cold_kpair_sim.py"))
WINDOW = runpy.run_path(str(HERE / "test_dxa_cold_kpair_second_source_windows.py"))
RETIRE = runpy.run_path(str(HERE / "test_dxa_cold_kpair_second_tmem_lease_retire.py"))
VERIFY = runpy.run_path(str(HERE / "test_dxa_cold_kpair_second_result_verify.py"))
ELF = "dxa-cold-kpair-sim"
BUILD = "build-receipt.json"
PROOF = "file-proof/receipt.json"
SAFE = re.compile(r"[-+a-zA-Z0-9_./]+")
MAKE = "/usr/bin/make"
VERILATOR_VERSION = BUILDER["HOST_ROLES"]["VERILATOR_VERSION"]
VERILATOR_WRAPPER = BUILDER["HOST_ROLES"]["VERILATOR_WRAPPER"]


@dataclass(frozen=True)
class Stage:
    number: int
    target: str
    feature: str
    off: str | None
    cases: dict[str, int] | None

    @property
    def name(self):
        return f"P{self.number}"

    def command(self, folder, verilator, profile, previous):
        argv = [MAKE, "--no-print-directory", "-j1", "--no-builtin-rules", "-f", "Makefile", self.target, "W16_VERILATOR=" + str(verilator),
                "W16_COLD_PYTHON=" + sys.executable, "W16_COLD_PROFILE=" + profile, "W16_COLD_RUN_ROOT=" + str(folder)]
        if self.off:
            require(previous is not None, f"{self.name} needs an accepted predecessor")
            prefix = f"W16_{self.name}_{self.off}_OFF_"
            argv.extend([prefix + "BINARY=" + str(previous / ELF), prefix + "RECEIPT=" + str(previous / BUILD)])
        return argv


# The checker scripts remain the numerical and protocol oracles. The inventory
# below independently requires their whole case population, including refusals.
def cases(passed="", refused="", failed=""):
    return {key: code for code, group in enumerate((passed, refused, failed)) for key in group.split()}


PASS_LINES = {
    242: "P242_SECOND_RESULT_VERIFY_FILE_PASS paid_read=1 paid_media_error=1 no_second_host=1 scope_controls=5",
    243: "P243_SECOND_RESULT_WRITE_CLOSE_FILE_PASS actual_revoke=1 paid_diagnostic=1 data_delta=0 host_delta=0 "
         "negative_predecessors=6 compile_disabled=1",
    244: "P244_SECOND_HOST_FILE_PASS first_raw_bytes=64 second_bytes=64 frame_bytes=200 paid_late_drain=1 "
         "extra_native=0 live_lease=1 off_replays=3",
    245: "P245_SECOND_TMEM_RETIRE_FILE_PASS live_setup=1 dealloc_paid=1 empty_query=1 typed_paid=1 "
         "paid_fault=1 no_third=1 off_replays=3",
    246: "P246_SECOND_SOURCE_WINDOWS_FILE_PASS real_install_lanes=2 real_revoke_lanes=2 "
         "read_media_error_preserved=1 raw_bytes=64 frame_bytes=200",
}

CLOSE = cases("fresh", "stale_verify_tag retired_import_tag", "read_media_error write_media_error compute_abort bad_crc")
STAGES = (
    Stage(242, "wave16-dxa-second-guarded-result-verify", "second_result_verify", None,
          cases("verify_disabled fresh normal", "stale_verify_tag retired_import_tag",
                "read_media_error write_media_error abort bad_crc")),
    Stage(243, "wave16-dxa-second-guarded-result-write-close", "second_result_write_close", "CLOSE",
          {prefix + k: v for prefix in ("", "disabled_", "p242_") for k, v in CLOSE.items()}
          | {"booked_protocol_fault": 1}),
    Stage(244, "wave16-dxa-second-paid-host-result", "second_host_result", "HOST",
          cases("ordinary_on ordinary_off first_only_on first_only_off prior_close_on prior_close_off "
                "framed raw_first ordinary_host",
                "late_held_fault stale_host_tag paid_write_close_fault stale_verify_tag retired_import "
                "compiled_off_refuses_egress framing_requires_egress modes_are_exclusive",
                "failed_read failed_write canceled bad_crc")),
    Stage(245, "wave16-dxa-second-tmem-lease-retire", "second_tmem_lease_retire", "RETIRE", WINDOW["PREVIOUS_CASES"]),
    Stage(246, "wave16-dxa-second-source-windows", "second_source_windows", "SOURCE",
          cases("ordinary_first_on ordinary_first_off raw_first_on raw_first_off paired_frame first_raw_with_pair",
                "compiled_off_refuses_source_windows", "result_read_media_error")),
)


# Both diagnostic stages use the extra observer RTL and independent
# retained-evidence checkers. Keep mandatory populations outside the checkers.
FAILURE = Stage(247, "wave16-dxa-second-read-failure", "second_read_failure", "FAILURE", None)
REVOKE = Stage(248, "wave16-dxa-second-source-error-revoke", "second_source_error_revoke", "REVOKE", None)
SEQUENCE = (*STAGES, FAILURE, REVOKE)
DIAGNOSTICS = {FAILURE.number: (45, 6), REVOKE.number: (50, 6)}
for diagnostic in (FAILURE, REVOKE):
    PASS_LINES[diagnostic.number] = (
        f"{diagnostic.name}_{diagnostic.feature.upper()}_FILE_PASS "
        f"invocations={DIAGNOSTICS[diagnostic.number][0]} held=11 paid=1 tail=64 denied=128")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def regular(path):
    require(path.resolve(strict=True) == path and path.is_file(), f"expected a direct regular file: {path}")
    return path


def sha(path):
    with regular(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def load(path):
    def unique(items):
        result = dict(items)
        require(len(result) == len(items), f"duplicate receipt key in {path}")
        return result

    require(0 < regular(path).stat().st_size <= 8 * 1024**2, f"empty or oversized receipt: {path}")
    value = json.loads(path.read_bytes().decode("utf-8"), object_pairs_hook=unique)
    encode(value)  # also reject non-finite values
    return value


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(json.dumps(value, allow_nan=False, indent=2, sort_keys=True).encode("utf-8") + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def environment():
    # In particular do not inherit MAKEFLAGS, VERILATOR_BIN or compiler overrides.
    # Pass the interpreter by absolute path. Its bin directory can contain
    # unrelated git, Python, Perl and assembler shims.
    return dict(PATH="/usr/bin:/bin", LC_ALL="C", TZ="UTC",
                PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1", OBJCACHE="",
                GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_NO_REPLACE_OBJECTS="1",
                GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")


def checked(argv, cwd=ROOT, **extra):
    with tempfile.TemporaryDirectory() as scratch:
        output = Path(scratch) / "response"
        code, failure = BUILDER["RUN_LOGGED"](list(map(os.fsdecode, argv)), cwd=cwd, output=output,
                                             env=environment() | extra, timeout=30)
        data = output.read_bytes()
        if failure or code != 0:
            detail = failure or data[-512:].decode("utf-8", "replace")
            raise ValueError(f"{argv[0]} preflight failed ({code}): {detail}")
        return data


def tree(path):
    """Digest every directory, log, generated dependency and thin-archive member."""
    records = {}
    require(path.resolve(strict=True) == path and path.is_dir(), f"not a directory: {path}")
    for base, directories, files in os.walk(path, onerror=raise_oserror):
        for name in directories + files:
            role = Path(base) / name
            mode = role.lstat().st_mode
            key = role.relative_to(path).as_posix()
            if stat.S_ISDIR(mode):
                records[key] = None
            else:
                require(stat.S_ISREG(mode), f"non-regular artifact: {role}")
                records[key] = [stat.S_IMODE(mode), sha(role)]
    return {"entries": len(records), "sha256": digest(encode(records))}


def raise_oserror(error):
    raise error


def config_identity(config):
    stamp = regular(config / ".config.stamp").read_text().split()
    parts = dict(item.split("=", 1) for item in stamp)
    pins = dict(item.split("=", 1) for item in (ROOT / "VERSION").read_text().split())
    fixed = dict(XLEN="64", PROFILE="aigpu-b2-tile", SOURCE_DIR=str(ROOT), BUILDDIR=str(config), **pins)
    require(len(stamp) == len(parts) and set(parts) == fixed.keys() | {"TOOLDIR", "OSVERSION", "PREFIX"}
            and all(parts[key] == value for key, value in fixed.items()), "wrong configuration identity")
    values = parts | {"INSTALLDIR": parts["PREFIX"], "VORTEX_HOME": str(ROOT)}
    for name in ("Makefile", "config.mk"):
        template = (ROOT / (name + ".in")).read_text()
        expected = re.sub(r"@([A-Z0-9_]+)@", lambda m: values[m[1]], template)
        require(regular(config / name).read_bytes() == expected.encode(), f"stale {name}, reconfigure in a new directory")
    files = [".config.stamp", "Makefile", "config.mk"]
    with tempfile.TemporaryDirectory(dir=config) as scratch:
        for role, extra in (("VX_config", ["--profile=aigpu-b2-tile"]), ("VX_types", ["--resolved"]), ("vortex_opae", [])):
            out = Path(scratch) / (role + ".vh")
            checked([sys.executable, ROOT / "ci/gen_config.py", "--config", ROOT / (role + ".toml"),
                     "--output", out, "--format", "verilog", *extra], XLEN="64")
            files.append("hw/" + out.name)
            require(sha(config / files[-1]) == sha(out), f"foreign generated header: {out.name}")
    return {name: sha(config / name) for name in files}


def fixtures():
    first = bytes.fromhex("ec03d827") * 30 + bytes.fromhex("8fee11911a246a03")
    second = bytes(n ^ ((69 * i + 157) & 255) for i, n in enumerate(first))
    return tuple(gzip.compress(body, mtime=0) for body in (first, second))


def clean_source():
    # Status alone can miss assume-unchanged, skip-worktree, normalized or
    # same-stat edits. Compare the raw tracked bytes against the commit too.
    git = ["/usr/bin/git", "-c", "core.fsmonitor=false"]
    require(not checked([*git, "status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=none"]),
            "source checkout must be clean")
    indexed = checked([*git, "ls-files", "-v", "-z"]).split(b"\0")[:-1]
    require(indexed and all(item.startswith(b"H ") for item in indexed), "unexpected Git index flags")
    head, source_tree = checked([*git, "rev-parse", "HEAD", "HEAD^{tree}"]).decode().split()
    records = checked([*git, "ls-tree", "-rz", "--full-tree", head]).split(b"\0")[:-1]
    names, ids = [], []
    for entry in records:
        meta, name = entry.split(b"\t", 1)
        mode, kind, oid = meta.split()
        if kind == b"commit" and mode == b"160000":
            continue  # gitlinks are checked by status, never product build roles
        path = ROOT / os.fsdecode(name)
        if mode == b"120000":
            require(path.is_symlink() and os.fsencode(os.readlink(path)) == checked([*git, "cat-file", "blob", oid]),
                    f"changed tracked link: {path}")
        else:
            require(mode in (b"100644", b"100755") and stat.S_ISREG(path.lstat().st_mode) and bool(path.stat().st_mode & 0o100) == (mode == b"100755"),
                    f"unexpected tracked role: {path}")
            names.append(name)
            ids.append(oid)
    actual = []
    for offset in range(0, len(names), 512):
        batch = [os.fsdecode(name) for name in names[offset:offset + 512]]
        actual.extend(checked([*git, "hash-object", "--no-filters", "--", *batch]).splitlines())
    require(actual == ids and actual, "tracked bytes differ from HEAD")
    return head, source_tree


def tool_version(verilator):
    require(verilator.name == "verilator" and verilator.parent.name == "bin"
            and os.access(regular(verilator), os.X_OK) and sha(verilator) == VERILATOR_WRAPPER,
            "use the pinned v3.0.2 Verilator wrapper")
    for name, expected in BUILDER["HOST_ROLES"]["VERILATOR_INPUTS"].items():
        require(sha(verilator.parents[1] / name) == expected, f"wrong Verilator component: {name}")
    require(checked([verilator, "--version"]) == VERILATOR_VERSION, "expected pinned Verilator 5.050")
    return VERILATOR_VERSION.decode("ascii").strip()


def identity(config, verilator, profile):
    python = Path(sys.executable)
    require(python.is_absolute() and SAFE.fullmatch(str(python)), "use a simple absolute interpreter path")
    head, source_tree = clean_source()
    manifest = HERE / "product-rtl.json"
    rows = load(manifest)
    names = [name for name, _ in rows]
    require(BUILDER["product_roles_ok"](names, True), "wrong cold product roster")
    for name, expected in rows:
        require(name.startswith("hw/rtl/") and sha(ROOT / name) == expected, f"changed RTL: {name}")
    require(sha(ROOT / BUILDER["PRIOR"]) == BUILDER["PRIOR_SHA"], "wrong split compilation recipe")
    version = tool_version(verilator)
    binaries = [verilator, verilator.with_name("verilator_bin"), Path(sys.executable), Path(MAKE)]
    binaries.extend(Path("/usr/bin") / name for name in ("git", "ar", "nm", "g++", "ld", "as", "perl"))
    binaries.append(Path(checked(["/usr/bin/g++", "-print-prog-name=cc1plus"]).decode().strip()))
    first, second = fixtures()
    published = REFERENCE["paid_raw"](246)
    require([digest(first), digest(second)] == [published["first.input"], published["second.input"]],
            "this Python/zlib combination does not reproduce the published gzip members, use CPython 3.12")
    _, extra_sha = BUILDER["product_manifest"](ROOT, True, True)
    return dict(failure_manifest_sha256=extra_sha, source=str(ROOT), head=head, tree=source_tree, config=str(config), profile=profile,
                generated=config_identity(config), manifest_sha256=sha(manifest), driver_sha256=sha(Path(__file__).resolve()),
                supervisor_sha256=sha(BUILDER["SUPERVISOR"]), verilator=str(verilator), version=version,
                includes=tree(verilator.parent.parent / "share/verilator/include"),
                tools={str(p): dict(path=str(p.resolve()), sha256=sha(p.resolve())) for p in binaries},
                python=sys.version, zlib=zlib.ZLIB_RUNTIME_VERSION, gzip_mtime=0,
                input_sha256=[digest(first), digest(second)], decoded_sha256=[digest(gzip.decompress(m)) for m in (first, second)],
                environment=environment())


def unique_run(folder, stage):
    parent = folder / stage.target
    require(parent.is_dir() and parent.resolve(strict=True) == parent, f"{stage.name} missing result directory")
    runs = list(parent.iterdir())
    require(len(runs) == 1 and re.fullmatch(r"run\.[A-Za-z0-9]{6}", runs[0].name),
            f"{stage.name} missing or ambiguous run directory")
    run = runs[0]
    require(run.is_dir() and run.resolve(strict=True) == run, f"{stage.name} indirect result")
    require(run / "build-failure.json" not in run.iterdir(), f"{stage.name} has a build failure marker")
    return run


def find_result(folder, stage):
    run = unique_run(folder, stage)
    log = regular(folder / "make.log").read_text()
    labels = re.findall(rf"^{stage.name} .+ simulator: (.+)$", log, re.M)
    markers = re.findall(rf"^{stage.name}_\w+_FILE_PASS .+$", log, re.M)
    require(labels == [str(run / ELF)] and markers == [PASS_LINES[stage.number]], f"{stage.name} missing build or file proof success")
    return run


def check_archives(run, build):
    obj = run / "obj"
    require(sha(obj / (BUILDER["MODEL"] + ".h")) == build["header_sha256"], "changed model interface")
    classes = regular(obj / (BUILDER["MODEL"] + "_classes.mk"))
    expected = BUILDER["HOST_ROLES"]["split_objects"](classes.read_text(), BUILDER["MODEL"])
    members, contents = {}, set()
    for label, library in (("model", BUILDER["MODEL"] + "__ALL.a"), ("runtime", "libverilated.a")):
        archive = regular(obj / library)
        with archive.open("rb") as stream:
            require(stream.read(8) == b"!<thin>\n", "expected split thin archive")
        argv = ["/usr/bin/ar", "t", "obj/" + library]
        output = checked(argv, cwd=run)
        command = build["commands"][label + "-members"]
        require(command["argv"] == argv and output and digest(output) == command["output_sha256"],
                f"{label} archive listing differs from build")
        require(output == "".join(name + "\n" for name in expected[label]).encode(),
                f"{label} members differ from the generated split classes")
        for name in expected[label]:
            member = regular(run / name)
            require(member.parent == obj and member.suffix == ".o" and name not in members,
                    "foreign or duplicate thin member")
            dependency = regular(member.with_suffix(".d"))
            require(dependency.stat().st_size <= 4 << 20, "oversized compiler dependency")
            unit = member.with_suffix(".cpp").name
            if label == "runtime":
                ver = Path(build["commands"]["verilator-version"]["argv"][0])
                unit = str(ver.parents[1] / "share/verilator/include" / unit)
            BUILDER["HOST_ROLES"]["check_split_object"](member, dependency.read_text(), unit, contents)
            members[name] = sha(dependency)
    require(members == build["model_members"], "split dependency inventory differs")
    require(build["compile_inputs_sha256"] == BUILDER["HOST_ROLES"]["compiler_inputs"](run, BUILDER["MODEL"], members),
            "retained compiler input or object changed")


# These thresholds describe the original *named* cold configurations.
# P235 first combines the import-origin guard with an actual second import.
EARLY_FEATURES = (
    (224, "result_egress"), (227, "paid_lease_retire"), (228, "paid_source_retire"),
    (230, "paid_boot_rearm"), (231, "second_stock_lease"), (235, "require_import_write_origin"),
    (235, "second_import"), (236, "second_readback"), (237, "second_compute"),
    (238, "second_writeback"), (239, "second_result_readback"), (240, "second_result_auth"),
    (241, "second_result_write"),
)


def expected_features(number):
    require(number in {219, *(n for n, _ in EARLY_FEATURES), *(s.number for s in STAGES)},
            "unknown product feature prefix")
    # The oldest five booleans are always serialized, even in the default
    # model. Later fields appear only when compiled in.
    return ({key: n <= number for n, key in EARLY_FEATURES if n <= 231 or n <= number}
            | {s.feature: True for s in STAGES if s.number <= number})


def expected_switches(number):
    parameters, definitions = [], []
    for key, enabled in expected_features(number).items():
        if not enabled:
            continue
        if key == "require_import_write_origin":
            parameters.append("-GREQUIRE_IMPORT_WRITE_ORIGIN=1'b1")
            continue
        rtl, host = ("HOST_RESULT", "PAID_RESULT") if key == "result_egress" else (key.upper(), key.upper())
        parameters.append(f"-GENABLE_{rtl}=1'b1")
        definitions.append(f"-DAIGPU_DXA_{host}=1")
    if number >= 224:
        parameters.append("-GRAW_RECORD_PROFILE=3")
        definitions.append("-DAIGPU_DXA_RAW_PROFILE=3")
    return parameters, definitions


def check_commands(run, stage, source, build):
    """Validate the one common product recipe plus the ordered feature prefix."""
    obj = run / "obj"
    model = BUILDER["MODEL"]
    ver = Path(source["verilator"])
    include = ver.parents[1] / "share/verilator/include"
    rtl = ROOT / "hw/rtl"
    commands = build["commands"]

    def exact(name, argv):
        require(commands[name]["argv"] == list(map(str, argv)), f"unexpected {name} command or feature switch")

    parameters, definitions = expected_switches(stage.number)
    expected = [ver, "--cc", "--assert", "--language", "1800-2012", "--x-initial", "unique", "--x-assign", "unique",
                "-Wall", "-DASSERTIONS", "-DSIMULATION", "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64",
                *("-I" + str(p) for p in (Path(source["config"]) / "hw", rtl, rtl / "libs", rtl / "tmem", rtl / "tcu/v2")),
                ROOT / "hw/unittest/verilator.vlt.in", "--Mdir", obj, "--top-module", BUILDER["TOP"], *parameters,
                "--output-split", "20000", *(ROOT / p for p in build["ordered_rtl"])]
    BUILDER["HOST_ROLES"]["check_compiler_logs"](run, model, ver)
    exact("product-translate", expected)
    require(not re.search(rb"(?im)^\s*%(?:warning|error)", (run / "product-translate.log").read_bytes()),
            "unexpected frontend diagnostic")
    rows = regular(obj / (model + "__verFiles.dat")).read_text().splitlines()
    inputs = []
    for line in rows:
        if line.startswith("S "):
            fields = shlex.split(line)
            name = fields[-1]
            require(name in build["actual_opens"] and regular(Path(name)).stat().st_size == int(fields[1]),
                    "wrong size or foreign frontend input")
            inputs.append(name)
    require(sorted(inputs) == sorted(build["actual_opens"])
            and [shlex.split(line) for line in rows if line.startswith("C ")] == [["C", " ".join(map(str, expected[1:]))]],
            "generated frontend metadata does not match the receipt")

    units = [ROOT / role for role in BUILDER["HOST_ROLES"]["CPP_UNITS"]]
    require(build["cpp_roles"] == {str(p.relative_to(ROOT)): sha(p) for p in units}, "wrong C++ input closure")
    objects = []
    for cpp in units:
        target = regular(run / (cpp.stem + ".o"))
        exact("compile-" + cpp.stem, ["/usr/bin/g++", "-std=c++17", "-O0", "-Wall", "-Wextra", "-Werror",
              "-pedantic", *definitions, "-I" + str(obj),
              "-I" + str(ROOT / BUILDER["HOST_ROLES"]["CLIENT_INCLUDE"]), "-isystem", include, "-isystem", include / "vltstd",
              "-c", cpp, "-o", target])
        objects.append(target)
    model_lib, runtime = obj / (model + "__ALL.a"), obj / "libverilated.a"
    fragment = run / "split-no-pch.mk"
    require(sha(fragment) == runpy.run_path(str(ROOT / BUILDER["PRIOR"]))["FRAGMENT_SHA"],
            "split compilation recipe changed")
    exact("compile-product-rtl", [MAKE, "-C", obj, "-j1", "-f", model + ".mk", "-f", fragment,
          "VM_DEFAULT_RULES=0", "VM_PARALLEL_BUILDS=1", "OBJCACHE=", "CXX=/usr/bin/g++", "LINK=/usr/bin/g++",
          "AR=/usr/bin/ar --thin", "OPT_FAST=-O0", "OPT_SLOW=-O0", model_lib.name, runtime.name])
    exact("link", ["/usr/bin/g++", *objects, model_lib, runtime, "-pthread", "-lpthread", "-latomic", "-o", run / ELF])


def check_record(name, record, limit, log):
    require(record.keys() == {"exit_code", "timeout_seconds", "elapsed_ns", "peak_child_kib_so_far",
                              "disk_free_after", "argv", "output_sha256"}
            and type(record["exit_code"]) is int and record["exit_code"] == 0
            and type(record["timeout_seconds"]) is int and record["timeout_seconds"] == limit
            and type(record["elapsed_ns"]) is int and 0 < record["elapsed_ns"] <= limit * 10**9
            and type(record["peak_child_kib_so_far"]) is int and record["peak_child_kib_so_far"] > 0
            and type(record["disk_free_after"]) is int and record["disk_free_after"] >= 0
            and type(record["argv"]) is list and record["argv"] and all(type(arg) is str for arg in record["argv"])
            and regular(log).stat().st_size <= 32 << 20 and record["output_sha256"] == sha(log),
            f"invalid command evidence: {name}")


def check_build(run, stage, source):
    build = load(run / BUILD)
    exe = regular(run / ELF)
    with exe.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and os.access(exe, os.X_OK), "not an executable model")
    # Before P242 the builder recorded HEAD but did not emit a separate
    # tree field. identity() binds the checked-out tree in both cases.
    require(build["source_head"] == source["head"]
            and (stage.number < 242 or build["source_tree"] == source["tree"])
            and build["manifest_sha256"] == source["manifest_sha256"] and build["elf_sha256"] == sha(exe)
            and build["supervisor_sha256"] == source["supervisor_sha256"]
            and build["resource_profile"] == source["profile"], "wrong model, source, profile or receipt")
    features = expected_features(stage.number)
    fields = {"source_head", "manifest_sha256", "elf_sha256", "supervisor_sha256", "resource_profile",
              "actual_opens", "commands", "cpp_roles", "header_sha256", "model_members", "ordered_rtl",
              "compile_inputs_sha256", "raw_profile", "write_error_close", "second_slot"}
    headers = {244: "second_host_egress_headers", 245: "second_tmem_evidence_header", 246: "second_source_evidence_header"}
    if stage.number >= 242:
        fields.add("source_tree")
    require(build.keys() == features.keys() | fields | {key for n, key in headers.items() if n <= stage.number},
            "unexpected build receipt fields")
    require(type(build["raw_profile"]) is int and build["raw_profile"] == (3 if stage.number >= 224 else 0)
            and build["write_error_close"] is False and build["second_slot"] is False
            and all(build[key] is value for key, value in features.items()), "not the cold pair profile")
    commands = build["commands"]
    require(set(commands) == WINDOW["STAGES"], "incomplete command population")
    for name, record in commands.items():
        limit = {"product-translate": BUILDER["TRANSLATE_LIMIT"],
                 "compile-product-rtl": BUILDER["COMPILE_LIMIT"][source["profile"]]}.get(name, 180)
        check_record(name, record, limit, run / (name + ".log"))
    require(commands["verilator-version"]["argv"] == [source["verilator"], "--version"]
            and (run / "verilator-version.log").read_bytes() == VERILATOR_VERSION
            and source["version"] == VERILATOR_VERSION.decode("ascii").strip(), "wrong Verilator")
    check_commands(run, stage, source, build)
    for step in STAGES:
        enabled = step.number <= stage.number
        symbol = step.feature.upper()
        require((step.feature in build) == enabled and build.get(step.feature, False) is enabled,
                f"wrong build feature: {step.feature}")
        WINDOW["flags"](commands, ("ENABLE_" + symbol, "AIGPU_DXA_" + symbol), enabled)
    VERIFY["second_source_role_extra"](build, HERE / "product-rtl.json", sha, enabled=stage.number == 246)
    for key, suffixes in (("second_host_egress_headers", ("second_host_frame.h", "sim_runner.h")),
                          ("second_tmem_evidence_header", ("second_tmem_evidence.h",))):
        if key in build:
            paths = [HERE / ("dxa_cold_kpair_" + suffix) for suffix in suffixes]
            require(build[key] == {str(path.relative_to(ROOT)): sha(path) for path in paths}, "wrong product header")
    check_archives(run, build)
    symbols = checked(["/usr/bin/nm", "--extern-only", "--defined-only", exe]).splitlines()
    require(any(line.endswith(b" T main") for line in symbols)
            and any(line.endswith((BUILDER["MODEL"] + "9eval_stepEv").encode()) for line in symbols),
            "linked product is missing its real model or main")
    return build


CONTROLS = {case: "--" + switch for switch, names in (
    ("fail-second-result-read", "failed_read read_media_error"),
    ("fail-second-result-write", "failed_write write_media_error"),
    ("second-verify-stale-tag-control", "stale_verify_tag"),
    ("second-retired-tag-control", "retired_import_tag retired_import"),
    ("second-compute-abort-control", "abort compute_abort canceled compute_cancel"),
    ("second-write-close-probe-control", "booked_protocol_fault paid_write_close_fault"),
    ("second-host-held-fault-control", "late_held_fault late_host_fault"),
    ("second-host-stale-tag-control", "stale_host_tag retired_host"),
    ("second-tmem-retire-stale-cookie-control", "stale_cookie"),
    ("second-tmem-retire-booked-fault-control", "booked_fault"),
) for case in names.split()}
REFUSED = {
    "compiled_off_refuses_egress": ["--second-result-host"],
    "framing_requires_egress": ["--second-result-write-close"],
    "modes_are_exclusive": ["--second-result-host"],
    "compiled_off_refuses_retire": ["--second-tmem-lease-retire"],
    "control_requires_retire": ["--second-result-host", "--second-tmem-retire-booked-fault-control"],
}


def case_command(stage, case, run, previous):
    """Derive the expected model, mode, fixture and injection. Never execute a receipt."""
    off = case.startswith(("disabled_", "compiled_off_")) or case.endswith("_off")
    issuer = previous if off else run
    require(issuer, f"{case} needs its predecessor")
    program, work = str(issuer / ELF), run / "file-proof"
    if stage.number == 246:
        old = dict(ordinary_first_on="ordinary_on", ordinary_first_off="ordinary_on",
                   raw_first_on="first_raw_on", raw_first_off="first_raw_on",
                   paired_frame="framed", first_raw_with_pair="raw_first",
                   result_read_media_error="read_media_error", compiled_off_refuses_source_windows="framed")
        inputs = {str(previous / "file-proof" / name): str(work / name) for name in ("first.input", "second.input")}
        args = load(previous / PROOF)["cases"][old[case]]["argv"]
        extra = [] if case.endswith(("_on", "_off")) else ["--second-source-windows"]
        return [program, *(inputs.get(arg, arg) for arg in args[1:-1]), *extra, str(work / "first.input")]

    raw, framed = ["--binary-result"], ["--framed-results"]
    verify, write, host = "--audit-second-verify-pins", "--audit-second-write-pins", "--audit-second-host-pins"
    read, close = "--second-result-verify", "--second-result-write-close"
    second = "bad-crc.input" if case == "bad_crc" else "second.input"
    key = case.removeprefix("disabled_").removeprefix("p242_")
    if stage.number <= 243:
        mode, second = raw, case + ".input"
        if stage.number == 242:
            flags = {"verify_disabled": ["--second-result-write", write], "normal": [read]}.get(case, [read, verify, write])
        else:
            flags = [read if case != key else close, write, verify]
    elif case.startswith(("ordinary_", "first_only_", "first_raw_")) and case != "ordinary_host":
        mode, second, flags = ([] if case.startswith("ordinary_") else raw), None, []
    elif case in REFUSED:
        mode = {"compiled_off_refuses_egress": raw, "modes_are_exclusive": raw + framed}.get(case, framed)
        flags = REFUSED[case]
    elif case.startswith("prior_close_"):
        mode, flags = raw, [close, verify, write]
    else:
        mode = {"ordinary_host": [], "raw_first": raw}.get(case, framed)
        retire = stage.number == 245 and not case.startswith("p244_pair_")
        flags = ["--second-tmem-lease-retire" if retire else "--second-result-host",
                 *([host] if mode else []), verify, write]
    source = ["--second-gzip-input", str(work / second)] if second else []
    control = [CONTROLS[key]] if key in CONTROLS else []
    return [program, *mode, "--codec", "gzip", *source, *flags, *control, str(work / "first.input")]


def signed_result(member):
    values = struct.unpack("128b", gzip.decompress(member))
    return struct.pack("<16i", *(sum(values[base + 8*i + k] * values[base + 32 + 8*j + k]
                                     for base in (0, 64) for k in range(8))
                                  for i in range(4) for j in range(4)))


def paid_transfer(events, case):
    """Bind the ordinary first result and successful second write to distinct identities."""
    summary = events["SIM"]
    require(summary.get("undrained") == "0" and summary.get("media_idle") == summary.get("write_closed") == "1"
            and int(summary["cycles"]) >= int(summary["phy_paid"])
            and int(summary["phy_paid"]) == int(summary["phy_reads"]) + int(summary["phy_writes"]),
            f"unsettled transfer or wrong PHY totals: {case}")
    first, source = events["LEASE_CLOSE"], events["SOURCE_CLOSE"]
    boot, lease = events["BOOT_REARM"], events["SECOND_LEASE"]
    require(all(row.get("paid") == "1" and row.get("held") == "11" for row in (first, source, boot, lease))
            and first.get("status") == lease.get("status") == "0"
            and first.get("epoch") == source.get("epoch") == source.get("boot_id") == "367038513"
            and first.get("prepare_id") == "506072042" and source.get("lease_boundary_live") == "1"
            and boot.get("raw_paid") == boot.get("accepted") == lease.get("raw_paid") == lease.get("live") == "1"
            and boot.get("raw_boot_id") == boot.get("boot_id") == "367038514"
            and lease.get("raw_prepare_id") == lease.get("prepare_id") == "506072043",
            f"wrong lease, source or rearm payment: {case}")
    imported = events["SECOND_IMPORT"]
    write = events["SECOND_RESULT_WRITE"]
    row = events["SECOND_RESULT_READBACK"]
    require(imported.get("epoch") == row.get("epoch") == write.get("epoch") == boot["boot_id"]
            and row.get("prepare_id") == write.get("prepare_id") == lease["prepare_id"]
            and row.get("desc") == write.get("desc") == "36" and write.get("dst") == "832"
            and imported.get("status") == write.get("status") == write.get("write_status") == "0"
            and imported.get("accepted") == imported.get("paid") == imported.get("lease_live") == "1"
            and all(write.get(field) == "1" for field in
                    ("accepted", "paid", "write_paid", "primary_commits", "second_accepted", "second_commits")),
            f"missing paid second write or wrong generation: {case}")


def paired_work(events, case, argv, code, second):
    """Check paid work up to the actual stop point, including a failed import or write."""
    def expect(role, **fields):
        row = events.get(role, {})
        for key, value in fields.items():
            require(row.get(key) == str(value), f"wrong {role}.{key}: {case}")

    total = events["SIM"]
    expect("SIM", prepare_held=11, boot_held=11, verify_held=11, verified_bytes=0 if code else 64)
    # phy_writes counts committed beats. The injected write error also
    # consumes a PHY response without committing another beat.
    uncommitted = int("--fail-second-result-write" in argv)
    require(int(total["commands"]) == int(total["host_paid"]) + 7
            and int(total["phy_paid"]) == int(total["phy_reads"]) + int(total["phy_writes"]) + uncommitted
            and int(total["cycles"]) >= int(total["phy_paid"]) > 0
            and all(event.get("timeout", "0") == "0" for event in events.values()),
            f"inconsistent pair totals or timeout: {case}")
    expect("IMPORT", status=0, de_status=0, gzip_status=0, tmem_paid=3, rows=3)
    host = "--second-result-host" in argv or "--second-tmem-lease-retire" in argv
    require(("SECOND_HOST" in events) == host
            and ("SECOND_HOST_DATA" in events) == ("--audit-second-host-pins" in argv),
            f"unexpected host trace: {case}")
    phases = ("SECOND_IMPORT", "SECOND_READBACK", "SECOND_WRITEBACK",
              "SECOND_RESULT_READBACK", "SECOND_RESULT_AUTH", "SECOND_RESULT_WRITE")

    def inactive(start):
        for role in phases[start:]:
            expect(role, accepted=0, paid=0, held=0, status=0)
        expect("SECOND_RESULT_WRITE", second_commits=0, second_accepted=0, write_paid=0)

    if "--second-retired-tag-control" in argv:
        inactive(0)
        return
    paid = dict(accepted=1, paid=1, held=11, epoch=367038514, timeout=0)
    bad_crc = case.endswith("bad_crc")
    expect("SECOND_IMPORT", **paid, tag=163, status=int(bad_crc), lease_live=1,
           tmem_paid=0 if bad_crc else 3, write_mask=0 if bad_crc else 65535)
    if bad_crc:
        inactive(1)
        return
    expect("SECOND_READBACK", **paid, prepare_id=506072043, status=0, tag=64, stock_paid=3, corrected=0,
           rows=gzip.decompress(fixtures()[1]).hex())
    if "--second-compute-abort-control" in argv:
        expect("SECOND_WRITEBACK_CANCEL", epoch=367038514, desc=36, status=2, held=11,
               abort_accepted=1, fault_canceled=0, native_commits=0)
        expect("SECOND_WRITEBACK", accepted=1, paid=0, st_paid=0, mask=0, tile="")
        inactive(3)
        return
    expect("SECOND_WRITEBACK", **paid, desc=36, status=0, st_paid=1, st_status=0, mask=255, tile=second.hex())
    result = dict(paid, desc=36, prepare_id=506072043)
    expect("SECOND_RESULT_READBACK", **result, status=0, tag=82, ld_paid=1, ld_status=0, ce=0, ue=0,
           row=second.hex())
    expect("SECOND_RESULT_AUTH", **result, tag=181, status=0, cfg_paid=1, cfg_status=0)
    write_error = "--fail-second-result-write" in argv
    read_error = "--fail-second-result-read" in argv
    expect("SECOND_RESULT_WRITE", **result, tag=98, dst=832, status=int(write_error), write_paid=1,
           write_status=5 if write_error else 0, primary_commits=1, second_accepted=1,
           second_commits=int(not write_error), second_errors=int(write_error or read_error))
    if not code or read_error:
        # A completed read, including a paid error, accounts for exactly
        # one more host command than a write-only run. Close and retirement
        # are downstream of successful verification.
        windows = int("--second-source-windows" in argv)
        retire = int("--second-tmem-lease-retire" in argv)
        verify = int("--second-result-write" not in argv)
        close = int(host or "--second-result-write-close" in argv)
        commands = 22 + verify + windows + (0 if read_error else close + int(host) + retire + windows)
        expect("SIM", commands=commands, host_paid=commands - 7, phy_reads=34 + verify, phy_writes=8)
        if verify:
            expect("SECOND_RESULT_VERIFY", **result, write_tag=98, read_tag=85, status=int(read_error), corrected=0)


def raw_case(path):
    with regular(path).open("rb") as stream:
        data = stream.read(65537)
    require(len(data) <= 65536, f"oversized raw case: {path.name}")
    return data


def check_payload(case, record, code, output, log, first, second):
    argv = record["argv"]
    raw, framed = "--binary-result" in argv, "--framed-results" in argv
    data, diagnostics = raw_case(output), raw_case(log)
    if code:
        require(not data, f"result leaked on failure: {case}")
    if case in REFUSED or case == "compiled_off_refuses_source_windows":
        expected = WINDOW["USAGE"] if case.startswith("compiled_off_") else b""
        require(code == 1 and diagnostics == expected, f"wrong pre-startup refusal: {case}")
        return
    if not code and framed:
        # The file proof always uses the published pair. This anchor is only
        # for that fixture, never a matrix-client answer or a DUT substitute.
        require(len(data) == 200 and data[44:108] == first and data[136:] == second
                and digest(data) == "80c36324c565757eccb339ef1c153c7ec1870dd7af45b7911238a7809173e6cb",
                f"wrong paid frame: {case}")
    elif not code and raw:
        require(data == first, f"wrong first result: {case}")

    stream = diagnostics if raw or framed else data
    events = VERIFY["parse_events"](stream)
    require({"SIM", "LEASE_CLOSE", "SOURCE_CLOSE", "BOOT_REARM", "SECOND_LEASE", "IMPORT"} <= events.keys(),
            f"incomplete native trace: {case}")
    summary = events["SIM"]
    require(summary["outcome"] == ("complete", "protocol_fault", "device_failure")[code]
            and int(summary["cycles"]) > 0 and int(summary["phy_paid"]) > 0 and summary["timed_out"] == "0",
            f"wrong native outcome: {case}")
    if raw or framed:
        require(events["PAYLOAD"] == dict(paid="1", held="11", epoch="367038513", descriptor="114",
                                          dst="768", export_tag="155", verify_tag="135"),
                f"missing first host result: {case}")
    if "events" in record:
        require(record["events"] == events, f"changed raw event fields: {case}")
    for field, role in (("total", "SIM"), ("host", "SECOND_HOST"), ("write_close", "SECOND_RESULT_WRITE_CLOSE"),
                        ("tmem", "SECOND_TMEM_LEASE_RETIRE"), ("native", "SECOND_TMEM_STOCK"),
                        ("second_host", "SECOND_HOST")):
        if field in record:
            require(record[field] == events[role], f"changed {role}: {case}")
    if "--second-gzip-input" not in argv:
        return
    require("SECOND_RESULT_WRITE" in events, f"missing second transfer evidence: {case}")
    paired_work(events, case, argv, code, second)
    read_error = "--fail-second-result-read" in argv
    if not code or read_error:
        paid_transfer(events, case)
        row = events["SECOND_RESULT_READBACK"]
        require(row["accepted"] == row["paid"] == row["ld_paid"] == "1" and row["status"] == "0"
                and row["row"] == second.hex(), f"wrong paid second TMEM row: {case}")
        if case != "verify_disabled":
            verify = events["SECOND_RESULT_VERIFY"]
            require(all(verify[k] == "1" for k in ("accepted", "paid", "read_paid", "cfg_install_paid", "cfg_revoke_paid"))
                    and all(verify.get(k) == row[k] for k in ("epoch", "prepare_id", "desc"))
                    and verify.get("write_tag") == events["SECOND_RESULT_WRITE"]["tag"]
                    and verify.get("dst") == "832" and verify.get("held") == "11"
                    and verify["read_status"] == ("5" if read_error else "0")
                    and verify["verified_bytes"] == ("0" if read_error else "64")
                    and verify["data"] == ("" if read_error else second.hex()),
                    f"missing matching destination read: {case}")
        if "--second-result-host" in argv or "--second-tmem-lease-retire" in argv:
            host = events["SECOND_HOST"]
            require(all(host[k] == ("0" if read_error else "1") for k in ("accepted", "paid", "visible")),
                    f"wrong second host visibility: {case}")
            if "--audit-second-host-pins" in argv:
                expected = "" if read_error else second.hex()
                require(events["SECOND_HOST_DATA"] == dict(visible=expected, paid=expected),
                        f"wrong paid second payload: {case}")
        if "--second-tmem-lease-retire" in argv:
            retire = events["SECOND_TMEM_LEASE_RETIRE"]
            require(retire["reuse"] == retire["stock_empty"] == ("0" if read_error else "1"),
                    f"incorrect TMEM retirement: {case}")


def replay_oracle(run, stage, previous, proof):
    """Recheck every original assertion and regenerate the full file receipt.

    Only the typed stage and caller-verified model paths select the checker
    and its arguments. No executable or file path from a log is invoked.
    """
    checker = {242: "result_verify", 243: "result_write_close", 244: "host_result",
               245: "tmem_lease_retire", 246: "source_windows"}[stage.number]
    args = ["--binary", str(run / ELF), "--build-receipt", str(run / BUILD),
            "--output", str(run / "file-proof")]
    if stage.off:
        prefix = "--" + stage.off.lower() + "-off-"
        args += [prefix + "binary", str(previous / ELF), prefix + "build-receipt", str(previous / BUILD)]
    oracle = runpy.run_path(str(HERE / ("test_dxa_cold_kpair_second_" + checker + ".py")))
    try:
        seen = oracle["main"](args, retained=proof)
    except (SystemExit, OSError, ValueError, KeyError, RuntimeError, TypeError, AssertionError) as error:
        raise ValueError(f"{stage.name} retained oracle rejected: {error}") from error
    expected = set(stage.cases)
    if stage.number == 243:
        expected.update(("probe_without_close", "close_without_second_input", "binary_close_disabled"))
    require(seen == expected, f"incomplete retained oracle: {stage.name}")


def check_cases(run, stage, previous):
    proof = load(run / PROOF)
    work = run / "file-proof"
    require(work.resolve(strict=True) == work, "indirect file proof")
    entries = proof["cases"]
    require(set(entries) == stage.cases.keys() and stage.cases, f"incomplete {stage.name} file proof")
    first, second = fixtures()
    corrupt = bytearray(second)
    corrupt[-8] ^= 1
    expected = {"first.input": first}
    if stage.number < 244:
        expected.update({case + ".input": corrupt if case.endswith("bad_crc") else second for case in entries})
    else:
        expected["second.input"] = second
        if stage.number == 244:
            expected["bad-crc.input"] = corrupt
    for name, content in expected.items():
        require(raw_case(work / name) == content, f"wrong fixture: {name}")
    first_cpu, second_cpu = signed_result(first), signed_result(second)
    names = set(expected)
    for case, wanted in stage.cases.items():
        record = entries[case]
        output = regular(work / (case + ".output"))
        log = regular(work / (case + ".log"))
        names.update((output.name, log.name))
        argv = case_command(stage, case, run, previous)
        code = record["code" if stage.number == 244 else "exit_code"]
        require(output.stat().st_size <= 65536 and log.stat().st_size <= 65536,
                f"oversized retained stream: {case}")
        require(argv == record["argv"]
                and type(code) is int and code == wanted and sha(output) == record["stdout_sha256"]
                and sha(log) == record["status_sha256" if stage.number == 242 else "stderr_sha256"],
                f"unbound program, exit code or raw result: {case}")
        if stage.number < 244:
            require(record["input_sha256"] == sha(work / (case + ".input")) and "events" in record,
                    f"missing source or event fields: {case}")
        check_payload(case, record, code, output, log, first_cpu, second_cpu)
    if stage.number == 243:
        # Three pre-startup controls have distinct typed exit and raw records.
        require(proof["actual_close_off_compared"] is True, "missing P242 compiled-off comparison")
        for stem, diagnostic in (("probe_without_close", b""),
                                 ("close_without_second_input", b"second import controls require --second-gzip-input\n"),
                                 ("binary_close_disabled", WINDOW["USAGE"])):
            names.update((stem + ".log", stem + ".output"))
            require(not raw_case(work / (stem + ".output"))
                    and raw_case(work / (stem + ".log")) == diagnostic,
                    f"unexpected CLI startup: {stem}")
    if stage.number == 246:
        evidence = {key: WINDOW["clean_evidence"](raw_case(work / (key + ".log")), second,
                                                 RETIRE["exact_stock_trace"])
                    for key in ("paired_frame", "first_raw_with_pair")}
        evidence["result_read_media_error"] = WINDOW["read_media_evidence"](
            (work / "result_read_media_error.log").read_bytes(), second)
        require(encode(proof["actual_source_evidence"]) == encode(evidence), "changed second-source pin observations")
        require(proof["predecessor_file_proof_sha256"] == sha(previous / PROOF)
                and b"read_status=5" in (work / "result_read_media_error.log").read_bytes()
                and set(proof["actual_source_evidence"]) == {"paired_frame", "first_raw_with_pair", "result_read_media_error"},
                "P246 requires the completed P245 predecessor, two paid results and the read failure")
    require({p.name for p in work.iterdir()} == names | {"receipt.json"}, "wrong raw proof population")
    replay_oracle(run, stage, previous, proof)
    # A coherent rewrite of a trace and its receipt is still a mismatch for
    # this fixed historical corpus. New GEMM workloads have separate oracles.
    REFERENCE["check_raw"](work, REFERENCE["paid_raw"](stage.number))
    return proof, len(names)


def selected_build(build, source):
    """The stricter sibling checker also has to agree with this invoking build."""
    commands = build["commands"]
    require(build["resource_profile"] == source["profile"]
            and commands["verilator-version"]["argv"] == [source["verilator"], "--version"]
            and commands["product-translate"]["argv"][14] == "-I" + str(Path(source["config"]) / "hw"),
            "quarantine build does not use this replay configuration, profile and tool")


def inspect_run(folder, stage, source, previous):
    run = find_result(folder, stage)
    if stage.number in DIAGNOSTICS:
        require(previous, f"{stage.name} requires its immediately preceding file proof")
        build = load(run / BUILD)
        selected_build(build, source)
        require(build["second_read_failure"] is True
                and ("second_source_error_revoke" in build) == (stage == REVOKE)
                and build.get("second_source_error_revoke", False) is (stage == REVOKE),
                f"wrong compiled revocation profile in {stage.name}")
        checker = HERE / f"test_dxa_cold_kpair_{stage.feature}.py"
        prefix = "--" + stage.off.lower() + "-off-"
        summary = checked([sys.executable, "-I", "-S", "-B", checker, "--verify-only",
                           "--binary", run / ELF, "--build-receipt", run / BUILD,
                           prefix + "binary", previous / ELF, prefix + "build-receipt", previous / BUILD,
                           "--output", run / "file-proof"], cwd=Path(source["config"]))
        count, inputs = DIAGNOSTICS[stage.number]
        label = stage.name + "_" + stage.feature.upper()
        require(summary == f"{label}_RETAINED_PASS cases={count} invocations=0\n".encode(),
                f"missing retained diagnostic validation for {stage.name}")
        proof = load(run / PROOF)
        raw_count = 2 * len(proof["cases"]) + len(proof["inputs"])
        require(len(proof["cases"]) == count and len(proof["inputs"]) == inputs
                and build["second_read_failure_manifest_sha256"] == source["failure_manifest_sha256"]
                and proof["predecessor_file_proof_sha256"] == sha(previous / PROOF),
                f"incomplete {stage.name} proof")
    else:
        build = check_build(run, stage, source)
        proof, raw_count = check_cases(run, stage, previous)
    require((proof["source_head"], proof["source_tree"]) == (source["head"], source["tree"]),
            "proof is from a different source")
    on = "elf_sha256" if stage.number <= 243 else "on_elf_sha256"
    record = ("build_receipt_sha256" if stage.number <= 243 else
              "on_receipt_sha256" if stage.number == 244 else "on_build_sha256")
    require(proof[on] == build["elf_sha256"] and proof[record] == sha(run / BUILD), "wrong ON receipt pair")
    if previous:
        off = "close_off_elf_sha256" if stage.number == 243 else "off_elf_sha256"
        off_record = ("close_off_build_receipt_sha256" if stage.number == 243 else
                      "off_receipt_sha256" if stage.number == 244 else "off_build_sha256")
        require(proof[off] == sha(previous / ELF) != proof[on] and proof[off_record] == sha(previous / BUILD),
                "wrong OFF receipt pair")
    return dict(run=str(run), elf_sha256=build["elf_sha256"], build_sha256=sha(run / BUILD),
                proof_sha256=sha(run / PROOF), cases=len(proof["cases"]), raw_files=raw_count,
                actual_opens=len(build["actual_opens"]), commands=len(build["commands"]), inventory=tree(folder))


def replay_root(config, requested, verify_only):
    if not requested:
        require(not verify_only, "verification requires an existing replay directory")
        root = Path(tempfile.mkdtemp(prefix="dxa-cold-pair.", dir=config))
    else:
        root = Path(requested)
        require(root.parent == config and SAFE.fullmatch(str(root)) and root.name not in ("", ".", ".."),
                "use an absolute, direct child of the configured directory")
        if not root.exists() and not verify_only:
            root.mkdir(mode=0o700)
    require(root.is_dir() and root.resolve(strict=True) == root and root.owner() == config.owner(),
            "unowned or indirect replay root")
    return root


@dataclass(frozen=True)
class ReplayPlan:
    """The paid chain and the separate OFF matrix use disjoint journals."""
    schema: str
    stages: tuple[Stage, ...]
    inspect: Callable


def inspect_paid(*args):
    return inspect_run(*args)


PAID_PLAN = ReplayPlan("dxa-cold-pair-v1", SEQUENCE, inspect_paid)


def state_for(root, source, resume_only, plan=PAID_PLAN):
    path = root / "state.json"
    if not any(root.iterdir()):
        require(not resume_only, "no prefix to verify or rebuild")
        save(path, dict(schema=plan.schema, root=str(root), source=source, accepted=[], attempts=[]))
    state = load(path)
    require(set(state) == {"schema", "root", "source", "accepted", "attempts"}
            and state["schema"] == plan.schema and state["root"] == str(root)
            and encode(state["source"]) == encode(source), "configuration, source or tools changed, use a fresh root")
    accepted, attempts = state["accepted"], state["attempts"]
    require(isinstance(accepted, list) and len(accepted) <= len(plan.stages) and isinstance(attempts, list)
            and all(type(index) is int and 0 <= index < len(attempts) for index in accepted)
            and sorted(set(accepted)) == accepted, "invalid replay prefix")
    # The path is always derived here, never taken from a receipt. Old failed
    # and superseded attempts remain visible but cannot serve as predecessors.
    for i, attempt in enumerate(attempts):
        require(attempt["stage"] in {s.name for s in plan.stages}
                and attempt["directory"] == f"{attempt['stage']}.attempt-{i+1:04d}", "invalid attempt directory")
    return state


def prefix(root, state, count, plan=PAID_PLAN):
    previous = None
    source = state["source"]
    for i, index in enumerate(state["accepted"][:count]):
        stage = plan.stages[i]
        attempt = state["attempts"][index]
        folder = root / attempt["directory"]
        argv = stage.command(folder, source["verilator"], source["profile"], previous)
        require(attempt["stage"] == stage.name and attempt["argv"] == argv and attempt["status"] == "accepted"
                and type(attempt["exit_code"]) is int and attempt["exit_code"] == 0
                and all(type(attempt.get(key)) is int and attempt[key] >= minimum
                        for key, minimum in (("start_ns", 1), ("elapsed_ns", 1),
                                             ("free_bytes", 0), ("free_bytes_after", 0)))
                and attempt["make_sha256"] == sha(folder / "make.log"),
                f"unverified predecessor: {stage.name}")
        result = plan.inspect(folder, stage, source, previous)
        require(encode(result) == encode(attempt["result"]), f"changed artifact in {stage.name}")
        previous = Path(result["run"])
    return previous


def execute(root, state, stage, previous, lock, plan=PAID_PLAN):
    source = state["source"]
    index = len(state["attempts"])
    folder = root / f"{stage.name}.attempt-{index+1:04d}"
    argv = stage.command(folder, source["verilator"], source["profile"], previous)
    config = Path(source["config"])
    log = folder / "make.log"
    record = dict(stage=stage.name, directory=folder.name, argv=argv, status="running",
                  start_ns=time.time_ns(), free_bytes=shutil.disk_usage(root).free, exit_code=None)
    state["attempts"].append(record)
    save(root / "state.json", state)
    print(f"Building {stage.name} with {source['profile']}, log {log}", flush=True)
    start = time.monotonic_ns()
    try:
        folder.mkdir(mode=0o700)
        # The Make leader must retain the same open-file description if this
        # process is killed without warning. An active build is never abandoned.
        code, failure = BUILDER["RUN_LOGGED"](argv, cwd=config, output=log, env=environment(), timeout=3600,
                                             pass_fds=() if lock is None else (lock,))
        record.update(exit_code=code, make_sha256=sha(log))
        require(not failure and code == 0, failure or f"make exited {code}")
        require(identity(config, Path(source["verilator"]), source["profile"]) == source,
                "configuration, source or tool drift during stage")
        require(prefix(root, state, len(state["accepted"]), plan) == previous, "predecessor changed during stage")
        result = plan.inspect(folder, stage, source, previous)
    except (Exception, KeyboardInterrupt) as error:
        record.update(status="failed", reason=str(error) or type(error).__name__)
        raise
    else:
        record.update(status="accepted", result=result)
        state["accepted"].append(index)
        print(f"Verified {stage.name} with {result['cases']} cases, run {result['run']}", flush=True)
        return Path(result["run"])
    finally:
        record.update(elapsed_ns=time.monotonic_ns() - start, free_bytes_after=shutil.disk_usage(root).free)
        save(root / "state.json", state)


def replay(root, source, through, rebuild, verify_only, lock=None, *, plan=PAID_PLAN):
    names = [s.name for s in plan.stages]
    count = names.index(through) + 1
    require(not (verify_only and rebuild), "cannot rebuild in verification mode")
    state = state_for(root, source, verify_only or bool(rebuild), plan)
    accepted = state["accepted"]
    keep = names.index(rebuild) if rebuild else min(count, len(accepted))
    require(keep <= len(accepted) and (not rebuild or keep < count), "missing prefix or invalid rebuild range")
    previous = prefix(root, state, keep, plan)
    if verify_only:
        require(keep == count, "incomplete requested prefix")
    else:
        if rebuild:
            del accepted[keep:]
        for attempt in state["attempts"]:
            if attempt["status"] == "running":
                attempt.update(status="abandoned", reason="no completed command record")
        save(root / "state.json", state)
        for stage in plan.stages[keep:count]:
            previous = execute(root, state, stage, previous, lock, plan)
    require(previous and len(accepted) >= count, "no verified result")
    if plan is not PAID_PLAN:
        return state
    print(f"DXA_COLD_PAIR_VERIFIED through={through} reused={keep} built={count - keep} "
          f"model={previous / ELF} state={root / 'state.json'} state_sha256={sha(root / 'state.json')}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    names = tuple(s.name for s in SEQUENCE)
    parser.add_argument("--verilator", type=Path, required=True)
    parser.add_argument("--profile", choices=BUILDER["COMPILE_LIMIT"], default="strict")
    parser.add_argument("--directory", help="new or existing absolute child of this configured directory")
    parser.add_argument("--state-sha256", help="compare state with a previously retained independent digest before reuse")
    parser.add_argument("--through", choices=names, default=STAGES[-1].name)
    parser.add_argument("--rebuild-from", choices=names)
    parser.add_argument("--verify-only", action="store_true", help="audit retained evidence, do not build or run models")
    args = parser.parse_args()
    config = Path.cwd()
    require(all(p.is_absolute() and SAFE.fullmatch(str(p)) for p in (config, ROOT, args.verilator))
            and config != ROOT and not config.is_relative_to(ROOT), "use simple absolute out-of-tree paths")
    # Reject overlapping expensive builds, even if invocations name different roots.
    fd = os.open(config, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        source = identity(config, args.verilator, args.profile)
        root = replay_root(config, args.directory, args.verify_only or bool(args.rebuild_from or args.state_sha256))
        if args.state_sha256:
            require(sha(root / "state.json") == args.state_sha256, "wrong externally pinned replay state")
        print(f"DXA cold pair replay directory {root}", flush=True)
        replay(root, source, args.through, args.rebuild_from, args.verify_only, fd)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, IndexError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"DXA cold pair replay rejected: {error}")
