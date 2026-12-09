#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind every new store/ack and load field to the existing stock TMEM instance."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

PIN = "8ce1e289cee5de720094d5e45b51179135bd888e5792ae430f47d9ade60426d2"
HEADER = r'''// SPDX-License-Identifier: Apache-2.0
// Generated verification wiring; there is no shadow store or bypass.
`include "VX_platform.vh"

module p159_stock_tmem_fixture
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
(
    input wire clk, reset,
    input wire alloc_valid,
    output wire alloc_ready,
    output tmem_alloc_rsp_t alloc_rsp,
    output wire allocation_live,
    input wire st_req_valid,
    output wire st_req_ready,
    input tile_store_t st_req,
    output wire st_ack_valid,
    input wire st_ack_ready,
    output tile_store_ack_t st_ack,
    input wire ld_valid,
    output wire ld_ready,
    input tile_load_t ld_req,
    output wire ld_rsp_valid,
    input wire ld_rsp_ready,
    output tile_load_rsp_t ld_rsp,
    output tile_full_commit_t full_write_commit,
    output wire deadlock_fault_out, bounds_fault_out
);
    localparam logic [TMEM_REGION_ID_W-1:0] REGION_ID = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] OWNER_WARP = 5'd2;
    tmem_alloc_req_t alloc_req;
    assign alloc_req = '{is_dealloc: 1'b0, region_id: REGION_ID, col_offset: '0,
        num_columns: 10'd64, num_rows: 8'd32, swizzle: TMEM_SWIZZLE_NONE,
        double_buf_en: 1'b0, owner_warp: OWNER_WARP};
    wire [TMEM_NUM_BANKS-1:0][TMEM_BANK_ADDR_W-1:0] observed_addr;
    wire [TMEM_NUM_BANKS-1:0][63:0] observed_data;
    assign full_write_commit.addr = observed_addr[7:0];
    assign full_write_commit.data = observed_data[7:0];
    // Upper-bank pulses remain visible through full_write_commit.valid;
    // their payload cannot qualify either row even if it matches by chance.
    wire [(TMEM_NUM_BANKS-8)*TMEM_BANK_ADDR_W-1:0] unused_off_scope_addr =
        observed_addr[TMEM_NUM_BANKS-1:8];
    wire [(TMEM_NUM_BANKS-8)*64-1:0] unused_off_scope_data =
        observed_data[TMEM_NUM_BANKS-1:8];
    // Read real allocation state, not an elapsed timer or aggregate fault.
    assign allocation_live = !reset && u_tmem.region_table[1].allocated
        && u_tmem.region_table[1].region_id == REGION_ID
        && u_tmem.region_table[1].owner_warp == OWNER_WARP
        && u_tmem.region_table[1].col_offset == '0
        && u_tmem.region_table[1].num_columns == 10'd64
        && u_tmem.region_table[1].num_rows == 8'd32
        && u_tmem.region_table[1].swizzle == TMEM_SWIZZLE_NONE
        && !u_tmem.region_table[1].double_buf_en;

'''
BIND = {
    "ld_desc_valid": "ld_valid", "ld_desc_ready": "ld_ready", "ld_desc_tag": "ld_req.tag",
    "ld_desc_row_base": "ld_req.row", "ld_desc_col_base": "ld_req.col",
    "full_write_commit_valid": "full_write_commit.valid", "full_write_commit_addr": "observed_addr",
    "full_write_commit_data": "observed_data",
    **{"st_req_"+p: "st_req."+f for p,f in (
        ("tag","tag"), ("region_id","region_id"), ("warp_id","warp_id"),
        ("row_base","row_base"), ("col_base","col_base"), ("num_rows","num_rows"), ("num_cols","num_cols"),
        ("col_major","col_major"), ("cell32_mode","cell32_mode"), ("data","data"), ("be","byte_en"), ("last","last")
    )},
    **{"st_ack_"+p: "st_ack."+p for p in ("tag","warp_id","status")},
    **{"ld_rsp_"+p: "ld_rsp."+p for p in ("tag","warp_id","status","data","lane_mask","last","ecc_ce","ecc_ue")},
    "deadlock_fault_out":"deadlock_fault_out", "bounds_fault_out":"bounds_fault_out",
}

def bind(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("stock fixture source does not match exact P144")
    text = raw.decode("ascii")
    anchor = "    VX_tmem_top #(\n"
    if text.count(anchor) != 1 or not text.endswith("endmodule\n"):
        raise ValueError("actual stock TMEM instance not uniquely anchored")
    body = text[text.index(anchor):-len("endmodule\n")]
    if body.count("    );\n") != 1 or not body.endswith("    );\n"):
        raise ValueError("unexpected stock instance boundaries")
    inverse = []
    for port, value in BIND.items():
        pattern = rf"(?m)^        (?:\.{port} +\([^\n]+?\)|`UNUSED_PIN\({port}\)),\n"
        last = False
        found = re.findall(pattern, body)
        if not found:
            pattern = rf"(?m)^        \.{port} +\([^\n]+?\)\n"
            found = re.findall(pattern,body)
            last = True
        if len(found) != 1:
            raise ValueError(f"port {port} absent or ambiguous")
        old = found[0]
        new = f"        .{port:<32}({value}){'' if last else ','}\n"
        body = body.replace(old, new, 1)
        inverse.append((new,old))
    original = body
    for new,old in reversed(inverse):
        if original.count(new) != 1:
            raise ValueError("cannot independently invert stock port rename")
        original = original.replace(new,old,1)
    if original != text[text.index(anchor):-len("endmodule\n")]:
        raise ValueError("stock instance drift outside allowed connectors")
    return (HEADER + body + "endmodule\n").encode("ascii")

if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    fixture=bind(a.source.read_bytes())
    with a.out.open("xb") as f:
        f.write(fixture)
    print(sha256(fixture).hexdigest(),a.out.name)
