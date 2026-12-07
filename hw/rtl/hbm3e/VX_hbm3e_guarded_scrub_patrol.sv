// SPDX-License-Identifier: Apache-2.0
//
// Opt-in, finite patrol for a trusted, already translated physical interval.
// One accepted run authorizes background work only in that interval, through
// the one-use guarded scrub port below. No timer starts a run, and there is
// no default binding, ordinary traffic bypass, retry or persistence claim.
//
// The cycle limit and control/yield decisions bound new work, not the time
// to complete a SCRUB already offered. An unused installed permit is revoked
// at a deferral boundary. A held command or real repair debt is never canceled.
// Use a coordinated reset with the guard and PHY. Finite tags are not epochs.
module VX_hbm3e_guarded_scrub_patrol #(
    parameter integer ADDR_BITS = 25,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer TAG_BITS = 8,
    localparam integer COUNT_WIDTH = ADDR_BITS + 1
) (
    input  wire                       clk,
    input  wire                       reset,

    input  wire                       run_valid,
    output wire                       run_ready,
    input  wire [TAG_BITS-1:0]        run_tag,
    input  wire [31:0]                run_start_addr,
    input  wire [31:0]                run_end_addr,
    input  wire [COUNT_WIDTH-1:0]     run_max_attempts,
    input  wire [31:0]                run_max_cycles,
    input  wire [15:0]                run_gap_cycles,
    input  wire                       foreground_busy,

    // The sole trusted controller may pause/resume the active run or stop it.
    // A bad tag/reserved op is consumed and diagnosed, never acted upon.
    input  wire                       ctrl_valid,
    output wire                       ctrl_ready,
    input  wire [TAG_BITS-1:0]        ctrl_tag,
    input  wire [1:0]                 ctrl_op,
    output wire                       busy,
    output wire                       paused,
    output logic                      control_fault,
    output wire                       protocol_fault,

    output wire                       rsp_valid,
    input  wire                       rsp_ready,
    output wire [TAG_BITS-1:0]        rsp_tag,
    output wire [2:0]                 rsp_status,
    output wire [31:0]                rsp_next_addr,
    output wire [COUNT_WIDTH-1:0]     rsp_attempted,
    output wire [COUNT_WIDTH-1:0]     rsp_clean,
    output wire [COUNT_WIDTH-1:0]     rsp_repaired,
    output wire                       rsp_failed_valid,
    output wire [31:0]                rsp_failed_addr,
    output wire [2:0]                 rsp_port_status,
    output wire [31:0]                rsp_elapsed_cycles,

    output wire                       guard_req_valid,
    input  wire                       guard_req_ready,
    output wire [1:0]                 guard_req_op,
    output wire [ADDR_BITS-1:0]        guard_req_beat,
    output wire [CLIENT_TAG_BITS-1:0]  guard_req_tag,
    output wire [511:0]               guard_req_data,
    output wire [63:0]                guard_req_strobe,
    input  wire                       guard_rsp_valid,
    output wire                       guard_rsp_ready,
    input  wire [1:0]                 guard_rsp_op,
    input  wire [CLIENT_TAG_BITS-1:0]  guard_rsp_tag,
    input  wire [511:0]               guard_rsp_data,
    input  wire                       guard_rsp_corrected,
    input  wire                       guard_rsp_error
);
    localparam [32:0] APERTURE_END = 33'd1 << (ADDR_BITS + 6);
    localparam integer TICKET_BITS = 8;
    localparam [1:0] CTRL_PAUSE = 2'd0, CTRL_RESUME = 2'd1, CTRL_STOP = 2'd2;
    localparam [2:0] DONE = 3'd0, STOPPED = 3'd1, TIME_LIMIT = 3'd2,
                     ATTEMPT_LIMIT = 3'd3, BAD_RUN = 3'd4,
                     MEDIA_ERROR = 3'd5, PROTOCOL = 3'd6;
    localparam [2:0] PORT_CLEAN = 3'd0, PORT_REPAIRED = 3'd1, PORT_MEDIA_ERROR = 3'd4;

    if (ADDR_BITS < 1 || ADDR_BITS > 25 || CLIENT_TAG_BITS < 1 || TAG_BITS < 1) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_guarded_scrub_patrol: unsupported geometry");
    end

    typedef enum logic [2:0] {
        IDLE, BOUNDARY, PERMIT_OFFER, ARMED, REVOKE_OFFER, COMMAND_OFFER, WAIT_RESPONSE, RESULT
    } state_t;
    state_t state_q;

    logic [TAG_BITS-1:0] tag_q;
    logic [31:0] beat_addr_q, end_addr_q, max_cycles_q, elapsed_cycles_q;
    logic [15:0] gap_cycles_q, gap_left_q;
    logic [COUNT_WIDTH-1:0] max_attempts_q, attempted_q, clean_q, repaired_q;
    logic [TICKET_BITS-1:0] ticket_q, next_ticket_q;
    logic pause_q, stop_q, failed_q;
    logic [2:0] status_q, port_status_q;
    logic local_protocol_fault_q;

    wire config_ok = run_start_addr[5:0] == '0 && run_end_addr[5:0] == '0
        && run_start_addr < run_end_addr && {1'b0, run_end_addr} <= APERTURE_END
        && run_max_attempts != 0 && run_max_cycles != 0 && run_gap_cycles != 0;
    wire active = !reset && state_q != IDLE && state_q != RESULT;
    assign busy = !reset && state_q != IDLE;
    assign run_ready = !reset && state_q == IDLE;
    wire run_fire = run_valid && run_ready;
    assign ctrl_ready = active;
    wire ctrl_fire = ctrl_valid && ctrl_ready;
    wire ctrl_owned = ctrl_fire && ctrl_tag == tag_q && ctrl_op != 2'd3;
    wire stop_after = stop_q || (ctrl_owned && ctrl_op == CTRL_STOP);
    wire pause_after = (pause_q || (ctrl_owned && ctrl_op == CTRL_PAUSE))
        && !(ctrl_owned && ctrl_op == CTRL_RESUME);

    // Start handshake is elapsed zero. No new offer can be registered on an
    // active edge that reaches the deadline. Elapsed includes held debt,
    // pacing, yields and full pauses, saturates, and freezes at run result.
    wire [31:0] elapsed_next = (&elapsed_cycles_q) ? elapsed_cycles_q : elapsed_cycles_q + 1'b1;
    wire deadline_now = elapsed_next >= max_cycles_q;
    wire range_done = beat_addr_q == end_addr_q;
    wire attempt_limit = attempted_q >= max_attempts_q;
    wire no_more_work = range_done || stop_after || deadline_now || attempt_limit;
    wire defer_next = pause_after || foreground_busy || gap_left_q != 0;
    assign paused = active && state_q == BOUNDARY && pause_q && !stop_q
        && !deadline_now && !range_done && !attempt_limit;
    wire reserve_fire = active && state_q == BOUNDARY && !no_more_work && !defer_next;

    // Once VALID is registered it is not conditioned on stop, pause, time or
    // foreground READY. An installed but not-yet-offered command can cancel
    // its unused permit via a real P34 revoke. Each P34 result is taken by the
    // patrol, so a later held run receipt is not a guard-capacity fence.
    wire port_permit_valid = !reset && (state_q == PERMIT_OFFER || state_q == REVOKE_OFFER);
    wire port_permit_enable = state_q == PERMIT_OFFER;
    wire port_permit_ready;
    wire [ADDR_BITS-1:0] port_permit_beat = ADDR_BITS'(beat_addr_q >> 6);
    wire permit_fire = port_permit_valid && port_permit_ready && port_permit_enable;
    wire revoke_fire = port_permit_valid && port_permit_ready && !port_permit_enable;
    wire port_cmd_valid = !reset && state_q == COMMAND_OFFER;
    wire port_cmd_ready;
    wire cmd_fire = port_cmd_valid && port_cmd_ready;
    wire port_rsp_valid, port_protocol_fault;
    wire [TAG_BITS-1:0] port_rsp_tag;
    wire [TICKET_BITS-1:0] port_rsp_ticket;
    wire [31:0] port_rsp_addr;
    wire [2:0] port_rsp_status;
    wire owed_port = state_q == WAIT_RESPONSE && port_rsp_tag == tag_q
        && port_rsp_ticket == ticket_q && port_rsp_addr == beat_addr_q;
    wire port_rsp_ready = !reset && owed_port;
    wire port_rsp_fire = port_rsp_valid && port_rsp_ready;
    wire terminal_match = port_rsp_fire && owed_port;
    wire successful_beat = port_rsp_status == PORT_CLEAN || port_rsp_status == PORT_REPAIRED;
    wire [32:0] next_beat_addr = {1'b0, beat_addr_q} + 33'd64;

    VX_hbm3e_guarded_scrub_port #(
        .ADDR_BITS(ADDR_BITS), .CLIENT_TAG_BITS(CLIENT_TAG_BITS),
        .TAG_BITS(TAG_BITS), .TICKET_BITS(TICKET_BITS)
    ) u_scrub_port (
        .clk, .reset,
        .permit_valid(port_permit_valid), .permit_ready(port_permit_ready),
        .permit_enable(port_permit_enable), .permit_ticket(ticket_q), .permit_beat(port_permit_beat),
        .cmd_valid(port_cmd_valid), .cmd_ready(port_cmd_ready), .cmd_ticket(ticket_q),
        .cmd_tag(tag_q), .cmd_addr(beat_addr_q),
        .rsp_valid(port_rsp_valid), .rsp_ready(port_rsp_ready), .rsp_ticket(port_rsp_ticket),
        .rsp_tag(port_rsp_tag), .rsp_addr(port_rsp_addr), .rsp_status(port_rsp_status),
        .protocol_fault(port_protocol_fault),
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
        .guard_req_tag, .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op, .guard_rsp_tag,
        .guard_rsp_data, .guard_rsp_corrected, .guard_rsp_error
    );

    assign protocol_fault = local_protocol_fault_q || port_protocol_fault;
    assign rsp_valid = !reset && state_q == RESULT;
    assign rsp_tag = tag_q;
    assign rsp_status = status_q;
    assign rsp_next_addr = beat_addr_q;
    assign rsp_attempted = attempted_q;
    assign rsp_clean = clean_q;
    assign rsp_repaired = repaired_q;
    assign rsp_failed_valid = rsp_valid && failed_q;
    assign rsp_failed_addr = failed_q ? beat_addr_q : 32'b0;
    assign rsp_port_status = failed_q ? port_status_q : 3'b0;
    assign rsp_elapsed_cycles = elapsed_cycles_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            tag_q <= '0;
            beat_addr_q <= '0;
            end_addr_q <= '0;
            max_cycles_q <= '0;
            elapsed_cycles_q <= '0;
            gap_cycles_q <= '0;
            gap_left_q <= '0;
            max_attempts_q <= '0;
            attempted_q <= '0;
            clean_q <= '0;
            repaired_q <= '0;
            ticket_q <= '0;
            next_ticket_q <= '0;
            pause_q <= 1'b0;
            stop_q <= 1'b0;
            failed_q <= 1'b0;
            status_q <= DONE;
            port_status_q <= '0;
            control_fault <= 1'b0;
            local_protocol_fault_q <= 1'b0;
        end else begin
            if (active) begin
                elapsed_cycles_q <= elapsed_next;
                if (gap_left_q != 0)
                    gap_left_q <= gap_left_q - 1'b1;
                pause_q <= pause_after;
                stop_q <= stop_after;
            end

            if (ctrl_fire && !ctrl_owned)
                control_fault <= 1'b1;
            // The frozen child emits only its booked command's identity. An
            // off-contract result cannot spend the real lease or produce a
            // terminal. Reset both sides together if the true result is lost.
            if (port_rsp_valid && !owed_port)
                local_protocol_fault_q <= 1'b1;

            case (state_q)
                IDLE: begin
                    if (run_fire) begin
                        tag_q <= run_tag;
                        beat_addr_q <= run_start_addr;
                        end_addr_q <= run_end_addr;
                        max_cycles_q <= run_max_cycles;
                        elapsed_cycles_q <= '0;
                        gap_cycles_q <= run_gap_cycles;
                        gap_left_q <= '0;
                        max_attempts_q <= run_max_attempts;
                        attempted_q <= '0;
                        clean_q <= '0;
                        repaired_q <= '0;
                        pause_q <= 1'b0;
                        stop_q <= 1'b0;
                        failed_q <= 1'b0;
                        port_status_q <= '0;
                        if (config_ok) begin
                            state_q <= BOUNDARY;
                        end else begin
                            status_q <= BAD_RUN;
                            state_q <= RESULT;
                        end
                    end
                end
                BOUNDARY: begin
                    // After an actual result, full range completion takes
                    // priority over simultaneous stop/deadline/attempt cap.
                    if (no_more_work) begin
                        status_q <= range_done ? DONE
                                  : (stop_after ? STOPPED
                                      : (deadline_now ? TIME_LIMIT : ATTEMPT_LIMIT));
                        state_q <= RESULT;
                    end else if (reserve_fire) begin
                        ticket_q <= next_ticket_q;
                        next_ticket_q <= next_ticket_q + 1'b1;
                        state_q <= PERMIT_OFFER;
                    end
                end
                PERMIT_OFFER: begin
                    if (permit_fire)
                        state_q <= ARMED;
                end
                ARMED: begin
                    // The permit itself is not a scrub operation. Revoke it
                    // if control changed before offering the actual command.
                    state_q <= (no_more_work || defer_next) ? REVOKE_OFFER : COMMAND_OFFER;
                end
                REVOKE_OFFER: begin
                    if (revoke_fire)
                        state_q <= BOUNDARY;
                end
                COMMAND_OFFER: begin
                    if (cmd_fire) begin
                        attempted_q <= attempted_q + 1'b1;
                        state_q <= WAIT_RESPONSE;
                    end
                end
                WAIT_RESPONSE: begin
                    if (terminal_match) begin
                        if (successful_beat) begin
                            if (port_rsp_status == PORT_CLEAN)
                                clean_q <= clean_q + 1'b1;
                            else
                                repaired_q <= repaired_q + 1'b1;
                            beat_addr_q <= 32'(next_beat_addr);
                            gap_left_q <= gap_cycles_q;
                            state_q <= BOUNDARY;
                        end else begin
                            // Errors take priority over stop and time. Keep
                            // the first unconfirmed address; no implicit retry.
                            failed_q <= 1'b1;
                            port_status_q <= port_rsp_status;
                            if (port_rsp_status == PORT_MEDIA_ERROR) begin
                                status_q <= MEDIA_ERROR;
                            end else begin
                                status_q <= PROTOCOL;
                                local_protocol_fault_q <= 1'b1;
                            end
                            state_q <= RESULT;
                        end
                    end
                end
                RESULT: begin
                    if (rsp_valid && rsp_ready)
                        state_q <= IDLE;
                end
                default: state_q <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        run_fire && !config_ok |=> rsp_valid && rsp_status == BAD_RUN
        && !port_permit_valid && !port_cmd_valid);
    assert property (@(posedge clk) disable iff (reset)
        reserve_fire |-> beat_addr_q[5:0] == '0 && next_beat_addr <= {1'b0, end_addr_q}
        && !foreground_busy && !deadline_now && !stop_after && gap_left_q == 0);
    assert property (@(posedge clk) disable iff (reset)
        !(port_permit_valid && port_cmd_valid));
    assert property (@(posedge clk) disable iff (reset)
        port_permit_valid && !port_permit_ready |=> port_permit_valid
        && $stable({port_permit_enable, ticket_q, port_permit_beat}));
    assert property (@(posedge clk) disable iff (reset)
        state_q == ARMED && (no_more_work || defer_next)
        |=> port_permit_valid && !port_permit_enable && !port_cmd_valid);
    assert property (@(posedge clk) disable iff (reset)
        port_cmd_valid && !port_cmd_ready |=> port_cmd_valid
        && $stable({tag_q, beat_addr_q, ticket_q}));
    assert property (@(posedge clk) disable iff (reset)
        cmd_fire |=> state_q == WAIT_RESPONSE && attempted_q == $past(attempted_q) + 1'b1);
    assert property (@(posedge clk) disable iff (reset)
        terminal_match && successful_beat |=> beat_addr_q == $past(beat_addr_q) + 32'd64
        && gap_left_q == $past(gap_cycles_q));
    assert property (@(posedge clk) disable iff (reset)
        active |-> (COUNT_WIDTH+1)'(clean_q) + (COUNT_WIDTH+1)'(repaired_q)
        <= (COUNT_WIDTH+1)'(attempted_q) && attempted_q <= max_attempts_q);
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
        && $stable({rsp_tag, rsp_status, rsp_next_addr, rsp_attempted, rsp_clean, rsp_repaired,
                    rsp_failed_valid, rsp_failed_addr, rsp_port_status, rsp_elapsed_cycles}));
`endif
endmodule
