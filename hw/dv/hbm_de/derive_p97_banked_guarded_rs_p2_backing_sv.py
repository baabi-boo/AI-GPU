#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make the passive P97 typed-record board from the exact checked P91 observers."""

from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path

SOURCE = "tb_hbm3e_banked_guarded_rs_span_service_top.sv"
SOURCE_SHA256 = "57ec5e6388698eba4b65b6cfdf65c9e5776ba6ab13174461cefbae21e83b16e9"
TARGET = "tb_hbm3e_banked_guarded_rs_p2_backing_top.sv"

OLD_FOREGROUND = """    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_valid,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_req_ready,
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_write,
    input  wire [25:0]                      fg_req_beat [FOREGROUND_CLIENTS],
    input  wire [7:0]                       fg_req_tag [FOREGROUND_CLIENTS],
    input  wire [511:0]                     fg_req_data [FOREGROUND_CLIENTS],
    input  wire [63:0]                      fg_req_strobe [FOREGROUND_CLIENTS],
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_valid,
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_ready,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_write,
    output wire [7:0]                       fg_rsp_tag [FOREGROUND_CLIENTS],
    output wire [511:0]                     fg_rsp_data [FOREGROUND_CLIENTS],
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_corrected,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_error,
"""
TYPED_FOREGROUND = """    input  wire [1:0]                       slice_req_valid,
    output wire [1:0]                       slice_req_ready,
    input  wire [1:0]                       slice_req_write,
    input  wire [1:0]                       slice_req_poison,
    input  wire [7:0]                       slice_req_id [2],
    input  wire [47:0]                      slice_req_addr [2],
    input  wire [511:0]                     slice_req_data [2],
    input  wire [63:0]                      slice_req_strobe [2],
    input  wire [2:0]                       slice_req_partition [2],
    output wire [1:0]                       slice_rsp_valid,
    input  wire [1:0]                       slice_rsp_ready,
    output wire [1:0]                       slice_rsp_error,
    output wire [1:0]                       slice_rsp_poison,
    output wire [7:0]                       slice_rsp_id [2],
    output wire [47:0]                      slice_rsp_addr [2],
    output wire [511:0]                     slice_rsp_data [2],
    output wire                             windows_ok,
    output wire [1:0]                       slice_protocol_fault, slice_parked,

    // These are actual internal offers and returns. Nothing here drives one.
"""
OLD_INSTANCE = """    VX_hbm3e_banked_guarded_rs_span_service #(
        .FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(4)
    ) u_dut (
        .clk, .reset, .media_format_valid, .media_format_ready,
        .media_format, .storage_format, .media_open, .media_format_fault,
        .fg_req_valid, .fg_req_ready,
        .fg_req_write, .fg_req_beat, .fg_req_tag, .fg_req_data,
        .fg_req_strobe, .fg_rsp_valid, .fg_rsp_ready, .fg_rsp_write,
        .fg_rsp_tag, .fg_rsp_data, .fg_rsp_corrected, .fg_rsp_error,
"""
TYPED_INSTANCE = """    import VX_p2_coh_bridge_pkg::*;
    p2_backing_mem_req_t [1:0] typed_req;
    p2_backing_mem_rsp_t [1:0] typed_rsp;

    for (genvar s = 0; s < 2; ++s) begin : g_slice_board
        assign typed_req[s] = '{
            valid: slice_req_valid[s], is_write: slice_req_write[s],
            txn_id: slice_req_id[s], addr: slice_req_addr[s],
            wdata: slice_req_data[s], wstrb: slice_req_strobe[s],
            mig_part_id: slice_req_partition[s], poison: slice_req_poison[s]
        };
        assign slice_rsp_valid[s] = typed_rsp[s].valid;
        assign slice_rsp_id[s] = typed_rsp[s].txn_id;
        assign slice_rsp_addr[s] = typed_rsp[s].addr;
        assign slice_rsp_data[s] = typed_rsp[s].rdata;
        assign slice_rsp_error[s] = typed_rsp[s].err;
        assign slice_rsp_poison[s] = typed_rsp[s].poison;
    end

    VX_hbm3e_banked_guarded_rs_p2_backing_top #(
        .NUM_SLICES(2), .GUARD_DEPTH(4),
        .TRUSTED_PARTITIONS({3'd6, 3'd1}),
        .WINDOW_BASE({48'h0000_ffff_ff00, 48'h0000_0000_2000}),
        .WINDOW_END({48'h0001_0000_0000, 48'h0000_0000_2300})
    ) u_dut (
        .clk, .reset, .media_format_valid, .media_format_ready,
        .media_format, .storage_format, .media_open, .media_format_fault,
        .mem_req_in(typed_req), .mem_req_ready(slice_req_ready),
        .mem_rsp_out(typed_rsp), .mem_rsp_ready(slice_rsp_ready),
        .windows_ok, .slice_protocol_fault, .slice_parked,
"""

def replace_once(value: str, old: str, new: str) -> str:
    if value.count(old) != 1:
        raise ValueError(f"unexpected exact P91 anchor: {old.splitlines()[0]!r}")
    return value.replace(old, new, 1)

def derive(raw: bytes) -> bytes:
    if sha256(raw).hexdigest() != SOURCE_SHA256:
        raise ValueError("the passive input must be the exact P91 projection")
    t = raw.decode("utf-8", errors="strict")
    t = replace_once(t, "module " + SOURCE.removesuffix(".sv") + " #(",
                     "module " + TARGET.removesuffix(".sv") + " #(")
    t = replace_once(t, OLD_FOREGROUND, TYPED_FOREGROUND + OLD_FOREGROUND.replace("input  wire", "output wire"))
    t = replace_once(t, OLD_INSTANCE, TYPED_INSTANCE)
    marker = "    assign format_take = u_dut."
    match = t.index(marker)
    tail = t[match:]
    if tail.count("u_dut.") != 55:
        raise ValueError("unbound relocated P91 passive scope")
    tail = tail.replace("u_dut.", "u_dut.u_span.")
    observers = []
    for row in OLD_FOREGROUND.splitlines():
        field = next(part for part in row.split() if part.startswith("fg_")).rstrip(",")
        observers.append(f"    assign {field} = u_dut.{field};\n")
    return (t[:match] + "".join(observers) + "\n" + tail).encode("utf-8")

def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("p91_board", type=Path)
    p.add_argument("output_dir", type=Path)
    a = p.parse_args()
    if a.p91_board.name != SOURCE or a.p91_board.is_symlink() or not a.p91_board.is_file():
        p.error("expected the explicit exact generated P91 fixture")
    value = derive(a.p91_board.read_bytes())
    a.output_dir.mkdir(exist_ok=False)
    with (a.output_dir / TARGET).open("xb") as f:
        f.write(value)
    print(f"{sha256(value).hexdigest()} {len(value)} {TARGET}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
