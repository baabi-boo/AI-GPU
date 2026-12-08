#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exact inverse projections for the opt-in P105 single-stock/multi-resident mount."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
import re

# Exact source/inverse checks are part of the projector contract.
if not __debug__:
    raise RuntimeError("source-bound projection requires Python assertions enabled")
old_name="VX_dxa_v2_rv64_guarded_role_pair_rs_host_burst_snappy_tile"
new_name="VX_dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile"
def pinned(path,digest):
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=digest: raise ValueError(path.name)
    return raw.decode()
OLD = "VX_dxa_v2_guarded_host_loan_pair_bind_src128"
NEW = "VX_dxa_v2_guarded_host_loan_pair_bind_resident128"
BINDER_SHA256 = "df3d3d36f91db519bfd3abcc6e5f5128c7e02b1922f9966df1ff1622e0a1bc07"
EDITS = (
    (f"module {OLD} #(",f"module {NEW} #("),
    ("    parameter integer COUNT_WIDTH = 19,\n"
     "    parameter logic [31:0] SOURCE_BASE = 32'h0000_3000\n",
     "    parameter integer COUNT_WIDTH = 19\n"),
    ("    input  wire [31:0]                 bind_epoch,\n",
     "    input  wire [31:0]                 bind_epoch,\n"
     "    input  wire [31:0]                 bind_source_epoch,\n"
     "    input  wire [31:0]                 bind_source_base,\n"
     "    input  wire [31:0]                 bind_source_end,\n"),
    ("    localparam logic [32:0] SOURCE_END = {1'b0, SOURCE_BASE} + 33'd128;\n"
     "    localparam bit SHAPE_OK = JOB_BITS >= 1 && COUNT_WIDTH >= 1 && COUNT_WIDTH <= 32\n"
     "                           && SOURCE_BASE[6:0] == 0 && SOURCE_END <= 33'h08000_0000;\n",
     "    localparam bit SHAPE_OK = JOB_BITS >= 1 && COUNT_WIDTH >= 1 && COUNT_WIDTH <= 32;\n"
     "    wire [32:0] candidate_limit = {1'b0, bind_source_base} + 33'd128;\n"
     "    wire selected_shape_ok = bind_source_base[6:0] == 0\n"
     "                          && candidate_limit <= 33'h08000_0000\n"
     "                          && candidate_limit == {1'b0, bind_source_end};\n"),
    (f'"{OLD}: invalid loan geometry"',f'"{NEW}: invalid parameter geometry"'),
    ("    logic [31:0] epoch_q;\n","    logic [31:0] epoch_q, source_epoch_q;\n"),
    ("    logic [31:0] held_epoch_q;\n","    logic [31:0] held_epoch_q, held_source_epoch_q;\n"
     "    logic [31:0] held_source_base_q, held_source_end_q;\n"),
    ("fill_lease_epoch == epoch_q;", "fill_lease_epoch == source_epoch_q;"),
    ("    wire fresh_context = SHAPE_OK && bind_context_ok && bind_epoch != 0\n",
     "    wire fresh_context = SHAPE_OK && bind_context_ok && bind_epoch != 0\n"
     "                      && bind_source_epoch != 0 && selected_shape_ok\n"),
    ("    assign fill_bind_epoch = fill_offer_held_q ? held_epoch_q : bind_epoch;\n",
     "    assign fill_bind_epoch = fill_offer_held_q ? held_source_epoch_q : bind_source_epoch;\n"
     "    wire [31:0] candidate_source_base = fill_offer_held_q ? held_source_base_q : bind_source_base;\n"
     "    wire [31:0] candidate_source_end = fill_offer_held_q ? held_source_end_q : bind_source_end;\n"),
    ("    assign tile_bind_epoch = fill_bind_epoch;\n",
     "    assign tile_bind_epoch = fill_offer_held_q ? held_epoch_q : bind_epoch;\n"),
    ("    wire loan_exact = loan_epoch == fill_bind_epoch && loan_source_base == SOURCE_BASE\n"
     "                   && loan_source_end == SOURCE_END[31:0] && fill_source_prepared\n",
     "    wire loan_exact = loan_epoch == fill_bind_epoch && loan_source_base == candidate_source_base\n"
     "                   && loan_source_end == candidate_source_end && fill_source_prepared\n"),
    ("    assign loan_release_epoch = loan_release_valid ? epoch_q : '0;\n",
     "    assign loan_release_epoch = loan_release_valid ? source_epoch_q : '0;\n"),
    ("            epoch_q <= '0;\n", "            epoch_q <= '0;\n            source_epoch_q <= '0;\n"),
    ("            held_epoch_q <= '0;\n",
     "            held_epoch_q <= '0;\n            held_source_epoch_q <= '0;\n"
     "            held_source_base_q <= '0;\n            held_source_end_q <= '0;\n"),
    ("                held_epoch_q <= bind_epoch;\n",
     "                held_epoch_q <= bind_epoch;\n                held_source_epoch_q <= bind_source_epoch;\n"
     "                held_source_base_q <= bind_source_base;\n                held_source_end_q <= bind_source_end;\n"),
    ("                    epoch_q <= fill_bind_epoch;\n",
     "                    epoch_q <= tile_bind_epoch;\n                    source_epoch_q <= fill_bind_epoch;\n"),
)

def apply(raw, reverse=False):
    for before, after in reversed(EDITS) if reverse else EDITS:
        a,b=(after.encode(),before.encode()) if reverse else (before.encode(), after.encode())
        if not a or raw.count(a) != 1:
            raise ValueError(f"missing or ambiguous binder anchor: {a!r}")
        raw=raw.replace(a,b,1)
    return raw

WIRING = "    wire p95_bind_valid, p95_bind_ready;\n    wire [31:0] p95_bind_epoch;\n    wire loan_valid, loan_ready, loan_release_valid, loan_release_ready;\n    wire [31:0] loan_epoch, loan_source_base, loan_source_end, loan_release_epoch;\n    wire tile_bind_valid, tile_bind_ready;\n    wire [31:0] tile_bind_epoch;\n    wire loan_adapter_transport_fault, route_bind_valid, route_bind_ready;\n    wire [1:0] route_mask, slot_transport_fault;\n    wire [1:0] slot_bind_valid, slot_bind_ready, slot_loan_valid, slot_loan_ready;\n    wire [1:0] slot_release_valid, slot_release_ready;\n    wire [1:0][31:0] slot_bind_epoch, slot_loan_epoch, slot_loan_base, slot_loan_end, slot_release_epoch;\n\n    for (genvar s = 0; s < 2; ++s) begin : g_resident_binder_route\n        assign slot_bind_valid[s] = route_mask[s] && p95_bind_valid;\n        assign slot_bind_epoch[s] = route_mask[s] ? p95_bind_epoch : '0;\n        assign slot_loan_ready[s] = route_mask[s] && loan_ready;\n        assign slot_release_valid[s] = route_mask[s] && loan_release_valid;\n        assign slot_release_epoch[s] = route_mask[s] ? loan_release_epoch : '0;\n    end\n    assign p95_bind_ready = |(slot_bind_ready & route_mask);\n    assign loan_valid = |(slot_loan_valid & route_mask);\n    assign loan_epoch = slot_loan_epoch[selected_slot];\n    assign loan_source_base = slot_loan_base[selected_slot];\n    assign loan_source_end = slot_loan_end[selected_slot];\n    assign loan_release_ready = |(slot_release_ready & route_mask);\n\n    VX_dxa_v2_guarded_resident_source_select #(\n        .SOURCE_BASE(SOURCE_BASE), .METADATA_BASE(METADATA_BASE)\n    ) u_resident_select (\n        .clk, .reset, .media_open,\n        .bind_valid(fill_bind_valid), .bind_ready(fill_bind_ready), .bind_context_ok(bind_profile_ok),\n        .bind_slot, .bind_source_epoch, .bind_epoch(fill_bind_epoch), .bind_seq,\n        .source_prepared(fill_source_prepared), .source_lease_active(fill_lease_active),\n        .source_lease_epoch(fill_lease_epoch), .source_quarantined(fill_quarantined),\n        .source_release_fire(fill_release_fire),\n        .adapter_active(loan_adapter_active), .adapter_transport_fault(loan_adapter_transport_fault),\n        .tile_lease_active(lease_active), .route_bind_valid, .route_bind_ready, .route_mask,\n        .scope_valid, .scope_live, .selected_slot, .selected_source_epoch, .selected_group_epoch,\n        .selected_seq, .selected_source_base, .selected_source_end, .selected_metadata_base, .selected_metadata_end,\n        .slot_transport_fault, .configuration_ok(selector_configuration_ok),\n        .scope_reserve_fire, .route_joint_fire, .scope_clear_fire, .protocol_fault(selector_protocol_fault)\n    );\n\n"

def derive_top(stock,pair):
    s=pinned(stock,"13944145ca69b17c7fc62b82c188cc0783379372e544ea96ee79e1b991eca3d1")
    p=pinned(pair,"81944bdecaca2aeeaad3c461fa7acc82011a308795c13f6be6907e5f73b6c24d")
    def sl(data,a,b):
        assert data.count(a)==data.count(b)==1,(a,b)
        left,right=data.index(a),data.index(b)
        assert left<right
        return data[left:right]
    edits=[]
    def rep(a,b):
        nonlocal s
        if s.count(a)!=1 or not b: raise ValueError(f"ambiguous old or new anchor: {a[:160]!r}")
        edits.append((a,b));s=s.replace(a,b,1)
    original=s
    rep("module "+old_name+" import", "module "+new_name+" import")
    rep("    parameter logic [31:0] SOURCE_BASE = 32'h0000_3000,\n"
        "    parameter logic [31:0] METADATA_BASE = 32'h0000_3180,",
        "    parameter logic [1:0][31:0] SOURCE_BASE = {32'h0000_3080, 32'h0000_3000},\n"
        "    parameter logic [1:0][31:0] METADATA_BASE = {32'h0000_3200, 32'h0000_3180},")
    rep(sl(s,"    input  wire                    fill_arm_valid,","    input wire [1:0][31:0] bind_seq,"),
        sl(p,"    input  wire [1:0] fill_arm_valid,","    input  wire [1:0] fill_bind_valid,")
        +"    input wire fill_bind_valid,\n    output wire fill_bind_ready,\n    input wire [31:0] fill_bind_epoch,\n"
         "    input wire bind_slot,\n    input wire [31:0] bind_source_epoch,\n")
    rep(sl(s,"    output wire                    fill_source_write_paid,","    // One trusted span;"),
        sl(p,"    output wire [1:0] fill_source_write_paid,","    // One trusted span;")
        +"    output wire selector_configuration_ok, selector_protocol_fault,\n"
         "    output wire scope_valid, scope_live, selected_slot,\n"
         "    output wire [31:0] selected_source_epoch, selected_group_epoch,\n"
         "    output wire [1:0][31:0] selected_seq,\n"
         "    output wire [31:0] selected_source_base, selected_source_end, selected_metadata_base, selected_metadata_end,\n"
         "    output wire scope_reserve_fire, route_joint_fire, scope_clear_fire,\n\n")
    rep(sl(s,"    localparam integer WRITE_CLIENT =", "    wire bulk_req_valid"),
        sl(p,"    localparam integer WRITE_CLIENT =", "    wire bulk_req_valid"))
    w=sl(p,"    // Two typed escrows;", "    VX_hbm3e_banked_guarded_rs_span_service #(")
    w=re.sub(r"(?<![\w.])rsp_(valid|ready)\b",r"guard_rsp_\1",w)
    # P104's parallel observation arrays were only for its board. P105's board
    # reads actual accepted endpoint or stage-specific wires directly instead.
    w,count_declarations=re.subn(r"(?m)^    wire (?:\[[^]\n]+\] )?exchange_(?:req|rsp)_[a-z_]+ \[2\]\[3\];\n","",w)
    w,count_assignments=re.subn(r"(?m)^    assign exchange_(?:req|rsp)_[a-z_]+\[[01]\]\[[012]\] = [^\n]+;\n","",w)
    assert (count_declarations,count_assignments)==(14,84)
    a="|| phy_protocol_fault[LO] || phy_protocol_fault[HI] || refresh_overdue[LO] || refresh_overdue[HI];"
    assert w.count(a)==1
    w=w.replace(a,a[:-1]+"\n            || slot_transport_fault[slot];")
    a=("        .bind_valid(fill_bind_valid), .bind_ready(fill_bind_ready), .bind_epoch(fill_bind_epoch),\n"
       "        .loan_valid, .loan_ready, .loan_epoch, .loan_source_base, .loan_source_end,\n"
       "        .loan_release_valid, .loan_release_ready, .loan_release_epoch,")
    assert w.count(a)==1
    w=w.replace(a,'''        .bind_valid(slot_bind_valid), .bind_ready(slot_bind_ready), .bind_epoch(slot_bind_epoch),
        .loan_valid(slot_loan_valid), .loan_ready(slot_loan_ready), .loan_epoch(slot_loan_epoch),
        .loan_source_base(slot_loan_base), .loan_source_end(slot_loan_end),
        .loan_release_valid(slot_release_valid), .loan_release_ready(slot_release_ready),
        .loan_release_epoch(slot_release_epoch),''')
    rep(sl(s,"    wire p95_bind_valid, p95_bind_ready;","    typedef struct packed {"),WIRING+w)
    rep("    wire [BYTE_BOUND_WIDTH-1:0] frame_end =",'''    // A trusted producer keeps the complete command stable until the joint bind.
    wire [31:0] offered_source_base = SOURCE_BASE[bind_slot];
    wire [32:0] offered_source_end = {1'b0, offered_source_base} + 33'd128;
    wire [BYTE_BOUND_WIDTH-1:0] frame_end =''')
    rep("bind_source_base >= ADDR_WIDTH'(SOURCE_BASE)\n        && frame_end <= BYTE_BOUND_WIDTH'(SOURCE_END)",
        "bind_source_base >= ADDR_WIDTH'(offered_source_base)\n        && frame_end <= BYTE_BOUND_WIDTH'(offered_source_end)")
    rep("        wire in_metadata = key >= METADATA_BEAT && {1'b0, key} < {1'b0, METADATA_BEAT} + 27'd2;",
        "        wire in_metadata = {1'b0, key} >= {1'b0, selected_metadata_base[31:6]}\n"
        "                        && {1'b0, key} < {1'b0, selected_metadata_end[31:6]};")
    rep("        wire in_source = key >= SOURCE_BEAT && {1'b0, key} < {1'b0, SOURCE_BEAT} + 27'd2;\n"
        "        wire bound_scope = d == 0 ? full_meta_write\n"
        "                        : (read_shape && (d == 1 ? in_metadata : in_source));",
        "        wire in_source = {1'b0, key} >= {1'b0, selected_source_base[31:6]}\n"
        "                      && {1'b0, key} < {1'b0, selected_source_end[31:6]};\n"
        "        wire bound_scope = scope_live && (d == 0 ? full_meta_write\n"
        "                        : (read_shape && (d == 1 ? in_metadata : in_source)));")
    rep("    VX_dxa_v2_guarded_host_loan_pair_bind_src128 #(\n"
        "        .JOB_BITS($bits(stock_job_t)), .COUNT_WIDTH(COUNT_WIDTH), .SOURCE_BASE(SOURCE_BASE)",
        "    VX_dxa_v2_guarded_host_loan_pair_bind_resident128 #(\n"
        "        .JOB_BITS($bits(stock_job_t)), .COUNT_WIDTH(COUNT_WIDTH)")
    rep("        .bind_valid(fill_bind_valid), .bind_ready(fill_bind_ready), .bind_context_ok(bind_profile_ok),\n"
        "        .bind_epoch(fill_bind_epoch), .bind_seq, .bind_expected_bytes, .bind_job(submit_job),",
        "        .bind_valid(route_bind_valid), .bind_ready(route_bind_ready), .bind_context_ok(bind_profile_ok),\n"
        "        .bind_epoch(selected_group_epoch), .bind_source_epoch(selected_source_epoch),\n"
        "        .bind_source_base(selected_source_base), .bind_source_end(selected_source_end),\n"
        "        .bind_seq(selected_seq), .bind_expected_bytes, .bind_job(submit_job),")
    rep("        .fill_source_prepared, .fill_lease_active, .fill_lease_epoch, .fill_quarantined, .fill_release_fire,",
        "        .fill_source_prepared(|(fill_source_prepared & route_mask)),\n"
        "        .fill_lease_active(|(fill_lease_active & route_mask)), .fill_lease_epoch(fill_lease_epoch[selected_slot]),\n"
        "        .fill_quarantined(|(fill_quarantined & route_mask)), .fill_release_fire(|(fill_release_fire & route_mask)),")
    rep("        .bind_desc_addr(METADATA_BASE),\n"
        "        .bind_desc_window_base(METADATA_BASE),\n"
        "        .bind_desc_window_end(METADATA_END[31:0]),\n"
        "        .bind_payload_window_base(SOURCE_BASE),\n"
        "        .bind_payload_window_end(SOURCE_END[31:0]),",
        "        .bind_desc_addr(selected_metadata_base),\n"
        "        .bind_desc_window_base(selected_metadata_base),\n"
        "        .bind_desc_window_end(selected_metadata_end),\n"
        "        .bind_payload_window_base(selected_source_base),\n"
        "        .bind_payload_window_end(selected_source_end),")
    assert s.count("endmodule")==1
    rep("endmodule",'''    `ifdef ASSERTIONS
    // Descriptor fields are not duplicated in the selector. An offered
    // public job is immutable until the real selected joint handshake.
    assert property (@(posedge clk) disable iff (reset)
        (scope_reserve_fire || (scope_valid && !scope_live && fill_bind_valid && !fill_bind_ready)) |=>
        fill_bind_valid && $stable({submit_job, fill_bind_epoch, bind_source_epoch, bind_slot}));
    assert property (@(posedge clk) disable iff (reset)
        route_joint_fire |-> fill_bind_ready && tile_bind_valid && tile_bind_ready
                          && loan_valid && loan_ready);
    `endif
endmodule''')
    r=s
    for a,b in reversed(edits):
        assert r.count(b)==1,b[:100]
        r=r.replace(b,a,1)
    assert r==original
    return s.encode(),len(edits)

def derive_binder(path):
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=BINDER_SHA256:
        raise ValueError("P103 binder bytes differ")
    changed=apply(raw)
    if apply(changed,True)!=raw:
        raise ValueError("reverse binder projection mismatch")
    return changed

def main():
    import sys
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--stock",type=Path,required=True,help="exact derived P103 stock/mounted top")
    p.add_argument("--pair",type=Path,required=True,help="exact derived P104 paired source-fill top")
    p.add_argument("--binder",type=Path,required=True,help="exact derived P103 128-byte binder")
    p.add_argument("--emit",choices=("top","loan-bind","manifest"),required=True)
    args=p.parse_args()
    top,edits=derive_top(args.stock,args.pair)
    binder=derive_binder(args.binder)
    manifests={
        "input_sha256":{name:sha256(path.read_bytes()).hexdigest() for name,path in
                        (("p103_stock",args.stock),("p104_pair",args.pair),("p103_binder",args.binder))},
        "output_sha256":{name:sha256(raw).hexdigest() for name,raw in
                         ((new_name+".sv",top),(NEW+".sv",binder))},
        "inverse_verified":True,"top_edit_count":edits,"binder_edit_count":len(EDITS),
    }
    raw={"top":top,"loan-bind":binder,"manifest":
         (json.dumps(manifests,sort_keys=True,separators=(",",":"))+"\n").encode()}[args.emit]
    sys.stdout.buffer.write(raw)

if __name__=="__main__":
    main()
