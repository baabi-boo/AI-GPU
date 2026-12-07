// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

module tb_cp_b2_completion_observer
    import VX_cp_pkg::*;
(
    input wire clk,
    input wire reset,
    input wire [1:0] source_valid,
    output wire [1:0] source_ready,
    input wire [5:0] source_qid [2],
    input wire [7:0] source_gen [2],
    input wire [63:0] source_seqnum [2],
    input wire [63:0] source_base [2],

    output wire axi_awvalid,
    input wire axi_awready,
    output wire [63:0] axi_awaddr,
    output wire [VX_CP_AXI_TID_WIDTH_C-1:0] axi_awid,
    output wire [7:0] axi_awlen,
    output wire [2:0] axi_awsize,
    output wire [1:0] axi_awburst,
    output wire axi_wvalid,
    input wire axi_wready,
    output wire [511:0] axi_wdata,
    output wire [63:0] axi_wstrb,
    output wire axi_wlast,
    input wire axi_bvalid,
    output wire axi_bready,
    input wire [VX_CP_AXI_TID_WIDTH_C-1:0] axi_bid,
    input wire [1:0] axi_bresp,

    output wire [1:0] watermark_valid,
    output wire [1:0] watermark_update,
    output wire [1:0] watermark_ok,
    output wire [5:0] watermark_qid [2],
    output wire [7:0] watermark_gen [2],
    output wire [63:0] watermark_seqnum [2],
    output wire [1:0] watermark_first_bresp [2],
    output wire [1:0] watermark_second_bresp [2],
    output wire observer_fault
);
    localparam int ID_W = VX_CP_AXI_TID_WIDTH_C;
    localparam int FIFO_DEPTH = 4;
    wire retire_evt [2];
    wire retire_ready [2];
    VX_mem_axi_if #(.ADDR_W(64), .DATA_W(512), .ID_W(ID_W)) completion_m();

    for (genvar i = 0; i < 2; ++i) begin : g_retire
        assign retire_evt[i] = source_valid[i];
        assign source_ready[i] = retire_ready[i];
    end

    VX_cp_completion #(.NUM_QUEUES(2), .FIFO_DEPTH(FIFO_DEPTH), .ID_W(ID_W), .TID_PREFIX(ID_W'(21))) u_writer (
        .clk, .reset,
        .retire_evt, .retire_seqnum(source_seqnum), .cmpl_addr(source_base), .retire_ready,
        .axi_m(completion_m)
    );

    VX_cp_b2_completion_observer #(.SOURCES(2), .WRITER_FIFO_DEPTH(FIFO_DEPTH), .AXI_ID_W(ID_W)) u_observer (
        .clk, .reset, .retire_evt, .retire_ready, .retire_qid(source_qid), .retire_gen(source_gen),
        .retire_seqnum(source_seqnum), .cmpl_addr(source_base),
        .awvalid(completion_m.awvalid), .awready(completion_m.awready), .awaddr(completion_m.awaddr),
        .awid(completion_m.awid), .awlen(completion_m.awlen), .awsize(completion_m.awsize),
        .awburst(completion_m.awburst),
        .wvalid(completion_m.wvalid), .wready(completion_m.wready),
        .wdata(completion_m.wdata), .wstrb(completion_m.wstrb), .wlast(completion_m.wlast),
        .bvalid(completion_m.bvalid), .bready(completion_m.bready),
        .bid(completion_m.bid), .bresp(completion_m.bresp),
        .watermark_valid, .watermark_update, .watermark_ok,
        .watermark_qid, .watermark_gen, .watermark_seqnum,
        .watermark_first_bresp, .watermark_second_bresp, .observer_fault
    );

    assign axi_awvalid = completion_m.awvalid;
    assign completion_m.awready = axi_awready;
    assign axi_awaddr = completion_m.awaddr;
    assign axi_awid = completion_m.awid;
    assign axi_awlen = completion_m.awlen;
    assign axi_awsize = completion_m.awsize;
    assign axi_awburst = completion_m.awburst;
    assign axi_wvalid = completion_m.wvalid;
    assign completion_m.wready = axi_wready;
    assign axi_wdata = completion_m.wdata;
    assign axi_wstrb = completion_m.wstrb;
    assign axi_wlast = completion_m.wlast;
    assign completion_m.bvalid = axi_bvalid;
    assign axi_bready = completion_m.bready;
    assign completion_m.bid = axi_bid;
    assign completion_m.bresp = axi_bresp;

    assign completion_m.arready = 1'b0;
    assign completion_m.rvalid = 1'b0;
    assign completion_m.rdata = '0;
    assign completion_m.rid = '0;
    assign completion_m.rlast = 1'b0;
    assign completion_m.rresp = '0;
    `UNUSED_VAR (completion_m.araddr)
    `UNUSED_VAR (completion_m.arid)
    `UNUSED_VAR (completion_m.arlen)
    `UNUSED_VAR (completion_m.arsize)
    `UNUSED_VAR (completion_m.arburst)
    `UNUSED_VAR (completion_m.rready)
`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset) !completion_m.arvalid);
`else
    `UNUSED_VAR (completion_m.arvalid)
`endif
endmodule
