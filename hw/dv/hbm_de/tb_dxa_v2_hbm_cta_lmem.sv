// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Verification-only path. The only HBM substitute is the token-return PHY.
module tb_dxa_v2_hbm_cta_lmem
    import VX_gpu_pkg::*;
(
    input wire clk,
    input wire reset,
    input wire cmd_valid,
    output wire cmd_ready,
    input wire snappy,
    output wire expect_valid,
    input wire expect_ready,
    output wire [7:0] expect_tag,
    output wire [2:0] expect_cta_mask,
    output wire [13:0] expect_bytes,
    output wire done_valid,
    input wire done_ready,
    output wire [7:0] done_tag,
    output wire [2:0] done_cta_mask,
    output wire [3:0] done_status,
    output wire [2:0] done_codec_status,
    output wire [13:0] done_bytes [3],

    output wire src_valid,
    output wire src_ready,
    output wire [31:0] src_addr,
    output wire [1:0] src_size,
    output wire guard_req_valid,
    output wire guard_req_ready,
    output wire [24:0] guard_req_beat,
    output wire [7:0] guard_req_tag,
    output wire guard_rsp_valid,
    output wire guard_rsp_ready,
    output wire [7:0] guard_rsp_tag,
    output wire guard_rsp_write,
    output wire guard_rsp_error,
    output wire hbm_corrected_pulse,

    output wire [1:0] phy_cmd_valid,
    input wire [1:0] phy_cmd_ready,
    output wire [2:0] phy_cmd_op [2],
    output wire [2:0] phy_cmd_bank [2],
    output wire [14:0] phy_cmd_row [2],
    output wire [5:0] phy_cmd_col [2],
    output wire [5:0] phy_cmd_token [2],
    input wire [1:0] phy_cpl_valid,
    output wire [1:0] phy_cpl_ready,
    input wire [5:0] phy_cpl_token [2],
    input wire [575:0] phy_cpl_rcode [2],
    output wire [1:0] refresh_overdue,
    output wire [1:0] phy_protocol_fault,
    output wire guard_protocol_fault,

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

    output wire [2:0] bank_valid,
    output wire [2:0] bank_ready,
    output wire [2:0] bank_fire,
    output wire [6:0] bank_row [3],
    output wire [31:0] bank_strb [3],
    output wire [255:0] bank_data [3],
    output wire [3:0] bank_write_mask [3],

    // The stock LSU ports seed and read the same SRAM, independently of DMA.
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
    wire [2:0][13:0] e_done_bytes;
    wire dxa_commit_ready;
    wire [511:0] guard_data [3];
    wire [1:0] guard_op [3];
    wire [7:0] guard_tag [3];
    wire [2:0] hbm_read_ready, hbm_response_valid, hbm_response_corrected, hbm_response_error;
    wire [575:0] unused_phy_wcode [2];

    VX_dxa_v2_hbm #(
        .ADDR_WIDTH(32), .LMEM_ADDR_WIDTH(13), .DIM_WIDTH(8), .NUM_CTA(3),
        .TAG_WIDTH(8), .DE_HISTORY_BYTES(512)
    ) u_dxa (
        .clk, .reset,
        .cmd_valid, .cmd_ready, .cmd_tag(snappy ? 8'h6e : 8'ha7),
        .cmd_rank(3'd1), .cmd_elem_log2(snappy ? 2'd1 : 2'd2),
        .cmd_source_base(snappy ? 32'h2be : 32'h23d),
        .cmd_lmem_base(snappy ? 13'h11c : 13'h03c),
        .cmd_shape(snappy ? 40'd4 : 40'd5), .cmd_extent(snappy ? 40'd4 : 40'd5),
        .cmd_origin('0), .cmd_strides(snappy ? 160'd2 : 160'd4),
        .cmd_cta_mask(3'b101), .cmd_expected_bytes(snappy ? 14'd8 : 14'd20),
        .cmd_oob_fill('0), .cmd_swizzle('0), .cmd_im2col(1'b0),
        .cmd_batch('0), .cmd_step('0), .cmd_dilation('0), .cmd_pad('0),
        .cmd_decompress(snappy), .cmd_codec(snappy ? 2'd1 : 2'd0),
        .cmd_input_bytes(snappy ? 32'd7 : 32'd0),
        .expect_valid, .expect_ready, .expect_tag, .expect_cta_mask, .expect_bytes,
        .hbm_req_valid(guard_req_valid), .hbm_req_ready(guard_req_ready),
        .hbm_req_addr(guard_req_beat), .hbm_req_tag(guard_req_tag),
        .hbm_rsp_valid(guard_rsp_valid), .hbm_rsp_ready(guard_rsp_ready),
        .hbm_rsp_write(guard_rsp_write), .hbm_rsp_tag(guard_rsp_tag), .hbm_rsp_data(guard_data[0]),
        .hbm_rsp_corrected(hbm_response_corrected[0]), .hbm_rsp_error(guard_rsp_error), .hbm_corrected_pulse,
        .cta_req_valid(ingress_valid), .cta_req_ready(ingress_ready),
        .cta_req_id(ingress_id), .cta_req_row(ingress_row), .cta_req_strb(ingress_strb),
        .cta_req_data(ingress_data), .cta_commit_valid(commit_valid && commit_allow),
        .cta_commit_ready(dxa_commit_ready), .cta_commit_id(commit_id), .cta_commit_error(commit_error),
        .done_valid, .done_ready, .done_tag, .done_cta_mask, .done_status, .done_codec_status,
        .done_bytes(e_done_bytes)
    );

    // Test-only views of byte-level DXA reads, before native beat stitching.
    assign src_valid = u_dxa.gmem_req_valid;
    assign src_ready = u_dxa.gmem_req_ready;
    assign src_addr = u_dxa.gmem_req_addr;
    assign src_size = u_dxa.gmem_req_size;

    // Default guard geometry. Port 0 gets the existing physical beat number
    // unchanged and READ=0. All other clients are entirely idle.
    VX_hbm3e_guarded_top u_guard (
        .clk, .reset,
        .req_valid({2'b00, guard_req_valid}), .req_ready(hbm_read_ready),
        .req_op('{default:2'b00}), .req_beat('{guard_req_beat, 25'd0, 25'd0}),
        .req_tag('{guard_req_tag, 8'd0, 8'd0}), .req_data('{default:512'd0}),
        .req_strobe('{default:64'd0}),
        .rsp_valid(hbm_response_valid), .rsp_ready({2'b00, guard_rsp_ready}),
        .rsp_op(guard_op), .rsp_tag(guard_tag), .rsp_data(guard_data),
        .rsp_corrected(hbm_response_corrected), .rsp_error(hbm_response_error),
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode(unused_phy_wcode),
        .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token, .phy_cpl_rcode, .phy_cpl_error(2'b00),
        .refresh_overdue, .phy_protocol_fault, .guard_protocol_fault
    );
    assign guard_req_ready = hbm_read_ready[0];
    assign guard_rsp_valid = hbm_response_valid[0];
    assign guard_rsp_tag = guard_tag[0];
    assign guard_rsp_write = guard_op[0] != 2'b00;
    assign guard_rsp_error = hbm_response_error[0];
    `UNUSED_VAR (hbm_read_ready[2:1])
    `UNUSED_VAR (hbm_response_corrected[2:1])
    `UNUSED_VAR (hbm_response_error[2:1])
    `UNUSED_VAR (unused_phy_wcode[0])
    `UNUSED_VAR (unused_phy_wcode[1])
    for (genvar port_id = 1; port_id < 3; ++port_id) begin : g_unbound
        `UNUSED_VAR (guard_data[port_id])
        `UNUSED_VAR (guard_op[port_id])
        `UNUSED_VAR (guard_tag[port_id])
    end

    // Hold both sides of the sole commit handshake. No model drives its
    // valid, identity or error, and there is no mux/queue on the DMA port.
    assign commit_ready = commit_allow && dxa_commit_ready;
    VX_mem_bus_if #(.DATA_SIZE(32), .TAG_WIDTH(DMA_TAG_W), .ADDR_WIDTH(7)) dma_ports[3]();
    VX_dxa_v2_cta_lmem_bridge #(
        .NUM_CTA(3), .LMEM_ADDR_WIDTH(13), .ROW_BYTES(32), .ENDPOINT_ROWS(128)
    ) u_bridge (
        .clk, .reset, .cta_req_valid(ingress_valid), .cta_req_ready(ingress_ready),
        .cta_req_id(ingress_id), .cta_req_row(ingress_row), .cta_req_strb(ingress_strb),
        .cta_req_data(ingress_data), .cta_commit_valid(commit_valid), .cta_commit_ready(commit_ready),
        .cta_commit_id(commit_id), .cta_commit_error(commit_error), .dma_bus_if(dma_ports)
    );

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) hbm_response_valid[2:1] == '0);
    assert property (@(posedge clk) disable iff (reset)
        !commit_allow && commit_valid |-> !commit_ready && !done_valid);
`else
    `UNUSED_VAR (hbm_response_valid[2:1])
`endif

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
