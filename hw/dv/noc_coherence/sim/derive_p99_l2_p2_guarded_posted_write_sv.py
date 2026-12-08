#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Connect the original frozen WB FIFO, exact posted owner and verified P97 board."""
import argparse
from hashlib import sha256
from pathlib import Path

BASE="tb_hbm3e_banked_guarded_rs_p2_backing_top.sv"
BASE_SHA="ef80d5a0023ddee710e50f949ce08062f9d5b0dd59142105cad8180e56dc777e"
NEW="tb_l2_p2_guarded_posted_write_owner_top.sv"

FLAT="""    input  wire                             use_direct,
    input  wire                             wb_enq_valid,
    output wire                             wb_enq_ready,
    input  wire [7:0]                       wb_enq_id,
    input  wire [47:0]                      wb_enq_addr,
    input  wire [511:0]                     wb_enq_data,
    input  wire [2:0]                       wb_enq_partition,
    input  wire                             wb_enq_poison,
    input  wire                             wb_snoop_valid,
    input  wire [47:0]                      wb_snoop_addr,
    output wire                             wb_snoop_hit, wb_snoop_poison,
    output wire [511:0]                     wb_snoop_data,
    output wire                             wb_full, wb_empty,
    output wire [1:0]                       wb_occ_count,
    output wire [31:0]                      wb_count_out,
    output wire                             wb_req_valid, wb_req_ready, wb_req_write, wb_req_poison,
    output wire [7:0]                       wb_req_id,
    output wire [47:0]                      wb_req_addr,
    output wire [511:0]                     wb_req_data,
    output wire [63:0]                      wb_req_strobe,
    output wire [2:0]                       wb_req_partition,

    input  wire                             direct_req_valid,
    output wire                             direct_req_ready,
    input  wire                             direct_req_write, direct_req_poison,
    input  wire [7:0]                       direct_req_id,
    input  wire [47:0]                      direct_req_addr,
    input  wire [511:0]                     direct_req_data,
    input  wire [63:0]                      direct_req_strobe,
    input  wire [2:0]                       direct_req_partition,

    output wire                             audit_valid,
    input  wire                             audit_ready,
    output wire [7:0]                       audit_txn_id,
    output wire [47:0]                      audit_addr,
    output wire [2:0]                       audit_partition,
    output wire [63:0]                      audit_strobe,
    output wire [2:0]                       audit_status,
    output wire                             owner_busy, parked, protocol_fault, profile_ok,

    output wire                             posted_take,
    output wire                             posted_mem_req_valid, posted_mem_req_ready,
    output wire                             posted_mem_req_write, posted_mem_req_poison,
    output wire [7:0]                       posted_mem_req_id,
    output wire [47:0]                      posted_mem_req_addr,
    output wire [511:0]                     posted_mem_req_data,
    output wire [63:0]                      posted_mem_req_strobe,
    output wire [2:0]                       posted_mem_req_partition,
    output wire                             posted_mem_rsp_valid, posted_mem_rsp_ready,
    output wire                             posted_mem_rsp_error, posted_mem_rsp_poison,
    output wire [7:0]                       posted_mem_rsp_id,
    output wire [47:0]                      posted_mem_rsp_addr,
    output wire [511:0]                     posted_mem_rsp_data,

    input  wire                             peer_req_valid,
    output wire                             peer_req_ready,
    input  wire                             peer_req_write, peer_req_poison,
    input  wire [7:0]                       peer_req_id,
    input  wire [47:0]                      peer_req_addr,
    input  wire [511:0]                     peer_req_data,
    input  wire [63:0]                      peer_req_strobe,
    input  wire [2:0]                       peer_req_partition,
    output wire                             peer_rsp_valid,
    input  wire                             peer_rsp_ready,
    output wire                             peer_rsp_error, peer_rsp_poison,
    output wire [7:0]                       peer_rsp_id,
    output wire [47:0]                      peer_rsp_addr,
    output wire [511:0]                     peer_rsp_data,

    output wire                             windows_ok,
    output wire [1:0]                       slice_protocol_fault, slice_parked,

"""

BODY="""    import VX_p2_coh_bridge_pkg::*;
    p2_backing_mem_req_t wb_record, direct_record, posted_record;
    p2_backing_mem_req_t [1:0] typed_req;
    p2_backing_mem_rsp_t [1:0] typed_rsp;
    wire [1:0] typed_req_ready, typed_rsp_ready;
    wire post_ingress_ready, fifo_enq_ready;

    // This fixed-mode test seam selects a producer, not a lower receipt.
    // Both producer and observer interfaces remain actual ready/valid.
    assign wb_enq_ready = !use_direct && fifo_enq_ready;
    assign wb_req_ready = !use_direct && post_ingress_ready;
    assign direct_req_ready = use_direct && post_ingress_ready;
    assign posted_record = use_direct ? direct_record : wb_record;
    assign posted_take = posted_record.valid && post_ingress_ready;
    assign direct_record = '{
        valid: direct_req_valid, is_write: direct_req_write,
        txn_id: direct_req_id, addr: direct_req_addr, wdata: direct_req_data,
        wstrb: direct_req_strobe, mig_part_id: direct_req_partition, poison: direct_req_poison
    };
    VX_l2_wb_buffer #(.WB_DEPTH(2)) u_wb (
        .clk, .reset, .enq_valid(wb_enq_valid && !use_direct), .enq_ready(fifo_enq_ready),
        .enq_txn_id(wb_enq_id), .enq_addr(wb_enq_addr), .enq_data(wb_enq_data),
        .enq_mig_part_id(wb_enq_partition), .enq_poison(wb_enq_poison),
        .snoop_valid(wb_snoop_valid), .snoop_addr(wb_snoop_addr),
        .snoop_hit(wb_snoop_hit), .snoop_data(wb_snoop_data), .snoop_poison(wb_snoop_poison),
        .wb_mem_req(wb_record), .wb_mem_req_ready(wb_req_ready),
        .wb_full, .wb_empty, .wb_occ_count, .wb_count_out
    );
    assign wb_req_valid = wb_record.valid;
    assign wb_req_write = wb_record.is_write;
    assign wb_req_poison = wb_record.poison;
    assign wb_req_id = wb_record.txn_id;
    assign wb_req_addr = wb_record.addr;
    assign wb_req_data = wb_record.wdata;
    assign wb_req_strobe = wb_record.wstrb;
    assign wb_req_partition = wb_record.mig_part_id;

    VX_l2_p2_guarded_posted_write_owner #(
        .TRUSTED_PARTITION(3'd6),
        .WINDOW_BASE(48'h0000_ffff_ff00), .WINDOW_END(48'h0001_0000_0000)
    ) u_owner (
        .clk, .reset, .media_open, .windows_ok, .slot_parked(slice_parked[0]),
        .posted_req_in(posted_record), .posted_req_ready(post_ingress_ready),
        .mem_req_out(typed_req[0]), .mem_req_ready(typed_req_ready[0]),
        .mem_rsp_in(typed_rsp[0]), .mem_rsp_ready(typed_rsp_ready[0]),
        .audit_valid, .audit_ready, .audit_txn_id, .audit_addr, .audit_partition,
        .audit_strobe, .audit_status, .owner_busy, .parked, .protocol_fault, .profile_ok
    );
    assign posted_mem_req_valid = typed_req[0].valid;
    assign posted_mem_req_ready = typed_req_ready[0];
    assign posted_mem_req_write = typed_req[0].is_write;
    assign posted_mem_req_poison = typed_req[0].poison;
    assign posted_mem_req_id = typed_req[0].txn_id;
    assign posted_mem_req_addr = typed_req[0].addr;
    assign posted_mem_req_data = typed_req[0].wdata;
    assign posted_mem_req_strobe = typed_req[0].wstrb;
    assign posted_mem_req_partition = typed_req[0].mig_part_id;
    assign posted_mem_rsp_valid = typed_rsp[0].valid;
    assign posted_mem_rsp_ready = typed_rsp_ready[0];
    assign posted_mem_rsp_error = typed_rsp[0].err;
    assign posted_mem_rsp_poison = typed_rsp[0].poison;
    assign posted_mem_rsp_id = typed_rsp[0].txn_id;
    assign posted_mem_rsp_addr = typed_rsp[0].addr;
    assign posted_mem_rsp_data = typed_rsp[0].rdata;

    assign typed_req[1] = '{
        valid: peer_req_valid, is_write: peer_req_write,
        txn_id: peer_req_id, addr: peer_req_addr, wdata: peer_req_data,
        wstrb: peer_req_strobe, mig_part_id: peer_req_partition, poison: peer_req_poison
    };
    assign peer_req_ready = typed_req_ready[1];
    assign typed_rsp_ready[1] = peer_rsp_ready;
    assign peer_rsp_valid = typed_rsp[1].valid;
    assign peer_rsp_id = typed_rsp[1].txn_id;
    assign peer_rsp_addr = typed_rsp[1].addr;
    assign peer_rsp_data = typed_rsp[1].rdata;
    assign peer_rsp_error = typed_rsp[1].err;
    assign peer_rsp_poison = typed_rsp[1].poison;

"""

def one(t,old,new):
    if t.count(old)!=1:
        raise ValueError("unbound exact private board anchor "+old.splitlines()[0])
    return t.replace(old,new,1)

def section(t,start,end,replacement):
    if t.count(start)!=1 or t.count(end)!=1:
        raise ValueError("ambiguous exact board section")
    i=t.index(start);j=t.index(end,i)
    return t[:i]+replacement+t[j:]

def derive(raw):
    if sha256(raw).hexdigest()!=BASE_SHA:
        raise ValueError("expected exact P97 board input")
    t=raw.decode("utf-8",errors="strict")
    t=one(t,"module "+BASE.removesuffix(".sv")+" #(","module "+NEW.removesuffix(".sv")+" #(")
    t=section(t,"    input  wire [1:0]                       slice_req_valid,","    // These are actual internal offers and returns.",FLAT)
    t=section(t,"    import VX_p2_coh_bridge_pkg::*;","    VX_hbm3e_banked_guarded_rs_p2_backing_top #(",BODY)
    t=one(t,".TRUSTED_PARTITIONS({3'd6, 3'd1})",".TRUSTED_PARTITIONS({3'd1, 3'd6})")
    t=one(t,".WINDOW_BASE({48'h0000_ffff_ff00, 48'h0000_0000_2000})",".WINDOW_BASE({48'h0000_0000_2000, 48'h0000_ffff_ff00})")
    t=one(t,".WINDOW_END({48'h0001_0000_0000, 48'h0000_0000_2300})",".WINDOW_END({48'h0000_0000_2300, 48'h0001_0000_0000})")
    t=one(t,".mem_req_in(typed_req), .mem_req_ready(slice_req_ready),",".mem_req_in(typed_req), .mem_req_ready(typed_req_ready),")
    t=one(t,".mem_rsp_out(typed_rsp), .mem_rsp_ready(slice_rsp_ready),",".mem_rsp_out(typed_rsp), .mem_rsp_ready(typed_rsp_ready),")
    return t.encode("utf-8")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("p97_board",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    if a.p97_board.name!=BASE or not a.p97_board.is_file() or a.p97_board.is_symlink():
        p.error("P97 board must be an exact explicit regular input")
    raw=derive(a.p97_board.read_bytes())
    a.output.mkdir(exist_ok=False)
    with (a.output/NEW).open("xb") as f:
        f.write(raw)
    print(f"{sha256(raw).hexdigest()} {len(raw)} {NEW}")
if __name__=="__main__":
    main()
