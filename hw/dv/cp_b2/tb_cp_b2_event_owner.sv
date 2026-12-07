// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

module tb_cp_b2_event_owner
    import VX_cp_pkg::*;
(
    input  wire          clk,
    input  wire          reset,
    input  wire [1:0]    req_valid,
    output wire [1:0]    req_ready,
    input  wire [63:0]   req_addr [2],
    input  wire [63:0]   req_value [2],
    output wire [1:0]    rsp_valid,
    input  wire [1:0]    rsp_ready,

    input  wire          dispatch_allow,
    output wire          event_offer,
    output wire [63:0]   event_addr,
    output wire [63:0]   event_value,
    output wire          event_done,
    output wire          awvalid,
    input  wire          awready,
    output wire [63:0]   awaddr,
    output wire [7:0]    awlen,
    output wire [2:0]    awsize,
    output wire [1:0]    awburst,
    output wire          wvalid,
    input  wire          wready,
    output wire [511:0]  wdata,
    output wire [63:0]   wstrb,
    output wire          wlast,
    input  wire          bvalid,
    output wire          bready,
    output wire          arvalid,
    output wire          rready
);
    cmd_t req_cmd [2];
    cmd_t event_cmd;
    VX_mem_axi_if #(.ADDR_W(64), .DATA_W(512), .ID_W(VX_CP_AXI_TID_WIDTH_C)) mem();

    for (genvar client = 0; client < 2; ++client) begin : g_command
        assign req_cmd[client] = '{
            hdr: '{reserved: 0, flags: 0, opcode: CMD_EVENT_SIGNAL},
            arg0: req_addr[client], arg1: req_value[client], arg2: 0, profile_slot: 0
        };
    end

    VX_cp_b2_event_owner #(.CLIENTS(2)) u_owner (
        .clk, .reset, .req_valid, .req_ready, .req_cmd, .rsp_valid, .rsp_ready,
        .event_valid(event_offer), .event_ready(dispatch_allow), .event_cmd, .event_done
    );

    // The actual stock event resource has a grant pulse, not a ready pin.
    // It starts idle and only this owner can grant it. The test can also
    // delay grant to exercise normal offer backpressure.
    VX_cp_event_unit u_event (
        .clk, .reset, .grant(event_offer && dispatch_allow), .cmd(event_cmd),
        .done(event_done), .axi_m(mem)
    );

    assign event_addr = event_cmd.arg0;
    assign event_value = event_cmd.arg1;
    assign mem.awready = awready;
    assign awvalid = mem.awvalid;
    assign awaddr = mem.awaddr;
    assign awlen = mem.awlen;
    assign awsize = mem.awsize;
    assign awburst = mem.awburst;
    assign mem.wready = wready;
    assign wvalid = mem.wvalid;
    assign wdata = mem.wdata;
    assign wstrb = mem.wstrb;
    assign wlast = mem.wlast;
    assign mem.bvalid = bvalid;
    assign mem.bid = '0;
    assign mem.bresp = '0;
    assign bready = mem.bready;
    assign arvalid = mem.arvalid;
    assign mem.arready = 0;
    assign mem.rvalid = 0;
    assign mem.rdata = '0;
    assign mem.rid = '0;
    assign mem.rlast = 0;
    assign mem.rresp = '0;
    assign rready = mem.rready;

    `UNUSED_VAR (mem.awid)
    `UNUSED_VAR (mem.araddr)
    `UNUSED_VAR (mem.arid)
    `UNUSED_VAR (mem.arlen)
    `UNUSED_VAR (mem.arsize)
    `UNUSED_VAR (mem.arburst)
    `UNUSED_VAR (mem.rdata[511:64])
endmodule
