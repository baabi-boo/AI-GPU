// SPDX-License-Identifier: Apache-2.0
//
// Opt-in duplex aligned, unlocked, 64-byte INCR AXI over the four-way
// striped SECDED guard and its independent trusted maintenance ports.
// The existing writer owns AW/W/B and the existing two-credit reader
// owns AR/R. Both validators see the full byte address and widened end
// before deriving one 26-bit physical beat (exclusive byte end is 4 GiB).
//
// P79 is the only path to backing storage. All operations on an equal
// beat, including patrol and masked writes, use the same lane guard.
// The host must consume B before launching a dependent AR. No global
// drain, default device binding, coherence, or physical memory claim.
module VX_hbm3e_axi_banked_guarded_secded_patrol_top #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer GUARD_DEPTH = 8,
    parameter integer CHANNEL_SLOTS = 8,
    parameter integer PHY_GENERATION_BITS = 3,
    localparam integer ADDR_BITS = 26,
    localparam integer GUARD_TAG_BITS = 8,
    localparam integer DATA_BITS = 512,
    localparam integer BEAT_BYTES = 64,
    localparam integer ALL_CLIENTS = 6,
    localparam integer SLOT_BITS = (CHANNEL_SLOTS > 1 ? $clog2(CHANNEL_SLOTS) : 1),
    localparam integer TOKEN_BITS = SLOT_BITS + PHY_GENERATION_BITS
) (
    input wire clk,
    input wire reset,
    input  wire                     s_awvalid,
    output wire                     s_awready,
    input  wire [AXI_ADDR_BITS-1:0]  s_awaddr,
    input  wire [AXI_ID_BITS-1:0]    s_awid,
    input  wire [7:0]               s_awlen,
    input  wire [2:0]               s_awsize,
    input  wire [1:0]               s_awburst,
    input  wire                     s_awlock,

    input  wire                     s_wvalid,
    output wire                     s_wready,
    input  wire [DATA_BITS-1:0]      s_wdata,
    input  wire [BEAT_BYTES-1:0]     s_wstrb,
    input  wire                     s_wlast,

    output wire                     s_bvalid,
    input  wire                     s_bready,
    output wire [AXI_ID_BITS-1:0]    s_bid,
    output wire [1:0]               s_bresp,

    input  wire                     s_arvalid,
    output wire                     s_arready,
    input  wire [AXI_ADDR_BITS-1:0]  s_araddr,
    input  wire [AXI_ID_BITS-1:0]    s_arid,
    input  wire [7:0]               s_arlen,
    input  wire [2:0]               s_arsize,
    input  wire [1:0]               s_arburst,
    input  wire                     s_arlock,

    output wire                     s_rvalid,
    input  wire                     s_rready,
    output wire [AXI_ID_BITS-1:0]    s_rid,
    output wire [DATA_BITS-1:0]      s_rdata,
    output wire                     s_rlast,
    output wire [1:0]               s_rresp,

    // Lane-local byte interval, with independent run, control and receipt.
    // Identical run tags on different lanes are separate owners.
    input  wire [3:0]                       foreground_busy_hint,
    input  wire [3:0]                       patrol_run_valid,
    output wire [3:0]                       patrol_run_ready,
    input  wire [7:0]                       patrol_run_tag [4],
    input  wire [31:0]                      patrol_run_start_addr [4],
    input  wire [31:0]                      patrol_run_end_addr [4],
    input  wire [24:0]                      patrol_run_max_attempts [4],
    input  wire [31:0]                      patrol_run_max_cycles [4],
    input  wire [15:0]                      patrol_run_gap_cycles [4],
    input  wire [3:0]                       patrol_ctrl_valid,
    output wire [3:0]                       patrol_ctrl_ready,
    input  wire [7:0]                       patrol_ctrl_tag [4],
    input  wire [1:0]                       patrol_ctrl_op [4],
    output wire [3:0]                       patrol_busy,
    output wire [3:0]                       patrol_paused,
    output wire [3:0]                       patrol_control_fault,
    output wire [3:0]                       patrol_protocol_fault,
    output wire [3:0]                       patrol_rsp_valid,
    input  wire [3:0]                       patrol_rsp_ready,
    output wire [7:0]                       patrol_rsp_tag [4],
    output wire [2:0]                       patrol_rsp_status [4],
    output wire [31:0]                      patrol_rsp_next_addr [4],
    output wire [24:0]                      patrol_rsp_attempted [4],
    output wire [24:0]                      patrol_rsp_clean [4],
    output wire [24:0]                      patrol_rsp_repaired [4],
    output wire [3:0]                       patrol_rsp_failed_valid,
    output wire [31:0]                      patrol_rsp_failed_addr [4],
    output wire [2:0]                       patrol_rsp_port_status [4],
    output wire [31:0]                      patrol_rsp_elapsed_cycles [4],

    // Unchanged native PHY ABI. Tokens and timing are independent per lane.
    output wire [3:0]                       phy_cmd_valid,
    input  wire [3:0]                       phy_cmd_ready,
    output wire [2:0]                       phy_cmd_op [4],
    output wire [2:0]                       phy_cmd_bank [4],
    output wire [14:0]                      phy_cmd_row [4],
    output wire [5:0]                       phy_cmd_col [4],
    output wire [TOKEN_BITS-1:0]            phy_cmd_token [4],
    output wire [575:0]                     phy_cmd_wcode [4],
    input  wire [3:0]                       phy_cpl_valid,
    output wire [3:0]                       phy_cpl_ready,
    input  wire [TOKEN_BITS-1:0]            phy_cpl_token [4],
    input  wire [575:0]                     phy_cpl_rcode [4],
    input  wire [3:0]                       phy_cpl_error,
    output wire [3:0]                       refresh_overdue,
    output wire [3:0]                       phy_protocol_fault,
    output wire                             guard_protocol_fault,
    output wire [3:0]                       lane_guard_protocol_fault,
    output wire [ALL_CLIENTS-1:0]           router_protocol_fault,
    output wire axi_write_protocol_fault,
    output wire axi_read_protocol_fault,
    output wire axi_read_drained,
    output wire axi_read_corrected_pulse
);
    // A narrower host address could not exercise this complete aperture.
    // The fixed read adapter independently checks the same geometry.
    if (AXI_ADDR_BITS < 32 || AXI_ID_BITS < 1) begin : g_bad_axi_geometry
        initial $fatal(1, "VX_hbm3e_axi_banked_guarded_secded_patrol_top: unsupported AXI geometry");
    end

    localparam integer WRITE_CLIENT = 0, READ_CLIENT = 1;
    wire [1:0] req_valid, req_ready, rsp_valid, rsp_ready, rsp_corrected, rsp_error;
    wire [1:0] req_op [2], rsp_op [2];
    wire [ADDR_BITS-1:0] req_beat [2];
    wire [GUARD_TAG_BITS-1:0] req_tag [2], rsp_tag [2];
    wire [DATA_BITS-1:0] req_data [2], rsp_data [2];
    wire [BEAT_BYTES-1:0] req_strobe [2];
    wire writer_inactive_arready, writer_inactive_rvalid, writer_inactive_rlast;
    wire [AXI_ID_BITS-1:0] writer_inactive_rid;
    wire [DATA_BITS-1:0] writer_inactive_rdata;
    wire [1:0] writer_inactive_rresp;

    // Do not expose another partial AXI port: this adapter owns AW/W/B only.
    VX_hbm3e_axi_guarded #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
        .GUARD_ADDR_BITS(ADDR_BITS), .GUARD_TAG_BITS(GUARD_TAG_BITS), .DATA_BITS(DATA_BITS)
    ) u_write (
        .clk, .reset,
        .s_awvalid, .s_awready, .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst, .s_awlock,
        .s_wvalid, .s_wready, .s_wdata, .s_wstrb, .s_wlast,
        .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid(1'b0), .s_arready(writer_inactive_arready), .s_araddr('0), .s_arid('0),
        .s_arlen('0), .s_arsize('0), .s_arburst('0), .s_arlock(1'b0),
        .s_rvalid(writer_inactive_rvalid), .s_rready(1'b0), .s_rid(writer_inactive_rid),
        .s_rdata(writer_inactive_rdata), .s_rlast(writer_inactive_rlast), .s_rresp(writer_inactive_rresp),
        .guard_req_valid(req_valid[WRITE_CLIENT]), .guard_req_ready(req_ready[WRITE_CLIENT]),
        .guard_req_op(req_op[WRITE_CLIENT]), .guard_req_beat(req_beat[WRITE_CLIENT]),
        .guard_req_tag(req_tag[WRITE_CLIENT]), .guard_req_data(req_data[WRITE_CLIENT]),
        .guard_req_strobe(req_strobe[WRITE_CLIENT]),
        .guard_rsp_valid(rsp_valid[WRITE_CLIENT]), .guard_rsp_ready(rsp_ready[WRITE_CLIENT]),
        .guard_rsp_op(rsp_op[WRITE_CLIENT]), .guard_rsp_tag(rsp_tag[WRITE_CLIENT]),
        .guard_rsp_data(rsp_data[WRITE_CLIENT]), .guard_rsp_error(rsp_error[WRITE_CLIENT]),
        .axi_protocol_fault(axi_write_protocol_fault)
    );

    // Only this reader owns the public AR/R channel.
    VX_hbm3e_axi_guarded_read_ahead #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
        .GUARD_ADDR_BITS(ADDR_BITS), .GUARD_TAG_BITS(GUARD_TAG_BITS), .DATA_BITS(DATA_BITS)
    ) u_read (
        .clk, .reset,
        .s_arvalid, .s_arready, .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .guard_req_valid(req_valid[READ_CLIENT]), .guard_req_ready(req_ready[READ_CLIENT]),
        .guard_req_op(req_op[READ_CLIENT]), .guard_req_beat(req_beat[READ_CLIENT]),
        .guard_req_tag(req_tag[READ_CLIENT]), .guard_req_data(req_data[READ_CLIENT]),
        .guard_req_strobe(req_strobe[READ_CLIENT]),
        .guard_rsp_valid(rsp_valid[READ_CLIENT]), .guard_rsp_ready(rsp_ready[READ_CLIENT]),
        .guard_rsp_op(rsp_op[READ_CLIENT]), .guard_rsp_tag(rsp_tag[READ_CLIENT]),
        .guard_rsp_data(rsp_data[READ_CLIENT]), .guard_rsp_error(rsp_error[READ_CLIENT]),
        .guard_rsp_corrected(rsp_corrected[READ_CLIENT]),
        .axi_protocol_fault(axi_read_protocol_fault), .read_drained(axi_read_drained),
        .read_corrected_pulse(axi_read_corrected_pulse)
    );

    // The two P79 ordinary ports cannot request maintenance. Decode
    // each returned direction from the actual typed P79 receipt, not
    // from the direction the requesting adapter is expected to issue.
    wire [1:0] fg_rsp_write;
    assign rsp_op[WRITE_CLIENT] = {1'b0, fg_rsp_write[WRITE_CLIENT]};
    assign rsp_op[READ_CLIENT] = {1'b0, fg_rsp_write[READ_CLIENT]};
    VX_hbm3e_banked_guarded_secded_patrol_service #(
        .FOREGROUND_CLIENTS(2), .GUARD_DEPTH(GUARD_DEPTH),
        .CHANNEL_SLOTS(CHANNEL_SLOTS), .PHY_GENERATION_BITS(PHY_GENERATION_BITS)
    ) u_memory (
        .clk, .reset,
        .fg_req_valid(req_valid), .fg_req_ready(req_ready), .fg_req_write(2'b01),
        .fg_req_beat(req_beat), .fg_req_tag(req_tag), .fg_req_data(req_data), .fg_req_strobe(req_strobe),
        .fg_rsp_valid(rsp_valid), .fg_rsp_ready(rsp_ready), .fg_rsp_write(fg_rsp_write),
        .fg_rsp_tag(rsp_tag), .fg_rsp_data(rsp_data), .fg_rsp_corrected(rsp_corrected), .fg_rsp_error(rsp_error),
        .foreground_busy_hint,
        .patrol_run_valid, .patrol_run_ready, .patrol_run_tag, .patrol_run_start_addr, .patrol_run_end_addr,
        .patrol_run_max_attempts, .patrol_run_max_cycles, .patrol_run_gap_cycles,
        .patrol_ctrl_valid, .patrol_ctrl_ready, .patrol_ctrl_tag, .patrol_ctrl_op,
        .patrol_busy, .patrol_paused, .patrol_control_fault, .patrol_protocol_fault,
        .patrol_rsp_valid, .patrol_rsp_ready, .patrol_rsp_tag, .patrol_rsp_status, .patrol_rsp_next_addr,
        .patrol_rsp_attempted, .patrol_rsp_clean, .patrol_rsp_repaired, .patrol_rsp_failed_valid,
        .patrol_rsp_failed_addr, .patrol_rsp_port_status, .patrol_rsp_elapsed_cycles,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .guard_protocol_fault, .lane_guard_protocol_fault, .router_protocol_fault
    );

    // Unused outputs correspond only to the inaccessible writer AR/R
    // handshake and correction telemetry; data correctness uses guard data.
    wire unused_status = &{1'b0, writer_inactive_arready, writer_inactive_rvalid, writer_inactive_rid,
        writer_inactive_rdata, writer_inactive_rlast, writer_inactive_rresp, rsp_corrected[WRITE_CLIENT]};

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset) !writer_inactive_rvalid);
    assert property (@(posedge clk) disable iff (reset)
        req_valid[WRITE_CLIENT] |-> req_op[WRITE_CLIENT] == 2'd1);
    assert property (@(posedge clk) disable iff (reset)
        req_valid[READ_CLIENT] |-> req_op[READ_CLIENT] == 2'd0
            && req_data[READ_CLIENT] == '0 && req_strobe[READ_CLIENT] == '0);
`endif
endmodule
