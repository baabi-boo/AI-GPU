// SPDX-License-Identifier: Apache-2.0
//
// Test-only ownership wiring: the same accepted launch reaches the legacy
// DXA engine, its published receiver, and the opt-in dispatcher. The CTA
// outputs are modeled typed mailboxes, not a stock barrier implementation.
module tb_dxa_v2_cta_completion_dispatch (
    input  wire                 clk,
    input  wire                 reset,

    input  wire                 e_cmd_valid,
    output wire                 e_cmd_ready,
    input  wire [7:0]           e_cmd_tag,
    input  wire [2:0]           e_cmd_rank,
    input  wire [47:0]          e_cmd_source,
    input  wire [17:0]          e_cmd_lmem,
    output wire                 e_expect_fire,
    output wire [7:0]           e_expect_tag,
    output wire [2:0]           e_expect_mask,
    output wire [18:0]          e_expect_bytes,

    output wire                 e_gmem_req_valid,
    input  wire                 e_gmem_req_ready,
    output wire [47:0]          e_gmem_req_addr,
    output wire [1:0]           e_gmem_req_size,
    input  wire                 e_gmem_rsp_valid,
    output wire                 e_gmem_rsp_ready,
    input  wire [63:0]          e_gmem_rsp_data,
    input  wire                 e_gmem_rsp_error,

    output wire                 e_lmem_req_valid,
    input  wire                 e_lmem_req_ready,
    output wire [1:0]           e_lmem_req_cta,
    output wire [17:0]          e_lmem_req_addr,
    output wire [1:0]           e_lmem_req_size,
    output wire [63:0]          e_lmem_req_data,
    input  wire                 e_lmem_rsp_valid,
    output wire                 e_lmem_rsp_ready,
    input  wire                 e_lmem_rsp_error,
    output wire                 e_codec_activity,

    input  wire                 e_retire_permit,
    output wire                 e_retire_valid,
    output wire                 e_retire_ready,
    output wire [7:0]           e_retire_tag,
    output wire [2:0]           e_retire_mask,
    output wire [1:0]           e_retire_outcome,
    output wire [3:0]           e_retire_status,
    output wire [2:0]           e_retire_codec,
    output wire [2:0][18:0]     e_retire_bytes,

    output wire [2:0]           e_cta_valid,
    input  wire [2:0]           e_cta_ready,
    output wire [2:0][7:0]      e_cta_tag,
    output wire [2:0][1:0]      e_cta_outcome,
    output wire [2:0][18:0]     e_cta_bytes,
    output wire                 e_agg_valid,
    input  wire                 e_agg_ready,
    output wire [7:0]           e_agg_tag,
    output wire [2:0]           e_agg_mask,
    output wire [2:0]           e_agg_notified,
    output wire [1:0]           e_agg_outcome,
    output wire [3:0]           e_agg_status,
    output wire [2:0]           e_agg_codec,
    output wire [2:0][18:0]     e_agg_bytes,
    output wire                 e_receiver_fault,
    output wire                 e_dispatch_fault,

    output wire                 i_launch_ready,
    input  wire                 i_launch_fire,
    input  wire [7:0]           i_launch_tag,
    input  wire [2:0]           i_launch_mask,
    input  wire [18:0]          i_launch_bytes,
    input  wire                 i_expect_fire,
    input  wire [7:0]           i_expect_tag,
    input  wire [2:0]           i_expect_mask,
    input  wire [18:0]          i_expect_bytes,
    input  wire                 i_retire_valid,
    output wire                 i_retire_ready,
    input  wire [7:0]           i_retire_tag,
    input  wire [2:0]           i_retire_mask,
    input  wire [1:0]           i_retire_outcome,
    input  wire [3:0]           i_retire_status,
    input  wire [2:0]           i_retire_codec,
    input  wire [2:0][18:0]     i_retire_bytes,
    output wire [2:0]           i_cta_valid,
    input  wire [2:0]           i_cta_ready,
    output wire [2:0][7:0]      i_cta_tag,
    output wire [2:0][1:0]      i_cta_outcome,
    output wire [2:0][18:0]     i_cta_bytes,
    output wire                 i_agg_valid,
    input  wire                 i_agg_ready,
    output wire [7:0]           i_agg_tag,
    output wire [2:0]           i_agg_mask,
    output wire [2:0]           i_agg_notified,
    output wire [1:0]           i_agg_outcome,
    output wire [3:0]           i_agg_status,
    output wire [2:0]           i_agg_codec,
    output wire [2:0][18:0]     i_agg_bytes,
    output wire                 i_fault
);
    wire engine_cmd_ready, receiver_launch_ready, dispatch_launch_ready, dispatch_retire_ready;
    wire expect_valid, expect_ready;
    wire done_valid, done_ready;
    wire [7:0] done_tag;
    wire [2:0] done_mask, done_codec;
    wire [3:0] done_status;
    wire [2:0][18:0] done_bytes;
    wire unused_de_reset, de_req_valid, de_in_valid, de_out_ready, de_rsp_ready;
    wire [1:0] unused_de_codec;
    wire [31:0] unused_de_input_bytes, unused_de_output_bytes;
    wire [7:0] unused_de_in_data;
    wire armed_launch_ready = receiver_launch_ready && dispatch_launch_ready;
    wire launch_fire = e_cmd_valid && e_cmd_ready;

    assign e_cmd_ready = armed_launch_ready && engine_cmd_ready;
    assign e_expect_fire = expect_valid && expect_ready;
    assign e_retire_ready = e_retire_permit && dispatch_retire_ready;
    assign e_codec_activity = de_req_valid || de_in_valid || de_out_ready || de_rsp_ready;

    VX_dxa_v2_engine #(.NUM_CTA(3)) u_engine (
        .clk, .reset, .cmd_valid(e_cmd_valid && armed_launch_ready), .cmd_ready(engine_cmd_ready),
        .cmd_tag(e_cmd_tag), .cmd_rank(e_cmd_rank), .cmd_elem_log2(2'd2),
        .cmd_source_base(e_cmd_source), .cmd_lmem_base(e_cmd_lmem),
        .cmd_shape({64'd0, 16'd3}), .cmd_extent({64'd0, 16'd3}), .cmd_origin('0), .cmd_strides({192'd0, 48'd4}),
        .cmd_cta_mask(3'b101), .cmd_expected_bytes(19'd12), .cmd_oob_fill('0), .cmd_swizzle('0),
        .cmd_im2col(1'b0), .cmd_batch('0), .cmd_step('0), .cmd_dilation('0), .cmd_pad('0),
        .cmd_decompress(1'b0), .cmd_codec('0), .cmd_input_bytes('0),
        .expect_valid, .expect_ready, .expect_tag(e_expect_tag), .expect_cta_mask(e_expect_mask), .expect_bytes(e_expect_bytes),
        .gmem_req_valid(e_gmem_req_valid), .gmem_req_ready(e_gmem_req_ready), .gmem_req_addr(e_gmem_req_addr),
        .gmem_req_size(e_gmem_req_size), .gmem_rsp_valid(e_gmem_rsp_valid), .gmem_rsp_ready(e_gmem_rsp_ready),
        .gmem_rsp_data(e_gmem_rsp_data), .gmem_rsp_error(e_gmem_rsp_error),
        .lmem_req_valid(e_lmem_req_valid), .lmem_req_ready(e_lmem_req_ready), .lmem_req_cta(e_lmem_req_cta),
        .lmem_req_addr(e_lmem_req_addr), .lmem_req_size(e_lmem_req_size), .lmem_req_data(e_lmem_req_data),
        .lmem_rsp_valid(e_lmem_rsp_valid), .lmem_rsp_ready(e_lmem_rsp_ready), .lmem_rsp_error(e_lmem_rsp_error),
        .de_reset(unused_de_reset), .de_req_valid(de_req_valid), .de_req_ready(1'b0), .de_req_codec(unused_de_codec),
        .de_req_input_bytes(unused_de_input_bytes), .de_req_output_bytes(unused_de_output_bytes),
        .de_in_valid(de_in_valid), .de_in_ready(1'b0), .de_in_data(unused_de_in_data),
        .de_out_valid(1'b0), .de_out_ready(de_out_ready), .de_out_data('0), .de_out_last(1'b0),
        .de_rsp_valid(1'b0), .de_rsp_ready(de_rsp_ready), .de_rsp_error('0),
        .done_valid, .done_ready, .done_tag, .done_cta_mask(done_mask), .done_status, .done_codec_status(done_codec), .done_bytes
    );
    VX_dxa_v2_completion_receiver #(.NUM_CTA(3)) u_receiver (
        .clk, .reset, .launch_ready(receiver_launch_ready), .launch_fire, .launch_tag(e_cmd_tag),
        .launch_cta_mask(3'b101), .launch_expected_bytes(19'd12),
        .expect_valid, .expect_ready, .expect_tag(e_expect_tag), .expect_cta_mask(e_expect_mask), .expect_bytes(e_expect_bytes),
        .done_valid, .done_ready, .done_tag, .done_cta_mask(done_mask), .done_status, .done_codec_status(done_codec), .done_bytes,
        .retire_valid(e_retire_valid), .retire_ready(e_retire_ready), .retire_tag(e_retire_tag), .retire_cta_mask(e_retire_mask),
        .retire_outcome(e_retire_outcome), .retire_status(e_retire_status), .retire_codec_status(e_retire_codec),
        .retire_bytes(e_retire_bytes), .protocol_fault(e_receiver_fault)
    );
    VX_dxa_v2_cta_completion_dispatch #(.NUM_CTA(3)) u_dispatch (
        .clk, .reset, .launch_ready(dispatch_launch_ready), .launch_fire, .launch_tag(e_cmd_tag),
        .launch_cta_mask(3'b101), .launch_expected_bytes(19'd12),
        .expect_fire(e_expect_fire), .expect_tag(e_expect_tag), .expect_cta_mask(e_expect_mask), .expect_bytes(e_expect_bytes),
        .retire_valid(e_retire_valid && e_retire_permit), .retire_ready(dispatch_retire_ready),
        .retire_tag(e_retire_tag), .retire_cta_mask(e_retire_mask), .retire_outcome(e_retire_outcome),
        .retire_status(e_retire_status), .retire_codec_status(e_retire_codec), .retire_bytes(e_retire_bytes),
        .cta_valid(e_cta_valid), .cta_ready(e_cta_ready), .cta_tag(e_cta_tag),
        .cta_outcome(e_cta_outcome), .cta_bytes(e_cta_bytes),
        .agg_valid(e_agg_valid), .agg_ready(e_agg_ready), .agg_tag(e_agg_tag), .agg_cta_mask(e_agg_mask),
        .agg_notified_mask(e_agg_notified), .agg_outcome(e_agg_outcome),
        .agg_status(e_agg_status), .agg_codec_status(e_agg_codec), .agg_bytes(e_agg_bytes),
        .protocol_fault(e_dispatch_fault)
    );
    VX_dxa_v2_cta_completion_dispatch #(.NUM_CTA(3)) u_injected_dispatch (
        .clk, .reset, .launch_ready(i_launch_ready), .launch_fire(i_launch_fire), .launch_tag(i_launch_tag),
        .launch_cta_mask(i_launch_mask), .launch_expected_bytes(i_launch_bytes),
        .expect_fire(i_expect_fire), .expect_tag(i_expect_tag), .expect_cta_mask(i_expect_mask), .expect_bytes(i_expect_bytes),
        .retire_valid(i_retire_valid), .retire_ready(i_retire_ready),
        .retire_tag(i_retire_tag), .retire_cta_mask(i_retire_mask), .retire_outcome(i_retire_outcome),
        .retire_status(i_retire_status), .retire_codec_status(i_retire_codec), .retire_bytes(i_retire_bytes),
        .cta_valid(i_cta_valid), .cta_ready(i_cta_ready), .cta_tag(i_cta_tag),
        .cta_outcome(i_cta_outcome), .cta_bytes(i_cta_bytes), .agg_valid(i_agg_valid), .agg_ready(i_agg_ready),
        .agg_tag(i_agg_tag), .agg_cta_mask(i_agg_mask), .agg_notified_mask(i_agg_notified),
        .agg_outcome(i_agg_outcome), .agg_status(i_agg_status), .agg_codec_status(i_agg_codec), .agg_bytes(i_agg_bytes),
        .protocol_fault(i_fault)
    );
endmodule
