#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check paid AXI-Lite response reachability in the generic mapped writer."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

TOPS = ("axil_writer_scoped_synth_scope", "axil_writer_fixed_synth_scope")
WRITER = "VX_dxa_v2_b2_scoped_transport_axil_writer.sv"
OLD = "&& ((^axil.bresp) !== 1'bx);"


def run(args, work, log, status=0, marker=None):
    got = subprocess.run(args, cwd=work, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, check=False)
    (work / log).write_bytes(got.stdout)
    if got.returncode != status or (marker and marker not in got.stdout):
        raise RuntimeError(f"{log}: unexpected tool result ({got.returncode})")
    return got.stdout


def synth(yosys, root, hw_build, work, writer, label, top):
    rtl = root / "hw/rtl"
    includes = {"configured": hw_build, "rtl": rtl, "libs": rtl / "libs", "cp": rtl / "cp"}
    sources = {
        "bus.sv": rtl / "cp/VX_cp_axil_s_if.sv",
        "planner.sv": rtl / "dxa/v2/VX_dxa_v2_b2_qualified_tail_word_plan.sv",
        "writer.sv": writer,
        "boundary.sv": Path(__file__).resolve().parent / (top + ".sv"),
    }
    if top == TOPS[1]:
        sources["fixed_wrapper.sv"] = rtl / "dxa/v2/VX_dxa_v2_b2_transport_axil_writer.sv"
    # Slang's command lexer preserves quote characters. Controlled aliases
    # avoid ambiguous interpolation and admit paths containing whitespace.
    alias = work / label
    alias.mkdir()
    for key, path in (includes | sources).items():
        if not path.exists():
            raise FileNotFoundError(path)
        (alias / key).symlink_to(path)
    inc_args = " ".join(f"-I{label}/{name}" for name in includes)
    src_args = " ".join(f"{label}/{name}" for name in sources)
    cmd = (f"read_slang {inc_args} --top {top} {src_args}; "
           f"synth -top {top} -flatten -noabc; check -assert; write_json {label}.json")
    run([yosys, "-m", "slang", "-p", cmd], work, label + "-map.log")
    module = json.loads((work / (label + ".json")).read_bytes())["modules"][top]
    return {key: module["ports"][key]["bits"] for key in
            ("bready", "result_valid", "result_bresp")}


def response_trace(code, edge, scoped):
    # t1 reset; t2 book; t3 register offer; t4 take AW/W;
    # t5 observe the registered taken; t6 hold B; t7 pay B; t8 idle.
    controls = {"reset": 0, "req_valid": 0, "req_kind": 4, "bvalid": 0,
                "bresp": code, "rvalid": 0, "awready": 1, "wready": 1,
                "result_ready": 0}
    if scoped:
        controls.update(req_pair=1, req_half_hi=0, req_scope_epoch=0x412,
                        req_scope_base=384, req_scope_first=448, req_scope_last=512)
    changes = ((1, "reset", 1), (2, "req_valid", 1), (6, "bvalid", 1),
               (7, "bvalid", 1), (7, "result_ready", 1))
    args = [f"sat -seq {edge} -set-init-undef -set-def-inputs"]
    args.extend(f"-set {port} {value}" for port, value in controls.items())
    args.extend(f"-set-at {t} {port} {value}" for t, port, value in changes if t <= edge)
    return " ".join(args)


def prove(yosys, work, label, code, *, scoped, inverse=False):
    # The properties constrain outputs only, leaving inputs in one fixed
    # trace. Each query proves at the named future edge after a joint reset.
    atoms = [(2, "req_ready", 1), (4, "awvalid", 1), (4, "awaddr", 0x120),
             (4, "wvalid", 1), (4, "wdata", 512 if scoped else 128),
             (4, "wstrb", 15), (5, "taken", 1),
             (6, "result_valid", 1), (6, "bready", 0),
             (6, "result_bresp", code), (7, "result_valid", 1),
             (7, "result_bresp", code), (7, "bready", 1),
             (8, "result_valid", 0), (8, "idle", 1), (8, "protocol_fault", 0)]
    if scoped:
        atoms.extend(((5, "taken_pair", 1), (6, "result_pair", 1),
                      (6, "result_half_hi", 0), (6, "result_scope_epoch", 0x412),
                      (6, "result_scope_last", 512)))
    if inverse:
        atoms = [(6, "result_valid", 1)]
    queries = [response_trace(code, edge, scoped) +
               f" -prove-skip {edge - 1} -prove {port} {value}" +
               (" -falsify" if inverse else " -verify")
               for edge, port, value in atoms]
    output = run([yosys, "-p", f"read_json {label}.json; " + "; ".join(queries)],
                 work, f"{label}-b{code}-sat.log")
    expect = b"model found: FAIL!" if inverse else b"no model found: SUCCESS!"
    if output.count(expect) != len(atoms):
        raise RuntimeError(f"{label} response {code}: missing expected SAT receipts")
    return len(atoms)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yosys", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--configured-hw", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pre-fix", type=Path, required=True)
    opt = parser.parse_args()
    work = opt.output.resolve()
    work.mkdir(parents=True, exist_ok=False)
    yosys, root, hw_build = map(lambda p: p.resolve(),
                                (opt.yosys, opt.source, opt.configured_hw))
    run([yosys, "-V"], work, "tool.log", marker=b"Yosys 0.71+211 (git sha1 bc7e35f27")
    writer = root / "hw/rtl/dxa/v2" / WRITER
    pre_fix = opt.pre_fix.resolve()
    if sha256(pre_fix.read_bytes()).hexdigest() != (
            "e086cca28b608acd403224fc96c37bd12581121fb1afb34a17612206748b4c60"):
        raise RuntimeError("unexpected archived pre-fix writer")
    if OLD not in pre_fix.read_text() or OLD in writer.read_text():
        raise RuntimeError("expected distinct fixed/pre-fix writer sources")
    checks = negatives = 0
    for top in TOPS:
        scoped = top == TOPS[0]
        profile = "scoped" if scoped else "fixed"
        old, new = profile + "-before", profile + "-repaired"
        old_ports = synth(yosys, root, hw_build, work, pre_fix, old, top)
        new_ports = synth(yosys, root, hw_build, work, writer, new, top)
        if old_ports != {"bready": ["0"], "result_valid": ["0"], "result_bresp": ["0", "0"]}:
            raise RuntimeError(f"{profile}: pre-fix map did not exhibit expected collapse")
        if any(not all(isinstance(bit, int) for bit in bits) for bits in new_ports.values()):
            raise RuntimeError(f"{profile}: a repaired response port still contains a constant")
        checks += sum(prove(yosys, work, new, code, scoped=scoped) for code in range(4))
        negatives += prove(yosys, work, old, 0, scoped=scoped, inverse=True)
    print(f"SCOPED_WRITER_MAPPED_B_PASS proofs={checks} prefixed_counterexamples={negatives}")



if __name__ == "__main__":
    main()
