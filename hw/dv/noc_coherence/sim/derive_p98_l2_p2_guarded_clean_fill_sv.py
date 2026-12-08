#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Lift the verified P97 passive mounted-RS board into the P98 clean-read scope."""
from hashlib import sha256
import argparse
from pathlib import Path

BASE = "tb_hbm3e_banked_guarded_rs_p2_backing_top.sv"
BASE_SHA = "ef80d5a0023ddee710e50f949ce08062f9d5b0dd59142105cad8180e56dc777e"
NEW = "tb_l2_p2_guarded_clean_fill_top.sv"

FLAT = """    input  wire                             get_valid,
    output wire                             get_ready,
    input  wire [7:0]                       get_txn_id,
    input  wire [47:0]                      get_addr,
    output wire                             cache_rsp_valid,
    input  wire                             cache_rsp_ready,
    output wire                             cache_rsp_local_reject,
    output wire                             cache_rsp_ecc_ue, cache_rsp_ecc_ce,
    output wire                             cache_rsp_poison, cache_rsp_dirty,
    output wire [3:0]                       cache_rsp_op,
    output wire [2:0]                       cache_rsp_state,
    output wire [1:0]                       cache_rsp_sector_mask,
    output wire [7:0]                       cache_rsp_id,
    output wire [47:0]                      cache_rsp_addr,
    output wire [4:0]                       cache_rsp_src, cache_rsp_dst,
    output wire [511:0]                     cache_rsp_data,
    output wire                             cache_profile_ok, cache_protocol_fault,
    output wire [$bits(VX_l2_moesi_pkg::l2_perf_cnt_t)-1:0] cache_perf,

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
    output wire                             cache_slice_req_fire, cache_slice_rsp_fire,
    output wire                             cache_fill_req_fire, cache_fill_rsp_fire, cache_fill_debt,
    output wire                             cache_mem_req_valid, cache_mem_req_ready,
    output wire                             cache_mem_req_write, cache_mem_req_poison,
    output wire [7:0]                       cache_mem_req_id,
    output wire [47:0]                      cache_mem_req_addr,
    output wire [2:0]                       cache_mem_req_partition,
    output wire [511:0]                     cache_mem_req_wdata,
    output wire [63:0]                      cache_mem_req_wstrb,
    output wire                             cache_mem_rsp_valid, cache_mem_rsp_ready,
    output wire                             cache_mem_rsp_error, cache_mem_rsp_poison,
    output wire [7:0]                       cache_mem_rsp_id,
    output wire [47:0]                      cache_mem_rsp_addr,
    output wire [511:0]                     cache_mem_rsp_data,
    output wire                             cache_slc_fill_fire, cache_slc_lookup_take,
    output wire [47:0]                      cache_slc_fill_addr,
    output wire [511:0]                     cache_slc_fill_data,
    output wire                             cache_slc_bank_write, cache_slc_bank_write_ack,
    output wire                             cache_slc_bank_read, cache_slc_bank_read_ack,
    output wire                             cache_slc_rsp_fire, cache_slc_rsp_hit,
    output wire [7:0]                       cache_slc_rsp_id,
    output wire [511:0]                     cache_slc_rsp_data,
    output wire                             cache_dir_update,
    output wire [47:0]                      cache_dir_addr,
    output wire [4:0]                       cache_dir_state,

"""

CONNECTIONS = """    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;
    p2_backing_mem_req_t [1:0] typed_req;
    p2_backing_mem_rsp_t [1:0] typed_rsp;
    wire [1:0] typed_req_ready, typed_rsp_ready;
    l2_coh_rsp_t cache_rsp;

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

    VX_l2_p2_guarded_clean_fill_endpoint #(
        .NUM_SETS(8), .LOCAL_SRC_NODE(5'd3), .TRUSTED_PARTITION(3'd6),
        .WINDOW_BASE(48'h0000_ffff_ff00), .WINDOW_END(48'h0001_0000_0000)
    ) u_cache (
        .clk, .reset, .media_open, .windows_ok, .slot_parked(slice_parked[0]),
        .profile_ok(cache_profile_ok), .protocol_fault(cache_protocol_fault),
        .get_valid, .get_ready, .get_txn_id, .get_addr,
        .rsp_out(cache_rsp), .rsp_ready(cache_rsp_ready), .rsp_local_reject(cache_rsp_local_reject),
        .perf_cnt_out(cache_perf),
        .mem_req_out(typed_req[0]), .mem_req_ready(typed_req_ready[0]),
        .mem_rsp_in(typed_rsp[0]), .mem_rsp_ready(typed_rsp_ready[0])
    );
    assign cache_rsp_valid = cache_rsp.valid;
    assign cache_rsp_id = cache_rsp.txn_id;
    assign cache_rsp_src = cache_rsp.src_node;
    assign cache_rsp_dst = cache_rsp.dst_node;
    assign cache_rsp_addr = cache_rsp.addr;
    assign cache_rsp_data = cache_rsp.data;
    assign cache_rsp_state = cache_rsp.grant_state;
    assign cache_rsp_op = cache_rsp.rsp_op;
    assign cache_rsp_sector_mask = cache_rsp.sector_mask;
    assign cache_rsp_dirty = cache_rsp.dirty;
    assign cache_rsp_ecc_ue = cache_rsp.ecc_ue;
    assign cache_rsp_ecc_ce = cache_rsp.ecc_ce;
    assign cache_rsp_poison = cache_rsp.poison;

    // These taps are passive; the true stock, typed fabric and PHY signals
    // retain both sides of every accepted transfer.
    assign cache_slice_req_fire = u_cache.slice_req.valid && u_cache.slice_req_ready;
    assign cache_slice_rsp_fire = u_cache.slice_rsp.valid && u_cache.slice_rsp_ready;
    assign cache_fill_req_fire = u_cache.fill_req_fire;
    assign cache_fill_rsp_fire = u_cache.fill_rsp_fire;
    assign cache_fill_debt = u_cache.fill_debt_q;
    assign cache_mem_req_valid = typed_req[0].valid;
    assign cache_mem_req_ready = typed_req_ready[0];
    assign cache_mem_req_write = typed_req[0].is_write;
    assign cache_mem_req_poison = typed_req[0].poison;
    assign cache_mem_req_id = typed_req[0].txn_id;
    assign cache_mem_req_addr = typed_req[0].addr;
    assign cache_mem_req_partition = typed_req[0].mig_part_id;
    assign cache_mem_req_wdata = typed_req[0].wdata;
    assign cache_mem_req_wstrb = typed_req[0].wstrb;
    assign cache_mem_rsp_valid = typed_rsp[0].valid;
    assign cache_mem_rsp_ready = typed_rsp_ready[0];
    assign cache_mem_rsp_error = typed_rsp[0].err;
    assign cache_mem_rsp_poison = typed_rsp[0].poison;
    assign cache_mem_rsp_id = typed_rsp[0].txn_id;
    assign cache_mem_rsp_addr = typed_rsp[0].addr;
    assign cache_mem_rsp_data = typed_rsp[0].rdata;
    assign cache_slc_fill_fire = u_cache.u_slice.slc_cmd_valid && u_cache.u_slice.slc_cmd_ready
                               && u_cache.u_slice.slc_cmd_is_fill;
    assign cache_slc_fill_addr = u_cache.u_slice.slc_cmd_addr;
    assign cache_slc_fill_data = u_cache.u_slice.slc_cmd_wdata;
    assign cache_slc_lookup_take = u_cache.u_slice.slc_cmd_valid && u_cache.u_slice.slc_cmd_ready
                                 && !u_cache.u_slice.slc_cmd_is_fill && !u_cache.u_slice.slc_cmd_is_write
                                 && !u_cache.u_slice.slc_cmd_is_amo && !u_cache.u_slice.slc_cmd_is_evict;
    assign cache_slc_bank_write = |(DATA.bank_req_valid & DATA.bank_req_write & ~DATA.bank_req_is_scrub);
    assign cache_slc_bank_write_ack = |(DATA.bank_rsp_valid & DATA.bank_rsp_was_write & ~DATA.bank_rsp_was_scrub);
    assign cache_slc_bank_read = |(DATA.bank_req_valid & ~DATA.bank_req_write & ~DATA.bank_req_is_scrub);
    assign cache_slc_bank_read_ack = |(DATA.bank_rsp_valid & ~DATA.bank_rsp_was_write & ~DATA.bank_rsp_was_scrub);
    assign cache_slc_rsp_fire = u_cache.u_slice.slc_rsp_valid && u_cache.u_slice.slc_rsp_ready;
    assign cache_slc_rsp_hit = u_cache.u_slice.slc_rsp_hit;
    assign cache_slc_rsp_id = u_cache.u_slice.slc_rsp_txn_id;
    assign cache_slc_rsp_data = u_cache.u_slice.slc_rsp_rdata;
    assign cache_dir_update = u_cache.u_slice.dir_obs_upd_valid_out;
    assign cache_dir_addr = u_cache.u_slice.dir_obs_upd_addr_out;
    assign cache_dir_state = u_cache.u_slice.dir_obs_new_entry_out.state;

""".replace("DATA.", "u_cache.u_slice.u_slc_datapath.")

def swap(t,old,new):
    if t.count(old)!=1:
        raise ValueError(f"missing immutable fixture anchor: {old.splitlines()[0]}")
    return t.replace(old,new,1)

def slice_swap(t,start,end,replace):
    i=t.index(start); j=t.index(end,i)
    assert t.count(start)==1 and t.count(end)==1
    return t[:i]+replace+t[j:]

def derive(source:bytes)->bytes:
    if sha256(source).hexdigest()!=BASE_SHA:
        raise ValueError("expected the exact verified P97 passive board")
    t=source.decode("utf-8",errors="strict")
    t=swap(t,"module "+BASE.removesuffix(".sv")+" #(","module "+NEW.removesuffix(".sv")+" #(")
    t=slice_swap(t,"    input  wire [1:0]                       slice_req_valid,","    // These are actual internal offers and returns.",FLAT)
    t=slice_swap(t,"    import VX_p2_coh_bridge_pkg::*;","    VX_hbm3e_banked_guarded_rs_p2_backing_top #(",CONNECTIONS)
    t=swap(t,".TRUSTED_PARTITIONS({3'd6, 3'd1})",".TRUSTED_PARTITIONS({3'd1, 3'd6})")
    t=swap(t,".WINDOW_BASE({48'h0000_ffff_ff00, 48'h0000_0000_2000})",".WINDOW_BASE({48'h0000_0000_2000, 48'h0000_ffff_ff00})")
    t=swap(t,".WINDOW_END({48'h0001_0000_0000, 48'h0000_0000_2300})",".WINDOW_END({48'h0000_0000_2300, 48'h0001_0000_0000})")
    t=swap(t,".mem_req_in(typed_req), .mem_req_ready(slice_req_ready),",".mem_req_in(typed_req), .mem_req_ready(typed_req_ready),")
    t=swap(t,".mem_rsp_out(typed_rsp), .mem_rsp_ready(slice_rsp_ready),",".mem_rsp_out(typed_rsp), .mem_rsp_ready(typed_rsp_ready),")
    return t.encode("utf-8")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("p97", type=Path)
    p.add_argument("out",type=Path)
    a=p.parse_args()
    if a.p97.name!=BASE or a.p97.is_symlink() or not a.p97.is_file():
        p.error("expected an explicit exact regular P97 board")
    raw=derive(a.p97.read_bytes())
    a.out.mkdir(exist_ok=False)
    with (a.out/NEW).open("xb") as f:
        f.write(raw)
    print(f"{sha256(raw).hexdigest()} {len(raw)} {NEW}")
if __name__=="__main__":
    main()
