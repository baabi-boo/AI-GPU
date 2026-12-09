// SPDX-License-Identifier: Apache-2.0

// Opt-in periodic policy for an exclusive P91 span command port. The
// mounted service owns all lane work, foreground ordering and receipts.
// No physical repair guarantee, timeout of owed work or reset recovery.
module VX_hbm3e_rs_background_span_owner #(
    parameter logic [32:0] WINDOW_BASE = 33'h0_0000_0240,
    parameter logic [32:0] WINDOW_END = 33'h0_0000_0300,
    parameter logic [31:0] MAX_LANE_CYCLES = 32'd512,
    parameter logic [15:0] LANE_GAP_CYCLES = 16'd1
) (
    input  wire           clk,
    input  wire           reset,
    input  wire           media_open,
    input  wire           fabric_protocol_fault,

    input  wire           arm_valid,
    output wire           arm_ready,
    input  wire [31:0]    arm_epoch,
    input  wire [31:0]    arm_period_cycles,
    input  wire [7:0]     arm_rounds,
    input  wire           disable_valid,
    output wire           disable_ready,
    input  wire [31:0]    disable_epoch,

    output wire           active,
    output wire           stopping,
    output wire           parked,
    output wire           protocol_fault,

    output wire           span_run_valid,
    input  wire           span_run_ready,
    output wire [7:0]     span_run_tag,
    output wire [32:0]    span_run_start_addr,
    output wire [32:0]    span_run_end_addr,
    output wire [26:0]    span_run_max_attempts,
    output wire [31:0]    span_run_max_lane_cycles,
    output wire [15:0]    span_run_gap_cycles,

    input  wire           span_rsp_valid,
    output wire           span_rsp_ready,
    input  wire [7:0]     span_rsp_tag,
    input  wire [2:0]     span_rsp_status,
    input  wire [32:0]    span_rsp_start_addr,
    input  wire [32:0]    span_rsp_end_addr,
    input  wire [32:0]    span_rsp_plan_end_addr,
    input  wire [3:0]     span_rsp_target_mask,
    input  wire [3:0]     span_rsp_launch_mask,
    input  wire [3:0]     span_rsp_receipt_mask,
    input  wire [26:0]    span_rsp_total_attempted,
    input  wire [26:0]    span_rsp_total_clean,
    input  wire [26:0]    span_rsp_total_repaired,

    // The parent exposes the unchanged stock aggregate and lane payload
    // with this qualifier. Backpressure holds the actual stock RESULT.
    output wire           round_valid,
    input  wire           round_ready,
    output wire [31:0]    round_epoch,
    output wire [7:0]     round_index
);
    localparam logic [32:0] PHYSICAL_END = 33'h1_0000_0000;
    localparam logic [32:0] WINDOW_BYTES = WINDOW_END - WINDOW_BASE;
    localparam logic [26:0] WINDOW_BEATS = WINDOW_BYTES[32:6];
    localparam bit GEOMETRY_OK = (WINDOW_BASE[5:0] == 0) && (WINDOW_END[5:0] == 0)
        && (WINDOW_BASE < WINDOW_END) && (WINDOW_END <= PHYSICAL_END)
        && (WINDOW_BEATS != 0) && (WINDOW_BEATS <= 27'd256)
        && (MAX_LANE_CYCLES != 0) && (LANE_GAP_CYCLES != 0);

    if (!GEOMETRY_OK) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_rs_background_span_owner: unsupported window or lane pacing");
    end

    // Low two beat bits select the lane. Compare the first modulo-four
    // distance to the widened beat count, including a lane-3 to lane-0 wrap.
    function automatic logic [3:0] lanes_for_span(input logic [1:0] first_lane,
                                                  input logic [26:0] beats);
        for (int l = 0; l < 4; ++l) begin
            logic [1:0] distance;
            distance = 2'(l) - first_lane;
            lanes_for_span[l] = 27'(distance) < beats;
        end
    endfunction

    localparam logic [3:0] TARGET_MASK = lanes_for_span(WINDOW_BASE[7:6], WINDOW_BEATS);
    localparam logic [2:0] SPAN_DONE = 3'd0, SPAN_TIME = 3'd2,
        SPAN_MEDIA = 3'd5, SPAN_PROTOCOL = 3'd6;

    typedef enum logic [2:0] { IDLE, DELAY, OFFER, WAIT_RESULT, PARK } state_t;
    state_t state_q;
    logic [31:0] epoch_q, period_q, delay_q;
    logic [7:0] rounds_q, round_q, owed_tag_q;
    logic [8:0] next_tag_q;
    logic disable_q, fault_q, refused_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire format_open = media_open === 1'b1;
    wire active_state = state_q == DELAY || state_q == OFFER || state_q == WAIT_RESULT;

    // 1..255 are spent only on real RUN transfers. 256 is an exhausted
    // sentinel, not tag 0. Do not reserve a session larger than this budget.
    // The accepted full-width epoch remains the high-water mark across arms.
    wire [8:0] tag_end = next_tag_q + {1'b0, arm_rounds};
    wire arm_exact = known_bit(^{arm_epoch, arm_period_cycles, arm_rounds})
        && (arm_epoch > epoch_q) && arm_period_cycles != 0 && arm_rounds != 0
        && tag_end <= 9'd256;
    assign disable_ready = live && active_state && !disable_q && (disable_epoch === epoch_q);
    wire disable_take = disable_ready && (disable_valid === 1'b1);

    // Once OFFER is visible it is owed, even if disable, a media mount
    // fault, or an earlier invalid responder appears before real acceptance.
    // A raw lower fault can become visible on the same edge that a
    // countdown matures. Suppress the unexposed new offer in that case,
    // but never retract an actual VALID sampled while READY was low.
    logic offer_held_q;
    wire fault_active;
    assign span_run_valid = live && state_q == OFFER && (offer_held_q || !fault_active);
    assign span_run_tag = next_tag_q[7:0];
    assign span_run_start_addr = WINDOW_BASE;
    assign span_run_end_addr = WINDOW_END;
    assign span_run_max_attempts = WINDOW_BEATS;
    assign span_run_max_lane_cycles = MAX_LANE_CYCLES;
    assign span_run_gap_cycles = LANE_GAP_CYCLES;
    wire span_run_take = span_run_valid && (span_run_ready === 1'b1);

    // The full fixed budget makes an ATTEMPT_LIMIT or BAD_SPAN impossible
    // for a genuine run. P91 has already checked each raw lane receipt;
    // retain those scopes, never extrapolate a global successful prefix.
    wire [27:0] span_successes = {1'b0, span_rsp_total_clean} + {1'b0, span_rsp_total_repaired};
    wire [27:0] span_attempts = {1'b0, span_rsp_total_attempted};
    wire count_shape = known_bit(^{span_rsp_total_attempted, span_rsp_total_clean,
        span_rsp_total_repaired}) && (span_rsp_total_attempted <= WINDOW_BEATS)
        && (span_successes <= span_attempts);
    wire done_shape = (span_rsp_status === SPAN_DONE) && (span_rsp_total_attempted === WINDOW_BEATS)
        && (span_successes === {1'b0, WINDOW_BEATS});
    wire time_shape = (span_rsp_status === SPAN_TIME) && (span_successes == span_attempts)
        && (span_rsp_total_attempted < WINDOW_BEATS);
    wire media_shape = (span_rsp_status === SPAN_MEDIA) && (span_successes < span_attempts);
    wire report_shape = count_shape && (done_shape || time_shape || media_shape
        || (span_rsp_status === SPAN_PROTOCOL));
    wire report_exact = (span_rsp_tag === owed_tag_q) && (span_rsp_start_addr === WINDOW_BASE)
        && (span_rsp_end_addr === WINDOW_END) && (span_rsp_plan_end_addr === WINDOW_END)
        && (span_rsp_target_mask === TARGET_MASK) && (span_rsp_launch_mask === TARGET_MASK)
        && (span_rsp_receipt_mask === TARGET_MASK) && report_shape;

    // This path is independent of a concurrent disable or fabric fault.
    // Foreign, early and unrecognized held heads cannot become payable
    // merely because a later real RUN transfers.
    assign round_valid = live && state_q == WAIT_RESULT && !refused_q
        && (span_rsp_valid === 1'b1) && report_exact;
    assign round_epoch = round_valid ? epoch_q : '0;
    assign round_index = round_valid ? round_q : '0;
    assign span_rsp_ready = round_valid && (round_ready === 1'b1);
    wire round_take = round_valid && (round_ready === 1'b1);
    wire bad_head = live && (span_rsp_valid !== 1'b0) && !round_valid;
    wire bad_scope = (fabric_protocol_fault !== 1'b0) || (active_state && !format_open);
    wire fault_now = live && (bad_scope || bad_head || (round_valid && span_rsp_status == SPAN_PROTOCOL));
    assign fault_active = fault_q || fault_now;

    assign arm_ready = live && GEOMETRY_OK && state_q == IDLE && format_open && arm_exact && !fault_active;
    wire arm_take = arm_ready && (arm_valid === 1'b1);
    assign active = live && active_state;
    assign stopping = active && (disable_q || disable_take || fault_active);
    assign parked = live && (state_q == PARK || fault_active);
    assign protocol_fault = live && fault_active;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            epoch_q <= '0;
            period_q <= '0;
            delay_q <= '0;
            rounds_q <= '0;
            round_q <= '0;
            owed_tag_q <= '0;
            next_tag_q <= 9'd1;
            disable_q <= 1'b0;
            fault_q <= 1'b0;
            refused_q <= 1'b0;
            offer_held_q <= 1'b0;
        end else if (live) begin
            offer_held_q <= span_run_valid && !span_run_take;
            if (disable_take)
                disable_q <= 1'b1;
            if (fault_now)
                fault_q <= 1'b1;
            if (bad_head)
                refused_q <= 1'b1;

            case (state_q)
                IDLE: if (arm_take) begin
                    epoch_q <= arm_epoch;
                    period_q <= arm_period_cycles;
                    delay_q <= arm_period_cycles;
                    rounds_q <= arm_rounds;
                    round_q <= 8'd1;
                    disable_q <= 1'b0;
                    state_q <= DELAY;
                end else if (fault_active) begin
                    state_q <= PARK;
                end
                DELAY: begin
                    if (fault_active) begin
                        state_q <= PARK;
                    end else if (disable_take || disable_q) begin
                        state_q <= IDLE;
                    end else if (delay_q == 32'd1) begin
                        delay_q <= '0;
                        state_q <= OFFER;
                    end else begin
                        delay_q <= delay_q - 32'd1;
                    end
                end
                OFFER: if (span_run_take) begin
                    owed_tag_q <= span_run_tag;
                    next_tag_q <= next_tag_q + 9'd1;
                    state_q <= WAIT_RESULT;
                end else if (!offer_held_q && fault_active) begin
                    state_q <= PARK;
                end
                WAIT_RESULT: if (round_take) begin
                    if (fault_active) begin
                        state_q <= PARK;
                    end else if (disable_take || disable_q || span_rsp_status != SPAN_DONE
                                 || round_q == rounds_q) begin
                        state_q <= IDLE;
                    end else begin
                        // Only this accepted clean round starts a new
                        // full interval. There is no catch-up expiration.
                        delay_q <= period_q;
                        round_q <= round_q + 8'd1;
                        state_q <= DELAY;
                    end
                end
                PARK: begin end
                default: begin
                    state_q <= PARK;
                    fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        arm_take |=> !span_run_valid && active);
    assert property (@(posedge clk) disable iff (reset)
        state_q == DELAY && disable_take |=> !span_run_valid);
    assert property (@(posedge clk) disable iff (reset)
        span_run_valid && !span_run_take |=> span_run_valid
        && $stable({span_run_tag, span_run_start_addr, span_run_end_addr,
            span_run_max_attempts, span_run_max_lane_cycles, span_run_gap_cycles}));
    assert property (@(posedge clk) disable iff (reset)
        span_run_take |-> next_tag_q >= 9'd1 && next_tag_q <= 9'd255);
    assert property (@(posedge clk) disable iff (reset)
        round_valid && !round_take |=> round_valid
        && $stable({round_epoch, round_index, span_rsp_tag, span_rsp_status,
            span_rsp_start_addr, span_rsp_end_addr, span_rsp_plan_end_addr,
            span_rsp_target_mask, span_rsp_launch_mask, span_rsp_receipt_mask,
            span_rsp_total_attempted, span_rsp_total_clean, span_rsp_total_repaired}));
    assert property (@(posedge clk) disable iff (reset)
        round_take |=> !span_run_valid);
`endif
endmodule
