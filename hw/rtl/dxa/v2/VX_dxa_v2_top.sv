// SPDX-License-Identifier: Apache-2.0

// Standalone tensor DMA endpoint with a private codec; legacy DXA is unchanged.
module VX_dxa_v2_top #(
    parameter integer ADDR_WIDTH      = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer DIM_WIDTH       = 16,
    parameter integer NUM_CTA         = 8,
    parameter integer TAG_WIDTH       = 8,
    parameter integer DE_HISTORY_BYTES = 65536,
    localparam integer CTA_WIDTH      = (NUM_CTA > 1) ? $clog2(NUM_CTA) : 1,
    localparam integer COUNT_WIDTH    = LMEM_ADDR_WIDTH + 1
) (
    input  logic                                clk,
    input  logic                                reset,

    input  logic                                cmd_valid,
    output logic                                cmd_ready,
    input  logic [TAG_WIDTH-1:0]                cmd_tag,
    input  logic [2:0]                          cmd_rank,
    input  logic [1:0]                          cmd_elem_log2,
    input  logic [ADDR_WIDTH-1:0]               cmd_source_base,
    input  logic [LMEM_ADDR_WIDTH-1:0]          cmd_lmem_base,
    input  logic [4:0][DIM_WIDTH-1:0]           cmd_shape,
    input  logic [4:0][DIM_WIDTH-1:0]           cmd_extent,
    input  logic [4:0][DIM_WIDTH:0]             cmd_origin,
    input  logic [4:0][ADDR_WIDTH-1:0]          cmd_strides,
    input  logic [NUM_CTA-1:0]                  cmd_cta_mask,
    input  logic [COUNT_WIDTH-1:0]              cmd_expected_bytes,
    input  logic [63:0]                         cmd_oob_fill,
    input  logic [1:0]                          cmd_swizzle,
    input  logic                                cmd_im2col,
    input  logic [DIM_WIDTH-1:0]                cmd_batch,
    input  logic [1:0][DIM_WIDTH-1:0]           cmd_step,
    input  logic [1:0][DIM_WIDTH-1:0]           cmd_dilation,
    input  logic [1:0][DIM_WIDTH-1:0]           cmd_pad,
    input  logic                                cmd_decompress,
    input  logic [1:0]                          cmd_codec,
    input  logic [31:0]                         cmd_input_bytes,

    output logic                                expect_valid,
    input  logic                                expect_ready,
    output logic [TAG_WIDTH-1:0]                expect_tag,
    output logic [NUM_CTA-1:0]                  expect_cta_mask,
    output logic [COUNT_WIDTH-1:0]              expect_bytes,

    output logic                                gmem_req_valid,
    input  logic                                gmem_req_ready,
    output logic [ADDR_WIDTH-1:0]               gmem_req_addr,
    output logic [1:0]                          gmem_req_size,
    input  logic                                gmem_rsp_valid,
    output logic                                gmem_rsp_ready,
    input  logic [63:0]                         gmem_rsp_data,
    input  logic                                gmem_rsp_error,

    output logic                                lmem_req_valid,
    input  logic                                lmem_req_ready,
    output logic [CTA_WIDTH-1:0]                lmem_req_cta,
    output logic [LMEM_ADDR_WIDTH-1:0]          lmem_req_addr,
    output logic [1:0]                          lmem_req_size,
    output logic [63:0]                         lmem_req_data,
    input  logic                                lmem_rsp_valid,
    output logic                                lmem_rsp_ready,
    input  logic                                lmem_rsp_error,

    output logic                                done_valid,
    input  logic                                done_ready,
    output logic [TAG_WIDTH-1:0]                done_tag,
    output logic [NUM_CTA-1:0]                  done_cta_mask,
    output logic [3:0]                          done_status,
    output logic [2:0]                          done_codec_status,
    output logic [NUM_CTA-1:0][COUNT_WIDTH-1:0] done_bytes
);

    logic de_reset;
    logic de_req_valid, de_req_ready;
    logic [1:0] de_req_codec;
    logic [31:0] de_req_input_bytes, de_req_output_bytes;
    logic de_in_valid, de_in_ready;
    logic [7:0] de_in_data;
    logic de_out_valid, de_out_ready, de_out_last;
    logic [7:0] de_out_data;
    logic de_rsp_valid, de_rsp_ready;
    logic [2:0] de_rsp_error;

    VX_dxa_v2_engine #(
        .ADDR_WIDTH (ADDR_WIDTH),
        .LMEM_ADDR_WIDTH (LMEM_ADDR_WIDTH),
        .DIM_WIDTH (DIM_WIDTH),
        .NUM_CTA (NUM_CTA),
        .TAG_WIDTH (TAG_WIDTH)
    ) u_dma (
        .clk, .reset,
        .cmd_valid, .cmd_ready, .cmd_tag, .cmd_rank, .cmd_elem_log2,
        .cmd_source_base, .cmd_lmem_base, .cmd_shape, .cmd_extent, .cmd_origin,
        .cmd_strides, .cmd_cta_mask, .cmd_expected_bytes, .cmd_oob_fill, .cmd_swizzle,
        .cmd_im2col, .cmd_batch, .cmd_step, .cmd_dilation, .cmd_pad,
        .cmd_decompress, .cmd_codec, .cmd_input_bytes,
        .expect_valid, .expect_ready, .expect_tag, .expect_cta_mask, .expect_bytes,
        .gmem_req_valid, .gmem_req_ready, .gmem_req_addr, .gmem_req_size,
        .gmem_rsp_valid, .gmem_rsp_ready, .gmem_rsp_data, .gmem_rsp_error,
        .lmem_req_valid, .lmem_req_ready, .lmem_req_cta, .lmem_req_addr, .lmem_req_size, .lmem_req_data,
        .lmem_rsp_valid, .lmem_rsp_ready, .lmem_rsp_error,
        .de_reset, .de_req_valid, .de_req_ready, .de_req_codec, .de_req_input_bytes,
        .de_req_output_bytes, .de_in_valid, .de_in_ready, .de_in_data,
        .de_out_valid, .de_out_ready, .de_out_data, .de_out_last,
        .de_rsp_valid, .de_rsp_ready, .de_rsp_error,
        .done_valid, .done_ready, .done_tag, .done_cta_mask, .done_status, .done_codec_status, .done_bytes
    );

    VX_de_top #(
        .HISTORY_BYTES (DE_HISTORY_BYTES)
    ) u_codec (
        .clk, .reset (de_reset),
        .req_valid (de_req_valid), .req_ready (de_req_ready),
        .req_codec (de_req_codec), .req_input_bytes (de_req_input_bytes), .req_output_bytes (de_req_output_bytes),
        .in_valid (de_in_valid), .in_ready (de_in_ready), .in_data (de_in_data),
        .out_valid (de_out_valid), .out_ready (de_out_ready), .out_data (de_out_data), .out_last (de_out_last),
        .rsp_valid (de_rsp_valid), .rsp_ready (de_rsp_ready), .rsp_error (de_rsp_error)
    );
endmodule
