#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check strict SystemVerilog name binding on the exact cold-tile product rosters."""

import argparse
import gc
import json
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
# The ordered feature names are independent of REPLAY's argument builder.
MODES = (219, 224, 227, 228, 230, 231, *range(235, 249))
FEATURES = """
HOST_RESULT PAID_LEASE_RETIRE PAID_SOURCE_RETIRE PAID_BOOT_REARM SECOND_STOCK_LEASE
SECOND_IMPORT SECOND_READBACK SECOND_COMPUTE SECOND_WRITEBACK SECOND_RESULT_READBACK
SECOND_RESULT_AUTH SECOND_RESULT_WRITE SECOND_RESULT_VERIFY SECOND_RESULT_WRITE_CLOSE
SECOND_HOST_RESULT SECOND_TMEM_LEASE_RETIRE SECOND_SOURCE_WINDOWS SECOND_READ_FAILURE
SECOND_SOURCE_ERROR_REVOKE
""".split()
FEDP = RTL / "tcu/v2/fp8_bf16/VX_tcu_v2_fp8_bf16_fedp_unit.sv"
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


def parameters(obj):
    return {p.name: str(p.value) for p in obj.body.parameters}


def check_profile(top, number):
    selected = MODES.index(number)
    expected = {"ENABLE_" + name: i < selected for i, name in enumerate(FEATURES)}
    expected.update(REQUIRE_IMPORT_WRITE_ORIGIN=number >= 235, ENABLE_SECOND_RESULT_SLOT=False,
                    ALLOW_VERIFIED_READ_ERROR_CLOSE=False, ALLOW_EXPORT_WRITE_MEDIA_CLOSE=False)
    actual = parameters(top)
    need(all(actual.get(k) == f"1'b{int(v)}" for k, v in expected.items())
         and actual["RAW_RECORD_PROFILE"] == ("3" if number >= 224 else "0"),
         f"wrong top parameters for P{number}")


def check_arrays(found, number):
    # This checks actual generated hierarchy and parameters. Arithmetic
    # and ready/valid transfer are tested by separate formal and RTL runs.
    parents = ["u_export_service.u_export.u_local.u_import_compute"]
    if number >= 237:
        parents.append("g_second_import.u_owner")
    expected = {
        f"{TOP}.{parent}.g_compute.u_array.g_pe_rows[{row}].u_pe_row."
        f"g_pe_cols[{col}].u_pe.u_fp8_bf16_fedp.u_int8_dot"
        for parent in parents for row in range(4) for col in range(4)
    }
    dots = [obj for obj in found if obj.definition.name == "VX_tcu_v2_int8_dot_acc"]
    need(len(dots) == len(expected) and {d.hierarchicalPath for d in dots} == expected,
         f"wrong INT8 dot placement in P{number}")
    for dot in dots:
        actual = parameters(dot)
        need(actual["LANES"] == "8" and actual["PROD_W"] == "16" and actual["SUM_W"] == "36",
             "wrong INT8 width at " + dot.hierarchicalPath)
        need(actual["OUT_REG"] == "1'b1", "unregistered INT8 dot at " + dot.hierarchicalPath)
    return len(dots)


def check(config, number, *, control=None, bypass=None):
    label = "before-declare" if control else "dot-bypass" if bypass else f"P{number}"
    rows, _ = BUILD["product_manifest"](ROOT, number >= 246, number >= 247)
    need(len(rows) == 133 + (number >= 247), "unexpected cold-product role count")
    files = []
    for name, digest in rows:
        path = ROOT / name
        need(path.is_relative_to(RTL) and path.resolve(strict=True) == path
             and BUILD["h"](path) == digest, "changed HDL role " + name)
        files.append(path)
    if control:
        old_order(files[-1], control)
        files[-1] = control
    if bypass:
        text = FEDP.read_text()
        site = ".OUT_REG (1'b1)\n    ) u_int8_dot ("
        need(text.count(site) == 1, "unexpected FEDP dot instance")
        bypass.write_text(text.replace(site, site.replace("1'b1", "1'b0")))
        files[files.index(FEDP)] = bypass
    options = ["slang", "--std=1800-2017", "--threads", "1", "--top", TOP,
               "--error-limit=0", "-DASSERTIONS", "-DSIMULATION", "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64"]
    options += ["-I" + str(p) for p in (config / "hw", RTL, RTL / "libs", RTL / "tmem", RTL / "tcu/v2")]
    options += REPLAY["expected_switches"](min(number, 246))[0]
    if number >= 247:
        options.append("-GENABLE_SECOND_READ_FAILURE=1'b1")
    if number >= 248:
        options.append("-GENABLE_SECOND_SOURCE_ERROR_REVOKE=1'b1")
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
    check_profile(roots[0], number)
    found = list(instances(roots[0].body))
    checks = (
        ("VX_dxa_v2_stock_tmem_kpair_endpoint", True,
         {"ENABLE_LEASE_RELEASE": number >= 227, "EXPORT_WRITE_ORIGIN": number >= 235,
          "EXPORT_LEASE_EVIDENCE": number >= 245, "REGISTER_RETIRE_REQUEST_DIAGNOSTIC": number >= 245}),
        ("VX_dxa_v2_second_source_window_close_owner", number >= 246,
         {"ENABLE_CLOSE": True, "ENABLE_ERROR_REVOKE": number >= 248}),
        ("VX_dxa_v2_second_read_failure_owner", number >= 247,
         {"ENABLE_FAILURE": True, "ENABLE_SOURCE_REVOKE": number >= 248}),
    )
    for name, present, expected in checks:
        matches = [obj for obj in found if obj.definition.name == name]
        need(len(matches) == int(present), "wrong multiplicity for " + name)
        if present:
            values = parameters(matches[0])
            need(all(values.get(k) == f"1'b{int(v)}" for k, v in expected.items()), "wrong parameters for " + name)
    count = check_arrays(found, number)
    print(f"{label} roles={len(files)} instances={len(found)} registered_dots={count} warnings={2-len(known)}")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--config", type=Path, required=True)
    config = args.parse_args().config.resolve(strict=True)
    need(getattr(ps, "__version__", None) == "12.3.0", "requires pyslang 12.3.0")
    identity = REPLAY["config_identity"](config)
    print(f"pyslang={ps.__version__} config_sha256={identity['hw/VX_config.vh']}")
    replay = (*REPLAY["REFERENCE"]["EARLY"], *REPLAY["SEQUENCE"])
    need(MODES == tuple(stage.number for stage in replay)
         and len(set(MODES)) == len(MODES) == 20 and len(set(FEATURES)) == len(FEATURES) == 19,
         "incomplete profile list")
    # Report the four formal inputs separately. The solver and this
    # elaboration use different defines and still require distinct runs.
    dot_files = ("tcu/v2/VX_tcu_v2_pkg.sv", "tcu/v2/fp8_bf16/VX_tcu_v2_int8_dot_acc.sv",
                 "VX_platform.vh", "VX_scope.vh")
    pins = {str((RTL / f).relative_to(ROOT)): BUILD["h"](RTL / f) for f in dot_files}
    print("registered_inputs=" + json.dumps(pins, sort_keys=True))
    for number in MODES:
        check(config, number)
        gc.collect()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        check(config, 248, control=root / (TOP + ".sv"))
        try:
            check(config, 248, bypass=root / FEDP.name)
        except ValueError as exc:
            need(str(exc).startswith("unregistered INT8 dot at "), "wrong bypass diagnostic: " + str(exc))
            print(f"dot-bypass rejected: {exc}")
        else:
            raise ValueError("accepted bypassed INT8 output register")
    print("PASS cold-pair strict semantic elaboration modes=20 before_declare_rejected=1 dot_bypass_rejected=1")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from None
