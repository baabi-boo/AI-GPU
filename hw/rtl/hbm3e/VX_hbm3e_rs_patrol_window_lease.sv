// SPDX-License-Identifier: Apache-2.0

// Trusted subwindow escrow for one autonomous patrol epoch. The scheduler
// supplies the actual ARM acceptance and its earned finish; this leaf
// cannot launch a RUN or manufacture a span/PHY receipt.
module VX_hbm3e_rs_patrol_window_lease #(
    parameter logic [32:0] APERTURE_BASE = 33'h0_0000_2440,
    parameter logic [32:0] APERTURE_END = 33'h0_0000_2500,
    parameter logic [26:0] MAX_BEATS = 27'd256
) (
    input  wire        clk,
    input  wire        reset,

    input  wire [31:0] candidate_epoch,
    input  wire [32:0] candidate_start,
    input  wire [32:0] candidate_end,
    output wire        candidate_ok,
    input  wire        scope_accept,

    input  wire        scope_finish,
    input  wire [31:0] finish_epoch,
    // Includes any irrevocable old offer or unpaid old result after
    // accounting this edge's true qualified payment. Not raw span_busy.
    input  wire        finish_debt_left,

    output wire        scope_live,
    output wire [31:0] scope_epoch,
    output wire [32:0] scope_start,
    output wire [32:0] scope_end,
    output wire [26:0] scope_beats,
    output wire [3:0]  scope_target_mask,
    output wire        protocol_fault
);
    localparam logic [32:0] PHYSICAL_END = 33'h1_0000_0000;
    localparam bit GEOMETRY_OK = ((
        APERTURE_BASE[5:0] == '0 && APERTURE_END[5:0] == '0
        && APERTURE_BASE < APERTURE_END && APERTURE_END <= PHYSICAL_END
        && MAX_BEATS != 0 && MAX_BEATS <= 27'd256
    ) === 1'b1);
    if (!GEOMETRY_OK) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_rs_patrol_window_lease: unsupported trusted aperture or beat cap");
    end

    logic scope_valid_q, fault_q;
    logic [31:0] epoch_q;
    logic [32:0] start_q, end_q;
    logic [26:0] beats_q;
    logic [3:0] target_mask_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    // On aligned endpoints this is exactly (end - start) / 64. Keep
    // the 27th beat bit for the exclusive 4-GiB sentinel. Reject the
    // original full byte order before accepting any subtraction result.
    wire [26:0] first_beat = candidate_start[32:6];
    wire [26:0] bound_beat = candidate_end[32:6];
    wire [26:0] candidate_beats = bound_beat - first_beat;
    wire [3:0] candidate_target_mask;
    for (genvar lane = 0; lane < 4; ++lane) begin : g_lane_mask
        wire [1:0] distance = 2'(lane) - candidate_start[7:6];
        assign candidate_target_mask[lane] = 27'(distance) < candidate_beats;
    end

    wire live = reset === 1'b0;
    wire window_ok = candidate_start[5:0] == '0 && candidate_end[5:0] == '0
        && candidate_start >= APERTURE_BASE && candidate_start < candidate_end
        && candidate_end <= APERTURE_END && candidate_beats != 0 && candidate_beats <= MAX_BEATS;
    // This can feed public ARM READY: no dependency on capture, finish,
    // or a contemporaneous downstream payment. A denial is not a fault.
    assign candidate_ok = live && GEOMETRY_OK && (scope_valid_q === 1'b0) && (fault_q === 1'b0)
        && known_bit(^{candidate_epoch, candidate_start, candidate_end})
        && ((candidate_epoch > epoch_q) === 1'b1) && (window_ok === 1'b1);
    wire take = candidate_ok && (scope_accept === 1'b1);

    assign scope_live = live && (scope_valid_q === 1'b1);
    // Keep the high-water epoch even when the scope has been returned.
    assign scope_epoch = live ? epoch_q : '0;
    assign scope_start = scope_live ? start_q : '0;
    assign scope_end = scope_live ? end_q : '0;
    assign scope_beats = scope_live ? beats_q : '0;
    assign scope_target_mask = scope_live ? target_mask_q : '0;
    assign protocol_fault = live && (fault_q === 1'b1);

    // A diagnostic cannot take away the accepted scope or stop a genuine
    // older finish. The sticky bit only fences future admission.
    wire finish = scope_live && (scope_finish === 1'b1)
        && ((finish_epoch == epoch_q) === 1'b1) && (finish_debt_left === 1'b0);
    wire bad_event = ((scope_accept !== 1'b0) && !take) || ((scope_finish !== 1'b0) && !finish);

    always_ff @(posedge clk) begin
        if (reset) begin
            scope_valid_q <= 1'b0;
            fault_q <= 1'b0;
            epoch_q <= '0;
            start_q <= '0;
            end_q <= '0;
            beats_q <= '0;
            target_mask_q <= '0;
        end else if (live) begin
            if (bad_event)
                fault_q <= 1'b1;
            if (take) begin
                scope_valid_q <= 1'b1;
                epoch_q <= candidate_epoch;
                start_q <= candidate_start;
                end_q <= candidate_end;
                beats_q <= candidate_beats;
                target_mask_q <= candidate_target_mask;
            end else if (finish) begin
                scope_valid_q <= 1'b0;
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        take |=> scope_live && scope_epoch == $past(candidate_epoch)
        && scope_start == $past(candidate_start) && scope_end == $past(candidate_end)
        && scope_beats == $past(candidate_beats) && scope_target_mask == $past(candidate_target_mask));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        scope_live && !finish |=> scope_live
        && $stable({scope_epoch, scope_start, scope_end, scope_beats, scope_target_mask}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        finish |-> !candidate_ok && !take);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        finish |=> !scope_live && $stable(scope_epoch));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        bad_event |=> protocol_fault);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        protocol_fault |=> protocol_fault);
`endif
endmodule
