// SPDX-License-Identifier: Apache-2.0

module tb_dxa_v2_hbm_top #(
    parameter integer ADDR_WIDTH      = 32,
    parameter integer LMEM_ADDR_WIDTH = 12,
    parameter integer DIM_WIDTH       = 16,
    parameter integer NUM_CTA         = 5,
    parameter integer TAG_WIDTH       = 8,
    parameter integer DE_HISTORY_BYTES = 512,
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

    output logic [1:0]                          phy_cmd_valid,
    input  logic [1:0]                          phy_cmd_ready,
    output logic [2:0]                          phy_cmd_op [2],
    output logic [2:0]                          phy_cmd_bank [2],
    output logic [14:0]                         phy_cmd_row [2],
    output logic [5:0]                          phy_cmd_col [2],
    output logic [5:0]                          phy_cmd_token [2],
    input  logic [1:0]                          phy_cpl_valid,
    output logic [1:0]                          phy_cpl_ready,
    input  logic [5:0]                          phy_cpl_token [2],
    input  logic [575:0]                        phy_cpl_rcode [2],
    input  logic [1:0]                          phy_cpl_error,
    output logic [1:0]                          refresh_overdue,
    output logic [1:0]                          phy_protocol_fault,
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

    logic hbm_req_valid, hbm_req_ready, hbm_rsp_valid, hbm_rsp_ready;
    logic hbm_rsp_write, hbm_rsp_corrected, hbm_rsp_error;
    logic [HBM_ADDR_WIDTH-1:0] hbm_req_addr;
    logic [HBM_TAG_WIDTH-1:0] hbm_req_tag, hbm_rsp_tag;
    logic [HBM_DATA_BITS-1:0] hbm_rsp_data;
    // Only used by the no-write-data assertions in assertion-enabled builds.
    logic [575:0] unused_phy_write_code [2];

    VX_dxa_v2_hbm #(
        .ADDR_WIDTH (ADDR_WIDTH),
        .LMEM_ADDR_WIDTH (LMEM_ADDR_WIDTH),
        .DIM_WIDTH (DIM_WIDTH),
        .NUM_CTA (NUM_CTA),
        .TAG_WIDTH (TAG_WIDTH),
        .DE_HISTORY_BYTES (DE_HISTORY_BYTES),
        .HBM_ADDR_WIDTH (HBM_ADDR_WIDTH),
        .HBM_DATA_BITS (HBM_DATA_BITS),
        .HBM_TAG_WIDTH (HBM_TAG_WIDTH),
        .HBM_READ_TAG (HBM_READ_TAG),
        .LMEM_ROW_BYTES (LMEM_ROW_BYTES)
    ) u_uut (
        .clk, .reset,
        .cmd_valid, .cmd_ready, .cmd_tag, .cmd_rank, .cmd_elem_log2,
        .cmd_source_base, .cmd_lmem_base, .cmd_shape, .cmd_extent, .cmd_origin,
        .cmd_strides, .cmd_cta_mask, .cmd_expected_bytes, .cmd_oob_fill, .cmd_swizzle,
        .cmd_im2col, .cmd_batch, .cmd_step, .cmd_dilation, .cmd_pad,
        .cmd_decompress, .cmd_codec, .cmd_input_bytes,
        .expect_valid, .expect_ready, .expect_tag, .expect_cta_mask, .expect_bytes,
        .hbm_req_valid, .hbm_req_ready, .hbm_req_addr, .hbm_req_tag,
        .hbm_rsp_valid, .hbm_rsp_ready, .hbm_rsp_write, .hbm_rsp_tag,
        .hbm_rsp_data, .hbm_rsp_corrected, .hbm_rsp_error, .hbm_corrected_pulse,
        .cta_req_valid, .cta_req_ready, .cta_req_id, .cta_req_row, .cta_req_strb, .cta_req_data,
        .cta_commit_valid, .cta_commit_ready, .cta_commit_id, .cta_commit_error,
        .done_valid, .done_ready, .done_tag, .done_cta_mask, .done_status, .done_codec_status, .done_bytes
    );

    VX_hbm3e_controller #(
        .DATA_BITS (HBM_DATA_BITS),
        .TAG_BITS (HBM_TAG_WIDTH)
    ) u_hbm (
        .clk, .reset,
        .req_valid (hbm_req_valid), .req_ready (hbm_req_ready), .req_write (1'b0),
        .req_addr (hbm_req_addr), .req_tag (hbm_req_tag), .req_wdata ('0),
        .rsp_valid (hbm_rsp_valid), .rsp_ready (hbm_rsp_ready), .rsp_write (hbm_rsp_write),
        .rsp_tag (hbm_rsp_tag), .rsp_rdata (hbm_rsp_data), .rsp_corrected (hbm_rsp_corrected),
        .rsp_error (hbm_rsp_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row,
        .phy_cmd_col, .phy_cmd_token, .phy_cmd_wcode (unused_phy_write_code),
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error,
        .refresh_overdue, .phy_protocol_fault
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        (phy_cmd_valid[0] && phy_cmd_op[0] == 3'd2) |-> unused_phy_write_code[0] == '0);
    assert property (@(posedge clk) disable iff (reset)
        (phy_cmd_valid[1] && phy_cmd_op[1] == 3'd2) |-> unused_phy_write_code[1] == '0);
`endif
endmodule
