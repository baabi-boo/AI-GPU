// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Optional single-descriptor composition. The existing protected pipeline
// owns all operands, typed receipts and physical transfers. This outer seam
// never uses an unaccepted response or a host offer to advance the job.
module VX_dxa_v2_guarded_tensor_job_top
    import VX_tmem_pkg::*, VX_tcu_v2_pkg::*;
#(
    localparam int AXI_ADDR_BITS = 48,
    localparam int AXI_ID_BITS = 8,
    localparam int CHANNELS = 2,
    localparam int BANK_BITS = 3,
    localparam int ROW_BITS = 15,
    localparam int COL_BITS = 6,
    localparam int TOKEN_BITS = 6,
    localparam int CODE_BITS = 576
) (
    input wire clk,
    input wire reset,
    input logic desc_valid,
    output logic desc_ready,
    input logic [7:0] desc_source_tag,
    input logic [47:0] desc_source_base,
    input logic [31:0] desc_source_bytes,
    input logic [7:0] desc_compute_tag,
    input logic [7:0] desc_export_tag,
    output logic desc_rsp_valid,
    input logic desc_rsp_ready,
    output logic [7:0] desc_rsp_source_tag,
    output logic [7:0] desc_rsp_compute_tag,
    output logic [7:0] desc_rsp_export_tag,
    output logic [2:0] desc_rsp_status,
    output logic [2:0] desc_rsp_stages_paid,
    output logic [2:0] desc_rsp_import_status,
    output logic [1:0] desc_rsp_compute_status,
    output logic [2:0] desc_rsp_export_status,
    output logic descriptor_published,
    output logic busy,
    output logic parked,
    output logic protocol_fault,
    input wire source_terminal_allow,
    input wire gzip_terminal_allow,
    input logic ld_terminal_allow,
    input logic array_terminal_allow,
    input logic tile_terminal_allow,
    input logic export_ld_terminal_allow,
    input logic export_b_terminal_allow,
    input wire host_arvalid,
    output wire host_arready,
    input wire [AXI_ADDR_BITS-1:0] host_araddr,
    input wire [AXI_ID_BITS-1:0] host_arid,
    input wire [7:0] host_arlen,
    input wire [2:0] host_arsize,
    input wire [1:0] host_arburst,
    input wire host_arlock,
    output wire host_rvalid,
    input wire host_rready,
    output wire [AXI_ID_BITS-1:0] host_rid,
    output wire [511:0] host_rdata,
    output wire host_rlast,
    output wire [1:0] host_rresp,
    output wire [CHANNELS-1:0] phy_cmd_valid,
    input wire [CHANNELS-1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [CHANNELS],
    output wire [BANK_BITS-1:0] phy_cmd_bank [CHANNELS],
    output wire [ROW_BITS-1:0] phy_cmd_row [CHANNELS],
    output wire [COL_BITS-1:0] phy_cmd_col [CHANNELS],
    output wire [TOKEN_BITS-1:0] phy_cmd_token [CHANNELS],
    output wire [CODE_BITS-1:0] phy_cmd_wcode [CHANNELS],
    input wire [CHANNELS-1:0] phy_cpl_valid,
    output wire [CHANNELS-1:0] phy_cpl_ready,
    input wire [TOKEN_BITS-1:0] phy_cpl_token [CHANNELS],
    input wire [CODE_BITS-1:0] phy_cpl_rcode [CHANNELS],
    input wire [CHANNELS-1:0] phy_cpl_error,
    output wire [CHANNELS-1:0] refresh_overdue,
    output wire [CHANNELS-1:0] phy_protocol_fault
);
    localparam int JOB_TAG_BITS = TMEM_TAG_W;
    localparam int ADDR_WIDTH = 48;
    logic import_cmd_valid;
    logic import_cmd_ready;
    logic [JOB_TAG_BITS-1:0] import_cmd_tag;
    logic [ADDR_WIDTH-1:0] import_cmd_base;
    logic [31:0] import_cmd_bytes;
    logic [1:0] unused_guard_protocol_fault;
    logic unused_source_protocol_fault;
    logic import_rsp_valid;
    logic import_rsp_ready;
    logic [JOB_TAG_BITS-1:0] import_rsp_tag;
    logic [2:0] import_rsp_status;
    logic allocation_ready;
    logic unused_allocation_fault;
    logic import_published;
    logic compute_cmd_valid;
    logic compute_cmd_ready;
    logic [7:0] compute_cmd_tag;
    logic compute_rsp_valid;
    logic compute_rsp_ready;
    logic [7:0] compute_rsp_tag;
    logic [1:0] compute_rsp_status;
    logic compute_rsp_tile_paid;
    logic [1:0] compute_rsp_tile_status;
    tcu_v2_fp_flags_t compute_rsp_tile_flags;
    logic compute_rsp_tmem_paid;
    tmem_status_e compute_rsp_tmem_status;
    logic [7:0] compute_rsp_write_mask;
    logic export_cmd_valid;
    logic export_cmd_ready;
    logic [7:0] export_cmd_result_tag;
    logic [7:0] export_cmd_tag;
    logic export_result_valid;
    logic export_result_ready;
    logic [7:0] export_result_tag;
    logic [7:0] export_result_source_tag;
    logic [2:0] export_result_status;
    logic export_result_ld_paid;
    tmem_status_e export_result_ld_status;
    logic export_result_ld_ecc_ce;
    logic export_result_ld_ecc_ue;
    logic export_result_axi_b_paid;
    logic [1:0] export_result_axi_bresp;
    logic export_result_window_paid;
    logic [2:0] export_result_window_status;
    logic export_published;
    logic unused_host_read_access;
    logic window_installed;
    logic unused_shared_guard_fault;
    logic pipeline_protocol_fault;
    logic pipeline_host_arvalid;
    logic pipeline_host_arready;
    logic job_protocol_fault;
    logic host_ar_forwarded_q, host_ar_taken_q;

    assign protocol_fault = job_protocol_fault || pipeline_protocol_fault;

    // The inner publication alone cannot expose AR. Once actually forwarded,
    // an older stalled AR is owed even if a new fault closes fresh admission.
    // Do not book an upstream-only offer during descriptor result backpressure.
    wire host_live = reset === 1'b0;
    wire host_fresh = descriptor_published === 1'b1 && export_published === 1'b1
        && protocol_fault === 1'b0;
    wire host_open = host_live && !host_ar_taken_q
        && (host_ar_forwarded_q || host_fresh);
    assign pipeline_host_arvalid = host_open && host_arvalid === 1'b1;
    assign host_arready = host_open && pipeline_host_arready === 1'b1;

    always_ff @(posedge clk) begin
        if (reset) begin
            host_ar_forwarded_q <= 1'b0;
            host_ar_taken_q <= 1'b0;
        end else if (host_live) begin
            host_ar_forwarded_q <= pipeline_host_arvalid && !host_arready;
            if (pipeline_host_arvalid && host_arready)
                host_ar_taken_q <= 1'b1;
        end
    end

    VX_dxa_v2_guarded_tensor_job_owner u_job (
        .clk                          (clk),
        .reset                        (reset),
        .desc_valid                   (desc_valid),
        .desc_ready                   (desc_ready),
        .desc_source_tag              (desc_source_tag),
        .desc_source_base             (desc_source_base),
        .desc_source_bytes            (desc_source_bytes),
        .desc_compute_tag             (desc_compute_tag),
        .desc_export_tag              (desc_export_tag),
        .desc_rsp_valid               (desc_rsp_valid),
        .desc_rsp_ready               (desc_rsp_ready),
        .desc_rsp_source_tag          (desc_rsp_source_tag),
        .desc_rsp_compute_tag         (desc_rsp_compute_tag),
        .desc_rsp_export_tag          (desc_rsp_export_tag),
        .desc_rsp_status              (desc_rsp_status),
        .desc_rsp_stages_paid         (desc_rsp_stages_paid),
        .desc_rsp_import_status       (desc_rsp_import_status),
        .desc_rsp_compute_status      (desc_rsp_compute_status),
        .desc_rsp_export_status       (desc_rsp_export_status),
        .descriptor_published         (descriptor_published),
        .busy                         (busy),
        .parked                       (parked),
        .protocol_fault               (job_protocol_fault),
        .import_cmd_valid             (import_cmd_valid),
        .import_cmd_ready             (import_cmd_ready),
        .import_cmd_tag               (import_cmd_tag),
        .import_cmd_base              (import_cmd_base),
        .import_cmd_bytes             (import_cmd_bytes),
        .import_rsp_valid             (import_rsp_valid),
        .import_rsp_ready             (import_rsp_ready),
        .import_rsp_tag               (import_rsp_tag),
        .import_rsp_status            (import_rsp_status),
        .import_published             (import_published),
        .export_published             (export_published),
        .allocation_ready             (allocation_ready),
        .window_installed             (window_installed),
        .pipeline_protocol_fault      (pipeline_protocol_fault),
        .compute_cmd_valid            (compute_cmd_valid),
        .compute_cmd_ready            (compute_cmd_ready),
        .compute_cmd_tag              (compute_cmd_tag),
        .export_cmd_valid             (export_cmd_valid),
        .export_cmd_ready             (export_cmd_ready),
        .export_cmd_result_tag        (export_cmd_result_tag),
        .export_cmd_tag               (export_cmd_tag),
        .export_result_valid          (export_result_valid),
        .export_result_ready          (export_result_ready),
        .export_result_tag            (export_result_tag),
        .export_result_source_tag     (export_result_source_tag),
        .export_result_status         (export_result_status),
        .export_result_ld_paid        (export_result_ld_paid),
        .export_result_ld_status      (export_result_ld_status),
        .export_result_ld_ecc_ce      (export_result_ld_ecc_ce),
        .export_result_ld_ecc_ue      (export_result_ld_ecc_ue),
        .export_result_axi_b_paid     (export_result_axi_b_paid),
        .export_result_axi_bresp      (export_result_axi_bresp),
        .export_result_window_paid    (export_result_window_paid),
        .export_result_window_status  (export_result_window_status),
        .compute_rsp_valid            (compute_rsp_valid),
        .compute_rsp_ready            (compute_rsp_ready),
        .compute_rsp_tag              (compute_rsp_tag),
        .compute_rsp_status           (compute_rsp_status),
        .compute_rsp_tile_paid        (compute_rsp_tile_paid),
        .compute_rsp_tile_status      (compute_rsp_tile_status),
        .compute_rsp_tile_flags       (compute_rsp_tile_flags),
        .compute_rsp_tmem_paid        (compute_rsp_tmem_paid),
        .compute_rsp_tmem_status      (compute_rsp_tmem_status),
        .compute_rsp_write_mask       (compute_rsp_write_mask)
    );

    // R is directly wired to the original stock AXI path, independent of
    // the fresh-AR fence. Faults cannot retract a held or payable stock R.
    VX_dxa_v2_guarded_gzip_tmem_i32_result_export_top u_pipeline (
        .clk                          (clk),
        .reset                        (reset),
        .cmd_valid                    (import_cmd_valid),
        .cmd_ready                    (import_cmd_ready),
        .cmd_tag                      (import_cmd_tag),
        .cmd_base                     (import_cmd_base),
        .cmd_bytes                    (import_cmd_bytes),
        .source_terminal_allow        (source_terminal_allow),
        .gzip_terminal_allow          (gzip_terminal_allow),
        .guard_protocol_fault         (unused_guard_protocol_fault),
        .source_protocol_fault        (unused_source_protocol_fault),
        .rsp_valid                    (import_rsp_valid),
        .rsp_ready                    (import_rsp_ready),
        .rsp_tag                      (import_rsp_tag),
        .rsp_status                   (import_rsp_status),
        .allocation_ready             (allocation_ready),
        .allocation_fault             (unused_allocation_fault),
        .published                    (import_published),
        .compute_cmd_valid            (compute_cmd_valid),
        .compute_cmd_ready            (compute_cmd_ready),
        .compute_cmd_tag              (compute_cmd_tag),
        .ld_terminal_allow            (ld_terminal_allow),
        .array_terminal_allow         (array_terminal_allow),
        .tile_terminal_allow          (tile_terminal_allow),
        .result_valid                 (compute_rsp_valid),
        .result_ready                 (compute_rsp_ready),
        .result_tag                   (compute_rsp_tag),
        .result_status                (compute_rsp_status),
        .result_tile_paid             (compute_rsp_tile_paid),
        .result_tile_status           (compute_rsp_tile_status),
        .result_tile_flags            (compute_rsp_tile_flags),
        .result_tmem_paid             (compute_rsp_tmem_paid),
        .result_tmem_status           (compute_rsp_tmem_status),
        .result_write_mask            (compute_rsp_write_mask),
        .export_cmd_valid             (export_cmd_valid),
        .export_cmd_ready             (export_cmd_ready),
        .export_cmd_result_tag        (export_cmd_result_tag),
        .export_cmd_tag               (export_cmd_tag),
        .export_ld_terminal_allow     (export_ld_terminal_allow),
        .export_b_terminal_allow      (export_b_terminal_allow),
        .export_result_valid          (export_result_valid),
        .export_result_ready          (export_result_ready),
        .export_result_tag            (export_result_tag),
        .export_result_source_tag     (export_result_source_tag),
        .export_result_status         (export_result_status),
        .export_result_ld_paid        (export_result_ld_paid),
        .export_result_ld_status      (export_result_ld_status),
        .export_result_ld_ecc_ce      (export_result_ld_ecc_ce),
        .export_result_ld_ecc_ue      (export_result_ld_ecc_ue),
        .export_result_axi_b_paid     (export_result_axi_b_paid),
        .export_result_axi_bresp      (export_result_axi_bresp),
        .export_result_window_paid    (export_result_window_paid),
        .export_result_window_status  (export_result_window_status),
        .export_published             (export_published),
        .host_read_access             (unused_host_read_access),
        .window_installed             (window_installed),
        .shared_guard_fault           (unused_shared_guard_fault),
        .protocol_fault               (pipeline_protocol_fault),
        .host_arvalid                 (pipeline_host_arvalid),
        .host_arready                 (pipeline_host_arready),
        .host_araddr                  (host_araddr),
        .host_arid                    (host_arid),
        .host_arlen                   (host_arlen),
        .host_arsize                  (host_arsize),
        .host_arburst                 (host_arburst),
        .host_arlock                  (host_arlock),
        .host_rvalid                  (host_rvalid),
        .host_rready                  (host_rready),
        .host_rid                     (host_rid),
        .host_rdata                   (host_rdata),
        .host_rlast                   (host_rlast),
        .host_rresp                   (host_rresp),
        .phy_cmd_valid                (phy_cmd_valid),
        .phy_cmd_ready                (phy_cmd_ready),
        .phy_cmd_op                   (phy_cmd_op),
        .phy_cmd_bank                 (phy_cmd_bank),
        .phy_cmd_row                  (phy_cmd_row),
        .phy_cmd_col                  (phy_cmd_col),
        .phy_cmd_token                (phy_cmd_token),
        .phy_cmd_wcode                (phy_cmd_wcode),
        .phy_cpl_valid                (phy_cpl_valid),
        .phy_cpl_ready                (phy_cpl_ready),
        .phy_cpl_token                (phy_cpl_token),
        .phy_cpl_rcode                (phy_cpl_rcode),
        .phy_cpl_error                (phy_cpl_error),
        .refresh_overdue              (refresh_overdue),
        .phy_protocol_fault           (phy_protocol_fault)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        !descriptor_published && !host_ar_forwarded_q |-> !pipeline_host_arvalid && !host_arready);
    assert property (@(posedge clk) disable iff (reset)
        host_ar_forwarded_q && !host_ar_taken_q |-> pipeline_host_arvalid);
    assert property (@(posedge clk) disable iff (reset)
        host_ar_taken_q |-> !pipeline_host_arvalid && !host_arready);
    assert property (@(posedge clk) disable iff (reset)
        pipeline_host_arvalid && !host_arready |=> pipeline_host_arvalid
        && $stable({host_araddr, host_arid, host_arlen, host_arsize, host_arburst, host_arlock}));
`endif
endmodule
