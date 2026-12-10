// SPDX-License-Identifier: Apache-2.0

// Models only the fence's boot and native handshake pins, not the stock
// provisioner, controller, memory, or descriptor pipeline.
module tb_dxa_v2_guarded_cold_source_fence;
    localparam logic [31:0] BOOT_ID = 32'hb407_2301;
    localparam logic [2:0] RD = 3'd2, WR = 3'd3, REFRESH = 3'd4;

    logic clk, reset, phy_platform_ready, fabric_protocol_fault;
    logic boot_start_valid, boot_start_ready;
    logic [31:0] boot_start_id;
    logic boot_rsp_valid, boot_rsp_ready;
    logic [31:0] boot_rsp_id;
    logic [3:0] boot_rsp_status;
    logic [7:0] boot_rsp_committed_beats, boot_rsp_verified_beats;
    logic boot_rsp_fault_addr_valid, boot_mount_fire;
    logic boot_mounted, boot_guard_active, boot_quarantined;
    logic [1:0] phy_cmd_valid, phy_cmd_ready, phy_cpl_valid, phy_cpl_ready;
    logic [2:0] phy_cmd_op [2];
    logic [5:0] phy_cmd_token [2], phy_cpl_token [2];
    wire [1:0] phy_witness_fault;
    wire native_debt_clear, source_prepared, source_open, protocol_fault;

    wire source_use_take=1'b0,retire_valid=1'b0,retire_job_paid=1'b0,retire_client_idle=1'b0,retire_rsp_ready=1'b0;
    wire [31:0] source_use_epoch=32'b0,retire_boot_id=32'b0,retire_epoch=32'b0;
    wire retire_ready,retire_rsp_valid;
    wire [31:0] retire_rsp_boot_id,retire_rsp_epoch;
    wire unused_retire=&{1'b0,retire_ready,retire_rsp_valid,retire_rsp_boot_id,retire_rsp_epoch};
    VX_dxa_v2_guarded_cold_source_fence dut (.*);

    int checks, cycles, scenarios;
    int started, reports_paid, mounts_paid, commands_paid, completions_paid;

    task automatic check(input logic condition, input string what);
        ++checks;
        if (condition !== 1'b1)
            $fatal(1, "P149 cold source fence cycle %0d: %s", cycles, what);
    endtask

    task automatic tick();
        #2;
        if (!reset) begin
            started += int'(boot_start_valid && boot_start_ready);
            reports_paid += int'(boot_rsp_valid && boot_rsp_ready);
            mounts_paid += int'(boot_mount_fire);
            for (int lane = 0; lane < 2; ++lane) begin
                commands_paid += int'(phy_cmd_valid[lane] && phy_cmd_ready[lane]
                    && (phy_cmd_op[lane] == RD || phy_cmd_op[lane] == WR));
                completions_paid += int'(phy_cpl_valid[lane] && phy_cpl_ready[lane]);
            end
        end
        clk = 1'b1;
        #2;
        clk = 1'b0;
        ++cycles;
    endtask

    task automatic clear_phy_offers();
        phy_cmd_valid = '0;
        phy_cmd_ready = '0;
        phy_cpl_valid = '0;
        phy_cpl_ready = '1;
    endtask

    task automatic reset_case();
        ++scenarios;
        reset = 1'b1;
        phy_platform_ready = 1'b0;
        fabric_protocol_fault = 1'b0;
        boot_start_valid = 1'b0;
        boot_start_ready = 1'b0;
        boot_start_id = BOOT_ID;
        boot_rsp_valid = 1'b0;
        boot_rsp_ready = 1'b0;
        boot_rsp_id = BOOT_ID;
        boot_rsp_status = '0;
        boot_rsp_committed_beats = '0;
        boot_rsp_verified_beats = '0;
        boot_rsp_fault_addr_valid = 1'b0;
        boot_mount_fire = 1'b0;
        boot_mounted = 1'b0;
        boot_guard_active = 1'b0;
        boot_quarantined = 1'b0;
        phy_cmd_op = '{default:'0};
        phy_cmd_token = '{default:'0};
        phy_cpl_token = '{default:'0};
        clear_phy_offers();
        started = 0;
        reports_paid = 0;
        mounts_paid = 0;
        commands_paid = 0;
        completions_paid = 0;
        tick();
        check(!source_prepared && !source_open && !native_debt_clear && !protocol_fault,
            "reset may not publish preparation or live debt-clear");
        reset = 1'b0;
        #1;
        check(native_debt_clear && !source_prepared && !source_open && !protocol_fault,
            "cold platform wait is not an error or a publication");
    endtask

    task automatic start_boot();
        phy_platform_ready = 1'b1;
        boot_start_valid = 1'b1;
        tick();
        check(started == 0 && !source_open, "merely offered boot start");
        boot_start_ready = 1'b1;
        tick();
        boot_start_valid = 1'b0;
        boot_start_ready = 1'b0;
        boot_guard_active = 1'b1;
        #1;
        check(started == 1 && !protocol_fault && !source_prepared && !source_open,
            "original boot start must actually transfer");
    endtask

    task automatic mode_cas(input bit lane, input logic [2:0] op, input logic [5:0] token);
        phy_cmd_op[lane] = op;
        phy_cmd_token[lane] = token;
        phy_cmd_valid[lane] = 1'b1;
        phy_cmd_ready[lane] = 1'b1;
    endtask

    task automatic mode_cpl(input bit lane, input logic [5:0] token);
        phy_cpl_token[lane] = token;
        phy_cpl_valid[lane] = 1'b1;
    endtask

    task automatic serial_cas(input bit lane, input logic [2:0] op, input logic [5:0] token);
        clear_phy_offers();
        mode_cas(lane, op, token);
        #1;
        check(!native_debt_clear && phy_witness_fault == 2'b00, "new genuine CAS takes current clearance");
        tick();
        clear_phy_offers();
        #1;
        check(!native_debt_clear, "native accepted CAS owes its full token");
        mode_cpl(lane, token);
        #1;
        check(!native_debt_clear && phy_witness_fault == 2'b00, "older accepted echo before its pay edge");
        tick();
        clear_phy_offers();
        #1;
        check(native_debt_clear && phy_witness_fault == 2'b00, "correct actual echo clears only after pay");
    endtask

    task automatic stage_ok();
        // The controlled boot producer models three serialized WR/RD pairs.
        // This earlier witness traffic is not a memory-data comparison.
        serial_cas(1, WR, 6'h08);
        serial_cas(1, RD, 6'h10);
        serial_cas(0, WR, 6'h08);
        serial_cas(0, RD, 6'h10);
        serial_cas(1, WR, 6'h18);
        serial_cas(1, RD, 6'h20);
        boot_guard_active = 1'b0;
        boot_rsp_valid = 1'b1;
        boot_rsp_status = 4'd0;
        boot_rsp_committed_beats = 8'd3;
        boot_rsp_verified_beats = 8'd3;
        repeat (2) begin
            tick();
            check(commands_paid == 6 && completions_paid == 6 && reports_paid == 0
                && mounts_paid == 0 && native_debt_clear && !source_prepared
                && !source_open && !protocol_fault, "held exact 3/3 OK must not open admission");
        end
    endtask

    task automatic pay_ok();
        boot_rsp_ready = 1'b1;
        boot_mount_fire = 1'b1;
        #1;
        check(!source_prepared && !source_open && !protocol_fault,
            "genuine boot pay and mount pulse is not the source certificate edge");
        tick();
        boot_rsp_valid = 1'b0;
        boot_rsp_ready = 1'b0;
        boot_mount_fire = 1'b0;
        boot_mounted = 1'b1;
        #1;
        check(reports_paid == 1 && mounts_paid == 1 && !source_prepared && !source_open
              && !protocol_fault, "earlier paid boot still waits a later clean mounted edge");
    endtask

    task automatic healthy_then_lost();
        reset_case();
        start_boot();
        stage_ok();
        pay_ok();
        tick();
        check(source_prepared && source_open && native_debt_clear && !protocol_fault,
            "later sampled healthy and debt-free mount certifies prepared source");
        mode_cas(0, RD, 6'h18);
        #1;
        check(source_open && !native_debt_clear, "normal later data work does not retract certificate");
        tick();
        clear_phy_offers();
        fabric_protocol_fault = 1'b1;
        mode_cpl(0, 6'h18);
        #1;
        check(source_prepared && !source_open && !native_debt_clear && protocol_fault
            && phy_witness_fault == 2'b00, "late raw transport blocks fresh work but true echo is valid");
        tick();
        clear_phy_offers();
        fabric_protocol_fault = 1'b0;
        #1;
        check(native_debt_clear && source_prepared && !source_open && protocol_fault
            && commands_paid == 7 && completions_paid == 7, "paid old debt and retained closed history");
    endtask

    task automatic simultaneous_and_stalled();
        reset_case();
        mode_cas(0, WR, 6'h09);
        phy_cmd_ready[0] = 1'b0;
        repeat (2) begin
            tick();
            check(native_debt_clear && commands_paid == 0 && !protocol_fault,
                "stalled command offer does not book a native slot");
        end
        phy_cmd_ready[0] = 1'b1;
        tick();
        check(!native_debt_clear && commands_paid == 1, "same immutable offer now really accepted");
        // Both physical lanes reuse a numeric token independently. Lane 0
        // closes an old slot and books a new one; lane 1 pays new on issue.
        mode_cas(0, RD, 6'h12);
        mode_cpl(0, 6'h09);
        mode_cas(1, WR, 6'h12);
        mode_cpl(1, 6'h12);
        #1;
        check(!native_debt_clear && !protocol_fault, "legal same-edge old and new exact handshakes");
        tick();
        clear_phy_offers();
        mode_cpl(0, 6'h12);
        phy_cpl_ready[0] = 1'b0;
        tick();
        check(commands_paid == 3 && completions_paid == 2 && !native_debt_clear && !protocol_fault,
            "unpaid completion cannot spend the remaining lane 0 slot");
        phy_cpl_ready[0] = 1'b1;
        tick();
        clear_phy_offers();
        mode_cas(0, REFRESH, 6'h12);
        #1;
        check(native_debt_clear && !protocol_fault && completions_paid == 3,
            "old+new overlap paid; refresh has no data obligation");
        tick();
        check(native_debt_clear && commands_paid == 3 && !protocol_fault && !source_open,
            "refresh acceptance is not CAS credit or boot proof");
    endtask

    task automatic paid_media_failure();
        reset_case();
        start_boot();
        serial_cas(1, WR, 6'h08);
        serial_cas(1, RD, 6'h10);
        serial_cas(0, WR, 6'h08);
        // The original producer models the matched WRITE failure. The
        // fence only sees the exact physical echo and typed boot result.
        boot_guard_active = 1'b0;
        boot_quarantined = 1'b1;
        boot_rsp_valid = 1'b1;
        boot_rsp_status = 4'd2;
        boot_rsp_committed_beats = 8'd1;
        boot_rsp_verified_beats = 8'd1;
        boot_rsp_fault_addr_valid = 1'b1;
        tick();
        check(!source_prepared && !source_open && !protocol_fault && reports_paid == 0,
            "ordinary held typed WRITE failure is not an ownership diagnostic");
        boot_rsp_ready = 1'b1;
        tick();
        boot_rsp_valid = 1'b0;
        #1;
        check(reports_paid == 1 && mounts_paid == 0 && native_debt_clear
            && !protocol_fault && !source_prepared && !source_open && commands_paid == 3
            && completions_paid == 3, "paid matched media failure leaves source closed");
    endtask

    task automatic orphan_during_held_report();
        reset_case();
        start_boot();
        stage_ok();
        mode_cpl(1, 6'h3f);
        phy_cpl_ready[1] = 1'b0;
        tick();
        check(phy_witness_fault == 2'b00 && reports_paid == 0 && completions_paid == 6,
            "unaccepted foreign offer has not paid a completion");
        phy_cpl_ready[1] = 1'b1;
        boot_quarantined = 1'b1;
        #1;
        check(phy_witness_fault == 2'b10 && protocol_fault && native_debt_clear
            && !source_prepared && !source_open, "actual unowned accepted echo faults before sticky state");
        tick();
        clear_phy_offers();
        boot_rsp_ready = 1'b1;
        check(boot_rsp_valid && boot_rsp_id == BOOT_ID && boot_rsp_status == 4'd0
            && boot_rsp_committed_beats == 8'd3 && boot_rsp_verified_beats == 8'd3
            && !boot_rsp_fault_addr_valid && !boot_mount_fire, "earlier exact held tuple pays unchanged");
        tick();
        boot_rsp_valid = 1'b0;
        #1;
        check(reports_paid == 1 && mounts_paid == 0 && completions_paid == 7
            && phy_witness_fault == 2'b10 && protocol_fault && !source_open && !source_prepared,
            "held receipt can pay after fault but grants no source authority");
    endtask

    task automatic stale_full_token();
        reset_case();
        mode_cas(0, RD, 6'h11);
        mode_cas(1, RD, 6'h11);
        tick();
        clear_phy_offers();
        mode_cpl(0, 6'h19);
        mode_cpl(1, 6'h11);
        #1;
        check(phy_witness_fault == 2'b01 && !native_debt_clear,
            "same-slot wrong generation does not match; healthy lane has its own echo");
        tick();
        clear_phy_offers();
        #1;
        check(!native_debt_clear && phy_witness_fault == 2'b01 && completions_paid == 2,
            "two physical completions paid but only the authentic lane debt cleared");
        mode_cpl(0, 6'h11);
        tick();
        clear_phy_offers();
        #1;
        check(native_debt_clear && phy_witness_fault == 2'b01 && commands_paid == 2
            && completions_paid == 3 && protocol_fault && !source_prepared && !source_open,
            "later authentic original token settles even with sticky fault");
    endtask

    task automatic debt_on_certificate_edge();
        reset_case();
        start_boot();
        stage_ok();
        pay_ok();
        mode_cas(0, RD, 6'h18);
        mode_cpl(0, 6'h18);
        #1;
        check(!native_debt_clear && !source_open && !source_prepared
            && phy_witness_fault == 2'b00 && protocol_fault,
            "even a legal immediate CAS pay is not an empty certificate edge");
        tick();
        clear_phy_offers();
        #1;
        check(native_debt_clear && !source_open && !source_prepared && protocol_fault
            && commands_paid == 7 && completions_paid == 7,
            "conflicted check does not silently requalify at a later edge");
    endtask

    initial begin
        clk = 1'b0;
        checks = 0;
        cycles = 0;
        scenarios = 0;
        healthy_then_lost();
        simultaneous_and_stalled();
        paid_media_failure();
        orphan_during_held_report();
        stale_full_token();
        debt_on_certificate_edge();
        $display("PASS p149_guarded_cold_source_fence_boundary scenarios=%0d checks=%0d cycles=%0d",
            scenarios, checks, cycles);
        $finish;
    end
endmodule
