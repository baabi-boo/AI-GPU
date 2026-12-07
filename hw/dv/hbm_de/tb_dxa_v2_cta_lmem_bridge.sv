// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

module tb_dxa_v2_cta_lmem_bridge
    import VX_gpu_pkg::*;
(
    input wire clk,
    input wire reset,
    input wire cmd_valid,
    output wire cmd_ready,
    output wire expect_valid,
    input wire expect_ready,
    output wire [7:0] expect_tag,
    output wire [2:0] expect_cta_mask,
    output wire [13:0] expect_bytes,
    output wire gmem_req_valid,
    input wire gmem_req_ready,
    output wire [31:0] gmem_req_addr,
    output wire [1:0] gmem_req_size,
    input wire gmem_rsp_valid,
    output wire gmem_rsp_ready,
    input wire [63:0] gmem_rsp_data,
    output wire done_valid,
    input wire done_ready,
    output wire [7:0] done_tag,
    output wire [2:0] done_cta_mask,
    output wire [3:0] done_status,
    output wire [2:0] done_codec_status,
    output wire [13:0] done_bytes [3],

    // Fixture-only source of raw CTA requests when the normal engine is idle.
    input wire raw_mode,
    input wire raw_valid,
    input wire [1:0] raw_id,
    input wire [7:0] raw_row,
    input wire [31:0] raw_strb,
    input wire [255:0] raw_data,
    input wire commit_allow,
    output wire ingress_valid,
    output wire ingress_ready,
    output wire [1:0] ingress_id,
    output wire [7:0] ingress_row,
    output wire [31:0] ingress_strb,
    output wire [255:0] ingress_data,
    output wire commit_valid,
    output wire commit_ready,
    output wire [1:0] commit_id,
    output wire commit_error,

    // Observations of the real direct DMA port and its per-bank write strobes.
    output wire [2:0] bank_valid,
    output wire [2:0] bank_ready,
    output wire [2:0] bank_fire,
    output wire [6:0] bank_row [3],
    output wire [31:0] bank_strb [3],
    output wire [255:0] bank_data [3],
    output wire [3:0] bank_write_mask [3],

    // Independent stock LSU data path, used to seed and read actual SRAM.
    input wire [2:0] lsu_valid,
    output wire [2:0] lsu_ready,
    input wire lsu_write,
    input wire [6:0] lsu_row,
    input wire [7:0] lsu_tag,
    input wire [255:0] lsu_wdata,
    output wire [2:0] lsu_rsp_valid,
    input wire [2:0] lsu_rsp_ready,
    output wire [7:0] lsu_rsp_tag [3],
    output wire [3:0] lsu_rsp_mask [3],
    output wire [255:0] lsu_rsp_data [3]
);
    localparam int DMA_TAG_W = UUID_WIDTH + 1;
    wire e_req, e_ready, e_rsp, e_rsp_ready, e_error;
    wire [1:0] e_cta, e_size;
    wire [12:0] e_addr;
    wire [63:0] e_data;
    wire [2:0][13:0] e_done_bytes;
    wire fmt_valid, fmt_ready, fmt_commit_valid, fmt_commit_ready;
    wire [1:0] fmt_id;
    wire [7:0] fmt_row;
    wire [31:0] fmt_strb;
    wire [255:0] fmt_data;
    wire unused_de_reset, unused_de_req, unused_de_in_valid, unused_de_out_ready, unused_de_rsp_ready;
    wire [1:0] unused_de_req_codec;
    wire [31:0] unused_de_req_input, unused_de_req_output;
    wire [7:0] unused_de_in_data;

    VX_dxa_v2_engine #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(13), .DIM_WIDTH(8), .NUM_CTA(3), .TAG_WIDTH(8)
    ) u_engine (
        .clk, .reset, .cmd_valid, .cmd_ready,
        .cmd_tag(8'ha7), .cmd_rank(3'd1), .cmd_elem_log2(2'd2),
        .cmd_source_base(32'h100003c1), .cmd_lmem_base(13'd60),
        .cmd_shape(40'd5), .cmd_extent(40'd5), .cmd_origin('0), .cmd_strides(160'd4),
        .cmd_cta_mask(3'b101), .cmd_expected_bytes(14'd20), .cmd_oob_fill('0), .cmd_swizzle('0),
        .cmd_im2col(1'b0), .cmd_batch('0), .cmd_step('0), .cmd_dilation('0), .cmd_pad('0),
        .cmd_decompress(1'b0), .cmd_codec('0), .cmd_input_bytes('0),
        .expect_valid, .expect_ready, .expect_tag, .expect_cta_mask, .expect_bytes,
        .gmem_req_valid, .gmem_req_ready, .gmem_req_addr, .gmem_req_size,
        .gmem_rsp_valid, .gmem_rsp_ready, .gmem_rsp_data, .gmem_rsp_error(1'b0),
        .lmem_req_valid(e_req), .lmem_req_ready(e_ready), .lmem_req_cta(e_cta), .lmem_req_addr(e_addr),
        .lmem_req_size(e_size), .lmem_req_data(e_data),
        .lmem_rsp_valid(e_rsp), .lmem_rsp_ready(e_rsp_ready), .lmem_rsp_error(e_error),
        .de_reset(unused_de_reset), .de_req_valid(unused_de_req), .de_req_ready(1'b0),
        .de_req_codec(unused_de_req_codec),
        .de_req_input_bytes(unused_de_req_input), .de_req_output_bytes(unused_de_req_output),
        .de_in_valid(unused_de_in_valid), .de_in_ready(1'b0), .de_in_data(unused_de_in_data),
        .de_out_valid(1'b0), .de_out_ready(unused_de_out_ready), .de_out_data('0), .de_out_last(1'b0),
        .de_rsp_valid(1'b0), .de_rsp_ready(unused_de_rsp_ready), .de_rsp_error('0),
        .done_valid, .done_ready, .done_tag, .done_cta_mask, .done_status, .done_codec_status,
        .done_bytes(e_done_bytes)
    );
    `UNUSED_VAR (unused_de_reset)
    `UNUSED_VAR (unused_de_req)
    `UNUSED_VAR (unused_de_req_codec)
    `UNUSED_VAR (unused_de_req_input)
    `UNUSED_VAR (unused_de_req_output)
    `UNUSED_VAR (unused_de_in_valid)
    `UNUSED_VAR (unused_de_in_data)
    `UNUSED_VAR (unused_de_out_ready)
    `UNUSED_VAR (unused_de_rsp_ready)

    VX_dxa_v2_lmem_store #(.LMEM_ADDR_WIDTH(13), .NUM_CTA(3), .ROW_BYTES(32)) u_formatter (
        .clk, .reset, .dxa_req_valid(e_req), .dxa_req_ready(e_ready), .dxa_req_cta(e_cta),
        .dxa_req_addr(e_addr), .dxa_req_size(e_size), .dxa_req_data(e_data),
        .dxa_rsp_valid(e_rsp), .dxa_rsp_ready(e_rsp_ready), .dxa_rsp_error(e_error),
        .cta_req_valid(fmt_valid), .cta_req_ready(fmt_ready), .cta_req_id(fmt_id),
        .cta_req_row(fmt_row), .cta_req_strb(fmt_strb), .cta_req_data(fmt_data),
        .cta_commit_valid(fmt_commit_valid), .cta_commit_ready(fmt_commit_ready),
        .cta_commit_id(commit_id), .cta_commit_error(commit_error)
    );

    assign ingress_valid = raw_mode ? raw_valid : fmt_valid;
    assign ingress_id = raw_mode ? raw_id : fmt_id;
    assign ingress_row = raw_mode ? raw_row : fmt_row;
    assign ingress_strb = raw_mode ? raw_strb : fmt_strb;
    assign ingress_data = raw_mode ? raw_data : fmt_data;
    assign fmt_ready = !raw_mode && ingress_ready;
    assign fmt_commit_valid = !raw_mode && commit_allow && commit_valid;
    assign commit_ready = commit_allow && (raw_mode || fmt_commit_ready);

    VX_mem_bus_if #(.DATA_SIZE(32), .TAG_WIDTH(DMA_TAG_W), .ADDR_WIDTH(7)) dma_ports[3]();
    VX_dxa_v2_cta_lmem_bridge #(
        .NUM_CTA(3), .LMEM_ADDR_WIDTH(13), .ROW_BYTES(32), .ENDPOINT_ROWS(128)
    ) u_bridge (
        .clk, .reset, .cta_req_valid(ingress_valid), .cta_req_ready(ingress_ready),
        .cta_req_id(ingress_id), .cta_req_row(ingress_row), .cta_req_strb(ingress_strb),
        .cta_req_data(ingress_data), .cta_commit_valid(commit_valid), .cta_commit_ready(commit_ready),
        .cta_commit_id(commit_id), .cta_commit_error(commit_error), .dma_bus_if(dma_ports)
    );

    for (genvar i = 0; i < 3; ++i) begin : g_cta
        VX_lsu_mem_if #(.NUM_LANES(4), .DATA_SIZE(8), .TAG_WIDTH(8), .ADDR_WIDTH(9)) lsu_port[1]();
        VX_lmem_unit #(
            .SIZE(4096), .NUM_BLOCKS(1), .NUM_LANES(4), .NUM_BANKS(4), .WORD_SIZE(8),
            .ADDR_WIDTH(9), .TAG_WIDTH(8), .DMA_ENABLE(1), .DMA_TAG_WIDTH(DMA_TAG_W), .AMO_ENABLE(0)
        ) u_lmem (
            .clk, .reset,
`ifdef PERF_ENABLE
            `UNUSED_PIN (lmem_perf),
`endif
            .lsu_mem_if(lsu_port), .dma_bus_if(dma_ports[i])
        );
        assign done_bytes[i] = e_done_bytes[i];
        assign bank_valid[i] = dma_ports[i].req_valid;
        assign bank_ready[i] = dma_ports[i].req_ready;
        assign bank_fire[i] = u_lmem.dma_fire;
        assign bank_row[i] = dma_ports[i].req_data.addr;
        assign bank_strb[i] = dma_ports[i].req_data.byteen;
        assign bank_data[i] = dma_ports[i].req_data.data;

        assign lsu_port[0].req_valid = lsu_valid[i];
        assign lsu_port[0].req_data.rw = lsu_write;
        assign lsu_port[0].req_data.mask = '1;
        assign lsu_port[0].req_data.user = '0;
        assign lsu_port[0].req_data.tag = lsu_tag;
        assign lsu_port[0].req_data.byteen = '1;
        assign lsu_port[0].req_data.data = lsu_wdata;
        assign lsu_ready[i] = lsu_port[0].req_ready;
        assign lsu_rsp_valid[i] = lsu_port[0].rsp_valid;
        assign lsu_rsp_tag[i] = lsu_port[0].rsp_data.tag;
        assign lsu_rsp_mask[i] = lsu_port[0].rsp_data.mask;
        assign lsu_rsp_data[i] = lsu_port[0].rsp_data.data;
        assign lsu_port[0].rsp_ready = lsu_rsp_ready[i];
        for (genvar bank = 0; bank < 4; ++bank) begin : g_bank
            assign lsu_port[0].req_data.addr[bank] = {lsu_row, 2'(bank)};
            assign bank_write_mask[i][bank] = u_lmem.g_data_store[bank].dma_wr_b;
        end
    end
endmodule
