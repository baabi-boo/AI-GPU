// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Optional exclusive composition with a real guarded read pair and stock TMEM
// connector. The platform owns the fixed allocation and prohibits any other
// TMEM writer until coordinated reset. This unit does not allocate or release
// that storage; taking a public import receipt is the only compute grant.
module VX_dxa_v2_guarded_gzip128_tmem_i8_kpair
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
#(
    parameter integer ADDR_WIDTH = 48,
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [GUARD_TAG_BITS-1:0] READ_TAG = GUARD_TAG_BITS'(8'hd0),
    parameter bit ENABLE_COMPUTE = 1'b1,
    parameter bit ATOMIC_COMPUTE_INTAKE = 1'b0,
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
    input  wire [31:0] compute_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] compute_desc_id,
    input  wire ld_terminal_allow, array_terminal_allow,

    output wire tile_valid,
    input  wire tile_ready,
    output wire [31:0] tile_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] tile_desc_id,
    output wire [1:0] tile_status,
    output wire [3:0][3:0][31:0] tile_data,
    output wire tcu_v2_fp_flags_t tile_flags,
    output wire [1:0] tile_ld_paid, tile_ld_ecc_ce, tile_ld_ecc_ue, tile_uop_paid,
    output wire tmem_status_e [1:0] tile_ld_status,
    output wire tile_array_paid,
    output wire compute_busy, compute_parked, compute_protocol_fault,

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
    output wire terminal_ready,
    // Raw feeder observation only, never used by the producer to authorize work.
    output wire [55:0] source_feed_audit
);
    wire de_cmd_ready, owner_begin_ready;
    wire de_valid, de_ready, de_source_valid, de_gzip_valid, de_source_corrected, de_protocol_fault;
    wire [TMEM_TAG_W-1:0] de_tag;
    wire [1:0] de_status, de_source_status;
    wire [2:0] de_gzip_status, de_raw_error;
    wire [7:0] de_staged_bytes;
    wire [31:0] de_source_bytes;
    wire [1023:0] de_record;
    wire path_fault = de_protocol_fault || source_protocol_fault ||
                      (|guard_protocol_fault) || tmem_protocol_fault;

    assign import_ready = de_cmd_ready && owner_begin_ready;
    wire launch = import_valid && import_ready;

    // Profiles 1 and 2 are raw LZ4 and raw Snappy, respectively.
    // A raw codec receipt is not, and cannot be treated as, a gzip payment.
    wire [1:0] selected_record_codec;
    wire de_local_rejected;
    wire [31:0] verified_raw_epoch, verified_raw_crc32;
    wire verified_raw_codec_paid, verified_raw_decoder_paid;
    wire [2:0] verified_raw_codec_status, verified_raw_decoder_status;
    if (RAW_RECORD_PROFILE == 0) begin : g_gzip_record
        VX_de_gzip_readahead_record #(
            .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .JOB_TAG_BITS(TMEM_TAG_W),
            .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(READ_TAG), .RECORD_BYTES(128)
        ) u_record (
            .source_feed_audit(source_feed_audit),
            .clk, .reset,
            .cmd_valid(import_valid && owner_begin_ready), .cmd_ready(de_cmd_ready),
            .cmd_tag(import_tag), .cmd_base(import_base), .cmd_bytes(import_bytes),
            .cmd_window_base(import_window_base), .cmd_window_end(import_window_end),
            .source_terminal_allow, .gzip_terminal_allow,
            .rsp_valid(de_valid), .rsp_ready(de_ready), .rsp_tag(de_tag), .rsp_status(de_status),
            .rsp_record(de_record), .rsp_source_valid(de_source_valid), .rsp_source_status(de_source_status),
            .rsp_source_bytes(de_source_bytes), .rsp_source_prefix_corrected(de_source_corrected),
            .rsp_gzip_valid(de_gzip_valid), .rsp_gzip_status(de_gzip_status), .rsp_raw_error(de_raw_error),
            .rsp_staged_bytes(de_staged_bytes),
            .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
            .guard_req_tag, .guard_req_data, .guard_req_strobe,
            .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag,
            .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
            .guard_protocol_fault, .source_protocol_fault, .protocol_fault(de_protocol_fault)
        );
        assign {selected_record_codec,de_local_rejected,verified_raw_epoch,verified_raw_crc32,verified_raw_codec_paid,verified_raw_decoder_paid,
            verified_raw_codec_status,verified_raw_decoder_status} = '0;
        wire unused_import_format = &{1'b0,import_codec,import_crc_present,import_expected_crc32};
    end else if (RAW_RECORD_PROFILE == 1 || RAW_RECORD_PROFILE == 2) begin : g_verified_raw_record
        localparam bit REQUIRE_SNAPPY = RAW_RECORD_PROFILE == 2;
        assign selected_record_codec = 2'(RAW_RECORD_PROFILE);
        assign de_local_rejected = 1'b0;
        wire unused_import_format = &{1'b0,import_codec,import_crc_present};
        wire [2:0] raw_record_status;
        wire checked_codec_echo, raw_protocol_fault;
        assign de_gzip_valid = 1'b0;
        assign de_gzip_status = '0;
        assign de_raw_error = '0;
        assign de_status = (raw_record_status == 3'd0) ? 2'd0 :
                           (raw_record_status == 3'd2) ? 2'd1 :
                           (raw_record_status == 3'd3) ? 2'd2 : 2'd3;
        assign de_protocol_fault = raw_protocol_fault || (de_valid && (checked_codec_echo !== REQUIRE_SNAPPY));

        VX_de_verified_raw_readahead_record #(
            .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH), .GUARD_TAG_BITS(GUARD_TAG_BITS),
            .READ_TAG(READ_TAG)
        ) u_record (
            .source_feed_audit(source_feed_audit),
            .clk, .reset, .cmd_valid(import_valid && owner_begin_ready), .cmd_ready(de_cmd_ready),
            .cmd_epoch(import_epoch), .cmd_tag(import_tag), .cmd_snappy(REQUIRE_SNAPPY),
            .cmd_base(import_base), .cmd_bytes(import_bytes), .cmd_expected_crc32(import_expected_crc32),
            .cmd_window_base(import_window_base), .cmd_window_end(import_window_end),
            .source_terminal_allow, .codec_terminal_allow(gzip_terminal_allow),
            .rsp_valid(de_valid), .rsp_ready(de_ready), .rsp_epoch(verified_raw_epoch),
            .rsp_tag(de_tag), .rsp_snappy(checked_codec_echo), .rsp_status(raw_record_status),
            .rsp_source_paid(de_source_valid), .rsp_source_status(de_source_status),
            .rsp_source_bytes(de_source_bytes), .rsp_source_prefix_corrected(de_source_corrected),
            .rsp_codec_paid(verified_raw_codec_paid), .rsp_codec_status(verified_raw_codec_status),
            .rsp_decoder_paid(verified_raw_decoder_paid), .rsp_decoder_status(verified_raw_decoder_status),
            .rsp_decoded(de_staged_bytes), .rsp_decoded_crc32(verified_raw_crc32), .rsp_record(de_record),
            .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
            .guard_req_tag, .guard_req_data, .guard_req_strobe, .guard_rsp_valid, .guard_rsp_ready,
            .guard_rsp_op, .guard_rsp_tag, .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
            .guard_protocol_fault, .source_protocol_fault, .protocol_fault(raw_protocol_fault)
        );
    end else if (RAW_RECORD_PROFILE == 3) begin : g_dynamic_record
        wire [2:0] combined_status, selected_codec_status, embedded_gzip_error, raw_decoder_status;
        wire combined_codec_paid, raw_decoder_paid, record_fault;
        assign de_local_rejected = combined_status == 3'd1;
        assign de_status = combined_status==3'd0 ? 2'd0 :
                           combined_status==3'd2 ? 2'd1 : combined_status==3'd3 ? 2'd2 : 2'd3;
        assign de_gzip_valid = selected_record_codec==0 && combined_codec_paid;
        assign de_gzip_status = de_gzip_valid ? selected_codec_status : '0;
        assign de_raw_error = de_gzip_valid ? embedded_gzip_error : '0;
        assign verified_raw_codec_paid = selected_record_codec!=0 && combined_codec_paid;
        assign verified_raw_codec_status = verified_raw_codec_paid ? selected_codec_status : '0;
        assign verified_raw_decoder_paid = verified_raw_codec_paid && raw_decoder_paid;
        assign verified_raw_decoder_status = verified_raw_decoder_paid ? raw_decoder_status : '0;
        assign de_protocol_fault = record_fault;
        VX_de_cold_codec_record #(
            .ADDR_WIDTH(ADDR_WIDTH), .HBM_ADDR_WIDTH(HBM_ADDR_WIDTH),
            .GUARD_TAG_BITS(GUARD_TAG_BITS), .READ_TAG(READ_TAG)
        ) u_record (
            .source_feed_audit(source_feed_audit),
            .clk, .reset, .cmd_valid(import_valid && owner_begin_ready), .cmd_ready(de_cmd_ready),
            .cmd_epoch(import_epoch), .cmd_tag(import_tag), .cmd_codec(import_codec),
            .cmd_crc_present(import_crc_present), .cmd_expected_crc32(import_expected_crc32),
            .cmd_base(import_base), .cmd_bytes(import_bytes),
            .cmd_window_base(import_window_base), .cmd_window_end(import_window_end),
            .source_terminal_allow, .codec_terminal_allow(gzip_terminal_allow),
            .rsp_valid(de_valid), .rsp_ready(de_ready), .rsp_epoch(verified_raw_epoch), .rsp_tag(de_tag),
            .rsp_codec(selected_record_codec), .rsp_status(combined_status),
            .rsp_source_paid(de_source_valid), .rsp_source_status(de_source_status),
            .rsp_source_bytes(de_source_bytes), .rsp_source_prefix_corrected(de_source_corrected),
            .rsp_codec_paid(combined_codec_paid), .rsp_codec_status(selected_codec_status),
            .rsp_gzip_embedded_error(embedded_gzip_error), .rsp_raw_decoder_paid(raw_decoder_paid),
            .rsp_raw_decoder_status(raw_decoder_status), .rsp_decoded_crc32(verified_raw_crc32),
            .rsp_decoded_bytes(de_staged_bytes), .rsp_record(de_record),
            .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat, .guard_req_tag,
            .guard_req_data, .guard_req_strobe, .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op,
            .guard_rsp_tag, .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error,
            .guard_protocol_fault, .source_protocol_fault, .protocol_fault(record_fault)
        );
    end else begin : g_invalid_profile
        assign {selected_record_codec,de_local_rejected} = '0;
        initial $fatal(1, "unknown raw record codec profile");
        // If synthesis ignores the simulation diagnostic, this branch
        // is still inert: no codec or source request can be elaborated.
        assign {de_cmd_ready,de_valid,de_source_valid,de_gzip_valid,de_source_corrected,
            de_tag,de_status,de_source_status,de_gzip_status,de_raw_error,de_staged_bytes,
            de_source_bytes,de_record,verified_raw_epoch,verified_raw_crc32,
            verified_raw_codec_paid,verified_raw_decoder_paid,
            verified_raw_codec_status,verified_raw_decoder_status} = '0;
        assign {guard_req_valid,guard_req_op,guard_req_beat,guard_req_tag,guard_req_data,
            guard_req_strobe,guard_rsp_ready,guard_protocol_fault,source_protocol_fault} = '0;
        assign de_protocol_fault = 1'b1;
        assign source_feed_audit = '0;
    end

    VX_de_gzip128_tmem_import_owner #(
        .USE_VERIFIED_RAW_RECORD(RAW_RECORD_PROFILE == 1 || RAW_RECORD_PROFILE == 2),
        .DYNAMIC_RECORD_CODEC(RAW_RECORD_PROFILE == 3),
        .REQUIRE_WRITE_ORIGIN(REQUIRE_IMPORT_WRITE_ORIGIN)
    ) u_import (
        .clk, .reset, .allocation_live, .terminal_take, .terminal_epoch, .terminal_ready,
        .begin_ready(owner_begin_ready), .begin_fire(launch),
        .begin_tag(import_tag), .begin_epoch(import_epoch), .begin_source_bytes(import_bytes),
        .begin_expected_crc32(import_expected_crc32),
        .begin_record_codec(RAW_RECORD_PROFILE == 3 ? import_codec : 2'(RAW_RECORD_PROFILE)),
        .de_rsp_record_codec(selected_record_codec), .de_rsp_local_rejected(de_local_rejected),
        .result_record_codec, .verified_raw_epoch, .verified_raw_codec_paid,
        .verified_raw_codec_status, .verified_raw_decoder_paid, .verified_raw_decoder_status, .verified_raw_crc32,
        .de_terminal_allow(record_terminal_allow), .st_terminal_allow(store_terminal_allow),
        .de_protocol_fault(path_fault), .de_rsp_valid(de_valid), .de_rsp_ready(de_ready),
        .de_rsp_tag(de_tag), .de_rsp_status(de_status), .de_rsp_record(de_record),
        .de_rsp_source_valid(de_source_valid), .de_rsp_source_status(de_source_status),
        .de_rsp_source_bytes(de_source_bytes), .de_rsp_source_prefix_corrected(de_source_corrected),
        .de_rsp_gzip_valid(de_gzip_valid), .de_rsp_gzip_status(de_gzip_status),
        .de_rsp_raw_error(de_raw_error), .de_rsp_staged_bytes(de_staged_bytes),
        .st_req_valid, .st_req_ready, .st_req_tag(st_req.tag), .st_req_region_id(st_req.region_id),
        .st_req_warp_id(st_req.warp_id), .st_req_row_base(st_req.row_base), .st_req_col_base(st_req.col_base),
        .st_req_num_rows(st_req.num_rows), .st_req_num_cols(st_req.num_cols),
        .st_req_col_major(st_req.col_major), .st_req_cell32_mode(st_req.cell32_mode),
        .st_req_data(st_req.data), .st_req_be(st_req.byte_en), .st_req_last(st_req.last),
        .st_ack_valid, .st_ack_ready, .st_ack_tag(st_ack.tag), .st_ack_warp_id(st_ack.warp_id),
        .st_ack_status(st_ack.status), .full_write_commit_valid(full_write_commit.valid),
        .full_write_commit_addr(full_write_commit.addr), .full_write_commit_data(full_write_commit.data),
        .full_write_origin_valid(full_write_origin.valid), .full_write_origin_conflict(full_write_origin.conflict),
        .full_write_origin_token(full_write_origin.token),
        .result_valid, .result_ready, .result_tag, .result_epoch, .result_status, .result_de_status, .result_de_paid,
        .result_gzip_status, .result_raw_error, .result_source_prefix_corrected,
        .result_verified_raw_codec_paid, .result_verified_raw_codec_status,
        .result_verified_raw_decoder_paid, .result_verified_raw_decoder_status,
        .result_tmem_paid, .result_tmem_status, .result_write_mask, .result_row_qualified,
        .published, .published_epoch, .busy(import_busy), .parked(import_parked),
        .protocol_fault(import_protocol_fault)
    );

    if (ENABLE_COMPUTE) begin : g_compute
        wire uop_valid, uop_ready, out_valid, out_ready;
        wire tcu_v2_uop_t uop;
        wire [3:0][255:0] a_tile, b_tile;
        wire [3:0][7:0] scale_a, scale_b;
        wire [3:0][3:0][31:0] c_tile, d_tile;
        wire [3:0][31:0] bias;
        wire [TCU_V2_DESC_ID_W-1:0] array_desc_id;
        wire tcu_v2_fp_flags_t array_flags;
        // The exclusive port contract is warp 2. A malformed returned warp
        // taints the live consumer, but never permits new work.
        wire wrong_load_warp = ld_rsp_valid && ld_rsp.warp_id !== 5'd2;
        wire consumer_fault = path_fault || import_protocol_fault || wrong_load_warp;

        VX_dxa_v2_tmem_i8_kpair_consumer #(.ATOMIC_COMMAND_INTAKE(ATOMIC_COMPUTE_INTAKE)) u_compute (
            .clk, .reset, .published, .published_epoch, .source_protocol_fault(consumer_fault),
            .cmd_valid(compute_valid), .cmd_ready(compute_ready), .cmd_epoch(compute_epoch),
            .cmd_desc_id(compute_desc_id), .rsp_valid(tile_valid), .rsp_ready(tile_ready), .rsp_epoch(tile_epoch),
            .rsp_desc_id(tile_desc_id), .rsp_status(tile_status), .rsp_d_tile(tile_data), .rsp_flags(tile_flags),
            .rsp_ld_paid(tile_ld_paid), .rsp_ld_status(tile_ld_status), .rsp_ld_ecc_ce(tile_ld_ecc_ce),
            .rsp_ld_ecc_ue(tile_ld_ecc_ue), .rsp_uop_paid(tile_uop_paid), .rsp_array_paid(tile_array_paid),
            .busy(compute_busy), .parked(compute_parked), .protocol_fault(compute_protocol_fault),
            .ld_terminal_allow, .array_terminal_allow,
            .ld_valid, .ld_ready, .ld_tag(ld_req.tag), .ld_row(ld_req.row), .ld_col(ld_req.col),
            .ld_rsp_valid, .ld_rsp_ready, .ld_rsp_tag(ld_rsp.tag), .ld_rsp_status(ld_rsp.status),
            .ld_rsp_data(ld_rsp.data), .ld_rsp_lane_mask(ld_rsp.lane_mask), .ld_rsp_last(ld_rsp.last),
            .ld_rsp_ecc_ce(ld_rsp.ecc_ce), .ld_rsp_ecc_ue(ld_rsp.ecc_ue),
            .uop_valid, .uop_ready, .uop_in(uop), .a_tile_in(a_tile), .b_tile_in(b_tile),
            .scale_a_in(scale_a), .scale_b_in(scale_b), .c_tile_in(c_tile), .bias_in(bias),
            .out_valid, .out_ready, .d_tile_out(d_tile), .out_desc_id(array_desc_id), .flags_out(array_flags)
        );

        VX_tcu_v2_systolic_top #(.ARRAY_M(4), .ARRAY_N(4), .ARRAY_K(8)) u_array (
            .clk, .reset, .uop_valid, .uop_ready, .uop_in(uop), .a_tile_in(a_tile), .b_tile_in(b_tile),
            .scale_a_in(scale_a), .scale_b_in(scale_b), .c_tile_in(c_tile), .bias_in(bias),
            .out_valid, .out_ready, .d_tile_out(d_tile), .out_desc_id(array_desc_id), .flags_out(array_flags),
            `UNUSED_PIN(busy), `UNUSED_PIN(active_cycles_out)
        );
    end else begin : g_import_only
        // A second import-only context cannot consume stock LD responses
        // or mint a compute event. Any unsolicited load response goes
        // to the diagnostic output, never to an import receipt.
        assign {compute_ready, tile_valid, tile_epoch, tile_desc_id, tile_status,
                tile_data, tile_flags, tile_ld_paid, tile_ld_ecc_ce, tile_ld_ecc_ue,
                tile_uop_paid, tile_ld_status, tile_array_paid, compute_busy,
                compute_parked, ld_valid, ld_req, ld_rsp_ready} = '0;
        assign compute_protocol_fault = (reset === 1'b0)
            && ((compute_valid !== 1'b0) || (ld_rsp_valid !== 1'b0));
        wire unused_compute_inputs = &{1'b0, compute_epoch, compute_desc_id,
            tile_ready, ld_terminal_allow, array_terminal_allow, ld_ready, ld_rsp};
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) launch |-> allocation_live);
    assert property (@(posedge clk) disable iff (reset)
        (compute_valid && compute_ready) |-> (published && compute_epoch == published_epoch));
`endif
endmodule
