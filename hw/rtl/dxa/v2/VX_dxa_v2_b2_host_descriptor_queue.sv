// SPDX-License-Identifier: Apache-2.0
// Optional complete host intake and guarded descriptor-queue composition.
// The protected metadata read port is dedicated and supplies neither an
// untrusted ring opcode nor any direct write/access to the fixed apertures.
module VX_dxa_v2_b2_host_descriptor_queue
    import VX_cp_pkg::*;
    import VX_dxa_v2_b2_descriptor_queue_pkg::*;
#(
    parameter logic [31:0] META_BASE = 32'h8000,
    parameter int HOST_ID_W = 6,
    parameter logic [HOST_ID_W-1:0] HOST_ID = '0,
    parameter logic [63:0] COMPLETION_BASE = 64'h1000,
    parameter int DE_HISTORY_BYTES = 65536,
    parameter int CMP_ID_W = VX_CP_AXI_TID_WIDTH_C,
    parameter logic [CMP_ID_W-1:0] CMP_ID = '0,
    parameter bit WIDE_LMEM_WINDOW = 1'b0,
    parameter bit EXPORT_STAGE_OBSERVATION = 1'b0,
    parameter bit EXPORT_RETIRE_OBSERVATION = 1'b0,
    parameter bit EXPORT_DISPATCH_OBSERVATION = 1'b0
) (
    input wire clk,
    input wire reset,
    input wire trusted_profile_enabled,
    input wire stop_new,
    VX_cp_axil_s_if.slave axil,
    VX_mem_axi_if.master completion_axi,

    input wire ingress_enabled,
    input wire ingest_valid,
    output wire ingest_ready,
    input wire [63:0] ingest_ticket,
    input wire [31:0] ingest_epoch,
    input wire [7:0] ingest_tag,
    output wire ingest_rsp_valid,
    input wire ingest_rsp_ready,
    output wire [63:0] ingest_rsp_ticket,
    output wire [31:0] ingest_rsp_epoch,
    output wire [7:0] ingest_rsp_tag,
    output wire [3:0] ingest_rsp_status,
    output wire [1:0] ingest_rsp_meta_beats,
    output wire ingest_rsp_stage_paid,
    output wire ingress_parked,
    output wire ingress_protocol_fault,

    output wire axi_arvalid,
    input wire axi_arready,
    output wire [63:0] axi_araddr,
    output wire [HOST_ID_W-1:0] axi_arid,
    output wire [7:0] axi_arlen,
    output wire [2:0] axi_arsize,
    output wire [1:0] axi_arburst,
    input wire axi_rvalid,
    output wire axi_rready,
    input wire [511:0] axi_rdata,
    input wire [HOST_ID_W-1:0] axi_rid,
    input wire [1:0] axi_rresp,
    input wire axi_rlast,

    input wire publish_terminal_allow,
    input wire aggregate_terminal_allow,
output wire publish_guard_req_valid,
    input wire publish_guard_req_ready,
    output wire [1:0] publish_guard_req_op,
    output wire [24:0] publish_guard_req_beat,
    output wire [8-1:0] publish_guard_req_tag,
    output wire [511:0] publish_guard_req_data,
    output wire [63:0] publish_guard_req_strobe,
    input wire publish_guard_rsp_valid,
    output wire publish_guard_rsp_ready,
    input wire [1:0] publish_guard_rsp_op,
    input wire [8-1:0] publish_guard_rsp_tag,
    input wire [511:0] publish_guard_rsp_data,
    input wire publish_guard_rsp_corrected,
    input wire publish_guard_rsp_error,
    output wire fetch_guard_req_valid,
    input wire fetch_guard_req_ready,
    output wire [1:0] fetch_guard_req_op,
    output wire [24:0] fetch_guard_req_beat,
    output wire [8-1:0] fetch_guard_req_tag,
    output wire [511:0] fetch_guard_req_data,
    output wire [63:0] fetch_guard_req_strobe,
    input wire fetch_guard_rsp_valid,
    output wire fetch_guard_rsp_ready,
    input wire [1:0] fetch_guard_rsp_op,
    input wire [8-1:0] fetch_guard_rsp_tag,
    input wire [511:0] fetch_guard_rsp_data,
    input wire fetch_guard_rsp_corrected,
    input wire fetch_guard_rsp_error,
    output wire payload_guard_req_valid,
    input wire payload_guard_req_ready,
    output wire [1:0] payload_guard_req_op,
    output wire [24:0] payload_guard_req_beat,
    output wire [8-1:0] payload_guard_req_tag,
    output wire [511:0] payload_guard_req_data,
    output wire [63:0] payload_guard_req_strobe,
    input wire payload_guard_rsp_valid,
    output wire payload_guard_rsp_ready,
    input wire [1:0] payload_guard_rsp_op,
    input wire [8-1:0] payload_guard_rsp_tag,
    input wire [511:0] payload_guard_rsp_data,
    input wire payload_guard_rsp_corrected,
    input wire payload_guard_rsp_error,
    output wire [3-1:0] cta_valid,
    input wire [3-1:0] cta_ready,
    output wire [3-1:0][8-1:0] cta_tag,
    output wire [3-1:0][1:0] cta_outcome,
    output wire [3-1:0][14-1:0] cta_bytes,
    VX_mem_bus_if.master dma_bus_if [3],

    output wire host_valid,
    input wire host_ready,
    output wire [63:0] host_ticket,
    output wire [31:0] host_epoch,
    output wire [7:0] host_tag,
    output service_report_t host_report,
    output wire host_success,
    output wire [1:0] host_first_bresp,
    output wire [1:0] host_second_bresp,

    output wire [63:0] staged_tail,
    output wire [63:0] qualified_tail,
    output wire [63:0] retired_tail,
    output wire [1:0] slot_live,
    output wire dispatch_owed,
    output wire busy,
    output wire parked,
    output wire protocol_fault,
    // Observations of the existing ingress-to-queue stage interface.
    output wire stage_obs_valid,
    output wire stage_obs_ready,
    output wire [63:0] stage_obs_ticket,
    output wire [31:0] stage_obs_epoch,
    output wire [7:0] stage_obs_tag,
    // Same-edge observations of the stock queue retirement path.
    output wire retire_obs_fire,
    output wire retire_obs_nonreusable,
    output wire [63:0] retire_obs_ticket,
    output wire [31:0] retire_obs_epoch,
    // Raw observations of the queue-to-service dispatch interface.
    output wire dispatch_obs_valid,
    output wire dispatch_obs_ready,
    output wire [63:0] dispatch_obs_ticket,
    output wire [31:0] dispatch_obs_epoch,
    output wire [7:0] dispatch_obs_tag
);
    wire stage_in_valid, stage_in_ready;
    wire [63:0] stage_in_ticket;
    wire [31:0] stage_in_epoch;
    stage_desc_t incoming;

    // VALID and READY are observed independently. A stalled checked
    // descriptor is still visible; observation cannot accept or change it.
    assign stage_obs_valid  = EXPORT_STAGE_OBSERVATION ? stage_in_valid : 1'b0;
    assign stage_obs_ready  = EXPORT_STAGE_OBSERVATION ? stage_in_ready : 1'b0;
    assign stage_obs_ticket = EXPORT_STAGE_OBSERVATION ? stage_in_ticket : 64'd0;
    assign stage_obs_epoch  = EXPORT_STAGE_OBSERVATION ? stage_in_epoch : 32'd0;
    assign stage_obs_tag    = EXPORT_STAGE_OBSERVATION ? incoming.tag : 8'd0;

    VX_dxa_v2_b2_descriptor_host_ingress #(
        .META_BASE(META_BASE), .AXI_ID_WIDTH(HOST_ID_W), .AXI_ID(HOST_ID),
        .WIDE_LMEM_WINDOW(WIDE_LMEM_WINDOW)
    ) ingress (
        .clk, .reset, .protected_enable(ingress_enabled && trusted_profile_enabled),
        .stop_new, .queue_parked(parked), .queue_staged_tail(staged_tail), .queue_slot_live(slot_live),
        .ingest_valid, .ingest_ready, .ingest_ticket, .ingest_epoch, .ingest_tag,
        .staged_valid(stage_in_valid), .staged_ready(stage_in_ready),
        .staged_ticket(stage_in_ticket), .staged_epoch(stage_in_epoch), .staged_desc(incoming),
        .ingest_rsp_valid, .ingest_rsp_ready, .ingest_rsp_ticket, .ingest_rsp_epoch,
        .ingest_rsp_tag, .ingest_rsp_status, .ingest_rsp_meta_beats, .ingest_rsp_stage_paid,
        .ingress_parked, .ingress_protocol_fault,
        .axi_arvalid, .axi_arready, .axi_araddr, .axi_arid, .axi_arlen, .axi_arsize, .axi_arburst,
        .axi_rvalid, .axi_rready, .axi_rdata, .axi_rid, .axi_rresp, .axi_rlast
    );

    // A reader fault closes fresh stage/dispatch offers without withdrawing
    // an existing held command or changing a prior host retirement.
    VX_dxa_v2_b2_guarded_descriptor_queue #(
        .COMPLETION_BASE(COMPLETION_BASE), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .CMP_ID_W(CMP_ID_W), .CMP_ID(CMP_ID),
        .WIDE_LMEM_WINDOW(WIDE_LMEM_WINDOW),
        .EXPORT_RETIRE_OBSERVATION(EXPORT_RETIRE_OBSERVATION),
        .EXPORT_DISPATCH_OBSERVATION(EXPORT_DISPATCH_OBSERVATION)
    ) queue (
        .clk, .reset, .trusted_profile_enabled, .stop_new(stop_new || ingress_protocol_fault),
        .axil, .completion_axi,
        .stage_valid(stage_in_valid), .stage_ready(stage_in_ready),
        .stage_ticket(stage_in_ticket), .stage_epoch(stage_in_epoch), .stage_desc(incoming),
        .publish_terminal_allow, .aggregate_terminal_allow, .publish_guard_req_valid, .publish_guard_req_ready,
        .publish_guard_req_op, .publish_guard_req_beat, .publish_guard_req_tag, .publish_guard_req_data,
        .publish_guard_req_strobe, .publish_guard_rsp_valid, .publish_guard_rsp_ready, .publish_guard_rsp_op,
        .publish_guard_rsp_tag, .publish_guard_rsp_data, .publish_guard_rsp_corrected, .publish_guard_rsp_error,
        .fetch_guard_req_valid, .fetch_guard_req_ready, .fetch_guard_req_op, .fetch_guard_req_beat,
        .fetch_guard_req_tag, .fetch_guard_req_data, .fetch_guard_req_strobe, .fetch_guard_rsp_valid,
        .fetch_guard_rsp_ready, .fetch_guard_rsp_op, .fetch_guard_rsp_tag, .fetch_guard_rsp_data,
        .fetch_guard_rsp_corrected, .fetch_guard_rsp_error, .payload_guard_req_valid, .payload_guard_req_ready,
        .payload_guard_req_op, .payload_guard_req_beat, .payload_guard_req_tag, .payload_guard_req_data,
        .payload_guard_req_strobe, .payload_guard_rsp_valid, .payload_guard_rsp_ready, .payload_guard_rsp_op,
        .payload_guard_rsp_tag, .payload_guard_rsp_data, .payload_guard_rsp_corrected, .payload_guard_rsp_error,
        .cta_valid, .cta_ready, .cta_tag, .cta_outcome,
        .cta_bytes, .host_valid, .host_ready, .host_ticket,
        .host_epoch, .host_tag, .host_report, .host_success,
        .host_first_bresp, .host_second_bresp, .staged_tail, .qualified_tail,
        .retired_tail, .slot_live, .dispatch_owed, .busy,
        .parked, .protocol_fault,
        .dma_bus_if,
        .retire_obs_fire, .retire_obs_nonreusable, .retire_obs_ticket, .retire_obs_epoch,
        .dispatch_obs_valid, .dispatch_obs_ready, .dispatch_obs_ticket, .dispatch_obs_epoch, .dispatch_obs_tag
    );
endmodule
