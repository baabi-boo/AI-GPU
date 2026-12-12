// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Optional guarded 64-byte load into one real exclusive TMEM allocation.
// One command per coordinated reset; the destination has no other writer.
// No consumer can take TMEM data before the verified public result pays.
module VX_dxa_v2_guarded_gzip_tmem_top
    import VX_tmem_pkg::*;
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

    input  logic ld_valid,
    output logic ld_ready,
    input  logic [TMEM_TAG_W-1:0] ld_tag,
    input  logic [TMEM_ROW_W-1:0] ld_row,
    input  logic [TMEM_COL_W-1:0] ld_col,
    output logic ld_rsp_valid,
    input logic ld_rsp_ready,
    output logic [TMEM_TAG_W-1:0] ld_rsp_tag,
    output tmem_status_e ld_rsp_status,
    output logic [7:0][63:0] ld_rsp_data,
    output logic [7:0] ld_rsp_lane_mask,
    output logic ld_rsp_last,
    output logic ld_rsp_ecc_ce,
    output logic ld_rsp_ecc_ue
);
    localparam logic [TMEM_REGION_ID_W-1:0] REGION_ID = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] OWNER_WARP = 5'd2;
    localparam logic [9:0] REGION_COLS = 10'd64;
    localparam logic [7:0] REGION_ROWS = 8'd32;

    typedef enum logic [1:0] { ALLOC_OFFER, ALLOC_WAIT, ALLOC_READY, ALLOC_FAULT } alloc_state_t;
    alloc_state_t alloc_state_q;
    tmem_alloc_req_t alloc_req;
    tmem_alloc_rsp_t alloc_rsp;
    logic alloc_valid, alloc_ready;
    logic started_q, published_q, ld_offer_held_q;
    logic record_cmd_ready, record_protocol_fault, import_protocol_fault;
    logic import_begin_ready;
    logic [1:0] import_result_status;
    logic tmem_ld_ready;

    assign alloc_req = '{is_dealloc: 1'b0, region_id: REGION_ID, col_offset: '0,
        num_columns: REGION_COLS, num_rows: REGION_ROWS, swizzle: TMEM_SWIZZLE_NONE,
        double_buf_en: 1'b0, owner_warp: OWNER_WARP};
    assign alloc_valid = !reset && (alloc_state_q == ALLOC_OFFER);
    assign allocation_ready = !reset && (alloc_state_q == ALLOC_READY);
    assign allocation_fault = !reset && (alloc_state_q == ALLOC_FAULT);
    wire verifier_fault = record_protocol_fault || source_protocol_fault || (|guard_protocol_fault);
    wire can_launch = allocation_ready && !started_q && !verifier_fault && import_begin_ready;
    assign cmd_ready = can_launch && record_cmd_ready;
    assign protocol_fault = allocation_fault || verifier_fault || import_protocol_fault;
    assign rsp_status = {1'b0, import_result_status};
    assign published = !reset && published_q && !protocol_fault;
    // A descriptor already offered to the stock queue must stay offered
    // through a later fault. The caller holds VALID and the descriptor fields
    // until READY. Quarantine blocks only subsequent offers.
    wire ld_offer_open = !reset && (published || ld_offer_held_q);
    wire tmem_ld_valid = ld_valid && ld_offer_open;
    assign ld_ready = ld_offer_open && tmem_ld_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            alloc_state_q <= ALLOC_OFFER;
            started_q <= 1'b0;
            published_q <= 1'b0;
            ld_offer_held_q <= 1'b0;
        end else begin
            case (alloc_state_q)
                ALLOC_OFFER: if (alloc_valid && alloc_ready) alloc_state_q <= ALLOC_WAIT;
                ALLOC_WAIT: if (alloc_rsp.valid) begin
                    if (alloc_rsp.status == TMEM_STATUS_OK && alloc_rsp.region_id == REGION_ID
                     && alloc_rsp.col_offset == '0 && alloc_rsp.num_columns == REGION_COLS
                     && alloc_rsp.buf_b_col_offset == '0) alloc_state_q <= ALLOC_READY;
                    else alloc_state_q <= ALLOC_FAULT;
                end
                default: ;
            endcase
            ld_offer_held_q <= tmem_ld_valid && !tmem_ld_ready;
            if (cmd_valid && cmd_ready) started_q <= 1'b1;
            if (rsp_valid && rsp_ready && rsp_status == 3'd0 && !protocol_fault) published_q <= 1'b1;
        end
    end

    logic record_rsp_valid;
    logic record_rsp_ready;
    logic [JOB_TAG_BITS-1:0] record_rsp_tag;
    logic [1:0] record_rsp_status;
    logic [511:0] record_rsp_record;
    logic record_rsp_source_valid;
    logic [1:0] record_rsp_source_status;
    logic [31:0] record_rsp_source_bytes;
    logic record_rsp_source_prefix_corrected;
    logic record_rsp_gzip_valid;
    logic [2:0] record_rsp_gzip_status;
    logic [2:0] record_rsp_raw_error;
    logic [6:0] record_rsp_staged_bytes;

    wire [55:0] unused_source_feed_audit;
    VX_de_gzip_readahead_record #(
        .ADDR_WIDTH (ADDR_WIDTH), .HBM_ADDR_WIDTH (HBM_ADDR_WIDTH),
        .JOB_TAG_BITS (JOB_TAG_BITS), .GUARD_TAG_BITS (GUARD_TAG_BITS),
        .READ_TAG (READ_TAG), .RECORD_BYTES (64)
    ) u_record (
        .source_feed_audit(unused_source_feed_audit),
        .clk                           (clk),
        .reset                         (reset),
        .cmd_valid                     (cmd_valid && can_launch),
        .cmd_ready                     (record_cmd_ready),
        .cmd_tag                       (cmd_tag),
        .cmd_base                      (cmd_base),
        .cmd_bytes                     (cmd_bytes),
        .cmd_window_base               (cmd_window_base),
        .cmd_window_end                (cmd_window_end),
        .source_terminal_allow         (source_terminal_allow),
        .gzip_terminal_allow           (gzip_terminal_allow),
        .guard_req_valid               (guard_req_valid),
        .guard_req_ready               (guard_req_ready),
        .guard_req_op                  (guard_req_op),
        .guard_req_beat                (guard_req_beat),
        .guard_req_tag                 (guard_req_tag),
        .guard_req_data                (guard_req_data),
        .guard_req_strobe              (guard_req_strobe),
        .guard_rsp_valid               (guard_rsp_valid),
        .guard_rsp_ready               (guard_rsp_ready),
        .guard_rsp_op                  (guard_rsp_op),
        .guard_rsp_tag                 (guard_rsp_tag),
        .guard_rsp_data                (guard_rsp_data),
        .guard_rsp_corrected           (guard_rsp_corrected),
        .guard_rsp_error               (guard_rsp_error),
        .guard_protocol_fault          (guard_protocol_fault),
        .source_protocol_fault         (source_protocol_fault),
        .rsp_valid                     (record_rsp_valid),
        .rsp_ready                     (record_rsp_ready),
        .rsp_tag                       (record_rsp_tag),
        .rsp_status                    (record_rsp_status),
        .rsp_record                    (record_rsp_record),
        .rsp_source_valid              (record_rsp_source_valid),
        .rsp_source_status             (record_rsp_source_status),
        .rsp_source_bytes              (record_rsp_source_bytes),
        .rsp_source_prefix_corrected   (record_rsp_source_prefix_corrected),
        .rsp_gzip_valid                (record_rsp_gzip_valid),
        .rsp_gzip_status               (record_rsp_gzip_status),
        .rsp_raw_error                 (record_rsp_raw_error),
        .rsp_staged_bytes              (record_rsp_staged_bytes),
        .protocol_fault                (record_protocol_fault)
    );

    logic [TMEM_NUM_BANKS-1:0] full_write_commit_valid;
    logic [TMEM_NUM_BANKS-1:0][TMEM_BANK_ADDR_W-1:0] full_write_commit_addr;
    logic [TMEM_NUM_BANKS-1:0][63:0] full_write_commit_data;
    `UNUSED_VAR (full_write_commit_addr[31:8])
    `UNUSED_VAR (full_write_commit_data[31:8])
    logic st_req_valid;
    logic st_req_ready;
    logic [TMEM_TAG_W-1:0] st_req_tag;
    logic [TMEM_REGION_ID_W-1:0] st_req_region_id;
    logic [4:0] st_req_warp_id;
    logic [TMEM_ROW_W-1:0] st_req_row_base;
    logic [TMEM_COL_W-1:0] st_req_col_base;
    logic [7:0] st_req_num_rows;
    logic [9:0] st_req_num_cols;
    logic st_req_col_major;
    logic st_req_cell32_mode;
    logic [7:0][63:0] st_req_data;
    logic [7:0][7:0] st_req_be;
    logic st_req_last;
    logic st_ack_valid;
    logic st_ack_ready;
    logic [TMEM_TAG_W-1:0] st_ack_tag;
    logic [4:0] st_ack_warp_id;
    tmem_status_e st_ack_status;

    VX_de_gzip64_tmem_import_owner u_import (
        .clk                           (clk),
        .reset                         (reset),
        .begin_ready                   (import_begin_ready),
        .begin_fire                    (cmd_valid && cmd_ready),
        .begin_tag                     (cmd_tag),
        .begin_source_bytes            (cmd_bytes),
        .de_protocol_fault             (verifier_fault),
        .de_rsp_valid                  (record_rsp_valid),
        .de_rsp_ready                  (record_rsp_ready),
        .de_rsp_tag                    (record_rsp_tag),
        .de_rsp_status                 (record_rsp_status),
        .de_rsp_record                 (record_rsp_record),
        .de_rsp_source_valid           (record_rsp_source_valid),
        .de_rsp_source_status          (record_rsp_source_status),
        .de_rsp_source_bytes           (record_rsp_source_bytes),
        .de_rsp_source_prefix_corrected (record_rsp_source_prefix_corrected),
        .de_rsp_gzip_valid             (record_rsp_gzip_valid),
        .de_rsp_gzip_status            (record_rsp_gzip_status),
        .de_rsp_raw_error              (record_rsp_raw_error),
        .de_rsp_staged_bytes           (record_rsp_staged_bytes),
        .full_write_commit_valid       (full_write_commit_valid),
        .full_write_commit_addr        (full_write_commit_addr[7:0]),
        .full_write_commit_data        (full_write_commit_data[7:0]),
        .st_req_valid                  (st_req_valid),
        .st_req_ready                  (st_req_ready),
        .st_req_tag                    (st_req_tag),
        .st_req_region_id              (st_req_region_id),
        .st_req_warp_id                (st_req_warp_id),
        .st_req_row_base               (st_req_row_base),
        .st_req_col_base               (st_req_col_base),
        .st_req_num_rows               (st_req_num_rows),
        .st_req_num_cols               (st_req_num_cols),
        .st_req_col_major              (st_req_col_major),
        .st_req_cell32_mode            (st_req_cell32_mode),
        .st_req_data                   (st_req_data),
        .st_req_be                     (st_req_be),
        .st_req_last                   (st_req_last),
        .st_ack_valid                  (st_ack_valid),
        .st_ack_ready                  (st_ack_ready),
        .st_ack_tag                    (st_ack_tag),
        .st_ack_warp_id                (st_ack_warp_id),
        .st_ack_status                 (st_ack_status),
        .result_valid                  (rsp_valid),
        .result_ready                  (rsp_ready),
        .result_tag                    (rsp_tag),
        .result_status                 (import_result_status),
        `UNUSED_PIN(result_de_status),
        `UNUSED_PIN(result_gzip_status),
        `UNUSED_PIN(result_raw_error),
        `UNUSED_PIN(result_source_prefix_corrected),
        `UNUSED_PIN(result_tmem_paid),
        `UNUSED_PIN(result_tmem_status),
        `UNUSED_PIN(result_write_mask),
        `UNUSED_PIN(busy),
        `UNUSED_PIN(parked),
        .protocol_fault                (import_protocol_fault)
    );

    VX_tmem_top #(
        .EXPORT_FULL_WRITE_COMMIT (1)
    ) u_tmem (
        .clk                           (clk),
        .reset                         (reset),
        .alloc_valid                   (alloc_valid),
        .alloc_ready                   (alloc_ready),
        .alloc_op                      (3'd0),
        .alloc_auto_place              (1'b0),
        .alloc_buddy_align             (1'b0),
        .alloc_strict_owner            (1'b1),
        .alloc_req                     (alloc_req),
        .alloc_rsp                     (alloc_rsp),
        `UNUSED_PIN(alloc_query_valid),
        `UNUSED_PIN(alloc_query_entry),
        .ld_desc_valid                 (tmem_ld_valid),
        .ld_desc_ready                 (tmem_ld_ready),
        .ld_desc_tag                   (ld_tag),
        .ld_desc_region_id             (REGION_ID),
        .ld_desc_warp_id               (OWNER_WARP),
        .ld_desc_row_base              (ld_row),
        .ld_desc_col_base              (ld_col),
        .ld_desc_num_rows              (8'd1),
        .ld_desc_num_cols              (10'd8),
        .ld_desc_elem_bytes            (2'd3),
        .ld_desc_col_major             ('0),
        .ld_desc_subbyte_shift         ('0),
        .ld_xform_en                   ('0),
        .ld_xform_mode                 ('0),
        .ld_xform_fmt                  ('0),
        .ld_xform_tile8x8              ('0),
        .ld_xform_unpack32             ('0),
        .ld_rsp_valid                  (ld_rsp_valid),
        .ld_rsp_ready                  (ld_rsp_ready),
        .ld_rsp_tag                    (ld_rsp_tag),
        `UNUSED_PIN(ld_rsp_warp_id),
        .ld_rsp_status                 (ld_rsp_status),
        .ld_rsp_data                   (ld_rsp_data),
        .ld_rsp_lane_mask              (ld_rsp_lane_mask),
        .ld_rsp_last                   (ld_rsp_last),
        .ld_rsp_ecc_ce                 (ld_rsp_ecc_ce),
        .ld_rsp_ecc_ue                 (ld_rsp_ecc_ue),
        .st_req_valid                  (st_req_valid),
        .st_req_ready                  (st_req_ready),
        .st_req_tag                    (st_req_tag),
        .st_req_region_id              (st_req_region_id),
        .st_req_warp_id                (st_req_warp_id),
        .st_req_row_base               (st_req_row_base),
        .st_req_col_base               (st_req_col_base),
        .st_req_num_rows               (st_req_num_rows),
        .st_req_num_cols               (st_req_num_cols),
        .st_req_col_major              (st_req_col_major),
        .st_req_cell32_mode            (st_req_cell32_mode),
        .st_req_data                   (st_req_data),
        .st_req_be                     (st_req_be),
        .st_req_last                   (st_req_last),
        .st_ack_valid                  (st_ack_valid),
        .st_ack_ready                  (st_ack_ready),
        .st_ack_tag                    (st_ack_tag),
        .st_ack_warp_id                (st_ack_warp_id),
        .st_ack_status                 (st_ack_status),
        .mma_req_valid                 ('0),
        `UNUSED_PIN(mma_req_ready),
        .mma_req_op                    (TMEM_OP_NOP),
        .mma_req_tag                   ('0),
        .mma_req_region_id             ('0),
        .mma_req_warp_id               ('0),
        .mma_req_row                   ('0),
        .mma_req_col                   ('0),
        .mma_req_swizzle               (TMEM_SWIZZLE_NONE),
        .mma_req_col_count             ('0),
        .mma_req_ping_pong_sel         ('0),
        .mma_req_wr_data               ('0),
        .mma_req_wr_be                 ('0),
        `UNUSED_PIN(mma_rsp_valid),
        .mma_rsp_ready                 ('0),
        `UNUSED_PIN(mma_rsp_op),
        `UNUSED_PIN(mma_rsp_tag),
        `UNUSED_PIN(mma_rsp_status),
        `UNUSED_PIN(mma_rsp_data),
        `UNUSED_PIN(mma_rsp_lane_mask),
        `UNUSED_PIN(mma_rsp_ecc_ce),
        `UNUSED_PIN(mma_rsp_ecc_ue),
        .wait_req_valid                ('0),
        `UNUSED_PIN(wait_req_ready),
        .wait_req_op                   (TMEM_OP_NOP),
        .wait_req_tag                  ('0),
        .wait_req_region_id            ('0),
        .wait_req_warp_id              ('0),
        .wait_req_scope_warp           ('0),
        .wait_req_barrier_id           ('0),
        .wait_req_barrier_phase        ('0),
        .peer_bar_valid                ('0),
        `UNUSED_PIN(peer_bar_ready),
        .peer_bar_id                   ('0),
        .peer_bar_phase                ('0),
        `UNUSED_PIN(bar_wakeup_valid),
        `UNUSED_PIN(bar_wakeup_id),
        `UNUSED_PIN(bar_wakeup_phase),
        `UNUSED_PIN(wait_rsp_valid),
        .wait_rsp_ready                ('0),
        `UNUSED_PIN(wait_rsp_op),
        `UNUSED_PIN(wait_rsp_tag),
        `UNUSED_PIN(wait_rsp_status),
        .cfg_weight_ld                 (4'd1),
        .cfg_weight_st                 (4'd1),
        .cfg_weight_mma                ('0),
        .cfg_strict_mma_prio           ('0),
        .cfg_starve_limit              (5'd8),
        .ecc_inj_en                    ('0),
        .ecc_inj_bank                  ('0),
        .ecc_inj_mask                  ('0),
        .scrub_en                      ('0),
        .perf_clear                    ('0),
        `UNUSED_PIN(deadlock_fault_out),
        `UNUSED_PIN(bounds_fault_out),
        `UNUSED_PIN(bounds_fault_reason_out),
        `UNUSED_PIN(perf_cnt_out),
        `UNUSED_PIN(ecc_ce_count_out),
        `UNUSED_PIN(ecc_ue_count_out),
        `UNUSED_PIN(occupied_granules_out),
        `UNUSED_PIN(peak_granules_out),
        .full_write_commit_valid       (full_write_commit_valid),
        .full_write_commit_addr        (full_write_commit_addr),
        .full_write_commit_data        (full_write_commit_data),
        `UNUSED_PIN(full_write_origin_valid), `UNUSED_PIN(full_write_origin_token),
        `UNUSED_PIN(full_write_origin_conflict)
    );
endmodule
