# SPDX-License-Identifier: Apache-2.0
"""Check ordered rearm, disjoint tags and sticky stale-echo veto on mapped RTL."""
import argparse
import json
import re
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("yosys", type=Path)
    args = parser.parse_args()
    root, out, yosys = (v.resolve() for v in (args.source, args.output, args.yosys))
    if not all(re.fullmatch(r"/[A-Za-z0-9_./-]+", str(v)) for v in (root, out)):
        parser.error("Yosys inputs and output must be simple absolute paths")
    out.mkdir()
    rtl = root / "hw/rtl/hbm3e"
    top = "VX_hbm3e_guarded_boot_rearm"
    version = subprocess.check_output((yosys, "-V"), timeout=10)
    (out / "version.log").write_bytes(version)
    if b"Yosys 0.71+211 (git sha1 bc7e35f27" not in version:
        raise RuntimeError("unexpected mapping tool version")
    net = out / "boot-rearm.json"

    def yosys_step(label, commands, proof=False):
        a = (yosys, "-Q", "-m", "slang", "-p", " ".join(commands))
        r = subprocess.run(a, check=False, capture_output=True, timeout=90)
        (out / (label + ".log")).write_bytes(r.stdout + r.stderr)
        if r.returncode or (proof and b"no model found: SUCCESS!" not in r.stdout):
            raise RuntimeError("mapped " + label + " failed")

    yosys_step("map", (
        f'read_slang --top {top} -G WINDOW_BASE=96\'h000000c00000008000000040'
        f' -G WINDOW_END=96\'h00000100000000c000000080 {rtl}/VX_hbm3e_guarded_boot_provisioner.sv'
        f' {rtl}/{top}.sv;',
        f'synth -top {top} -noabc; check -assert; write_json {net}',
    ))
    module = json.loads(net.read_bytes())["modules"][top]
    if any("LATCH" in cell["type"] for cell in module["cells"].values()):
        raise RuntimeError("unexpected mapped latch in boot rearm")
    defaults = {name: 0 for name, v in module["ports"].items() if v["direction"] == "input"}
    defaults.update(transport_ready=1, guard_req_ready=1, lower_idle=1)

    def boot(trace, start, boot_id, bank):
        trace[start] = {"boot_start_valid": 1, "boot_start_id": boot_id}
        for i in range(3):
            addr = 64 * (i + 1)
            t = start + 1 + 5 * i
            data = 123 * boot_id + addr
            trace[t] = {"boot_data_valid": 1, "boot_data_id": boot_id, "boot_data_addr": addr, "boot_data": data}
            trace[t + 2] = {"guard_rsp_valid": 1, "guard_rsp_op": 1, "guard_rsp_tag": bank + 2 * i}
            trace[t + 4] = {"guard_rsp_valid": 1, "guard_rsp_op": 0, "guard_rsp_tag": bank + 2 * i + 1,
                            "guard_rsp_data": data}
        trace[start + 16] = {"boot_rsp_ready": 1}

    positive = {1: {"reset": 1}}
    boot(positive, 2, 15, 0)
    positive[19] = {"rearm_valid": 1, "rearm_retired_id": 15}
    boot(positive, 21, 16, 128)

    def prove(name, t, expected, changes=None):
        trace = {cycle: fields.copy() for cycle, fields in positive.items() if cycle <= t}
        for cycle, fields in (changes or {}).items():
            trace.setdefault(cycle, {}).update(fields)
        commands = [f'read_json {net}; sat -seq {t} -prove-skip {t-1} -verify']
        commands.extend(f"-set {n} {x}" for n, x in defaults.items())
        commands.extend(f"-set-at {step} {n} {x}" for step, row in sorted(trace.items()) for n, x in row.items())
        commands.extend(f"-prove {n} {value}" for n, value in expected.items())
        yosys_step(name, commands, True)
        return len(expected)

    checks = prove("paid-first-mount", 18, dict(boot_rsp_valid=1, boot_mount_fire=1, boot_rsp_id=15))
    checks += prove("first-exact-rearm", 19, dict(boot_mounted=1, rearm_ready=1, boot_guard_active=0))
    checks += prove("unowned-rearm", 19, dict(boot_mounted=1, rearm_ready=0), {19: dict(rearm_retired_id=17)})
    checks += prove("debt-prevents-rearm", 19, dict(boot_mounted=1, rearm_ready=0), {19: dict(lower_idle=0)})
    checks += prove("private-reset-fence", 20, dict(boot_mounted=0, boot_start_ready=0, guard_req_valid=0))
    checks += prove("stale-second-start", 21, dict(boot_mounted=0, boot_start_ready=0), {21: dict(boot_start_id=15)})
    checks += prove("second-guard-tag-bank", 23, dict(guard_req_valid=1, guard_req_tag=128, guard_req_op=1))
    stale = {24: dict(guard_rsp_tag=0), 25: dict(guard_rsp_valid=1, guard_rsp_tag=128, guard_rsp_op=1),
             26: dict(guard_rsp_valid=0)}
    checks += prove("stale-echo-cannot-pay", 24, dict(boot_protocol_fault=1, boot_guard_active=1, boot_rsp_valid=0), stale)
    checks += prove("stale-echo-drains-real-debt", 26, dict(boot_protocol_fault=1, boot_rsp_valid=1,
                     boot_rsp_status=7, boot_rsp_committed_beats=0, boot_rsp_verified_beats=0, boot_mount_fire=0), stale)
    checks += prove("reauthenticated-image", 37, dict(boot_rsp_valid=1, boot_mount_fire=1, boot_rsp_id=16,
                     boot_rsp_committed_beats=3, boot_rsp_verified_beats=3))
    checks += prove("no-third-bank", 38, dict(boot_mounted=1, rearm_ready=0, boot_start_ready=0),
                     {38: dict(rearm_valid=1, rearm_retired_id=16, boot_start_id=17)})
    print(f"P229_GUARDED_BOOT_REARM_MAP_PASS checks={checks} ports={len(module['ports'])}")


if __name__ == "__main__":
    main()
