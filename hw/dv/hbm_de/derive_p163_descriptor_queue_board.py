#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the original stock P34 media, CTA and LSU observation board."""
from hashlib import sha256
from pathlib import Path
import argparse
import re

def replace(s,a,b):
    if s.count(a)!=1: raise ValueError(f"unexpected stock role {a[:80]!r}")
    return s.replace(a,b,1)

PINS = "8c5f09922d6008c80252622cf3a094327f21301b00e553a80c7e426d1b2762ac"
parser=argparse.ArgumentParser(allow_abbrev=False)
parser.add_argument("--source",type=Path,required=True)
parser.add_argument("--package",type=Path,required=True)
parser.add_argument("--out",type=Path,required=True)
args=parser.parse_args()
raw=args.source.read_bytes()
if sha256(raw).hexdigest()!=PINS: raise ValueError("unexpected parent mounted P34 board")
s=replace(raw.decode(),"module tb_dxa_v2_guarded_descriptor_service_top","module tb_p163_descriptor_queue_top")
s=replace(s,"    import VX_gpu_pkg::*;","    import VX_gpu_pkg::*;\n    import VX_dxa_v2_b2_descriptor_queue_pkg::*;")
s=replace(s,"    input wire reset,","""    input wire reset,
    input wire trusted_profile_enabled,
    input wire stop_new,
    input wire [63:0] stage_ticket,
    input wire [31:0] stage_epoch,
    input wire ax_awvalid,
    output wire ax_awready,
    input wire [15:0] ax_awaddr,
    input wire ax_wvalid,
    output wire ax_wready,
    input wire [31:0] ax_wdata,
    input wire [3:0] ax_wstrb,
    output wire ax_bvalid,
    input wire ax_bready,
    output wire [1:0] ax_bresp,
    input wire ax_arvalid,
    output wire ax_arready,
    input wire [15:0] ax_araddr,
    output wire ax_rvalid,
    input wire ax_rready,
    output wire [31:0] ax_rdata,
    output wire [1:0] ax_rresp,

    output wire cmp_awvalid,
    input wire cmp_awready,
    output wire [63:0] cmp_awaddr,
    output wire [5:0] cmp_awid,
    output wire [7:0] cmp_awlen,
    output wire [2:0] cmp_awsize,
    output wire [1:0] cmp_awburst,
    output wire cmp_wvalid,
    input wire cmp_wready,
    output wire [511:0] cmp_wdata,
    output wire [63:0] cmp_wstrb,
    output wire cmp_wlast,
    input wire cmp_bvalid,
    output wire cmp_bready,
    input wire [5:0] cmp_bid,
    input wire [1:0] cmp_bresp,

    output wire [63:0] host_ticket,
    output wire [31:0] host_epoch,
    output wire host_success,
    output wire [1:0] host_first_bresp,
    output wire [1:0] host_second_bresp,
    output wire [63:0] staged_tail,
    output wire [63:0] qualified_tail,
    output wire [63:0] retired_tail,
    output wire [1:0] slot_live,
    output wire dispatch_owed,
    output wire queue_busy,
    output wire queue_parked,
    output wire queue_protocol,
    output wire [63:0] actual_dispatch_ticket,
    output wire [31:0] actual_dispatch_epoch,
    output wire service_terminal_fire,
    output wire writer_book_fire,
    output wire observer_update,""")
old_start=s.index("    VX_dxa_v2_guarded_descriptor_service #(")
old_end=s.index("\n\n    // The original two actual child terminals:",old_start)
old=s[old_start:old_end]
links=re.search(r"\.publish_guard_req_valid\(write_req_valid\),([\s\S]*)\n    \);$",old)
if not links: raise ValueError("unexpected stock guard links")
guard_links=links[0].removesuffix("\n    );")
ports=re.search(r"typedef struct packed \{([\s\S]*)\} stage_desc_t;",args.package.read_text())[1]
fields=re.findall(r"^\s*logic .*\b(\w+);$",ports,re.M)
if len(fields)!=19 or len(set(fields))!=19: raise ValueError("changed trusted descriptor shape")
report_fields=("publish_status","publish_committed_bytes","fetch_valid","fetch_status",
               "fetch_meta_beats","fetch_corrected","child_valid","agg_cta_mask","agg_notified_mask",
               "agg_outcome","agg_status","agg_codec_status","lease_protocol_fault")
assignments="\n".join(f"    assign incoming.{key} = publish_{key};" for key in fields)
report_map="\n".join(f"    assign rsp_{key} = report.{key};" for key in report_fields)
ax_pairs=("awvalid","awaddr","wvalid","wdata","wstrb","bready","arvalid","araddr","rready")
ax_reverse=("awready","wready","bvalid","bresp","arready","rvalid","rdata","rresp")
cmp_pairs=("awready","wready","bvalid","bid","bresp")
cmp_reverse=("awvalid","awaddr","awid","awlen","awsize","awburst","wvalid","wdata","wstrb","wlast","bready")
bus="\n".join([*(f"    assign axil.{k} = ax_{k};" for k in ax_pairs),
              *(f"    assign ax_{k} = axil.{k};" for k in ax_reverse),
              *(f"    assign cmp_axi.{k} = cmp_{k};" for k in cmp_pairs),
              *(f"    assign cmp_{k} = cmp_axi.{k};" for k in cmp_reverse)])
new=f"""    VX_cp_axil_s_if #(.ADDR_W(16)) axil();
    VX_mem_axi_if #(.ADDR_W(64), .DATA_W(512), .ID_W(6)) cmp_axi();
{bus}
    // The historical typed input role is unchanged except that fixed
    // lease geometry now originates from the queue wrapper.
    `UNUSED_VAR ({{publish_desc_addr, publish_desc_window_base, publish_desc_window_end,
                 publish_payload_window_base, publish_payload_window_end, publish_lmem_base,
                 publish_lmem_window_base, publish_lmem_window_end, publish_cta_mask}})
    assign cmp_axi.arready = 1'b0;
    assign cmp_axi.rvalid = 1'b0;
    assign cmp_axi.rdata = '0;
    assign cmp_axi.rid = '0;
    assign cmp_axi.rlast = 1'b0;
    assign cmp_axi.rresp = '0;
    `UNUSED_VAR ({{cmp_axi.arvalid, cmp_axi.araddr, cmp_axi.arid, cmp_axi.arlen,
                  cmp_axi.arsize, cmp_axi.arburst, cmp_axi.rready}})
    stage_desc_t incoming;
    service_report_t report;
{assignments}
{report_map}
    assign joined_agg_bytes = report.agg_bytes;

    VX_dxa_v2_b2_guarded_descriptor_queue #(.DE_HISTORY_BYTES(512)) u_queue (
        .clk, .reset, .trusted_profile_enabled, .stop_new, .axil, .completion_axi(cmp_axi),
        .stage_valid(publish_valid), .stage_ready(publish_ready), .stage_ticket, .stage_epoch,
        .stage_desc(incoming), .host_valid(rsp_valid), .host_ready(rsp_ready), .host_ticket, .host_epoch,
        .host_tag(rsp_tag), .host_report(report), .host_success, .host_first_bresp, .host_second_bresp,
        .staged_tail, .qualified_tail, .retired_tail, .slot_live, .dispatch_owed,
        .busy(queue_busy), .parked(queue_parked), .protocol_fault(queue_protocol),
        .publish_terminal_allow, .aggregate_terminal_allow,
        .cta_valid, .cta_ready, .cta_tag(svc_cta_tag), .cta_outcome(svc_cta_outcome),
        .cta_bytes(svc_cta_bytes), .dma_bus_if(dma_ports), {guard_links}
    );

    assign actual_dispatch_ticket = u_queue.dispatch_ticket;
    assign actual_dispatch_epoch = u_queue.dispatch_epoch;
    assign service_terminal_fire = u_queue.service_valid && u_queue.service_ready;
    assign writer_book_fire = u_queue.writer_valid && u_queue.writer_ready;
    assign observer_update = u_queue.wm_update[0];
    assign lease_valid = u_queue.service.lease_valid;
    assign lease_tag = u_queue.service.lease_tag;
    assign lease_desc_addr = u_queue.service.lease_desc_addr;
    assign lease_payload_window_base = u_queue.service.lease_payload_window_base;
    assign lease_payload_window_end = u_queue.service.lease_payload_window_end;
    assign lease_lmem_base = u_queue.service.lease_lmem_base;
    assign lease_lmem_window_base = u_queue.service.lease_lmem_window_base;
    assign lease_lmem_window_end = u_queue.service.lease_lmem_window_end;
    assign lease_cta_mask = u_queue.service.lease_cta_mask;
    assign lease_child_admitted = u_queue.service.lease_child_admitted;
    assign lease_protocol_fault = u_queue.service.lease_protocol_fault;
    assign publish_protocol_fault = u_queue.publish_fault;
    assign fetch_protocol_fault = u_queue.fetch_fault;
    assign receiver_protocol_fault = u_queue.receiver_fault;
    assign dispatch_protocol_fault = u_queue.dispatch_fault;
    assign service_guard_protocol_fault = u_queue.payload_fault;
    assign hbm_corrected_pulse = u_queue.corrected_pulse;"""
s=s[:old_start]+new+s[old_end:]
s=s.replace("u_service.","u_queue.service.")
if "u_service" in s: raise ValueError("unrebound service role")
with args.out.open("x") as f:f.write(s)
