// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Optional result-retirement composition. It stages no second operand copy:
// source rows and destination write/read are conducted by the same exclusive
// stock TMEM instance behind registered directional handovers.
module VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_retired
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
#(
    parameter integer ADDR_WIDTH = 48,
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [GUARD_TAG_BITS-1:0] READ_TAG = GUARD_TAG_BITS'(8'hd0),
    parameter bit REQUIRE_IMPORT_WRITE_ORIGIN = 1'b0,
    parameter integer RAW_RECORD_PROFILE = 0,
    localparam integer WINDOW_BITS = HBM_ADDR_WIDTH + 7
) (
    input  wire clk,
    input  wire reset,
    input  wire allocation_live,
    input  wire tmem_protocol_fault,

    input  wire import_valid,
    output wire import_ready,
    input  wire [TMEM_TAG_W-1:0] import_tag,
    input  wire [31:0] import_epoch,
    input  wire [ADDR_WIDTH-1:0] import_base,
    input  wire [31:0] import_bytes,
    input  wire [WINDOW_BITS-1:0] import_window_base, import_window_end,
    input  wire source_terminal_allow, gzip_terminal_allow,
    input  wire record_terminal_allow, store_terminal_allow,

    output wire result_valid,
    input  wire result_ready,
    output wire [TMEM_TAG_W-1:0] result_tag,
    output wire [31:0] result_epoch,
    output wire [1:0] result_status, result_de_status,
    output wire result_de_paid,
    output wire [2:0] result_gzip_status, result_raw_error,
    output wire result_source_prefix_corrected,
    output wire [1:0] result_tmem_paid, result_row_qualified,
    output wire tmem_status_e [1:0] result_tmem_status,
    output wire [1:0][7:0] result_write_mask,
    output wire published,
    output wire [31:0] published_epoch,
    output wire import_busy, import_parked, import_protocol_fault,

    output wire [1:0] guard_req_valid,
    input  wire [1:0] guard_req_ready,
    output wire [1:0][1:0] guard_req_op,
    output wire [1:0][HBM_ADDR_WIDTH-1:0] guard_req_beat,
    output wire [1:0][GUARD_TAG_BITS-1:0] guard_req_tag,
    output wire [1:0][511:0] guard_req_data,
    output wire [1:0][63:0] guard_req_strobe,
    input  wire [1:0] guard_rsp_valid,
    output wire [1:0] guard_rsp_ready,
    input  wire [1:0][1:0] guard_rsp_op,
    input  wire [1:0][GUARD_TAG_BITS-1:0] guard_rsp_tag,
    input  wire [1:0][511:0] guard_rsp_data,
    input  wire [1:0] guard_rsp_corrected, guard_rsp_error,
    output wire [1:0] guard_protocol_fault,
    output wire source_protocol_fault,

    output wire write_destination_route, readback_destination_route, route_fault,
    output wire st_req_valid,
    input  wire st_req_ready,
    output wire tile_store_t st_req,
    input  wire st_ack_valid,
    output wire st_ack_ready,
    input  tile_store_ack_t st_ack,
    input  tile_full_commit_t full_write_commit,
    input  tile_commit_origin_t full_write_origin,

    output wire ld_valid,
    input  wire ld_ready,
    output wire tile_load_t ld_req,
    input  wire ld_rsp_valid,
    output wire ld_rsp_ready,
    input  tile_load_rsp_t ld_rsp,

    input  wire compute_valid,
    output wire compute_ready,
    input  wire tile_terminal_allow, write_store_terminal_allow, readback_terminal_allow,
    input  wire [31:0] compute_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] compute_desc_id,
    input  wire ld_terminal_allow, array_terminal_allow,

    output wire write_rsp_valid,
    input  wire write_rsp_ready,
    output wire [31:0] write_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] write_rsp_desc_id,
    output wire [1:0] write_rsp_status,
    output wire write_rsp_tile_paid,
    output wire [1:0] write_rsp_tile_status,
    output wire tcu_v2_fp_flags_t write_rsp_tile_flags,
    output wire [1:0] write_rsp_tile_ld_paid,
    output wire tmem_status_e [1:0] write_rsp_tile_ld_status,
    output wire [1:0] write_rsp_tile_ld_ecc_ce, write_rsp_tile_ld_ecc_ue,
    output wire [1:0] write_rsp_tile_uop_paid,
    output wire write_rsp_tile_array_paid,
    output wire write_rsp_st_paid,
    output wire tmem_status_e write_rsp_st_status,
    output wire [7:0] write_rsp_write_mask,
    output wire write_retired, result_access,
    output wire compute_busy, compute_parked, compute_protocol_fault,

    input  wire read_cmd_valid,
    output wire read_cmd_ready,
    input  wire [31:0] read_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] read_cmd_desc_id,
    output wire read_rsp_valid,
    input  wire read_rsp_ready,
    output wire [31:0] read_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] read_rsp_desc_id,
    output wire [1:0] read_rsp_status,
    output wire [7:0][63:0] read_rsp_data,
    output wire read_rsp_ld_paid,
    output wire tmem_status_e read_rsp_ld_status,
    output wire [7:0] read_rsp_ld_lane_mask,
    output wire read_rsp_ld_ecc_ce, read_rsp_ld_ecc_ue,
    output wire retirement_busy, retirement_parked, retirement_protocol_fault,

    input wire [31:0] import_expected_crc32,
    output wire result_verified_raw_codec_paid,
    output wire [2:0] result_verified_raw_codec_status,
    output wire result_verified_raw_decoder_paid,
    output wire [2:0] result_verified_raw_decoder_status,

    input wire [1:0] import_codec,
    input wire import_crc_present,
    output wire [1:0] result_record_codec,
    input wire terminal_take,
    input wire [31:0] terminal_epoch,
    output wire terminal_ready
);
    wire [1:0] owner_st_valid, owner_st_ready, owner_ack_valid, owner_ack_ready;
    wire [1:0] owner_ld_valid, owner_ld_ready, owner_ld_rsp_valid, owner_ld_rsp_ready;
    tile_store_t owner_st[2];
    tile_store_ack_t owner_ack[2];
    tile_full_commit_t owner_commit[2];
    tile_commit_origin_t import_commit_origin;
    tile_load_t owner_ld[2];
    tile_load_rsp_t owner_ld_rsp[2];
    wire [TMEM_TAG_W-1:0] paid_import_tag;
    wire [31:0] paid_import_epoch;
    wire compute_ready_native, retire_begin_ready, read_cmd_ready_native;
    wire tile_valid, tile_ready;
    wire [31:0] tile_epoch;
    wire [TCU_V2_DESC_ID_W-1:0] tile_desc_id;
    wire [1:0] tile_status, tile_ld_paid, tile_ld_ecc_ce, tile_ld_ecc_ue, tile_uop_paid;
    wire [3:0][3:0][31:0] tile_data;
    wire tcu_v2_fp_flags_t tile_flags;
    wire tmem_status_e [1:0] tile_ld_status;
    wire tile_array_paid;
    wire terminal_import_ready, terminal_result_ready, terminal_route_ready;
    assign terminal_ready = terminal_import_ready && terminal_result_ready && terminal_route_ready;
    wire joint_terminal = (terminal_take === 1'b1) && terminal_ready;
    wire source_health_fault = tmem_protocol_fault || import_protocol_fault || !allocation_live;
    // A not-yet-created allocation is normal. Only a live captured epoch can
    // be faulted by the disappearance of that exclusive allocation.
    wire route_external_fault = tmem_protocol_fault || import_protocol_fault ||
        ((paid_import_epoch != '0) && !allocation_live);
    wire paid_import_ok = result_valid && result_ready && result_status == 2'd0 &&
        result_de_paid && result_de_status == 2'd0 && result_gzip_status == 3'd0 &&
        result_raw_error == 3'd0 && result_tmem_paid == 2'b11 &&
        result_tmem_status[0] == TMEM_STATUS_OK && result_tmem_status[1] == TMEM_STATUS_OK &&
        result_write_mask == '1 && result_row_qualified == 2'b11 && !source_health_fault;
    wire can_offer_compute = write_destination_route && retire_begin_ready && !route_fault;
    assign compute_ready = can_offer_compute && compute_ready_native;
    wire compute_take = compute_valid && compute_ready;
    assign read_cmd_ready = readback_destination_route && read_cmd_ready_native;

    VX_dxa_v2_tmem_kpair_retire_route u_route (
        .clk, .reset, .independent_fault(route_external_fault),
        .terminal_take(joint_terminal), .terminal_epoch, .terminal_ready(terminal_route_ready),
        .import_paid_ok(paid_import_ok), .import_paid_tag(result_tag), .import_paid_epoch(result_epoch),
        .import_published(published), .import_published_epoch(published_epoch), .write_retired,
        .result_store_route(write_destination_route), .result_load_route(readback_destination_route),
        .bound_import_tag(paid_import_tag), .bound_import_epoch(paid_import_epoch),
        .route_protocol_fault(route_fault),
        .owner_st_valid, .owner_st_ready, .owner_st, .owner_ack_valid, .owner_ack_ready, .owner_ack,
        .owner_commit, .st_valid(st_req_valid), .st_ready(st_req_ready), .st(st_req),
        .ack_valid(st_ack_valid), .ack_ready(st_ack_ready), .ack(st_ack), .commit(full_write_commit),
        .commit_origin(full_write_origin), .import_commit_origin,
        .owner_ld_valid, .owner_ld_ready, .owner_ld, .owner_ld_rsp_valid, .owner_ld_rsp_ready,
        .owner_ld_rsp, .ld_valid, .ld_ready, .ld(ld_req), .ld_rsp_valid, .ld_rsp_ready, .ld_rsp
    );

    wire [55:0] unused_source_feed_audit;
    VX_dxa_v2_guarded_gzip128_tmem_i8_kpair #(
        .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH),
        .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(READ_TAG), .RAW_RECORD_PROFILE(RAW_RECORD_PROFILE),
        .REQUIRE_IMPORT_WRITE_ORIGIN(REQUIRE_IMPORT_WRITE_ORIGIN)
    ) u_import_compute (
        .source_feed_audit(unused_source_feed_audit),
        .clk, .reset, .allocation_live, .tmem_protocol_fault,
        .terminal_take(joint_terminal), .terminal_epoch, .terminal_ready(terminal_import_ready),
        .import_valid, .import_ready, .import_tag, .import_epoch, .import_base, .import_bytes,
        .import_window_base, .import_window_end,
        .source_terminal_allow, .gzip_terminal_allow, .record_terminal_allow, .store_terminal_allow,
        .result_valid, .result_ready, .result_tag, .result_epoch, .result_status, .result_de_status,
        .import_codec, .import_crc_present, .result_record_codec,
        .import_expected_crc32, .result_verified_raw_codec_paid, .result_verified_raw_codec_status,
        .result_verified_raw_decoder_paid, .result_verified_raw_decoder_status,
        .result_de_paid, .result_gzip_status, .result_raw_error, .result_source_prefix_corrected,
        .result_tmem_paid, .result_row_qualified, .result_tmem_status, .result_write_mask,
        .published, .published_epoch, .import_busy, .import_parked, .import_protocol_fault,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag,
        .guard_req_data, .guard_req_strobe, .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op,
        .guard_rsp_tag, .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error, .guard_protocol_fault,
        .source_protocol_fault,
        .st_req_valid(owner_st_valid[0]), .st_req_ready(owner_st_ready[0]), .st_req(owner_st[0]),
        .st_ack_valid(owner_ack_valid[0]), .st_ack_ready(owner_ack_ready[0]), .st_ack(owner_ack[0]),
        .full_write_commit(owner_commit[0]), .full_write_origin(import_commit_origin),
        .ld_valid(owner_ld_valid[0]), .ld_ready(owner_ld_ready[0]), .ld_req(owner_ld[0]),
        .ld_rsp_valid(owner_ld_rsp_valid[0]), .ld_rsp_ready(owner_ld_rsp_ready[0]), .ld_rsp(owner_ld_rsp[0]),
        .compute_valid(compute_valid && can_offer_compute), .compute_ready(compute_ready_native),
        .compute_epoch, .compute_desc_id, .ld_terminal_allow, .array_terminal_allow,
        .tile_valid, .tile_ready, .tile_epoch, .tile_desc_id, .tile_status, .tile_data, .tile_flags,
        .tile_ld_paid, .tile_ld_ecc_ce, .tile_ld_ecc_ue, .tile_uop_paid, .tile_ld_status, .tile_array_paid,
        .compute_busy, .compute_parked, .compute_protocol_fault
    );

    VX_dxa_v2_tmem_i32_kpair_retire_owner u_retire (
        .terminal_take(joint_terminal), .terminal_epoch, .terminal_ready(terminal_result_ready),
        .clk, .reset, .published, .published_epoch, .route_protocol_fault(route_fault || tmem_protocol_fault),
        .tile_protocol_fault(compute_protocol_fault),
        .begin_ready(retire_begin_ready), .begin_fire(compute_take), .begin_epoch(compute_epoch),
        .begin_desc_id(compute_desc_id), .begin_import_tag(paid_import_tag), .begin_result_store_tag('0),
        .begin_used_store_classes('0), .begin_used_load_classes('0),
        .tile_valid, .tile_ready, .tile_epoch, .tile_desc_id, .tile_status, .tile_data, .tile_flags,
        .tile_ld_paid, .tile_ld_status, .tile_ld_ecc_ce, .tile_ld_ecc_ue, .tile_uop_paid, .tile_array_paid,
        .tile_terminal_allow,
        .st_req_valid(owner_st_valid[1]), .st_req_ready(owner_st_ready[1]), .st_req(owner_st[1]),
        .st_ack_valid(owner_ack_valid[1]), .st_ack_ready(owner_ack_ready[1]), .st_ack(owner_ack[1]),
        .full_write_commit(owner_commit[1]), .full_write_origin('0), .st_terminal_allow(write_store_terminal_allow),
        .ld_valid(owner_ld_valid[1]), .ld_ready(owner_ld_ready[1]), .ld_req(owner_ld[1]),
        .ld_rsp_valid(owner_ld_rsp_valid[1]), .ld_rsp_ready(owner_ld_rsp_ready[1]), .ld_rsp(owner_ld_rsp[1]),
        .ld_terminal_allow(readback_terminal_allow),
        .write_rsp_valid, .write_rsp_ready, .write_rsp_epoch, .write_rsp_desc_id, .write_rsp_status,
        .write_rsp_tile_paid, .write_rsp_tile_status, .write_rsp_tile_flags,
        .write_rsp_tile_ld_paid, .write_rsp_tile_ld_status, .write_rsp_tile_ld_ecc_ce, .write_rsp_tile_ld_ecc_ue,
        .write_rsp_tile_uop_paid, .write_rsp_tile_array_paid, .write_rsp_st_paid, .write_rsp_st_status,
        .write_rsp_write_mask, .write_retired, .result_access,
        .read_cmd_valid(read_cmd_valid && readback_destination_route), .read_cmd_ready(read_cmd_ready_native),
        .read_cmd_epoch, .read_cmd_desc_id, .read_rsp_valid, .read_rsp_ready, .read_rsp_epoch, .read_rsp_desc_id,
        .read_rsp_status, .read_rsp_data, .read_rsp_ld_paid, .read_rsp_ld_status, .read_rsp_ld_lane_mask,
        .read_rsp_ld_ecc_ce, .read_rsp_ld_ecc_ue,
        .busy(retirement_busy), .parked(retirement_parked), .protocol_fault(retirement_protocol_fault)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        compute_take |-> (published && (paid_import_epoch == published_epoch) && write_destination_route));
    assert property (@(posedge clk) disable iff (reset)
        (read_cmd_valid && read_cmd_ready) |-> (write_retired && result_access && readback_destination_route));
`endif
endmodule
