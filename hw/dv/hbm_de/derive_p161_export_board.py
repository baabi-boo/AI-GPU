#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Wire the exact configured P160 board to P161's third stock guard client."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN = "be4580a625417ff330c4432e083855c9d7ebe8977fcc02b21ba0155f9a559138"
TOP = "tb_p161_guarded_gzip128_tmem_export"

def project(raw):
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("not the exact P160 configured board source")
    text = raw.decode("ascii")
    changes = []

    def replace(old, new, count=1):
        nonlocal text
        if old == new or text.count(old) != count:
            raise ValueError(f"invalid P161 edit {old[:60]!r}")
        text = text.replace(old, new)
        changes.append((new, old, count))

    replace("module tb_p160_guarded_gzip128_tmem_retired", "module " + TOP)
    start = text.index("    input wire read_cmd_valid,")
    end = text.index("    output wire [71:0] bank2_read_raw,", start)
    replace(text[start:end],
"""    input wire auth_valid, auth_rsp_ready, cfg_terminal_allow,
    output wire auth_ready, auth_rsp_valid, auth_rsp_cfg_paid, dest_grant_live, grant_protocol_fault,
    input wire [31:0] auth_epoch,
    input wire [63:0] auth_base, auth_end,
    output wire [31:0] auth_rsp_epoch,
    output wire [7:0] auth_rsp_tag,
    output wire [1:0] auth_rsp_status, auth_rsp_cfg_status,
    input wire export_cmd_valid, export_rsp_ready, read_terminal_allow, write_terminal_allow,
    output wire export_cmd_ready, export_rsp_valid,
    input wire [31:0] export_cmd_epoch,
    input wire [7:0] export_cmd_desc_id, export_cmd_tag,
    input wire [63:0] export_cmd_dst,
    output wire [31:0] export_rsp_epoch,
    output wire [7:0] export_rsp_desc_id, export_rsp_tag,
    output wire [63:0] export_rsp_dst,
    output wire [2:0] export_rsp_status, export_rsp_write_status, export_rsp_ld_status,
    output wire [6:0] export_rsp_verified_bytes,
    output wire export_rsp_read_paid, export_rsp_ld_paid, export_rsp_ld_ecc_ce, export_rsp_ld_ecc_ue,
    output wire [1:0] export_rsp_read_status,
    output wire [7:0] export_rsp_ld_lane_mask,
    output wire export_rsp_write_paid, export_rsp_write_error, export_rsp_write_corrected,
    output wire export_busy, export_parked, export_protocol_fault,
    output wire read_cmd_valid, read_cmd_ready, read_rsp_valid, read_rsp_ready,
    output wire [31:0] read_cmd_epoch, read_rsp_epoch,
    output wire [7:0] read_cmd_desc_id, read_rsp_desc_id, read_rsp_ld_lane_mask,
    output wire [1:0] read_rsp_status,
    output wire [63:0] read_rsp_data [8],
    output wire read_rsp_ld_paid, read_rsp_ld_ecc_ce, read_rsp_ld_ecc_ue,
    output wire [2:0] read_rsp_ld_status,
    output wire watch_cfg_valid, watch_cfg_ready, watch_cfg_rsp_valid, watch_cfg_rsp_ready,
    output wire watch_client_valid, watch_client_ready, watch_client_rsp_valid, watch_client_rsp_ready,
    output wire [2:0] watch_client_rsp_status,
    output wire [24:0] watch_client_beat,
    output wire [63:0] watch_client_strobe,
    output wire [63:0] watch_client_data [8],

""")
    replace("write_rsp_st_status_t, read_rsp_ld_status_t;", "write_rsp_st_status_t, export_rsp_ld_status_t;")
    replace("    assign read_rsp_ld_status=read_rsp_ld_status_t;", "    assign export_rsp_ld_status=export_rsp_ld_status_t;")
    replace("    wire [1:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;",
            "    wire [2:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;")
    for tail in ("[1:0] guard_req_op, guard_rsp_op;", "[24:0] guard_req_beat;",
                 "[7:0] guard_req_tag, guard_rsp_tag;", "[511:0] guard_req_data, guard_rsp_data;",
                 "[63:0] guard_req_strobe;"):
        replace("    wire [1:0]" + tail, "    wire [2:0]" + tail)
    replace("    wire [1:0] guard_rsp_corrected, guard_rsp_error, guard_protocol_fault, phy_protocol_fault, refresh_overdue;",
            "    wire [2:0] guard_rsp_corrected, guard_rsp_error, guard_protocol_fault;\n"
            "    wire [1:0] phy_protocol_fault, refresh_overdue;")
    start = text.index("    wire [1:0] req_op [2], rsp_op [2];")
    end = text.index("    assign alloc_rsp_valid", start)
    old = text[start:end]
    replace(old, old.replace("[2]", "[3]").replace("c<2", "c<3"))
    replace("VX_hbm3e_guarded_top #(.CLIENTS(2)", "VX_hbm3e_guarded_top #(.CLIENTS(3)")
    replace("VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_retired u_dut",
            "VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export u_dut")
    start = text.index("        .read_cmd_valid, .read_cmd_ready, .read_cmd_epoch, .read_cmd_desc_id,")
    end = text.index("    );", start)
    replace(text[start:end],
"""        .retirement_busy, .retirement_parked, .retirement_protocol_fault,
        .auth_valid, .auth_ready, .auth_epoch, .auth_base, .auth_end, .cfg_terminal_allow,
        .auth_rsp_valid, .auth_rsp_ready, .auth_rsp_epoch, .auth_rsp_tag, .auth_rsp_status,
        .auth_rsp_cfg_paid, .auth_rsp_cfg_status, .dest_grant_live, .grant_protocol_fault,
        .export_cmd_valid, .export_cmd_ready, .export_cmd_epoch, .export_cmd_desc_id, .export_cmd_tag, .export_cmd_dst,
        .read_terminal_allow, .write_terminal_allow,
        .export_rsp_valid, .export_rsp_ready, .export_rsp_epoch, .export_rsp_desc_id, .export_rsp_tag, .export_rsp_dst,
        .export_rsp_status, .export_rsp_verified_bytes, .export_rsp_read_paid, .export_rsp_read_status,
        .export_rsp_ld_paid, .export_rsp_ld_status(export_rsp_ld_status_t), .export_rsp_ld_lane_mask,
        .export_rsp_ld_ecc_ce, .export_rsp_ld_ecc_ue, .export_rsp_write_paid, .export_rsp_write_status,
        .export_rsp_write_error, .export_rsp_write_corrected, .export_busy, .export_parked, .export_protocol_fault
""")
    replace("    // Passive endpoints only. No observer can supply readiness or payment.",
"""    assign {read_cmd_valid, read_cmd_ready, read_cmd_epoch, read_cmd_desc_id} =
        {u_dut.row_read_cmd_valid, u_dut.row_read_cmd_ready, u_dut.row_read_cmd_epoch, u_dut.row_read_cmd_desc_id};
    assign {read_rsp_valid, read_rsp_ready, read_rsp_epoch, read_rsp_desc_id, read_rsp_status} =
        {u_dut.row_read_rsp_valid, u_dut.row_read_rsp_ready, u_dut.row_read_rsp_epoch,
         u_dut.row_read_rsp_desc_id, u_dut.row_read_rsp_status};
    assign {read_rsp_ld_paid, read_rsp_ld_status, read_rsp_ld_lane_mask, read_rsp_ld_ecc_ce, read_rsp_ld_ecc_ue} =
        {u_dut.row_read_rsp_ld_paid, u_dut.row_read_rsp_ld_status, u_dut.row_read_rsp_ld_lane_mask,
         u_dut.row_read_rsp_ld_ecc_ce, u_dut.row_read_rsp_ld_ecc_ue};
    assign read_packed = u_dut.row_read_rsp_data;
    assign {watch_cfg_valid, watch_cfg_ready, watch_cfg_rsp_valid, watch_cfg_rsp_ready} =
        {u_dut.cfg_valid, u_dut.cfg_ready, u_dut.cfg_rsp_valid, u_dut.cfg_rsp_ready};
    assign {watch_client_valid, watch_client_ready, watch_client_rsp_valid, watch_client_rsp_ready} =
        {u_dut.client_req_valid, u_dut.client_req_ready, u_dut.client_rsp_valid, u_dut.client_rsp_ready};
    assign {watch_client_rsp_status, watch_client_beat, watch_client_strobe} =
        {u_dut.client_rsp_status, u_dut.client_req_beat, u_dut.client_req_strobe};

    // Passive endpoints only. No observer can supply readiness or payment.""")
    replace("        assign read_rsp_data[i]=read_packed[i];",
            "        assign read_rsp_data[i]=read_packed[i];\n"
            "        assign watch_client_data[i]=u_dut.client_req_data[64*i+:64];")
    # Preserve P160's stock hierarchy under one transparent optional wrapper.
    for scope in ("tile_", "u_import_compute."):
        anchor = "u_dut." + scope
        replace(anchor, "u_dut.u_local." + scope, text.count(anchor))
    back = text
    for changed, original, count in reversed(changes):
        if back.count(changed) != count:
            raise ValueError(f"lost reversible P161 anchor {changed[:60]!r}")
        back = back.replace(changed, original)
    if back.encode("ascii") != raw:
        raise ValueError("lost source-bound P160 identity")
    return text.encode("ascii")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    derived = project(args.source.read_bytes())
    with args.out.open("xb") as stream:
        stream.write(derived)
    print(sha256(derived).hexdigest())
