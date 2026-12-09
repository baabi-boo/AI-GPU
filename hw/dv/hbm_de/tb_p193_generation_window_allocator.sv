// SPDX-License-Identifier: Apache-2.0

// Isolated pin-level allocator proof from modeled original-clock events.
// NEAR_WRAP is only a trusted initial frontier for independent arithmetic
// coverage; the real mounted stock queue starts at zero.
module tb_p193_generation_window_allocator #(
    parameter bit NEAR_WRAP = 1'b0
);
    logic clk;
    logic reset;
    logic independent_fault;
    logic old_routes_quiet;
    logic page_active;
    logic read_window_open;
    logic [31:0] page_epoch;

    logic cold_activate_fire;
    logic cold_rsp_valid;
    logic cold_rsp_ready;
    logic [31:0] cold_rsp_epoch;
    logic [3:0] cold_rsp_status;
    logic [3:0] cold_rsp_paid_mask;
    logic cold_rsp_write_cfg_paid;
    logic cold_rsp_read_cfg_paid;

    logic ledger_booked;
    logic [31:0] ledger_booked_epoch;
    logic [63:0] ledger_booked_base;
    logic [63:0] ledger_first_ticket;
    logic [63:0] ledger_last_ticket;
    logic ledger_drained_now;
    logic ledger_sealed_valid;
    logic [31:0] ledger_sealed_epoch;
    logic [63:0] ledger_sealed_end_ticket;
    logic [1:0] ledger_host_paid;
    logic [1:0] ledger_retire_seen;

    logic [63:0] staged_tail;
    logic [63:0] qualified_tail;
    logic [63:0] retired_tail;
    logic [1:0] slot_live;
    logic dispatch_owed;
    logic queue_busy;

    logic request_valid;
    wire request_ready;
    logic [31:0] request_from_epoch;
    logic [31:0] request_to_epoch;
    logic [63:0] request_prior_end;
    logic [63:0] request_meta_base;
    logic [63:0] request_meta_end;

    wire rotate_valid;
    logic rotate_ready;
    wire [31:0] rotate_from_epoch;
    wire [31:0] rotate_to_epoch;

    logic rotate_rsp_valid;
    logic rotate_rsp_ready;
    logic [31:0] rotate_rsp_from_epoch;
    logic [31:0] rotate_rsp_to_epoch;
    logic [3:0] rotate_rsp_status;
    logic [3:0] rotate_rsp_paid_mask;
    logic rotate_rsp_revoke_paid;
    logic rotate_rsp_install_paid;
    logic rotate_activate_fire;

    wire current_valid;
    wire current_live;
    wire [31:0] current_epoch;
    wire [63:0] current_base;
    wire [63:0] current_first;
    wire [63:0] current_last;
    wire [7:0] generation_count;

    wire prospective_valid;
    wire [31:0] prospective_from_epoch;
    wire [31:0] prospective_to_epoch;
    wire [63:0] prospective_base;
    wire [63:0] prospective_first;
    wire [63:0] prospective_last;

    wire previous_valid;
    wire [31:0] previous_epoch;
    wire [63:0] previous_base;
    wire [63:0] previous_last;

    wire last_report_valid;
    wire [31:0] last_report_from_epoch;
    wire [31:0] last_report_to_epoch;
    wire [3:0] last_report_status;
    wire [3:0] last_report_paid_mask;
    wire last_report_revoke_paid;
    wire last_report_install_paid;
    wire last_report_activated;

    logic [31:0] stage_query_epoch;
    logic [63:0] stage_query_ticket;
    wire stage_query_allowed;
    wire protocol_fault;
    wire transport_fault;

    localparam logic [63:0] INITIAL = NEAR_WRAP ? 64'hffff_ffff_ffff_ff00 : 64'd0;
    localparam logic [31:0] COLD = 32'h0000_3165, MID = 32'h0000_4165,
        THIRD = 32'h0000_5165, FOURTH = 32'h0000_6165;
    VX_dxa_v2_b2_generation_window_allocator #(.INITIAL_TICKET_BASE(INITIAL)) dut (.*);

    string scenario;
    int unsigned checks = 0, cases = 0;

    task automatic check(input bit predicate, input string label);
        checks++;
        if (!predicate) $fatal(1, "%s: %s", scenario, label);
    endtask

    task automatic tick();
        #1 clk = 1'b1;
        #1 clk = 1'b0;
        #1;
    endtask

    task automatic new_case(input string name);
        scenario = name;
        cases++;
        clk = 1'b0;
        reset = 1'b1;
        independent_fault = 1'b0;
        old_routes_quiet = 1'b1;
        {page_active, read_window_open, page_epoch} = '0;
        {cold_activate_fire, cold_rsp_valid, cold_rsp_ready, cold_rsp_epoch, cold_rsp_status,
         cold_rsp_paid_mask, cold_rsp_write_cfg_paid, cold_rsp_read_cfg_paid} = '0;
        {ledger_booked, ledger_booked_epoch, ledger_booked_base, ledger_first_ticket, ledger_last_ticket,
         ledger_drained_now, ledger_sealed_valid, ledger_sealed_epoch, ledger_sealed_end_ticket,
         ledger_host_paid, ledger_retire_seen} = '0;
        staged_tail = INITIAL;
        qualified_tail = INITIAL;
        retired_tail = INITIAL;
        {slot_live, dispatch_owed, queue_busy} = '0;
        {request_valid, request_from_epoch, request_to_epoch, request_prior_end,
         request_meta_base, request_meta_end} = '0;
        {rotate_ready, rotate_rsp_valid, rotate_rsp_ready, rotate_rsp_from_epoch, rotate_rsp_to_epoch,
         rotate_rsp_status, rotate_rsp_paid_mask, rotate_rsp_revoke_paid,
         rotate_rsp_install_paid, rotate_activate_fire} = '0;
        {stage_query_epoch, stage_query_ticket} = '0;
        tick();
        reset = 1'b0;
        #1;
        check(!current_valid && !current_live && !prospective_valid && !previous_valid
            && !last_report_valid && !rotate_valid && !request_ready && generation_count == 0
            && !stage_query_allowed && !protocol_fault && !transport_fault,
            "coordinated reset left scope or receipt authority");
    endtask

    task automatic install_ledger(input logic [31:0] epoch, input logic [63:0] base);
        page_active = 1'b1;
        page_epoch = epoch;
        ledger_booked = 1'b1;
        ledger_booked_epoch = epoch;
        ledger_booked_base = base;
        ledger_first_ticket = base + 64'd64;
        ledger_last_ticket = base + 64'd128;
        {ledger_drained_now, ledger_host_paid, ledger_retire_seen} = '0;
        #1;
    endtask

    task automatic cold_offer();
        read_window_open = 1'b1;
        cold_rsp_valid = 1'b1;
        cold_rsp_epoch = COLD;
        cold_rsp_paid_mask = 4'hf;
        cold_rsp_write_cfg_paid = 1'b1;
        cold_rsp_read_cfg_paid = 1'b1;
        #1;
    endtask

    task automatic boot();
        cold_offer();
        repeat (2) begin
            tick();
            check(!current_valid && !current_live && !last_report_valid && generation_count == 0,
                "held cold OK and open reader substituted for actual cold payment");
        end
        cold_rsp_ready = 1'b1;
        cold_activate_fire = 1'b1;
        #1;
        check(!current_valid && !stage_query_allowed, "cold payment had a combinational allocation bypass");
        tick();
        {cold_rsp_valid, cold_rsp_ready, cold_activate_fire} = '0;
        #1;
        check(current_valid && !current_live && current_epoch == COLD && generation_count == 1
            && current_base == INITIAL && current_first == INITIAL + 64'd64
            && current_last == INITIAL + 64'd128 && !protocol_fault,
            "genuine cold pay did not publish exactly its checked interval");
        install_ledger(COLD, INITIAL);
        check(current_live && !last_report_valid && !previous_valid && !prospective_valid,
            "cold scope not enabled by actual separate installed ledger epoch");
    endtask

    task automatic query(input logic [31:0] epoch, input logic [63:0] ticket, input bit allowed);
        stage_query_epoch = epoch;
        stage_query_ticket = ticket;
        #1;
        check(stage_query_allowed == allowed, "stage query escaped its exact current epoch/frontier");
    endtask

    task automatic drained();
        staged_tail = current_last;
        qualified_tail = current_last;
        retired_tail = current_last;
        ledger_sealed_valid = 1'b1;
        ledger_sealed_epoch = current_epoch;
        ledger_sealed_end_ticket = current_last;
        ledger_host_paid = 2'b11;
        ledger_retire_seen = 2'b11;
        ledger_drained_now = 1'b1;
        #1;
    endtask

    task automatic candidate(input logic [31:0] successor);
        request_from_epoch = current_epoch;
        request_to_epoch = successor;
        request_prior_end = current_last;
        request_meta_base = 64'h8000;
        request_meta_end = 64'h8100;
        request_valid = 1'b1;
        #1;
    endtask

    task automatic deny_current(input string why);
        tick();
        check(!request_ready && !rotate_valid && !prospective_valid && !protocol_fault && !transport_fault,
            why);
    endtask

    task automatic book(input logic [31:0] expected_next);
        automatic logic [31:0] prior = current_epoch;
        automatic logic [63:0] next_base = current_last;
        candidate(expected_next);
        check(request_ready && !rotate_valid && !prospective_valid && (rotate_from_epoch == 0) && (rotate_to_epoch == 0),
            "the prospective local capture credited a lower offer or failed valid original preconditions");
        tick();
        request_valid = 1'b0;
        #1;
        check(!request_ready && rotate_valid && prospective_valid && current_valid && !current_live
            && current_epoch == prior && rotate_from_epoch == prior && rotate_to_epoch == expected_next
            && prospective_from_epoch == prior && prospective_to_epoch == expected_next
            && prospective_base == next_base && prospective_first == next_base + 64'd64
            && prospective_last == next_base + 64'd128,
            "held lower offer or computed complete successor range drifted at local capture");
        check(previous_valid && previous_epoch == prior && previous_base == current_base
            && previous_last == current_last, "separate prior paid history was not retained");
    endtask

    task automatic lower_take();
        rotate_ready = 1'b1;
        page_active = 1'b0;
        #1;
        check(rotate_valid && prospective_valid, "real lower accept withdrew the held original VALID");
        tick();
        {rotate_ready, read_window_open} = '0;
        #1;
        check(!rotate_valid && prospective_valid && !current_live,
            "lower accept paid, replaced, or dropped the outstanding original result");
    endtask

    task automatic reply(input logic [3:0] status, input logic [3:0] mask,
                         input bit revoke, input bit install);
        rotate_rsp_valid = 1'b1;
        rotate_rsp_ready = 1'b0;
        rotate_rsp_from_epoch = prospective_from_epoch;
        rotate_rsp_to_epoch = prospective_to_epoch;
        rotate_rsp_status = status;
        rotate_rsp_paid_mask = mask;
        rotate_rsp_revoke_paid = revoke;
        rotate_rsp_install_paid = install;
        #1;
    endtask

    task automatic pay(input bit activate);
        rotate_rsp_ready = 1'b1;
        rotate_activate_fire = activate;
        tick();
        {rotate_rsp_valid, rotate_rsp_ready, rotate_activate_fire} = '0;
        #1;
    endtask

    task automatic prove_successor(input logic [31:0] epoch);
        automatic logic [31:0] prior = current_epoch;
        automatic logic [63:0] nbase = prospective_base;
        automatic logic [7:0] expected_count = generation_count + 8'd1;
        read_window_open = 1'b1;
        reply(4'd0, 4'hf, 1'b1, 1'b1);
        repeat (3) begin
            tick();
            check(current_epoch == prior && !current_live && prospective_valid
                && generation_count == expected_count - 8'd1
                && (!last_report_valid || last_report_to_epoch == prior),
                "a held genuine report installed a new window or erased older report history");
        end
        pay(1'b1);
        check(current_valid && !current_live && current_epoch == epoch && !prospective_valid
            && generation_count == expected_count && current_base == nbase
            && current_first == nbase + 64'd64 && current_last == nbase + 64'd128,
            "genuine activation did not bind exactly one successor or exposed it without live observation");
        check(last_report_valid && last_report_activated && last_report_from_epoch == prior
            && last_report_to_epoch == epoch && last_report_status == 0 && last_report_paid_mask == 4'hf
            && last_report_revoke_paid && last_report_install_paid && previous_epoch == prior,
            "paid typed lifecycle facts were not retained at the independent report boundary");
        install_ledger(epoch, nbase);
        check(current_live && !transport_fault && !protocol_fault, "real installed successor remained unusable");
    endtask

    task automatic through_request(input logic [31:0] next_epoch);
        boot();
        drained();
        tick();
        book(next_epoch);
    endtask

    initial begin
        if (NEAR_WRAP) begin
            new_case("near-wrap complete pair: first successor fits but full second carries");
            boot();
            check(current_first == 64'hffff_ffff_ffff_ff40 && current_last == 64'hffff_ffff_ffff_ff80,
                "trusted near-limit cold interval aliased");
            query(COLD, 64'hffff_ffff_ffff_ff40, 1);
            staged_tail = 64'hffff_ffff_ffff_ff40;
            query(COLD, 64'hffff_ffff_ffff_ff80, 1);
            drained();
            tick();
            candidate(MID);
            check(!request_ready, "first end fit but a complete opposite slot could not be reserved");
            deny_current("successor arithmetic discarded its full carry");
            check(current_live && current_last == 64'hffff_ffff_ffff_ff80 && generation_count == 1
                && !previous_valid && !last_report_valid,
                "overflow created partial booking, fake history, or lost earned current");
        end else begin
            new_case("three consecutive real-shaped intervals, separate held offer and genuine activate");
            boot();
            query(COLD, 64, 1);
            query(COLD, 128, 0);
            query(MID, 64, 0);
            staged_tail = 64;
            query(COLD, 128, 1);
            query(COLD, 64, 0);
            drained();
            ledger_host_paid = 2'b01;
            ledger_retire_seen = 2'b01;
            candidate(MID);
            deny_current("historical seal and empty scalar tail were enough without both genuine old payments");
            {ledger_host_paid, ledger_retire_seen} = 4'b1111;
            #1;
            check(!request_ready, "fresh live drain bypassed its prior aged observation");
            tick();
            check(request_ready, "aged exact current proof failed its otherwise legal request");
            old_routes_quiet = 1'b0;
            #1;
            deny_current("new proposal ignored a real same-cycle old raw debt after aging");
            old_routes_quiet = 1'b1;
            request_from_epoch = THIRD;
            deny_current("stale source epoch booked a successor");
            request_from_epoch = COLD;
            request_to_epoch = COLD;
            deny_current("same page epoch replay booked");
            request_to_epoch = MID;
            request_prior_end = 256;
            deny_current("logical pair gap accepted a different current prior end");
            request_prior_end = 128;
            request_meta_base = 64'h1_0000_8000;
            request_meta_end = 64'h1_0000_8100;
            deny_current("full-width metadata aperture alias was admitted");
            request_meta_base = 64'h8000;
            request_meta_end = 64'h80c0;
            deny_current("short physical aperture changed trusted scope");
            book(MID);
            request_valid = 1'b1;
            request_from_epoch = MID;
            request_to_epoch = FOURTH;
            request_prior_end = 384;
            request_meta_base = '0;
            repeat (3) begin
                tick();
                check(rotate_valid && rotate_from_epoch == COLD && rotate_to_epoch == MID
                    && prospective_first == 192 && prospective_last == 256 && !last_report_valid,
                    "mutable presented candidate retargeted original held lower VALID");
            end
            request_valid = 1'b0;
            lower_take();
            query(MID, 192, 0);
            prove_successor(MID);
            query(MID, 192, 1);
            drained();
            tick();
            book(THIRD);
            check(last_report_to_epoch == MID && last_report_activated, "new capture cleared older paid report");
            lower_take();
            prove_successor(THIRD);
            check(previous_base == 128 && previous_last == 256 && generation_count == 3,
                "separate prior warm history or complete third ordinal changed");
            query(THIRD, 320, 1);
            query(THIRD, 384, 0);
            staged_tail = 320;
            query(THIRD, 384, 1);
            query(MID, 384, 0);
            drained();
            tick();
            candidate(FOURTH);
            deny_current("supported third interval accidentally authorized a fourth native rotate");

            new_case("nominal cold status paid without actual cold activation is never authority");
            cold_offer();
            cold_rsp_ready = 1'b1;
            tick();
            cold_rsp_valid = 1'b0;
            #1;
            check(!current_valid && !current_live && !request_ready && generation_count == 0,
                "reported cold OK without real activation created current scope");

            new_case("cold activation before real pay");
            cold_offer();
            cold_activate_fire = 1'b1;
            tick();
            check(protocol_fault && !current_valid && !current_live, "raw cold activation escaped original pay");

            new_case("unowned warm reply vetoes fresh stage in the current sampling cycle");
            boot();
            query(COLD, 64, 1);
            rotate_rsp_valid = 1'b1;
            rotate_rsp_from_epoch = MID;
            rotate_rsp_to_epoch = THIRD;
            rotate_rsp_paid_mask = 4'hf;
            rotate_rsp_revoke_paid = 1'b1;
            rotate_rsp_install_paid = 1'b1;
            #1;
            check(current_valid && !current_live && !stage_query_allowed && !protocol_fault,
                "fresh stage escaped on the same edge as a foreign warm reply");
            tick();
            check(protocol_fault && !stage_query_allowed && !last_report_valid,
                "foreign warm reply was credited or lost its diagnostic");

            new_case("unowned cold reply vetoes fresh stage in the current sampling cycle");
            boot();
            query(COLD, 64, 1);
            cold_offer();
            #1;
            check(current_valid && !current_live && !stage_query_allowed && !protocol_fault,
                "fresh stage escaped on the same edge as a foreign cold reply");
            tick();
            check(protocol_fault && !stage_query_allowed && !last_report_valid,
                "foreign cold reply was credited or lost its diagnostic");

            new_case("canonical warm WRITE media failure pays only its retained original record");
            through_request(MID);
            lower_take();
            reply(4'd3,4'h3,1'b1,1'b0);
            tick();
            check(!last_report_valid && current_epoch == COLD && prospective_valid,
                "held typed failure became history before true pay");
            pay(1'b0);
            check(last_report_valid && last_report_status == 3 && last_report_paid_mask == 3
                && last_report_revoke_paid && !last_report_install_paid && !last_report_activated
                && current_epoch == COLD && current_valid && !current_live && !prospective_valid
                && generation_count == 1 && !protocol_fault && !transport_fault,
                "matched genuine failed lower pay rewrote previous scope or invented a grant");

            new_case("old route becomes nonquiet after lower offer and cannot retract or open new scope");
            through_request(MID);
            old_routes_quiet = 1'b0;
            tick();
            check(rotate_valid && transport_fault && current_epoch == COLD,
                "late old transport loss retracted an already exposed original lower request");
            old_routes_quiet = 1'b1;
            lower_take();
            read_window_open = 1'b1;
            reply(4'd0,4'hf,1'b1,1'b1);
            pay(1'b1);
            check(last_report_valid && last_report_activated && transport_fault && !current_live
                && current_epoch == COLD && generation_count == 1,
                "genuine external paid event after a local hard fault falsely granted a new usable scope");

            new_case("missing live drain on actual pay cannot reuse historical aged proof");
            through_request(MID);
            lower_take();
            read_window_open = 1'b1;
            reply(4'd0,4'hf,1'b1,1'b1);
            ledger_drained_now = 1'b0;
            pay(1'b1);
            check(last_report_valid && last_report_activated && transport_fault && current_valid
                && current_epoch == COLD && generation_count == 1 && !current_live,
                "aged drain alone authorized successor on a contradictory actual pay");

            new_case("B-like early rotate reply cannot become authentic when ownership catches up");
            through_request(MID);
            reply(4'd0,4'hf,1'b1,1'b1);
            rotate_rsp_ready = 1'b1;
            lower_take();
            tick();
            check(protocol_fault && prospective_valid && !last_report_valid && !current_live,
                "same-edge early original response became payable as the new request booked");
            rotate_rsp_valid = 1'b0;
            tick();
            reply(4'd6,4'h0,1'b0,1'b0);
            pay(1'b0);
            check(last_report_valid && last_report_status == 6 && !last_report_activated
                && !prospective_valid && generation_count == 1,
                "a later distinct true original result could not be observed while correctly parked");

            new_case("changing a held paid-summary payload cannot forge a successful payment");
            through_request(MID);
            lower_take();
            reply(4'd3,4'h3,1'b1,1'b0);
            tick();
            check(!protocol_fault && prospective_valid && !last_report_valid,
                "canonical initial held failure was not observed");
            reply(4'd0,4'hf,1'b1,1'b1);
            read_window_open = 1'b1;
            pay(1'b1);
            check(protocol_fault && prospective_valid && !last_report_valid
                && generation_count == 1 && !current_live,
                "changing one held typed head fabricated a new paid grant");
        end
        $display("P193_GENERATION_WINDOW_ALLOCATOR_PASS checks=%0d cases=%0d near_wrap=%0d",checks,cases,NEAR_WRAP);
        $finish;
    end
endmodule
