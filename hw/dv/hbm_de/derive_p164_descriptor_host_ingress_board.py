#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Mount the checked host ingress without changing P163's actual stock fixture."""
import argparse
from hashlib import sha256
from pathlib import Path

def one(s,old,new):
    if s.count(old)!=1: raise ValueError("unexpected P163 role: "+old[:75])
    return s.replace(old,new,1)
p=argparse.ArgumentParser(allow_abbrev=False)
p.add_argument("--source",type=Path,required=True)
p.add_argument("--out",type=Path,required=True)
a=p.parse_args()
raw=a.source.read_bytes()
if sha256(raw).hexdigest()!="15835e34193f29ec1652937954459909ef776477b7efca0c00b86819752c321e":
    raise ValueError("changed frozen P163 mount")
s=one(raw.decode(),"module tb_p163_descriptor_queue_top","module tb_p164_descriptor_host_ingress_top")
s=one(s,"    input wire reset,","""    input wire reset,
    input wire ingress_enabled,
    input wire ingress_ready_to_report,
    output wire ingress_report_valid,
    output wire [63:0] ingress_report_ticket,
    output wire [31:0] ingress_report_epoch,
    output wire [7:0] ingress_report_tag,
    output wire [3:0] ingress_report_status,
    output wire [1:0] ingress_report_meta_beats,
    output wire ingress_report_stage_paid,
    output wire ingress_staged_fire,
    output wire [63:0] ingress_staged_ticket,
    output wire [31:0] ingress_staged_epoch,
    output wire ingress_parked,
    output wire ingress_protocol_fault,

    output wire src_axi_arvalid,
    input wire src_axi_arready,
    output wire [63:0] src_axi_araddr,
    output wire [5:0] src_axi_arid,
    output wire [7:0] src_axi_arlen,
    output wire [2:0] src_axi_arsize,
    output wire [1:0] src_axi_arburst,
    input wire src_axi_rvalid,
    output wire src_axi_rready,
    input wire [511:0] src_axi_rdata,
    input wire [5:0] src_axi_rid,
    input wire [1:0] src_axi_rresp,
    input wire src_axi_rlast,""")
start=s.index("    assign incoming.tag = publish_tag;")
end=s.index("\n    assign rsp_publish_status",start)
s=s[:start]+"""    wire stage_in_valid, stage_in_ready;
    assign ingress_staged_fire = stage_in_valid && stage_in_ready;
    `UNUSED_VAR ({publish_rank, publish_elem_log2, publish_source_base, publish_shape,
                  publish_extent, publish_origin, publish_strides, publish_expected_bytes,
                  publish_oob_fill, publish_swizzle, publish_im2col, publish_batch,
                  publish_step, publish_dilation, publish_pad, publish_decompress,
                  publish_codec, publish_input_bytes})
    VX_dxa_v2_b2_descriptor_host_ingress #(
        .META_BASE(32'h8000), .AXI_ID_WIDTH(6), .AXI_ID(6'h19)
    ) u_ingress (
        .clk, .reset, .protected_enable(ingress_enabled && trusted_profile_enabled),
        .stop_new, .queue_parked, .queue_staged_tail(staged_tail), .queue_slot_live(slot_live),
        .ingest_valid(publish_valid), .ingest_ready(publish_ready),
        .ingest_ticket(stage_ticket), .ingest_epoch(stage_epoch), .ingest_tag(publish_tag),
        .staged_valid(stage_in_valid), .staged_ready(stage_in_ready),
        .staged_ticket(ingress_staged_ticket), .staged_epoch(ingress_staged_epoch), .staged_desc(incoming),
        .ingest_rsp_valid(ingress_report_valid), .ingest_rsp_ready(ingress_ready_to_report),
        .ingest_rsp_ticket(ingress_report_ticket), .ingest_rsp_epoch(ingress_report_epoch),
        .ingest_rsp_tag(ingress_report_tag), .ingest_rsp_status(ingress_report_status),
        .ingest_rsp_meta_beats(ingress_report_meta_beats), .ingest_rsp_stage_paid(ingress_report_stage_paid),
        .ingress_parked, .ingress_protocol_fault,
        .axi_arvalid(src_axi_arvalid), .axi_arready(src_axi_arready), .axi_araddr(src_axi_araddr),
        .axi_arid(src_axi_arid), .axi_arlen(src_axi_arlen), .axi_arsize(src_axi_arsize),
        .axi_arburst(src_axi_arburst), .axi_rvalid(src_axi_rvalid), .axi_rready(src_axi_rready),
        .axi_rdata(src_axi_rdata), .axi_rid(src_axi_rid), .axi_rresp(src_axi_rresp), .axi_rlast(src_axi_rlast)
    );"""+s[end:]
s=one(s,"        .stage_valid(publish_valid), .stage_ready(publish_ready), .stage_ticket, .stage_epoch,",
      "        .stage_valid(stage_in_valid), .stage_ready(stage_in_ready),\n        .stage_ticket(ingress_staged_ticket), .stage_epoch(ingress_staged_epoch),")
s=one(s,".clk, .reset, .trusted_profile_enabled, .stop_new, .axil,",
      ".clk, .reset, .trusted_profile_enabled, .stop_new(stop_new || ingress_protocol_fault), .axil,")
start=s.index("    wire stage_in_valid, stage_in_ready;")
end=s.index("    assign rsp_publish_status",start)
s=s[:start]+"""    assign ingress_staged_fire = u_host.stage_in_valid && u_host.stage_in_ready;
    assign ingress_staged_ticket = u_host.stage_in_ticket;
    assign ingress_staged_epoch = u_host.stage_in_epoch;
    `UNUSED_VAR ({publish_rank, publish_elem_log2, publish_source_base, publish_shape,
                  publish_extent, publish_origin, publish_strides, publish_expected_bytes,
                  publish_oob_fill, publish_swizzle, publish_im2col, publish_batch,
                  publish_step, publish_dilation, publish_pad, publish_decompress,
                  publish_codec, publish_input_bytes})
"""+s[end:]
s=one(s,"    stage_desc_t incoming;\n","")
s=one(s,"    VX_dxa_v2_b2_guarded_descriptor_queue #(.DE_HISTORY_BYTES(512)) u_queue (",
      "    VX_dxa_v2_b2_host_descriptor_queue #(.DE_HISTORY_BYTES(512), .HOST_ID(6'h19)) u_host (")
s=one(s,".clk, .reset, .trusted_profile_enabled, .stop_new(stop_new || ingress_protocol_fault), .axil, .completion_axi(cmp_axi),",
      ".clk, .reset, .trusted_profile_enabled, .ingress_enabled, .stop_new, .axil, .completion_axi(cmp_axi),")
s=one(s,"""        .stage_valid(stage_in_valid), .stage_ready(stage_in_ready),
        .stage_ticket(ingress_staged_ticket), .stage_epoch(ingress_staged_epoch),
        .stage_desc(incoming), .host_valid(rsp_valid),""",
      """        .ingest_valid(publish_valid), .ingest_ready(publish_ready), .ingest_ticket(stage_ticket),
        .ingest_epoch(stage_epoch), .ingest_tag(publish_tag),
        .ingest_rsp_valid(ingress_report_valid), .ingest_rsp_ready(ingress_ready_to_report),
        .ingest_rsp_ticket(ingress_report_ticket), .ingest_rsp_epoch(ingress_report_epoch),
        .ingest_rsp_tag(ingress_report_tag), .ingest_rsp_status(ingress_report_status),
        .ingest_rsp_meta_beats(ingress_report_meta_beats), .ingest_rsp_stage_paid(ingress_report_stage_paid),
        .ingress_parked, .ingress_protocol_fault,
        .axi_arvalid(src_axi_arvalid), .axi_arready(src_axi_arready), .axi_araddr(src_axi_araddr),
        .axi_arid(src_axi_arid), .axi_arlen(src_axi_arlen), .axi_arsize(src_axi_arsize),
        .axi_arburst(src_axi_arburst), .axi_rvalid(src_axi_rvalid), .axi_rready(src_axi_rready),
        .axi_rdata(src_axi_rdata), .axi_rid(src_axi_rid), .axi_rresp(src_axi_rresp), .axi_rlast(src_axi_rlast),
        .host_valid(rsp_valid),""")
s=s.replace("u_queue.","u_host.queue.")
with a.out.open("x") as f:f.write(s)
