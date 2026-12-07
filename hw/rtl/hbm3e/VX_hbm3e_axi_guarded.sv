// SPDX-License-Identifier: Apache-2.0
//
// Opt-in AXI4 front end for one client of VX_hbm3e_beat_guard (or the
// VX_hbm3e_guarded_top client array). The published unguarded AXI bridge
// retains its original subset and continues to reject nonzero partial WSTRB.
// This adapter adds byte enables to aligned unlocked full-width INCR beats,
// not narrow/unaligned/exclusive requests or transaction-wide atomicity.
// The guard, not this AXI port, serializes each physical beat and does RMW.
// Other clients of the same aperture must use the same guard. AXI read/write
// channel independence does not imply cross-channel order before admission.
module VX_hbm3e_axi_guarded #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer GUARD_ADDR_BITS = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter integer DATA_BITS = 512,
    localparam integer BEAT_BYTES = DATA_BITS / 8
) (
    input  wire clk,
    input  wire reset,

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

    // Zero-based physical beat address and client-local tags. This is not a
    // plain controller port: the sink must honor the byte mask atomically.
    output wire                        guard_req_valid,
    input  wire                        guard_req_ready,
    output wire [1:0]                  guard_req_op,
    output wire [GUARD_ADDR_BITS-1:0]   guard_req_beat,
    output wire [GUARD_TAG_BITS-1:0]    guard_req_tag,
    output wire [DATA_BITS-1:0]        guard_req_data,
    output wire [BEAT_BYTES-1:0]       guard_req_strobe,

    input  wire                        guard_rsp_valid,
    output wire                        guard_rsp_ready,
    input  wire [1:0]                  guard_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0]    guard_rsp_tag,
    input  wire [DATA_BITS-1:0]        guard_rsp_data,
    input  wire                        guard_rsp_error,
    output wire                        axi_protocol_fault
);
    localparam [1:0] READ = 2'd0, WRITE = 2'd1;
    wire write_direction, bridge_protocol_fault;
    wire reserved_response = guard_rsp_op[1];  // This client never issues scrubs.
    reg unsupported_response_fault;
    reg [BEAT_BYTES-1:0] write_strobe;

    // The existing bridge buffers exactly one W beat until its terminal
    // response. Its W handshake captures WDATA and our sidecar captures the
    // same WSTRB, even if the producer presents its next beat while stalled.
    // Preserve its local zero-mask no-op and all burst/WLAST validity rules.
    // The all-ones marker below stays inside the classifier; it is never
    // forwarded to the guard instead of the real saved byte enables.
    wire [BEAT_BYTES-1:0] nonzero_marker = {BEAT_BYTES{|s_wstrb}};
    always @(posedge clk) begin
        if (reset) begin
            write_strobe <= '0;
            unsupported_response_fault <= 0;
        end else begin
            if (s_wvalid && s_wready) write_strobe <= s_wstrb;
            if (guard_rsp_valid && guard_rsp_ready && reserved_response)
                unsupported_response_fault <= 1;
        end
    end

    assign guard_req_op = write_direction ? WRITE : READ;
    assign guard_req_strobe = write_direction ? write_strobe : '0;
    assign axi_protocol_fault = bridge_protocol_fault || unsupported_response_fault;

    VX_hbm3e_axi #(
        .AXI_ADDR_BITS(AXI_ADDR_BITS), .AXI_ID_BITS(AXI_ID_BITS), .DATA_BITS(DATA_BITS),
        .NATIVE_ADDR_BITS(GUARD_ADDR_BITS), .NATIVE_TAG_BITS(GUARD_TAG_BITS)
    ) u_bridge (
        .clk, .reset,
        .s_awvalid, .s_awready, .s_awaddr, .s_awid, .s_awlen, .s_awsize, .s_awburst, .s_awlock,
        .s_wvalid, .s_wready, .s_wdata, .s_wstrb(nonzero_marker), .s_wlast,
        .s_bvalid, .s_bready, .s_bid, .s_bresp,
        .s_arvalid, .s_arready, .s_araddr, .s_arid, .s_arlen, .s_arsize, .s_arburst, .s_arlock,
        .s_rvalid, .s_rready, .s_rid, .s_rdata, .s_rlast, .s_rresp,
        .native_req_valid(guard_req_valid), .native_req_ready(guard_req_ready),
        .native_req_write(write_direction), .native_req_addr(guard_req_beat),
        .native_req_tag(guard_req_tag), .native_req_wdata(guard_req_data),
        .native_rsp_valid(guard_rsp_valid), .native_rsp_ready(guard_rsp_ready),
        .native_rsp_write(guard_rsp_op == WRITE), .native_rsp_tag(guard_rsp_tag),
        .native_rsp_rdata(guard_rsp_data), .native_rsp_error(guard_rsp_error || reserved_response),
        .native_protocol_fault(bridge_protocol_fault)
    );

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && guard_req_op == WRITE |-> (|guard_req_strobe) && !s_wready);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && guard_req_op == READ |-> guard_req_strobe == 0);
`endif
endmodule
