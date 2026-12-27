#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run four-state source-window controls and assertion-enabled RTL lint."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import subprocess
import sys
import time


DV = Path(__file__).resolve().parent
ROOT = DV.parents[2]
SUPERVISOR = ROOT / "sw/common/dxa_process.py"
RTL = ROOT / "hw/rtl/dxa/v2"
STOCK = ROOT / "hw/rtl/hbm3e/VX_hbm3e_guarded_window_port.sv"
PREFIX = "VX_dxa_v2_second_source_"
CLOSE = RTL / f"{PREFIX}window_close_owner.sv"
PAIR = RTL / f"{PREFIX}window_pair.sv"
INSTALL = RTL / f"{PREFIX}window_install_owner.sv"
NAMESPACE = RTL / f"{PREFIX}guard_namespace.sv"
FEED = tuple(RTL / f"VX_dxa_v2_hbm_{part}.sv" for part in
             ("read", "two_slot_read", "two_slot_frame_feed"))
REAL_INSTALL = (STOCK, PAIR, CLOSE, INSTALL, *FEED)
REAL_MARKER = "P246 exact paired install + two-slot read + same-adapter close PASS: 54 checks, 3 cases"


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def tool(name):
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"missing executable: {name}")
    return Path(path).resolve(strict=True)


def revision():
    git = ("git", "--no-replace-objects", "-C", str(ROOT))
    head, tree = subprocess.check_output([*git, "rev-parse", "HEAD", "HEAD^{tree}"],
                                         text=True).splitlines()
    changes = subprocess.check_output([*git, "status", "--porcelain", "-z", "--untracked-files=all"])
    return dict(head=head, tree=tree, dirty=bool(changes))


class Run:
    def __init__(self, out):
        self.out = out
        self.steps = {}
        self.sources = {}
        self.run_logged = None

    def track(self, paths):
        for path in paths:
            key = str(path.relative_to(ROOT))
            if path.resolve(strict=True) != path or not path.is_file():
                raise RuntimeError(f"source is not an exact regular path: {path}")
            digest = sha(path)
            if self.sources.setdefault(key, digest) != digest:
                raise RuntimeError(f"changed source: {path}")

    def command(self, name, args, *, expect=0, timeout=60, search_path=None):
        if self.run_logged is None:
            self.track((SUPERVISOR,))
            self.run_logged = runpy.run_path(str(SUPERVISOR))["run_logged"]
            self.track((SUPERVISOR,))
        log = self.out / f"{name}.log"
        argv = list(map(str, args))
        entry = self.steps[name] = {"argv": argv, "expected_exit": expect, "timeout_seconds": timeout}
        start = time.monotonic()
        env = dict(os.environ)
        for key in ("MAKEFLAGS", "VERILATOR_BIN", "VERILATOR_ROOT"):
            env.pop(key, None)
        if search_path is not None:
            env["PATH"] = search_path
            entry["path"] = search_path
        code = None
        try:
            code, failure = self.run_logged(argv, cwd=self.out, output=log, timeout=timeout, env=env)
        finally:
            entry.update(exit_code=code, elapsed_s=time.monotonic() - start,
                         log_sha256=sha(log) if log.is_file() else None)
        if failure:
            raise RuntimeError(f"{name}: {failure}, see {log}")
        if code != expect:
            raise RuntimeError(f"{name}: got exit {code}, expected {expect}, see {log}")
        return log.read_text()

    def lint(self, verilator, path, parameter=None):
        flags = ["--lint-only", "-Wall", "--language", "1800-2012", "--assert", "-DASSERTIONS",
                 "--top-module", path.stem]
        sources = (STOCK, path) if path == PAIR else (path,)
        self.track(sources)
        for mode in ("default", "enabled") if parameter else ("default",):
            options = [f"-G{parameter}=1'b1"] if mode == "enabled" else []
            label = f"{path.stem}-{mode}"
            log = self.command(label, [verilator, *flags, *options, *sources])
            if re.search(r"%(Warning|Error|Fatal)\b", log, re.I) or "VerilationReport" not in log.replace(" ", ""):
                raise RuntimeError(f"{label}: diagnostic or missing Verilator report")

    def simulate(self, name, bench, sources, marker, *options, mutant=None):
        top = "tb_second_source_" + bench
        test = DV / f"{top}.sv"
        self.track((*sources, test))
        binary = self.out / (name + ".vvp")
        files = [mutant if p == CLOSE and mutant else p for p in sources]
        self.command(name + "-build", [self.iverilog, "-g2012", "-s", top, *options,
                                      "-o", binary, *files, test])
        if not binary.is_file() or not binary.stat().st_size:
            raise RuntimeError(f"{name}: no simulation output")
        log = self.command(name, [self.vvp, binary], expect=1 if mutant else 0)
        self.steps[name]["vvp_sha256"] = sha(binary)
        if mutant:
            if log.count("FATAL:") != 1 or marker not in log or "PASS" in log:
                raise RuntimeError("the altered full tag did not trip the intended scoreboard")
        elif ([s for s in log.splitlines() if "PASS" in s] != [marker]
              or re.search(r"^(?:WARNING|ERROR|FATAL):", log, re.M)):
            raise RuntimeError(f"{name}: wrong check count, failure or missing completion")
        self.steps[name]["marker"] = marker
        print(f"negative control caught: {marker}" if mutant else marker)


def simulation_tools(run, args):
    ver = tool(args.verilator)
    run.iverilog = tool(args.iverilog)
    run.vvp = tool(args.vvp)
    for exe, option, pattern in ((ver, "--version", r"Verilator 5\.050 "),
                                 (run.iverilog, "-V", r"Icarus Verilog version "),
                                 (run.vvp, "-V", r"Icarus Verilog runtime version ")):
        label = exe.name + "-version"
        if not re.match(pattern, run.command(label, [exe, option])):
            raise RuntimeError(f"unexpected version from {exe}")
        run.steps[label]["tool_sha256"] = sha(exe)
    return ver


def check(run, args):
    ver = simulation_tools(run, args)
    run.lint(ver, NAMESPACE)
    run.lint(ver, INSTALL, "ENABLE_INSTALL")
    run.lint(ver, CLOSE, "ENABLE_CLOSE")
    run.lint(ver, PAIR, "ENABLE_WINDOWS")
    run.simulate("namespace", "guard_namespace", (NAMESPACE,),
                 "P246_SECOND_SOURCE_GUARD_NAMESPACE_PASS checks=162")
    run.simulate("off", "window_pair_off", (STOCK, PAIR),
                 "P246 compile-off source pair identity PASS: 260 checks")
    run.simulate("install", "window_install", (INSTALL,),
                 "P246 second source install four-state PASS: 201 checks, 25 cases")
    run.simulate("quarantine", "window_install", (INSTALL,),
                 "P246 optional rollback-off quarantine PASS: 11 checks",
                 "-Ptb_second_source_window_install.CHECK_NO_ROLLBACK=1")
    run.simulate("close", "window_close_owner", (CLOSE,),
                 "P246 second source close four-state PASS: 423 checks, 37 cases")
    run.simulate("stock", "window_close_owner", (STOCK, CLOSE, *FEED),
                 "P246 exact two-slot source/stock adapter composition PASS: 68 checks, 2 cases",
                 "-DP246_REAL_SOURCE")
    run.simulate("paired", "window_install", REAL_INSTALL, REAL_MARKER, "-DP246_REAL_INSTALL")
    # Keep the low seven bits intact to distinguish a full-tag check from a class check.
    orig = CLOSE.read_text()
    anchor = "cfg_req_valid[g] ? disable_tag : '0;"
    if orig.count(anchor) != 1:
        raise RuntimeError("unrecognized disable-tag producer")
    altered = run.out / CLOSE.name
    altered.write_text(orig.replace(anchor, "cfg_req_valid[g] ? (disable_tag ^ 8'h80) : '0;"))
    run.simulate("mutant", "window_install", REAL_INSTALL,
                 "sealed closer uses both original actual adapters and exact paired disable tags",
                 "-DP246_REAL_INSTALL", mutant=altered)
    run.steps["mutant"]["altered_rtl_sha256"] = sha(altered)
    run.simulate("restored", "window_install", REAL_INSTALL, REAL_MARKER, "-DP246_REAL_INSTALL")


def run_suite(parser, scope, runner, action):
    args = parser.parse_args()
    out = args.output.resolve()
    if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
        parser.error("require default SIGCHLD disposition to retain tool exit status")
    if out.is_relative_to(ROOT):
        parser.error("--output must be outside the source tree")
    out.mkdir(exist_ok=True, parents=True)
    if any(out.iterdir()):
        parser.error("--output must be an empty directory")
    run = Run(out)
    report = dict(scope=scope, outcome="fail", steps=run.steps, sources=run.sources)
    try:
        report["revision"] = revision()
        run.track((Path(__file__).resolve(), runner))
        action(run, args)
        run.track([ROOT / name for name in run.sources])
        if report["revision"] != revision():
            raise RuntimeError("source revision or dirty status changed during verification")
        report["outcome"] = "pass"
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        report["error"] = str(error)
        print(error, file=sys.stderr)
    path = out / "summary.json"
    path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print(f"{scope} {report['outcome']}: {path}")
    return 0 if report["outcome"] == "pass" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    for name in ("iverilog", "vvp", "verilator"):
        parser.add_argument("--" + name, default=name)
    return run_suite(parser, "Second source windows, four-state DV and assertion-enabled lint",
                     Path(__file__).resolve(), check)


if __name__ == "__main__":
    sys.exit(main())
