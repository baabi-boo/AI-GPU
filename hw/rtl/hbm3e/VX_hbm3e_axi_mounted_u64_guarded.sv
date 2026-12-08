// SPDX-License-Identifier: Apache-2.0
//
// Reusable mounted scalar host boundary for a dedicated guarded client.
// The caller supplies the domain's registered, monotonic media_open.
// Even an early W cannot enter the scalar engine while closed. A mount
// gates admission, never an older B/R or any guard offer or terminal.
// All AXI shape and lane handling is owned by the existing u64 engine.
module VX_hbm3e_axi_mounted_u64_guarded #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer GUARD_TAG_BITS = 8,
    localparam integer GUARD_ADDR_BITS = 26,
    localparam integer DATA_BITS = 512,
    localparam integer BEAT_BYTES = DATA_BITS / 8
) (
    input wire clk,
    input wire reset,
    input wire media_open,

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

    output wire                        guard_req_valid,
    input  wire                        guard_req_ready,
    output wire [1:0]                  guard_req_op,
    output wire [GUARD_ADDR_BITS-1:0]   guard_req_beat,
    output wire [GUARD_TAG_BITS-1:0]    guard_req_tag,
    output wire [DATA_BITS-1:0]         guard_req_data,
    output wire [BEAT_BYTES-1:0]        guard_req_strobe,
    input  wire                        guard_rsp_valid,
    output wire                        guard_rsp_ready,
    input  wire [1:0]                  guard_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0]    guard_rsp_tag,
    input  wire [DATA_BITS-1:0]         guard_rsp_data,
    input  wire                        guard_rsp_corrected,
    input  wire                        guard_rsp_error,

    output wire axi_protocol_fault,
    output wire guard_read_corrected_pulse,
    output wire guard_write_corrected_pulse
);
    if (AXI_ADDR_BITS < 32) begin : g_bad_u64_geometry
        initial $fatal(1, "VX_hbm3e_axi_mounted_u64_guarded: needs the full 4 GiB AXI aperture");
    end

    wire engine_awready, engine_wready, engine_arready;
    wire engine_awvalid = media_open && s_awvalid;
    wire engine_wvalid = media_open && s_wvalid;
    wire engine_arvalid = media_open && s_arvalid;
    assign s_awready = media_open && engine_awready;
    assign s_wready = media_open && engine_wready;
    assign s_arready = media_open && engine_arready;

    // These are observations of accepted corrected, non-error lower
    // terminals on the dedicated guarded link. Neither constitutes
    // an AXI response handshake or supplies credit to the engine.
    wire corrected_terminal = !reset && guard_rsp_valid && guard_rsp_ready
                           && guard_rsp_corrected && !guard_rsp_error;
    assign guard_read_corrected_pulse = corrected_terminal && guard_rsp_op == 2'd0;
    assign guard_write_corrected_pulse = corrected_terminal && guard_rsp_op == 2'd1;

    VX_hbm3e_axi_u64_guarded_addr26 #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS),
        .GUARD_ADDR_BITS(GUARD_ADDR_BITS), .GUARD_TAG_BITS(GUARD_TAG_BITS), .DATA_BITS(DATA_BITS)
    ) u_engine (
        .clk, .reset,
        .s_awvalid(engine_awvalid), .s_awready(engine_awready),
        .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst, .s_awlock,
        .s_wvalid(engine_wvalid), .s_wready(engine_wready), .s_wdata, .s_wstrb, .s_wlast,
        .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid(engine_arvalid), .s_arready(engine_arready),
        .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
        .guard_req_tag, .guard_req_data, .guard_req_strobe, .guard_rsp_valid,
        .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag, .guard_rsp_data,
        .guard_rsp_error, .axi_protocol_fault
    );

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset) media_open |=> media_open);
    assert property (@(posedge clk) disable iff (reset)
        !media_open |-> !s_awready && !s_wready && !s_arready
        && !engine_awvalid && !engine_wvalid && !engine_arvalid
        && !s_bvalid && !s_rvalid && !guard_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        ((s_awvalid && s_awready) == (engine_awvalid && engine_awready))
        && ((s_wvalid && s_wready) == (engine_wvalid && engine_wready))
        && ((s_arvalid && s_arready) == (engine_arvalid && engine_arready)));
`endif
endmodule
