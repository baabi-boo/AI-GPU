#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extend only the exact configured P161 board with one same-backend client."""
import argparse
from hashlib import sha256
from pathlib import Path

PIN = "7c796dbe0e05f5cb3839e00b8f8cb5a3ddd9f824b1515ac898ca8abf2da40278"
TOP = "tb_p162_guarded_gzip128_tmem_verify"

def project(raw):
    if sha256(raw).hexdigest()!=PIN:
        raise ValueError("not the exact P161 guarded export board")
    text=raw.decode("ascii")
    edits=[]

    def edit(old,new,count=1):
        nonlocal text
        if old==new or text.count(old)!=count:
            raise ValueError(f"unexpected board anchor {old[:60]!r}")
        text=text.replace(old,new)
        edits.append((new,old,count))

    edit("module tb_p161_guarded_gzip128_tmem_export", "module "+TOP)
    port="    output wire [71:0] bank2_read_raw, bank2_read_decoder,"
    edit(port, """    input wire verify_cmd_valid, verify_rsp_ready, verify_cfg_allow, verify_data_allow,
    input wire [31:0] verify_cmd_epoch,
    input wire [7:0] verify_cmd_desc_id, verify_cmd_export_tag, verify_cmd_tag,
    input wire [63:0] verify_cmd_dst,
    output wire verify_cmd_ready, verify_rsp_valid, verify_fault, verify_busy, verify_parked,
    output wire [31:0] verify_rsp_epoch,
    output wire [7:0] verify_rsp_desc_id, verify_rsp_export_tag, verify_rsp_tag,
    output wire [63:0] verify_rsp_dst,
    output wire [2:0] verify_rsp_status, verify_rsp_read_status,
    output wire [6:0] verify_rsp_verified_bytes,
    output wire verify_rsp_cfg_paid, verify_rsp_read_paid, verify_rsp_read_error, verify_rsp_read_corrected,
    output wire [1:0] verify_rsp_cfg_status,
    output wire verify_mon_cfg_valid, verify_mon_cfg_ready, verify_mon_cfg_rsp_valid, verify_mon_cfg_rsp_ready,
    output wire verify_mon_guard_valid, verify_mon_guard_ready, verify_mon_guard_rsp_valid, verify_mon_guard_rsp_ready,
    output wire [1:0] verify_mon_guard_op,
    output wire [24:0] verify_mon_guard_beat,
    output wire [63:0] verify_mon_guard_strobe,
    output wire verify_mon_client_rsp_valid, verify_mon_client_rsp_ready,

"""+port)
    for tail in (" guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready;",
                 "[1:0] guard_req_op, guard_rsp_op;", "[24:0] guard_req_beat;",
                 "[7:0] guard_req_tag, guard_rsp_tag;", "[511:0] guard_req_data, guard_rsp_data;",
                 "[63:0] guard_req_strobe;"):
        edit("    wire [2:0]"+tail, "    wire [3:0]"+tail)
    edit("    wire [2:0] guard_rsp_corrected, guard_rsp_error, guard_protocol_fault;",
         "    wire [3:0] guard_rsp_corrected, guard_rsp_error;\n    wire [2:0] guard_protocol_fault;")
    i=text.index("    wire [1:0] req_op [3], rsp_op [3];")
    j=text.index("    assign alloc_rsp_valid",i)
    old=text[i:j]
    edit(old,old.replace("[3]","[4]").replace("c<3","c<4"))
    edit("VX_hbm3e_guarded_top #(.CLIENTS(3)","VX_hbm3e_guarded_top #(.CLIENTS(4)")
    i=text.index("    VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export u_dut")
    j=text.index("    assign tile_valid=",i)
    old=text[i:j]
    changed=old
    for n in ("guard_req_valid","guard_req_ready","guard_req_op","guard_req_beat","guard_req_tag",
              "guard_req_data","guard_req_strobe","guard_rsp_valid","guard_rsp_ready","guard_rsp_op",
              "guard_rsp_tag","guard_rsp_data","guard_rsp_corrected","guard_rsp_error","guard_protocol_fault"):
        a="."+n+","
        assert changed.count(a)==1
        changed=changed.replace(a,"."+n+"("+n+"[2:0]),")
    edit(old,changed)
    c="    assign tile_valid=u_dut.u_local.tile_valid;"
    edit(c,"""    VX_dxa_v2_guarded_kpair_result_verify u_verify (
        .clk, .reset, .old_transport_fault(model_fault || import_protocol_fault || compute_protocol_fault
            || retirement_protocol_fault || grant_protocol_fault || export_protocol_fault),
        .p161_auth_valid(auth_valid), .p161_auth_ready(auth_ready),
        .p161_auth_epoch(auth_epoch), .p161_auth_base(auth_base), .p161_auth_end(auth_end),
        .p161_auth_rsp_valid(auth_rsp_valid), .p161_auth_rsp_ready(auth_rsp_ready),
        .p161_auth_rsp_epoch(auth_rsp_epoch), .p161_auth_rsp_tag(auth_rsp_tag), .p161_auth_rsp_status(auth_rsp_status),
        .p161_auth_rsp_cfg_paid(auth_rsp_cfg_paid), .p161_auth_rsp_cfg_status(auth_rsp_cfg_status),
        .p161_dest_grant_live(dest_grant_live),
        .p161_export_cmd_valid(export_cmd_valid), .p161_export_cmd_ready(export_cmd_ready),
        .p161_export_cmd_epoch(export_cmd_epoch), .p161_export_cmd_desc_id(export_cmd_desc_id),
        .p161_export_cmd_tag(export_cmd_tag), .p161_export_cmd_dst(export_cmd_dst),
        .p161_export_rsp_valid(export_rsp_valid), .p161_export_rsp_ready(export_rsp_ready),
        .p161_export_rsp_epoch(export_rsp_epoch), .p161_export_rsp_desc_id(export_rsp_desc_id),
        .p161_export_rsp_tag(export_rsp_tag), .p161_export_rsp_dst(export_rsp_dst), .p161_export_rsp_status(export_rsp_status),
        .p161_export_rsp_verified_bytes(export_rsp_verified_bytes),
        .p161_export_rsp_read_paid(export_rsp_read_paid), .p161_export_rsp_read_status(export_rsp_read_status),
        .p161_export_rsp_ld_paid(export_rsp_ld_paid), .p161_export_rsp_ld_status(export_rsp_ld_status_t),
        .p161_export_rsp_ld_lane_mask(export_rsp_ld_lane_mask), .p161_export_rsp_ld_ecc_ce(export_rsp_ld_ecc_ce),
        .p161_export_rsp_ld_ecc_ue(export_rsp_ld_ecc_ue), .p161_export_rsp_write_paid(export_rsp_write_paid),
        .p161_export_rsp_write_status(export_rsp_write_status), .p161_export_rsp_write_error(export_rsp_write_error),
        .p161_export_rsp_write_corrected(export_rsp_write_corrected),
        .p161_guard_req_valid(guard_req_valid[2]), .p161_guard_req_ready(guard_req_ready[2]),
        .p161_guard_req_op(guard_req_op[2]), .p161_guard_req_beat(guard_req_beat[2]), .p161_guard_req_tag(guard_req_tag[2]),
        .p161_guard_req_data(guard_req_data[2]), .p161_guard_req_strobe(guard_req_strobe[2]),
        .p161_guard_rsp_valid(guard_rsp_valid[2]), .p161_guard_rsp_ready(guard_rsp_ready[2]),
        .p161_guard_rsp_op(guard_rsp_op[2]), .p161_guard_rsp_tag(guard_rsp_tag[2]), .p161_guard_rsp_data(guard_rsp_data[2]),
        .p161_guard_rsp_corrected(guard_rsp_corrected[2]), .p161_guard_rsp_error(guard_rsp_error[2]),
        .verify_cmd_valid, .verify_cmd_ready, .verify_cmd_epoch, .verify_cmd_desc_id, .verify_cmd_export_tag,
        .verify_cmd_tag, .verify_cmd_dst,
        .cfg_terminal_allow(verify_cfg_allow), .read_terminal_allow(verify_data_allow),
        .verify_rsp_valid, .verify_rsp_ready, .verify_rsp_epoch, .verify_rsp_desc_id,
        .verify_rsp_export_tag, .verify_rsp_tag, .verify_rsp_dst, .verify_rsp_status, .verify_rsp_verified_bytes,
        .verify_rsp_cfg_paid, .verify_rsp_cfg_status, .verify_rsp_read_paid, .verify_rsp_read_status,
        .verify_rsp_read_error, .verify_rsp_read_corrected,
        .busy(verify_busy), .parked(verify_parked), .protocol_fault(verify_fault),
        .guard_req_valid(guard_req_valid[3]), .guard_req_ready(guard_req_ready[3]),
        .guard_req_op(guard_req_op[3]), .guard_req_beat(guard_req_beat[3]), .guard_req_tag(guard_req_tag[3]),
        .guard_req_data(guard_req_data[3]), .guard_req_strobe(guard_req_strobe[3]),
        .guard_rsp_valid(guard_rsp_valid[3]), .guard_rsp_ready(guard_rsp_ready[3]),
        .guard_rsp_op(guard_rsp_op[3]), .guard_rsp_tag(guard_rsp_tag[3]), .guard_rsp_data(guard_rsp_data[3]),
        .guard_rsp_corrected(guard_rsp_corrected[3]), .guard_rsp_error(guard_rsp_error[3])
    );
    assign {verify_mon_cfg_valid, verify_mon_cfg_ready, verify_mon_cfg_rsp_valid, verify_mon_cfg_rsp_ready} =
        {u_verify.cfg_valid, u_verify.cfg_ready, u_verify.cfg_rsp_valid, u_verify.cfg_rsp_ready};
    assign {verify_mon_guard_valid, verify_mon_guard_ready, verify_mon_guard_rsp_valid, verify_mon_guard_rsp_ready} =
        {guard_req_valid[3], guard_req_ready[3], guard_rsp_valid[3], guard_rsp_ready[3]};
    assign {verify_mon_guard_op, verify_mon_guard_beat, verify_mon_guard_strobe} =
        {guard_req_op[3], guard_req_beat[3], guard_req_strobe[3]};
    assign {verify_mon_client_rsp_valid, verify_mon_client_rsp_ready} =
        {u_verify.client_rsp_valid, u_verify.client_rsp_ready};

"""+c)
    # Prevent a combinational self-reference from folding the new companion
    # fault into its own old-source diagnosis and leave P161 passthrough intact.
    back=text
    for new,old,count in reversed(edits):
        if back.count(new)!=count: raise ValueError("nonreversible board change")
        back=back.replace(new,old)
    if back.encode("ascii")!=raw: raise ValueError("could not reproduce exact stored P161 board")
    return text.encode("ascii")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    got=project(a.source.read_bytes())
    with a.out.open("xb") as f:f.write(got)
    print(sha256(got).hexdigest())
