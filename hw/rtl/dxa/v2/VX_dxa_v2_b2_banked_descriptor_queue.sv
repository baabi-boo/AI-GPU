// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Optional stock-backed descriptor acquisition. The read-only metadata
// store is a separate modeled channel domain from the unchanged device
// payload guard and the stock host completion writer.
module VX_dxa_v2_b2_banked_descriptor_queue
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
    output wire [3:0] metadata_refresh_overdue,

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
    wire axi_arvalid;
    wire axi_arready;
    wire [63:0] axi_araddr;
    wire [HOST_ID_W-1:0] axi_arid;
    wire [7:0] axi_arlen;
    wire [2:0] axi_arsize;
    wire [1:0] axi_arburst;
    wire axi_rvalid;
    wire axi_rready;
    wire [511:0] axi_rdata;
    wire [HOST_ID_W-1:0] axi_rid;
    wire [1:0] axi_rresp;
    wire axi_rlast;

    wire wr_cfg_valid, wr_cfg_ready, wr_cfg_enable, wr_cfg_allow_read, wr_cfg_allow_write;
    wire [31:0] wr_cfg_window_base, wr_cfg_window_end;
    wire [7:0] wr_cfg_tag, wr_cfg_rsp_tag;
    wire wr_cfg_rsp_valid, wr_cfg_rsp_ready;
    wire [1:0] wr_cfg_rsp_status;
    wire rd_cfg_valid, rd_cfg_ready, rd_cfg_enable, rd_cfg_allow_read, rd_cfg_allow_write;
    wire [31:0] rd_cfg_window_base, rd_cfg_window_end;
    wire [7:0] rd_cfg_tag, rd_cfg_rsp_tag;
    wire rd_cfg_rsp_valid, rd_cfg_rsp_ready;
    wire [1:0] rd_cfg_rsp_status;
    wire wr_req_valid, wr_req_ready;
    wire [1:0] wr_req_op;
    wire [24:0] wr_req_beat;
    wire [7:0] wr_req_tag;
    wire [511:0] wr_req_data;
    wire [63:0] wr_req_strobe;
    wire wr_rsp_valid, wr_rsp_ready;
    wire [1:0] wr_rsp_op;
    wire [7:0] wr_rsp_tag;
    wire [511:0] wr_rsp_data;
    wire wr_rsp_corrected, wr_rsp_error;
    wire [2:0] wr_rsp_status;
    wire activate_fire, read_window_open, bank_fault, seed_fault;
    wire active_policy_fault = (wr_cfg_valid && (wr_cfg_allow_read || !wr_cfg_allow_write))
                            || (rd_cfg_valid && (!rd_cfg_allow_read || rd_cfg_allow_write))
                            || (wr_req_valid && (wr_req_op != 2'd1 || wr_req_strobe != '1));
    assign metadata_protocol_fault = bank_fault || seed_fault || active_policy_fault;
    `UNUSED_VAR (activate_fire)
    VX_dxa_v2_b2_descriptor_media_seed_owner #(.META_BASE({32'd0,META_BASE})) seed_owner (
        .clk, .reset, .independent_fault(bank_fault || active_policy_fault), .read_window_open,
        .boot_valid, .boot_ready, .boot_epoch, .seed_valid, .seed_ready, .seed_epoch, .seed_index, .seed_data,
        .boot_rsp_valid, .boot_rsp_ready, .boot_rsp_epoch, .boot_rsp_status, .boot_rsp_paid_mask,
        .boot_rsp_write_cfg_paid, .boot_rsp_read_cfg_paid,
        .activate_fire, .activated(metadata_activated), .busy(metadata_busy), .parked(metadata_parked),
        .protocol_fault(seed_fault),
        .wr_cfg_valid, .wr_cfg_ready, .wr_cfg_enable, .wr_cfg_allow_read, .wr_cfg_allow_write,
        .wr_cfg_window_base, .wr_cfg_window_end, .wr_cfg_tag, .wr_cfg_rsp_valid, .wr_cfg_rsp_ready,
        .wr_cfg_rsp_tag, .wr_cfg_rsp_status,
        .rd_cfg_valid, .rd_cfg_ready, .rd_cfg_enable, .rd_cfg_allow_read, .rd_cfg_allow_write,
        .rd_cfg_window_base, .rd_cfg_window_end, .rd_cfg_tag, .rd_cfg_rsp_valid, .rd_cfg_rsp_ready,
        .rd_cfg_rsp_tag, .rd_cfg_rsp_status,
        .wr_req_valid, .wr_req_ready, .wr_req_op, .wr_req_beat, .wr_req_tag, .wr_req_data, .wr_req_strobe,
        .wr_rsp_valid, .wr_rsp_ready, .wr_rsp_op, .wr_rsp_tag, .wr_rsp_data, .wr_rsp_corrected,
        .wr_rsp_error, .wr_rsp_status
    );
    VX_hbm3e_host_descriptor_metadata_bank #(.AXI_ID_WIDTH(HOST_ID_W)) meta (
        .clk, .reset, .wr_cfg_valid, .wr_cfg_ready, .wr_cfg_enable,
        .wr_cfg_base(wr_cfg_window_base), .wr_cfg_end(wr_cfg_window_end), .wr_cfg_tag,
        .wr_cfg_rsp_valid, .wr_cfg_rsp_ready, .wr_cfg_rsp_tag, .wr_cfg_rsp_status,
        .wr_req_valid, .wr_req_ready, .wr_req_beat, .wr_req_tag, .wr_req_data,
        .wr_rsp_valid, .wr_rsp_ready, .wr_rsp_op, .wr_rsp_tag, .wr_rsp_data,
        .wr_rsp_corrected, .wr_rsp_error, .wr_rsp_status,
        .rd_cfg_valid, .rd_cfg_ready, .rd_cfg_enable, .rd_cfg_base(rd_cfg_window_base), .rd_cfg_end(rd_cfg_window_end),
        .rd_cfg_tag, .rd_cfg_rsp_valid, .rd_cfg_rsp_ready, .rd_cfg_rsp_tag, .rd_cfg_rsp_status, .read_window_open,
        .arvalid(axi_arvalid), .arready(axi_arready), .araddr(axi_araddr), .arid(axi_arid),
        .arlen(axi_arlen), .arsize(axi_arsize), .arburst(axi_arburst),
        .rvalid(axi_rvalid), .rready(axi_rready), .rid(axi_rid), .rdata(axi_rdata),
        .rlast(axi_rlast), .rresp(axi_rresp),
        .phy_cmd_valid(metadata_phy_cmd_valid), .phy_cmd_ready(metadata_phy_cmd_ready),
        .phy_cmd_op(metadata_phy_cmd_op), .phy_cmd_bank(metadata_phy_cmd_bank),
        .phy_cmd_row(metadata_phy_cmd_row), .phy_cmd_col(metadata_phy_cmd_col),
        .phy_cmd_token(metadata_phy_cmd_token), .phy_cmd_wcode(metadata_phy_cmd_wcode),
        .phy_cpl_valid(metadata_phy_cpl_valid), .phy_cpl_ready(metadata_phy_cpl_ready),
        .phy_cpl_token(metadata_phy_cpl_token), .phy_cpl_rcode(metadata_phy_cpl_rcode),
        .phy_cpl_error(metadata_phy_cpl_error), .refresh_overdue(metadata_refresh_overdue),
        .metadata_protocol_fault(bank_fault)
    );
    VX_dxa_v2_b2_host_descriptor_queue #(
        .META_BASE(META_BASE), .HOST_ID_W(HOST_ID_W), .HOST_ID(HOST_ID),
        .COMPLETION_BASE(COMPLETION_BASE), .DE_HISTORY_BYTES(DE_HISTORY_BYTES),
        .CMP_ID_W(CMP_ID_W), .CMP_ID(CMP_ID),
        .WIDE_LMEM_WINDOW(WIDE_LMEM_WINDOW),
        .EXPORT_STAGE_OBSERVATION(EXPORT_STAGE_OBSERVATION),
        .EXPORT_RETIRE_OBSERVATION(EXPORT_RETIRE_OBSERVATION),
        .EXPORT_DISPATCH_OBSERVATION(EXPORT_DISPATCH_OBSERVATION)
    ) host (
        .clk, .reset, .trusted_profile_enabled, .stop_new, .axil, .completion_axi, .dma_bus_if,
        // Only gates new trusted acquisition, never an already-owned AR/R,
        // staged descriptor, real CTA terminal, or held host report.
        .ingress_enabled(ingress_enabled && metadata_activated && read_window_open && !metadata_protocol_fault),
        .axi_arvalid, .axi_arready, .axi_araddr, .axi_arid, .axi_arlen, .axi_arsize, .axi_arburst,
        .axi_rvalid, .axi_rready, .axi_rdata, .axi_rid, .axi_rresp, .axi_rlast,
        .ingest_valid, .ingest_ready, .ingest_ticket, .ingest_epoch,
        .ingest_tag, .ingest_rsp_valid, .ingest_rsp_ready, .ingest_rsp_ticket,
        .ingest_rsp_epoch, .ingest_rsp_tag, .ingest_rsp_status, .ingest_rsp_meta_beats,
        .ingest_rsp_stage_paid, .ingress_parked, .ingress_protocol_fault, .publish_terminal_allow,
        .aggregate_terminal_allow, .publish_guard_req_valid, .publish_guard_req_ready, .publish_guard_req_op,
        .publish_guard_req_beat, .publish_guard_req_tag, .publish_guard_req_data, .publish_guard_req_strobe,
        .publish_guard_rsp_valid, .publish_guard_rsp_ready, .publish_guard_rsp_op, .publish_guard_rsp_tag,
        .publish_guard_rsp_data, .publish_guard_rsp_corrected, .publish_guard_rsp_error, .fetch_guard_req_valid,
        .fetch_guard_req_ready, .fetch_guard_req_op, .fetch_guard_req_beat, .fetch_guard_req_tag,
        .fetch_guard_req_data, .fetch_guard_req_strobe, .fetch_guard_rsp_valid, .fetch_guard_rsp_ready,
        .fetch_guard_rsp_op, .fetch_guard_rsp_tag, .fetch_guard_rsp_data, .fetch_guard_rsp_corrected,
        .fetch_guard_rsp_error, .payload_guard_req_valid, .payload_guard_req_ready, .payload_guard_req_op,
        .payload_guard_req_beat, .payload_guard_req_tag, .payload_guard_req_data, .payload_guard_req_strobe,
        .payload_guard_rsp_valid, .payload_guard_rsp_ready, .payload_guard_rsp_op, .payload_guard_rsp_tag,
        .payload_guard_rsp_data, .payload_guard_rsp_corrected, .payload_guard_rsp_error, .cta_valid,
        .cta_ready, .cta_tag, .cta_outcome, .cta_bytes,
        .host_valid, .host_ready, .host_ticket, .host_epoch,
        .host_tag, .host_report, .host_success, .host_first_bresp,
        .host_second_bresp, .staged_tail, .qualified_tail, .retired_tail,
        .slot_live, .dispatch_owed, .busy, .parked,
        .protocol_fault,
        .stage_obs_valid, .stage_obs_ready, .stage_obs_ticket, .stage_obs_epoch, .stage_obs_tag,
        .retire_obs_fire, .retire_obs_nonreusable, .retire_obs_ticket, .retire_obs_epoch,
        .dispatch_obs_valid, .dispatch_obs_ready, .dispatch_obs_ticket, .dispatch_obs_epoch, .dispatch_obs_tag
    );
endmodule
