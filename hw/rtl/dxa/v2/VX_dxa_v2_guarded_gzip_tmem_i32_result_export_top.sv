// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// One authorized computed row from the existing exclusive TMEM, exported
// through the same modeled guarded HBM endpoint used by the source.
// The host has only the original stock read aperture; no direct data bypass.
module VX_dxa_v2_guarded_gzip_tmem_i32_result_export_top
    import VX_tmem_pkg::*, VX_tcu_v2_pkg::*;
#(
    localparam int AXI_ADDR_BITS = 48,
    localparam int ADDR_WIDTH = 48,
    localparam int HBM_ADDR_WIDTH = 25,
    localparam int GUARD_TAG_BITS = 8,
    localparam int JOB_TAG_BITS = TMEM_TAG_W,
    localparam int WINDOW_BITS = HBM_ADDR_WIDTH + 7,
    localparam int CHANNELS = 2,
    localparam int BANK_BITS = 3,
    localparam int ROW_BITS = 15,
    localparam int COL_BITS = 6,
    localparam int TOKEN_BITS = 6,
    localparam int CODE_BITS = 576,
    localparam int AXI_ID_BITS = 8
) (
    input wire clk,
    input wire reset,
    input wire cmd_valid,
    output wire cmd_ready,
    input wire [JOB_TAG_BITS-1:0] cmd_tag,
    input wire [ADDR_WIDTH-1:0] cmd_base,
    input wire [31:0] cmd_bytes,
    input wire source_terminal_allow,
    input wire gzip_terminal_allow,
    output wire [1:0] guard_protocol_fault,
    output wire source_protocol_fault,
    output logic rsp_valid,
    input  logic rsp_ready,
    output logic [JOB_TAG_BITS-1:0] rsp_tag,
    output logic [2:0] rsp_status,
    output logic allocation_ready,
    output logic allocation_fault,
    output logic published,
    input  logic compute_cmd_valid,
    output logic compute_cmd_ready,
    input  logic [7:0] compute_cmd_tag,
    input  logic ld_terminal_allow,
    input  logic array_terminal_allow,
    input  logic tile_terminal_allow,
    output logic result_valid,
    input  logic result_ready,
    output logic [7:0] result_tag,
    output logic [1:0] result_status,
    output logic result_tile_paid,
    output logic [1:0] result_tile_status,
    output tcu_v2_fp_flags_t result_tile_flags,
    output logic result_tmem_paid,
    output tmem_status_e result_tmem_status,
    output logic [7:0] result_write_mask,
    input logic export_cmd_valid,
    output logic export_cmd_ready,
    input logic [7:0] export_cmd_result_tag,
    input logic [7:0] export_cmd_tag,
    input logic export_ld_terminal_allow,
    input logic export_b_terminal_allow,
    output logic export_result_valid,
    input logic export_result_ready,
    output logic [7:0] export_result_tag,
    output logic [7:0] export_result_source_tag,
    output logic [2:0] export_result_status,
    output logic export_result_ld_paid,
    output tmem_status_e export_result_ld_status,
    output logic export_result_ld_ecc_ce,
    output logic export_result_ld_ecc_ue,
    output logic export_result_axi_b_paid,
    output logic [1:0] export_result_axi_bresp,
    output logic export_result_window_paid,
    output logic [2:0] export_result_window_status,
    output logic export_published,
    output logic host_read_access,
    output logic window_installed,
    output logic shared_guard_fault,
    output logic protocol_fault,
    input  wire host_arvalid,
    output wire host_arready,
    input  wire   [AXI_ADDR_BITS-1:0] host_araddr,
    input  wire   [AXI_ID_BITS-1:0] host_arid,
    input  wire   [7:0] host_arlen,
    input  wire   [2:0] host_arsize,
    input  wire   [1:0] host_arburst,
    input  wire host_arlock,
    output wire host_rvalid,
    input  wire host_rready,
    output wire   [AXI_ID_BITS-1:0] host_rid,
    output wire   [511:0] host_rdata,
    output wire host_rlast,
    output wire   [1:0] host_rresp,
    output wire [CHANNELS-1:0] phy_cmd_valid,
    input  wire [CHANNELS-1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [CHANNELS],
    output wire [BANK_BITS-1:0] phy_cmd_bank [CHANNELS],
    output wire [ROW_BITS-1:0] phy_cmd_row [CHANNELS],
    output wire [COL_BITS-1:0] phy_cmd_col [CHANNELS],
    output wire [TOKEN_BITS-1:0] phy_cmd_token [CHANNELS],
    output wire [CODE_BITS-1:0] phy_cmd_wcode [CHANNELS],
    input  wire [CHANNELS-1:0] phy_cpl_valid,
    output wire [CHANNELS-1:0] phy_cpl_ready,
    input  wire [TOKEN_BITS-1:0] phy_cpl_token [CHANNELS],
    input  wire [CODE_BITS-1:0] phy_cpl_rcode [CHANNELS],
    input  wire [CHANNELS-1:0] phy_cpl_error,
    output wire [CHANNELS-1:0] refresh_overdue,
    output wire [CHANNELS-1:0] phy_protocol_fault
);

    localparam logic [WINDOW_BITS-1:0] SOURCE_FIRST = WINDOW_BITS'(16'h0240);
    localparam logic [WINDOW_BITS-1:0] SOURCE_LIMIT = WINDOW_BITS'(16'h0300);
    localparam logic [WINDOW_BITS-1:0] EXPORT_FIRST = WINDOW_BITS'(16'h0340);
    localparam logic [WINDOW_BITS-1:0] EXPORT_LIMIT = WINDOW_BITS'(16'h0380);
    localparam logic [7:0] CONFIG_TAG = 8'h9d;

    typedef enum logic [1:0] { CFG_OFFER, CFG_WAIT, CFG_INSTALLED, CFG_FAULT } cfg_state_t;
    cfg_state_t cfg_q;
    logic cfg_valid, cfg_ready, cfg_rsp_valid, cfg_rsp_ready;
    logic [7:0] cfg_rsp_tag;
    logic [1:0] cfg_rsp_status;
    logic drain_open, drain_cfg_busy;
    logic axi_write_pending, axi_read_pending;
    logic axi_fault, axi_window_fault, axi_drain_fault;
    logic p146_protocol_fault, p146_result_access, egress_protocol_fault;
    logic export_published_q, host_ar_held_q, host_ar_taken_q;
    logic bridge_arvalid, bridge_arready;
    logic window_result_valid, window_result_corrected;
    logic [1:0] window_result_op;
    logic [GUARD_TAG_BITS-1:0] window_result_tag;
    logic [2:0] window_result_status;

    wire window_fault = (cfg_q == CFG_FAULT) || axi_fault || axi_window_fault
                     || axi_drain_fault || shared_guard_fault || (|phy_protocol_fault) || (|refresh_overdue);
    assign protocol_fault = p146_protocol_fault || egress_protocol_fault || window_fault;
    assign cfg_valid = !reset && cfg_q == CFG_OFFER;
    assign cfg_rsp_ready = !reset && cfg_q == CFG_WAIT && cfg_rsp_valid
                        && cfg_rsp_tag == CONFIG_TAG;
    assign window_installed = !reset && cfg_q == CFG_INSTALLED;
    assign export_published = !reset && export_published_q && !protocol_fault;
    assign host_read_access = export_published && !host_ar_taken_q;

    // A new host AR requires registered export permission. A previously
    // sampled stalled AR retains its stock offer and old R is never gated.
    wire host_ar_open = !reset && !host_ar_taken_q && (host_read_access || host_ar_held_q);
    assign bridge_arvalid = host_arvalid && host_ar_open;
    assign host_arready = bridge_arready && host_ar_open;

    always_ff @(posedge clk) begin
        if (reset) begin
            cfg_q <= CFG_OFFER;
            export_published_q <= 1'b0;
            host_ar_held_q <= 1'b0;
            host_ar_taken_q <= 1'b0;
        end else begin
            case (cfg_q)
                CFG_OFFER: if (cfg_valid && cfg_ready) cfg_q <= CFG_WAIT;
                CFG_WAIT: if (cfg_rsp_valid) begin
                    if (cfg_rsp_ready && cfg_rsp_status == 2'd0) cfg_q <= CFG_INSTALLED;
                    else cfg_q <= CFG_FAULT;
                end
                default: ;
            endcase
            if (export_result_valid && export_result_ready && export_result_status == 3'd0 && !protocol_fault)
                export_published_q <= 1'b1;
            host_ar_held_q <= bridge_arvalid && !bridge_arready;
            if (bridge_arvalid && bridge_arready)
                host_ar_taken_q <= 1'b1;
        end
    end

    logic [2:0] guard_req_valid, guard_req_ready, guard_rsp_valid, guard_rsp_ready, guard_rsp_corrected, guard_rsp_error;
    logic [1:0] req_op [3], rsp_op [3];
    logic [HBM_ADDR_WIDTH-1:0] req_beat [3];
    logic [GUARD_TAG_BITS-1:0] req_tag [3], rsp_tag_native [3];
    logic [511:0] req_data [3], rsp_data_native [3];
    logic [63:0] req_strobe [3];
    logic [1:0][1:0] source_req_op, source_rsp_op;
    logic [1:0][HBM_ADDR_WIDTH-1:0] source_req_beat;
    logic [1:0][GUARD_TAG_BITS-1:0] source_req_tag, source_rsp_tag;
    logic [1:0][511:0] source_req_data, source_rsp_data;
    logic [1:0][63:0] source_req_strobe;
    for (genvar s = 0; s < 2; ++s) begin : g_guard_source
        assign req_op[s] = source_req_op[s];
        assign req_beat[s] = source_req_beat[s];
        assign req_tag[s] = source_req_tag[s];
        assign req_data[s] = source_req_data[s];
        assign req_strobe[s] = source_req_strobe[s];
        assign source_rsp_op[s] = rsp_op[s];
        assign source_rsp_tag[s] = rsp_tag_native[s];
        assign source_rsp_data[s] = rsp_data_native[s];
    end
    logic  result_ld_valid;
    logic  result_ld_ready;
    logic [TMEM_TAG_W-1:0] result_ld_tag;
    logic  result_ld_rsp_valid;
    logic  result_ld_rsp_ready;
    logic [TMEM_TAG_W-1:0] result_ld_rsp_tag;
    tmem_status_e result_ld_rsp_status;
    logic [7:0][63:0] result_ld_rsp_data;
    logic [7:0] result_ld_rsp_lane_mask;
    logic  result_ld_rsp_last;
    logic  result_ld_rsp_ecc_ce;
    logic  result_ld_rsp_ecc_ue;
    logic  s_awvalid;
    logic  s_awready;
    logic [AXI_ADDR_BITS-1:0] s_awaddr;
    logic [AXI_ID_BITS-1:0] s_awid;
    logic [7:0] s_awlen;
    logic [2:0] s_awsize;
    logic [1:0] s_awburst;
    logic  s_awlock;
    logic  s_wvalid;
    logic  s_wready;
    logic [511:0] s_wdata;
    logic [63:0] s_wstrb;
    logic  s_wlast;
    logic  s_bvalid;
    logic  s_bready;
    logic [AXI_ID_BITS-1:0] s_bid;
    logic [1:0] s_bresp;

    VX_dxa_v2_guarded_gzip_tmem_i32_writeback_top u_pipeline (
        .clk                        (clk),
        .reset                      (reset),
        .cmd_valid                  (cmd_valid),
        .cmd_ready                  (cmd_ready),
        .cmd_tag                    (cmd_tag),
        .cmd_base                   (cmd_base),
        .cmd_bytes                  (cmd_bytes),
        .cmd_window_base            (SOURCE_FIRST),
        .cmd_window_end             (SOURCE_LIMIT),
        .source_terminal_allow      (source_terminal_allow),
        .gzip_terminal_allow        (gzip_terminal_allow),
        .guard_req_valid            (guard_req_valid[1:0]),
        .guard_req_ready            (guard_req_ready[1:0]),
        .guard_req_op               (source_req_op),
        .guard_req_beat             (source_req_beat),
        .guard_req_tag              (source_req_tag),
        .guard_req_data             (source_req_data),
        .guard_req_strobe           (source_req_strobe),
        .guard_rsp_valid            (guard_rsp_valid[1:0]),
        .guard_rsp_ready            (guard_rsp_ready[1:0]),
        .guard_rsp_op               (source_rsp_op),
        .guard_rsp_tag              (source_rsp_tag),
        .guard_rsp_data             (source_rsp_data),
        .guard_rsp_corrected        (guard_rsp_corrected[1:0]),
        .guard_rsp_error            (guard_rsp_error[1:0]),
        .guard_protocol_fault       (guard_protocol_fault),
        .source_protocol_fault      (source_protocol_fault),
        .rsp_valid                  (rsp_valid),
        .rsp_ready                  (rsp_ready),
        .rsp_tag                    (rsp_tag),
        .rsp_status                 (rsp_status),
        .allocation_ready           (allocation_ready),
        .allocation_fault           (allocation_fault),
        .published                  (published),
        .protocol_fault             (p146_protocol_fault),
        .compute_cmd_valid          (compute_cmd_valid),
        .compute_cmd_ready          (compute_cmd_ready),
        .compute_cmd_tag            (compute_cmd_tag),
        .ld_terminal_allow          (ld_terminal_allow),
        .array_terminal_allow       (array_terminal_allow),
        .tile_terminal_allow        (tile_terminal_allow),
        .result_valid               (result_valid),
        .result_ready               (result_ready),
        .result_tag                 (result_tag),
        .result_status              (result_status),
        .result_tile_paid           (result_tile_paid),
        .result_tile_status         (result_tile_status),
        .result_tile_flags          (result_tile_flags),
        .result_tmem_paid           (result_tmem_paid),
        .result_tmem_status         (result_tmem_status),
        .result_write_mask          (result_write_mask),
        .result_access              (p146_result_access),
        .result_ld_valid            (result_ld_valid),
        .result_ld_ready            (result_ld_ready),
        .result_ld_tag              (result_ld_tag),
        .result_ld_rsp_valid        (result_ld_rsp_valid),
        .result_ld_rsp_ready        (result_ld_rsp_ready),
        .result_ld_rsp_tag          (result_ld_rsp_tag),
        .result_ld_rsp_status       (result_ld_rsp_status),
        .result_ld_rsp_data         (result_ld_rsp_data),
        .result_ld_rsp_lane_mask    (result_ld_rsp_lane_mask),
        .result_ld_rsp_last         (result_ld_rsp_last),
        .result_ld_rsp_ecc_ce       (result_ld_rsp_ecc_ce),
        .result_ld_rsp_ecc_ue       (result_ld_rsp_ecc_ue)
    );

    VX_hbm3e_guarded_top #(.CLIENTS(3)) u_guarded (
        .phy_cmd_valid              (phy_cmd_valid),
        .phy_cmd_ready              (phy_cmd_ready),
        .phy_cmd_op                 (phy_cmd_op),
        .phy_cmd_bank               (phy_cmd_bank),
        .phy_cmd_row                (phy_cmd_row),
        .phy_cmd_col                (phy_cmd_col),
        .phy_cmd_token              (phy_cmd_token),
        .phy_cmd_wcode              (phy_cmd_wcode),
        .phy_cpl_valid              (phy_cpl_valid),
        .phy_cpl_ready              (phy_cpl_ready),
        .phy_cpl_token              (phy_cpl_token),
        .phy_cpl_rcode              (phy_cpl_rcode),
        .phy_cpl_error              (phy_cpl_error),
        .refresh_overdue            (refresh_overdue),
        .phy_protocol_fault         (phy_protocol_fault),
        .clk                        (clk),
        .reset                      (reset),
        .req_valid                  (guard_req_valid),
        .req_ready                  (guard_req_ready),
        .req_op                     (req_op),
        .req_beat                   (req_beat),
        .req_tag                    (req_tag),
        .req_data                   (req_data),
        .req_strobe                 (req_strobe),
        .rsp_valid                  (guard_rsp_valid),
        .rsp_ready                  (guard_rsp_ready),
        .rsp_op                     (rsp_op),
        .rsp_tag                    (rsp_tag_native),
        .rsp_data                   (rsp_data_native),
        .rsp_corrected              (guard_rsp_corrected),
        .rsp_error                  (guard_rsp_error),
        .guard_protocol_fault       (shared_guard_fault)
    );

    VX_hbm3e_axi_guarded_window_drain #(.AXI_ADDR_BITS(AXI_ADDR_BITS)) u_axi_window (
        .clk                        (clk),
        .reset                      (reset),
        .s_awvalid                  (s_awvalid),
        .s_awready                  (s_awready),
        .s_awaddr                   (s_awaddr),
        .s_awid                     (s_awid),
        .s_awlen                    (s_awlen),
        .s_awsize                   (s_awsize),
        .s_awburst                  (s_awburst),
        .s_awlock                   (s_awlock),
        .s_wvalid                   (s_wvalid),
        .s_wready                   (s_wready),
        .s_wdata                    (s_wdata),
        .s_wstrb                    (s_wstrb),
        .s_wlast                    (s_wlast),
        .s_bvalid                   (s_bvalid),
        .s_bready                   (s_bready),
        .s_bid                      (s_bid),
        .s_bresp                    (s_bresp),
        .s_arvalid                  (bridge_arvalid),
        .s_arready                  (bridge_arready),
        .s_araddr                   (host_araddr),
        .s_arid                     (host_arid),
        .s_arlen                    (host_arlen),
        .s_arsize                   (host_arsize),
        .s_arburst                  (host_arburst),
        .s_arlock                   (host_arlock),
        .s_rvalid                   (host_rvalid),
        .s_rready                   (host_rready),
        .s_rid                      (host_rid),
        .s_rdata                    (host_rdata),
        .s_rlast                    (host_rlast),
        .s_rresp                    (host_rresp),
        .cfg_valid                  (cfg_valid),
        .cfg_ready                  (cfg_ready),
        .cfg_enable                 (1'b1),
        .cfg_allow_read             (1'b1),
        .cfg_allow_write            (1'b1),
        .cfg_window_base            (EXPORT_FIRST),
        .cfg_window_end             (EXPORT_LIMIT),
        .cfg_tag                    (CONFIG_TAG),
        .cfg_rsp_valid              (cfg_rsp_valid),
        .cfg_rsp_ready              (cfg_rsp_ready),
        .cfg_rsp_tag                (cfg_rsp_tag),
        .cfg_rsp_status             (cfg_rsp_status),
        .guard_req_valid            (guard_req_valid[2]),
        .guard_req_ready            (guard_req_ready[2]),
        .guard_req_op               (req_op[2]),
        .guard_req_beat             (req_beat[2]),
        .guard_req_tag              (req_tag[2]),
        .guard_req_data             (req_data[2]),
        .guard_req_strobe           (req_strobe[2]),
        .guard_rsp_valid            (guard_rsp_valid[2]),
        .guard_rsp_ready            (guard_rsp_ready[2]),
        .guard_rsp_op               (rsp_op[2]),
        .guard_rsp_tag              (rsp_tag_native[2]),
        .guard_rsp_data             (rsp_data_native[2]),
        .guard_rsp_corrected        (guard_rsp_corrected[2]),
        .guard_rsp_error            (guard_rsp_error[2]),
        .window_open                (drain_open),
        .cfg_busy                   (drain_cfg_busy),
        .axi_write_pending          (axi_write_pending),
        .axi_read_pending           (axi_read_pending),
        .axi_protocol_fault         (axi_fault),
        .window_protocol_fault      (axi_window_fault),
        .drain_protocol_fault       (axi_drain_fault),
        .window_result_valid        (window_result_valid),
        .window_result_op           (window_result_op),
        .window_result_tag          (window_result_tag),
        .window_result_status       (window_result_status),
        .window_result_corrected    (window_result_corrected)
    );

    logic [1:0] egress_status;
    assign export_result_status = {1'b0, egress_status};

    VX_dxa_v2_tmem_result_egress_owner u_egress (
        .clk                        (clk),
        .reset                      (reset),
        .window_installed           (window_installed),
        .p146_protocol_fault        (p146_protocol_fault),
        .p146_result_access         (p146_result_access),
        .export_cmd_valid           (export_cmd_valid),
        .export_cmd_ready           (export_cmd_ready),
        .export_cmd_result_tag      (export_cmd_result_tag),
        .export_cmd_tag             (export_cmd_tag),
        .window_result_valid        (window_result_valid),
        .window_result_op           (window_result_op),
        .window_result_tag          (window_result_tag),
        .window_result_status       (window_result_status),
        .window_result_corrected    (window_result_corrected),
        .compute_fire               (compute_cmd_valid && compute_cmd_ready),
        .compute_tag                (compute_cmd_tag),
        .p146_result_fire           (result_valid && result_ready),
        .p146_result_tag            (result_tag),
        .p146_result_status         (result_status),
        .p146_result_tile_paid      (result_tile_paid),
        .p146_result_tile_status    (result_tile_status),
        .p146_result_tile_flags     (result_tile_flags),
        .p146_result_tmem_paid      (result_tmem_paid),
        .p146_result_tmem_status    (result_tmem_status),
        .p146_result_write_mask     (result_write_mask),
        .window_protocol_fault      (window_fault),
        .ld_terminal_allow          (export_ld_terminal_allow),
        .b_terminal_allow           (export_b_terminal_allow),
        .protocol_fault             (egress_protocol_fault),
        `UNUSED_PIN(busy),
        `UNUSED_PIN(parked),
        .result_ld_valid            (result_ld_valid),
        .result_ld_ready            (result_ld_ready),
        .result_ld_tag              (result_ld_tag),
        .result_ld_rsp_valid        (result_ld_rsp_valid),
        .result_ld_rsp_ready        (result_ld_rsp_ready),
        .result_ld_rsp_tag          (result_ld_rsp_tag),
        .result_ld_rsp_status       (result_ld_rsp_status),
        .result_ld_rsp_data         (result_ld_rsp_data),
        .result_ld_rsp_lane_mask    (result_ld_rsp_lane_mask),
        .result_ld_rsp_last         (result_ld_rsp_last),
        .result_ld_rsp_ecc_ce       (result_ld_rsp_ecc_ce),
        .result_ld_rsp_ecc_ue       (result_ld_rsp_ecc_ue),
        .s_awvalid                  (s_awvalid),
        .s_awready                  (s_awready),
        .s_awaddr                   (s_awaddr),
        .s_awid                     (s_awid),
        .s_awlen                    (s_awlen),
        .s_awsize                   (s_awsize),
        .s_awburst                  (s_awburst),
        .s_awlock                   (s_awlock),
        .s_wvalid                   (s_wvalid),
        .s_wready                   (s_wready),
        .s_wdata                    (s_wdata),
        .s_wstrb                    (s_wstrb),
        .s_wlast                    (s_wlast),
        .s_bvalid                   (s_bvalid),
        .s_bready                   (s_bready),
        .s_bid                      (s_bid),
        .s_bresp                    (s_bresp),
        .export_rsp_valid           (export_result_valid),
        .export_rsp_ready           (export_result_ready),
        .export_rsp_tag             (export_result_tag),
        .export_rsp_result_tag      (export_result_source_tag),
        .export_rsp_status          (egress_status),
        .export_rsp_ld_paid         (export_result_ld_paid),
        .export_rsp_ld_status       (export_result_ld_status),
        .export_rsp_ld_ecc_ce       (export_result_ld_ecc_ce),
        .export_rsp_ld_ecc_ue       (export_result_ld_ecc_ue),
        .export_rsp_b_paid          (export_result_axi_b_paid),
        .export_rsp_b_status        (export_result_axi_bresp),
        .export_rsp_write_paid      (export_result_window_paid),
        .export_rsp_write_status    (export_result_window_status)
    );

    `UNUSED_VAR (drain_open)
    `UNUSED_VAR (drain_cfg_busy)
    `UNUSED_VAR (axi_write_pending)
    `UNUSED_VAR (axi_read_pending)

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        bridge_arvalid && !bridge_arready |=> bridge_arvalid && $stable({
            host_araddr, host_arid, host_arlen, host_arsize, host_arburst, host_arlock}));
`endif
endmodule
