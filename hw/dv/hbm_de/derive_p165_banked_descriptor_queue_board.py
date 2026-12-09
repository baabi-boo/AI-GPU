#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount only the metadata source on banked media; preserve P164's real device back end."""
from hashlib import sha256
from pathlib import Path
import argparse

def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f"unexpected exact P164 role {a[:100]}")
    return s.replace(a,b,1)

cli=argparse.ArgumentParser(allow_abbrev=False)
cli.add_argument("--source",type=Path,required=True)
cli.add_argument("--out",type=Path,required=True)
a=cli.parse_args()
raw=a.source.read_bytes()
if sha256(raw).hexdigest()!="7e6864730bbdbfe3bf0aa013bae9029fd5ae1115d4b3caa949e0ef5e87cdad6a":
    raise ValueError("changed actual parent P164 mount")
s=once(raw.decode(),"module tb_p164_descriptor_host_ingress_top","module tb_p165_banked_descriptor_queue_top")
s=once(s,"    input wire reset,","""    input wire reset,
    input wire boot_valid,
    output wire boot_ready,
    input wire [31:0] boot_epoch,
    input wire seed_valid,
    output wire seed_ready,
    input wire [31:0] seed_epoch,
    input wire [2:0] seed_index,
    input wire [511:0] seed_data,
    output wire boot_rsp_valid,
    input wire boot_rsp_ready,
    output wire [31:0] boot_rsp_epoch,
    output wire [3:0] boot_rsp_status,
    output wire [3:0] boot_rsp_paid_mask,
    output wire boot_rsp_write_cfg_paid,
    output wire boot_rsp_read_cfg_paid,
    output wire metadata_activated,
    output wire metadata_busy,
    output wire metadata_parked,
    output wire metadata_protocol_fault,
    output wire metadata_wr_cfg_fire,
    output wire metadata_wr_cfg_paid,
    output wire metadata_rd_cfg_fire,
    output wire metadata_rd_cfg_paid,
    output wire metadata_seed_req_fire,
    output wire metadata_seed_rsp_fire,
    output wire metadata_read_window_open,
    output wire [3:0] metadata_native_fire,
    output wire [3:0] metadata_native_write,
    output wire [23:0] metadata_native_beat [4],
    output wire [3:0] metadata_native_rsp_fire,
    output wire [3:0] metadata_native_rsp_error,
    output wire [3:0] metadata_phy_cmd_valid,
    input wire [3:0] metadata_phy_cmd_ready,
    output wire [2:0] metadata_phy_cmd_op [4],
    output wire [2:0] metadata_phy_cmd_bank [4],
    output wire [14:0] metadata_phy_cmd_row [4],
    output wire [5:0] metadata_phy_cmd_col [4],
    output wire [5:0] metadata_phy_cmd_token [4],
    output wire [575:0] metadata_phy_cmd_wcode [4],
    input wire [3:0] metadata_phy_cpl_valid,
    output wire [3:0] metadata_phy_cpl_ready,
    input wire [5:0] metadata_phy_cpl_token [4],
    input wire [575:0] metadata_phy_cpl_rcode [4],
    input wire [3:0] metadata_phy_cpl_error,
    output wire [3:0] metadata_refresh_overdue,""")
s=once(s,"VX_dxa_v2_b2_host_descriptor_queue #(.DE_HISTORY_BYTES(512), .HOST_ID(6'h19)) u_host (",
       "VX_dxa_v2_b2_banked_descriptor_queue #(.DE_HISTORY_BYTES(512), .HOST_ID(6'h19)) u_banked (")
s=once(s,"""        .axi_arvalid(src_axi_arvalid), .axi_arready(src_axi_arready), .axi_araddr(src_axi_araddr),
        .axi_arid(src_axi_arid), .axi_arlen(src_axi_arlen), .axi_arsize(src_axi_arsize),
        .axi_arburst(src_axi_arburst), .axi_rvalid(src_axi_rvalid), .axi_rready(src_axi_rready),
        .axi_rdata(src_axi_rdata), .axi_rid(src_axi_rid), .axi_rresp(src_axi_rresp), .axi_rlast(src_axi_rlast),""",
       """        .boot_valid, .boot_ready, .boot_epoch, .seed_valid, .seed_ready, .seed_epoch, .seed_index, .seed_data,
        .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_epoch, .boot_rsp_status, .boot_rsp_paid_mask,
        .boot_rsp_write_cfg_paid, .boot_rsp_read_cfg_paid, .metadata_activated, .metadata_busy, .metadata_parked,
        .metadata_protocol_fault, .metadata_phy_cmd_valid, .metadata_phy_cmd_ready, .metadata_phy_cmd_op,
        .metadata_phy_cmd_bank, .metadata_phy_cmd_row, .metadata_phy_cmd_col, .metadata_phy_cmd_token,
        .metadata_phy_cmd_wcode, .metadata_phy_cpl_valid, .metadata_phy_cpl_ready, .metadata_phy_cpl_token,
        .metadata_phy_cpl_rcode, .metadata_phy_cpl_error, .metadata_refresh_overdue,""")
# Remove fixture-side drive of stock signals. The same pins remain only as
# exposed observations; the derived driver may not set any of these.
for pin in ("arready","rvalid","rdata","rid","rresp","rlast"):
    old="    input wire "
    cmd=[line for line in s.splitlines() if line.startswith(old) and f" src_axi_{pin}," in line]
    if len(cmd)!=1: raise ValueError(f"unexpected AXI source pin dir: {pin}")
    s=once(s,cmd[0],cmd[0].replace("input wire","output wire",1))
s=s.replace("u_host.","u_banked.host.")
marker="    assign actual_dispatch_ticket = u_banked.host.queue.dispatch_ticket;"
t="".join(f"    assign src_axi_{name} = u_banked.axi_{name};\n" for name in (
    "arvalid","arready","araddr","arid","arlen","arsize","arburst","rvalid","rready","rdata","rid","rresp","rlast"))
s=once(s,marker,t+"""    assign metadata_wr_cfg_fire = u_banked.wr_cfg_valid && u_banked.wr_cfg_ready;
    assign metadata_wr_cfg_paid = u_banked.wr_cfg_rsp_valid && u_banked.wr_cfg_rsp_ready;
    assign metadata_rd_cfg_fire = u_banked.rd_cfg_valid && u_banked.rd_cfg_ready;
    assign metadata_rd_cfg_paid = u_banked.rd_cfg_rsp_valid && u_banked.rd_cfg_rsp_ready;
    assign metadata_seed_req_fire = u_banked.wr_req_valid && u_banked.wr_req_ready;
    assign metadata_seed_rsp_fire = u_banked.wr_rsp_valid && u_banked.wr_rsp_ready;
    assign metadata_read_window_open = u_banked.read_window_open;
    for (genvar l=0; l<4; ++l) begin : g_meta_obs
        assign metadata_native_fire[l] = u_banked.meta.backing.g_lane[l].u_guarded.native_req_valid
            && u_banked.meta.backing.g_lane[l].u_guarded.native_req_ready;
        assign metadata_native_write[l] = u_banked.meta.backing.g_lane[l].u_guarded.native_req_write;
        assign metadata_native_beat[l] = u_banked.meta.backing.g_lane[l].u_guarded.native_req_beat;
        assign metadata_native_rsp_fire[l] = u_banked.meta.backing.g_lane[l].u_guarded.native_rsp_valid
            && u_banked.meta.backing.g_lane[l].u_guarded.native_rsp_ready;
        assign metadata_native_rsp_error[l] = u_banked.meta.backing.g_lane[l].u_guarded.native_rsp_error;
    end
"""+marker)
with a.out.open("x") as f:f.write(s)
