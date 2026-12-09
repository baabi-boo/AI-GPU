#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the trusted transport in front of the exact P165 stock mounted top."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import re

cli=ArgumentParser(allow_abbrev=False)
cli.add_argument("--source",type=Path,required=True)
cli.add_argument("--out",type=Path,required=True)
a=cli.parse_args()
raw=a.source.read_bytes()
if sha256(raw).hexdigest()!="65f0456a19086e3404bd46c762ce1da51b72a6a1811358c334d3130b38408519":
    raise ValueError("P165 board no longer matches exact measured bytes")
s=raw.decode("ascii")

def replace(old,new):
    global s
    if s.count(old)!=1:raise ValueError("missing exact P165 anchor "+repr(old[:100]))
    s=s.replace(old,new,1)

replace("module tb_p165_banked_descriptor_queue_top","module tb_p168_guarded_host_transport_top")
replace("    import VX_dxa_v2_b2_descriptor_queue_pkg::*;",
        "    import VX_dxa_v2_b2_descriptor_queue_pkg::*;\n    import VX_dxa_v2_b2_guarded_transport_pkg::*;")
for port in ("boot_valid","boot_epoch","seed_valid","seed_epoch","seed_index","seed_data","boot_rsp_ready",
             "publish_valid","stage_ticket","stage_epoch","publish_tag","ingress_ready_to_report","rsp_ready",
             "ax_awvalid","ax_awaddr","ax_wvalid","ax_wdata","ax_wstrb","ax_bready","ax_arvalid","ax_araddr","ax_rready"):
    s,n=re.subn(r"(?m)^    input wire( \[[0-9:]+\])? "+port+r",$",
                lambda m:"    output wire"+(m[1] or "")+" "+port+",",s)
    if n!=1:raise ValueError("upstream port unexpectedly changed "+port)

replace("    input wire reset,\n",'''    input wire reset,
    input wire tr_enabled,
    input wire tr_cmd_valid,
    output wire tr_cmd_ready,
    input wire [2:0] tr_cmd_kind,
    input wire [15:0] tr_cmd_token,
    input wire [63:0] tr_cmd_ticket,
    input wire [31:0] tr_cmd_epoch,
    input wire [7:0] tr_cmd_tag,
    input wire [2:0] tr_cmd_index,
    input wire [511:0] tr_cmd_data,
    output wire tr_disposition_valid,
    input wire tr_disposition_ready,
    output wire [1:0] tr_disposition_status,
    output wire [2:0] tr_disposition_kind,
    output wire [15:0] tr_disposition_token,
    output wire tr_init_valid,
    input wire tr_init_ready,
    output wire [15:0] tr_init_token,
    output wire [3:0] tr_init_mask,
    output wire [1:0] tr_init_bresp,
    output wire tr_init_interrupted,

    output wire tr_boot_valid,
    input wire tr_boot_ready,
    output wire [15:0] tr_boot_token,
    output wire [31:0] tr_boot_epoch,
    output wire [3:0] tr_boot_status,
    output wire [3:0] tr_boot_mask,
    output wire tr_boot_wr_cfg,
    output wire tr_boot_rd_cfg,
    output wire tr_ingest_valid,
    input wire tr_ingest_ready,
    output wire [15:0] tr_ingest_token,
    output wire [63:0] tr_ingest_ticket,
    output wire [31:0] tr_ingest_epoch,
    output wire [7:0] tr_ingest_tag,
    output wire [3:0] tr_ingest_status,
    output wire [1:0] tr_ingest_beats,
    output wire tr_ingest_stage_paid,
    output wire tr_post_valid,
    input wire tr_post_ready,
    output wire [15:0] tr_post_token,
    output wire tr_post_hi,
    output wire [1:0] tr_post_bresp,
    output wire tr_completion_valid,
    input wire tr_completion_ready,
    output wire [63:0] tr_completion_ticket,
    output wire [31:0] tr_completion_epoch,
    output wire [7:0] tr_completion_tag,
    output wire tr_completion_success,
    output wire [1:0] tr_completion_b0,
    output wire [1:0] tr_completion_b1,
    output wire tr_completion_payload_exact,
    output wire tr_parked,
    output wire tr_fault,
    input wire tr_let_aw,
    input wire tr_let_w,
    output wire tr_aw_offer,
    output wire tr_w_offer,
''')
entry=s.index("    assign axil.awvalid = ax_awvalid;")
stop=s.index("    assign ax_rresp = axil.rresp;",entry)+len("    assign ax_rresp = axil.rresp;")
s=s[:entry]+'''    // Symmetric test-only channel stalls; neither side sees a false take.
    VX_cp_axil_s_if #(.ADDR_W(16)) tr_axil();
    assign axil.awvalid = tr_axil.awvalid && tr_let_aw;
    assign tr_axil.awready = axil.awready && tr_let_aw;
    assign axil.awaddr = tr_axil.awaddr;
    assign axil.wvalid = tr_axil.wvalid && tr_let_w;
    assign tr_axil.wready = axil.wready && tr_let_w;
    assign axil.wdata = tr_axil.wdata;
    assign axil.wstrb = tr_axil.wstrb;
    assign axil.bready = tr_axil.bready;
    assign tr_axil.bvalid = axil.bvalid;
    assign tr_axil.bresp = axil.bresp;
    assign axil.arvalid = tr_axil.arvalid;
    assign axil.araddr = tr_axil.araddr;
    assign axil.rready = tr_axil.rready;
    assign tr_axil.arready = axil.arready;
    assign tr_axil.rvalid = axil.rvalid;
    assign tr_axil.rdata = axil.rdata;
    assign tr_axil.rresp = axil.rresp;

    assign tr_aw_offer = tr_axil.awvalid;
    assign tr_w_offer = tr_axil.wvalid;
    assign ax_awvalid = axil.awvalid;
    assign ax_awaddr = axil.awaddr;
    assign ax_awready = axil.awready;
    assign ax_wvalid = axil.wvalid;
    assign ax_wready = axil.wready;
    assign ax_wdata = axil.wdata;
    assign ax_wstrb = axil.wstrb;
    assign ax_bvalid = axil.bvalid;
    assign ax_bready = axil.bready;
    assign ax_bresp = axil.bresp;
    assign ax_arvalid = axil.arvalid;
    assign ax_arready = axil.arready;
    assign ax_araddr = axil.araddr;
    assign ax_rvalid = axil.rvalid;
    assign ax_rready = axil.rready;
    assign ax_rdata = axil.rdata;
    assign ax_rresp = axil.rresp;
'''+s[stop:]

anchor="    VX_dxa_v2_b2_banked_descriptor_queue #("
if s.count(anchor)!=1:raise ValueError("stock P165 product mount not found")
transport='''    command_t tr_command;
    disposition_t tr_disposition;
    initialization_receipt_t tr_initialization;
    boot_receipt_t tr_boot;
    ingest_receipt_t tr_ingest;
    post_receipt_t tr_post;
    completion_header_t tr_lower_completion, tr_completion;
    service_report_t tr_completion_service;
    assign tr_command = {tr_cmd_kind,tr_cmd_token,tr_cmd_ticket,tr_cmd_epoch,
                         tr_cmd_tag,tr_cmd_index,tr_cmd_data};
    assign {tr_disposition_status,tr_disposition_kind,tr_disposition_token} = tr_disposition;
    assign {tr_init_token,tr_init_mask,tr_init_bresp,tr_init_interrupted} = tr_initialization;
    assign {tr_boot_token,tr_boot_epoch,tr_boot_status,tr_boot_mask,tr_boot_wr_cfg,tr_boot_rd_cfg} = tr_boot;
    assign {tr_ingest_token,tr_ingest_ticket,tr_ingest_epoch,tr_ingest_tag,tr_ingest_status,
            tr_ingest_beats,tr_ingest_stage_paid} = tr_ingest;
    assign {tr_post_token,tr_post_hi,tr_post_bresp} = tr_post;
    assign tr_lower_completion = {host_ticket,host_epoch,rsp_tag,host_success,host_first_bresp,host_second_bresp};
    assign {tr_completion_ticket,tr_completion_epoch,tr_completion_tag,tr_completion_success,
            tr_completion_b0,tr_completion_b1} = tr_completion;
    assign tr_completion_payload_exact = (tr_completion_service === report);

    VX_dxa_v2_b2_guarded_host_transport tr (
        .clk, .reset, .trusted_enable(tr_enabled), .stop_new,
        .command_valid(tr_cmd_valid), .command_ready(tr_cmd_ready), .command(tr_command),
        .disposition_valid(tr_disposition_valid), .disposition_ready(tr_disposition_ready),
        .disposition(tr_disposition), .initialization_valid(tr_init_valid),
        .initialization_ready(tr_init_ready), .initialization(tr_initialization),
        .boot_result_valid(tr_boot_valid), .boot_result_ready(tr_boot_ready), .boot_result(tr_boot),
        .ingest_result_valid(tr_ingest_valid), .ingest_result_ready(tr_ingest_ready), .ingest_result(tr_ingest),
        .post_result_valid(tr_post_valid), .post_result_ready(tr_post_ready), .post_result(tr_post),
        .completion_valid(tr_completion_valid), .completion_ready(tr_completion_ready),
        .completion(tr_completion), .completion_service(tr_completion_service),
        .boot_valid, .boot_ready, .boot_epoch, .seed_valid, .seed_ready, .seed_epoch, .seed_index, .seed_data,
        .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_epoch, .boot_rsp_status, .boot_rsp_paid_mask,
        .boot_rsp_write_cfg_paid, .boot_rsp_read_cfg_paid, .metadata_activated,
        .ingest_valid(publish_valid), .ingest_ready(publish_ready), .ingest_ticket(stage_ticket),
        .ingest_epoch(stage_epoch), .ingest_tag(publish_tag),
        .ingest_rsp_valid(ingress_report_valid), .ingest_rsp_ready(ingress_ready_to_report),
        .ingest_rsp_ticket(ingress_report_ticket), .ingest_rsp_epoch(ingress_report_epoch),
        .ingest_rsp_tag(ingress_report_tag), .ingest_rsp_status(ingress_report_status),
        .ingest_rsp_meta_beats(ingress_report_meta_beats), .ingest_rsp_stage_paid(ingress_report_stage_paid),
        .host_valid(rsp_valid), .host_ready(rsp_ready), .host(tr_lower_completion), .host_service(report),
        .axil(tr_axil), .parked(tr_parked), .protocol_fault(tr_fault)
    );

'''
s=s.replace(anchor,transport+anchor,1)
with a.out.open("x",encoding="ascii") as f:
    f.write(s)
