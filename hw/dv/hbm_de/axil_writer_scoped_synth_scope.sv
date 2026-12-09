// SPDX-License-Identifier: Apache-2.0
// Flat synthesis boundary for the exact optional AXI writer.
module axil_writer_scoped_synth_scope (
    input wire clk, reset,
    input wire req_valid,
    output wire req_ready,
    input wire [2:0] req_kind,
    input wire req_pair,req_half_hi,
    input wire [31:0] req_scope_epoch,
    input wire [63:0] req_scope_base,req_scope_first,req_scope_last,
    output wire taken_pair,taken_half_hi,result_pair,result_half_hi,
    output wire [31:0] taken_scope_epoch,result_scope_epoch,
    output wire [63:0] taken_scope_last,result_scope_last,
    output wire taken,
    output wire [2:0] taken_kind,
    output wire result_valid,
    input wire result_ready,
    output wire [2:0] result_kind,
    output wire [1:0] result_bresp,
    output wire idle, protocol_fault,
    output wire awvalid,
    input wire awready,
    output wire [15:0] awaddr,
    output wire wvalid,
    input wire wready,
    output wire [31:0] wdata,
    output wire [3:0] wstrb,
    input wire bvalid,
    output wire bready,
    input wire [1:0] bresp,
    output wire arvalid,
    output wire [15:0] araddr,
    output wire rready,
    input wire rvalid
);
    VX_cp_axil_s_if #(.ADDR_W(16),.DATA_W(32)) bus();
    assign bus.awready = awready;
    assign bus.wready = wready;
    assign bus.bvalid = bvalid;
    assign bus.bresp = bresp;
    assign bus.arready = 1'b0;
    assign bus.rvalid = rvalid;
    assign bus.rresp = '0;
    assign bus.rdata = '0;
    assign awvalid = bus.awvalid;
    assign awaddr = bus.awaddr;
    assign wvalid = bus.wvalid;
    assign wdata = bus.wdata;
    assign wstrb = bus.wstrb;
    assign bready = bus.bready;
    assign arvalid = bus.arvalid;
    assign araddr = bus.araddr;
    assign rready = bus.rready;
    VX_dxa_v2_b2_scoped_transport_axil_writer #(.ENABLE_WARM_FIXED_KINDS(1'b1)) u (
        .clk,.reset,.req_valid,.req_ready,.req_kind,.req_pair,.req_half_hi,
        .req_scope_epoch,.req_scope_base,.req_scope_first,.req_scope_last,
        .taken,.taken_kind,.taken_pair,.taken_half_hi,.taken_scope_epoch,.taken_scope_last,
        .result_valid,.result_ready,.result_kind,.result_pair,.result_half_hi,.result_scope_epoch,
        .result_scope_last,.result_bresp,.idle,.protocol_fault,.axil(bus)
    );
endmodule
