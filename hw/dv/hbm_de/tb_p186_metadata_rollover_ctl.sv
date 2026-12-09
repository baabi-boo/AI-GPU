// SPDX-License-Identifier: Apache-2.0

// Pin-level owner proof. The test drives modeled, already-qualified witness
// and stock endpoint records. No physical aperture, queue, or WRITE is made
// by this fixture; the mounted proof must check those in the attached RTL.
module tb_p186_metadata_rollover_ctl;
    localparam logic [31:0] OLD = 32'h8123_019d, NEXT = 32'h8123_01e7;
    logic clk = 1'b0, reset = 1'b1;
    logic independent_fault, read_window_open, cold_activate_fire;
    logic [31:0] cold_activate_epoch, old_page_epoch;
    logic old_page_booked, old_page_drained;
    logic rotate_valid;
    wire rotate_ready;
    logic [31:0] rotate_from_epoch, rotate_to_epoch;
    wire owns_rd_revoke, old_read_close_scope, rd_cfg_valid;
    logic rd_cfg_ready;
    wire rd_cfg_enable, rd_cfg_allow_read, rd_cfg_allow_write;
    wire [31:0] rd_cfg_window_base, rd_cfg_window_end;
    wire [7:0] rd_cfg_tag;
    logic rd_cfg_rsp_valid;
    wire rd_cfg_rsp_ready;
    logic [7:0] rd_cfg_rsp_tag;
    logic [1:0] rd_cfg_rsp_status;
    wire seed_start_valid;
    logic seed_start_ready;
    wire [31:0] seed_start_epoch;
    logic seed_rsp_valid;
    wire seed_rsp_ready;
    logic [31:0] seed_rsp_epoch;
    logic [3:0] seed_rsp_status, seed_rsp_paid_mask;
    logic seed_rsp_write_cfg_paid, seed_rsp_read_cfg_paid;
    wire rotate_rsp_valid;
    logic rotate_rsp_ready;
    wire [31:0] rotate_rsp_from_epoch, rotate_rsp_to_epoch;
    wire [3:0] rotate_rsp_status, rotate_rsp_paid_mask;
    wire rotate_rsp_revoke_paid, rotate_rsp_install_paid, rotate_activate_fire;
    wire page_active, busy, parked, protocol_fault;
    wire [31:0] page_epoch;
    VX_dxa_v2_b2_metadata_rollover_ctl dut (.*);

    int checks = 0, cases = 0, cycles = 0;
    int rotations = 0, cfg_takes = 0, cfg_pays = 0;
    int seed_takes = 0, seed_pays = 0, reports = 0, activations = 0;

    task automatic ck(input bit good, input string message);
        if (!good)
            $fatal(1, "case %0d cycle %0d: %s", cases, cycles, message);
        checks++;
    endtask

    task automatic tick;
        #2;
        if (!reset) begin
            if (rotate_valid && rotate_ready) rotations++;
            if (rd_cfg_valid && rd_cfg_ready) cfg_takes++;
            if (rd_cfg_rsp_valid && rd_cfg_rsp_ready) cfg_pays++;
            if (seed_start_valid && seed_start_ready) seed_takes++;
            if (seed_rsp_valid && seed_rsp_ready) seed_pays++;
            if (rotate_rsp_valid && rotate_rsp_ready) reports++;
            if (rotate_activate_fire) activations++;
        end
        clk = 1'b1;
        #2;
        clk = 1'b0;
        #1;
        cycles++;
    endtask

    task automatic blank;
        cases++;
        reset = 1;
        independent_fault = 0;
        read_window_open = 0;
        cold_activate_fire = 0;
        cold_activate_epoch = OLD;
        old_page_booked = 0;
        old_page_drained = 0;
        old_page_epoch = OLD;
        rotate_valid = 0;
        rotate_from_epoch = OLD;
        rotate_to_epoch = NEXT;
        rd_cfg_ready = 0;
        rd_cfg_rsp_valid = 0;
        rd_cfg_rsp_tag = 0;
        rd_cfg_rsp_status = 0;
        seed_start_ready = 0;
        seed_rsp_valid = 0;
        seed_rsp_epoch = 0;
        seed_rsp_status = 0;
        seed_rsp_paid_mask = 0;
        seed_rsp_write_cfg_paid = 0;
        seed_rsp_read_cfg_paid = 0;
        rotate_rsp_ready = 0;
        tick();
        ck(!page_active && page_epoch == 0 && !busy && !parked && !protocol_fault
            && !owns_rd_revoke && !old_read_close_scope && !rd_cfg_valid
            && !seed_start_valid && !rotate_rsp_valid, "coordinated reset did not clear custody");
        reset = 0;
        #1;
    endtask

    task automatic cold;
        read_window_open = 1;
        #1;
        ck(!page_active && !rotate_ready && !busy,
            "an open read path without the original paid activation granted authority");
        cold_activate_fire = 1;
        tick();
        cold_activate_fire = 0;
        #1;
        ck(page_active && page_epoch == OLD && !rotate_ready && !parked,
            "cold activation or earlier old lifetime boundary wrong");
        old_page_booked = 1;
    endtask

    task automatic rotate;
        rotate_valid = 1;
        #1;
        ck(rotate_ready && !page_active && !rd_cfg_valid && !seed_start_valid,
            "same-edge fresh ingress not frozen by real rotate acceptance");
        tick();
        rotate_valid = 0;
        #1;
        ck(!page_active && page_epoch == OLD && !rotate_ready && busy
            && !rd_cfg_valid && !seed_start_valid && !rotate_rsp_valid,
            "booking concurrently spent old debt or changed page identity");
    endtask

    task automatic offer_cfg;
        old_page_drained = 1;
        #1;
        ck(!rd_cfg_valid && !owns_rd_revoke && !seed_start_valid,
            "unclocked old drain created a request");
        tick();
        ck(rd_cfg_valid && owns_rd_revoke && old_read_close_scope && !seed_start_valid
            && !rd_cfg_enable && rd_cfg_allow_read && !rd_cfg_allow_write && rd_cfg_tag == 8'haf
            && rd_cfg_window_base == 32'h8000 && rd_cfg_window_end == 32'h8100,
            "held revoke did not own the exact default P38 aperture and command");
    endtask

    task automatic take_cfg;
        rd_cfg_ready = 1;
        tick();
        rd_cfg_ready = 0;
        #1;
        ck(owns_rd_revoke && old_read_close_scope && !rd_cfg_valid && !seed_start_valid
            && !rotate_rsp_valid && !page_active, "accepted revoke did not retain only earned debt");
    endtask

    task automatic pay_cfg;
        rd_cfg_rsp_tag = 8'haf;
        rd_cfg_rsp_status = 2'd1;
        rd_cfg_rsp_valid = 1;
        #1;
        ck(rd_cfg_rsp_ready && owns_rd_revoke && old_read_close_scope && !seed_start_valid,
            "matching old cfg was not payable");
        tick();
        rd_cfg_rsp_valid = 0;
        #1;
        ck(!owns_rd_revoke && old_read_close_scope && !seed_start_valid && !page_active,
            "revoke pay prematurely handed off without an aged closed check");
    endtask

    task automatic up_to_seed;
        blank();
        cold();
        rotate();
        offer_cfg();
        read_window_open = 0;
        take_cfg();
        pay_cfg();
        tick();
        ck(seed_start_valid && seed_start_epoch == NEXT && old_read_close_scope && !owns_rd_revoke,
            "new exact seed start did not wait for REVOKED then verified closed");
    endtask

    task automatic take_seed;
        seed_start_ready = 1;
        tick();
        seed_start_ready = 0;
        #1;
        ck(!seed_start_valid && !old_read_close_scope && !rotate_rsp_valid && !page_active,
            "seed accept did not transfer only the already owned close scope");
    endtask

    task automatic seed_fields(input logic [31:0] e, input logic [3:0] status,
                               input logic [3:0] mask, input bit reader);
        seed_rsp_epoch = e;
        seed_rsp_status = status;
        seed_rsp_paid_mask = mask;
        seed_rsp_write_cfg_paid = 1;
        seed_rsp_read_cfg_paid = reader;
        seed_rsp_valid = 1;
        #1;
    endtask

    task automatic pay_seed(input logic [3:0] status, input logic [3:0] mask, input bit reader);
        seed_fields(NEXT,status,mask,reader);
        ck(seed_rsp_ready && !page_active, "owned typed seed result could not drain");
        tick();
        seed_rsp_valid = 0;
        #1;
    endtask

    task automatic check_result(input logic [3:0] status, input logic [3:0] mask,
                                input bit rev, input bit inst);
        ck(rotate_rsp_valid && !page_active && page_epoch == OLD && busy && !rotate_ready
            && !rd_cfg_valid && !seed_start_valid && rotate_rsp_from_epoch == OLD
            && rotate_rsp_to_epoch == NEXT && rotate_rsp_status == status
            && rotate_rsp_paid_mask == mask && rotate_rsp_revoke_paid == rev
            && rotate_rsp_install_paid == inst,
            "incorrect exact held warm report, prefix, custody or active identity");
    endtask

    task automatic pay_nonactivation;
        rotate_rsp_ready = 1;
        #1;
        ck(!rotate_activate_fire && !page_active, "failure or interrupted historical OK activated");
        tick();
        ck(!rotate_rsp_valid && !page_active && !busy && parked && page_epoch == OLD,
            "a paid warm failure released ingress or fabricated a new page");
    endtask

    initial begin
        // Actual acceptance, wait for old work, several independent holds,
        // both old/new typed debt payments and the sole warm publication.
        blank();
        cold();
        old_page_epoch = OLD ^ 32'h0000_0100;
        rotate_valid = 1;
        #1;
        ck(!rotate_ready && page_active && !busy, "different old lifetime qualified");
        rotate_valid = 0;
        old_page_epoch = OLD;
        rotate_to_epoch = OLD;
        rotate_valid = 1;
        #1;
        ck(!rotate_ready && page_active && !busy, "equal/stale page qualified");
        rotate_valid = 0;
        rotate_to_epoch = OLD - 1;
        rotate_valid = 1;
        #1;
        ck(!rotate_ready && page_active && !busy, "decreasing page qualified");
        rotate_valid = 0;
        rotate_to_epoch = NEXT;
        rotate();
        repeat (3) begin
            tick();
            ck(!rd_cfg_valid && !owns_rd_revoke && !seed_start_valid && !page_active,
                "old work not yet drained but revoke offered");
        end
        offer_cfg();
        read_window_open = 0;
        repeat (3) begin
            tick();
            ck(rd_cfg_valid && owns_rd_revoke && old_read_close_scope && !seed_start_valid,
                "visible close before cfg pay advanced or retracted owed offer");
        end
        take_cfg();
        repeat (2) begin
            tick();
            ck(owns_rd_revoke && !seed_start_valid && !rotate_rsp_valid,
                "raw READY/closed window replaced true revoke terminal");
        end
        pay_cfg();
        tick();
        repeat (3) begin
            tick();
            ck(seed_start_valid && seed_start_epoch == NEXT && old_read_close_scope,
                "held seed start lost original generation");
        end
        take_seed();
        read_window_open = 1;
        repeat (3) begin
            tick();
            ck(!rotate_rsp_valid && !page_active && page_epoch == OLD,
                "raw reopened window replaced authenticated child terminal");
        end
        pay_seed(0,15,1);
        repeat (3) begin
            check_result(0,15,1,1);
            ck(!rotate_activate_fire && !parked, "merely held OK published");
            tick();
        end
        rotate_rsp_ready = 1;
        #1;
        ck(rotate_activate_fire && !page_active, "no earned warm activation edge");
        tick();
        ck(page_active && page_epoch == NEXT && !rotate_rsp_valid && !busy && !parked,
            "paid warm activation did not publish its exact epoch");
        old_page_epoch = NEXT;
        rotate_from_epoch = NEXT;
        rotate_to_epoch = NEXT + 1;
        rotate_valid = 1;
        #1;
        ck(!rotate_ready && page_active && !rd_cfg_valid, "second warm rotate after one-shot cap");

        // A matching but premature cfg head is not implicitly paid on take.
        blank();
        cold();
        rotate();
        offer_cfg();
        read_window_open = 0;
        rd_cfg_rsp_valid = 1;
        rd_cfg_rsp_tag = 8'haf;
        rd_cfg_rsp_status = 1;
        rd_cfg_ready = 1;
        #1;
        ck(!rd_cfg_rsp_ready, "cfg response at the cfg offer predates debt");
        tick();
        rd_cfg_ready = 0;
        repeat (3) begin
            ck(!rd_cfg_rsp_ready && owns_rd_revoke && protocol_fault && !seed_start_valid,
                "same early held cfg head requalified after request take");
            tick();
        end
        rd_cfg_rsp_valid = 0;
        tick();
        pay_cfg();
        check_result(6,0,1,0);
        pay_nonactivation();

        // A paid REVOKED result alone is not an observed closed path.
        blank();
        cold();
        rotate();
        offer_cfg();
        take_cfg();
        pay_cfg();
        tick();
        check_result(6,0,1,0);
        ck(protocol_fault && old_read_close_scope, "invalid visible scope treated as a seed handoff");
        pay_nonactivation();

        // Genuine seed-side WRITE media failure after a prefix.
        up_to_seed();
        take_seed();
        pay_seed(3,3,0);
        check_result(3,3,1,0);
        ck(!protocol_fault, "canonical matched seed failure mislabeled protocol");
        tick();
        check_result(3,3,1,0);
        pay_nonactivation();

        // An early seed head, then foreign epoch and impossible partial OK.
        // A separated, genuine old terminal can drain but never restore trust.
        up_to_seed();
        seed_start_ready = 1;
        seed_fields(NEXT,0,15,1);
        ck(!seed_rsp_ready, "coincident early seed reply paid without earlier ownership");
        tick();
        seed_start_ready = 0;
        ck(!seed_rsp_ready && protocol_fault && !rotate_rsp_valid,
            "early held seed head requalified");
        seed_rsp_valid = 0;
        tick();
        read_window_open = 1;
        seed_fields(OLD,0,15,1);
        ck(!seed_rsp_ready && !rotate_rsp_valid, "foreign old page echoed as new seed");
        tick();
        seed_rsp_epoch = NEXT;
        #1;
        ck(!seed_rsp_ready, "mutating a still-held old seed head requalified it");
        seed_rsp_valid = 0;
        tick();
        seed_fields(NEXT,0,7,1);
        ck(!seed_rsp_ready, "impossible partial seed paid as OK");
        tick();
        seed_rsp_valid = 0;
        tick();
        pay_seed(0,15,1);
        check_result(6,15,1,1);
        pay_nonactivation();

        // The actual previously registered revoke survives both kinds of
        // late unsafe observations; only the genuine old terminal drains it.
        for (int lost_drain = 0; lost_drain < 2; ++lost_drain) begin
            blank();
            cold();
            rotate();
            offer_cfg();
            read_window_open = 0;
            if (lost_drain == 0) independent_fault = 1;
            else old_page_drained = 0;
            tick();
            ck(rd_cfg_valid && owns_rd_revoke && old_read_close_scope && parked,
                "late fault retracted an older held cfg offer");
            take_cfg();
            pay_cfg();
            check_result(lost_drain == 0 ? 4'd7 : 4'd6,0,1,0);
            pay_nonactivation();
        end

        // Late fault must not rewrite an already offered OK history but
        // prevents real admission even when the host subsequently pays.
        up_to_seed();
        take_seed();
        read_window_open = 1;
        pay_seed(0,15,1);
        check_result(0,15,1,1);
        independent_fault = 1;
        tick();
        check_result(0,15,1,1);
        ck(parked && !protocol_fault, "late independent scope not separated from raw reply fault");
        pay_nonactivation();

        // Pay the bona fide seed result but diagnose the missing actual
        // read-open witness independently; no claim of successful return.
        up_to_seed();
        take_seed();
        pay_seed(0,15,1);
        check_result(6,15,1,1);
        ck(protocol_fault, "both typed cfg/write bits wrongly replaced actual read open");
        pay_nonactivation();

        // A permanently foreign cfg response leaves exactly one real
        // unpaid revoke debt; only the coordinated reset may clear it.
        blank();
        cold();
        rotate();
        offer_cfg();
        read_window_open = 0;
        take_cfg();
        rd_cfg_rsp_valid = 1;
        rd_cfg_rsp_tag = 8'hae;
        rd_cfg_rsp_status = 1;
        repeat (4) begin
            tick();
            ck(owns_rd_revoke && old_read_close_scope && !rd_cfg_rsp_ready
                && !rotate_rsp_valid && !seed_start_valid && !page_active && protocol_fault,
                "foreign cfg manufactured a release or a retry");
        end
        // Final reset is part of the preceding case, not another test.
        cases--;
        blank();
        ck(rotations == 10 && cfg_takes == 10 && cfg_pays == 9
            && seed_takes == 5 && seed_pays == 5 && reports == 9 && activations == 1,
            "actual accepted pin-edge totals disagree");
        $display("P186_METADATA_ROLLOVER_CTL_PASS checks=%0d cases=%0d rotate=%0d cfg_take=%0d cfg_pay=%0d seed_take=%0d seed_pay=%0d reports=%0d activations=%0d",
            checks,cases,rotations,cfg_takes,cfg_pays,seed_takes,seed_pays,reports,activations);
        $finish;
    end
endmodule
