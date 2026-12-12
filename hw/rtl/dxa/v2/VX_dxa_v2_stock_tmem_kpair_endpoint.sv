// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Single-client K-pair endpoint. No external allocator, flip, second
// allocation, or deallocation shares this stock TMEM instance.
module VX_dxa_v2_stock_tmem_kpair_endpoint
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
#(
    parameter bit ENABLE_LEASE_RELEASE = 1'b0,
    parameter bit EXPORT_WRITE_ORIGIN = 1'b0,
    parameter bit EXPORT_LEASE_EVIDENCE = 1'b0,
    parameter bit REGISTER_RETIRE_REQUEST_DIAGNOSTIC = 1'b0
) (
    input  wire clk, reset,
    input  wire prepare_valid,
    output wire prepare_ready,
    input  wire [31:0] prepare_id,
    output wire prepare_rsp_valid,
    input  wire prepare_rsp_ready,
    output wire [31:0] prepare_rsp_id,
    output wire [1:0] prepare_rsp_status, prepare_rsp_stock_seen,
    output wire tmem_status_e prepare_rsp_alloc_status, prepare_rsp_query_status,
    output wire allocation_live,
    output wire lease_protocol_fault, deadlock_fault, bounds_fault,

    input  wire st_req_valid,
    output wire st_req_ready,
    input  tile_store_t st_req,
    output wire st_ack_valid,
    input  wire st_ack_ready,
    output tile_store_ack_t st_ack,
    input  wire ld_valid,
    output wire ld_ready,
    input  tile_load_t ld_req,
    output wire ld_rsp_valid,
    input  wire ld_rsp_ready,
    output tile_load_rsp_t ld_rsp,
    output tile_full_commit_t full_write_commit,
    output tile_commit_origin_t full_write_origin,

    input wire retire_valid,
    output wire retire_ready,
    input wire [31:0] retire_id,
    input wire retire_drained,
    output wire retire_rsp_valid,
    input wire retire_rsp_ready,
    output wire [31:0] retire_rsp_id,
    output wire [1:0] retire_rsp_status, retire_rsp_stock_seen,
    // Passive witness of the existing bounded allocator, never a command path.
    output wire native_alloc_take,
    output wire [2:0] native_alloc_op,
    output wire tmem_alloc_req_t native_alloc_req,
    output wire tmem_alloc_rsp_t native_alloc_rsp,
    output wire native_alloc_query_valid,
    output wire tmem_region_entry_t native_alloc_query_entry
);
    localparam logic [TMEM_REGION_ID_W-1:0] REGION_ID = TMEM_REGION_ID_W'(1);
    localparam logic [4:0] OWNER_WARP = 5'd2;
    wire stock_alloc_valid, stock_alloc_ready, stock_query_valid;
    wire stock_st_req_ready, stock_ld_ready;
    // Before the held prepare receipt is paid, no client owns the row
    // ports. The default lease lasts until the common reset. Optional
    // withdrawal requires a booked retirement after the enclosing drain.
    assign st_req_ready = allocation_live && stock_st_req_ready;
    assign ld_ready = allocation_live && stock_ld_ready;
    wire [2:0] alloc_op;
    tmem_alloc_req_t alloc_req;
    tmem_alloc_rsp_t stock_alloc_rsp;
    tmem_region_entry_t stock_query_entry;
    assign native_alloc_take = EXPORT_LEASE_EVIDENCE && stock_alloc_valid && stock_alloc_ready;
    assign native_alloc_op = native_alloc_take ? alloc_op : '0;
    assign native_alloc_req = native_alloc_take ? alloc_req : '0;
    assign native_alloc_rsp = EXPORT_LEASE_EVIDENCE ? stock_alloc_rsp : '0;
    assign native_alloc_query_valid = EXPORT_LEASE_EVIDENCE && stock_query_valid;
    assign native_alloc_query_entry = native_alloc_query_valid ? stock_query_entry : '0;

    wire [TMEM_NUM_BANKS-1:0][TMEM_BANK_ADDR_W-1:0] observed_addr;
    wire [TMEM_NUM_BANKS-1:0][63:0] observed_data;
    wire [TMEM_NUM_BANKS-1:0][TMEM_TAG_W+4:0] observed_origin_token;
    assign full_write_origin.token = observed_origin_token[7:0];
    wire [(TMEM_NUM_BANKS-8)*(TMEM_TAG_W+5)-1:0] unused_off_scope_origin =
        observed_origin_token[TMEM_NUM_BANKS-1:8];
    assign full_write_commit.addr = observed_addr[7:0];
    assign full_write_commit.data = observed_data[7:0];
    // Preserve every commit-valid bit: a high-bank event is not a valid
    // completion for the eight-bank K-pair data/addr subset below.
    wire [(TMEM_NUM_BANKS-8)*TMEM_BANK_ADDR_W-1:0] unused_off_scope_addr =
        observed_addr[TMEM_NUM_BANKS-1:8];
    wire [(TMEM_NUM_BANKS-8)*64-1:0] unused_off_scope_data =
        observed_data[TMEM_NUM_BANKS-1:8];

    VX_dxa_v2_tmem_kpair_lease #(
        .ENABLE_RELEASE(ENABLE_LEASE_RELEASE),
        .REGISTER_RETIRE_REQUEST_DIAGNOSTIC(REGISTER_RETIRE_REQUEST_DIAGNOSTIC)
    ) u_lease (
        .clk, .reset, .independent_fault(deadlock_fault || bounds_fault),
        .prepare_valid, .prepare_ready, .prepare_id, .prepare_rsp_valid, .prepare_rsp_ready,
        .prepare_rsp_id, .prepare_rsp_status, .prepare_rsp_stock_seen,
        .prepare_rsp_alloc_status, .prepare_rsp_query_status,
        .stock_alloc_valid, .stock_alloc_ready, .stock_alloc_op(alloc_op),
        .stock_alloc_req(alloc_req), .stock_alloc_rsp,
        .stock_query_valid, .stock_query_entry, .allocation_live, .lease_protocol_fault,
        .retire_valid, .retire_ready, .retire_id, .retire_drained, .retire_rsp_valid, .retire_rsp_ready,
        .retire_rsp_id, .retire_rsp_status, .retire_rsp_stock_seen
    );

    VX_tmem_top #(
        .EXPORT_FULL_WRITE_COMMIT(1'b1),
        .EXPORT_FULL_WRITE_ORIGIN(EXPORT_WRITE_ORIGIN)
    ) u_tmem (
        .clk(clk),
        .reset(reset),
        .alloc_valid(stock_alloc_valid),
        .alloc_ready(stock_alloc_ready),
        .alloc_op(alloc_op),
        .alloc_auto_place(1'b0),
        .alloc_buddy_align(1'b0),
        .alloc_strict_owner(1'b1),
        .alloc_req(alloc_req),
        .alloc_rsp(stock_alloc_rsp),
        .alloc_query_valid(stock_query_valid),
        .alloc_query_entry(stock_query_entry),
        .ld_desc_valid(ld_valid && allocation_live),
        .ld_desc_ready(stock_ld_ready),
        .ld_desc_tag(ld_req.tag),
        .ld_desc_region_id(REGION_ID),
        .ld_desc_warp_id(OWNER_WARP),
        .ld_desc_row_base(ld_req.row),
        .ld_desc_col_base(ld_req.col),
        .ld_desc_num_rows(8'd1),
        .ld_desc_num_cols(10'd8),
        .ld_desc_elem_bytes(2'd3),
        .ld_desc_col_major('0),
        .ld_desc_subbyte_shift('0),
        .ld_xform_en('0),
        .ld_xform_mode('0),
        .ld_xform_fmt('0),
        .ld_xform_tile8x8('0),
        .ld_xform_unpack32('0),
        .ld_rsp_valid(ld_rsp_valid),
        .ld_rsp_ready(ld_rsp_ready),
        .ld_rsp_tag(ld_rsp.tag),
        .ld_rsp_warp_id(ld_rsp.warp_id),
        .ld_rsp_status(ld_rsp.status),
        .ld_rsp_data(ld_rsp.data),
        .ld_rsp_lane_mask(ld_rsp.lane_mask),
        .ld_rsp_last(ld_rsp.last),
        .ld_rsp_ecc_ce(ld_rsp.ecc_ce),
        .ld_rsp_ecc_ue(ld_rsp.ecc_ue),
        .st_req_valid(st_req_valid && allocation_live),
        .st_req_ready(stock_st_req_ready),
        .st_req_tag(st_req.tag),
        .st_req_region_id(st_req.region_id),
        .st_req_warp_id(st_req.warp_id),
        .st_req_row_base(st_req.row_base),
        .st_req_col_base(st_req.col_base),
        .st_req_num_rows(st_req.num_rows),
        .st_req_num_cols(st_req.num_cols),
        .st_req_col_major(st_req.col_major),
        .st_req_cell32_mode(st_req.cell32_mode),
        .st_req_data(st_req.data),
        .st_req_be(st_req.byte_en),
        .st_req_last(st_req.last),
        .st_ack_valid(st_ack_valid),
        .st_ack_ready(st_ack_ready),
        .st_ack_tag(st_ack.tag),
        .st_ack_warp_id(st_ack.warp_id),
        .st_ack_status(st_ack.status),
        .mma_req_valid('0),
        `UNUSED_PIN(mma_req_ready),
        .mma_req_op(TMEM_OP_NOP),
        .mma_req_tag('0),
        .mma_req_region_id('0),
        .mma_req_warp_id('0),
        .mma_req_row('0),
        .mma_req_col('0),
        .mma_req_swizzle(TMEM_SWIZZLE_NONE),
        .mma_req_col_count('0),
        .mma_req_ping_pong_sel('0),
        .mma_req_wr_data('0),
        .mma_req_wr_be('0),
        `UNUSED_PIN(mma_rsp_valid),
        .mma_rsp_ready('0),
        `UNUSED_PIN(mma_rsp_op),
        `UNUSED_PIN(mma_rsp_tag),
        `UNUSED_PIN(mma_rsp_status),
        `UNUSED_PIN(mma_rsp_data),
        `UNUSED_PIN(mma_rsp_lane_mask),
        `UNUSED_PIN(mma_rsp_ecc_ce),
        `UNUSED_PIN(mma_rsp_ecc_ue),
        .wait_req_valid('0),
        `UNUSED_PIN(wait_req_ready),
        .wait_req_op(TMEM_OP_NOP),
        .wait_req_tag('0),
        .wait_req_region_id('0),
        .wait_req_warp_id('0),
        .wait_req_scope_warp('0),
        .wait_req_barrier_id('0),
        .wait_req_barrier_phase('0),
        .peer_bar_valid('0),
        `UNUSED_PIN(peer_bar_ready),
        .peer_bar_id('0),
        .peer_bar_phase('0),
        `UNUSED_PIN(bar_wakeup_valid),
        `UNUSED_PIN(bar_wakeup_id),
        `UNUSED_PIN(bar_wakeup_phase),
        `UNUSED_PIN(wait_rsp_valid),
        .wait_rsp_ready('0),
        `UNUSED_PIN(wait_rsp_op),
        `UNUSED_PIN(wait_rsp_tag),
        `UNUSED_PIN(wait_rsp_status),
        .cfg_weight_ld(4'd1),
        .cfg_weight_st(4'd1),
        .cfg_weight_mma('0),
        .cfg_strict_mma_prio('0),
        .cfg_starve_limit(5'd8),
        .ecc_inj_en('0),
        .ecc_inj_bank('0),
        .ecc_inj_mask('0),
        .scrub_en('0),
        .perf_clear('0),
        .deadlock_fault_out(deadlock_fault),
        .bounds_fault_out(bounds_fault),
        `UNUSED_PIN(bounds_fault_reason_out),
        `UNUSED_PIN(perf_cnt_out),
        `UNUSED_PIN(ecc_ce_count_out),
        `UNUSED_PIN(ecc_ue_count_out),
        `UNUSED_PIN(occupied_granules_out),
        `UNUSED_PIN(peak_granules_out),
        .full_write_commit_valid(full_write_commit.valid),
        .full_write_commit_addr(observed_addr),
        .full_write_commit_data(observed_data),
        .full_write_origin_valid(full_write_origin.valid),
        .full_write_origin_token(observed_origin_token),
        .full_write_origin_conflict(full_write_origin.conflict)
    );
endmodule
