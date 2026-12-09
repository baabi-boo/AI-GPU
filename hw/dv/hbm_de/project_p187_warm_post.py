#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact P186 mounted profile and P168 writer for one warm POST."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

BOARD_SHA="36861dcd0ce7afc70cc321096910e8b13e86c2ed0fb8268ae80bc0396df40a2b"
WRITER_SHA="a7f581cfb51ca7e4717b001fdf77d2f96484f3ca24d85fa9cf209811739a1ceb"

def original(path,h):
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=h:raise ValueError(f"changed exact input {path.name}")
    return raw.decode()

def one(s,a,b):
    if s.count(a)!=1:raise ValueError(f"ambiguous board scope {a[:68]}")
    replaced=s.replace(a,b,1)
    if replaced.count(b)!=1 or replaced.replace(b,a,1)!=s:raise ValueError("non-reversible splice")
    return replaced

def board(s):
    s=one(s,"    input wire ax_awvalid,\n","""    input wire warm_post_valid,
    output wire warm_post_ready,
    input wire [31:0] warm_post_page_epoch,
    output wire warm_post_rsp_valid,
    input wire warm_post_rsp_ready,
    output wire [31:0] warm_post_rsp_page_epoch,
    output wire [3:0] warm_post_rsp_status,
    output wire [1:0] warm_post_rsp_paid_mask,
    output wire [1:0] warm_post_rsp_lo_bresp,
    output wire [1:0] warm_post_rsp_hi_bresp,
    output wire warm_post_aw_fire,
    output wire [15:0] warm_post_awaddr,
    output wire warm_post_w_fire,
    output wire [31:0] warm_post_wdata,
    output wire [3:0] warm_post_wstrb,
    output wire warm_post_stock_b_visible,
    output wire warm_post_stock_b_paid,
    output wire [1:0] warm_post_stock_bresp,
    output wire warm_post_writer_taken,
    output wire [2:0] warm_post_writer_taken_kind,
    input wire warm_post_allow_lo_b,
    input wire warm_post_allow_hi_b,
    output wire warm_post_route,
    output wire warm_post_host_seen,
    output wire warm_post_host_allowed,
    output wire warm_post_fault,
    output wire warm_post_busy,
    output wire warm_post_parked,
    input wire ax_awvalid,
""")
    old="""    VX_cp_axil_s_if #(.ADDR_W(16)) axil();
    VX_mem_axi_if #(.ADDR_W(64), .DATA_W(512), .ID_W(6)) cmp_axi();
    assign axil.awvalid = ax_awvalid;
    assign axil.awaddr = ax_awaddr;
    assign axil.wvalid = ax_wvalid;
    assign axil.wdata = ax_wdata;
    assign axil.wstrb = ax_wstrb;
    assign axil.bready = ax_bready;
    assign axil.arvalid = ax_arvalid;
    assign axil.araddr = ax_araddr;
    assign axil.rready = ax_rready;
    assign ax_awready = axil.awready;
    assign ax_wready = axil.wready;
    assign ax_bvalid = axil.bvalid;
    assign ax_bresp = axil.bresp;
    assign ax_arready = axil.arready;
    assign ax_rvalid = axil.rvalid;
    assign ax_rdata = axil.rdata;
    assign ax_rresp = axil.rresp;"""
    top="""    VX_cp_axil_s_if #(.ADDR_W(16)) axil();
    VX_cp_axil_s_if #(.ADDR_W(16)) cold_axil();
    VX_cp_axil_s_if #(.ADDR_W(16)) warm_axil();
    VX_mem_axi_if #(.ADDR_W(64), .DATA_W(512), .ID_W(6)) cmp_axi();
"""+old.split("\n",2)[2].replace("axil.","cold_axil.")
    s=one(s,old,top+"""
    logic warm_generation_q;
    logic [31:0] warm_epoch_q;
    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            warm_generation_q <= 1'b0;
            warm_epoch_q <= '0;
        end else if ((reset === 1'b0) &&
                     (rotate_rsp_valid === 1'b1) && (rotate_rsp_ready === 1'b1) &&
                     (rotate_rsp_status === 4'd0)) begin
            warm_generation_q <= 1'b1;
            warm_epoch_q <= rotate_rsp_to_epoch;
        end
    end
    wire live_warm_page = warm_generation_q && page_active && (page_epoch === warm_epoch_q);
    wire scoped_idle = live_warm_page && warm_post_route;
    wire tick_scope = warm_generation_q
        ? (((staged_tail === 64'd128) && (stage_ticket === 64'd192)) ||
           ((staged_tail === 64'd192) && (stage_ticket === 64'd256)))
        : (((staged_tail === 64'd0) && (stage_ticket === 64'd64)) ||
           ((staged_tail === 64'd64) && (stage_ticket === 64'd128)));
    wire scoped_publish_ready;
    assign publish_ready = scoped_publish_ready && tick_scope;

    wire handoff_fault, writer_fault, owner_fault, writer_idle;
    wire write_req_valid_p187, write_req_ready_p187;
    wire [2:0] write_req_kind_p187;
    wire write_result_valid_p187, write_result_ready_p187, write_result_take_p187;
    wire [2:0] write_result_kind_p187;
    wire [1:0] write_result_bresp_p187;
    wire result_allow_p187 = write_result_kind_p187==3'd6 ? warm_post_allow_lo_b
                                                        : warm_post_allow_hi_b;
    wire raw_host_valid, raw_host_ready;
    wire original_host_scope = !warm_generation_q || ((host_ticket === 64'd192) ||
                                                     (host_ticket === 64'd256));
    wire host_release_scope = !warm_generation_q || warm_post_host_allowed;
    assign rsp_valid = raw_host_valid && original_host_scope && host_release_scope;
    assign raw_host_ready = rsp_ready && original_host_scope && host_release_scope;
    assign warm_post_host_seen = warm_generation_q && raw_host_valid && original_host_scope;
    assign warm_post_fault = handoff_fault || writer_fault || owner_fault;
    assign warm_post_aw_fire = warm_axil.awvalid && warm_axil.awready;
    assign warm_post_awaddr = warm_axil.awaddr;
    assign warm_post_w_fire = warm_axil.wvalid && warm_axil.wready;
    assign warm_post_wdata = warm_axil.wdata;
    assign warm_post_wstrb = warm_axil.wstrb;
    assign warm_post_stock_b_visible = warm_axil.bvalid;
    assign warm_post_stock_b_paid = warm_axil.bvalid && warm_axil.bready;
    assign warm_post_stock_bresp = warm_axil.bresp;

    VX_dxa_v2_b2_warm_axil_handoff handoff (
        .clk, .reset, .warm_route(warm_post_route), .protocol_fault(handoff_fault),
        .cold(cold_axil), .warm(warm_axil), .queue(axil)
    );
    VX_dxa_v2_b2_transport_axil_writer warm_writer (
        .clk, .reset,
        .req_valid(write_req_valid_p187), .req_ready(write_req_ready_p187),
        .req_kind(write_req_kind_p187),
        .taken(warm_post_writer_taken), .taken_kind(warm_post_writer_taken_kind),
        .result_valid(write_result_valid_p187), .result_ready(write_result_take_p187),
        .result_kind(write_result_kind_p187), .result_bresp(write_result_bresp_p187),
        .idle(writer_idle), .protocol_fault(writer_fault), .axil(warm_axil)
    );
    assign write_result_take_p187 = write_result_ready_p187 && result_allow_p187;
    VX_dxa_v2_b2_warm_post_owner warm_post (
        .clk, .reset,
        .independent_fault(handoff_fault || writer_fault || metadata_protocol_fault),
        .page_active(scoped_idle), .page_epoch,
        .staged_tail, .qualified_tail, .retired_tail, .slot_live,
        .post_valid(warm_post_valid), .post_ready(warm_post_ready),
        .post_page_epoch(warm_post_page_epoch),
        .writer_req_valid(write_req_valid_p187), .writer_req_ready(write_req_ready_p187),
        .writer_req_kind(write_req_kind_p187),
        .writer_taken(warm_post_writer_taken), .writer_taken_kind(warm_post_writer_taken_kind),
        .writer_result_valid(write_result_valid_p187 && result_allow_p187),
        .writer_result_ready(write_result_ready_p187),
        .writer_result_kind(write_result_kind_p187), .writer_result_bresp(write_result_bresp_p187),
        .post_rsp_valid(warm_post_rsp_valid), .post_rsp_ready(warm_post_rsp_ready),
        .post_rsp_page_epoch(warm_post_rsp_page_epoch), .post_rsp_status(warm_post_rsp_status),
        .post_rsp_paid_mask(warm_post_rsp_paid_mask),
        .post_rsp_lo_bresp(warm_post_rsp_lo_bresp), .post_rsp_hi_bresp(warm_post_rsp_hi_bresp),
        .warm_host_allow(warm_post_host_allowed), .busy(warm_post_busy), .parked(warm_post_parked),
        .protocol_fault(owner_fault)
    );
    UNUSED_VAR_MARKER ({writer_idle});
""".replace("UNUSED_VAR_MARKER",chr(96)+"UNUSED_VAR"))
    s=one(s,".ingest_valid(publish_valid), .ingest_ready(publish_ready)",
            ".ingest_valid(publish_valid && tick_scope), .ingest_ready(scoped_publish_ready)")
    s=one(s,".host_valid(rsp_valid), .host_ready(rsp_ready)",
            ".host_valid(raw_host_valid), .host_ready(raw_host_ready)")
    return s

def writer(s):
    old="            3'd5: return {1'b1, 16'h0124, 32'd0};          // Tail HI atomically commits\n"
    return one(s,old,old+"            3'd6: return {1'b1, 16'h0120, 32'd256};        // Fixed warm-page tail LO\n")

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    for n in ("p186-board","p168-writer","out"):p.add_argument("--"+n,type=Path,required=True)
    a=p.parse_args()
    outputs=((a.p186_board,BOARD_SHA,board),(a.p168_writer,WRITER_SHA,writer))
    a.out.mkdir()
    rows={}
    for source,digest,project in outputs:
        f=a.out/source.name
        payload=project(original(source,digest)).encode()
        with f.open("xb") as stream:stream.write(payload)
        rows[f.name]={"source":digest,"projected":sha256(payload).hexdigest()}
    print(json.dumps(rows,sort_keys=True))

if __name__=="__main__":
    main()
