#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount the scoped POST without duplicating the AXI-Lite master."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="0f22123873a30cd8929f1e6f0ed02e1fcd66ac1f47de1a70a9b04bd4ab7477c3"

def project(s):
    def edit(a,b):
        nonlocal s
        if s.count(a)!=1:raise ValueError(f"unbound shared POST board role {a!r}")
        z=s.replace(a,b,1)
        if z.count(b)!=1 or z.replace(b,a,1)!=s:raise ValueError("non-reversible board projection")
        s=z
    edit("    input wire fixture_hide_ledger_retire,\n",
         """    input wire fourth_post_valid, fourth_post_rsp_ready,
    input wire fourth_post_allow_lo_b, fourth_post_allow_hi_b,
    input wire [31:0] fourth_post_page_epoch,
    input wire [63:0] fourth_post_expected_end,
    output wire fourth_post_ready, fourth_post_rsp_valid, fourth_post_host_allowed, fourth_route,
    output wire [31:0] fourth_post_rsp_page_epoch,
    output wire [63:0] fourth_post_rsp_base, fourth_post_rsp_last, fourth_actual_stock_tail,
    output wire [3:0] fourth_post_rsp_status,
    output wire [1:0] fourth_post_rsp_paid_mask, fourth_post_rsp_lo_bresp, fourth_post_rsp_hi_bresp,
    output wire fourth_post_aw_fire, fourth_post_w_fire, fourth_post_stock_b_visible,
    output wire fourth_post_stock_b_paid, fourth_writer_taken, fourth_writer_taken_hi,
    output wire [15:0] fourth_post_awaddr,
    output wire [31:0] fourth_post_wdata,
    output wire [3:0] fourth_post_wstrb,
    output wire [1:0] fourth_post_stock_bresp,
    output wire fourth_post_fault, fourth_original_raw_seen, fourth_original_retire_fire,
    output wire [63:0] fourth_original_retire_ticket,
    output wire [31:0] fourth_original_retire_epoch,
    input wire fixture_hide_ledger_retire,
""")
    edit("""    wire host_release_scope = !warm_generation_q || (warm_original_scope && warm_post_host_allowed)
                                                || (third_original_scope && third_host_allow);""",
         """    // Scope is the saved actual pair, bound to the original checked jobs.
    wire fourth_origin_a = (host_ticket === fourth_granted_first) &&
        (host_epoch === stock_generation_ledger.job_q[0].epoch) &&
        (rsp_tag === stock_generation_ledger.job_q[0].tag);
    wire fourth_origin_b = (host_ticket === fourth_granted_last) &&
        (host_epoch === stock_generation_ledger.job_q[1].epoch) &&
        (rsp_tag === stock_generation_ledger.job_q[1].tag);
    wire fourth_original_allow = fourth_route && fourth_post_host_allowed &&
        (fourth_granted_epoch === alloc_current_epoch) && (fourth_origin_a || fourth_origin_b);
    wire host_release_scope = !warm_generation_q || (warm_original_scope && warm_post_host_allowed)
        || (third_original_scope && third_host_allow) || fourth_original_allow;""")
    for name,tail in (("aw_fire","warm_axil.awvalid && warm_axil.awready"),
                      ("w_fire","warm_axil.wvalid && warm_axil.wready"),
                      ("stock_b_visible","warm_axil.bvalid"),
                      ("stock_b_paid","warm_axil.bvalid && warm_axil.bready")):
        edit(f"    assign third_post_{name} = third_route && {tail};",
             f"    assign third_post_{name} = third_route && !fourth_route && {tail};\n"
             f"    assign fourth_post_{name} = fourth_route && {tail};")
    edit("    assign third_post_stock_bresp = warm_axil.bresp;\n",
         """    assign third_post_stock_bresp = warm_axil.bresp;
    assign fourth_post_awaddr = warm_axil.awaddr;
    assign fourth_post_wdata = warm_axil.wdata;
    assign fourth_post_wstrb = warm_axil.wstrb;
    assign fourth_post_stock_bresp = warm_axil.bresp;
    assign fourth_actual_stock_tail = u_banked.host.queue.q_state[0].tail;
    assign fourth_original_raw_seen = fourth_route && raw_host_valid &&
        ((host_ticket === alloc_current_first) || (host_ticket === alloc_current_last));
    assign fourth_original_retire_fire = fourth_route && u_banked.host.queue.retire_valid &&
        u_banked.host.queue.retire_ready;
    assign fourth_original_retire_ticket = fourth_original_retire_fire ? u_banked.host.queue.retire_ticket : '0;
    assign fourth_original_retire_epoch = fourth_original_retire_fire ? u_banked.host.queue.retire_epoch : '0;
""")
    edit("    wire [1:0] master_result_bresp;\n",
         """    wire [1:0] master_result_bresp;
    wire master_taken_pair, master_taken_hi, master_result_pair, master_result_hi;
    wire [31:0] master_taken_epoch, master_result_epoch;
    wire [63:0] master_taken_end, master_result_end;
    wire fourth_req_valid, fourth_req_hi, fourth_result_ready, fourth_busy, fourth_park;
    wire [31:0] fourth_req_epoch, fourth_granted_epoch;
    wire [63:0] fourth_req_base, fourth_req_first, fourth_req_last, fourth_granted_first, fourth_granted_last;
    logic fourth_route_q, fourth_checked_q;
    wire fourth_owned_scope = (alloc_generation_count === 8'd4) && alloc_current_valid &&
        (page_epoch === alloc_current_epoch) && allocation_identity;
    wire old_third_paid = ledger_sealed && alloc_previous_valid &&
        (ledger_sealed_epoch === alloc_previous_epoch) &&
        (ledger_sealed_end_ticket === alloc_current_base) && (retired_tail === alloc_current_base);
    wire safe_writer_transition = fourth_owned_scope && old_third_paid && warm_post_route &&
        writer_idle && !third_busy && !warm_post_busy && !third_req_valid && !write_req_valid_p187 &&
        !master_taken && !master_result_valid && !warm_axil.awvalid && !warm_axil.wvalid && !warm_axil.bvalid &&
        !raw_host_valid && !dispatch_owed && !ledger_protocol_fault && !ledger_terminal_failed;
    wire actual_pair_checked = fourth_owned_scope && (ledger_ingress_seen === 2'b11) &&
        (ledger_stage_seen === 2'b11) && (ledger_ingest_paid === 2'b11) &&
        (stock_generation_ledger.ingest_good_q === 2'b11) && (ledger_metadata_paid === 4'b1010)
        && !ingress_report_valid && !src_axi_arvalid && !src_axi_rvalid && !u_banked.host.stage_in_valid;
    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            fourth_route_q <= 1'b0;
            fourth_checked_q <= 1'b0;
        end else if (reset === 1'b0) begin
            if (safe_writer_transition) fourth_route_q <= 1'b1;
            fourth_checked_q <= actual_pair_checked;
        end
    end
    assign fourth_route = fourth_route_q;
    wire fourth_result_offer = master_result_hi ? fourth_post_allow_hi_b : fourth_post_allow_lo_b;
    assign fourth_writer_taken = fourth_route && master_taken && master_taken_pair;
    assign fourth_writer_taken_hi = fourth_writer_taken && master_taken_hi;
""")
    for name in ("third_req_ready","third_post_writer_taken","third_result_valid"):
        edit(f"    assign {name} = third_route &&",f"    assign {name} = third_route && !fourth_route &&")
    edit("""        .req_valid(third_route ? third_req_valid : write_req_valid_p187), .req_ready(master_req_ready),
        .req_kind(third_route ? third_req_kind : write_req_kind_p187),""",
         """        .req_valid(fourth_route ? fourth_req_valid : third_route ? third_req_valid : write_req_valid_p187),
        .req_ready(master_req_ready),
        .req_kind(third_route ? third_req_kind : write_req_kind_p187),
        .req_pair(fourth_route),.req_half_hi(fourth_req_hi),.req_scope_epoch(fourth_req_epoch),
        .req_scope_base(fourth_req_base),.req_scope_first(fourth_req_first),.req_scope_last(fourth_req_last),""")
    edit("        .taken(master_taken), .taken_kind(master_taken_kind),",
         """        .taken(master_taken), .taken_kind(master_taken_kind),
        .taken_pair(master_taken_pair),.taken_half_hi(master_taken_hi),
        .taken_scope_epoch(master_taken_epoch),.taken_scope_last(master_taken_end),""")
    edit("""        .result_ready(third_route ? (third_result_ready && third_result_offer) : write_result_take_p187),
        .result_kind(master_result_kind), .result_bresp(master_result_bresp),""",
         """        .result_ready(fourth_route ? (fourth_result_ready && fourth_result_offer)
                     : third_route ? (third_result_ready && third_result_offer) : write_result_take_p187),
        .result_kind(master_result_kind), .result_bresp(master_result_bresp),
        .result_pair(master_result_pair),.result_half_hi(master_result_hi),
        .result_scope_epoch(master_result_epoch),.result_scope_last(master_result_end),""")
    edit("    assign write_result_take_p187 = write_result_ready_p187 && result_allow_p187;\n",
         """    assign write_result_take_p187 = write_result_ready_p187 && result_allow_p187;
    VX_dxa_v2_b2_scoped_post_owner fourth_post (
        .clk,.reset,
        .independent_fault(handoff_fault || writer_fault || metadata_protocol_fault ||
                           ledger_protocol_fault || ledger_transport_fault || ledger_terminal_failed),
        .page_active,.page_epoch,.scope_checked(fourth_checked_q),
        .scope_live(fourth_route && alloc_current_live && fourth_owned_scope),
        .lower_route_quiet(writer_idle && old_third_paid && !raw_host_valid && !dispatch_owed &&
            !master_result_valid && !master_taken && (fourth_actual_stock_tail === alloc_current_base)),
        .scope_base(alloc_current_base),.scope_first(alloc_current_first),.scope_last(alloc_current_last),
        .staged_tail,.qualified_tail,.retired_tail,.slot_live,
        .post_valid(fourth_post_valid),.post_ready(fourth_post_ready),
        .post_page_epoch(fourth_post_page_epoch),.post_expected_end(fourth_post_expected_end),
        .writer_req_valid(fourth_req_valid),.writer_req_ready(fourth_route && master_req_ready),
        .writer_req_half_hi(fourth_req_hi),.writer_req_epoch(fourth_req_epoch),
        .writer_req_base(fourth_req_base),.writer_req_first(fourth_req_first),.writer_req_last(fourth_req_last),
        .writer_taken(fourth_writer_taken),.writer_taken_pair(master_taken_pair),
        .writer_taken_half_hi(master_taken_hi),.writer_taken_epoch(master_taken_epoch),.writer_taken_last(master_taken_end),
        .writer_result_valid(fourth_route && master_result_valid && fourth_result_offer),
        .writer_result_ready(fourth_result_ready),.writer_result_pair(master_result_pair),
        .writer_result_half_hi(master_result_hi),.writer_result_epoch(master_result_epoch),
        .writer_result_last(master_result_end),.writer_result_bresp(master_result_bresp),
        .post_rsp_valid(fourth_post_rsp_valid),.post_rsp_ready(fourth_post_rsp_ready),
        .post_rsp_page_epoch(fourth_post_rsp_page_epoch),.post_rsp_base(fourth_post_rsp_base),.post_rsp_last(fourth_post_rsp_last),
        .post_rsp_status(fourth_post_rsp_status),.post_rsp_paid_mask(fourth_post_rsp_paid_mask),
        .post_rsp_lo_bresp(fourth_post_rsp_lo_bresp),.post_rsp_hi_bresp(fourth_post_rsp_hi_bresp),
        .warm_host_allow(fourth_post_host_allowed),.granted_epoch(fourth_granted_epoch),
        .granted_first(fourth_granted_first),.granted_last(fourth_granted_last),
        .busy(fourth_busy),.parked(fourth_park),.protocol_fault(fourth_post_fault)
    );
    `UNUSED_VAR (fourth_park)
""")
    edit("        && !warm_post_busy && !third_busy && writer_idle;",
         "        && !warm_post_busy && !third_busy && !fourth_busy && !fourth_post_stock_b_visible && writer_idle;")
    return s

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("source","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args();raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=PIN:raise ValueError("changed exact P194 modeled board")
    with a.out.open("x") as f:f.write(project(raw.decode()))

if __name__=="__main__":
    main()
