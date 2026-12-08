#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the opt-in same-home ingress buffer from exact P135 mounted RTL."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

STEM = "p2_clean_paired_release"
NEW = "p2_clean_paired_buffer"
ROLE_KIND = ("core_guard", "mesh_channel", "guarded_rs_soc_top")
GUARD, MESH, TOP = tuple(f"VX_{STEM}_{suffix}" for suffix in ROLE_KIND)
N_GUARD, N_MESH, N_TOP = tuple(f"VX_{NEW}_{suffix}" for suffix in ROLE_KIND)
BOARD, N_BOARD = "tb_"+TOP.removeprefix("VX_"), "tb_"+N_TOP.removeprefix("VX_")
PINS = {
    GUARD: "ee3db96d7c01f61a0518e8f544e30e97ddd9238dbba9ab2327f71c449cf54313",
    MESH: "4613c5dd66a02da817eae25e22c1b16554b196384efc40dd34f063678bf3bbbf",
    TOP: "15a3291172fab1143734125b33ca968804d395dee2fe2e9956fb52ca0bbe26ed",
    BOARD: "a15fc20f5bbc28ccf58a3027dad0c9218d4e99765077c5420697596aea7ef568",
}
POLICY = "VX_p2_clean_same_home_buffer_policy_pkg.sv"
POLICY_SHA = "be20bd3b738c8dc46423458c02e262770b84fdf3a70fa9c10a2b76569320ee46"
READ_ME = (
    "// before the older public result pays. A different line to the same slice\n"
    "// may enter only after the older transport return is actually accepted;\n"
    "// this prevents a new debt getting behind a slice's terminal park. Other\n"
    "// home slices remain independent. Reset is shared with the mounted mesh;\n"
)
NEW_READ_ME = (
    "// before the older public result pays. An otherwise idle core can stage a\n"
    "// different line behind a same-home transport owner. The staged request\n"
    "// owns its line but cannot offer until a later edge after the old stock\n"
    "// return pays and the destination admits work. Other homes stay independent.\n"
    "// Reset is shared with the mounted mesh;\n"
)
OLD_ADMIT = """        // Current access flags only qualify fresh lawful admissions. A
        // local rejection creates no cache/NoC debt, and a prior valid or
        // owed return is never suppressed by either new gate.
        assign fresh_eligible[p] = idle_available[p] && legal_offer[p] && media_open && !slice_parked[home]
            && !conflicts && !home_conflicts;
        assign core_req_ready[p] = (idle_available[p] && !legal_offer[p])
            || (fresh_eligible[p] && (!tie || tie_next_q == PORT_SELECT));
        assign capture[p] = core_req_in[p].valid && core_req_ready[p];
"""
NEW_ADMIT = """        // A staged request keeps its line reservation but never owns the
        // stock transport while pending. Do not let a new same-home offer
        // take the next free transport away from an accepted staged peer.
        wire pending_claim = buffer_pending[1-p] && home == stock_home[1-p];
        wire staged_home_busy = stock_transport[1-p] && accepted_home_q == stock_home[1-p];
        wire staged_line_conflict = stock_live[1-p]
            && accepted_req_q.addr[L2_PA_W-1:7] == stock_line[1-p];
        wire p2_shbuf_admit_e admit_mode = p2_shbuf_admit(
            idle_available[p] && legal_offer[p] && media_open && !slice_parked[home],
            conflicts, home_conflicts, pending_claim);
        wire queued_eligible = admit_mode == P2_SHBUF_QUEUE;
        assign fresh_eligible[p] = admit_mode == P2_SHBUF_IMMEDIATE;
        assign core_req_ready[p] = (idle_available[p] && !legal_offer[p]) || queued_eligible
            || (fresh_eligible[p] && (!tie || tie_next_q == PORT_SELECT));
        assign capture[p] = core_req_in[p].valid && core_req_ready[p];
        assign buffer_capture[p] = capture[p] && queued_eligible;
        assign buffer_promote[p] = p2_shbuf_promote(
            !reset && WINDOWS_OK && !fault_q && !soc_rsp_in[p].valid && buffer_pending[p],
            media_open, slice_parked[accepted_home_q], staged_home_busy, staged_line_conflict);
"""
OLD_CAPTURE_CHECK = """                if (check_capture_q && check_lawful_q)
                    assert (state_q == OFFER_SOC && soc_req_out[p] == check_captured_req_q
                        && accepted_home_q == 1'(l2_hash_slice_id(check_captured_req_q.addr, 1'b0)));
"""
NEW_CAPTURE_CHECK = """                if (check_capture_q && check_lawful_q) begin
                    assert (accepted_req_q == check_captured_req_q
                        && accepted_home_q == 1'(l2_hash_slice_id(check_captured_req_q.addr, 1'b0)));
                    if (check_pending_capture_q)
                        assert (state_q == PENDING && !soc_req_out[p].valid);
                    else
                        assert (state_q == OFFER_SOC && soc_req_out[p] == check_captured_req_q);
                end
                if (check_pending_wait_q || check_promote_q) begin
                    assert (accepted_req_q == check_staged_req_q && accepted_home_q == check_staged_home_q);
                    if (check_pending_wait_q)
                        assert (state_q == PENDING && !soc_req_out[p].valid);
                    else
                        assert (state_q == OFFER_SOC && soc_req_out[p] == check_staged_req_q);
                end
                if (buffer_pending[p]) begin
                    assert (!stock_transport[p] && !soc_req_out[p].valid
                        && !core_req_ready[p] && !soc_rsp_ready[p] && !core_rsp_out[p].valid);
                    if (buffer_promote[p])
                        assert (!staged_home_busy && !staged_line_conflict
                            && media_open && !slice_parked[accepted_home_q]);
                end
"""
OLD_GATE_CHECK = """                if (legal_offer[p] && (!media_open || slice_parked[home] || conflicts || home_conflicts))
                    assert (!capture[p]);
                if (capture[p] && lawful) begin
                    assert (media_open && !slice_parked[home] && !conflicts && !home_conflicts);
"""
NEW_GATE_CHECK = """                if (legal_offer[p] && (!media_open || slice_parked[home] || conflicts || pending_claim))
                    assert (!capture[p]);
                if (capture[p] && lawful) begin
                    assert (media_open && !slice_parked[home] && !conflicts && !pending_claim);
                    assert (buffer_capture[p] == home_conflicts);
"""
BOARD_PORT = """    output wire [1:0] actual_guarded_issue,
"""
BOARD_NEW_PORT = """    output wire [1:0] actual_guarded_issue,
    output wire [1:0] buffer_pending,
    output wire [1:0] buffer_capture,
    output wire [1:0] buffer_promote,
    output wire [1:0] buffer_transport_owned,
    output wire [658:0] observed_guarded_request [2],
    output wire [658:0] observed_buffered_request [2],
    output wire [575:0] h0_other_line_codeword,
    output wire [38:0] h0_other_meta_tag,
    output wire [2:0] h0_other_meta_partition,
    output wire [1:0] h0_other_meta_valid,
    output wire [1:0] h0_other_meta_dirty,
    output wire [1:0] h0_other_meta_parity,
"""
OBS = "    // Mesh ejection and public payment are distinct physical edges.\n"
SITE = "u_dut.u_coherent_slices.u_storage.g_slice[0].u_lane.u_endpoint.u_residency"
OBS_EXTRA = f"""    assign h0_other_line_codeword = {SITE}.u_data_bank.g_banks[1].u_bank_sram.ram[4];
    assign h0_other_meta_tag = {SITE}.meta_q[1][2].tag;
    assign h0_other_meta_partition = {SITE}.meta_q[1][2].partition;
    assign h0_other_meta_valid = {SITE}.meta_q[1][2].valid_mask;
    assign h0_other_meta_dirty = {SITE}.meta_q[1][2].dirty_mask;
    assign h0_other_meta_parity = {SITE}.meta_q[1][2].parity;
"""
SAVE = "        assign actual_saved_home[n] = u_dut.u_transport.u_admission.g_core[n].accepted_home_q;\n"
SAVE_EXTRA = """        assign observed_guarded_request[n] = u_dut.u_transport.guarded_req[n];
        assign observed_buffered_request[n] = u_dut.u_transport.u_admission.g_core[n].accepted_req_q;
        assign buffer_pending[n] = u_dut.u_transport.u_admission.buffer_pending[n];
        assign buffer_capture[n] = u_dut.u_transport.u_admission.buffer_capture[n];
        assign buffer_promote[n] = u_dut.u_transport.u_admission.buffer_promote[n];
        assign buffer_transport_owned[n] = u_dut.u_transport.u_admission.stock_transport[n];
"""
def spec(role):
    if role == GUARD:
        return N_GUARD, (
            (READ_ME, NEW_READ_ME),
            (f"module {GUARD} import", f"module {N_GUARD} import"),
            ("    import VX_p2_disjoint_clean_home_policy_pkg::*; #(\n",
             "    import VX_p2_disjoint_clean_home_policy_pkg::*;\n"
             "    import VX_p2_clean_same_home_buffer_policy_pkg::*; #(\n"),
            ("        IDLE, OFFER_SOC, WAIT_SOC, HOLD_SOC, HOLD_LOCAL\n",
             "        IDLE, OFFER_SOC, WAIT_SOC, HOLD_SOC, HOLD_LOCAL, PENDING\n"),
            ("    wire [1:0] offered_home, stock_home;\n",
             "    wire [1:0] offered_home, stock_home;\n"
             "    wire [1:0] buffer_pending, buffer_capture, buffer_promote;\n"),
            ("        assign stock_live[p] = state_q == OFFER_SOC || state_q == WAIT_SOC || state_q == HOLD_SOC;\n",
             "        assign buffer_pending[p] = state_q == PENDING;\n"
             "        assign stock_live[p] = buffer_pending[p] || state_q == OFFER_SOC\n"
             "            || state_q == WAIT_SOC || state_q == HOLD_SOC;\n"),
            (OLD_ADMIT, NEW_ADMIT),
            ("                            accepted_home_q <= home;\n                            state_q <= OFFER_SOC;\n",
             "                            accepted_home_q <= home;\n"
             "                            state_q <= buffer_capture[p] ? PENDING : OFFER_SOC;\n"),
            ("                    OFFER_SOC: if (issue)\n",
             "                    PENDING: if (buffer_promote[p])\n"
             "                        state_q <= OFFER_SOC;\n"
             "                    OFFER_SOC: if (issue)\n"),
            ("        logic check_capture_q, check_lawful_q, check_issue_q, check_wait_q;\n",
             "        logic check_capture_q, check_lawful_q, check_issue_q, check_wait_q;\n"
             "        logic check_pending_capture_q, check_pending_wait_q, check_promote_q, check_staged_home_q;\n"
             "        l2_coh_req_t check_staged_req_q;\n"),
            ("                check_capture_q <= 1'b0;\n",
             "                check_capture_q <= 1'b0;\n"
             "                check_pending_capture_q <= 1'b0;\n"
             "                check_pending_wait_q <= 1'b0;\n"
             "                check_promote_q <= 1'b0;\n"
             "                check_staged_home_q <= 1'b0;\n"
             "                check_staged_req_q <= '0;\n"),
            ("                check_capture_q <= capture[p];\n",
             "                check_capture_q <= capture[p];\n"
             "                check_pending_capture_q <= buffer_capture[p];\n"
             "                check_pending_wait_q <= buffer_pending[p] && !buffer_promote[p];\n"
             "                check_promote_q <= buffer_promote[p];\n"
             "                if (buffer_pending[p]) begin\n"
             "                    check_staged_req_q <= accepted_req_q;\n"
             "                    check_staged_home_q <= accepted_home_q;\n"
             "                end\n"),
            (OLD_CAPTURE_CHECK, NEW_CAPTURE_CHECK),
            (OLD_GATE_CHECK, NEW_GATE_CHECK),
            ("            assert (!(stock_live[0] && stock_live[1] && stock_line[0] == stock_line[1]));\n",
             "            assert (!(stock_live[0] && stock_live[1] && stock_line[0] == stock_line[1]));\n"
             "            assert ((buffer_pending & stock_transport) == '0);\n"
             "            assert ($onehot0(buffer_pending) && $onehot0(buffer_capture));\n"),
        )
    if role == MESH:
        return N_MESH, ((f"module {MESH} import", f"module {N_MESH} import"),
                        (f"    {GUARD} #(", f"    {N_GUARD} #("))
    if role == TOP:
        return N_TOP, ((f"module {TOP} import", f"module {N_TOP} import"),
                       (f"    {MESH} #(", f"    {N_MESH} #("))
    if role == BOARD:
        return N_BOARD, ((f"module {BOARD} #(", f"module {N_BOARD} #("),
                         (f"    {TOP} #(", f"    {N_TOP} #("),
                         (BOARD_PORT, BOARD_NEW_PORT),
                         (OBS, OBS_EXTRA + "\n" + OBS),
                         (SAVE, SAVE + SAVE_EXTRA))
    raise ValueError(role)

def project(path, role):
    raw = path.read_bytes()
    if path.name != role + ".sv" or sha256(raw).hexdigest() != PINS[role]:
        raise ValueError(f"drifted source for {role}")
    target, edits = spec(role)
    body = raw.decode("ascii")
    for a,b in edits:
        if body.count(a) != 1:
            raise ValueError(f"nonunique forward anchor {a[:80]!r}")
        body = body.replace(a,b,1)
    restored = body
    for a,b in reversed(edits):
        if restored.count(b) != 1:
            raise ValueError(f"nonunique inverse anchor {b[:80]!r}")
        restored = restored.replace(b,a,1)
    if restored.encode("ascii") != raw:
        raise ValueError(f"inverse differs for {role}")
    output = body.encode("ascii")
    return target+".sv", output, {"input":PINS[role],"output":sha256(output).hexdigest(),
                                 "edits":len(edits),"inverse":True}

def main():
    cli = argparse.ArgumentParser(allow_abbrev=False,description=__doc__)
    for field in ("guard","mesh","top","board","policy","out-dir"):
        cli.add_argument("--"+field,type=Path,required=True)
    cli.add_argument("--check",action="store_true")
    args=cli.parse_args()
    if args.policy.name!=POLICY or sha256(args.policy.read_bytes()).hexdigest()!=POLICY_SHA:
        raise ValueError("wrong paired-buffer authored policy")
    rows=[project(path,role) for path,role in zip((args.guard,args.mesh,args.top,args.board),(GUARD,MESH,TOP,BOARD))]
    if args.check:
        if {p.name for p in args.out_dir.iterdir()}!={name for name,_,_ in rows}:
            raise ValueError("wrong mounted projection directory roles")
        for name,body,_ in rows:
            if (args.out_dir/name).read_bytes()!=body:
                raise ValueError(f"projected {name} differs")
    else:
        args.out_dir.mkdir()
        for name,body,_ in rows:
            with (args.out_dir/name).open("xb") as dst:
                dst.write(body)
    print(json.dumps({name:receipt for name,_,receipt in rows},sort_keys=True))

if __name__=="__main__":
    main()
