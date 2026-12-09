// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Optional one-shot signed INT8 tile from a previously published TMEM record.
// Whole data path is real: guarded codec, TMEM commit/read, then stock array.
module VX_dxa_v2_guarded_gzip_tmem_i8_tile_top
    import VX_tmem_pkg::*, VX_tcu_v2_pkg::*;
#(
    parameter int ADDR_WIDTH = 48,
    parameter int HBM_ADDR_WIDTH = 25,
    parameter int GUARD_TAG_BITS = 8,
    parameter logic [GUARD_TAG_BITS-1:0] READ_TAG = GUARD_TAG_BITS'(8'hd0),
    localparam int JOB_TAG_BITS = TMEM_TAG_W,
    localparam int WINDOW_BITS = HBM_ADDR_WIDTH + 7
) (
    input wire clk,
    input wire reset,
    input wire cmd_valid,
    output wire cmd_ready,
    input wire [JOB_TAG_BITS-1:0] cmd_tag,
    input wire [ADDR_WIDTH-1:0] cmd_base,
    input wire [31:0] cmd_bytes,
    input wire [WINDOW_BITS-1:0] cmd_window_base,
    input wire [WINDOW_BITS-1:0] cmd_window_end,
    input wire source_terminal_allow,
    input wire gzip_terminal_allow,
    output wire [1:0] guard_req_valid,
    input wire [1:0] guard_req_ready,
    output wire [1:0][1:0] guard_req_op,
    output wire [1:0][HBM_ADDR_WIDTH-1:0] guard_req_beat,
    output wire [1:0][GUARD_TAG_BITS-1:0] guard_req_tag,
    output wire [1:0][511:0] guard_req_data,
    output wire [1:0][63:0] guard_req_strobe,
    input wire [1:0] guard_rsp_valid,
    output wire [1:0] guard_rsp_ready,
    input wire [1:0][1:0] guard_rsp_op,
    input wire [1:0][GUARD_TAG_BITS-1:0] guard_rsp_tag,
    input wire [1:0][511:0] guard_rsp_data,
    input wire [1:0] guard_rsp_corrected,
    input wire [1:0] guard_rsp_error,
    output wire [1:0] guard_protocol_fault,
    output wire source_protocol_fault,

    output logic rsp_valid,
    input  logic rsp_ready,
    output logic [JOB_TAG_BITS-1:0] rsp_tag,
    output logic [2:0] rsp_status,

    output logic allocation_ready,
    output logic allocation_fault,
    output logic published,
    output logic protocol_fault,

    input  logic compute_cmd_valid,
    output logic compute_cmd_ready,
    input  logic [7:0] compute_cmd_tag,
    input  logic ld_terminal_allow,
    input  logic array_terminal_allow,

    output logic tile_rsp_valid,
    input  logic tile_rsp_ready,
    output logic [7:0] tile_rsp_tag,
    output logic [1:0] tile_rsp_status,
    output logic [3:0][3:0][31:0] tile_rsp_data,
    output tcu_v2_fp_flags_t tile_rsp_flags,
    output logic tile_rsp_ld_paid,
    output tmem_status_e tile_rsp_ld_status,
    output logic tile_rsp_ld_ecc_ce,
    output logic tile_rsp_ld_ecc_ue
);
    logic import_protocol_fault, consumer_protocol_fault;
    assign protocol_fault = import_protocol_fault || consumer_protocol_fault;

    logic ld_valid, ld_ready;
    logic [TMEM_TAG_W-1:0] ld_tag;
    logic [TMEM_ROW_W-1:0] ld_row;
    logic [TMEM_COL_W-1:0] ld_col;
    logic ld_rsp_valid, ld_rsp_ready, ld_rsp_last, ld_rsp_ecc_ce, ld_rsp_ecc_ue;
    logic [TMEM_TAG_W-1:0] ld_rsp_tag;
    tmem_status_e ld_rsp_status;
    logic [7:0][63:0] ld_rsp_data;
    logic [7:0] ld_rsp_lane_mask;

    logic uop_valid, uop_ready;
    tcu_v2_uop_t uop_in;
    logic [3:0][255:0] a_tile_in, b_tile_in;
    logic [3:0][7:0] scale_a_in, scale_b_in;
    logic [3:0][3:0][31:0] c_tile_in;
    logic [3:0][31:0] bias_in;
    logic array_out_valid, array_out_ready;
    logic [3:0][3:0][31:0] array_out_data;
    logic [7:0] array_out_tag;
    tcu_v2_fp_flags_t array_out_flags;

    VX_dxa_v2_guarded_gzip_tmem_top #(
        .ADDR_WIDTH (ADDR_WIDTH), .HBM_ADDR_WIDTH (HBM_ADDR_WIDTH),
        .GUARD_TAG_BITS (GUARD_TAG_BITS), .READ_TAG (READ_TAG)
    ) u_import (
        .clk                      (clk),
        .reset                    (reset),
        .cmd_valid                (cmd_valid),
        .cmd_ready                (cmd_ready),
        .cmd_tag                  (cmd_tag),
        .cmd_base                 (cmd_base),
        .cmd_bytes                (cmd_bytes),
        .cmd_window_base          (cmd_window_base),
        .cmd_window_end           (cmd_window_end),
        .source_terminal_allow    (source_terminal_allow),
        .gzip_terminal_allow      (gzip_terminal_allow),
        .guard_req_valid          (guard_req_valid),
        .guard_req_ready          (guard_req_ready),
        .guard_req_op             (guard_req_op),
        .guard_req_beat           (guard_req_beat),
        .guard_req_tag            (guard_req_tag),
        .guard_req_data           (guard_req_data),
        .guard_req_strobe         (guard_req_strobe),
        .guard_rsp_valid          (guard_rsp_valid),
        .guard_rsp_ready          (guard_rsp_ready),
        .guard_rsp_op             (guard_rsp_op),
        .guard_rsp_tag            (guard_rsp_tag),
        .guard_rsp_data           (guard_rsp_data),
        .guard_rsp_corrected      (guard_rsp_corrected),
        .guard_rsp_error          (guard_rsp_error),
        .guard_protocol_fault     (guard_protocol_fault),
        .source_protocol_fault    (source_protocol_fault),
        .rsp_valid                (rsp_valid),
        .rsp_ready                (rsp_ready),
        .rsp_tag                  (rsp_tag),
        .rsp_status               (rsp_status),
        .allocation_ready         (allocation_ready),
        .allocation_fault         (allocation_fault),
        .published                (published),
        .protocol_fault           (import_protocol_fault),
        .ld_valid                 (ld_valid),
        .ld_ready                 (ld_ready),
        .ld_tag                   (ld_tag),
        .ld_row                   (ld_row),
        .ld_col                   (ld_col),
        .ld_rsp_valid             (ld_rsp_valid),
        .ld_rsp_ready             (ld_rsp_ready),
        .ld_rsp_tag               (ld_rsp_tag),
        .ld_rsp_status            (ld_rsp_status),
        .ld_rsp_data              (ld_rsp_data),
        .ld_rsp_lane_mask         (ld_rsp_lane_mask),
        .ld_rsp_last              (ld_rsp_last),
        .ld_rsp_ecc_ce            (ld_rsp_ecc_ce),
        .ld_rsp_ecc_ue            (ld_rsp_ecc_ue)
    );

    VX_dxa_v2_tmem_i8_tile_consumer u_consumer (
        .clk                      (clk),
        .reset                    (reset),
        .published                (published),
        .import_protocol_fault    (import_protocol_fault),
        .ld_terminal_allow        (ld_terminal_allow),
        .array_terminal_allow     (array_terminal_allow),
        .cmd_valid                (compute_cmd_valid),
        .cmd_ready                (compute_cmd_ready),
        .cmd_desc_id              (compute_cmd_tag),
        .rsp_valid                (tile_rsp_valid),
        .rsp_ready                (tile_rsp_ready),
        .rsp_desc_id              (tile_rsp_tag),
        .rsp_status               (tile_rsp_status),
        .rsp_d_tile               (tile_rsp_data),
        .rsp_flags                (tile_rsp_flags),
        .rsp_ld_paid              (tile_rsp_ld_paid),
        .rsp_ld_status            (tile_rsp_ld_status),
        .rsp_ld_ecc_ce            (tile_rsp_ld_ecc_ce),
        .rsp_ld_ecc_ue            (tile_rsp_ld_ecc_ue),
        `UNUSED_PIN(busy),
        `UNUSED_PIN(parked),
        .protocol_fault           (consumer_protocol_fault),
        .ld_valid                 (ld_valid),
        .ld_ready                 (ld_ready),
        .ld_tag                   (ld_tag),
        .ld_row                   (ld_row),
        .ld_col                   (ld_col),
        .ld_rsp_valid             (ld_rsp_valid),
        .ld_rsp_ready             (ld_rsp_ready),
        .ld_rsp_tag               (ld_rsp_tag),
        .ld_rsp_status            (ld_rsp_status),
        .ld_rsp_data              (ld_rsp_data),
        .ld_rsp_lane_mask         (ld_rsp_lane_mask),
        .ld_rsp_last              (ld_rsp_last),
        .ld_rsp_ecc_ce            (ld_rsp_ecc_ce),
        .ld_rsp_ecc_ue            (ld_rsp_ecc_ue),
        .uop_valid                (uop_valid),
        .uop_ready                (uop_ready),
        .uop_in                   (uop_in),
        .a_tile_in                (a_tile_in),
        .b_tile_in                (b_tile_in),
        .scale_a_in               (scale_a_in),
        .scale_b_in               (scale_b_in),
        .c_tile_in                (c_tile_in),
        .bias_in                  (bias_in),
        .out_valid                (array_out_valid),
        .out_ready                (array_out_ready),
        .d_tile_out               (array_out_data),
        .out_desc_id              (array_out_tag),
        .flags_out                (array_out_flags)
    );

    VX_tcu_v2_systolic_top #(.ARRAY_M(4), .ARRAY_N(4), .ARRAY_K(8)) u_array (
        .clk                      (clk),
        .reset                    (reset),
        .uop_valid                (uop_valid),
        .uop_ready                (uop_ready),
        .uop_in                   (uop_in),
        .a_tile_in                (a_tile_in),
        .b_tile_in                (b_tile_in),
        .scale_a_in               (scale_a_in),
        .scale_b_in               (scale_b_in),
        .c_tile_in                (c_tile_in),
        .bias_in                  (bias_in),
        .out_valid                (array_out_valid),
        .out_ready                (array_out_ready),
        .d_tile_out               (array_out_data),
        .out_desc_id              (array_out_tag),
        .flags_out                (array_out_flags),
        `UNUSED_PIN(busy),
        `UNUSED_PIN(active_cycles_out)
    );
endmodule
