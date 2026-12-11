// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Optional row4 result export into a separate stock guarded window.
// Source clients 0/1 carry the original guarded reads. The new write-only
// client 2 is isolated from their complete captured source reservation.
module VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_native_export_core
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
#(
    parameter integer ADDR_WIDTH = 48,
    parameter logic [7:0] READ_TAG = 8'hd0,
    parameter bit ENABLE_WRITE_WINDOW_CLOSE = 1'b0,
    parameter bit REQUIRE_IMPORT_WRITE_ORIGIN = 1'b0,
    parameter integer RAW_RECORD_PROFILE = 0,
    localparam integer HBM_ADDR_WIDTH = 25,
    localparam integer GUARD_TAG_BITS = 8,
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

    output wire [2:0] guard_req_valid,
    input  wire [2:0] guard_req_ready,
    output wire [2:0][1:0] guard_req_op,
    output wire [2:0][HBM_ADDR_WIDTH-1:0] guard_req_beat,
    output wire [2:0][GUARD_TAG_BITS-1:0] guard_req_tag,
    output wire [2:0][511:0] guard_req_data,
    output wire [2:0][63:0] guard_req_strobe,
    input  wire [2:0] guard_rsp_valid,
    output wire [2:0] guard_rsp_ready,
    input  wire [2:0][1:0] guard_rsp_op,
    input  wire [2:0][GUARD_TAG_BITS-1:0] guard_rsp_tag,
    input  wire [2:0][511:0] guard_rsp_data,
    input  wire [2:0] guard_rsp_corrected, guard_rsp_error,
    output wire [2:0] guard_protocol_fault,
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

    output wire retirement_busy, retirement_parked, retirement_protocol_fault,
    input  wire auth_valid,
    output wire auth_ready,
    input  wire [31:0] auth_epoch,
    input  wire [63:0] auth_base, auth_end,
    input  wire cfg_terminal_allow,
    output wire auth_rsp_valid,
    input  wire auth_rsp_ready,
    output wire [31:0] auth_rsp_epoch,
    output wire [7:0] auth_rsp_tag,
    output wire [1:0] auth_rsp_status,
    output wire auth_rsp_cfg_paid,
    output wire [1:0] auth_rsp_cfg_status,
    output wire dest_grant_live,
    output wire grant_protocol_fault,

    input  wire export_cmd_valid,
    output wire export_cmd_ready,
    input  wire [31:0] export_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] export_cmd_desc_id,
    input  wire [7:0] export_cmd_tag,
    input  wire [63:0] export_cmd_dst,
    input  wire read_terminal_allow, write_terminal_allow,
    output wire export_rsp_valid,
    input  wire export_rsp_ready,
    output wire [31:0] export_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] export_rsp_desc_id,
    output wire [7:0] export_rsp_tag,
    output wire [63:0] export_rsp_dst,
    output wire [2:0] export_rsp_status,
    output wire [6:0] export_rsp_verified_bytes,
    output wire export_rsp_read_paid,
    output wire [1:0] export_rsp_read_status,
    output wire export_rsp_ld_paid,
    output wire tmem_status_e export_rsp_ld_status,
    output wire [7:0] export_rsp_ld_lane_mask,
    output wire export_rsp_ld_ecc_ce, export_rsp_ld_ecc_ue,
    output wire export_rsp_write_paid,
    output wire [2:0] export_rsp_write_status,
    output wire export_rsp_write_error, export_rsp_write_corrected,
    output wire export_busy, export_parked, export_protocol_fault,
    input wire close_valid,
    output wire close_ready,
    input wire [31:0] close_epoch,
    input wire [63:0] close_source_base, close_source_end, close_dest_base, close_dest_end,
    input wire close_cfg_terminal_allow,
    output wire close_busy, close_cfg_pay, close_complete,
    output wire [31:0] close_paid_epoch,
    output wire [63:0] close_paid_dest_base, close_paid_dest_end,
    output wire p212_source_booked,
    output wire [31:0] p212_source_epoch, p212_dest_epoch,
    output wire [63:0] p212_source_base, p212_source_end, p212_dest_base, p212_dest_end,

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
    wire cfg_valid, cfg_ready, cfg_enable, cfg_allow_read, cfg_allow_write;
    wire [WINDOW_BITS-1:0] cfg_window_base, cfg_window_end;
    wire [7:0] cfg_tag, cfg_rsp_tag;
    wire cfg_rsp_valid, cfg_rsp_ready;
    wire [1:0] cfg_rsp_status;
    wire source_booked;
    wire [31:0] booked_source_epoch, dest_grant_epoch;
    wire [63:0] booked_source_base, booked_source_end, dest_grant_base, dest_grant_end;
    wire client_req_valid, client_req_ready, client_rsp_valid, client_rsp_ready;
    wire [1:0] client_req_op, client_rsp_op;
    wire [24:0] client_req_beat;
    wire [7:0] client_req_tag, client_rsp_tag;
    wire [511:0] client_req_data, client_rsp_data;
    wire [63:0] client_req_strobe;
    wire [2:0] client_rsp_status;
    wire client_rsp_corrected, client_rsp_error;

    wire row_read_cmd_valid, row_read_cmd_ready;
    wire [31:0] row_read_cmd_epoch;
    wire [TCU_V2_DESC_ID_W-1:0] row_read_cmd_desc_id;
    wire row_read_rsp_valid, row_read_rsp_ready;
    wire [31:0] row_read_rsp_epoch;
    wire [TCU_V2_DESC_ID_W-1:0] row_read_rsp_desc_id;
    wire [1:0] row_read_rsp_status;
    wire [7:0][63:0] row_read_rsp_data;
    wire row_read_rsp_ld_paid, row_read_rsp_ld_ecc_ce, row_read_rsp_ld_ecc_ue;
    wire tmem_status_e row_read_rsp_ld_status;
    wire [7:0] row_read_rsp_ld_lane_mask;

    logic [31:0] retired_epoch_q;
    logic source_diagnosis_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            retired_epoch_q <= '0;
            source_diagnosis_q <= 1'b0;
        end else begin
            if (write_rsp_valid && write_rsp_ready && write_rsp_status == 2'd0)
                retired_epoch_q <= write_rsp_epoch;
            if (import_protocol_fault || compute_protocol_fault || retirement_protocol_fault || route_fault)
                source_diagnosis_q <= 1'b1;
        end
    end

    assign {p212_source_booked,p212_source_epoch,p212_source_base,p212_source_end} =
        {source_booked,booked_source_epoch,booked_source_base,booked_source_end};
    assign {p212_dest_epoch,p212_dest_base,p212_dest_end} =
        {dest_grant_epoch,dest_grant_base,dest_grant_end};

    VX_dxa_v2_hbm_result_write_grant_core #(
        .ADDR_BITS(HBM_ADDR_WIDTH), .ENABLE_WRITE_WINDOW_CLOSE(ENABLE_WRITE_WINDOW_CLOSE)
    ) u_grant (
        .clk, .reset, .source_launch(import_valid && import_ready), .source_launch_epoch(import_epoch),
        .source_window_base(64'(import_window_base)), .source_window_end(64'(import_window_end)),
        .write_retired, .write_retired_epoch(retired_epoch_q),
        .independent_fault(tmem_protocol_fault || source_diagnosis_q || guard_protocol_fault[2]),
        .auth_valid, .auth_ready, .auth_epoch, .auth_tag(8'h9d), .auth_base, .auth_end,
        .cfg_terminal_allow, .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
        .cfg_window_base, .cfg_window_end, .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_tag, .cfg_rsp_status,
        .auth_rsp_valid, .auth_rsp_ready, .auth_rsp_epoch, .auth_rsp_tag, .auth_rsp_status,
        .auth_rsp_cfg_paid, .auth_rsp_cfg_status, .dest_grant_live, .dest_grant_epoch, .dest_grant_base, .dest_grant_end,
        .source_booked, .booked_source_epoch, .booked_source_base, .booked_source_end,
        .grant_protocol_fault,
        .close_valid, .close_ready, .close_epoch, .close_source_base, .close_source_end,
        .close_dest_base, .close_dest_end, .close_cfg_terminal_allow,
        .close_busy, .close_cfg_pay, .close_complete, .close_paid_epoch,
        .close_paid_dest_base, .close_paid_dest_end
    );

    VX_hbm3e_guarded_window_port #(.ADDR_BITS(HBM_ADDR_WIDTH), .CLIENT_TAG_BITS(GUARD_TAG_BITS)) u_window (
        .clk, .reset, .cfg_valid, .cfg_ready, .cfg_enable, .cfg_allow_read, .cfg_allow_write,
        .cfg_window_base, .cfg_window_end, .cfg_tag, .cfg_rsp_valid, .cfg_rsp_ready, .cfg_rsp_tag, .cfg_rsp_status,
        .client_req_valid, .client_req_ready, .client_req_op, .client_req_beat, .client_req_tag,
        .client_req_data, .client_req_strobe, .client_rsp_valid, .client_rsp_ready, .client_rsp_op,
        .client_rsp_tag, .client_rsp_data, .client_rsp_corrected, .client_rsp_error, .client_rsp_status,
        .guard_req_valid(guard_req_valid[2]), .guard_req_ready(guard_req_ready[2]),
        .guard_req_op(guard_req_op[2]), .guard_req_beat(guard_req_beat[2]), .guard_req_tag(guard_req_tag[2]),
        .guard_req_data(guard_req_data[2]), .guard_req_strobe(guard_req_strobe[2]),
        .guard_rsp_valid(guard_rsp_valid[2]), .guard_rsp_ready(guard_rsp_ready[2]),
        .guard_rsp_op(guard_rsp_op[2]), .guard_rsp_tag(guard_rsp_tag[2]), .guard_rsp_data(guard_rsp_data[2]),
        .guard_rsp_corrected(guard_rsp_corrected[2]), .guard_rsp_error(guard_rsp_error[2]),
        .protocol_fault(guard_protocol_fault[2])
    );

    VX_dxa_v2_guarded_gzip128_tmem_i8_kpair_retired #(
        .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(READ_TAG), .RAW_RECORD_PROFILE(RAW_RECORD_PROFILE),
        .REQUIRE_IMPORT_WRITE_ORIGIN(REQUIRE_IMPORT_WRITE_ORIGIN)
    ) u_local (
        .clk, .reset, .allocation_live, .tmem_protocol_fault,
        .terminal_take, .terminal_epoch, .terminal_ready,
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
        .guard_req_valid(guard_req_valid[1:0]), .guard_req_ready(guard_req_ready[1:0]), .guard_req_op(guard_req_op[1:0]),
        .guard_req_beat(guard_req_beat[1:0]), .guard_req_tag(guard_req_tag[1:0]), .guard_req_data(guard_req_data[1:0]),
        .guard_req_strobe(guard_req_strobe[1:0]), .guard_rsp_valid(guard_rsp_valid[1:0]),
        .guard_rsp_ready(guard_rsp_ready[1:0]), .guard_rsp_op(guard_rsp_op[1:0]), .guard_rsp_tag(guard_rsp_tag[1:0]),
        .guard_rsp_data(guard_rsp_data[1:0]), .guard_rsp_corrected(guard_rsp_corrected[1:0]),
        .guard_rsp_error(guard_rsp_error[1:0]), .guard_protocol_fault(guard_protocol_fault[1:0]),
        .source_protocol_fault, .write_destination_route, .readback_destination_route, .route_fault,
        .st_req_valid, .st_req_ready, .st_req, .st_ack_valid, .st_ack_ready, .st_ack, .full_write_commit, .full_write_origin,
        .ld_valid, .ld_ready, .ld_req, .ld_rsp_valid, .ld_rsp_ready, .ld_rsp,
        .compute_valid, .compute_ready, .tile_terminal_allow, .write_store_terminal_allow, .readback_terminal_allow,
        .compute_epoch, .compute_desc_id, .ld_terminal_allow, .array_terminal_allow,
        .write_rsp_valid, .write_rsp_ready, .write_rsp_epoch, .write_rsp_desc_id, .write_rsp_status,
        .write_rsp_tile_paid, .write_rsp_tile_status, .write_rsp_tile_flags, .write_rsp_tile_ld_paid, .write_rsp_tile_ld_status,
        .write_rsp_tile_ld_ecc_ce, .write_rsp_tile_ld_ecc_ue, .write_rsp_tile_uop_paid, .write_rsp_tile_array_paid,
        .write_rsp_st_paid, .write_rsp_st_status, .write_rsp_write_mask, .write_retired, .result_access,
        .compute_busy, .compute_parked, .compute_protocol_fault,
        .read_cmd_valid(row_read_cmd_valid), .read_cmd_ready(row_read_cmd_ready),
        .read_cmd_epoch(row_read_cmd_epoch), .read_cmd_desc_id(row_read_cmd_desc_id),
        .read_rsp_valid(row_read_rsp_valid), .read_rsp_ready(row_read_rsp_ready), .read_rsp_epoch(row_read_rsp_epoch),
        .read_rsp_desc_id(row_read_rsp_desc_id), .read_rsp_status(row_read_rsp_status), .read_rsp_data(row_read_rsp_data),
        .read_rsp_ld_paid(row_read_rsp_ld_paid), .read_rsp_ld_status(row_read_rsp_ld_status),
        .read_rsp_ld_lane_mask(row_read_rsp_ld_lane_mask), .read_rsp_ld_ecc_ce(row_read_rsp_ld_ecc_ce),
        .read_rsp_ld_ecc_ue(row_read_rsp_ld_ecc_ue), .retirement_busy, .retirement_parked, .retirement_protocol_fault
    );

    VX_dxa_v2_guarded_kpair_result_egress_owner #(
        .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .GUARD_TAG_BITS(GUARD_TAG_BITS)
    ) u_export (
        .clk, .reset, .allocation_live, .transport_protocol_fault(guard_protocol_fault[2] || grant_protocol_fault),
        .p160_protocol_fault(retirement_protocol_fault), .source_booked,
        .booked_source_epoch, .booked_source_base, .booked_source_end,
        .dest_grant_live, .dest_grant_epoch, .dest_grant_base, .dest_grant_end,
        .p160_write_fire(write_rsp_valid && write_rsp_ready), .p160_write_epoch(write_rsp_epoch),
        .p160_write_desc_id(write_rsp_desc_id), .p160_write_status(write_rsp_status), .p160_write_retired(write_retired),
        .export_cmd_valid, .export_cmd_ready, .export_cmd_epoch, .export_cmd_desc_id, .export_cmd_tag, .export_cmd_dst,
        .row_read_cmd_valid, .row_read_cmd_ready, .row_read_cmd_epoch, .row_read_cmd_desc_id,
        .row_read_rsp_valid, .row_read_rsp_ready, .row_read_rsp_epoch, .row_read_rsp_desc_id, .row_read_rsp_status,
        .row_read_rsp_data, .row_read_rsp_ld_paid, .row_read_rsp_ld_status, .row_read_rsp_ld_lane_mask,
        .row_read_rsp_ld_ecc_ce, .row_read_rsp_ld_ecc_ue, .read_terminal_allow,
        .client_req_valid, .client_req_ready, .client_req_op, .client_req_beat, .client_req_tag, .client_req_data,
        .client_req_strobe, .client_rsp_valid, .client_rsp_ready, .client_rsp_op, .client_rsp_tag,
        .client_rsp_data, .client_rsp_corrected, .client_rsp_error, .client_rsp_status, .write_terminal_allow,
        .export_rsp_valid, .export_rsp_ready, .export_rsp_epoch, .export_rsp_desc_id, .export_rsp_tag, .export_rsp_dst,
        .export_rsp_status, .export_rsp_verified_bytes, .export_rsp_read_paid, .export_rsp_read_status,
        .export_rsp_ld_paid, .export_rsp_ld_status, .export_rsp_ld_lane_mask, .export_rsp_ld_ecc_ce, .export_rsp_ld_ecc_ue,
        .export_rsp_write_paid, .export_rsp_write_status, .export_rsp_write_error, .export_rsp_write_corrected,
        .busy(export_busy), .parked(export_parked), .protocol_fault(export_protocol_fault)
    );
endmodule
