# SPDX-License-Identifier: Apache-2.0
"""Bounded checks on the actual optional TMEM lease owner after generic mapping."""
from pathlib import Path
import json,subprocess,sys

src,out,y=(Path(a).resolve() for a in sys.argv[1:])
out.mkdir()
top="VX_dxa_v2_tmem_kpair_lease"
rtl=src/"hw/rtl/dxa/v2"/(top+".sv")
net=out/"mapped.json"
def run(cmd,file):
    r=subprocess.run((y,"-Q","-m","slang","-p",cmd),check=False,capture_output=True,timeout=90)
    file.write_bytes(r.stdout+r.stderr)
    assert r.returncode==0,(file,r.returncode)
    return r.stdout
version=subprocess.check_output((y,"-V"),timeout=10)
(out/"tool.log").write_bytes(version)
assert b"Yosys 0.71+211 (git sha1 bc7e35f27" in version
run(f"read_slang --top {top} -G ENABLE_RELEASE=1 {src/'hw/rtl/tmem/VX_tmem_pkg.sv'} {rtl}; synth -top {top} -noabc; check -assert; write_json {net}",out/"map.log")
def packed(fields):
    width=value=0
    for n,v in fields: width+=n;value=(value<<n)|v
    return f"{width}'h{value:x}"
def reply(status,cols):
    return packed(((1,1),(3,status),(4,1),(9,0),(10,cols),(9,0)))
entry=packed(((1,1),(1,0),(1,0),(4,1),(9,0),(10,64),(8,32),(2,0),(5,2),(16,3)))
base=dict(reset=0,independent_fault=0,prepare_valid=0,prepare_id=31,prepare_rsp_ready=0,
          retire_valid=0,retire_id=31,retire_drained=0,retire_rsp_ready=0,
          stock_alloc_ready=0,stock_alloc_rsp=0,stock_query_valid=0,stock_query_entry=0)
trace={1:dict(reset=1),2:dict(prepare_valid=1),4:dict(stock_alloc_ready=1),
       5:dict(stock_alloc_rsp=reply(0,64)),7:dict(stock_alloc_ready=1),
       8:dict(stock_alloc_rsp=reply(0,64),stock_query_valid=1,stock_query_entry=entry),
       11:dict(prepare_rsp_ready=1),14:dict(retire_valid=1,retire_drained=1),
       16:dict(stock_alloc_ready=1),17:dict(stock_alloc_rsp=reply(0,64)),19:dict(stock_alloc_ready=1),
       20:dict(stock_alloc_rsp=reply(5,0),stock_query_valid=1),24:dict(retire_rsp_ready=1),
       25:dict(prepare_id=32)}
def check(name,cycle,proof,edits=None):
    tr={i:dict(x) for i,x in trace.items()}
    for t,k in (edits or {}).items(): tr.setdefault(t,{}).update(k)
    cmd=[f"read_json {net}; sat -seq {cycle} -verify -prove-skip {cycle-1}"]
    cmd.extend(f"-set {k} {v}" for k,v in base.items())
    cmd.extend(f"-set-at {i} {k} {v}" for i,row in tr.items() if i<=cycle for k,v in row.items())
    cmd.extend(f"-prove {k} {v}" for k,v in proof.items())
    assert b"no model found: SUCCESS!" in run(" ".join(cmd),out/(name+".log"))
    return len(proof)
checks=check("no-free-before-accepted-drain",13,dict(allocation_live=1,stock_alloc_valid=0,retire_ready=0))
checks+=check("actual-free-offer",15,dict(allocation_live=0,stock_alloc_valid=1,stock_alloc_op=1))
checks+=check("free-not-enough",18,dict(stock_alloc_valid=1,stock_alloc_op=2,retire_rsp_valid=0,prepare_ready=0))
checks+=check("held-paid-close",21,dict(retire_rsp_valid=1,retire_rsp_id=31,retire_rsp_status=0,retire_rsp_stock_seen=3,prepare_ready=0))
checks+=check("paid-close-reopens-new-id",25,dict(prepare_ready=1,retire_rsp_valid=0,allocation_live=0))
checks+=check("old-id-refused",25,dict(prepare_ready=0),{25:dict(prepare_id=31)})
checks+=check("missing-query-closes-failed",21,dict(retire_rsp_valid=1,retire_rsp_status=3,retire_rsp_stock_seen=1,
                                                   lease_protocol_fault=1),{20:dict(stock_query_valid=0)})
checks+=check("missing-query-never-reopens",25,dict(prepare_ready=0,lease_protocol_fault=1),{20:dict(stock_query_valid=0)})
m=json.loads(net.read_bytes())["modules"][top]
assert not any("LATCH" in x["type"] for x in m["cells"].values())
print(f"P226_GENERIC_PAID_LEASE_CLOSE_PASS checks={checks} ports={len(m['ports'])}")
