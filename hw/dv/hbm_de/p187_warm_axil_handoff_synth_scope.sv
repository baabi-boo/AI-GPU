// SPDX-License-Identifier: Apache-2.0
// All live interface paths remain visible at a flat synthesis cut.
module p187_warm_axil_handoff_synth_scope (
    input wire clk,
    input wire reset,
    output wire warm_route,
    output wire protocol_fault,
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
    input wire warm_awvalid,
    input wire [15:0] warm_awaddr,
    output wire warm_awready,
    input wire warm_wvalid,
    input wire [31:0] warm_wdata,
    input wire [3:0] warm_wstrb,
    output wire warm_wready,
    output wire warm_bvalid,
    input wire warm_bready,
    output wire [1:0] warm_bresp,
    input wire warm_arvalid,
    output wire warm_arready,
    output wire warm_rvalid,
    input wire warm_rready,
    output wire [31:0] warm_rdata,
    output wire [1:0] warm_rresp,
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
    VX_cp_axil_s_if cold(), warm(), queue();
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
    assign warm.awvalid = warm_awvalid;
    assign warm.awaddr = warm_awaddr;
    assign warm_awready = warm.awready;
    assign warm.wvalid = warm_wvalid;
    assign warm.wdata = warm_wdata;
    assign warm.wstrb = warm_wstrb;
    assign warm_wready = warm.wready;
    assign warm_bvalid = warm.bvalid;
    assign warm.bready = warm_bready;
    assign warm_bresp = warm.bresp;
    assign warm.arvalid = warm_arvalid;
    assign warm.araddr = '0;
    assign warm_arready = warm.arready;
    assign warm_rvalid = warm.rvalid;
    assign warm.rready = warm_rready;
    assign warm_rdata = warm.rdata;
    assign warm_rresp = warm.rresp;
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
    VX_dxa_v2_b2_warm_axil_handoff dut (
        .clk,.reset,.warm_route,.protocol_fault,.cold,.warm,.queue
    );
endmodule
