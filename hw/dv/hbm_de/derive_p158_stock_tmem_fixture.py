#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reuse the exact stock full-write-observable TMEM bind in the Kpair fixture."""
import argparse
from hashlib import sha256
from pathlib import Path

PARENT="8ce1e289cee5de720094d5e45b51179135bd888e5792ae430f47d9ade60426d2"
MODULE="p158_stock_tmem_fixture"
HEADER=r'''// SPDX-License-Identifier: Apache-2.0
// Generated verification fixture, not a separate storage implementation.
`include "VX_platform.vh"

module p158_stock_tmem_fixture
    import VX_tmem_pkg::*;
(
    input  wire clk, reset,
    input  wire alloc_valid,
    output wire alloc_ready,
    output tmem_alloc_rsp_t alloc_rsp,

    input  wire st_req_valid,
    output wire st_req_ready,
    input  wire [TMEM_TAG_W-1:0] st_req_tag,
    input  wire [TMEM_ROW_W-1:0] st_req_row_base,
    input  wire [7:0][63:0] st_req_data,
    output wire st_ack_valid,
    input  wire st_ack_ready,
    output wire [TMEM_TAG_W-1:0] st_ack_tag,
    output wire [4:0] st_ack_warp_id,
    output tmem_status_e st_ack_status,

    input  wire tmem_ld_valid,
    output wire tmem_ld_ready,
    input  wire [TMEM_TAG_W-1:0] ld_tag,
    input  wire [TMEM_ROW_W-1:0] ld_row,
    input  wire [TMEM_COL_W-1:0] ld_col,
    output wire ld_rsp_valid,
    input  wire ld_rsp_ready,
    output wire [TMEM_TAG_W-1:0] ld_rsp_tag,
    output wire [4:0] ld_rsp_warp_id,
    output tmem_status_e ld_rsp_status,
    output wire [7:0][63:0] ld_rsp_data,
    output wire [7:0] ld_rsp_lane_mask,
    output wire ld_rsp_last, ld_rsp_ecc_ce, ld_rsp_ecc_ue,

    output wire [TMEM_NUM_BANKS-1:0] full_write_commit_valid,
    output wire [TMEM_NUM_BANKS-1:0][TMEM_BANK_ADDR_W-1:0] full_write_commit_addr,
    output wire [TMEM_NUM_BANKS-1:0][63:0] full_write_commit_data,
    output wire deadlock_fault_out, bounds_fault_out
);
    localparam logic [TMEM_REGION_ID_W-1:0] REGION_ID = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] OWNER_WARP = 5'd2;
    tmem_alloc_req_t alloc_req;
    assign alloc_req = '{is_dealloc: 1'b0, region_id: REGION_ID, col_offset: '0,
        num_columns: 10'd64, num_rows: 8'd32, swizzle: TMEM_SWIZZLE_NONE,
        double_buf_en: 1'b0, owner_warp: OWNER_WARP};
    wire [TMEM_REGION_ID_W-1:0] st_req_region_id = REGION_ID;
    wire [4:0] st_req_warp_id = OWNER_WARP;
    wire [TMEM_COL_W-1:0] st_req_col_base = '0;
    wire [7:0] st_req_num_rows = 8'd1;
    wire [9:0] st_req_num_cols = 10'd8;
    wire st_req_col_major = 1'b0;
    wire st_req_cell32_mode = 1'b0;
    wire [7:0][7:0] st_req_be = '1;
    wire st_req_last = 1'b1;

'''


def project(raw):
    if sha256(raw).hexdigest()!=PARENT:
        raise ValueError("not the exact verified stock TMEM wiring source")
    text=raw.decode("ascii")
    start="    VX_tmem_top #(\n"
    if text.count(start)!=1 or not text.endswith("endmodule\n"):
        raise ValueError("stock TMEM statement must be uniquely anchored")
    body=text[text.index(start):-len("endmodule\n")]
    if body.count("    );\n")!=1 or not body.endswith("    );\n"):
        raise ValueError("unexpected stock statement extent")
    for port in ("ld_rsp_warp_id","deadlock_fault_out","bounds_fault_out"):
        marker=f"`UNUSED_PIN({port})"
        if body.count(marker)!=1:
            raise ValueError(f"missing passive native observation {port}")
        body=body.replace(marker,f".{port}({port})",1)
    return (HEADER+body+"endmodule\n").encode("ascii")


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out-dir",type=Path,required=True)
    args=p.parse_args()
    raw=project(args.source.read_bytes())
    args.out_dir.mkdir(exist_ok=False)
    artifact=args.out_dir/(MODULE+".sv")
    artifact.write_bytes(raw)
    print(sha256(raw).hexdigest(),artifact.name)


if __name__=="__main__":
    main()
