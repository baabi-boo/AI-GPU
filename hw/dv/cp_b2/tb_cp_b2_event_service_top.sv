// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Transparent DV seam for the optional two-client typed event service.
// Byte lanes, debt, and all AXI handshakes belong to the unchanged DUT.
module tb_cp_b2_event_service_top
    import VX_cp_pkg::*;
(
    input  wire          clk,
    input  wire          reset,

    input  wire [1:0]    req_valid,
    output wire [1:0]    req_ready,
    input  wire [7:0]    req_opcode [2],
    input  wire [63:0]   req_arg0 [2],
    input  wire [63:0]   req_arg1 [2],
    input  wire [63:0]   req_arg2 [2],
    input  wire [15:0]   req_max_polls [2],

    output wire [1:0]    rsp_valid,
    input  wire [1:0]    rsp_ready,
    output wire [2:0]    rsp_status [2],
    output wire [1:0]    rsp_axi_resp [2],
    output wire [15:0]   rsp_polls [2],
    output wire [63:0]   rsp_observed [2],
    output wire          protocol_fault,

    // Actual AW channel of the instantiated master.
    output wire          awvalid,
    input  wire          awready,
    output wire [63:0]   awaddr,
    output wire [5:0]    awid,
    output wire [7:0]    awlen,
    output wire [2:0]    awsize,
    output wire [1:0]    awburst,

    // Actual W channel of the instantiated master.
    output wire          wvalid,
    input  wire          wready,
    output wire [511:0]  wdata,
    output wire [63:0]   wstrb,
    output wire          wlast,

    // Actual B channel of the instantiated master.
    input  wire          bvalid,
    output wire          bready,
    input  wire [5:0]    bid,
    input  wire [1:0]    bresp,

    // Actual AR channel of the instantiated master.
    output wire          arvalid,
    input  wire          arready,
    output wire [63:0]   araddr,
    output wire [5:0]    arid,
    output wire [7:0]    arlen,
    output wire [2:0]    arsize,
    output wire [1:0]    arburst,

    // Actual R channel of the instantiated master.
    input  wire          rvalid,
    output wire          rready,
    input  wire [5:0]    rid,
    input  wire [511:0]  rdata,
    input  wire          rlast,
    input  wire [1:0]    rresp,

    // Passive selection, ownership and real terminal witnesses.
    output wire [1:0]    eligible,
    output wire          active_owner,
    output wire          attempt_advance,
    output wire          read_terminal,
    output wire          write_terminal,
    output wire          poll_yield,
    output wire          read_owed,
    output wire          write_owed,
    output wire          aw_seen,
    output wire          w_seen,
    output wire          ar_seen,
    output wire          suspect
);
    localparam integer ID_W = 6;
    localparam [ID_W-1:0] TID_PREFIX = 6'h15;
    cmd_t req_cmd [2];
    VX_mem_axi_if #(.ADDR_W(64), .DATA_W(512), .ID_W(ID_W)) mem();

    for (genvar c = 0; c < 2; ++c) begin : g_command
        assign req_cmd[c] = '{
            hdr: '{reserved: 16'd0, flags: 8'd0, opcode: req_opcode[c]},
            arg0: req_arg0[c], arg1: req_arg1[c], arg2: req_arg2[c], profile_slot: 64'd0
        };
    end

    VX_cp_b2_event_service #(.CLIENTS(2), .ID_W(ID_W), .TID_PREFIX(TID_PREFIX)) u_dut (
        .clk, .reset, .req_valid, .req_ready, .req_cmd, .req_max_polls,
        .rsp_valid, .rsp_ready, .rsp_status, .rsp_axi_resp, .rsp_polls, .rsp_observed,
        .protocol_fault, .axi_m(mem)
    );

    assign awvalid = mem.awvalid;
    assign mem.awready = awready;
    assign awaddr = mem.awaddr;
    assign awid = mem.awid;
    assign awlen = mem.awlen;
    assign awsize = mem.awsize;
    assign awburst = mem.awburst;

    assign wvalid = mem.wvalid;
    assign mem.wready = wready;
    assign wdata = mem.wdata;
    assign wstrb = mem.wstrb;
    assign wlast = mem.wlast;

    assign mem.bvalid = bvalid;
    assign bready = mem.bready;
    assign mem.bid = bid;
    assign mem.bresp = bresp;

    assign arvalid = mem.arvalid;
    assign mem.arready = arready;
    assign araddr = mem.araddr;
    assign arid = mem.arid;
    assign arlen = mem.arlen;
    assign arsize = mem.arsize;
    assign arburst = mem.arburst;

    assign mem.rvalid = rvalid;
    assign rready = mem.rready;
    assign mem.rid = rid;
    assign mem.rdata = rdata;
    assign mem.rlast = rlast;
    assign mem.rresp = rresp;

    assign eligible = u_dut.eligible;
    assign active_owner = u_dut.owner;
    assign attempt_advance = u_dut.u_rr.grant_valid && u_dut.u_rr.grant_ready;
    assign read_terminal = u_dut.read_terminal;
    assign write_terminal = u_dut.write_terminal;
    assign poll_yield = u_dut.poll_yield;
    assign read_owed = u_dut.read_owed;
    assign write_owed = u_dut.write_owed;
    assign aw_seen = u_dut.aw_sent;
    assign w_seen = u_dut.w_sent;
    assign ar_seen = u_dut.ar_sent;
    assign suspect = u_dut.suspect;
endmodule
