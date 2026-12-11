// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Bounded opt-in backend: snapshot bytes travel only to the native store.
// The INT8 consumer receives operands only from the later native load.
module VX_dxa_v2_lmem64_tmem_i8_backend
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
(
    input wire clk,
    input wire reset,
    input wire snapshot_valid,
    output wire snapshot_ready,
    input wire [63:0] snapshot_ticket,
    input wire [31:0] snapshot_epoch,
    input wire [7:0] snapshot_tag,
    input wire snapshot_success,
    input wire [511:0] snapshot_data,

    output wire tile_valid,
    input wire tile_ready,
    output wire [7:0] tile_tag,
    output wire [1:0] tile_status,
    output wire [3:0][3:0][31:0] tile_data,
    output wire tile_ld_paid,
    output wire [7:0] store_mask,
    output wire published,
    output wire store_take,
    output wire load_take,
    output wire array_take,
    output wire failed,
    output wire protocol_fault
);
    localparam logic [TMEM_REGION_ID_W-1:0] REGION = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] WARP = 5'd2;
    localparam logic [9:0] COLUMNS = 10'd64;

    typedef enum logic [1:0] { ALLOC_OFFER, ALLOC_WAIT, ALLOCATED, ALLOC_FAULT } alloc_state_t;
    alloc_state_t alloc_q;
    tmem_alloc_req_t alloc_req;
    tmem_alloc_rsp_t alloc_rsp;
    wire alloc_ready;
    assign alloc_req = '{is_dealloc:1'b0,region_id:REGION,col_offset:'0,
        num_columns:COLUMNS,num_rows:8'd32,swizzle:TMEM_SWIZZLE_NONE,
        double_buf_en:1'b0,owner_warp:WARP};
    wire alloc_valid = !reset && alloc_q == ALLOC_OFFER;

    always_ff @(posedge clk) begin
        if (reset) alloc_q <= ALLOC_OFFER;
        else case (alloc_q)
            ALLOC_OFFER: if (alloc_valid && alloc_ready) alloc_q <= ALLOC_WAIT;
            ALLOC_WAIT: if (alloc_rsp.valid) begin
                if (alloc_rsp.status === TMEM_STATUS_OK && alloc_rsp.region_id === REGION
                 && alloc_rsp.col_offset === '0 && alloc_rsp.num_columns === COLUMNS
                 && alloc_rsp.buf_b_col_offset === '0) alloc_q <= ALLOCATED;
                else alloc_q <= ALLOC_FAULT;
            end
            ALLOCATED, ALLOC_FAULT: begin end
            default: alloc_q <= ALLOC_FAULT;
        endcase
    end

    tile_store_t st;
    tile_store_ack_t ack;
    tile_full_commit_t full_commit;
    wire [TMEM_NUM_BANKS-1:0][TMEM_BANK_ADDR_W-1:0] full_commit_addr;
    wire [TMEM_NUM_BANKS-1:0][63:0] full_commit_data;
    assign full_commit.addr = full_commit_addr[7:0];
    assign full_commit.data = full_commit_data[7:0];
    `UNUSED_VAR({full_commit_addr[TMEM_NUM_BANKS-1:8],full_commit_data[TMEM_NUM_BANKS-1:8]})
    wire st_valid, st_ready, ack_valid, ack_ready;
    wire result_valid, result_ack_paid, store_fault;
    wire [63:0] result_ticket;
    wire [31:0] result_epoch;
    wire [7:0] result_tag, result_write_mask;
    wire [1:0] result_status;
    wire tmem_status_e result_ack_status;
    assign store_take = st_valid && st_ready;

    VX_dxa_v2_lmem64_tmem_store_owner u_store (
        .clk, .reset, .allocation_ready(alloc_q == ALLOCATED),
        .snapshot_valid, .snapshot_ready, .snapshot_ticket, .snapshot_epoch,
        .snapshot_tag, .snapshot_success, .snapshot_data,
        .st_valid, .st_ready, .st, .ack_valid, .ack_ready, .ack, .full_commit,
        .result_valid, .result_ready(1'b1), .result_ticket, .result_epoch,
        .result_tag, .result_status, .result_ack_paid, .result_ack_status,
        .result_write_mask, .protocol_fault(store_fault)
    );
    // Match the later store receipt to the actually accepted snapshot
    // before authorizing the real TMEM load. No fresh operand route is
    // available after accepting this one owned job.
    logic snapshot_booked_q, identity_fault_q;
    logic [63:0] owner_ticket_q;
    logic [31:0] owner_epoch_q;
    logic [7:0] snapshot_owner_q;
    wire result_matches = snapshot_booked_q && result_ticket === owner_ticket_q
        && result_epoch === owner_epoch_q && result_tag === snapshot_owner_q;
    logic published_q, failed_q, compute_started_q;
    logic [7:0] result_owner_q, store_mask_q;
    wire tile_cmd_ready;
    wire tile_cmd_valid = published_q && !compute_started_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            snapshot_booked_q <= 1'b0;
            identity_fault_q <= 1'b0;
            owner_ticket_q <= '0;
            owner_epoch_q <= '0;
            snapshot_owner_q <= '0;
            published_q <= 1'b0;
            failed_q <= 1'b0;
            compute_started_q <= 1'b0;
            result_owner_q <= '0;
            store_mask_q <= '0;
        end else begin
            if (snapshot_valid && snapshot_ready) begin
                if (snapshot_booked_q || published_q || failed_q)
                    identity_fault_q <= 1'b1;
                else begin
                    snapshot_booked_q <= 1'b1;
                    owner_ticket_q <= snapshot_ticket;
                    owner_epoch_q <= snapshot_epoch;
                    snapshot_owner_q <= snapshot_tag;
                end
            end
            if (result_valid) begin
                snapshot_booked_q <= 1'b0;
                if (!result_matches) begin
                    identity_fault_q <= 1'b1;
                    failed_q <= 1'b1;
                end else begin
                    result_owner_q <= result_tag;
                    store_mask_q <= result_write_mask;
                    if (result_status === 2'd0 && (result_ack_paid === 1'b1)
                     && result_ack_status === TMEM_STATUS_OK && result_write_mask === 8'hff && !import_fault)
                        published_q <= 1'b1;
                    else
                        failed_q <= 1'b1;
                end
            end
            if (tile_cmd_valid && tile_cmd_ready) compute_started_q <= 1'b1;
        end
    end

    wire ld_valid, ld_ready, ld_rsp_valid, ld_rsp_ready, ld_rsp_last;
    wire ld_rsp_ecc_ce, ld_rsp_ecc_ue;
    wire [TMEM_TAG_W-1:0] ld_tag, ld_rsp_tag;
    wire [TMEM_ROW_W-1:0] ld_row;
    wire [TMEM_COL_W-1:0] ld_col;
    wire tmem_status_e ld_rsp_status;
    wire [7:0][63:0] ld_rsp_data;
    wire [7:0] ld_rsp_lane_mask;
    wire tmem_deadlock, tmem_bounds;
    wire import_fault = alloc_q == ALLOC_FAULT || store_fault || identity_fault_q || tmem_deadlock || tmem_bounds;
    wire tile_fault;
    assign published = published_q;
    assign failed = failed_q || import_fault || tile_fault;
    assign protocol_fault = import_fault || tile_fault;
    assign store_mask = store_mask_q;
    assign load_take = ld_valid && ld_ready;

    VX_tmem_top #(.EXPORT_FULL_WRITE_COMMIT(1)) u_tmem (
        .clk, .reset, .alloc_valid, .alloc_ready, .alloc_op(3'd0),
        .alloc_auto_place(1'b0), .alloc_buddy_align(1'b0), .alloc_strict_owner(1'b1),
        .alloc_req, .alloc_rsp, `UNUSED_PIN(alloc_query_valid), `UNUSED_PIN(alloc_query_entry),
        .ld_desc_valid(ld_valid), .ld_desc_ready(ld_ready), .ld_desc_tag(ld_tag),
        .ld_desc_region_id(REGION), .ld_desc_warp_id(WARP),
        .ld_desc_row_base(ld_row), .ld_desc_col_base(ld_col),
        .ld_desc_num_rows(8'd1), .ld_desc_num_cols(10'd8), .ld_desc_elem_bytes(2'd3),
        .ld_desc_col_major('0), .ld_desc_subbyte_shift('0),
        .ld_xform_en('0), .ld_xform_mode('0), .ld_xform_fmt('0),
        .ld_xform_tile8x8('0), .ld_xform_unpack32('0),
        .ld_rsp_valid, .ld_rsp_ready, .ld_rsp_tag, `UNUSED_PIN(ld_rsp_warp_id), .ld_rsp_status,
        .ld_rsp_data, .ld_rsp_lane_mask, .ld_rsp_last, .ld_rsp_ecc_ce, .ld_rsp_ecc_ue,
        .st_req_valid(st_valid), .st_req_ready(st_ready), .st_req_tag(st.tag),
        .st_req_region_id(st.region_id), .st_req_warp_id(st.warp_id),
        .st_req_row_base(st.row_base), .st_req_col_base(st.col_base),
        .st_req_num_rows(st.num_rows), .st_req_num_cols(st.num_cols),
        .st_req_col_major(st.col_major), .st_req_cell32_mode(st.cell32_mode),
        .st_req_data(st.data), .st_req_be(st.byte_en), .st_req_last(st.last),
        .st_ack_valid(ack_valid), .st_ack_ready(ack_ready),
        .st_ack_tag(ack.tag), .st_ack_warp_id(ack.warp_id), .st_ack_status(ack.status),
        .mma_req_valid('0), `UNUSED_PIN(mma_req_ready), .mma_req_op(TMEM_OP_NOP),
        .mma_req_tag('0), .mma_req_region_id('0), .mma_req_warp_id('0),
        .mma_req_row('0), .mma_req_col('0), .mma_req_swizzle(TMEM_SWIZZLE_NONE),
        .mma_req_col_count('0), .mma_req_ping_pong_sel('0), .mma_req_wr_data('0), .mma_req_wr_be('0),
        `UNUSED_PIN(mma_rsp_valid), .mma_rsp_ready('0), `UNUSED_PIN(mma_rsp_op),
        `UNUSED_PIN(mma_rsp_tag), `UNUSED_PIN(mma_rsp_status), `UNUSED_PIN(mma_rsp_data),
        `UNUSED_PIN(mma_rsp_lane_mask), `UNUSED_PIN(mma_rsp_ecc_ce), `UNUSED_PIN(mma_rsp_ecc_ue),
        .wait_req_valid('0), `UNUSED_PIN(wait_req_ready), .wait_req_op(TMEM_OP_NOP),
        .wait_req_tag('0), .wait_req_region_id('0), .wait_req_warp_id('0),
        .wait_req_scope_warp('0), .wait_req_barrier_id('0), .wait_req_barrier_phase('0),
        .peer_bar_valid('0), `UNUSED_PIN(peer_bar_ready), .peer_bar_id('0), .peer_bar_phase('0),
        `UNUSED_PIN(bar_wakeup_valid), `UNUSED_PIN(bar_wakeup_id), `UNUSED_PIN(bar_wakeup_phase),
        `UNUSED_PIN(wait_rsp_valid), .wait_rsp_ready('0), `UNUSED_PIN(wait_rsp_op),
        `UNUSED_PIN(wait_rsp_tag), `UNUSED_PIN(wait_rsp_status),
        .cfg_weight_ld(4'd1), .cfg_weight_st(4'd1), .cfg_weight_mma('0),
        .cfg_strict_mma_prio('0), .cfg_starve_limit(5'd8),
        .ecc_inj_en('0), .ecc_inj_bank('0), .ecc_inj_mask('0), .scrub_en('0), .perf_clear('0),
        .deadlock_fault_out(tmem_deadlock), .bounds_fault_out(tmem_bounds),
        `UNUSED_PIN(bounds_fault_reason_out), `UNUSED_PIN(perf_cnt_out),
        `UNUSED_PIN(ecc_ce_count_out), `UNUSED_PIN(ecc_ue_count_out),
        `UNUSED_PIN(occupied_granules_out), `UNUSED_PIN(peak_granules_out),
        .full_write_commit_valid(full_commit.valid), .full_write_commit_addr(full_commit_addr),
        .full_write_commit_data(full_commit_data),
        `UNUSED_PIN(full_write_origin_valid), `UNUSED_PIN(full_write_origin_token),
        `UNUSED_PIN(full_write_origin_conflict)
    );

    wire uop_valid, uop_ready, array_valid, array_ready;
    wire tcu_v2_uop_t uop;
    wire [3:0][255:0] a_tile, b_tile;
    wire [3:0][7:0] scale_a, scale_b;
    wire [3:0][3:0][31:0] c_tile, d_tile;
    wire [3:0][31:0] bias;
    wire [TCU_V2_DESC_ID_W-1:0] array_tag;
    wire tcu_v2_fp_flags_t flags;
    assign array_take = uop_valid && uop_ready;

    VX_dxa_v2_tmem_i8_tile_consumer u_consumer (
        .clk, .reset, .published(published_q), .import_protocol_fault(import_fault),
        .cmd_valid(tile_cmd_valid), .cmd_ready(tile_cmd_ready), .cmd_desc_id(result_owner_q),
        .rsp_valid(tile_valid), .rsp_ready(tile_ready), .rsp_desc_id(tile_tag),
        .rsp_status(tile_status), .rsp_d_tile(tile_data), `UNUSED_PIN(rsp_flags),
        .rsp_ld_paid(tile_ld_paid), `UNUSED_PIN(rsp_ld_status), `UNUSED_PIN(rsp_ld_ecc_ce),
        `UNUSED_PIN(rsp_ld_ecc_ue), `UNUSED_PIN(busy), `UNUSED_PIN(parked),
        .protocol_fault(tile_fault), .ld_terminal_allow(1'b1), .array_terminal_allow(1'b1),
        .ld_valid, .ld_ready, .ld_tag, .ld_row, .ld_col, .ld_rsp_valid, .ld_rsp_ready,
        .ld_rsp_tag, .ld_rsp_status, .ld_rsp_data, .ld_rsp_lane_mask, .ld_rsp_last,
        .ld_rsp_ecc_ce, .ld_rsp_ecc_ue,
        .uop_valid, .uop_ready, .uop_in(uop), .a_tile_in(a_tile), .b_tile_in(b_tile),
        .scale_a_in(scale_a), .scale_b_in(scale_b), .c_tile_in(c_tile), .bias_in(bias),
        .out_valid(array_valid), .out_ready(array_ready), .d_tile_out(d_tile),
        .out_desc_id(array_tag), .flags_out(flags)
    );

    VX_tcu_v2_systolic_top #(.ARRAY_M(4), .ARRAY_N(4), .ARRAY_K(8)) u_array (
        .clk, .reset, .uop_valid, .uop_ready, .uop_in(uop),
        .a_tile_in(a_tile), .b_tile_in(b_tile), .scale_a_in(scale_a), .scale_b_in(scale_b),
        .c_tile_in(c_tile), .bias_in(bias), .out_valid(array_valid), .out_ready(array_ready),
        .d_tile_out(d_tile), .out_desc_id(array_tag), .flags_out(flags),
        `UNUSED_PIN(busy), `UNUSED_PIN(active_cycles_out)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (load_take || array_take) |-> published_q);
    assert property (@(posedge clk) disable iff (reset)
        $rose(published_q) |-> $past(result_valid && result_matches && result_ack_paid && (result_write_mask == 8'hff)));
`endif
endmodule
