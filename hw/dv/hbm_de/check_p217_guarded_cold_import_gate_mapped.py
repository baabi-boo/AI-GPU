#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the mapped one-job cold aperture gate, not the guarded PHY backend."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy

TOP="VX_dxa_v2_guarded_cold_import_gate"
RUNNER_PIN="e307428800f9546014e86892e6e7858a33cab8e3acc88c4b52fe08b1405bbe32"
EPOCH="32'hb2170010"
BASE={
    "reset":0,"source_open":0,"source_protocol_fault":0,"boot_rsp_valid":0,"boot_rsp_ready":0,
    "boot_rsp_id":EPOCH,"boot_rsp_status":0,"boot_rsp_committed_beats":3,"boot_rsp_verified_beats":3,
    "boot_rsp_fault_addr_valid":0,"import_valid":1,"import_tag":0xc7,"import_epoch":EPOCH,
    "import_bytes":151,"import_base":0x25f,"job_ready":1,
}
FLOW={1:{"reset":1},2:{"boot_rsp_valid":1},3:{"boot_rsp_valid":1},4:{"boot_rsp_valid":1,"boot_rsp_ready":1},
      6:{"source_open":1},7:{"source_open":1}}

def check(run,y,w,label,props,edits=None):
    path={t:dict(v) for t,v in FLOW.items()}
    for t,v in (edits or {}).items():
        path.setdefault(t,{}).update(v)
    for t,values in props.items():
        cmd=[f"read_json gate.json; sat -seq {t}"]
        cmd.extend(f"-set {k} {v}" for k,v in BASE.items())
        cmd.extend(f"-set-at {edge} {k} {v}" for edge,row in sorted(path.items()) for k,v in row.items() if edge<=t)
        cmd.append(f"-prove-skip {t-1} -verify")
        cmd.extend(f"-prove {k} {v}" for k,v in values.items())
        raw=run([y,"-p"," ".join(cmd)],w,f"{label}-t{t}.log")
        if raw.count(b"no model found: SUCCESS!")!=1:
            raise RuntimeError("missing mapped observation: "+label)
    return sum(map(len,props.values()))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("source","gate","output","yosys"):
        p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    source,gate,w,y=map(Path.resolve,(a.source,a.gate,a.output,a.yosys))
    helper=source/"hw/dv/hbm_de/check_scoped_writer_mapped_b.py"
    if sha256(helper.read_bytes()).hexdigest()!=RUNNER_PIN:
        raise ValueError("unexpected pinned mapped subprocess helper")
    run=runpy.run_path(str(helper))["run"]
    w.mkdir(parents=True,exist_ok=False)
    (w/"gate.sv").symlink_to(gate)
    run([y,"-V"],w,"tool.log",marker=b"Yosys 0.71+211 (git sha1 bc7e35f27")
    run([y,"-m","slang","-p",f"read_slang --top {TOP} gate.sv; synth -top {TOP} -flatten -noabc; "
                           "check -assert; write_json gate.json"],w,"map.log")
    shape=json.loads((w/"gate.json").read_text())["modules"][TOP]["ports"]
    assert len(shape["import_base"]["bits"])==48 and len(shape["job_window_end"]["bits"])==32
    before={"import_ready":0,"job_valid":0,"identity_fault":0}
    blocked={"import_ready":0,"job_valid":0,"identity_fault":1}
    match={2:before,3:before,4:before,5:before,6:{
        "job_valid":1,"import_ready":1,"job_window_base":0x240,"job_window_end":0x300,
        "job_tag":0xc7,"job_epoch":EPOCH,"job_bytes":151,"job_base":0x25f,"identity_fault":0,
    },7:before}
    total=check(run,y,w,"authorized",match)
    for name,changes,at,expected in (
        ("held-report",{4:{"boot_rsp_ready":0}},6,blocked),
        ("late-mount",{6:{"source_open":0}},6,before),
        ("bad-cookie",{6:{"import_epoch":"32'hb2170011"}},6,blocked),
        ("wide-alias",{6:{"import_base":"48'h00010000025f"}},6,blocked),
        ("overrun",{6:{"import_bytes":"32'hffffffff"}},6,blocked),
        ("media-terminal",{4:{"boot_rsp_status":3,"boot_rsp_verified_beats":2,"boot_rsp_fault_addr_valid":1},
                           6:{"source_open":0}},6,before),
        ("malformed-terminal",{4:{"boot_rsp_verified_beats":2},6:{"source_open":0}},6,blocked),
        ("fault-before-job",{6:{"source_protocol_fault":1}},6,blocked),
        ("downstream-stall",{6:{"job_ready":0}},6,{
            **before,"job_tag":0xc7,"job_epoch":EPOCH,"job_base":0x25f,"job_bytes":151}),
    ):
        total+=check(run,y,w,name,{at:expected},changes)
    print(f"P217_GUARDED_COLD_IMPORT_GATE_MAPPED_PASS checks={total} source_sha256={sha256(gate.read_bytes()).hexdigest()}")

if __name__=="__main__":
    main()
