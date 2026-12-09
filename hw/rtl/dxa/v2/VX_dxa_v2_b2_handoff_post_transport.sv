// SPDX-License-Identifier: Apache-2.0

// Connect the single booked-lane warm writer to the actual cold/warm AXI-Lite
// handoff. Before the paid handoff there is no warm request admission. This
// composition adds no owner state and does not authorize a scoped generation.
module VX_dxa_v2_b2_handoff_post_transport (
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

    VX_cp_axil_s_if.slave cold,
    VX_cp_axil_s_if.master queue
);
    VX_cp_axil_s_if #(.ADDR_W(16), .DATA_W(32)) warm();

    // Only the registered physical route enables prospective lane admission.
    // Typed result readiness has independent booked-owner semantics below.
    wire [2:0] admitted_lane = (warm_route === 1'b1) ? selected_lane : 3'b000;

    VX_dxa_v2_b2_warm_axil_handoff handoff (
        .clk, .reset, .warm_route, .protocol_fault(handoff_fault),
        .cold, .warm, .queue
    );

    VX_dxa_v2_b2_shared_post_writer shared_writer (
        .clk, .reset, .selected_lane(admitted_lane), .req_valid, .req_ready,
        .fixed_kind, .req_half_hi, .req_scope_epoch, .req_scope_base,
        .req_scope_first, .req_scope_last,
        .taken, .writer_taken, .taken_kind, .taken_pair, .taken_half_hi,
        .taken_scope_epoch, .taken_scope_last,
        .result_ready, .result_valid, .writer_result_valid, .result_kind,
        .result_pair, .result_half_hi, .result_scope_epoch, .result_scope_last, .result_bresp,
        .debt_lane, .book_fire, .release_fire, .idle(writer_idle),
        .busy(writer_busy), .protocol_fault(writer_fault), .axil(warm)
    );

    assign {warm_awvalid,warm_awready,warm_awaddr} = {warm.awvalid,warm.awready,warm.awaddr};
    assign {warm_wvalid,warm_wready,warm_wdata,warm_wstrb} = {warm.wvalid,warm.wready,warm.wdata,warm.wstrb};
    assign {warm_bvalid,warm_bready,warm_bresp} = {warm.bvalid,warm.bready,warm.bresp};

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        (warm_route !== 1'b1) |-> (req_ready === 3'b000) && !book_fire);
`endif
endmodule
