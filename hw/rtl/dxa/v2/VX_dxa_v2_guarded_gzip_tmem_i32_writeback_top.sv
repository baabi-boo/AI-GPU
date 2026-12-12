// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// A one-shot guarded import, real INT8 tile, and verified result store in
// the same exclusive TMEM allocation. The original optional profiles remain
// independent; this composition shares their existing product leaves.
module VX_dxa_v2_guarded_gzip_tmem_i32_writeback_top
    import VX_tmem_pkg::*, VX_tcu_v2_pkg::*, VX_dxa_v2_tmem_shared_ports_pkg::*;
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
    output logic result_access,

    input  logic result_ld_valid,
    output logic result_ld_ready,
    input  logic [TMEM_TAG_W-1:0] result_ld_tag,
    output logic result_ld_rsp_valid,
    input  logic result_ld_rsp_ready,
    output logic [TMEM_TAG_W-1:0] result_ld_rsp_tag,
    output tmem_status_e result_ld_rsp_status,
    output logic [7:0][63:0] result_ld_rsp_data,
    output logic [7:0] result_ld_rsp_lane_mask,
    output logic result_ld_rsp_last,
    output logic result_ld_rsp_ecc_ce,
    output logic result_ld_rsp_ecc_ue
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
    logic started_q, published_q;
    logic record_cmd_ready, record_protocol_fault, import_protocol_fault;
    logic import_begin_ready;
    logic [1:0] import_result_status;
    logic old_import_fault, route_fault, compute_fault, writeback_fault;

    assign alloc_req = '{is_dealloc: 1'b0, region_id: REGION_ID, col_offset: '0,
        num_columns: REGION_COLS, num_rows: REGION_ROWS, swizzle: TMEM_SWIZZLE_NONE,
        double_buf_en: 1'b0, owner_warp: OWNER_WARP};
    assign alloc_valid = !reset && (alloc_state_q == ALLOC_OFFER);
    assign allocation_ready = !reset && (alloc_state_q == ALLOC_READY);
    assign allocation_fault = !reset && (alloc_state_q == ALLOC_FAULT);
    wire verifier_fault = record_protocol_fault || source_protocol_fault || (|guard_protocol_fault);
    wire can_launch = allocation_ready && !started_q && !verifier_fault && !route_fault && import_begin_ready;
    assign cmd_ready = can_launch && record_cmd_ready;
    assign old_import_fault = allocation_fault || verifier_fault || import_protocol_fault;
    assign protocol_fault = old_import_fault || compute_fault || writeback_fault || route_fault;
    assign rsp_status = {1'b0, import_result_status};
    assign published = !reset && published_q && !old_import_fault && !route_fault;
    wire import_retired = rsp_valid && rsp_ready && rsp_status == 3'd0 && !old_import_fault && !route_fault;
    wire result_retired = result_valid && result_ready && result_status == 2'd0 && !protocol_fault;

    always_ff @(posedge clk) begin
        if (reset) begin
            alloc_state_q <= ALLOC_OFFER;
            started_q <= 1'b0;
            published_q <= 1'b0;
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
            if (cmd_valid && cmd_ready) started_q <= 1'b1;
            if (import_retired) published_q <= 1'b1;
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


    logic [1:0] owner_st_valid, owner_st_ready, owner_st_ack_valid, owner_st_ack_ready;
    tile_store_t [1:0] owner_st;
    tile_store_ack_t [1:0] owner_st_ack;
    tile_full_commit_t [1:0] owner_commit;
    logic stock_st_valid, stock_st_ready, stock_st_ack_valid, stock_st_ack_ready;
    tile_store_t stock_st;
    tile_store_ack_t stock_st_ack;
    tile_full_commit_t stock_commit;
    logic [TMEM_NUM_BANKS-1:0][TMEM_BANK_ADDR_W-1:0] bank_commit_addr;
    logic [TMEM_NUM_BANKS-1:0][63:0] bank_commit_data;
    assign stock_commit.addr = bank_commit_addr[7:0];
    assign stock_commit.data = bank_commit_data[7:0];
    `UNUSED_VAR (bank_commit_addr[TMEM_NUM_BANKS-1:8])
    `UNUSED_VAR (bank_commit_data[TMEM_NUM_BANKS-1:8])

    logic [1:0] owner_ld_valid, owner_ld_ready, owner_ld_rsp_valid, owner_ld_rsp_ready;
    tile_load_t [1:0] owner_ld;
    tile_load_rsp_t [1:0] owner_ld_rsp;
    logic stock_ld_valid, stock_ld_ready, stock_ld_rsp_valid, stock_ld_rsp_ready;
    tile_load_t stock_ld;
    tile_load_rsp_t stock_ld_rsp;
    assign owner_ld_valid[1] = result_ld_valid;
    assign result_ld_ready = owner_ld_ready[1];
    assign owner_ld[1] = '{tag: result_ld_tag, row: TMEM_ROW_W'(4), col: '0};
    assign result_ld_rsp_valid = owner_ld_rsp_valid[1];
    assign owner_ld_rsp_ready[1] = result_ld_rsp_ready;
    assign result_ld_rsp_tag = owner_ld_rsp[1].tag;
    assign result_ld_rsp_status = owner_ld_rsp[1].status;
    assign result_ld_rsp_data = owner_ld_rsp[1].data;
    assign result_ld_rsp_lane_mask = owner_ld_rsp[1].lane_mask;
    assign result_ld_rsp_last = owner_ld_rsp[1].last;
    assign result_ld_rsp_ecc_ce = owner_ld_rsp[1].ecc_ce;
    assign result_ld_rsp_ecc_ue = owner_ld_rsp[1].ecc_ue;
    `UNUSED_VAR (owner_ld_rsp[0].warp_id)
    `UNUSED_VAR (owner_ld_rsp[1].warp_id)

    logic calc_cmd_ready, writer_begin_ready;
    assign compute_cmd_ready = calc_cmd_ready && writer_begin_ready && published;
    wire compute_take = compute_cmd_valid && compute_cmd_ready;
    logic tile_rsp_valid, tile_rsp_ready, tile_rsp_ld_paid, tile_rsp_ld_ecc_ce, tile_rsp_ld_ecc_ue;
    logic [7:0] tile_rsp_tag;
    logic [1:0] tile_rsp_status;
    logic [3:0][3:0][31:0] tile_rsp_data;
    tcu_v2_fp_flags_t tile_rsp_flags;
    tmem_status_e tile_rsp_ld_status;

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


    VX_de_gzip64_tmem_import_owner u_import (
        .clk                         (clk),
        .reset                       (reset),
        .begin_ready                 (import_begin_ready),
        .begin_fire                  (cmd_valid && cmd_ready),
        .begin_tag                   (cmd_tag),
        .begin_source_bytes          (cmd_bytes),
        .de_protocol_fault           (verifier_fault),
        .de_rsp_valid                (record_rsp_valid),
        .de_rsp_ready                (record_rsp_ready),
        .de_rsp_tag                  (record_rsp_tag),
        .de_rsp_status               (record_rsp_status),
        .de_rsp_record               (record_rsp_record),
        .de_rsp_source_valid         (record_rsp_source_valid),
        .de_rsp_source_status        (record_rsp_source_status),
        .de_rsp_source_bytes         (record_rsp_source_bytes),
        .de_rsp_source_prefix_corrected (record_rsp_source_prefix_corrected),
        .de_rsp_gzip_valid           (record_rsp_gzip_valid),
        .de_rsp_gzip_status          (record_rsp_gzip_status),
        .de_rsp_raw_error            (record_rsp_raw_error),
        .de_rsp_staged_bytes         (record_rsp_staged_bytes),
        .full_write_commit_valid     (owner_commit[0].valid),
        .full_write_commit_addr      (owner_commit[0].addr),
        .full_write_commit_data      (owner_commit[0].data),
        .st_req_valid                (owner_st_valid[0]),
        .st_req_ready                (owner_st_ready[0]),
        .st_req_tag                  (owner_st[0].tag),
        .st_req_region_id            (owner_st[0].region_id),
        .st_req_warp_id              (owner_st[0].warp_id),
        .st_req_row_base             (owner_st[0].row_base),
        .st_req_col_base             (owner_st[0].col_base),
        .st_req_num_rows             (owner_st[0].num_rows),
        .st_req_num_cols             (owner_st[0].num_cols),
        .st_req_col_major            (owner_st[0].col_major),
        .st_req_cell32_mode          (owner_st[0].cell32_mode),
        .st_req_data                 (owner_st[0].data),
        .st_req_be                   (owner_st[0].byte_en),
        .st_req_last                 (owner_st[0].last),
        .st_ack_valid                (owner_st_ack_valid[0]),
        .st_ack_ready                (owner_st_ack_ready[0]),
        .st_ack_tag                  (owner_st_ack[0].tag),
        .st_ack_warp_id              (owner_st_ack[0].warp_id),
        .st_ack_status               (owner_st_ack[0].status),
        .result_valid                (rsp_valid),
        .result_ready                (rsp_ready),
        .result_tag                  (rsp_tag),
        .result_status               (import_result_status),
        `UNUSED_PIN(result_de_status),
        `UNUSED_PIN(result_gzip_status),
        `UNUSED_PIN(result_raw_error),
        `UNUSED_PIN(result_source_prefix_corrected),
        `UNUSED_PIN(result_tmem_paid),
        `UNUSED_PIN(result_tmem_status),
        `UNUSED_PIN(result_write_mask),
        `UNUSED_PIN(busy),
        `UNUSED_PIN(parked),
        .protocol_fault              (import_protocol_fault)
    );

    VX_dxa_v2_tmem_i8_tile_consumer u_consumer (
        .clk                         (clk),
        .reset                       (reset),
        .published                   (published),
        .import_protocol_fault       (old_import_fault || route_fault),
        .ld_terminal_allow           (ld_terminal_allow),
        .array_terminal_allow        (array_terminal_allow),
        .cmd_valid                   (compute_cmd_valid && writer_begin_ready && published),
        .cmd_ready                   (calc_cmd_ready),
        .cmd_desc_id                 (compute_cmd_tag),
        .rsp_valid                   (tile_rsp_valid),
        .rsp_ready                   (tile_rsp_ready),
        .rsp_desc_id                 (tile_rsp_tag),
        .rsp_status                  (tile_rsp_status),
        .rsp_d_tile                  (tile_rsp_data),
        .rsp_flags                   (tile_rsp_flags),
        .rsp_ld_paid                 (tile_rsp_ld_paid),
        .rsp_ld_status               (tile_rsp_ld_status),
        .rsp_ld_ecc_ce               (tile_rsp_ld_ecc_ce),
        .rsp_ld_ecc_ue               (tile_rsp_ld_ecc_ue),
        `UNUSED_PIN(busy),
        `UNUSED_PIN(parked),
        .protocol_fault              (compute_fault),
        .ld_valid                    (owner_ld_valid[0]),
        .ld_ready                    (owner_ld_ready[0]),
        .ld_tag                      (owner_ld[0].tag),
        .ld_row                      (owner_ld[0].row),
        .ld_col                      (owner_ld[0].col),
        .ld_rsp_valid                (owner_ld_rsp_valid[0]),
        .ld_rsp_ready                (owner_ld_rsp_ready[0]),
        .ld_rsp_tag                  (owner_ld_rsp[0].tag),
        .ld_rsp_status               (owner_ld_rsp[0].status),
        .ld_rsp_data                 (owner_ld_rsp[0].data),
        .ld_rsp_lane_mask            (owner_ld_rsp[0].lane_mask),
        .ld_rsp_last                 (owner_ld_rsp[0].last),
        .ld_rsp_ecc_ce               (owner_ld_rsp[0].ecc_ce),
        .ld_rsp_ecc_ue               (owner_ld_rsp[0].ecc_ue),
        .uop_valid                   (uop_valid),
        .uop_ready                   (uop_ready),
        .uop_in                      (uop_in),
        .a_tile_in                   (a_tile_in),
        .b_tile_in                   (b_tile_in),
        .scale_a_in                  (scale_a_in),
        .scale_b_in                  (scale_b_in),
        .c_tile_in                   (c_tile_in),
        .bias_in                     (bias_in),
        .out_valid                   (array_out_valid),
        .out_ready                   (array_out_ready),
        .d_tile_out                  (array_out_data),
        .out_desc_id                 (array_out_tag),
        .flags_out                   (array_out_flags)
    );

    VX_tcu_v2_systolic_top #(.ARRAY_M(4), .ARRAY_N(4), .ARRAY_K(8)) u_array (
        .clk                         (clk),
        .reset                       (reset),
        .uop_valid                   (uop_valid),
        .uop_ready                   (uop_ready),
        .uop_in                      (uop_in),
        .a_tile_in                   (a_tile_in),
        .b_tile_in                   (b_tile_in),
        .scale_a_in                  (scale_a_in),
        .scale_b_in                  (scale_b_in),
        .c_tile_in                   (c_tile_in),
        .bias_in                     (bias_in),
        .out_valid                   (array_out_valid),
        .out_ready                   (array_out_ready),
        .d_tile_out                  (array_out_data),
        .out_desc_id                 (array_out_tag),
        .flags_out                   (array_out_flags),
        `UNUSED_PIN(busy),
        `UNUSED_PIN(active_cycles_out)
    );

    VX_dxa_v2_tmem_i32_tile_writeback_owner u_writeback (
        .clk                         (clk),
        .reset                       (reset),
        .published                   (published),
        .tile_terminal_allow         (tile_terminal_allow),
        .tile_rsp_valid              (tile_rsp_valid),
        .tile_rsp_ready              (tile_rsp_ready),
        .tile_rsp_tag                (tile_rsp_tag),
        .tile_rsp_status             (tile_rsp_status),
        .tile_rsp_data               (tile_rsp_data),
        .tile_rsp_flags              (tile_rsp_flags),
        .tile_rsp_ld_paid            (tile_rsp_ld_paid),
        .tile_rsp_ld_status          (tile_rsp_ld_status),
        .tile_rsp_ld_ecc_ce          (tile_rsp_ld_ecc_ce),
        .tile_rsp_ld_ecc_ue          (tile_rsp_ld_ecc_ue),
        .result_valid                (result_valid),
        .result_ready                (result_ready),
        .result_tag                  (result_tag),
        .result_status               (result_status),
        .result_tile_paid            (result_tile_paid),
        .result_tile_status          (result_tile_status),
        .result_tile_flags           (result_tile_flags),
        .result_tmem_paid            (result_tmem_paid),
        .result_tmem_status          (result_tmem_status),
        .result_write_mask           (result_write_mask),
        .tile_protocol_fault         (old_import_fault || route_fault || compute_fault),
        .begin_ready                 (writer_begin_ready),
        .begin_fire                  (compute_take),
        .begin_tag                   (compute_cmd_tag),
        .protocol_fault              (writeback_fault),
        `UNUSED_PIN(busy),
        `UNUSED_PIN(parked),
        .st_req_tag                  (owner_st[1].tag),
        .st_req_region_id            (owner_st[1].region_id),
        .st_req_warp_id              (owner_st[1].warp_id),
        .st_req_row_base             (owner_st[1].row_base),
        .st_req_col_base             (owner_st[1].col_base),
        .st_req_num_rows             (owner_st[1].num_rows),
        .st_req_num_cols             (owner_st[1].num_cols),
        .st_req_col_major            (owner_st[1].col_major),
        .st_req_cell32_mode          (owner_st[1].cell32_mode),
        .st_req_data                 (owner_st[1].data),
        .st_req_be                   (owner_st[1].byte_en),
        .st_req_last                 (owner_st[1].last),
        .st_ack_tag                  (owner_st_ack[1].tag),
        .st_ack_warp_id              (owner_st_ack[1].warp_id),
        .st_ack_status               (owner_st_ack[1].status),
        .full_write_commit_valid     (owner_commit[1].valid),
        .full_write_commit_addr      (owner_commit[1].addr),
        .full_write_commit_data      (owner_commit[1].data),
        .st_req_valid                (owner_st_valid[1]),
        .st_req_ready                (owner_st_ready[1]),
        .st_ack_valid                (owner_st_ack_valid[1]),
        .st_ack_ready                (owner_st_ack_ready[1])
    );

    VX_dxa_v2_tmem_tile_router u_router (
        .clk                         (clk),
        .reset                       (reset),
        .import_retired              (import_retired),
        .result_retired              (result_retired),
        .owner_st_valid              (owner_st_valid),
        .owner_st_ready              (owner_st_ready),
        .owner_st                    (owner_st),
        .owner_st_ack_valid          (owner_st_ack_valid),
        .owner_st_ack_ready          (owner_st_ack_ready),
        .owner_st_ack                (owner_st_ack),
        .owner_commit                (owner_commit),
        .stock_st_valid              (stock_st_valid),
        .stock_st_ready              (stock_st_ready),
        .stock_st                    (stock_st),
        .stock_st_ack_valid          (stock_st_ack_valid),
        .stock_st_ack_ready          (stock_st_ack_ready),
        .stock_st_ack                (stock_st_ack),
        .stock_commit                (stock_commit),
        .owner_ld_valid              (owner_ld_valid),
        .owner_ld_ready              (owner_ld_ready),
        .owner_ld                    (owner_ld),
        .owner_ld_rsp_valid          (owner_ld_rsp_valid),
        .owner_ld_rsp_ready          (owner_ld_rsp_ready),
        .owner_ld_rsp                (owner_ld_rsp),
        .stock_ld_valid              (stock_ld_valid),
        .stock_ld_ready              (stock_ld_ready),
        .stock_ld                    (stock_ld),
        .stock_ld_rsp_valid          (stock_ld_rsp_valid),
        .stock_ld_rsp_ready          (stock_ld_rsp_ready),
        .stock_ld_rsp                (stock_ld_rsp),
        .result_access               (result_access),
        .block_new                   (old_import_fault || compute_fault || writeback_fault),
        .route_protocol_fault        (route_fault)
    );

    VX_tmem_top #(.EXPORT_FULL_WRITE_COMMIT (1)) u_tmem (
        .clk                         (clk),
        .reset                       (reset),
        .alloc_valid                 (alloc_valid),
        .alloc_ready                 (alloc_ready),
        .alloc_op                    (3'd0),
        .alloc_auto_place            (1'b0),
        .alloc_buddy_align           (1'b0),
        .alloc_strict_owner          (1'b1),
        .alloc_req                   (alloc_req),
        .alloc_rsp                   (alloc_rsp),
        `UNUSED_PIN(alloc_query_valid),
        `UNUSED_PIN(alloc_query_entry),
        .ld_desc_valid               (stock_ld_valid),
        .ld_desc_ready               (stock_ld_ready),
        .ld_desc_tag                 (stock_ld.tag),
        .ld_desc_region_id           (REGION_ID),
        .ld_desc_warp_id             (OWNER_WARP),
        .ld_desc_row_base            (stock_ld.row),
        .ld_desc_col_base            (stock_ld.col),
        .ld_desc_num_rows            (8'd1),
        .ld_desc_num_cols            (10'd8),
        .ld_desc_elem_bytes          (2'd3),
        .ld_desc_col_major           ('0),
        .ld_desc_subbyte_shift       ('0),
        .ld_xform_en                 ('0),
        .ld_xform_mode               ('0),
        .ld_xform_fmt                ('0),
        .ld_xform_tile8x8            ('0),
        .ld_xform_unpack32           ('0),
        .ld_rsp_valid                (stock_ld_rsp_valid),
        .ld_rsp_ready                (stock_ld_rsp_ready),
        .ld_rsp_tag                  (stock_ld_rsp.tag),
        .ld_rsp_warp_id              (stock_ld_rsp.warp_id),
        .ld_rsp_status               (stock_ld_rsp.status),
        .ld_rsp_data                 (stock_ld_rsp.data),
        .ld_rsp_lane_mask            (stock_ld_rsp.lane_mask),
        .ld_rsp_last                 (stock_ld_rsp.last),
        .ld_rsp_ecc_ce               (stock_ld_rsp.ecc_ce),
        .ld_rsp_ecc_ue               (stock_ld_rsp.ecc_ue),
        .st_req_valid                (stock_st_valid),
        .st_req_ready                (stock_st_ready),
        .st_req_tag                  (stock_st.tag),
        .st_req_region_id            (stock_st.region_id),
        .st_req_warp_id              (stock_st.warp_id),
        .st_req_row_base             (stock_st.row_base),
        .st_req_col_base             (stock_st.col_base),
        .st_req_num_rows             (stock_st.num_rows),
        .st_req_num_cols             (stock_st.num_cols),
        .st_req_col_major            (stock_st.col_major),
        .st_req_cell32_mode          (stock_st.cell32_mode),
        .st_req_data                 (stock_st.data),
        .st_req_be                   (stock_st.byte_en),
        .st_req_last                 (stock_st.last),
        .st_ack_valid                (stock_st_ack_valid),
        .st_ack_ready                (stock_st_ack_ready),
        .st_ack_tag                  (stock_st_ack.tag),
        .st_ack_warp_id              (stock_st_ack.warp_id),
        .st_ack_status               (stock_st_ack.status),
        .mma_req_valid               ('0),
        `UNUSED_PIN(mma_req_ready),
        .mma_req_op                  (TMEM_OP_NOP),
        .mma_req_tag                 ('0),
        .mma_req_region_id           ('0),
        .mma_req_warp_id             ('0),
        .mma_req_row                 ('0),
        .mma_req_col                 ('0),
        .mma_req_swizzle             (TMEM_SWIZZLE_NONE),
        .mma_req_col_count           ('0),
        .mma_req_ping_pong_sel       ('0),
        .mma_req_wr_data             ('0),
        .mma_req_wr_be               ('0),
        `UNUSED_PIN(mma_rsp_valid),
        .mma_rsp_ready               ('0),
        `UNUSED_PIN(mma_rsp_op),
        `UNUSED_PIN(mma_rsp_tag),
        `UNUSED_PIN(mma_rsp_status),
        `UNUSED_PIN(mma_rsp_data),
        `UNUSED_PIN(mma_rsp_lane_mask),
        `UNUSED_PIN(mma_rsp_ecc_ce),
        `UNUSED_PIN(mma_rsp_ecc_ue),
        .wait_req_valid              ('0),
        `UNUSED_PIN(wait_req_ready),
        .wait_req_op                 (TMEM_OP_NOP),
        .wait_req_tag                ('0),
        .wait_req_region_id          ('0),
        .wait_req_warp_id            ('0),
        .wait_req_scope_warp         ('0),
        .wait_req_barrier_id         ('0),
        .wait_req_barrier_phase      ('0),
        .peer_bar_valid              ('0),
        `UNUSED_PIN(peer_bar_ready),
        .peer_bar_id                 ('0),
        .peer_bar_phase              ('0),
        `UNUSED_PIN(bar_wakeup_valid),
        `UNUSED_PIN(bar_wakeup_id),
        `UNUSED_PIN(bar_wakeup_phase),
        `UNUSED_PIN(wait_rsp_valid),
        .wait_rsp_ready              ('0),
        `UNUSED_PIN(wait_rsp_op),
        `UNUSED_PIN(wait_rsp_tag),
        `UNUSED_PIN(wait_rsp_status),
        .cfg_weight_ld               (4'd1),
        .cfg_weight_st               (4'd1),
        .cfg_weight_mma              ('0),
        .cfg_strict_mma_prio         ('0),
        .cfg_starve_limit            (5'd8),
        .ecc_inj_en                  ('0),
        .ecc_inj_bank                ('0),
        .ecc_inj_mask                ('0),
        .scrub_en                    ('0),
        .perf_clear                  ('0),
        `UNUSED_PIN(deadlock_fault_out),
        `UNUSED_PIN(bounds_fault_out),
        `UNUSED_PIN(bounds_fault_reason_out),
        `UNUSED_PIN(perf_cnt_out),
        `UNUSED_PIN(ecc_ce_count_out),
        `UNUSED_PIN(ecc_ue_count_out),
        `UNUSED_PIN(occupied_granules_out),
        `UNUSED_PIN(peak_granules_out),
        .full_write_commit_valid     (stock_commit.valid),
        .full_write_commit_addr      (bank_commit_addr),
        .full_write_commit_data      (bank_commit_data),
        `UNUSED_PIN(full_write_origin_valid), `UNUSED_PIN(full_write_origin_token),
        `UNUSED_PIN(full_write_origin_conflict)
    );
endmodule
