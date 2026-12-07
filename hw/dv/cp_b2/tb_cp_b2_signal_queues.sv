// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

module tb_cp_b2_signal_queues
    import VX_cp_pkg::*;
(
    input wire          clk,
    input wire          reset,
    input wire          ctl_awvalid,
    output wire         ctl_awready,
    input wire [15:0]   ctl_awaddr,
    input wire          ctl_wvalid,
    output wire         ctl_wready,
    input wire [31:0]   ctl_wdata,
    output wire         ctl_bvalid,
    input wire          ctl_bready,
    output wire [1:0]   ctl_bresp,
    input wire          ctl_arvalid,
    output wire         ctl_arready,
    input wire [15:0]   ctl_araddr,
    output wire         ctl_rvalid,
    input wire          ctl_rready,
    output wire [31:0]  ctl_rdata,
    output wire [1:0]   ctl_rresp,

    output wire [1:0]   ring_arvalid,
    input wire [1:0]    ring_arready,
    output wire [63:0]  ring_araddr [2],
    output wire [2:0]   ring_arsize [2],
    output wire [7:0]   ring_arlen [2],
    output wire [1:0]   ring_arburst [2],
    input wire [1:0]    ring_rvalid,
    output wire [1:0]   ring_rready,
    input wire [511:0]  ring_rdata [2],

    output wire [1:0]   data_awvalid,
    input wire [1:0]    data_awready,
    output wire [63:0]  data_awaddr [2],
    output wire [2:0]   data_awsize [2],
    output wire [7:0]   data_awlen [2],
    output wire [1:0]   data_awburst [2],
    output wire [1:0]   data_wvalid,
    input wire [1:0]    data_wready,
    output wire [511:0] data_wdata [2],
    output wire [63:0]  data_wstrb [2],
    output wire [1:0]   data_wlast,
    input wire [1:0]    data_bvalid,
    output wire [1:0]   data_bready
);
    VX_cp_axil_s_if ctl();
    VX_mem_axi_if #(.ADDR_W(64), .DATA_W(512), .ID_W(VX_CP_AXI_TID_WIDTH_C)) ring [2]();
    VX_mem_axi_if #(.ADDR_W(64), .DATA_W(512), .ID_W(VX_CP_AXI_TID_WIDTH_C)) data [2]();

    VX_cp_b2_signal_queues u_dut (
        .clk, .reset, .control_s(ctl), .ring_m(ring), .event_m(data[0]), .completion_m(data[1])
    );

    assign ctl.awvalid = ctl_awvalid;
    assign ctl.awaddr = ctl_awaddr;
    assign ctl_awready = ctl.awready;
    assign ctl.wvalid = ctl_wvalid;
    assign ctl.wdata = ctl_wdata;
    assign ctl.wstrb = '1;
    assign ctl_wready = ctl.wready;
    assign ctl_bvalid = ctl.bvalid;
    assign ctl_bresp = ctl.bresp;
    assign ctl.bready = ctl_bready;
    assign ctl.arvalid = ctl_arvalid;
    assign ctl.araddr = ctl_araddr;
    assign ctl_arready = ctl.arready;
    assign ctl_rvalid = ctl.rvalid;
    assign ctl_rdata = ctl.rdata;
    assign ctl_rresp = ctl.rresp;
    assign ctl.rready = ctl_rready;

    for (genvar q = 0; q < 2; ++q) begin : g_ring
        assign ring_arvalid[q] = ring[q].arvalid;
        assign ring_araddr[q] = ring[q].araddr;
        assign ring_arsize[q] = ring[q].arsize;
        assign ring_arlen[q] = ring[q].arlen;
        assign ring_arburst[q] = ring[q].arburst;
        assign ring[q].arready = ring_arready[q];
        assign ring[q].rvalid = ring_rvalid[q];
        assign ring[q].rdata = ring_rdata[q];
        assign ring[q].rlast = 1;
        assign ring[q].rid = ring[q].arid;
        assign ring[q].rresp = 0;
        assign ring_rready[q] = ring[q].rready;
        assign ring[q].awready = 0;
        assign ring[q].wready = 0;
        assign ring[q].bvalid = 0;
        assign ring[q].bid = 0;
        assign ring[q].bresp = 0;

        `UNUSED_VAR (ring[q].awvalid)
        `UNUSED_VAR (ring[q].awaddr)
        `UNUSED_VAR (ring[q].awid)
        `UNUSED_VAR (ring[q].awlen)
        `UNUSED_VAR (ring[q].awsize)
        `UNUSED_VAR (ring[q].awburst)
        `UNUSED_VAR (ring[q].wvalid)
        `UNUSED_VAR (ring[q].wdata)
        `UNUSED_VAR (ring[q].wstrb)
        `UNUSED_VAR (ring[q].wlast)
        `UNUSED_VAR (ring[q].bready)
`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset) !ring[q].awvalid && !ring[q].wvalid);
`endif
    end

    for (genvar p = 0; p < 2; ++p) begin : g_data
        assign data_awvalid[p] = data[p].awvalid;
        assign data_awaddr[p] = data[p].awaddr;
        assign data_awsize[p] = data[p].awsize;
        assign data_awlen[p] = data[p].awlen;
        assign data_awburst[p] = data[p].awburst;
        assign data[p].awready = data_awready[p];
        assign data_wvalid[p] = data[p].wvalid;
        assign data_wdata[p] = data[p].wdata;
        assign data_wstrb[p] = data[p].wstrb;
        assign data_wlast[p] = data[p].wlast;
        assign data[p].wready = data_wready[p];
        assign data[p].bvalid = data_bvalid[p];
        assign data[p].bid = data[p].awid;
        assign data[p].bresp = 0;
        assign data_bready[p] = data[p].bready;
        assign data[p].arready = 0;
        assign data[p].rvalid = 0;
        assign data[p].rdata = 0;
        assign data[p].rid = 0;
        assign data[p].rlast = 0;
        assign data[p].rresp = 0;

        `UNUSED_VAR (data[p].arvalid)
        `UNUSED_VAR (data[p].araddr)
        `UNUSED_VAR (data[p].arid)
        `UNUSED_VAR (data[p].arlen)
        `UNUSED_VAR (data[p].arsize)
        `UNUSED_VAR (data[p].arburst)
        `UNUSED_VAR (data[p].rready)
        `UNUSED_VAR (data[p].rdata[511:64])
`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset) !data[p].arvalid);
`endif
    end
endmodule
