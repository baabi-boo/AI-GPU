// SPDX-License-Identifier: Apache-2.0
//
// One trusted, aligned physical span for the four-way striped SECDED service.
// A capped run plans the first min(beats, cap) addresses, then stripes that
// plan. Lanes may finish out of address order: the plan is NOT a completed
// prefix, and only copied child receipts are evidence of completed work.
// The cycle limit and pacing apply at each child's active boundary. There is
// no group pause, stop, wall-clock deadline, interlock or rollback.
//
// Reset is coordinated with all four guards and PHYs. The installed medium
// already uses the P79 SECDED format. This is not a stock or RS binding.
module VX_hbm3e_banked_guarded_secded_span_service #(
    parameter integer FOREGROUND_CLIENTS = 2,
    parameter integer GUARD_DEPTH = 8,
    parameter integer CHANNEL_SLOTS = 8,
    parameter integer PHY_GENERATION_BITS = 3,
    localparam integer ALL_CLIENTS = FOREGROUND_CLIENTS + 4,
    localparam integer SLOT_BITS = (CHANNEL_SLOTS > 1 ? $clog2(CHANNEL_SLOTS) : 1),
    localparam integer TOKEN_BITS = SLOT_BITS + PHY_GENERATION_BITS
) (
    input  wire                             clk,
    input  wire                             reset,

    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_valid,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_req_ready,
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_req_write,
    input  wire [25:0]                      fg_req_beat [FOREGROUND_CLIENTS],
    input  wire [7:0]                       fg_req_tag [FOREGROUND_CLIENTS],
    input  wire [511:0]                     fg_req_data [FOREGROUND_CLIENTS],
    input  wire [63:0]                      fg_req_strobe [FOREGROUND_CLIENTS],
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_valid,
    input  wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_ready,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_write,
    output wire [7:0]                       fg_rsp_tag [FOREGROUND_CLIENTS],
    output wire [511:0]                     fg_rsp_data [FOREGROUND_CLIENTS],
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_corrected,
    output wire [FOREGROUND_CLIENTS-1:0]    fg_rsp_error,
    input  wire [3:0]                       foreground_busy_hint,

    input  wire                             span_run_valid,
    output wire                             span_run_ready,
    input  wire [7:0]                       span_run_tag,
    input  wire [32:0]                      span_run_start_addr,
    input  wire [32:0]                      span_run_end_addr,
    input  wire [26:0]                      span_run_max_attempts,
    input  wire [31:0]                      span_run_max_lane_cycles,
    input  wire [15:0]                      span_run_gap_cycles,
    output wire                             span_busy,
    output logic                            span_protocol_fault,

    output wire                             span_rsp_valid,
    input  wire                             span_rsp_ready,
    output wire [7:0]                       span_rsp_tag,
    output wire [2:0]                       span_rsp_status,
    output wire [32:0]                      span_rsp_start_addr,
    output wire [32:0]                      span_rsp_end_addr,
    output wire [32:0]                      span_rsp_plan_end_addr,
    output wire [3:0]                       span_rsp_target_mask,
    output wire [3:0]                       span_rsp_launch_mask,
    output wire [3:0]                       span_rsp_receipt_mask,
    output wire [26:0]                      span_rsp_total_attempted,
    output wire [26:0]                      span_rsp_total_clean,
    output wire [26:0]                      span_rsp_total_repaired,

    // Parent bits prove which raw fields correspond to actual paid receipts.
    // All addresses in a lane receipt remain local, including a 1 GiB end.
    output wire [2:0]                       span_rsp_lane_status [4],
    output wire [31:0]                      span_rsp_lane_next_addr [4],
    output wire [24:0]                      span_rsp_lane_attempted [4],
    output wire [24:0]                      span_rsp_lane_clean [4],
    output wire [24:0]                      span_rsp_lane_repaired [4],
    output wire [3:0]                       span_rsp_lane_failed_valid,
    output wire [31:0]                      span_rsp_lane_failed_addr [4],
    output wire [2:0]                       span_rsp_lane_port_status [4],
    output wire [31:0]                      span_rsp_lane_elapsed_cycles [4],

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
    output wire [3:0]                       patrol_protocol_fault
);
    localparam [32:0] PHYSICAL_END = 33'h1_0000_0000;
    localparam [2:0] DONE = 3'd0, TIME_LIMIT = 3'd2, ATTEMPT_LIMIT = 3'd3,
                     BAD_SPAN = 3'd4, MEDIA_ERROR = 3'd5, PROTOCOL = 3'd6;
    localparam [2:0] PORT_BAD_ADDR = 3'd2, PORT_BAD_PERMIT = 3'd3,
                     PORT_MEDIA_ERROR = 3'd4, PORT_PROTOCOL = 3'd5;

    // q_l(x) counts beats of lane l strictly below x. For legal inputs x and
    // x+3 both fit 27 bits; the quotient needs its 25th bit at the full end.
    function automatic logic [24:0] lane_before(input logic [26:0] x, input logic [1:0] lane);
        return 25'((x + (27'd3 - 27'(lane))) >> 2);
    endfunction

    typedef enum logic [1:0] {IDLE, ACTIVE, RESULT} state_t;
    typedef struct packed {
        logic [2:0]  status;
        logic [31:0] next_addr;
        logic [24:0] attempted;
        logic [24:0] clean;
        logic [24:0] repaired;
        logic        failed;
        logic [31:0] failed_addr;
        logic [2:0]  port_status;
        logic [31:0] elapsed;
    } lane_receipt_t;

    state_t state_q;
    logic [7:0] tag_q;
    logic [32:0] start_q, end_q, plan_end_q;
    logic [31:0] max_lane_cycles_q;
    logic [15:0] gap_cycles_q;
    logic bad_span_q, group_protocol_q;
    logic [3:0] target_q, dispatch_q, launched_q, received_q;
    logic [31:0] lane_start_q [4], lane_end_q [4];
    logic [24:0] lane_quota_q [4];
    lane_receipt_t lane_receipt_q [4];

    wire config_ok = span_run_start_addr[5:0] == '0 && span_run_end_addr[5:0] == '0
        && span_run_start_addr < span_run_end_addr && span_run_end_addr <= PHYSICAL_END
        && span_run_max_attempts != 0 && span_run_max_lane_cycles != 0 && span_run_gap_cycles != 0;
    wire [26:0] first_beat = span_run_start_addr[32:6];
    wire [26:0] bound_beat = span_run_end_addr[32:6];
    wire [26:0] beat_count = bound_beat - first_beat;
    // Add only after bounding the count by the true requested length. The
    // raw host cap can exceed the aperture and must not wrap into a plan.
    wire [26:0] plan_beat = span_run_max_attempts < beat_count
        ? first_beat + span_run_max_attempts : bound_beat;

    wire [3:0] target_mask, dispatch_mask;
    wire [3:0] patrol_run_valid, patrol_run_ready, patrol_rsp_valid, patrol_rsp_ready;
    wire [7:0] patrol_run_tag [4];
    wire [31:0] patrol_run_start_addr [4], patrol_run_end_addr [4];
    wire [24:0] patrol_run_max_attempts [4];
    wire [31:0] patrol_run_max_cycles [4];
    wire [15:0] patrol_run_gap_cycles [4];
    wire [7:0] patrol_rsp_tag [4];
    wire [2:0] patrol_rsp_status [4], patrol_rsp_port_status [4];
    wire [31:0] patrol_rsp_next_addr [4], patrol_rsp_failed_addr [4], patrol_rsp_elapsed_cycles [4];
    wire [24:0] patrol_rsp_attempted [4], patrol_rsp_clean [4], patrol_rsp_repaired [4];
    wire [3:0] patrol_rsp_failed_valid;
    wire [7:0] no_ctrl_tag [4];
    wire [1:0] no_ctrl_op [4];
    wire [3:0] unused_ctrl_ready, unused_busy, unused_paused, unused_control_fault;

    wire [3:0] lane_launch_fire = patrol_run_valid & patrol_run_ready;
    wire [3:0] lane_rsp_fire = patrol_rsp_valid & patrol_rsp_ready;
    wire [3:0] receive_protocol, saw_media, saw_time;
    wire unexpected_receipt = |(patrol_rsp_valid & ~patrol_rsp_ready);
    wire active = !reset && state_q == ACTIVE;
    assign span_run_ready = !reset && state_q == IDLE && !span_protocol_fault && !unexpected_receipt;
    wire span_fire = span_run_valid && span_run_ready;
    assign span_busy = !reset && state_q != IDLE;
    assign patrol_run_valid = active ? (dispatch_q & ~launched_q) : 4'b0;

    for (genvar l = 0; l < 4; ++l) begin : g_span_lane
        localparam [1:0] LANE = 2'(l);
        wire [24:0] first_local = lane_before(first_beat, LANE);
        wire [24:0] bound_local = lane_before(bound_beat, LANE);
        wire [24:0] plan_local = lane_before(plan_beat, LANE);
        assign target_mask[l] = bound_local > first_local;
        assign dispatch_mask[l] = plan_local > first_local;

        assign patrol_run_tag[l] = tag_q;
        assign patrol_run_start_addr[l] = lane_start_q[l];
        assign patrol_run_end_addr[l] = lane_end_q[l];
        assign patrol_run_max_attempts[l] = lane_quota_q[l];
        assign patrol_run_max_cycles[l] = max_lane_cycles_q;
        assign patrol_run_gap_cycles[l] = gap_cycles_q;
        assign no_ctrl_tag[l] = '0;
        assign no_ctrl_op[l] = '0;

        // P35 has a registered result; a real earlier lane launch is owed.
        // Check the raw receipt's accounting and cursor without implying that
        // any physically later lane or beat waited for this one. A wrong
        // receipt cannot spend the debt; if it never clears, reset together.
        wire [25:0] succeeded = 26'(patrol_rsp_clean[l]) + 26'(patrol_rsp_repaired[l]);
        wire [25:0] attempted = 26'(patrol_rsp_attempted[l]);
        wire [31:0] cursor = patrol_rsp_next_addr[l];
        wire progress_ok = cursor >= lane_start_q[l] && cursor <= lane_end_q[l]
            && cursor - lane_start_q[l] == {succeeded, 6'b0}
            && patrol_rsp_attempted[l] <= lane_quota_q[l] && patrol_rsp_elapsed_cycles[l] != 0;
        wire no_failure = !patrol_rsp_failed_valid[l] && patrol_rsp_failed_addr[l] == 0
            && patrol_rsp_port_status[l] == 0 && attempted == succeeded;
        wire one_failure = patrol_rsp_failed_valid[l] && patrol_rsp_failed_addr[l] == cursor
            && cursor < lane_end_q[l] && attempted == succeeded + 26'd1;
        wire protocol_port = patrol_rsp_port_status[l] == PORT_BAD_ADDR
                          || patrol_rsp_port_status[l] == PORT_BAD_PERMIT
                          || patrol_rsp_port_status[l] == PORT_PROTOCOL;
        wire terminal_shape = progress_ok && (
            (patrol_rsp_status[l] == DONE && no_failure && cursor == lane_end_q[l])
            || (patrol_rsp_status[l] == TIME_LIMIT && no_failure && cursor < lane_end_q[l]
                && patrol_rsp_elapsed_cycles[l] >= max_lane_cycles_q)
            || (patrol_rsp_status[l] == MEDIA_ERROR && one_failure
                && patrol_rsp_port_status[l] == PORT_MEDIA_ERROR)
            || (patrol_rsp_status[l] == PROTOCOL && one_failure && protocol_port));
        assign patrol_rsp_ready[l] = active && launched_q[l] && !received_q[l]
            && patrol_rsp_tag[l] == tag_q && terminal_shape;
        assign receive_protocol[l] = lane_rsp_fire[l] && patrol_rsp_status[l] == PROTOCOL;

        assign saw_media[l] = received_q[l] && lane_receipt_q[l].status == MEDIA_ERROR;
        assign saw_time[l] = received_q[l] && lane_receipt_q[l].status == TIME_LIMIT;
        assign span_rsp_lane_status[l] = lane_receipt_q[l].status;
        assign span_rsp_lane_next_addr[l] = lane_receipt_q[l].next_addr;
        assign span_rsp_lane_attempted[l] = lane_receipt_q[l].attempted;
        assign span_rsp_lane_clean[l] = lane_receipt_q[l].clean;
        assign span_rsp_lane_repaired[l] = lane_receipt_q[l].repaired;
        assign span_rsp_lane_failed_valid[l] = lane_receipt_q[l].failed;
        assign span_rsp_lane_failed_addr[l] = lane_receipt_q[l].failed_addr;
        assign span_rsp_lane_port_status[l] = lane_receipt_q[l].port_status;
        assign span_rsp_lane_elapsed_cycles[l] = lane_receipt_q[l].elapsed;

        always_ff @(posedge clk) begin
            if (reset) begin
                lane_start_q[l] <= '0;
                lane_end_q[l] <= '0;
                lane_quota_q[l] <= '0;
                lane_receipt_q[l] <= '0;
            end else if (span_fire) begin
                lane_start_q[l] <= config_ok && dispatch_mask[l] ? {1'b0, first_local, 6'b0} : '0;
                lane_end_q[l] <= config_ok && dispatch_mask[l] ? {1'b0, plan_local, 6'b0} : '0;
                lane_quota_q[l] <= config_ok && dispatch_mask[l] ? plan_local - first_local : '0;
                lane_receipt_q[l] <= '0;
            end else if (lane_rsp_fire[l]) begin
                lane_receipt_q[l] <= '{
                    status:      patrol_rsp_status[l],
                    next_addr:   patrol_rsp_next_addr[l],
                    attempted:   patrol_rsp_attempted[l],
                    clean:       patrol_rsp_clean[l],
                    repaired:    patrol_rsp_repaired[l],
                    failed:      patrol_rsp_failed_valid[l],
                    failed_addr: patrol_rsp_failed_addr[l],
                    port_status: patrol_rsp_port_status[l],
                    elapsed:     patrol_rsp_elapsed_cycles[l]
                };
            end
        end

`ifdef ASSERTIONS
        always_ff @(posedge clk) begin
            if (!reset && patrol_run_valid[l]) begin
                assert (dispatch_q[l] && !launched_q[l] && lane_quota_q[l] != 0);
                assert (lane_start_q[l] < lane_end_q[l] && lane_end_q[l] <= 32'h4000_0000);
                assert (lane_end_q[l] - lane_start_q[l] == {1'b0, lane_quota_q[l], 6'b0});
            end
            if (!reset && lane_rsp_fire[l])
                assert (launched_q[l] && !received_q[l] && terminal_shape);
        end
`endif
    end

    // Fixed-width sums can represent all 2^26 real attempts at the physical
    // aperture end. Absent lanes are reset to zero, not pseudo-successes.
    assign span_rsp_total_attempted = 27'(lane_receipt_q[0].attempted) + 27'(lane_receipt_q[1].attempted)
                                    + 27'(lane_receipt_q[2].attempted) + 27'(lane_receipt_q[3].attempted);
    assign span_rsp_total_clean = 27'(lane_receipt_q[0].clean) + 27'(lane_receipt_q[1].clean)
                                + 27'(lane_receipt_q[2].clean) + 27'(lane_receipt_q[3].clean);
    assign span_rsp_total_repaired = 27'(lane_receipt_q[0].repaired) + 27'(lane_receipt_q[1].repaired)
                                   + 27'(lane_receipt_q[2].repaired) + 27'(lane_receipt_q[3].repaired);
    assign span_rsp_valid = !reset && state_q == RESULT;
    assign span_rsp_tag = tag_q;
    assign span_rsp_start_addr = start_q;
    assign span_rsp_end_addr = end_q;
    assign span_rsp_plan_end_addr = plan_end_q;
    assign span_rsp_target_mask = target_q;
    assign span_rsp_launch_mask = launched_q;
    assign span_rsp_receipt_mask = received_q;
    assign span_rsp_status = bad_span_q ? BAD_SPAN
                           : (group_protocol_q ? PROTOCOL
                             : ((|saw_media) ? MEDIA_ERROR
                               : ((|saw_time) ? TIME_LIMIT
                                 : (plan_end_q != end_q ? ATTEMPT_LIMIT : DONE))));

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            tag_q <= '0;
            start_q <= '0;
            end_q <= '0;
            plan_end_q <= '0;
            max_lane_cycles_q <= '0;
            gap_cycles_q <= '0;
            target_q <= '0;
            dispatch_q <= '0;
            launched_q <= '0;
            received_q <= '0;
            bad_span_q <= 1'b0;
            group_protocol_q <= 1'b0;
            span_protocol_fault <= 1'b0;
        end else begin
            if (unexpected_receipt || (|receive_protocol))
                span_protocol_fault <= 1'b1;

            case (state_q)
                IDLE: if (span_fire) begin
                    tag_q <= span_run_tag;
                    start_q <= span_run_start_addr;
                    end_q <= span_run_end_addr;
                    plan_end_q <= config_ok ? {plan_beat, 6'b0} : '0;
                    max_lane_cycles_q <= span_run_max_lane_cycles;
                    gap_cycles_q <= span_run_gap_cycles;
                    target_q <= config_ok ? target_mask : '0;
                    dispatch_q <= config_ok ? dispatch_mask : '0;
                    launched_q <= '0;
                    received_q <= '0;
                    bad_span_q <= !config_ok;
                    group_protocol_q <= 1'b0;
                    state_q <= config_ok ? ACTIVE : RESULT;
                end
                ACTIVE: begin
                    launched_q <= launched_q | lane_launch_fire;
                    received_q <= received_q | lane_rsp_fire;
                    if (unexpected_receipt || (|receive_protocol))
                        group_protocol_q <= 1'b1;
                    // Failures cannot withdraw sibling offers, or finish the
                    // group while a true sibling terminal still remains owed.
                    if ((received_q | lane_rsp_fire) == dispatch_q)
                        state_q <= RESULT;
                end
                RESULT: if (span_rsp_valid && span_rsp_ready)
                    state_q <= IDLE;
                default: state_q <= IDLE;
            endcase
        end
    end

    VX_hbm3e_banked_guarded_secded_patrol_service #(
        .FOREGROUND_CLIENTS(FOREGROUND_CLIENTS), .GUARD_DEPTH(GUARD_DEPTH),
        .CHANNEL_SLOTS(CHANNEL_SLOTS), .PHY_GENERATION_BITS(PHY_GENERATION_BITS)
    ) u_patrol_service (
        .clk, .reset,
        .fg_req_valid, .fg_req_ready, .fg_req_write, .fg_req_beat, .fg_req_tag, .fg_req_data, .fg_req_strobe,
        .fg_rsp_valid, .fg_rsp_ready, .fg_rsp_write, .fg_rsp_tag, .fg_rsp_data, .fg_rsp_corrected, .fg_rsp_error,
        .foreground_busy_hint,
        .patrol_run_valid, .patrol_run_ready, .patrol_run_tag, .patrol_run_start_addr, .patrol_run_end_addr,
        .patrol_run_max_attempts, .patrol_run_max_cycles, .patrol_run_gap_cycles,
        .patrol_ctrl_valid(4'b0), .patrol_ctrl_ready(unused_ctrl_ready),
        .patrol_ctrl_tag(no_ctrl_tag), .patrol_ctrl_op(no_ctrl_op),
        .patrol_busy(unused_busy), .patrol_paused(unused_paused),
        .patrol_control_fault(unused_control_fault), .patrol_protocol_fault,
        .patrol_rsp_valid, .patrol_rsp_ready, .patrol_rsp_tag, .patrol_rsp_status, .patrol_rsp_next_addr,
        .patrol_rsp_attempted, .patrol_rsp_clean, .patrol_rsp_repaired, .patrol_rsp_failed_valid,
        .patrol_rsp_failed_addr, .patrol_rsp_port_status, .patrol_rsp_elapsed_cycles,
        .phy_cmd_valid, .phy_cmd_ready, .phy_cmd_op, .phy_cmd_bank, .phy_cmd_row, .phy_cmd_col,
        .phy_cmd_token, .phy_cmd_wcode, .phy_cpl_valid, .phy_cpl_ready, .phy_cpl_token,
        .phy_cpl_rcode, .phy_cpl_error, .refresh_overdue, .phy_protocol_fault,
        .guard_protocol_fault, .lane_guard_protocol_fault, .router_protocol_fault
    );

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            assert ((received_q & ~launched_q) == 0 && (launched_q & ~dispatch_q) == 0);
            if (active)
                assert (dispatch_q != 0 && (dispatch_q & ~target_q) == 0);
            if (span_rsp_valid) begin
                assert (dispatch_q == launched_q && launched_q == received_q);
                if (!bad_span_q) begin
                    assert (span_rsp_total_attempted <= 27'((plan_end_q - start_q) >> 6));
                    if (span_rsp_status == DONE || span_rsp_status == ATTEMPT_LIMIT)
                        assert (span_rsp_total_clean + span_rsp_total_repaired == 27'((plan_end_q - start_q) >> 6));
                end
            end
        end
    end

    assert property (@(posedge clk) disable iff (reset)
        span_rsp_valid && !span_rsp_ready |=> span_rsp_valid &&
        $stable({span_rsp_tag, span_rsp_status, span_rsp_start_addr, span_rsp_end_addr,
                 span_rsp_plan_end_addr, span_rsp_target_mask, span_rsp_launch_mask, span_rsp_receipt_mask,
                 lane_receipt_q[0], lane_receipt_q[1], lane_receipt_q[2], lane_receipt_q[3]}));
`endif
endmodule
