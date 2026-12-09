// SPDX-License-Identifier: Apache-2.0

// Isolated ownership-oracle checks. Ledger and protocol-lower observations
// are pin stimuli here; the stock AXI, queue and media are not instantiated.
module tb_p191_third_post_episode;
    logic clk;
    logic reset;
    logic independent_fault;

    logic first_post_host_allow;
    logic first_post_busy;
    logic warm_writer_idle;
    logic warm_writer_req_valid;
    logic warm_writer_taken;
    logic warm_writer_result_valid;

    logic third_activate_fire;
    logic [31:0] third_activate_from_epoch;
    logic [31:0] third_activate_to_epoch;
    logic page_active;
    logic [31:0] page_epoch;
    logic read_window_open;
    logic repeat_released;

    logic ledger_booked;
    logic [31:0] ledger_booked_epoch;
    logic [63:0] ledger_booked_base;
    logic [63:0] ledger_first_ticket;
    logic [63:0] ledger_last_ticket;
    logic ledger_drained_now;
    logic ledger_sealed_valid;
    logic [31:0] ledger_sealed_epoch;
    logic [63:0] ledger_sealed_end_ticket;
    logic [1:0] ledger_ingress_seen;
    logic [1:0][1:0] ledger_metadata_paid;
    logic [1:0] ledger_stage_seen;
    logic [1:0] ledger_ingest_paid;
    logic [1:0] ledger_host_paid;
    logic [1:0] ledger_retire_seen;

    logic [63:0] staged_tail;
    logic [63:0] qualified_tail;
    logic [63:0] retired_tail;
    logic [1:0] slot_live;
    logic dispatch_owed;
    logic raw_host_valid;

    logic [31:0] third_post_page_epoch;
    logic third_post_fire;
    logic third_post_rsp_valid;
    logic third_post_rsp_ready;
    logic [31:0] third_post_rsp_page_epoch;
    logic [3:0] third_post_rsp_status;
    logic [1:0] third_post_rsp_paid_mask;
    logic [1:0] third_post_rsp_lo_bresp;
    logic [1:0] third_post_rsp_hi_bresp;
    logic third_owner_host_allow;

    wire third_route;
    wire third_page_live;
    wire third_post_admit;
    wire third_host_allow;
    wire [31:0] third_epoch;
    wire protocol_fault;

    VX_dxa_v2_b2_third_post_episode dut (.*);

    localparam logic [31:0] FIRST_WARM = 32'h0000_4165;
    localparam logic [31:0] THIRD = 32'h0000_5165;
    int unsigned checks = 0;
    int unsigned cases = 0;
    string scenario;

    task automatic check(input bit predicate, input string label);
        checks++;
        if (!predicate) $fatal(1, "%s: %s", scenario, label);
    endtask

    task automatic tick();
        #1 clk = 1'b1;
        #1 clk = 1'b0;
        #1;
    endtask

    task automatic new_case(input string label);
        cases++;
        scenario = label;
        clk = 1'b0;
        reset = 1'b1;
        independent_fault = 1'b0;
        {first_post_host_allow, first_post_busy, warm_writer_idle} = '0;
        {warm_writer_req_valid, warm_writer_taken, warm_writer_result_valid} = '0;
        {third_activate_fire, third_activate_from_epoch, third_activate_to_epoch} = '0;
        {page_active, page_epoch, read_window_open, repeat_released} = '0;
        {ledger_booked, ledger_booked_epoch, ledger_booked_base,
         ledger_first_ticket, ledger_last_ticket, ledger_drained_now} = '0;
        {ledger_sealed_valid, ledger_sealed_epoch, ledger_sealed_end_ticket} = '0;
        {ledger_ingress_seen, ledger_metadata_paid, ledger_stage_seen,
         ledger_ingest_paid, ledger_host_paid, ledger_retire_seen} = '0;
        {staged_tail, qualified_tail, retired_tail, slot_live, dispatch_owed, raw_host_valid} = '0;
        {third_post_page_epoch, third_post_fire, third_post_rsp_valid, third_post_rsp_ready} = '0;
        {third_post_rsp_page_epoch, third_post_rsp_status, third_post_rsp_paid_mask,
         third_post_rsp_lo_bresp, third_post_rsp_hi_bresp, third_owner_host_allow} = '0;
        tick();
        reset = 1'b0;
        #1;
        check(!third_route && !third_page_live && !third_post_admit && !third_host_allow
            && !protocol_fault && third_epoch == 0, "coordinated reset left previous authority");
    endtask

    task automatic prior_view();
        first_post_host_allow = 1'b1;
        warm_writer_idle = 1'b1;
        page_active = 1'b1;
        page_epoch = FIRST_WARM;
        read_window_open = 1'b1;
        ledger_booked = 1'b1;
        ledger_booked_epoch = FIRST_WARM;
        ledger_booked_base = 64'd128;
        ledger_first_ticket = 64'd192;
        ledger_last_ticket = 64'd256;
        ledger_drained_now = 1'b1;
        ledger_sealed_valid = 1'b1;
        ledger_sealed_epoch = FIRST_WARM;
        ledger_sealed_end_ticket = 64'd256;
        ledger_ingress_seen = 2'b11;
        ledger_metadata_paid = {2'd2,2'd2};
        ledger_stage_seen = 2'b11;
        ledger_ingest_paid = 2'b11;
        ledger_host_paid = 2'b11;
        ledger_retire_seen = 2'b11;
        staged_tail = 64'd256;
        qualified_tail = 64'd256;
        retired_tail = 64'd256;
    endtask

    task automatic activate_pulse();
        // Actual lifecycle activates on outer report pay, with page_active
        // low until the next cycle. The old ledger is still booked here.
        page_active = 1'b0;
        third_activate_from_epoch = FIRST_WARM;
        third_activate_to_epoch = THIRD;
        third_activate_fire = 1'b1;
        #1;
        check(!third_route && !third_host_allow, "actual activation had a combinational bypass");
        tick();
        third_activate_fire = 1'b0;
        #1;
    endtask

    task automatic live_third();
        prior_view();
        tick();
        activate_pulse();
        check(third_route && third_epoch == THIRD && !third_page_live && !third_post_admit
            && !protocol_fault, "exact prior certificate did not transfer the writer once");
        page_active = 1'b1;
        page_epoch = THIRD;
        repeat_released = 1'b1;
        ledger_drained_now = 1'b0;
        ledger_booked_epoch = THIRD;
        ledger_booked_base = 64'd256;
        ledger_first_ticket = 64'd320;
        ledger_last_ticket = 64'd384;
        {ledger_ingress_seen, ledger_metadata_paid, ledger_stage_seen,
         ledger_ingest_paid, ledger_host_paid, ledger_retire_seen} = '0;
        third_post_page_epoch = THIRD;
        #1;
        check(third_page_live && !third_post_admit && !third_host_allow,
            "page activation alone booked or published a POST");
    endtask

    task automatic two_staged();
        staged_tail = 64'd384;
        slot_live = 2'b11;
        ledger_ingress_seen = 2'b11;
        ledger_metadata_paid = {2'd2,2'd2};
        ledger_stage_seen = 2'b11;
        ledger_ingest_paid = 2'b11;
        #1;
    endtask

    task automatic post_take();
        check(third_post_admit && !third_host_allow, "paid third pair not eligible for exact fresh POST");
        third_post_fire = 1'b1;
        tick();
        third_post_fire = 1'b0;
        #1;
        check(third_route && third_page_live && !third_post_admit && !third_host_allow
              && !protocol_fault, "actual booking lost route, reused ready, or granted host");
    endtask

    task automatic good_stock_qualification();
        qualified_tail = 64'd384;
        dispatch_owed = 1'b1;
        raw_host_valid = 1'b1;
        #1;
        check(third_route && third_page_live && !third_host_allow,
            "HI effect / original held host was confused with a paid POST");
    endtask

    task automatic offer_report(input logic [3:0] status, input logic [1:0] mask,
                                input logic [1:0] lo_b, input logic [1:0] hi_b);
        third_post_rsp_valid = 1'b1;
        third_post_rsp_ready = 1'b0;
        third_post_rsp_page_epoch = THIRD;
        third_post_rsp_status = status;
        third_post_rsp_paid_mask = mask;
        third_post_rsp_lo_bresp = lo_b;
        third_post_rsp_hi_bresp = hi_b;
        #1;
    endtask

    task automatic pay_report();
        third_post_rsp_ready = 1'b1;
        tick();
        third_post_rsp_valid = 1'b0;
        third_post_rsp_ready = 1'b0;
        #1;
        check(third_route && !third_post_admit && !third_host_allow,
            "report pay rearmed POST, switched the writer, or synthesized the derivative grant");
    endtask

    initial begin
        new_case("actual prior history, paid ingress and ordered POST/host grants");
        live_third();
        staged_tail = 64'd320;
        slot_live = 2'b01;
        ledger_ingress_seen = 2'b01;
        ledger_metadata_paid = {2'd0,2'd2};
        ledger_stage_seen = 2'b01;
        ledger_ingest_paid = 2'b01;
        #1;
        check(!third_post_admit, "only the first staged slot authorized POST");
        two_staged();
        ledger_ingest_paid = 2'b01;
        #1;
        check(!third_post_admit, "second staged slot was still awaiting original checked ingest pay");
        ledger_ingest_paid = 2'b11;
        ledger_metadata_paid = {2'd1,2'd2};
        #1;
        check(!third_post_admit, "per-slot READ evidence was replaced by stage/tail");
        ledger_metadata_paid = {2'd2,2'd2};
        third_post_page_epoch = FIRST_WARM;
        #1;
        check(!third_post_admit && !protocol_fault, "stale page request was accepted or poisoned new work");
        third_post_page_epoch = THIRD;
        dispatch_owed = 1'b1;
        #1;
        check(!third_post_admit, "a fresh POST stole an older dispatch");
        dispatch_owed = 1'b0;
        raw_host_valid = 1'b1;
        #1;
        check(!third_post_admit, "a fresh POST stole an older held host head");
        raw_host_valid = 1'b0;
        warm_writer_idle = 1'b0;
        #1;
        check(!third_post_admit, "fresh POST reused a busy split writer");
        warm_writer_idle = 1'b1;
        #1;
        post_take();
        warm_writer_idle = 1'b0;
        warm_writer_req_valid = 1'b1;
        tick();
        check(third_route && third_page_live && !third_host_allow, "owned lower offer flipped the route");
        warm_writer_req_valid = 1'b0;
        warm_writer_taken = 1'b1;
        good_stock_qualification();
        tick();
        warm_writer_taken = 1'b0;
        warm_writer_result_valid = 1'b1;
        repeat (3) begin
            tick();
            check(third_page_live && !third_host_allow && !protocol_fault,
                "late lower B/dispatch became public permission or looked like a fresh-scope fault");
        end
        warm_writer_result_valid = 1'b0;
        warm_writer_idle = 1'b1;
        offer_report(4'd0, 2'b11, 2'd0, 2'd0);
        repeat (3) begin
            tick();
            check(!third_host_allow && !protocol_fault, "held good POST escaped to the original host route");
        end
        pay_report();
        tick();
        check(!third_host_allow && !protocol_fault, "actual derivative grant was not required");
        third_owner_host_allow = 1'b1;
        #1;
        check(!third_host_allow, "derivative grant was forwarded combinationally");
        tick();
        check(third_host_allow && third_epoch == THIRD && !protocol_fault,
            "accepted typed POST and actual derivative grant did not publish");
        independent_fault = 1'b1;
        page_active = 1'b0;
        read_window_open = 1'b0;
        tick();
        check(third_route && third_host_allow && !third_page_live && !third_post_admit
            && !protocol_fault, "late fault retracted earned original host permission");

        new_case("tail and seal are not two original retires");
        prior_view();
        ledger_retire_seen = 2'b01;
        tick();
        activate_pulse();
        check(protocol_fault && !third_route && !third_post_admit, "one true old retirement was enough");

        new_case("no same-edge predecessor or stale scope");
        prior_view();
        activate_pulse();
        check(protocol_fault && !third_route, "same-edge snapshot created the preceding certificate");

        new_case("certificate does not release old writer debt");
        prior_view();
        tick();
        warm_writer_result_valid = 1'b1;
        activate_pulse();
        check(protocol_fault && !third_route, "old B visible at handoff was rerouted");
        warm_writer_result_valid = 1'b0;
        third_activate_fire = 1'b1;
        tick();
        check(!third_route && protocol_fault, "late idle resurrected a refused handoff");

        new_case("current predecessor is independently required");
        prior_view();
        tick();
        ledger_drained_now = 1'b0;
        activate_pulse();
        check(protocol_fault && !third_route, "stale predecessor certificate ignored current loss");

        new_case("paid page identity is not current ledger ownership");
        live_third();
        two_staged();
        ledger_booked_epoch = FIRST_WARM;
        #1;
        check(third_route && !third_page_live && !third_post_admit && !third_host_allow,
            "foreign ledger authorization beside a live page");
        ledger_booked_epoch = THIRD;
        read_window_open = 1'b0;
        #1;
        check(!third_page_live && !third_post_admit, "closed stock reader qualified the next POST");

        new_case("actual LO B failure is a canonical paid one-write prefix");
        live_third();
        two_staged();
        post_take();
        offer_report(4'd1, 2'b01, 2'd3, 2'd0);
        tick();
        check(!third_host_allow && !protocol_fault, "held LO error was unauthenticated or granted");
        pay_report();
        tick();
        check(!third_host_allow && !protocol_fault, "paid LO failure synthesized a host grant");

        new_case("actual HI B failure has two paid B observations, no grant");
        live_third();
        two_staged();
        post_take();
        offer_report(4'd2, 2'b11, 2'd0, 2'd3);
        pay_report();
        tick();
        check(!third_host_allow && !protocol_fault && third_route,
            "paid HI failure was not distinct from a route fault");

        new_case("unowned early report and grant cannot requalify");
        live_third();
        two_staged();
        offer_report(4'd0, 2'b11, 2'd0, 2'd0);
        check(!third_post_admit, "unowned response allowed a same-edge fresh POST");
        third_post_fire = 1'b1;
        third_owner_host_allow = 1'b1;
        tick();
        {third_post_fire, third_owner_host_allow, third_post_rsp_valid} = '0;
        tick();
        check(protocol_fault && !third_host_allow && !third_post_admit,
            "early observation was credited or independently disappeared");

        new_case("paid foreign page reply cannot alias a captured POST");
        live_third();
        two_staged();
        post_take();
        good_stock_qualification();
        offer_report(4'd0, 2'b11, 2'd0, 2'd0);
        third_post_rsp_page_epoch = FIRST_WARM;
        third_post_rsp_ready = 1'b1;
        tick();
        check(protocol_fault && !third_host_allow && third_route, "foreign report paid local authority");
        third_post_rsp_page_epoch = THIRD;
        tick();
        third_post_rsp_valid = 1'b0;
        third_owner_host_allow = 1'b1;
        tick();
        check(!third_host_allow, "mutable foreign report became an earned host grant");

        new_case("held canonical fields may not be rewritten by another result");
        live_third();
        two_staged();
        post_take();
        offer_report(4'd2, 2'b11, 2'd0, 2'd3);
        tick();
        check(!protocol_fault, "known first response failed before mutation");
        {third_post_rsp_status, third_post_rsp_hi_bresp} = '0;
        good_stock_qualification();
        third_post_rsp_ready = 1'b1;
        tick();
        check(protocol_fault && !third_host_allow, "owned held failure turned into a successful pay");

        new_case("nominal good fields cannot stand in for stock qualification");
        live_third();
        two_staged();
        post_take();
        offer_report(4'd0, 2'b11, 2'd0, 2'd0);
        pay_report();
        check(protocol_fault && !third_host_allow, "nominal OK without committed tail384 was credited");

        new_case("late independent fault keeps true report observable but not releasable");
        live_third();
        two_staged();
        post_take();
        good_stock_qualification();
        offer_report(4'd0, 2'b11, 2'd0, 2'd0);
        tick();
        independent_fault = 1'b1;
        tick();
        pay_report();
        independent_fault = 1'b0;
        third_owner_host_allow = 1'b1;
        tick();
        check(third_route && !third_host_allow && !protocol_fault,
            "late temporarily low hard fault revived a forward grant");

        new_case("scope loss between actual report pay and later derivative grant");
        live_third();
        two_staged();
        post_take();
        good_stock_qualification();
        offer_report(4'd0, 2'b11, 2'd0, 2'd0);
        pay_report();
        page_active = 1'b0;
        tick();
        page_active = 1'b1;
        third_owner_host_allow = 1'b1;
        tick();
        check(third_route && !third_host_allow && !protocol_fault,
            "a vanished paid page silently reopened an unpublished grant");

        new_case("coordinated reset closes a held adverse lifetime");
        check(!third_route && !third_host_allow, "public scope survived reset");
        $display("P191_THIRD_POST_EPISODE_PASS checks=%0d cases=%0d", checks, cases);
        $finish;
    end
endmodule
