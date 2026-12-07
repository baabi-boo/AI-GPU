// SPDX-License-Identifier: Apache-2.0

// Attach the tensor DMA to a native HBM read port and an acknowledged CTA row fabric.
module VX_dxa_v2_hbm #(
    parameter integer ADDR_WIDTH      = 48,
    parameter integer LMEM_ADDR_WIDTH = 18,
    parameter integer DIM_WIDTH       = 16,
    parameter integer NUM_CTA         = 8,
    parameter integer TAG_WIDTH       = 8,
    parameter integer DE_HISTORY_BYTES = 65536,
    parameter integer HBM_ADDR_WIDTH   = 25,
    parameter integer HBM_DATA_BITS    = 512,
    parameter integer HBM_TAG_WIDTH    = 8,
    parameter logic [HBM_TAG_WIDTH-1:0] HBM_READ_TAG = HBM_TAG_WIDTH'(8'hd0),
    parameter integer LMEM_ROW_BYTES   = 32,
    localparam integer LMEM_ROW_WIDTH   = LMEM_ADDR_WIDTH - $clog2(LMEM_ROW_BYTES),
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

    output logic                                hbm_req_valid,
    input  logic                                hbm_req_ready,
    output logic [HBM_ADDR_WIDTH-1:0]           hbm_req_addr,
    output logic [HBM_TAG_WIDTH-1:0]            hbm_req_tag,
    input  logic                                hbm_rsp_valid,
    output logic                                hbm_rsp_ready,
    input  logic                                hbm_rsp_write,
    input  logic [HBM_TAG_WIDTH-1:0]            hbm_rsp_tag,
    input  logic [HBM_DATA_BITS-1:0]            hbm_rsp_data,
    input  logic                                hbm_rsp_corrected,
    input  logic                                hbm_rsp_error,
    output logic                                hbm_corrected_pulse,

    output logic                                cta_req_valid,
    input  logic                                cta_req_ready,
    output logic [CTA_WIDTH-1:0]                cta_req_id,
    output logic [LMEM_ROW_WIDTH-1:0]           cta_req_row,
    output logic [LMEM_ROW_BYTES-1:0]           cta_req_strb,
    output logic [LMEM_ROW_BYTES*8-1:0]         cta_req_data,
    input  logic                                cta_commit_valid,
    output logic                                cta_commit_ready,
    input  logic [CTA_WIDTH-1:0]                cta_commit_id,
    input  logic                                cta_commit_error,

    output logic                                done_valid,
    input  logic                                done_ready,
    output logic [TAG_WIDTH-1:0]                done_tag,
    output logic [NUM_CTA-1:0]                  done_cta_mask,
    output logic [3:0]                          done_status,
    output logic [2:0]                          done_codec_status,
    output logic [NUM_CTA-1:0][COUNT_WIDTH-1:0] done_bytes
);

    logic gmem_req_valid, gmem_req_ready, gmem_rsp_valid, gmem_rsp_ready, gmem_rsp_error, gmem_rsp_corrected;
    logic [ADDR_WIDTH-1:0] gmem_req_addr;
    logic [1:0] gmem_req_size;
    logic [63:0] gmem_rsp_data;
    logic lmem_req_valid, lmem_req_ready, lmem_rsp_valid, lmem_rsp_ready, lmem_rsp_error;
    logic [CTA_WIDTH-1:0] lmem_req_cta;
    logic [LMEM_ADDR_WIDTH-1:0] lmem_req_addr;
    logic [1:0] lmem_req_size;
    logic [63:0] lmem_req_data;

    assign hbm_corrected_pulse = gmem_rsp_valid && gmem_rsp_ready && gmem_rsp_corrected;

    VX_dxa_v2_top #(
        .ADDR_WIDTH (ADDR_WIDTH),
        .LMEM_ADDR_WIDTH (LMEM_ADDR_WIDTH),
        .DIM_WIDTH (DIM_WIDTH),
        .NUM_CTA (NUM_CTA),
        .TAG_WIDTH (TAG_WIDTH),
        .DE_HISTORY_BYTES (DE_HISTORY_BYTES)
    ) u_dxa (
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
        .done_valid, .done_ready, .done_tag, .done_cta_mask, .done_status, .done_codec_status, .done_bytes
    );

    VX_dxa_v2_hbm_read #(
        .ADDR_WIDTH (ADDR_WIDTH),
        .HBM_ADDR_WIDTH (HBM_ADDR_WIDTH),
        .HBM_DATA_BITS (HBM_DATA_BITS),
        .HBM_TAG_WIDTH (HBM_TAG_WIDTH),
        .READ_TAG (HBM_READ_TAG)
    ) u_hbm_read (
        .clk, .reset,
        .dxa_req_valid (gmem_req_valid), .dxa_req_ready (gmem_req_ready),
        .dxa_req_addr (gmem_req_addr), .dxa_req_size (gmem_req_size),
        .dxa_rsp_valid (gmem_rsp_valid), .dxa_rsp_ready (gmem_rsp_ready),
        .dxa_rsp_data (gmem_rsp_data), .dxa_rsp_corrected (gmem_rsp_corrected), .dxa_rsp_error (gmem_rsp_error),
        .hbm_req_valid, .hbm_req_ready, .hbm_req_addr, .hbm_req_tag,
        .hbm_rsp_valid, .hbm_rsp_ready, .hbm_rsp_write, .hbm_rsp_tag,
        .hbm_rsp_data, .hbm_rsp_corrected, .hbm_rsp_error
    );

    VX_dxa_v2_lmem_store #(
        .LMEM_ADDR_WIDTH (LMEM_ADDR_WIDTH),
        .NUM_CTA (NUM_CTA),
        .ROW_BYTES (LMEM_ROW_BYTES)
    ) u_lmem_store (
        .clk, .reset,
        .dxa_req_valid (lmem_req_valid), .dxa_req_ready (lmem_req_ready),
        .dxa_req_cta (lmem_req_cta), .dxa_req_addr (lmem_req_addr),
        .dxa_req_size (lmem_req_size), .dxa_req_data (lmem_req_data),
        .dxa_rsp_valid (lmem_rsp_valid), .dxa_rsp_ready (lmem_rsp_ready), .dxa_rsp_error (lmem_rsp_error),
        .cta_req_valid, .cta_req_ready, .cta_req_id, .cta_req_row, .cta_req_strb, .cta_req_data,
        .cta_commit_valid, .cta_commit_ready, .cta_commit_id, .cta_commit_error
    );
endmodule
