#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the P159 guarded PHY/TMEM board to the optional row-4 retirement path."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN="3e96f86ac3a810eed041036bdba5aa33f9d962fd0b686aa8809175e12fe6e1aa"
TOP="tb_p160_guarded_gzip128_tmem_retired"

def project(raw):
    if sha256(raw).hexdigest()!=PIN: raise ValueError("not the exact P159 stock/DV source")
    text=raw.decode("ascii")
    changes=[]
    def sub(a,b,n=1):
        nonlocal text
        if not a or text.count(a)!=n or a==b: raise ValueError(f"stale exact board anchor {a[:60]}")
        text=text.replace(a,b,n)
        changes.append((b,a,n))
    sub("module tb_p159_guarded_gzip128_tmem_kpair","module "+TOP)
    sub("    input wire tile_ready,","""    input wire tile_gate,
    output wire tile_ready,""")
    sub("    output wire tile_array_paid, compute_busy, compute_parked, compute_protocol_fault,",'''    output wire tile_array_paid, compute_busy, compute_parked, compute_protocol_fault,

    input wire write_store_terminal_allow, readback_terminal_allow,
    output wire write_destination_route, readback_destination_route, route_fault,
    output wire write_rsp_valid, write_retired, result_access,
    input wire write_rsp_ready,
    output wire [31:0] write_rsp_epoch,
    output wire [7:0] write_rsp_desc_id,
    output wire [1:0] write_rsp_status, write_rsp_tile_status, write_rsp_tile_ld_paid,
    output wire [5:0] write_rsp_tile_ld_status,
    output wire [4:0] write_rsp_tile_flags,
    output wire [1:0] write_rsp_tile_ld_ecc_ce, write_rsp_tile_ld_ecc_ue, write_rsp_tile_uop_paid,
    output wire write_rsp_tile_paid, write_rsp_tile_array_paid, write_rsp_st_paid,
    output wire [2:0] write_rsp_st_status,
    output wire [7:0] write_rsp_write_mask,
    output wire retirement_busy, retirement_parked, retirement_protocol_fault,

    input wire read_cmd_valid,
    output wire read_cmd_ready,
    input wire [31:0] read_cmd_epoch,
    input wire [7:0] read_cmd_desc_id,
    output wire read_rsp_valid,
    input wire read_rsp_ready,
    output wire [31:0] read_rsp_epoch,
    output wire [7:0] read_rsp_desc_id,
    output wire [1:0] read_rsp_status,
    output wire [63:0] read_rsp_data [8],
    output wire read_rsp_ld_paid,
    output wire [2:0] read_rsp_ld_status,
    output wire [7:0] read_rsp_ld_lane_mask,
    output wire read_rsp_ld_ecc_ce, read_rsp_ld_ecc_ue,

    output wire [71:0] bank2_read_raw, bank2_read_decoder,
    output wire bank2_read_en, bank2_read_bypass,
    output wire [9:0] bank2_read_word,''')
    sub("    wire [3:0][3:0][31:0] tile_packed;",'''    wire [3:0][3:0][31:0] tile_packed;
    wire [7:0][63:0] read_packed;
    wire tmem_status_e [1:0] write_rsp_tile_ld_status_t;
    wire tmem_status_e write_rsp_st_status_t, read_rsp_ld_status_t;
    wire tcu_v2_fp_flags_t write_rsp_tile_flags_t;''')
    sub("        || (|guard_protocol_fault) || (|phy_protocol_fault) || (|refresh_overdue);",'''        || (|guard_protocol_fault) || (|phy_protocol_fault) || (|refresh_overdue);
    assign write_rsp_tile_ld_status=write_rsp_tile_ld_status_t;
    assign write_rsp_st_status=write_rsp_st_status_t;
    assign read_rsp_ld_status=read_rsp_ld_status_t;
    assign write_rsp_tile_flags=write_rsp_tile_flags_t;''')
    sub("    VX_dxa_v2_guarded_gzip128_tmem_i8_kpair u_dut (",
        "    VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_retired u_dut (")
    sub('''        .tile_valid, .tile_ready, .tile_epoch, .tile_desc_id, .tile_status, .tile_data(tile_packed), .tile_flags(tile_flags_t),
        .tile_ld_paid, .tile_ld_ecc_ce, .tile_ld_ecc_ue, .tile_uop_paid, .tile_ld_status(tile_ld_status_t),
        .tile_array_paid, .compute_busy, .compute_parked, .compute_protocol_fault''','''        .tile_terminal_allow(tile_gate), .write_store_terminal_allow, .readback_terminal_allow,
        .write_destination_route, .readback_destination_route, .route_fault,
        .write_rsp_valid, .write_rsp_ready, .write_rsp_epoch, .write_rsp_desc_id, .write_rsp_status,
        .write_rsp_tile_paid, .write_rsp_tile_status, .write_rsp_tile_flags(write_rsp_tile_flags_t),
        .write_rsp_tile_ld_paid, .write_rsp_tile_ld_status(write_rsp_tile_ld_status_t),
        .write_rsp_tile_ld_ecc_ce, .write_rsp_tile_ld_ecc_ue, .write_rsp_tile_uop_paid, .write_rsp_tile_array_paid,
        .write_rsp_st_paid, .write_rsp_st_status(write_rsp_st_status_t), .write_rsp_write_mask,
        .write_retired, .result_access, .compute_busy, .compute_parked, .compute_protocol_fault,
        .read_cmd_valid, .read_cmd_ready, .read_cmd_epoch, .read_cmd_desc_id,
        .read_rsp_valid, .read_rsp_ready, .read_rsp_epoch, .read_rsp_desc_id, .read_rsp_status,
        .read_rsp_data(read_packed), .read_rsp_ld_paid, .read_rsp_ld_status(read_rsp_ld_status_t),
        .read_rsp_ld_lane_mask, .read_rsp_ld_ecc_ce, .read_rsp_ld_ecc_ue,
        .retirement_busy, .retirement_parked, .retirement_protocol_fault''')
    sub("    // Passive endpoints only. No observer can supply readiness or payment.",'''    assign tile_valid=u_dut.tile_valid;
    assign tile_ready=u_dut.tile_ready;
    assign tile_epoch=u_dut.tile_epoch;
    assign tile_desc_id=u_dut.tile_desc_id;
    assign tile_status=u_dut.tile_status;
    assign tile_packed=u_dut.tile_data;
    assign tile_flags_t=u_dut.tile_flags;
    assign tile_ld_paid=u_dut.tile_ld_paid;
    assign tile_ld_status_t=u_dut.tile_ld_status;
    assign tile_ld_ecc_ce=u_dut.tile_ld_ecc_ce;
    assign tile_ld_ecc_ue=u_dut.tile_ld_ecc_ue;
    assign tile_uop_paid=u_dut.tile_uop_paid;
    assign tile_array_paid=u_dut.tile_array_paid;
    assign bank2_read_raw=u_stock.u_tmem.u_bank_array.g_tmem_banks[2].u_sram_bank.ram_a_rd_codeword;
    assign bank2_read_decoder=u_stock.u_tmem.u_bank_array.g_tmem_banks[2].u_sram_bank.dec_a_codeword_in;
    assign bank2_read_en=u_stock.u_tmem.u_bank_array.g_tmem_banks[2].u_sram_bank.ram_a_rd_en;
    assign bank2_read_word=u_stock.u_tmem.u_bank_array.g_tmem_banks[2].u_sram_bank.ram_a_rd_addr;
    assign bank2_read_bypass=u_stock.u_tmem.u_bank_array.g_tmem_banks[2].u_sram_bank.rd_a_bypass_q;

    // Passive endpoints only. No observer can supply readiness or payment.''')
    sub("        assign ld_words[i]=ld_rsp.data[i];","""        assign ld_words[i]=ld_rsp.data[i];
        assign read_rsp_data[i]=read_packed[i];""")
    for scope in ("de_valid","de_ready","de_staged_bytes","de_status","de_record","u_record",
                  "uop_valid","uop_ready","uop.","u_array","out_valid","out_ready","array_desc_id","a_tile","b_tile"):
        a="u_dut."+scope
        sub(a,"u_dut.u_import_compute."+scope,text.count(a))
    # The generated composition may only differ at explicitly listed substitutions.
    back=text
    for b,a,n in reversed(changes):
        if back.count(b)!=n: raise ValueError(f"cannot reverse exact board edit {b[:50]}")
        back=back.replace(b,a,n)
    if back.encode("ascii")!=raw: raise ValueError("lost source-bound reversible board projection")
    return text.encode("ascii")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    b=project(a.source.read_bytes())
    with a.out.open("xb") as f:f.write(b)
    print(sha256(b).hexdigest())
