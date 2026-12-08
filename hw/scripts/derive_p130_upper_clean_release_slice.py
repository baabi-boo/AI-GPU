#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend exact optional upper GETS with genuine clean-reader directory release."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

FSM="VX_l2_moesi_upper_clean_typed_fsm"
FSM_NEW="VX_l2_moesi_upper_clean_release_typed_fsm"
SLICE="VX_l2_coh_upper_clean_typed_slice_top"
SLICE_NEW="VX_l2_coh_upper_clean_release_typed_slice_top"
PINS={
    FSM:"5472b69c2b790e0ec45e0d0aaf6e0256a600aa524463573f74d05de9e53e73de",
    SLICE:"01e0c57ad4a18af1e3786ad61a61e11d8eefa0be8e9890eabc2922efcae71ed5",
}
OWNER_GUARD="""    wire profile_eval_owned = profile_eval_hit && eval_dir_entry.state == DIR_ST_M
        && eval_dir_entry.owner_node == eval_req.src_node && eval_dir_entry.sharer_vec == profile_eval_src_mask;
"""
PLAN_GATE="""                    if (blocked != PROFILE_OK) begin
                        profile_reason_r <= blocked;
                        stage_r          <= FSM_SEND_RSP;
                    end else begin
                        is_cur_own = profile_putm_authorized_r;
"""
EXACT_RELEASE="""                    if (profile_req_release && (!dir_hit_r || !dir_ent_r.valid
                        || dir_ent_r.line_tag != req_r.addr[L2_PA_W-1:7] || dir_ent_r.state != DIR_ST_S
                        || dir_ent_r.owner_node != '0 || dir_ent_r.dirty_in_llc || !dir_ent_r.sf_tracked
                        || !(|(dir_ent_r.sharer_vec & caller_mask))
                        || (|(dir_ent_r.sharer_vec & ~LOCAL_SHARERS))
                        || trk_next_sharer_vec != (dir_ent_r.sharer_vec & ~caller_mask)
                        || trk_next_owner_node != '0))
                        blocked = PROFILE_OWNER;

                    if (blocked != PROFILE_OK) begin
                        profile_reason_r <= blocked;
                        stage_r          <= FSM_SEND_RSP;
                    end else if (profile_req_release) begin
                        // This exact otherwise clean S reader is leaving.
                        // Send the existing directory update only. No
                        // synthetic SLC/backing receipt or data side effect.
                        final_state_r    <= trk_next_sharer_vec == '0 ? DIR_ST_I : DIR_ST_S;
                        grant_stable_r   <= MOESI_I;
                        next_sharers_r   <= trk_next_sharer_vec;
                        next_owner_r     <= '0;
                        next_dirty_llc_r <= 1'b0;
                        stage_r          <= FSM_DIR_COMMIT;
                    end else begin
                        is_cur_own = profile_putm_authorized_r;
"""
EDITS={
    FSM:(FSM_NEW,(
        ("module "+FSM+" #(","module "+FSM_NEW+" #("),
        ("wire profile_eval_read = eval_req.op == COH_REQ_GETS;",
         "wire profile_eval_read = eval_req.op == COH_REQ_GETS;\n"
         "    wire profile_eval_release = eval_req.op == COH_REQ_PUTS;"),
        ("&& !eval_req.poison && profile_eval_read","&& !eval_req.poison && (profile_eval_read || profile_eval_release)"),
        (OWNER_GUARD,OWNER_GUARD+"""    wire profile_eval_clean_sharer = profile_eval_hit && eval_dir_entry.state == DIR_ST_S
        && eval_dir_entry.owner_node == '0 && !eval_dir_entry.dirty_in_llc && eval_dir_entry.sf_tracked
        && !(|(eval_dir_entry.sharer_vec & ~LOCAL_SHARERS))
        && (|(eval_dir_entry.sharer_vec & profile_eval_src_mask));
    wire profile_req_release = req_r.op == COH_REQ_PUTS;
"""),
        ("else if (eval_ecc_ue || eval_dir_entry.poison)",
         "else if (eval_ecc_ue || eval_dir_entry.poison || (profile_eval_release && eval_ecc_ce))"),
        ("else if (eval_req.op == COH_REQ_PUTM && !profile_eval_owned)",
         "else if ((eval_req.op == COH_REQ_PUTM && !profile_eval_owned)\n"
         "                              || (profile_eval_release && !profile_eval_clean_sharer))"),
        (PLAN_GATE,EXACT_RELEASE),
        ('    logic profile_status_valid_r, profile_putm_authorized_r, profile_refused_r;',
         '    logic profile_status_valid_r, profile_putm_authorized_r, profile_refused_r;\n    logic profile_release_commit_paid_r;'),
        ('                        req_r                    <= eval_req;',
         "                        profile_release_commit_paid_r <= 1'b0;\n                        req_r                    <= eval_req;"),
        ("\n            profile_status_r         <= '0;\n",
         "\n            profile_status_r         <= '0;\n            profile_release_commit_paid_r <= 1'b0;\n"),
        ("            if (dir_upd_valid_r && dir_upd_ready) begin\n                dir_upd_valid_r <= 1'b0;\n",
         "            if (dir_upd_valid_r && dir_upd_ready) begin\n                dir_upd_valid_r <= 1'b0;\n                if (profile_req_release && profile_reason_r == PROFILE_OK && stage_r == FSM_SEND_RSP\n                    && dir_upd_addr_r == req_r.addr && dir_upd_way_r == dir_way_r\n                    && dir_upd_entry_r.sharer_vec == next_sharers_r\n                    && dir_upd_entry_r.state == final_state_r)\n                    profile_release_commit_paid_r <= 1'b1;\n"),
        ('                        end else begin\n                            commit_ent.valid        = (final_state_r != DIR_ST_I);',
         '                        end else if (profile_req_release) begin\n                            commit_ent            = dir_ent_r;\n                            commit_ent.valid      = (final_state_r != DIR_ST_I);\n                            commit_ent.state      = final_state_r;\n                            commit_ent.sharer_vec = next_sharers_r;\n                            commit_ent.sf_tracked = commit_ent.valid;\n                        end else begin\n                            commit_ent.valid        = (final_state_r != DIR_ST_I);'),
        ('if (!dir_upd_valid_r && !coh_rsp_out_r.valid) begin',
         'if (!dir_upd_valid_r && !coh_rsp_out_r.valid &&\n                        (!profile_req_release || profile_reason_r != PROFILE_OK || profile_release_commit_paid_r)) begin'),
        ("coh_rsp_out_r.ecc_ce      <= eff_op != COH_RSP_NACK && ecc_ce_r;",
         "coh_rsp_out_r.ecc_ce      <= (eff_op == COH_RSP_DATA_S || eff_op == COH_RSP_ERR) && ecc_ce_r;"),
    )),
    SLICE:(SLICE_NEW,(
        ("module "+SLICE+" #(","module "+SLICE_NEW+" #("),
        ("    "+FSM+" #(","    "+FSM_NEW+" #("),
    )),
}

def exact(s,a,b):
    if s.count(a)!=1:
        raise ValueError(f"nonunique guarded release site: {a!r}")
    return s.replace(a,b,1)

def project(role,raw):
    if sha256(raw).hexdigest()!=PINS[role]:
        raise ValueError("not exact optional P129 upper clean RTL")
    target,edits=EDITS[role]
    start=raw.decode("utf-8")
    body=start
    for a,b in edits:
        body=exact(body,a,b)
    inverse=body
    for a,b in reversed(edits):
        inverse=exact(inverse,b,a)
    if inverse!=start:
        raise ValueError("not invertible to the exact prior role")
    return target,body.encode("utf-8"),len(edits)

if __name__=="__main__":
    parser=argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    parser.add_argument("--fsm",type=Path,required=True)
    parser.add_argument("--slice",type=Path,required=True)
    parser.add_argument("--out-dir",type=Path,required=True)
    args=parser.parse_args()
    results={}
    receipts={}
    for role,file in ((FSM,args.fsm),(SLICE,args.slice)):
        if file.name!=role+".sv":
            raise ValueError("wrong exact input")
        name,data,count=project(role,file.read_bytes())
        results[name]=data
        receipts[role]={"input":PINS[role],"output":sha256(data).hexdigest(),"sites":count,"name":name}
    args.out_dir.mkdir()
    for name,data in results.items():
        with (args.out_dir/(name+".sv")).open("xb") as f:
            f.write(data)
    print(json.dumps(receipts,sort_keys=True))
