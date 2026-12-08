#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact P98 passive observations onto the P100 joint product."""
import argparse
from hashlib import sha256
from pathlib import Path

BASE = "tb_l2_p2_guarded_clean_fill_top.sv"
BASE_SHA = "daed67ac17510427b288f71126b4de1adf592b3a8a742cfcaff6a0c690712c74"
NEW = "tb_l2_p2_clean_read_posted_write_top.sv"

WRITER = """    input  wire                             posted_valid,
    output wire                             posted_ready,
    input  wire                             posted_write, posted_poison,
    input  wire [7:0]                       posted_id,
    input  wire [47:0]                      posted_addr,
    input  wire [511:0]                     posted_data,
    input  wire [63:0]                      posted_strobe,
    input  wire [2:0]                       posted_partition,
    output wire                             posted_take,
    output wire                             audit_valid,
    input  wire                             audit_ready,
    output wire [7:0]                       audit_txn_id,
    output wire [47:0]                      audit_addr,
    output wire [2:0]                       audit_partition,
    output wire [63:0]                      audit_strobe,
    output wire [2:0]                       audit_status,
    output wire                             write_owner_busy, write_parked,
    output wire                             write_protocol_fault, write_profile_ok,
    output wire                             configuration_ok,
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

"""

RECORDS = """    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;
    l2_coh_rsp_t cache_rsp;
    p2_backing_mem_req_t posted_record;

    assign posted_record = '{
        valid: posted_valid, is_write: posted_write, txn_id: posted_id,
        addr: posted_addr, wdata: posted_data, wstrb: posted_strobe,
        mig_part_id: posted_partition, poison: posted_poison
    };
    assign posted_take = posted_valid && posted_ready;
    assign posted_mem_req_valid = u_dut.backing_req[0].valid;
    assign posted_mem_req_ready = u_dut.backing_req_ready[0];
    assign posted_mem_req_write = u_dut.backing_req[0].is_write;
    assign posted_mem_req_poison = u_dut.backing_req[0].poison;
    assign posted_mem_req_id = u_dut.backing_req[0].txn_id;
    assign posted_mem_req_addr = u_dut.backing_req[0].addr;
    assign posted_mem_req_data = u_dut.backing_req[0].wdata;
    assign posted_mem_req_strobe = u_dut.backing_req[0].wstrb;
    assign posted_mem_req_partition = u_dut.backing_req[0].mig_part_id;
    assign posted_mem_rsp_valid = u_dut.backing_rsp[0].valid;
    assign posted_mem_rsp_ready = u_dut.backing_rsp_ready[0];
    assign posted_mem_rsp_error = u_dut.backing_rsp[0].err;
    assign posted_mem_rsp_poison = u_dut.backing_rsp[0].poison;
    assign posted_mem_rsp_id = u_dut.backing_rsp[0].txn_id;
    assign posted_mem_rsp_addr = u_dut.backing_rsp[0].addr;
    assign posted_mem_rsp_data = u_dut.backing_rsp[0].rdata;

"""

JOINT = """    VX_hbm3e_banked_guarded_rs_p2_clean_read_posted_write_top #(
        .GUARD_DEPTH(4), .READ_NUM_SETS(8), .READ_SRC_NODE(5'd3),
        .WRITE_PARTITION(3'd1), .READ_PARTITION(3'd6),
        .WRITE_WINDOW_BASE(48'h0000_0000_1000), .WRITE_WINDOW_END(48'h0000_0000_1200),
        .READ_WINDOW_BASE(48'h0000_ffff_fe00), .READ_WINDOW_END(48'h0001_0000_0000)
    ) u_dut (
        .clk, .reset, .media_format_valid, .media_format_ready,
        .media_format, .storage_format, .media_open, .media_format_fault,
        .posted_req_in(posted_record), .posted_req_ready(posted_ready),
        .audit_valid, .audit_ready, .audit_txn_id, .audit_addr, .audit_partition, .audit_strobe, .audit_status,
        .write_profile_ok, .write_owner_busy, .write_parked, .write_protocol_fault,
        .get_valid, .get_ready, .get_txn_id, .get_addr,
        .rsp_out(cache_rsp), .rsp_ready(cache_rsp_ready), .rsp_local_reject(cache_rsp_local_reject),
        .perf_cnt_out(cache_perf), .read_profile_ok(cache_profile_ok),
        .read_protocol_fault(cache_protocol_fault),
        .windows_ok, .configuration_ok, .slice_protocol_fault, .slice_parked,
"""

def once(t,old,new):
    if t.count(old)!=1:
        raise ValueError("unbound exact board anchor: "+old.splitlines()[0])
    return t.replace(old,new,1)

def replace_section(t,first,last,after):
    if t.count(first)!=1 or t.count(last)!=1:
        raise ValueError("ambiguous exact board section")
    i=t.index(first);j=t.index(last,i)
    return t[:i]+after+t[j:]

def derive(raw):
    if sha256(raw).hexdigest()!=BASE_SHA:
        raise ValueError("expected exact verified P98 board")
    t=raw.decode("utf-8",errors="strict")
    t=once(t,"module "+BASE.removesuffix(".sv")+" #(","module "+NEW.removesuffix(".sv")+" #(")
    t=replace_section(t,"    input  wire                             peer_req_valid,",
                        "    output wire                             windows_ok,",WRITER)
    t=replace_section(t,"    import VX_l2_moesi_pkg::*;","    assign cache_rsp_valid",RECORDS)
    t=replace_section(t,"    VX_hbm3e_banked_guarded_rs_p2_backing_top #(","        .foreground_busy_hint,",JOINT)
    for a,b in (
        ("u_cache.","u_dut.u_clean."),
        ("typed_req[0]","u_dut.backing_req[1]"),
        ("typed_req_ready[0]","u_dut.backing_req_ready[1]"),
        ("typed_rsp[0]","u_dut.backing_rsp[1]"),
        ("typed_rsp_ready[0]","u_dut.backing_rsp_ready[1]"),
        ("u_dut.u_span.","u_dut.u_memory.u_span."),
        (" = u_dut.fg_"," = u_dut.u_memory.fg_"),
    ):
        if a not in t:
            raise ValueError("missing known passive observation role: "+a)
        t=t.replace(a,b)
    return t.encode("utf-8")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("p98_board",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    if a.p98_board.name!=BASE or a.p98_board.is_symlink() or not a.p98_board.is_file():
        p.error("explicit exact regular P98 board is required")
    new=derive(a.p98_board.read_bytes())
    a.output.mkdir(exist_ok=False)
    with (a.output/NEW).open("xb") as f:
        f.write(new)
    print(f"{sha256(new).hexdigest()} {len(new)} {NEW}")

if __name__=="__main__":
    main()
