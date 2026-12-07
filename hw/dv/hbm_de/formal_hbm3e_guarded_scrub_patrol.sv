// SPDX-License-Identifier: Apache-2.0
//
// Bounded protocol safety for the released patrol and its actual one-use
// scrub port. The only memory abstraction is a one-credit registered guard.
// Its admission and response launch can stall indefinitely. No ECC arithmetic,
// native transport, fairness, eventual result, or equal-tag replay is modeled.
module formal_hbm3e_guarded_scrub_patrol (
    input  wire        clk,
    input  wire        run_valid,
    input  wire [1:0]  run_tag,
    input  wire [31:0] run_start_addr,
    input  wire [31:0] run_end_addr,
    input  wire [1:0]  run_max_attempts,
    input  wire [31:0] run_max_cycles,
    input  wire [15:0] run_gap_cycles,
    input  wire        foreground_busy,
    input  wire        ctrl_valid,
    input  wire [1:0]  ctrl_tag,
    input  wire [1:0]  ctrl_op,
    input  wire        rsp_ready,
    input  wire        allow_guard_admit,
    input  wire        launch_guard_result,
    input  wire [1:0]  guard_result_kind,
    output reg         cover_unused_revoke,
    output reg         cover_stop_drain,
    output reg         cover_done_priority,
    output reg         cover_media_priority,
    output reg         cover_yield_and_pace,
    output reg         cover_attempt_limit
);
    localparam [2:0] DONE = 0, STOPPED = 1, TIME_LIMIT = 2,
                     ATTEMPT_LIMIT = 3, BAD_RUN = 4, MEDIA_ERROR = 5;
    localparam [1:0] PAUSE = 0, RESUME = 1, STOP = 2, SCRUB = 2;
    localparam [31:0] END_OF_MEDIA = 32'd128;

    reg reset = 1'b1;
    always @(posedge clk) reset <= 1'b0;

    wire run_ready, ctrl_ready, rsp_valid, busy, paused, control_fault, protocol_fault;
    wire [1:0] rsp_tag, rsp_attempted, rsp_clean, rsp_repaired;
    wire [2:0] rsp_status, rsp_port_status;
    wire [31:0] rsp_next_addr, rsp_failed_addr, rsp_elapsed_cycles;
    wire rsp_failed_valid;
    wire run_fire = run_valid && run_ready;
    wire ctrl_fire = ctrl_valid && ctrl_ready;
    wire run_result_fire = rsp_valid && rsp_ready;

    wire guard_req_valid, guard_req_ready, guard_req_beat;
    wire [1:0] guard_req_op, guard_req_tag;
    wire [511:0] guard_req_data;
    wire [63:0] guard_req_strobe;
    wire guard_rsp_valid, guard_rsp_ready;
    wire guard_req_fire = guard_req_valid && guard_req_ready;
    wire guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;

    // No response can be present until an earlier real request is accepted
    // and its result has subsequently been registered. Two bits select clean
    // (00), repaired (01) or media error (1x), never correction plus error.
    reg model_pending, model_offered, model_corrected, model_error;
    reg [1:0] model_tag;
    assign guard_req_ready = !reset && !model_pending && allow_guard_admit;
    assign guard_rsp_valid = !reset && model_offered;
    always @(posedge clk) begin
        if (reset) begin
            model_pending <= 1'b0;
            model_offered <= 1'b0;
            model_tag <= '0;
            model_corrected <= 1'b0;
            model_error <= 1'b0;
        end else begin
            if (guard_req_fire) begin
                model_pending <= 1'b1;
                model_tag <= guard_req_tag;
            end
            if (model_pending && !model_offered && launch_guard_result) begin
                model_offered <= 1'b1;
                model_corrected <= !guard_result_kind[1] && guard_result_kind[0];
                model_error <= guard_result_kind[1];
            end
            if (guard_rsp_fire) begin
                model_pending <= 1'b0;
                model_offered <= 1'b0;
            end
        end
    end

    VX_hbm3e_guarded_scrub_patrol #(
        .ADDR_BITS(1), .CLIENT_TAG_BITS(2), .TAG_BITS(2)
    ) dut (
        .clk, .reset, .run_valid, .run_ready, .run_tag, .run_start_addr, .run_end_addr,
        .run_max_attempts, .run_max_cycles, .run_gap_cycles, .foreground_busy,
        .ctrl_valid, .ctrl_ready, .ctrl_tag, .ctrl_op, .busy, .paused,
        .control_fault, .protocol_fault, .rsp_valid, .rsp_ready, .rsp_tag,
        .rsp_status, .rsp_next_addr, .rsp_attempted, .rsp_clean, .rsp_repaired,
        .rsp_failed_valid, .rsp_failed_addr, .rsp_port_status, .rsp_elapsed_cycles,
        .guard_req_valid, .guard_req_ready, .guard_req_op, .guard_req_beat,
        .guard_req_tag, .guard_req_data, .guard_req_strobe,
        .guard_rsp_valid, .guard_rsp_ready, .guard_rsp_op(SCRUB),
        .guard_rsp_tag(model_tag), .guard_rsp_data(512'b0),
        .guard_rsp_corrected(model_corrected), .guard_rsp_error(model_error)
    );

    // These are passive pins of the actual P34 instance, not inferred DUT
    // phases and not test-produced acknowledgments. No source is rewritten.
    wire permit_valid = dut.u_scrub_port.permit_valid;
    wire permit_enable = dut.u_scrub_port.permit_enable;
    wire permit_ready = dut.u_scrub_port.permit_ready;
    wire permit_beat = dut.u_scrub_port.permit_beat;
    wire [7:0] permit_ticket = dut.u_scrub_port.permit_ticket;
    wire grant_fire = permit_valid && permit_ready && permit_enable;
    wire revoke_fire = permit_valid && permit_ready && !permit_enable;
    wire cmd_valid = dut.u_scrub_port.cmd_valid;
    wire cmd_ready = dut.u_scrub_port.cmd_ready;
    wire [7:0] cmd_ticket = dut.u_scrub_port.cmd_ticket;
    wire [1:0] cmd_tag = dut.u_scrub_port.cmd_tag;
    wire [31:0] cmd_addr = dut.u_scrub_port.cmd_addr;
    wire cmd_fire = cmd_valid && cmd_ready;
    wire port_rsp_valid = dut.u_scrub_port.rsp_valid;
    wire port_rsp_ready = dut.u_scrub_port.rsp_ready;
    wire [7:0] port_rsp_ticket = dut.u_scrub_port.rsp_ticket;
    wire [1:0] port_rsp_tag = dut.u_scrub_port.rsp_tag;
    wire [31:0] port_rsp_addr = dut.u_scrub_port.rsp_addr;
    wire [2:0] port_rsp_status = dut.u_scrub_port.rsp_status;
    wire port_rsp_fire = port_rsp_valid && port_rsp_ready;

    // An event ledger. Capture ownership from the outer host accept; count a
    // booked command only at the actual P34 edge, and credit progress only
    // from the older matched abstract guard terminal, not a mirrored status.
    reg live, result_due, failed, unused_grant, command_owed;
    reg remembered_stop, remembered_pause, expected_control_fault;
    reg [1:0] job, attempt_cap, issued, credited_clean, credited_repaired, next_guard_tag;
    reg [7:0] installed_ticket;
    reg installed_beat;
    reg [31:0] origin, stop_addr, cursor, age, budget;
    reg [15:0] gap_setting, gap_left;
    reg [2:0] result_status;
    reg grant_last, grant_due, revoke_due, command_due, expiry_only;
    wire active = live && !result_due;
    wire config_good = run_start_addr[5:0] == 0 && run_end_addr[5:0] == 0
        && run_start_addr < run_end_addr && run_end_addr <= END_OF_MEDIA
        && run_max_attempts != 0 && run_max_cycles != 0 && run_gap_cycles != 0;
    wire ctrl_ours = ctrl_fire && active && ctrl_tag == job && ctrl_op < 2'd3;
    wire stop_decision = remembered_stop || (ctrl_ours && ctrl_op == STOP);
    wire pause_decision = (ctrl_ours && ctrl_op == PAUSE)
        || (remembered_pause && !(ctrl_ours && ctrl_op == RESUME));
    wire [31:0] next_age = (&age) ? age : age + 32'd1;
    wire end_reached = cursor == stop_addr;
    wire time_reached = next_age >= budget;
    wire cap_reached = issued >= attempt_cap;
    wire limit_work = end_reached || stop_decision || time_reached || cap_reached;
    wire defer_work = pause_decision || foreground_busy || gap_left != 0;
    // An earlier permit offer may already be held; it is not an idle boundary.
    wire boundary = active && !unused_grant && !command_owed && !permit_valid;
    wire [32:0] after_beat = {1'b0, cursor} + 33'd64;
    wire [2:0] credited = {1'b0, credited_clean} + {1'b0, credited_repaired};
    wire [2:0] guard_status = model_error ? 3'd4 : (model_corrected ? 3'd1 : 3'd0);

    reg witness_timer_grant, witness_timer_revoke, witness_any_cmd;
    reg witness_req_stall, witness_stop, witness_stop_wait, witness_result_hold;
    reg witness_done_race, witness_media_race, witness_gap, witness_foreground, witness_second;
    wire no_background_offer = !permit_valid && !cmd_valid && !guard_req_valid;
    wire pacing_boundary = boundary && !limit_work && cursor == 64 && credited == 1
        && !pause_decision && no_background_offer;
    wire competing_terminal = guard_rsp_fire && ctrl_ours && ctrl_op == STOP
        && time_reached && cap_reached && origin == 0 && stop_addr == END_OF_MEDIA
        && cursor == 32'd64 && issued == 2 && credited_clean == 1 && credited_repaired == 0;

    always @(posedge clk) begin
        if (reset) begin
            live <= 0;
            result_due <= 0;
            failed <= 0;
            unused_grant <= 0;
            command_owed <= 0;
            remembered_stop <= 0;
            remembered_pause <= 0;
            expected_control_fault <= 0;
            {job, attempt_cap, issued, credited_clean, credited_repaired, next_guard_tag} <= '0;
            {installed_ticket, installed_beat} <= '0;
            {origin, stop_addr, cursor, age, budget, gap_setting, gap_left, result_status} <= '0;
            {grant_last, grant_due, revoke_due, command_due, expiry_only} <= '0;
            {witness_timer_grant, witness_timer_revoke, witness_any_cmd, witness_req_stall, witness_stop,
             witness_stop_wait, witness_result_hold, witness_done_race, witness_media_race,
             witness_gap, witness_foreground, witness_second} <= '0;
            {cover_unused_revoke, cover_stop_drain, cover_done_priority, cover_media_priority,
             cover_yield_and_pace, cover_attempt_limit} <= '0;
        end else begin
            if (!$past(reset)) begin
                // The only assumptions: two actual upstream VALIDs and their
                // payloads obey hold-until-accepted. No DUT output is assumed.
                if ($past(run_valid && !run_ready))
                    hold_run_source: assume (run_valid &&
                        {run_tag, run_start_addr, run_end_addr, run_max_attempts,
                         run_max_cycles, run_gap_cycles} ==
                        $past({run_tag, run_start_addr, run_end_addr, run_max_attempts,
                               run_max_cycles, run_gap_cycles}));
                if ($past(ctrl_valid && !ctrl_ready))
                    hold_ctrl_source: assume (ctrl_valid &&
                        {ctrl_tag, ctrl_op} == $past({ctrl_tag, ctrl_op}));
                if ($past(guard_req_valid && !guard_req_ready))
                    hold_guard_offer: assert (guard_req_valid &&
                        {guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe} ==
                        $past({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
                if ($past(rsp_valid && !rsp_ready))
                    hold_run_result: assert (rsp_valid &&
                        {rsp_tag, rsp_status, rsp_next_addr, rsp_attempted, rsp_clean, rsp_repaired,
                         rsp_failed_valid, rsp_failed_addr, rsp_port_status, rsp_elapsed_cycles} ==
                        $past({rsp_tag, rsp_status, rsp_next_addr, rsp_attempted, rsp_clean, rsp_repaired,
                               rsp_failed_valid, rsp_failed_addr, rsp_port_status, rsp_elapsed_cycles}));
                if (cmd_valid && !revoke_due && !$past(cmd_valid && !cmd_ready))
                    fresh_cmd_is_booked: assert (command_due);
                if (permit_valid && !$past(permit_valid && !permit_ready))
                    fresh_permit_has_decision: assert (permit_enable ? grant_due : revoke_due);
            end

            host_lifetime: assert (run_ready == !live && busy == live && ctrl_ready == active);
            safe_pause_only: assert (paused == (boundary && remembered_pause && !remembered_stop
                && !time_reached && !end_reached && !cap_reached));
            honest_guard_diagnostics: assert (!protocol_fault && control_fault == expected_control_fault);
            independent_attempt_and_cursor: assert ({dut.attempted_q, dut.clean_q, dut.repaired_q,
                dut.beat_addr_q, dut.gap_left_q} == {issued, credited_clean, credited_repaired, cursor, gap_left});
            accepted_commands_accounted: assert ({1'b0, issued} ==
                credited + ((command_owed || failed) ? 3'd1 : 3'd0) && issued <= attempt_cap);
            real_unused_grant: assert (dut.u_scrub_port.permit_live_q == unused_grant);
            permit_not_command: assert (!(permit_valid && cmd_valid));
            if (grant_due)
                fresh_reservation_offers: assert (permit_valid && permit_enable);
            if (revoke_due)
                unused_grant_veto_is_revoke: assert (permit_valid && !permit_enable && !cmd_valid);
            if (command_due)
                unused_grant_can_issue: assert (cmd_valid && !permit_valid);
            if (permit_valid)
                permit_is_owned_idle: assert (active && !command_owed && permit_ready
                    && permit_beat == cursor[6] && (permit_enable != unused_grant));
            if (cmd_valid)
                command_spends_exact_permit: assert (active && unused_grant && !command_owed
                    && cmd_ready && cmd_tag == job && cmd_ticket == installed_ticket && cmd_addr == cursor
                    && cursor[5:0] == 0 && cursor[6] == installed_beat
                    && cursor >= origin && after_beat <= {1'b0, stop_addr} && issued < attempt_cap);
            if (guard_req_valid)
                guard_offer_requires_accepted_cmd: assert (active && command_owed && !model_pending
                    && !unused_grant && guard_req_op == SCRUB && guard_req_tag == next_guard_tag
                    && guard_req_beat == cursor[6] && guard_req_data == 0 && guard_req_strobe == 0);
            if (port_rsp_valid || guard_rsp_valid)
                actual_port_terminal_identity: assert (port_rsp_valid && guard_rsp_valid && model_pending
                    && command_owed && port_rsp_ticket == installed_ticket && port_rsp_tag == job
                    && port_rsp_addr == cursor && port_rsp_status == guard_status
                    && guard_rsp_ready && port_rsp_ready);
            actual_port_terminal_edge: assert (port_rsp_fire == guard_rsp_fire);
            no_orphan_guard_credit: assert (!model_pending || command_owed);

            result_from_ledger: assert (rsp_valid == result_due);
            if (rsp_valid) begin
                result_no_live_media: assert (live && !unused_grant && !command_owed && !model_pending
                    && !permit_valid && !cmd_valid && !guard_req_valid && !run_ready);
                exact_typed_result: assert ({rsp_tag, rsp_status, rsp_next_addr, rsp_attempted,
                    rsp_clean, rsp_repaired, rsp_failed_valid, rsp_failed_addr,
                    rsp_port_status, rsp_elapsed_cycles} == {job, result_status, cursor, issued,
                    credited_clean, credited_repaired, failed, (failed ? cursor : 32'b0),
                    (failed ? 3'd4 : 3'b0), age});
            end

            grant_last <= grant_fire;
            grant_due <= boundary && !(limit_work || defer_work);
            revoke_due <= grant_last && (limit_work || defer_work);
            command_due <= grant_last && !(limit_work || defer_work);
            expiry_only <= grant_last && time_reached && !end_reached
                && !stop_decision && !cap_reached && !defer_work;
            if (active) begin
                age <= next_age;
                if (gap_left != 0)
                    gap_left <= gap_left - 16'd1;
                remembered_stop <= stop_decision;
                remembered_pause <= pause_decision;
            end
            if (ctrl_fire && !ctrl_ours)
                expected_control_fault <= 1'b1;

            if (run_fire) begin
                live <= 1'b1;
                result_due <= !config_good;
                result_status <= BAD_RUN;
                failed <= 0;
                job <= run_tag;
                {origin, stop_addr, cursor} <= {run_start_addr, run_end_addr, run_start_addr};
                {budget, attempt_cap, gap_setting} <= {run_max_cycles, run_max_attempts, run_gap_cycles};
                {age, gap_left, issued, credited_clean, credited_repaired} <= '0;
                {remembered_stop, remembered_pause} <= '0;
                {witness_timer_grant, witness_timer_revoke, witness_any_cmd, witness_req_stall, witness_stop,
                 witness_stop_wait, witness_result_hold, witness_done_race, witness_media_race,
                 witness_gap, witness_foreground, witness_second} <= '0;
            end else if (run_result_fire) begin
                live <= 0;
                result_due <= 0;
            end else if (guard_rsp_fire && model_error) begin
                result_due <= 1'b1;
                failed <= 1'b1;
                result_status <= MEDIA_ERROR;
            end else if (boundary && limit_work) begin
                result_due <= 1'b1;
                if (end_reached) result_status <= DONE;
                else if (stop_decision) result_status <= STOPPED;
                else if (time_reached) result_status <= TIME_LIMIT;
                else result_status <= ATTEMPT_LIMIT;
            end

            if (grant_fire) begin
                unused_grant <= 1'b1;
                installed_ticket <= permit_ticket;
                installed_beat <= permit_beat;
            end
            if (revoke_fire || cmd_fire)
                unused_grant <= 0;
            if (cmd_fire) begin
                command_owed <= 1'b1;
                issued <= issued + 2'd1;
            end
            if (guard_req_fire)
                next_guard_tag <= next_guard_tag + 2'd1;
            if (guard_rsp_fire) begin
                command_owed <= 0;
                if (!model_error) begin
                    cursor <= after_beat[31:0];
                    gap_left <= gap_setting;
                    if (model_corrected) credited_repaired <= credited_repaired + 2'd1;
                    else credited_clean <= credited_clean + 2'd1;
                end
            end

            // Nonvacuity witnesses are independent sticky outputs. They are
            // exercised separately on the same elaborated assumption set.
            if (grant_fire && budget == 3 && next_age == 2)
                witness_timer_grant <= 1'b1;
            if (revoke_fire && witness_timer_grant && expiry_only && next_age == 4)
                witness_timer_revoke <= 1'b1;
            if (cmd_valid || guard_req_valid)
                witness_any_cmd <= 1'b1;
            if (guard_req_valid && !guard_req_ready)
                witness_req_stall <= 1'b1;
            if (ctrl_ours && ctrl_op == STOP && model_pending && !guard_rsp_valid)
                witness_stop <= 1'b1;
            if (witness_stop && model_pending && !guard_rsp_valid && !rsp_valid)
                witness_stop_wait <= 1'b1;
            if (rsp_valid && !rsp_ready)
                witness_result_hold <= 1'b1;
            if (competing_terminal && !model_error && model_corrected)
                witness_done_race <= 1'b1;
            if (competing_terminal && model_error)
                witness_media_race <= 1'b1;
            if (!$past(reset) && no_background_offer) begin
                if ($past(pacing_boundary && gap_left != 0 && !foreground_busy))
                    witness_gap <= 1'b1;
                if ($past(pacing_boundary && gap_left == 0 && foreground_busy && witness_gap))
                    witness_foreground <= 1'b1;
            end
            if (grant_fire && cursor == 64 && !foreground_busy && witness_foreground)
                witness_second <= 1'b1;

            if (rsp_valid && rsp_status == TIME_LIMIT && rsp_attempted == 0
                    && rsp_elapsed_cycles == 5 && witness_timer_revoke && !witness_any_cmd)
                cover_unused_revoke <= 1'b1;
            if (run_result_fire && rsp_status == STOPPED && rsp_attempted == 1
                    && rsp_next_addr == 64 && !rsp_failed_valid && credited == 1
                    && origin == 0 && stop_addr == END_OF_MEDIA && attempt_cap == 1 && age >= budget
                    && witness_req_stall && witness_stop_wait && witness_result_hold)
                cover_stop_drain <= 1'b1;
            if (rsp_valid && rsp_status == DONE && rsp_next_addr == END_OF_MEDIA
                    && rsp_attempted == 2 && rsp_clean == 1 && rsp_repaired == 1 && witness_done_race)
                cover_done_priority <= 1'b1;
            if (rsp_valid && rsp_status == MEDIA_ERROR && rsp_failed_valid && rsp_port_status == 4
                    && rsp_attempted == 2 && rsp_clean == 1 && rsp_repaired == 0
                    && rsp_next_addr == 64 && rsp_failed_addr == 64 && witness_media_race)
                cover_media_priority <= 1'b1;
            if (rsp_valid && rsp_status == DONE && rsp_attempted == 2 && witness_second)
                cover_yield_and_pace <= 1'b1;
            if (rsp_valid && rsp_status == ATTEMPT_LIMIT && rsp_attempted == 1
                    && rsp_next_addr == 64 && credited == 1 && attempt_cap == 1)
                cover_attempt_limit <= 1'b1;
        end
    end
endmodule
