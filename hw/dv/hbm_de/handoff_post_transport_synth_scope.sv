// SPDX-License-Identifier: Apache-2.0
// Keep actual cold and queue AXI-Lite interfaces visible to generic synthesis.
module handoff_post_transport_synth_scope (
    input  wire clk,
    input  wire reset,

    input  wire [2:0] selected_lane,
    input  wire [2:0] req_valid,
    output wire [2:0] req_ready,
    input  wire [1:0][2:0] fixed_kind,
    input  wire req_half_hi,
    input  wire [31:0] req_scope_epoch,
    input  wire [63:0] req_scope_base, req_scope_first, req_scope_last,

    output wire [2:0] taken,
    output wire writer_taken,
    output wire [2:0] taken_kind,
    output wire taken_pair, taken_half_hi,
    output wire [31:0] taken_scope_epoch,
    output wire [63:0] taken_scope_last,

    input  wire [2:0] result_ready,
    output wire [2:0] result_valid,
    output wire writer_result_valid,
    output wire [2:0] result_kind,
    output wire result_pair, result_half_hi,
    output wire [31:0] result_scope_epoch,
    output wire [63:0] result_scope_last,
    output wire [1:0] result_bresp,

    output wire [2:0] debt_lane,
    output wire book_fire, release_fire,
    output wire writer_idle, writer_busy, writer_fault,
    output wire warm_route, handoff_fault,

    // Raw internal write-channel observation, independent of payment and
    // driven directly by the physical handoff interface.
    output wire warm_awvalid, warm_awready,
    output wire [15:0] warm_awaddr,
    output wire warm_wvalid, warm_wready,
    output wire [31:0] warm_wdata,
    output wire [3:0] warm_wstrb,
    output wire warm_bvalid, warm_bready,
    output wire [1:0] warm_bresp,
    input wire cold_awvalid,
    input wire [15:0] cold_awaddr,
    output wire cold_awready,
    input wire cold_wvalid,
    input wire [31:0] cold_wdata,
    input wire [3:0] cold_wstrb,
    output wire cold_wready,
    output wire cold_bvalid,
    input wire cold_bready,
    output wire [1:0] cold_bresp,
    input wire cold_arvalid,
    input wire [15:0] cold_araddr,
    output wire cold_arready,
    output wire cold_rvalid,
    input wire cold_rready,
    output wire [31:0] cold_rdata,
    output wire [1:0] cold_rresp,
    output wire queue_awvalid,
    output wire [15:0] queue_awaddr,
    input wire queue_awready,
    output wire queue_wvalid,
    output wire [31:0] queue_wdata,
    output wire [3:0] queue_wstrb,
    input wire queue_wready,
    input wire queue_bvalid,
    output wire queue_bready,
    input wire [1:0] queue_bresp,
    output wire queue_arvalid,
    output wire [15:0] queue_araddr,
    input wire queue_arready,
    input wire queue_rvalid,
    output wire queue_rready,
    input wire [31:0] queue_rdata,
    input wire [1:0] queue_rresp
);
    VX_cp_axil_s_if #(.ADDR_W(16), .DATA_W(32)) cold(), queue();
    assign cold.awvalid = cold_awvalid;
    assign cold.awaddr = cold_awaddr;
    assign cold_awready = cold.awready;
    assign cold.wvalid = cold_wvalid;
    assign cold.wdata = cold_wdata;
    assign cold.wstrb = cold_wstrb;
    assign cold_wready = cold.wready;
    assign cold_bvalid = cold.bvalid;
    assign cold.bready = cold_bready;
    assign cold_bresp = cold.bresp;
    assign cold.arvalid = cold_arvalid;
    assign cold.araddr = cold_araddr;
    assign cold_arready = cold.arready;
    assign cold_rvalid = cold.rvalid;
    assign cold.rready = cold_rready;
    assign cold_rdata = cold.rdata;
    assign cold_rresp = cold.rresp;
    assign queue_awvalid = queue.awvalid;
    assign queue_awaddr = queue.awaddr;
    assign queue.awready = queue_awready;
    assign queue_wvalid = queue.wvalid;
    assign queue_wdata = queue.wdata;
    assign queue_wstrb = queue.wstrb;
    assign queue.wready = queue_wready;
    assign queue.bvalid = queue_bvalid;
    assign queue_bready = queue.bready;
    assign queue.bresp = queue_bresp;
    assign queue_arvalid = queue.arvalid;
    assign queue_araddr = queue.araddr;
    assign queue.arready = queue_arready;
    assign queue.rvalid = queue_rvalid;
    assign queue_rready = queue.rready;
    assign queue.rdata = queue_rdata;
    assign queue.rresp = queue_rresp;
    VX_dxa_v2_b2_handoff_post_transport dut (
        .clk, .reset, .selected_lane, .req_valid, .req_ready, .fixed_kind, .req_half_hi,
        .req_scope_epoch, .req_scope_base, .req_scope_first, .req_scope_last, .taken, .writer_taken, .taken_kind,
        .taken_pair, .taken_half_hi, .taken_scope_epoch, .taken_scope_last, .result_ready, .result_valid, .writer_result_valid,
        .result_kind, .result_pair, .result_half_hi, .result_scope_epoch, .result_scope_last, .result_bresp, .debt_lane,
        .book_fire, .release_fire, .writer_idle, .writer_busy, .writer_fault, .warm_route, .handoff_fault,
        .warm_awvalid, .warm_awready, .warm_awaddr, .warm_wvalid, .warm_wready, .warm_wdata, .warm_wstrb,
        .warm_bvalid, .warm_bready, .warm_bresp, .cold, .queue
    );
endmodule
