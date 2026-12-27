// SPDX-License-Identifier: Apache-2.0

// Directed checks at the owner's accepted-event boundary. Delays between
// distinct events vary by seed. The two-state run excludes X/Z stimuli.
module tb_second_read_failure #(
    parameter bit ENABLE_FAILURE = 1'b1
);
    logic clk, reset, independent_fault;
    logic source_fence_valid, data_quiet;
    logic [31:0] source_fence_epoch, source_fence_prepare;
    logic [7:0] source_fence_tag;
    logic [1:0] source_installed, source_revoked, source_cfg_owed, source_guard_owed;
    logic lease_live, write_grant_live, host_valid, reuse_witness;
    logic [31:0] lease_epoch, lease_prepare, write_grant_epoch;
    logic [63:0] write_grant_base, write_grant_end;
    logic write_pay, write_paid;
    logic [31:0] write_epoch, write_prepare;
    logic [7:0] write_desc, write_tag;
    logic [63:0] write_destination;
    logic [1:0] write_status;
    logic [2:0] write_window_status;
    logic cmd_take, cmd_enable;
    logic [31:0] cmd_epoch, cmd_prepare;
    logic [7:0] cmd_desc, cmd_write_tag, cmd_read_tag;
    logic cfg_take, cfg_enable, cfg_allow_read, cfg_allow_write, cfg_pay;
    logic [31:0] cfg_base, cfg_end;
    logic [7:0] cfg_tag, cfg_rsp_tag;
    logic [1:0] cfg_rsp_status;
    logic read_take, read_pay, guard_take, guard_pay;
    logic [1:0] read_op, read_rsp_op, guard_op, guard_rsp_op;
    logic [24:0] read_beat, guard_beat;
    logic [7:0] read_tag, read_rsp_tag, guard_tag, guard_rsp_tag;
    logic guard_rsp_error, guard_rsp_corrected, guard_rsp_zero;
    logic read_rsp_error, read_rsp_corrected, read_rsp_zero;
    logic [2:0] read_rsp_status;
    logic verify_pay;
    logic [31:0] verify_epoch, verify_prepare;
    logic [7:0] verify_desc, verify_write_tag, verify_read_tag;
    logic [63:0] verify_destination;
    logic [1:0] verify_status;
    logic verify_install_paid, verify_read_paid, verify_revoke_paid;
    logic [2:0] verify_read_status;
    logic verify_corrected, verify_empty, verify_full;
    logic rsp_ready;
    wire [3:0] verify_owed, rsp_verify_owed;
    wire quarantined, protocol_fault, rsp_valid;
    wire [31:0] rsp_epoch, rsp_prepare;
    wire [7:0] rsp_source_tag, rsp_desc, rsp_write_tag, rsp_read_tag;
    wire [63:0] rsp_destination;
    wire [1:0] rsp_op, rsp_installed, rsp_revoked, rsp_cfg_owed, rsp_guard_owed;
    wire [2:0] rsp_read_status;
    wire rsp_data_fenced, rsp_read_revoked, rsp_write_grant_live, rsp_host_visible;
    wire rsp_tmem_live, rsp_reuse, rsp_reset_required, rsp_ownership_known, rsp_cleanup_fault;
    wire [185:0] payload = {rsp_epoch,rsp_prepare,rsp_source_tag,rsp_desc,rsp_write_tag,rsp_read_tag,
        rsp_destination,rsp_op,rsp_read_status,rsp_installed,rsp_revoked,rsp_cfg_owed,rsp_guard_owed,
        rsp_verify_owed,rsp_data_fenced,rsp_read_revoked,rsp_write_grant_live,rsp_host_visible,
        rsp_tmem_live,rsp_reuse,rsp_reset_required,rsp_ownership_known,rsp_cleanup_fault};
    wire idle = {verify_owed,quarantined,protocol_fault,rsp_valid,payload} === '0;
    wire source_revoke_take = 1'b0;
    wire source_revoke_active = 1'b0;
    wire [1:0] source_revoke_known = '0;
    wire source_revoke_permit;
    wire [31:0] source_revoke_epoch, source_revoke_prepare;
    wire [7:0] source_revoke_tag;
    wire [2:0] source_revoke_status;
    wire source_revoke_fault_sample;

    VX_dxa_v2_second_read_failure_owner #(
        .ENABLE_FAILURE (ENABLE_FAILURE)
    ) dut (
        .*
    );

    int unsigned seed, rng, cases, payments, checks;
    logic [185:0] stalled;
    logic [31:0] generation;
    logic [7:0] active_source;
    logic disabled;
    always #5 clk = !clk;
    always @(posedge clk) begin
        if (reset === 1'b1) begin
            payments <= 0;
        end else if (reset === 1'b0 && rsp_valid === 1'b1 && rsp_ready === 1'b1) begin
            payments <= payments + 1;
        end
    end

    task automatic check(input logic ok, input string what);
        checks = checks + 1;
        if (ok !== 1'b1) begin
            $fatal(1, "case %0d / check %0d / seed %0d: %s", cases, checks, seed, what);
        end
    endtask

    task automatic tick;
        @(posedge clk);
        #1;
        if ((!ENABLE_FAILURE || disabled) && !idle) begin
            $fatal(1, "inactive failure owner drove an output");
        end
        if ({source_revoke_permit,source_revoke_epoch,source_revoke_prepare,
             source_revoke_tag,source_revoke_status,source_revoke_fault_sample} !== '0) begin
            $fatal(1, "disabled source revoke permission leaked");
        end
    endtask

    task automatic gap;
        rng = rng * 32'd1664525 + 32'd1013904223;
        repeat (int'(rng[31:30])) begin
            tick();
        end
    endtask

    task automatic quiet;
        {write_pay,cmd_take,cfg_take,cfg_pay,read_take,guard_take,guard_pay,read_pay,verify_pay} = '0;
    endtask

    task automatic fresh;
        cases = cases + 1;
        generation = 32'h1a000000 + cases;
        active_source = 8'hb0 ^ cases[7:0];
        quiet();
        reset = 1;
        disabled = 0;
        independent_fault = 0;
        source_fence_valid = 1;
        source_fence_epoch = generation;
        source_fence_prepare = 32'h305;
        source_fence_tag = active_source;
        source_installed = 3;
        source_revoked = 0;
        source_cfg_owed = 0;
        source_guard_owed = 0;
        data_quiet = 1;
        lease_live = 1;
        lease_epoch = generation;
        lease_prepare = source_fence_prepare;
        write_grant_live = 1;
        write_grant_epoch = generation;
        write_grant_base = 64'h340;
        write_grant_end = 64'h380;
        host_valid = 0;
        reuse_witness = 0;
        write_epoch = generation;
        write_prepare = lease_prepare;
        write_desc = 8'ha7;
        write_tag = 8'h36;
        write_destination = write_grant_base;
        write_status = 0;
        write_paid = 1;
        write_window_status = 0;
        cmd_enable = 1;
        cmd_epoch = generation;
        cmd_prepare = lease_prepare;
        cmd_desc = write_desc;
        cmd_write_tag = write_tag;
        cmd_read_tag = 8'h55;
        cfg_enable = 1;
        cfg_allow_read = 1;
        cfg_allow_write = 0;
        cfg_base = 32'h340;
        cfg_end = 32'h380;
        cfg_tag = cmd_read_tag ^ 8'h40;
        cfg_rsp_tag = cfg_tag;
        cfg_rsp_status = 0;
        read_op = 0;
        read_beat = 13;
        read_tag = cmd_read_tag;
        guard_op = 0;
        guard_beat = read_beat;
        guard_tag = 8'hd3;
        guard_rsp_tag = guard_tag;
        guard_rsp_op = 0;
        guard_rsp_error = 1;
        guard_rsp_corrected = 0;
        guard_rsp_zero = 1;
        read_rsp_op = 0;
        read_rsp_tag = read_tag;
        read_rsp_error = 1;
        read_rsp_corrected = 0;
        read_rsp_zero = 1;
        read_rsp_status = 5;
        verify_epoch = generation;
        verify_prepare = lease_prepare;
        verify_desc = write_desc;
        verify_write_tag = write_tag;
        verify_read_tag = read_tag;
        verify_destination = write_grant_base;
        verify_status = 1;
        verify_install_paid = 1;
        verify_read_paid = 1;
        verify_revoke_paid = 1;
        verify_read_status = 5;
        verify_corrected = 0;
        verify_empty = 1;
        verify_full = 0;
        rsp_ready = 0;
        tick();
        reset = 0;
        #1;
        check(idle && payments == 0, "coordinated reset clears all obligations");
        gap();
    endtask

    task automatic step(input int event_id);
        gap();
        case (event_id)
            0: write_pay = 1;
            1: cmd_take = 1;
            2, 8: cfg_take = 1;
            3, 9: cfg_pay = 1;
            4: read_take = 1;
            5: guard_take = 1;
            6: guard_pay = 1;
            7: read_pay = 1;
            10: verify_pay = 1;
            default: $fatal(1, "bad stimulus event");
        endcase
        tick();
        quiet();
        if (event_id == 1) begin
            cmd_enable = 0;
        end
        if (event_id == 7) begin
            cfg_enable = 0;
            cfg_allow_read = 0;
            cfg_base = 0;
            cfg_end = 0;
            cfg_tag = cmd_read_tag ^ 8'h20;
            cfg_rsp_tag = cfg_tag;
            cfg_rsp_status = 1;
        end
    endtask

    task automatic advance(input int first, input int last);
        for (int event_id = first; event_id <= last; ++event_id) begin
            step(event_id);
        end
    endtask

    task automatic response_ok(input logic collateral);
        check(rsp_valid && quarantined && verify_owed == 0 && rsp_verify_owed == 0
              && rsp_reset_required && !rsp_reuse && rsp_cleanup_fault == collateral,
              "exactly one reset-only notification after payment");
        check({rsp_epoch,rsp_prepare,rsp_source_tag,rsp_desc,rsp_write_tag,rsp_read_tag}
                === {generation,32'h305,active_source,8'ha7,8'h36,8'h55}
              && {rsp_destination,rsp_op,rsp_read_status} === {64'h340,2'd0,3'd5},
              "captured WRITE, read, source identity and original media status");
    endtask

    task automatic stalled_for(input int cycles);
        stalled = payload;
        repeat (cycles) begin
            tick();
            if (rsp_valid !== 1'b1 || payload !== stalled || payments != 0) begin
                $fatal(1, "held failure terminal changed before READY");
            end
        end
    endtask

    task automatic consume;
        rsp_ready = 1;
        tick();
        check(!rsp_valid && payload === '0 && quarantined && payments == 1,
              "consumer payment removes terminal without releasing quarantine");
        repeat (64) begin
            tick();
            if (rsp_valid !== 1'b0 || quarantined !== 1'b1 || payments != 1) begin
                $fatal(1, "late repeated payment or early release");
            end
        end
    endtask

    task automatic denied(input logic [3:0] debt, input logic fenced);
        repeat (128) begin
            tick();
            if ({verify_owed,quarantined,rsp_valid} !== {debt,fenced,1'b0} || payments != 0) begin
                $fatal(1, "denied response lost debt or created a terminal");
            end
        end
        check(!protocol_fault, "denial alone is not a protocol fault");
    endtask

    task automatic poisoned(input logic [3:0] debt, input logic fenced);
        check(protocol_fault && !rsp_valid && verify_owed == debt && quarantined == fenced,
              "wrong identity cannot pay an accepted transaction");
        rsp_ready = 1;
        repeat (4) begin
            tick();
        end
        check(!rsp_valid && payments == 0 && protocol_fault && verify_owed == debt,
              "malformed head must not become a fresh payment");
    endtask

    task automatic wrong_booking;
        for (int i = 0; i < 12; ++i) begin
            fresh();
            case (i)
                0: cmd_epoch = cmd_epoch - 1;
                1: cmd_prepare = cmd_prepare + 1;
                2: cmd_desc = cmd_desc ^ 8'h80;
                3: cmd_write_tag = cmd_write_tag ^ 8'h80;
                4: cmd_read_tag = cmd_write_tag ^ 8'h80;
                5: source_fence_valid = 0;
                6: source_installed = 1;
                7: lease_prepare = lease_prepare - 1;
                8: write_grant_base = 64'h300;
                9: write_window_status = 5;
                10: write_paid = 0;
                11: write_destination = 64'h300;
                default: $fatal(1, "bad booking scenario");
            endcase
            advance(0,10);
            poisoned(0,0);
        end
    endtask

    task automatic wrong_verify;
        for (int i = 0; i < 13; ++i) begin
            fresh();
            advance(0,9);
            case (i)
                0: verify_epoch = verify_epoch - 1;
                1: verify_prepare = verify_prepare ^ 1;
                2: verify_desc = verify_desc ^ 8'h80;
                3: verify_write_tag = verify_write_tag ^ 8'h80;
                4: verify_read_tag = verify_read_tag ^ 8'h80;
                5: verify_destination = 64'h300;
                6: verify_status = 0;
                7: verify_read_status = 0;
                8: verify_corrected = 1;
                9: verify_install_paid = 0;
                10: verify_read_paid = 0;
                11: verify_revoke_paid = 0;
                12: verify_empty = 0;
                default: $fatal(1, "bad verification scenario");
            endcase
            step(10);
            poisoned(1,1);
            // A fresh-looking success receipt cannot repair a damaged stream.
            verify_status = 0;
            verify_read_status = 0;
            verify_full = 1;
            verify_empty = 0;
            step(10);
            poisoned(1,1);
        end
    endtask

    task automatic adversarial;
        wrong_booking();
        wrong_verify();

        fresh(); advance(0,1); cfg_allow_write = 1; advance(2,10); poisoned(1,0);
        fresh(); advance(0,2); cfg_rsp_tag = cfg_tag ^ 8'h80; advance(3,10); poisoned(3,0);
        fresh(); advance(0,3); read_beat = 12; advance(4,10); poisoned(1,0);
        fresh(); advance(0,4); guard_op = 1; advance(5,10); poisoned(5,0);

        fresh(); advance(0,5); guard_rsp_tag = guard_tag ^ 8'h80; step(6);
        guard_rsp_tag = guard_tag; advance(6,10); poisoned(13,0);
        fresh(); advance(0,5); guard_rsp_tag = guard_tag ^ 8'h01; advance(6,10); poisoned(13,0);
        fresh(); advance(0,5); guard_rsp_zero = 0; advance(6,10); poisoned(13,0);
        fresh(); advance(0,5); guard_rsp_error = 0; advance(6,10); poisoned(5,0);
        fresh(); advance(0,6); step(6);
        check(protocol_fault && verify_owed == 5 && quarantined && !rsp_valid,
              "duplicate Guard return faults without discharging any client or public debt");
        advance(7,10);
        response_ok(1);
        stalled_for(11);
        consume();
        fresh(); advance(0,6); read_rsp_error = 0; advance(7,10); poisoned(5,1);
        fresh(); advance(0,6); read_rsp_tag = read_tag ^ 8'h80; advance(7,10); poisoned(5,1);
        fresh(); advance(0,6); read_rsp_corrected = 1; advance(7,10); poisoned(5,1);
        fresh(); advance(0,6); read_rsp_status = 6; advance(7,10); poisoned(5,1);
        fresh(); advance(0,7); cfg_base = 32'h340; advance(8,10); poisoned(1,1);
        fresh(); advance(0,8); cfg_rsp_status = 0; advance(9,10); poisoned(3,1);
        fresh(); advance(0,8); cfg_rsp_tag = cfg_tag ^ 8'h80; advance(9,10); poisoned(3,1);
        fresh(); advance(0,8); verify_pay = 1; cfg_pay = 1; tick(); quiet(); poisoned(3,1);
    endtask

    task automatic changed_scope;
        // Restore the original values before public verification. An
        // observation on the final edge alone cannot catch this damage.
        for (int i = 0; i < 10; ++i) begin
            fresh();
            advance(0,6);
            case (i)
                0: source_installed = 2'b01;
                1: source_revoked = 2'b10;
                2: source_cfg_owed = 2'b10;
                3: source_guard_owed = 2'b01;
                4: source_fence_epoch = generation - 1;
                5: source_fence_prepare = lease_prepare + 1;
                6: source_fence_tag = active_source ^ 8'h80;
                7: write_grant_end = 64'h3c0;
                8: lease_epoch = generation + 1;
                9: reuse_witness = 1;
                default: $fatal(1, "bad scope scenario");
            endcase
            tick();
            check(protocol_fault && quarantined && !rsp_valid && verify_owed == 5,
                  "lost ownership must be sticky during real lower debt");
            {source_installed,source_revoked,source_cfg_owed,source_guard_owed} = 8'hc0;
            {source_fence_epoch,source_fence_prepare,source_fence_tag} = {generation,lease_prepare,active_source};
            write_grant_end = 64'h380;
            lease_epoch = generation;
            reuse_witness = 0;
            advance(7,10);
            response_ok(1);
            check(!rsp_ownership_known && protocol_fault,
                  "a later clean snapshot cannot repair broken ownership history");
            consume();
        end

        fresh();
        advance(0,5);
        source_fence_valid = 0;
        data_quiet = 0;
        repeat (4) begin
            tick();
        end
        check(!protocol_fault && verify_owed == 13 && !quarantined,
              "the shared PHY may still be busy with the real C3 read");
        source_fence_valid = 1;
        data_quiet = 1;
        advance(6,10);
        response_ok(0);
        consume();
    endtask

    task automatic exercise;
        fresh();
        advance(0,5);
        denied(13,0);
        // An unreturned native read owns its tag until coordinated reset.
        fresh();
        advance(0,6);
        denied(5,1);
        fresh();
        advance(0,8);
        denied(3,1);
        fresh();
        advance(0,9);
        denied(1,1);
        step(10);
        response_ok(0);
        check(rsp_ownership_known && rsp_data_fenced && rsp_read_revoked && rsp_write_grant_live
              && !rsp_host_visible && rsp_tmem_live && !protocol_fault
              && {rsp_installed,rsp_revoked,rsp_cfg_owed,rsp_guard_owed} === 8'hc0,
              "retained native permissions and TMEM are distinct from outstanding read debt");
        stalled_for(11);
        consume();
        step(10);
        check(protocol_fault && payments == 1 && !rsp_valid && quarantined,
              "duplicate verify payment cannot produce another notification");

        fresh();
        rsp_ready = 1;
        advance(0,10);
        response_ok(0);
        check(payments == 0, "READY before VALID is not a payment");
        consume();

        fresh();
        advance(0,10);
        response_ok(0);
        stalled_for(128);
        check(payments == 0 && rsp_valid && quarantined,
              "bounded terminal timeout leaves a real unconsumed packet");
        reset = 1;
        rsp_ready = 1;
        tick();
        check(idle && payments == 0, "coordinated reset is not consumption");
        reset = 0;
        step(10);
        check(idle && payments == 0, "stale response after reset cannot manufacture a terminal");

        fresh();
        advance(0,8);
        independent_fault = 1;
        verify_status = 3;
        advance(9,10);
        response_ok(1);
        check(protocol_fault && rsp_read_revoked, "cleanup fault preserves matched media failure");
        stalled_for(7);
        consume();

        fresh();
        advance(0,10);
        response_ok(0);
        stalled = payload;
        independent_fault = 1;
        host_valid = 1;
        lease_live = 0;
        source_installed = 1;
        source_revoked = 1;
        source_cfg_owed = 2;
        tick();
        check(protocol_fault && rsp_valid && payload === stalled,
              "independent fault while held cannot rewrite the captured report");
        stalled_for(5);
        consume();

        fresh(); advance(0,9);
        source_cfg_owed = 2; source_revoked = 1; source_guard_owed = 1;
        step(10);
        response_ok(1);
        check(!rsp_ownership_known && !rsp_data_fenced && rsp_installed == 3 && rsp_revoked == 1
              && rsp_cfg_owed == 2 && rsp_guard_owed == 1,
              "one-sided permission evidence and unresolved masks stay distinct");
        consume();

        fresh(); advance(0,9);
        host_valid = 1; write_grant_live = 0; lease_live = 0; reuse_witness = 1;
        step(10);
        response_ok(1);
        check(!rsp_ownership_known && !rsp_write_grant_live && !rsp_tmem_live && rsp_host_visible,
              "inconsistent ownership cannot authorize reuse");
        consume();

        fresh();
        guard_rsp_error = 0; read_rsp_error = 0; read_rsp_status = 0;
        verify_read_status = 0; verify_status = 0; verify_empty = 0; verify_full = 1;
        advance(0,9);
        check(!quarantined && !protocol_fault && verify_owed == 1,
              "clean path pays the actual verify report separately");
        step(10);
        repeat (16) begin
            tick();
        end
        check(idle && payments == 0, "successful verification never emits a failure");
    endtask

`ifdef FOUR_STATE
    task automatic unknowns;
        fresh(); cmd_enable = 1'bx; advance(0,10); poisoned(0,0);
        fresh(); cmd_prepare[2] = 1'bz; advance(0,10); poisoned(0,0);
        fresh(); cmd_read_tag[7] = 1'bx; advance(0,10); poisoned(0,0);
        fresh(); source_fence_tag[1] = 1'bz; advance(0,10); poisoned(0,0);
        fresh(); advance(0,2); cfg_rsp_status = 2'bx0; advance(3,10); poisoned(3,0);
        fresh(); advance(0,4); guard_tag[7] = 1'bz; advance(5,10); poisoned(5,0);
        fresh(); advance(0,5); guard_rsp_error = 1'bx; advance(6,10); poisoned(13,0);
        fresh(); advance(0,5); guard_rsp_tag[7] = 1'bz; advance(6,10); poisoned(13,0);
        fresh(); advance(0,6); read_rsp_status = 3'b1x1; advance(7,10); poisoned(5,1);
        fresh(); advance(0,8); cfg_rsp_tag[0] = 1'bz; advance(9,10); poisoned(3,1);
        fresh(); advance(0,9); verify_read_paid = 1'bx; step(10); poisoned(1,1);
        fresh(); advance(0,9); verify_pay = 1'bx; tick(); quiet(); poisoned(1,1);

        fresh(); advance(0,6);
        source_cfg_owed = 2'bzz; tick(); source_cfg_owed = '0;
        advance(7,10);
        response_ok(1);
        check(!rsp_ownership_known && protocol_fault, "unknown intermediate debt cannot become a clean grant");
        consume();

        fresh(); advance(0,9);
        source_installed = 2'bx1; source_revoked = 2'b0z;
        source_cfg_owed = 2'bx0; source_guard_owed = 2'bz1;
        step(10);
        response_ok(1);
        check(!rsp_ownership_known && !rsp_data_fenced && rsp_installed == 0 && rsp_revoked == 0
              && rsp_cfg_owed == 3 && rsp_guard_owed == 3,
              "unknown permissions deny positive evidence and unknown debt stays conservative");
        consume();

        fresh();
        advance(0,10);
        response_ok(0);
        rsp_ready = 1'bx;
        stalled_for(5);
        rsp_ready = 1'bz;
        stalled_for(5);
        consume();
    endtask
`endif

    initial begin
        clk = 0;
        cases = 0;
        checks = 0;
        if (!$value$plusargs("SEED=%d", seed)) begin
            seed = 32'haf6;
        end
        rng = seed;
        fresh();
        disabled = 1;
        cmd_enable = 0;
        advance(0,10);
        check(idle && payments == 0, "unselected failure reporting preserves the prior path");
        if (ENABLE_FAILURE) begin
            exercise();
            adversarial();
            changed_scope();
`ifdef FOUR_STATE
            unknowns();
`endif
        end else begin
            fresh();
            rsp_ready = 1;
            advance(0,10);
            check(idle && payments == 0, "compiled-off owner has no bypass");
        end
        $display("SECOND_READ_FAILURE_PASS enabled=%0d seed=%0d cases=%0d checks=%0d",
                 ENABLE_FAILURE, seed, cases, checks);
        $finish;
    end
endmodule
