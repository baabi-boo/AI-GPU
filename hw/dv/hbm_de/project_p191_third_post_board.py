#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the real third episode to the one existing split master and queue."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN = "6380d2c1f087454e501bba05764fe952c6722efcb964e39d16e06cf4d0ae7782"

def one(s, a, b):
    if s.count(a) != 1:
        raise ValueError(f"unbound third POST role {a!r}")
    z = s.replace(a,b,1)
    if z.count(b) != 1 or z.replace(b,a,1) != s:
        raise ValueError("non-reversible third POST splice")
    return z

def project(s):
    s = one(s, "    input wire warm_post_valid,\n", """    // Third episode is independently authorized but has the same writer.
    input wire third_post_valid,
    output wire third_post_ready,
    input wire [31:0] third_post_page_epoch,
    output wire third_post_rsp_valid,
    input wire third_post_rsp_ready,
    output wire [31:0] third_post_rsp_page_epoch,
    output wire [3:0] third_post_rsp_status,
    output wire [1:0] third_post_rsp_paid_mask,
    output wire [1:0] third_post_rsp_lo_bresp, third_post_rsp_hi_bresp,
    input wire third_post_allow_lo_b, third_post_allow_hi_b,
    output wire third_route, third_host_allow, third_host_seen, third_episode_fault,
    output wire third_post_aw_fire, third_post_w_fire,
    output wire [15:0] third_post_awaddr,
    output wire [31:0] third_post_wdata,
    output wire [3:0] third_post_wstrb,
    output wire third_post_stock_b_visible, third_post_stock_b_paid,
    output wire [1:0] third_post_stock_bresp,
    output wire third_post_writer_taken,
    output wire [2:0] third_post_writer_taken_kind,
    input wire warm_post_valid,
""")
    s = one(s, """    wire original_host_scope = !warm_generation_q || ((host_ticket === 64'd192) ||
                                                     (host_ticket === 64'd256));
    wire host_release_scope = !warm_generation_q || warm_post_host_allowed;
    assign rsp_valid = raw_host_valid && original_host_scope && host_release_scope;
    assign raw_host_ready = rsp_ready && original_host_scope && host_release_scope;
    assign warm_post_host_seen = warm_generation_q && raw_host_valid && original_host_scope;
""", """    wire warm_original_scope = warm_generation_q &&
        ((host_ticket === 64'd192) || (host_ticket === 64'd256));
    wire third_original_scope = third_route &&
        ((host_ticket === 64'd320) || (host_ticket === 64'd384));
    wire host_release_scope = !warm_generation_q || (warm_original_scope && warm_post_host_allowed)
                                                || (third_original_scope && third_host_allow);
    assign rsp_valid = raw_host_valid && host_release_scope;
    assign raw_host_ready = rsp_ready && host_release_scope;
    assign warm_post_host_seen = raw_host_valid && warm_original_scope;
    assign third_host_seen = raw_host_valid && third_original_scope;
""")
    for signal,expr in (
          ("aw_fire","warm_axil.awvalid && warm_axil.awready"),
          ("w_fire","warm_axil.wvalid && warm_axil.wready"),
          ("stock_b_visible","warm_axil.bvalid"),
          ("stock_b_paid","warm_axil.bvalid && warm_axil.bready")):
        s = one(s,f"    assign warm_post_{signal} = {expr};",
                  f"    assign warm_post_{signal} = !third_route && {expr};\n"
                  f"    assign third_post_{signal} = third_route && {expr};")
    for signal,expr in (("awaddr","warm_axil.awaddr"),("wdata","warm_axil.wdata"),
                        ("wstrb","warm_axil.wstrb"),("stock_bresp","warm_axil.bresp")):
        a=f"    assign warm_post_{signal} = {expr};"
        s=one(s,a,a+f"\n    assign third_post_{signal} = {expr};")
    s=one(s,"""    VX_dxa_v2_b2_transport_axil_writer warm_writer (
        .clk, .reset,
        .req_valid(write_req_valid_p187), .req_ready(write_req_ready_p187),
        .req_kind(write_req_kind_p187),
        .taken(warm_post_writer_taken), .taken_kind(warm_post_writer_taken_kind),
        .result_valid(write_result_valid_p187), .result_ready(write_result_take_p187),
        .result_kind(write_result_kind_p187), .result_bresp(write_result_bresp_p187),
        .idle(writer_idle), .protocol_fault(writer_fault), .axil(warm_axil)
    );
""", """    wire third_req_valid, third_req_ready, third_result_valid, third_result_ready;
    wire [2:0] third_req_kind;
    wire master_req_ready, master_taken, master_result_valid;
    wire [2:0] master_taken_kind, master_result_kind;
    wire [1:0] master_result_bresp;
    wire third_result_offer = master_result_kind == 3'd7 ? third_post_allow_lo_b : third_post_allow_hi_b;
    assign write_req_ready_p187 = !third_route && master_req_ready;
    assign third_req_ready = third_route && master_req_ready;
    assign warm_post_writer_taken = !third_route && master_taken;
    assign third_post_writer_taken = third_route && master_taken;
    assign warm_post_writer_taken_kind = master_taken_kind;
    assign third_post_writer_taken_kind = master_taken_kind;
    assign write_result_valid_p187 = !third_route && master_result_valid;
    assign write_result_kind_p187 = master_result_kind;
    assign write_result_bresp_p187 = master_result_bresp;
    assign third_result_valid = third_route && master_result_valid && third_result_offer;
    VX_dxa_v2_b2_transport_axil_writer warm_writer (
        .clk, .reset,
        .req_valid(third_route ? third_req_valid : write_req_valid_p187), .req_ready(master_req_ready),
        .req_kind(third_route ? third_req_kind : write_req_kind_p187),
        .taken(master_taken), .taken_kind(master_taken_kind),
        .result_valid(master_result_valid),
        .result_ready(third_route ? (third_result_ready && third_result_offer) : write_result_take_p187),
        .result_kind(master_result_kind), .result_bresp(master_result_bresp),
        .idle(writer_idle), .protocol_fault(writer_fault), .axil(warm_axil)
    );
""")
    s=one(s,"    "+chr(96)+"UNUSED_VAR ({writer_idle});\n", """    wire third_post_admit, third_page_live, third_owner_host_allow;
    wire third_ready_inner, third_busy, third_parked, third_owner_fault;
    wire third_alloc_fault;
    wire [31:0] third_epoch;
    wire independent_third_fault = handoff_fault || writer_fault || metadata_protocol_fault ||
        repeat_protocol_fault || repeat_transport_fault ||
        ledger_protocol_fault || ledger_transport_fault || ledger_terminal_failed;
    assign third_post_ready = third_post_admit && third_ready_inner;
    assign third_episode_fault = third_alloc_fault || third_owner_fault;
    VX_dxa_v2_b2_warm_post_owner #(.OLD_TAIL(64'd256),.WARM_TAIL(64'd384),.POST_LO(3'd7))
    third_post (
        .clk,.reset,.independent_fault(independent_third_fault),.page_active(third_page_live),.page_epoch,
        .staged_tail,.qualified_tail,.retired_tail,.slot_live,
        .post_valid(third_post_valid && third_post_admit),.post_ready(third_ready_inner),
        .post_page_epoch(third_post_page_epoch),.writer_req_valid(third_req_valid),
        .writer_req_ready(third_req_ready),.writer_req_kind(third_req_kind),
        .writer_taken(third_post_writer_taken),.writer_taken_kind(third_post_writer_taken_kind),
        .writer_result_valid(third_result_valid),.writer_result_ready(third_result_ready),
        .writer_result_kind(master_result_kind),.writer_result_bresp(master_result_bresp),
        .post_rsp_valid(third_post_rsp_valid),.post_rsp_ready(third_post_rsp_ready),
        .post_rsp_page_epoch(third_post_rsp_page_epoch),.post_rsp_status(third_post_rsp_status),
        .post_rsp_paid_mask(third_post_rsp_paid_mask),.post_rsp_lo_bresp(third_post_rsp_lo_bresp),
        .post_rsp_hi_bresp(third_post_rsp_hi_bresp),
        .warm_host_allow(third_owner_host_allow),.busy(third_busy),.parked(third_parked),
        .protocol_fault(third_owner_fault)
    );
    VX_dxa_v2_b2_third_post_episode episode (
        .clk,.reset,.independent_fault(independent_third_fault),
        .first_post_host_allow(warm_post_host_allowed),.first_post_busy(warm_post_busy),
        .warm_writer_idle(writer_idle),.warm_writer_req_valid(write_req_valid_p187),
        .warm_writer_taken(warm_post_writer_taken),.warm_writer_result_valid(write_result_valid_p187),
        .third_activate_fire(repeat_owned && u_banked.rotate_activate_fire),
        .third_activate_from_epoch(rotate_rsp_from_epoch),.third_activate_to_epoch(rotate_rsp_to_epoch),
        .page_active,.page_epoch,.read_window_open(metadata_read_window_open),.repeat_released,
        .ledger_booked,.ledger_booked_epoch,.ledger_booked_base,.ledger_first_ticket,.ledger_last_ticket,
        .ledger_drained_now(ledger_drained),.ledger_sealed_valid(ledger_sealed),.ledger_sealed_epoch,
        .ledger_sealed_end_ticket,.ledger_ingress_seen,.ledger_stage_seen,.ledger_ingest_paid,
        .ledger_host_paid,.ledger_retire_seen,.ledger_metadata_paid,
        .staged_tail,.qualified_tail,.retired_tail,.slot_live,.dispatch_owed,.raw_host_valid,
        .third_post_page_epoch,.third_post_fire(third_post_valid && third_post_ready),
        .third_post_rsp_valid,.third_post_rsp_ready,.third_post_rsp_page_epoch,
        .third_post_rsp_status,.third_post_rsp_paid_mask,.third_post_rsp_lo_bresp,.third_post_rsp_hi_bresp,
        .third_owner_host_allow,.third_route,.third_page_live,.third_post_admit,.third_host_allow,.third_epoch,
        .protocol_fault(third_alloc_fault)
    );
    UNUSED_MACRO ({third_busy,third_parked,third_epoch});
""".replace("UNUSED_MACRO",chr(96)+"UNUSED_VAR"))
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):
        p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError("changed exact previous stock board")
    text=project(raw.decode())
    with a.out.open("x") as f:
        f.write(text)

if __name__=="__main__":
    main()
