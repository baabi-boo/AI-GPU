#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Restrict exact optional typed paired cache to true upper clean GETS."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

FSM = "VX_l2_moesi_paired_sector_typed_fsm"
FSM_NEW = "VX_l2_moesi_upper_clean_typed_fsm"
SLICE = "VX_l2_coh_paired_sector_typed_slice_top"
SLICE_NEW = "VX_l2_coh_upper_clean_typed_slice_top"
PINS = {
    FSM:"ab0a53f2dc8158042ac2e64ca3685ce49ab5ef82192c913da8b89df3017b1482",
    SLICE:"6d59ec987c971f9f2f8e940dbb5918aed569322f93b3268a51646c9c8d6ea093",
}
SPECS = {
    FSM:(FSM_NEW, (
        ("module "+FSM+" #(", "module "+FSM_NEW+" #("),
        ("wire profile_eval_read = eval_req.op == COH_REQ_GETS || eval_req.op == COH_REQ_GETM;",
         "wire profile_eval_read = eval_req.op == COH_REQ_GETS;"),
        ("&& !eval_req.poison && (profile_eval_read || eval_req.op == COH_REQ_PUTM)",
         "&& !eval_req.poison && profile_eval_read"),
        ("&& (!profile_eval_read || eval_req.wdata == '0)",
         "&& eval_req.wdata == '0"),
        ("&& eval_req.addr[6:0] == 0 && eval_req.sector_mask == 2'b01",
         "&& eval_req.addr[6:0] == 7'h40 && eval_req.sector_mask == 2'b10"),
        ("? choose_rsp_op(req_r.op, eff_grant, 1'b0, 1'b0, 1'b0) : COH_RSP_NACK;",
         "? choose_rsp_op(req_r.op, eff_grant, 1'b0, 1'b0, 1'b0)\n"
         "                            : (ecc_ue_r ? COH_RSP_ERR : COH_RSP_NACK);"),
        ("coh_rsp_out_r.src_node    <= {4'd0, local_die_id};",
         "coh_rsp_out_r.src_node    <= L2_NODE_ID_W'(SLICE_ID);"),
        ("coh_rsp_out_r.ecc_ce      <= ecc_ce_r;",
         "coh_rsp_out_r.ecc_ce      <= eff_op != COH_RSP_NACK && ecc_ce_r;"),
        ("coh_rsp_out_r.poison      <= 1'b0;",
         "coh_rsp_out_r.poison      <= eff_op == COH_RSP_ERR;"),
    )),
    SLICE:(SLICE_NEW, (
        ("module "+SLICE+" #(", "module "+SLICE_NEW+" #("),
        ("    "+FSM+" #(", "    "+FSM_NEW+" #("),
    )),
}

def once(s,before,after):
    if s.count(before)!=1:
        raise ValueError(f"nonunique upper coherent role site: {before!r}")
    return s.replace(before,after,1)

def project(role,raw):
    if sha256(raw).hexdigest()!=PINS[role]:
        raise ValueError("not exact verified P118 typed input")
    target, edits = SPECS[role]
    original=raw.decode("utf-8")
    new=original
    for x,y in edits:
        new=once(new,x,y)
    inverse=new
    for x,y in reversed(edits):
        inverse=once(inverse,y,x)
    if inverse!=original:
        raise ValueError("upper-only slice projection cannot restore ancestor")
    return target,new.encode("utf-8"),len(edits)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    p.add_argument("--fsm",type=Path,required=True)
    p.add_argument("--slice",type=Path,required=True)
    p.add_argument("--out-dir",type=Path,required=True)
    a=p.parse_args()
    sections={FSM:a.fsm,SLICE:a.slice}
    bodies={}
    receipts={}
    for role,file in sections.items():
        if file.name!=role+".sv":
            raise ValueError("wrong exact L2 typed source role")
        name,raw,edits=project(role,file.read_bytes())
        bodies[name]=raw
        receipts[role]={"input":PINS[role],"generated":name,"sha256":sha256(raw).hexdigest(),"inverse_sites":edits}
    a.out_dir.mkdir()
    for name,body in bodies.items():
        with (a.out_dir/(name+".sv")).open("xb") as f:
            f.write(body)
    print(json.dumps(receipts,sort_keys=True))

if __name__=="__main__":
    main()
