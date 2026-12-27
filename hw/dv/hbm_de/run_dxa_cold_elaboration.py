#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check strict SystemVerilog name binding on the exact cold-tile product rosters."""

import argparse
import gc
from pathlib import Path
import runpy
import shlex
import tempfile

try:
    import pyslang as ps
except ImportError:
    raise SystemExit("requires pyslang 12.3.0") from None

ROOT = Path(__file__).resolve().parents[3]
HOME = ROOT / "sim/common/dxa_cold_kpair"
REPLAY = runpy.run_path(str(HOME / "replay_dxa_cold_pair.py"))
BUILD = REPLAY["BUILDER"]
RTL, TOP = ROOT / BUILD["RTL"], BUILD["TOP"]
MODES = ("default", "P246", "P247", "P248")
WINDOW_FEATURES = """
HOST_RESULT PAID_LEASE_RETIRE PAID_SOURCE_RETIRE PAID_BOOT_REARM SECOND_STOCK_LEASE
SECOND_IMPORT SECOND_READBACK SECOND_COMPUTE SECOND_WRITEBACK SECOND_RESULT_READBACK
SECOND_RESULT_AUTH SECOND_RESULT_WRITE SECOND_RESULT_VERIFY SECOND_RESULT_WRITE_CLOSE
SECOND_HOST_RESULT SECOND_TMEM_LEASE_RETIRE SECOND_SOURCE_WINDOWS
""".split()
EXTENSIONS = ["SECOND_READ_FAILURE", "SECOND_SOURCE_ERROR_REVOKE"]
LZA = RTL / "tcu/v2/arith/VX_tcu_v2_mx_lza_norm.sv"
CHAIN = "SECOND_TMEM_LEASE_RETIRE_CONFIGURED"


def need(ok, why):
    if not ok:
        raise ValueError(why)


def old_order(path, target):
    """Restore the real use before declaration in a private copy of the top only."""
    text = path.read_text()
    first = text.index("    localparam bit SECOND_IMPORT_CONFIGURED =")
    stock = text.index("    VX_dxa_v2_stock_tmem_kpair_endpoint #(")
    after = text.index("    if (ENABLE_SECOND_SOURCE_ERROR_REVOKE &&")
    need(first < stock < after and CHAIN in text[first:stock], "unexpected tile declaration order")
    target.write_text(text[:first] + text[stock:after] + text[first:stock] + text[after:])


def instances(scope):
    kind = ps.ast.SymbolKind
    for sym in scope:
        if sym.kind == kind.Instance:
            yield sym
            yield from instances(sym.body)
        elif sym.kind in (kind.GenerateBlock, kind.GenerateBlockArray, kind.InstanceArray):
            if not sym.isUninstantiated:
                yield from instances(sym)


def check(config, level, control=None):
    label = "before-declare" if control else MODES[level]
    rows, _ = BUILD["product_manifest"](ROOT, level >= 1, level >= 2)
    need(len(rows) == 133 + (level >= 2), "unexpected cold-product role count")
    files = []
    for name, digest in rows:
        path = ROOT / name
        need(path.is_relative_to(RTL) and path.resolve(strict=True) == path
             and BUILD["h"](path) == digest, "changed HDL role " + name)
        files.append(path)
    if control:
        old_order(files[-1], control)
        files[-1] = control
    options = ["slang", "--std=1800-2017", "--threads", "1", "--top", TOP,
               "--error-limit=0", "-DASSERTIONS", "-DSIMULATION", "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64"]
    options += ["-I" + str(p) for p in (config / "hw", RTL, RTL / "libs", RTL / "tmem", RTL / "tcu/v2")]
    if level:
        # P247 adds the read report. P248 requires it before enabling cleanup.
        enabled = WINDOW_FEATURES + EXTENSIONS[:level - 1]
        options += ["-GENABLE_" + name + "=1'b1" for name in enabled]
        options += ["-GREQUIRE_IMPORT_WRITE_ORIGIN=1'b1", "-GRAW_RECORD_PROFILE=3"]
    driver = ps.driver.Driver()
    driver.addStandardArgs()
    need(driver.parseCommandLine(shlex.join(options + list(map(str, files))), ps.driver.CommandLineOptions())
         and driver.processOptions() and driver.parseAllSources(), "pyslang setup failed")
    comp = driver.createCompilation()
    roots = comp.getRoot().topInstances
    need(len(roots) == 1 and roots[0].definition.name == TOP and len(comp.getSyntaxTrees()) == len(files),
         "wrong top or missing compilation unit")
    sm = driver.sourceManager
    headers = {sm.getFullPath(buf) for buf in sm.getAllBuffers() if sm.getBufferKind(buf) == ps.BufferKind.IncludeFile}
    need(headers == {RTL / "VX_platform.vh", RTL / "VX_scope.vh"}
         and all(path.resolve(strict=True) == path for path in headers), "unexpected product include set")
    # Report the two existing invalid-branch shifts and reject any new warning.
    known = {(LZA, line, col, "DiagCode(ShiftCountOverflow)", "shift count of '6' overflows 6-bit operand")
             for line, col in ((114, 59), (156, 63))}
    errors = []
    for diag in comp.getAllDiagnostics():
        severity = driver.diagEngine.getSeverity(diag.code, diag.location)
        if severity == ps.DiagnosticSeverity.Ignored:
            continue
        loc = sm.getFullyExpandedLoc(diag.location)
        path = Path(sm.getFileName(loc)).resolve()
        line, col = sm.getLineNumber(loc), sm.getColumnNumber(loc)
        code, message = str(diag.code), driver.diagEngine.formatMessage(diag)
        print(f"{label} {path}:{line}:{col} {severity.name} {code} {message}")
        if diag.isError():
            errors.append((path, code, message))
        else:
            key = (path, line, col, code, message)
            need(severity == ps.DiagnosticSeverity.Warning and key in known, "unexpected diagnostic")
            known.remove(key)
    if control:
        need(errors == [(control, "DiagCode(UsedBeforeDeclared)", f"identifier '{CHAIN}' used before its declaration")],
             "wrong outcome for before-declare control")
        return
    need(not errors and not comp.hasFatalErrors and not comp.hasIssuedErrors, "strict elaboration failed")
    found = list(instances(roots[0].body))
    checks = (
        ("VX_dxa_v2_stock_tmem_kpair_endpoint", True, {"REGISTER_RETIRE_REQUEST_DIAGNOSTIC": level >= 1}),
        ("VX_dxa_v2_second_source_window_close_owner", level >= 1, {"ENABLE_CLOSE": True, "ENABLE_ERROR_REVOKE": level >= 3}),
        ("VX_dxa_v2_second_read_failure_owner", level >= 2, {"ENABLE_FAILURE": True, "ENABLE_SOURCE_REVOKE": level >= 3}),
    )
    for name, present, expected in checks:
        matches = [obj for obj in found if obj.definition.name == name]
        need(len(matches) == int(present), "wrong multiplicity for " + name)
        if present:
            values = {p.name: str(p.value) for p in matches[0].body.parameters if p.name in expected}
            need(values == {k: f"1'b{int(v)}" for k, v in expected.items()}, "wrong parameters for " + name)
    print(f"{label} roles={len(files)} instances={len(found)} warnings={2-len(known)}")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--config", type=Path, required=True)
    config = args.parse_args().config.resolve(strict=True)
    need(getattr(ps, "__version__", None) == "12.3.0", "requires pyslang 12.3.0")
    identity = REPLAY["config_identity"](config)
    print(f"pyslang={ps.__version__} config_sha256={identity['hw/VX_config.vh']}")
    for level in range(len(MODES)):
        check(config, level)
        gc.collect()
    with tempfile.TemporaryDirectory() as tmp:
        check(config, 3, Path(tmp).resolve() / (TOP + ".sv"))
    print("PASS cold-pair strict semantic elaboration modes=4 before_declare_rejected=1")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from None
