// SPDX-License-Identifier: Apache-2.0

// Delay only real Guard and consumer handshakes. The native fixture
// checks actual C3 payments on every edge, including the idle gaps.
task automatic timed_claim(input logic [31:0] schedule);
    error_source();
    c3_history(1, 5);
    repeat (1 + int'(schedule[3:0])) begin
        tick();
        check(!failure_valid && !quarantine && !error_permit && failure_owed == 4'b0101,
              "claim while C3 Guard request stalled");
    end
    c3_history(6, 6);
    repeat (1 + int'(schedule[7:4])) begin
        tick();
        check(!failure_valid && !quarantine && !error_permit && failure_owed == 4'b1101,
              "claim before a C3 fabric return");
    end
    c3_history(7, 10);
    repeat (1 + int'(schedule[11:8])) begin
        tick();
        check(!failure_valid && !error_permit && failure_owed == 4'b0001, "claim before C3 verification paid");
    end
    c3_history(11, 11);
    repeat (1 + int'(schedule[15:12])) begin
        tick();
        check(exact_failure && !cleanup_fault && !error_permit, "loss of the original held diagnosis");
    end
    failure_pay();
    quiet_permission();
    repeat (1 + int'(schedule[19:16])) begin
        tick();
        check(error_cmd_ready && !error_active && cfg_native_take == 0, "uncommanded permission removal");
    end
    accept_error();
endtask

task automatic timed_lanes(input int mode, input logic [31:0] schedule);
    int start_at [2], release_at [2];
    int stagger, start_delay, response_delay, horizon;
    logic [1:0] issued, retired, owed, takes, pays, denied;
    // The independent driver gates are outside the physical adapters.
    // In modes 0 and 1 one head pays before the other request issues.
    start_delay = 1 + int'(schedule[2:0]);
    stagger = 2 + int'(schedule[6:3]);
    response_delay = 1 + int'(schedule[10:7]);
    start_at[0] = start_delay;
    start_at[1] = start_delay;
    if (mode <= 1) begin
        start_at[1-mode] += stagger;
    end
    release_at[0] = start_delay + response_delay;
    release_at[1] = start_delay + response_delay;
    if (mode <= 1) begin
        release_at[mode] = 0;
        release_at[1-mode] += stagger;
    end else if (mode == 2 || mode == 7) begin
        release_at[mode == 2 ? 0 : 1] += stagger;
    end
    denied = mode == 4 ? 2'b01 : mode == 5 ? 2'b10 : 2'b00;
    horizon = start_delay + response_delay + stagger;
    if (denied != 0) begin
        horizon += 129 + int'(schedule[15:11]);
    end
    issued = 0;
    retired = 0;
    error_rsp_ready = mode == 3;
    for (int n = 0; n <= horizon && retired != 3; ++n) begin
        for (int lane = 0; lane < 2; ++lane) begin
            allow_cfg[lane] = n >= start_at[lane];
            cfg_terminal_allow[lane] = !denied[lane] && n >= release_at[lane];
        end
        owed = issued & ~retired;
        takes = allow_cfg & ~issued;
        pays = cfg_terminal_allow & owed;
        #1;
        check(cfg_req_valid == ~issued && cfg_native_take == takes && cfg_native_rsp_valid == owed
              && cfg_native_rsp_take == pays && actual_revoke_paid == pays && !error_rsp_valid
              && {cfg_req_enable,cfg_req_read,cfg_req_write,cfg_req_base,cfg_req_end} === '0,
              "scheduled request or response disagreed with the stock adapters");
        for (int lane = 0; lane < 2; ++lane) begin
            if (!issued[lane]) begin
                check(cfg_req_tag[lane] == EXPECTED_REVOKE[lane*8+:8], "held disable tag changed");
            end
            if (owed[lane]) begin
                check(cfg_native_rsp_tag[lane] == EXPECTED_REVOKE[lane*8+:8] && cfg_native_rsp_status[lane] == 1,
                      "wrong tag or status at the withheld stock head");
            end
        end
        tick();
        issued |= takes;
        retired |= pays;
        check(error_known == 3 && error_booked == issued && error_revoked == retired
              && error_cfg_owed == (issued & ~retired) && error_rsp_valid == (retired == 3)
              && !error_protocol_fault && !failure_fault && error_count == 0,
              "early receipt, missing native payment or fictitious release");
    end
    check(requests[0] == 1 && requests[1] == 1 && payments[0] == int'(!denied[0])
          && payments[1] == int'(!denied[1]) && error_cfg_owed == denied
          && cfg_native_rsp_valid == denied && error_revoked == ~denied && quarantine,
          "independent payments were not conserved at the end of the schedule");
    if (denied != 0) begin
        check(!error_rsp_valid && error_count == 0 && command_count == 1 && failure_count == 1,
              "a denied CFG head synthesized a response");
    end else begin
        error_receipt(3, 3, 3, 0);
        if (mode == 6) begin
            hold_error(129 + int'(schedule[21:16]));
            check(error_count == 0 && error_rsp_valid && error_revoked == 3,
                  "a denied typed receipt synthesized payment");
        end else begin
            if (mode != 3) begin
                hold_error(1 + int'(schedule[21:16]));
            end
            error_rsp_ready = 1;
            tick();
            repeat (129 + int'(schedule[29:22])) begin
                tick();
                check(error_count == 1 && !error_rsp_valid && !error_protocol_fault && quarantine
                      && error_active && error_revoked == 3 && error_cfg_owed == 0 && guard_req_valid == 0
                      && cfg_native_take == 0 && cfg_native_rsp_take == 0 && !error_cmd_ready && !row_fault
                      && !failure_fault && acknowledgements == 0 && paid_reports == 0,
                      "activity after a seeded terminal payment");
            end
            error_rsp_ready = 0;
        end
    end
endtask

task automatic timed_schedules(input int unsigned seed);
    int prior_cases, prior_checks;
    logic [31:0] schedule;
    prior_cases = cases;
    prior_checks = checks;
    schedule = seed;
    for (int mode = 0; mode < 8; ++mode) begin
        // Each new source experiment starts with joint reset, including
        // the two partial drains and the fully held typed receipt.
        schedule = schedule * 32'd1664525 + 32'd1013904223;
        timed_claim(schedule);
        schedule = schedule * 32'd1664525 + 32'd1013904223;
        timed_lanes(mode, schedule);
    end
    fresh();
    check(error_idle && !quarantine && !failure_valid && !row_paid && !row_fault
          && !error_permit && cfg_native_rsp_valid == 0 && cfg_native_take == 0,
          "joint reset failed to clear the seeded transfer");
    $display("SECOND_SOURCE_ERROR_TIMING_PASS seed=%0d cases=%0d checks=%0d", seed, cases - prior_cases,
             checks - prior_checks);
endtask
