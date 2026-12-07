// SPDX-License-Identifier: Apache-2.0
//
// Two independent cases in one model: an ordinary, unchanged raw DXA engine
// feeding the receiver, and direct injections at a separate receiver's ABI.
module tb_dxa_v2_completion_receiver (
    input  wire                 clk,
    input  wire                 reset,

    input  wire                 e_cmd_valid,
    output wire                 e_cmd_ready,
    input  wire [7:0]           e_cmd_tag,
    input  wire [2:0]           e_cmd_rank,
    input  wire [47:0]          e_cmd_source,
    input  wire [17:0]          e_cmd_lmem,
    output wire                 e_expect_valid,
    output wire                 e_expect_ready,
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

    input  wire                 e_forward_done,
    output wire                 e_done_valid,
    output wire                 e_done_ready,
    output wire [7:0]           e_done_tag,
    output wire [2:0]           e_done_mask,
    output wire [3:0]           e_done_status,
    output wire [2:0]           e_done_codec,
    output wire [2:0][18:0]     e_done_bytes,
    output wire                 e_retire_valid,
    input  wire                 e_retire_ready,
    output wire [1:0]           e_retire_outcome,
    output wire [7:0]           e_retire_tag,
    output wire [2:0]           e_retire_mask,
    output wire [3:0]           e_retire_status,
    output wire [2:0]           e_retire_codec,
    output wire [2:0][18:0]     e_retire_bytes,
    output wire                 e_fault,

    output wire                 i_launch_ready,
    input  wire                 i_launch_fire,
    input  wire [7:0]           i_launch_tag,
    input  wire [2:0]           i_launch_mask,
    input  wire [18:0]          i_launch_bytes,
    input  wire                 i_expect_valid,
    output wire                 i_expect_ready,
    input  wire [7:0]           i_expect_tag,
    input  wire [2:0]           i_expect_mask,
    input  wire [18:0]          i_expect_bytes,
    input  wire                 i_done_valid,
    output wire                 i_done_ready,
    input  wire [7:0]           i_done_tag,
    input  wire [2:0]           i_done_mask,
    input  wire [3:0]           i_done_status,
    input  wire [2:0]           i_done_codec,
    input  wire [2:0][18:0]     i_done_bytes,
    output wire                 i_retire_valid,
    input  wire                 i_retire_ready,
    output wire [1:0]           i_retire_outcome,
    output wire [7:0]           i_retire_tag,
    output wire [2:0]           i_retire_mask,
    output wire [3:0]           i_retire_status,
    output wire [2:0]           i_retire_codec,
    output wire [2:0][18:0]     i_retire_bytes,
    output wire                 i_fault
);
    wire e_launch_ready, engine_ready, receiver_done_ready;
    wire de_req_valid, de_in_valid, de_out_ready, de_rsp_ready;
    wire unused_de_reset;
    wire [1:0] unused_de_codec;
    wire [31:0] unused_de_input_bytes, unused_de_output_bytes;
    wire [7:0] unused_de_in_data;

    // One shared admission event: the receiver observes exactly the engine's
    // accepted launch. A test-only paired gate may stall the real DONE before
    // the receiver takes it; it never alters its fields or fabricates an ACK.
    assign e_cmd_ready = engine_ready && e_launch_ready;
    assign e_done_ready = e_forward_done && receiver_done_ready;
    assign e_codec_activity = de_req_valid || de_in_valid || de_out_ready || de_rsp_ready;
    VX_dxa_v2_engine #(.NUM_CTA(3)) u_engine (
        .clk, .reset,
        .cmd_valid(e_cmd_valid && e_launch_ready), .cmd_ready(engine_ready),
        .cmd_tag(e_cmd_tag), .cmd_rank(e_cmd_rank), .cmd_elem_log2(2'd2),
        .cmd_source_base(e_cmd_source), .cmd_lmem_base(e_cmd_lmem),
        .cmd_shape({64'd0, 16'd3}), .cmd_extent({64'd0, 16'd3}),
        .cmd_origin('0), .cmd_strides({192'd0, 48'd4}), .cmd_cta_mask(3'b101),
        .cmd_expected_bytes(19'd12), .cmd_oob_fill('0), .cmd_swizzle('0),
        .cmd_im2col(1'b0), .cmd_batch('0), .cmd_step('0), .cmd_dilation('0), .cmd_pad('0),
        .cmd_decompress(1'b0), .cmd_codec('0), .cmd_input_bytes('0),
        .expect_valid(e_expect_valid), .expect_ready(e_expect_ready), .expect_tag(e_expect_tag),
        .expect_cta_mask(e_expect_mask), .expect_bytes(e_expect_bytes),
        .gmem_req_valid(e_gmem_req_valid), .gmem_req_ready(e_gmem_req_ready), .gmem_req_addr(e_gmem_req_addr),
        .gmem_req_size(e_gmem_req_size), .gmem_rsp_valid(e_gmem_rsp_valid), .gmem_rsp_ready(e_gmem_rsp_ready),
        .gmem_rsp_data(e_gmem_rsp_data), .gmem_rsp_error(e_gmem_rsp_error),
        .lmem_req_valid(e_lmem_req_valid), .lmem_req_ready(e_lmem_req_ready), .lmem_req_cta(e_lmem_req_cta),
        .lmem_req_addr(e_lmem_req_addr), .lmem_req_size(e_lmem_req_size), .lmem_req_data(e_lmem_req_data),
        .lmem_rsp_valid(e_lmem_rsp_valid), .lmem_rsp_ready(e_lmem_rsp_ready), .lmem_rsp_error(e_lmem_rsp_error),
        .de_reset(unused_de_reset), .de_req_valid(de_req_valid), .de_req_ready(1'b0),
        .de_req_codec(unused_de_codec), .de_req_input_bytes(unused_de_input_bytes),
        .de_req_output_bytes(unused_de_output_bytes), .de_in_valid(de_in_valid),
        .de_in_ready(1'b0), .de_in_data(unused_de_in_data), .de_out_valid(1'b0), .de_out_ready(de_out_ready),
        .de_out_data('0), .de_out_last(1'b0), .de_rsp_valid(1'b0), .de_rsp_ready(de_rsp_ready), .de_rsp_error('0),
        .done_valid(e_done_valid), .done_ready(e_done_ready), .done_tag(e_done_tag),
        .done_cta_mask(e_done_mask), .done_status(e_done_status), .done_codec_status(e_done_codec),
        .done_bytes(e_done_bytes)
    );

    VX_dxa_v2_completion_receiver #(.NUM_CTA(3)) u_engine_receiver (
        .clk, .reset,
        .launch_ready(e_launch_ready), .launch_fire(e_cmd_valid && e_cmd_ready),
        .launch_tag(e_cmd_tag), .launch_cta_mask(3'b101), .launch_expected_bytes(19'd12),
        .expect_valid(e_expect_valid), .expect_ready(e_expect_ready), .expect_tag(e_expect_tag),
        .expect_cta_mask(e_expect_mask), .expect_bytes(e_expect_bytes),
        .done_valid(e_done_valid && e_forward_done), .done_ready(receiver_done_ready),
        .done_tag(e_done_tag), .done_cta_mask(e_done_mask), .done_status(e_done_status),
        .done_codec_status(e_done_codec), .done_bytes(e_done_bytes),
        .retire_valid(e_retire_valid), .retire_ready(e_retire_ready), .retire_outcome(e_retire_outcome),
        .retire_tag(e_retire_tag), .retire_cta_mask(e_retire_mask), .retire_status(e_retire_status),
        .retire_codec_status(e_retire_codec), .retire_bytes(e_retire_bytes), .protocol_fault(e_fault)
    );

    VX_dxa_v2_completion_receiver #(.NUM_CTA(3)) u_injected_receiver (
        .clk, .reset,
        .launch_ready(i_launch_ready), .launch_fire(i_launch_fire),
        .launch_tag(i_launch_tag), .launch_cta_mask(i_launch_mask), .launch_expected_bytes(i_launch_bytes),
        .expect_valid(i_expect_valid), .expect_ready(i_expect_ready), .expect_tag(i_expect_tag),
        .expect_cta_mask(i_expect_mask), .expect_bytes(i_expect_bytes),
        .done_valid(i_done_valid), .done_ready(i_done_ready), .done_tag(i_done_tag),
        .done_cta_mask(i_done_mask), .done_status(i_done_status), .done_codec_status(i_done_codec),
        .done_bytes(i_done_bytes),
        .retire_valid(i_retire_valid), .retire_ready(i_retire_ready), .retire_outcome(i_retire_outcome),
        .retire_tag(i_retire_tag), .retire_cta_mask(i_retire_mask), .retire_status(i_retire_status),
        .retire_codec_status(i_retire_codec), .retire_bytes(i_retire_bytes), .protocol_fault(i_fault)
    );
endmodule
