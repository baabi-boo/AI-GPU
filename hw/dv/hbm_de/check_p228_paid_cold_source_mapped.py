# SPDX-License-Identifier: Apache-2.0
"""Verify selected exact retirement traces on the mapped source owner."""
import json
from pathlib import Path
import subprocess,sys

src,p,y=(Path(x).resolve() for x in sys.argv[1:])
p.mkdir()
f=src/"hw/rtl/dxa/v2/VX_dxa_v2_guarded_cold_source_fence.sv"
top="VX_dxa_v2_guarded_cold_source_fence"
net=p/"source.json"
version=subprocess.check_output((y,"-V"),timeout=10)
(p/"tool.log").write_bytes(version)
assert b"Yosys 0.71+211 (git sha1 bc7e35f27" in version
build=subprocess.run((y,"-Q","-m","slang","-p",
    f"read_slang --top {top} -G ENABLE_PAID_SOURCE_RETIRE=1 {f}; synth -top {top} -noabc; check -assert; write_json {net}"),
    check=False,capture_output=True,timeout=90)
(p/"map.log").write_bytes(build.stdout+build.stderr)
assert build.returncode==0
m=json.loads(net.read_bytes())["modules"][top]
assert not any("LATCH" in c["type"] for c in m["cells"].values())
ins={k:0 for k,v in m["ports"].items() if v["direction"]=="input"}
B,E=0x015ac8,0x13f2
ins.update(phy_platform_ready=1,boot_start_ready=1,boot_start_id=B,boot_rsp_id=B,
           boot_rsp_committed_beats=3,boot_rsp_verified_beats=3,boot_mounted=1,
           phy_cmd_ready=3,phy_cpl_ready=3,source_use_epoch=E,retire_boot_id=B,retire_epoch=E,
           retire_job_paid=1,retire_client_idle=1)
trace={1:dict(reset=1,boot_mounted=0),2:dict(boot_mounted=0,boot_start_valid=1),
       3:dict(boot_mounted=0,boot_rsp_valid=1,boot_rsp_ready=1,boot_mount_fire=1),
       6:dict(source_use_take=1),8:dict(retire_valid=1),10:dict(retire_rsp_ready=1)}
def check(name,t,prop,change=None):
    flow={i:dict(row) for i,row in trace.items()}
    for i,fields in (change or {}).items():
        flow.setdefault(i,{}).update(fields)
    cmd=[f"read_json {net}; sat -seq {t} -prove-skip {t-1} -verify"]
    cmd.extend(f"-set {name} {value}" for name,value in ins.items())
    cmd.extend(f"-set-at {i} {name} {value}" for i,fields in flow.items() if i<=t for name,value in fields.items())
    cmd.extend(f"-prove {name} {value}" for name,value in prop.items())
    r=subprocess.run((y,"-Q","-p"," ".join(cmd)),capture_output=True,timeout=90,check=False)
    (p/(name+".log")).write_bytes(r.stdout+r.stderr)
    assert r.returncode==0 and b"no model found: SUCCESS!" in r.stdout,name
    return len(prop)
native={7:dict(phy_cmd_valid=1,phy_cmd_op=18,phy_cmd_token=2340)}
total=check("prep-paid",5,dict(source_open=1,source_prepared=1,retire_rsp_valid=0))
total+=check("owned-close",8,dict(retire_ready=1,retire_rsp_valid=0,source_open=1))
total+=check("held-close",9,dict(source_prepared=1,source_open=0,retire_rsp_valid=1,
                                retire_rsp_boot_id=B,retire_rsp_epoch=E))
total+=check("close-paid",11,dict(source_open=0,retire_rsp_valid=0,retire_ready=0))
total+=check("unpaid-original-job",8,dict(retire_ready=0,source_open=1,retire_rsp_valid=0),
             {8:dict(retire_job_paid=0)})
total+=check("request-debt-priority",8,dict(retire_ready=0,native_debt_clear=0,source_open=1,retire_rsp_valid=0),native)
total+=check("wrong-boot-id",9,dict(retire_rsp_valid=0,source_open=0,protocol_fault=1,source_prepared=1),
             {8:dict(retire_boot_id=B+1)})
total+=check("stalled-data-offer",8,dict(retire_ready=0,native_debt_clear=1,source_open=1,retire_rsp_valid=0),
             {8:dict(phy_cmd_valid=1,phy_cmd_ready=2,phy_cmd_op=18,phy_cmd_token=2340)})
total+=check("stalled-return-head",8,dict(retire_ready=0,native_debt_clear=1,source_open=1,retire_rsp_valid=0),
             {8:dict(phy_cpl_valid=1,phy_cpl_ready=2,phy_cpl_token=2340)})
total+=check("known-maintenance-not-data",8,dict(retire_ready=1,native_debt_clear=1,source_open=1),
             {8:dict(phy_cmd_valid=1,phy_cmd_ready=2,phy_cmd_op=36)})
total+=check("wrong-job-epoch",9,dict(retire_rsp_valid=0,source_open=0,protocol_fault=1,source_prepared=1),
             {8:dict(retire_epoch=E+1)})
print(f"P228_COLD_SOURCE_RETIRE_MAP_PASS checks={total} ports={len(m['ports'])}")
