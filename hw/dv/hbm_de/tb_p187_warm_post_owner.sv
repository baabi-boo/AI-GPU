// SPDX-License-Identifier: Apache-2.0

// Pin-level owner proof. The writer events are modeled at its typed boundary;
// this fixture does not perform an AXI-Lite register write or a queue dispatch.
module tb_p187_warm_post_owner;
    localparam logic [31:0] EPOCH = 32'h8421_d17c;
    localparam logic [2:0] LO = 3'd6, HI = 3'd5;
    logic clk = 0, reset = 1;
    logic independent_fault, page_active;
    logic [31:0] page_epoch, post_page_epoch;
    logic [63:0] staged_tail, qualified_tail, retired_tail;
    logic [1:0] slot_live;
    logic post_valid;
    wire post_ready;
    wire writer_req_valid;
    logic writer_req_ready;
    wire [2:0] writer_req_kind;
    logic writer_taken;
    logic [2:0] writer_taken_kind;
    logic writer_result_valid;
    wire writer_result_ready;
    logic [2:0] writer_result_kind;
    logic [1:0] writer_result_bresp;
    wire post_rsp_valid;
    logic post_rsp_ready;
    wire [31:0] post_rsp_page_epoch;
    wire [3:0] post_rsp_status;
    wire [1:0] post_rsp_paid_mask, post_rsp_lo_bresp, post_rsp_hi_bresp;
    wire warm_host_allow, busy, parked, protocol_fault;
    VX_dxa_v2_b2_warm_post_owner dut (.*);

    int cases = 0, checks = 0, cycles = 0;
    int books = 0, requests = 0, joins = 0, b_pays = 0, reports = 0, permits = 0;
    bit allow_prev = 0;

    task automatic ck(input bit good, input string why);
        if (!good)
            $fatal(1,"case %0d cycle %0d: %s", cases, cycles, why);
        checks++;
    endtask

    task automatic tick;
        #2;
        if (!reset) begin
            if (post_valid && post_ready) books++;
            if (writer_req_valid && writer_req_ready) requests++;
            // True internal receipt consumption, not raw taken presentation.
            if (dut.halves_paid) joins++;
            if (writer_result_valid && writer_result_ready) b_pays++;
            if (post_rsp_valid && post_rsp_ready) reports++;
        end
        clk = 1;
        #2;
        if (!reset && warm_host_allow && !allow_prev)
            permits++;
        allow_prev = warm_host_allow;
        clk = 0;
        #1;
        cycles++;
    endtask

    task automatic blank;
        reset = 1;
        independent_fault = 0;
        page_active = 0;
        page_epoch = EPOCH;
        staged_tail = 256;
        qualified_tail = 128;
        retired_tail = 128;
        slot_live = 3;
        post_valid = 0;
        post_page_epoch = EPOCH;
        writer_req_ready = 0;
        writer_taken = 0;
        writer_taken_kind = 0;
        writer_result_valid = 0;
        writer_result_kind = 0;
        writer_result_bresp = 0;
        post_rsp_ready = 0;
        tick();
        ck(!post_ready && !writer_req_valid && !writer_result_ready && !post_rsp_valid
            && !warm_host_allow && !busy && !parked && !protocol_fault,
            "coordinated reset did not clear both transport owners");
        reset = 0;
        #1;
    endtask

    task automatic start_case;
        cases++;
        blank();
        page_active = 1;
    endtask

    task automatic book;
        post_valid = 1;
        #1;
        ck(post_ready && !writer_req_valid && !post_rsp_valid && !warm_host_allow,
            "local book was not isolated from the real writer/output");
        tick();
        post_valid = 0;
        #1;
        ck(busy && !post_ready && !writer_req_valid && !post_rsp_valid && !warm_host_allow,
            "booking acquired an unexposed lower request or granted host");
    endtask

    task automatic offer(input logic [2:0] k);
        tick();
        ck(writer_req_valid && writer_req_kind == k && !writer_result_ready
            && !warm_host_allow && !post_rsp_valid, "wrong fixed or premature writer offer");
    endtask

    task automatic take_req;
        writer_req_ready = 1;
        tick();
        writer_req_ready = 0;
        #1;
        ck(!writer_req_valid && !warm_host_allow && !post_rsp_valid,
            "writer booking was treated as its physical join or terminal");
    endtask

    task automatic join_word(input logic [2:0] k);
        writer_taken = 1;
        writer_taken_kind = k;
        #1;
        ck(dut.halves_paid && !writer_result_ready,
            "typed split join without earlier request, or same-edge B readiness");
        tick();
        writer_taken = 0;
        #1;
    endtask

    task automatic pay_b(input logic [2:0] k,input logic [1:0] code);
        writer_result_kind = k;
        writer_result_bresp = code;
        writer_result_valid = 1;
        #1;
        ck(writer_result_ready && !warm_host_allow, "own typed writer B could not pay");
        tick();
        writer_result_valid = 0;
        #1;
    endtask

    task automatic low_ok;
        book();
        offer(LO);
        take_req();
        join_word(LO);
        pay_b(LO,0);
        ck(!writer_req_valid && !post_rsp_valid && !warm_host_allow,
            "LO B skipped the registered pre-exposure HI gate");
    endtask

    task automatic high_join;
        offer(HI);
        take_req();
        join_word(HI);
    endtask

    task automatic rsp(input logic [3:0] status,input logic [1:0] mask,
                       input logic [1:0] low_code,input logic [1:0] high_code);
        ck(post_rsp_valid && busy && !post_ready && !writer_req_valid && !warm_host_allow
            && post_rsp_page_epoch == EPOCH && post_rsp_status == status
            && post_rsp_paid_mask == mask && post_rsp_lo_bresp == low_code
            && post_rsp_hi_bresp == high_code, "wrong held aggregate POST receipt");
    endtask

    task automatic pay_closed;
        post_rsp_ready = 1;
        tick();
        ck(!post_rsp_valid && !warm_host_allow && !busy && parked,
            "failed/interrupted typed post paid as host authority");
    endtask

    initial begin
        // 1: reject stale/unpaid/incomplete scope, then perform both real
        // typed subtransactions and hold the aggregate. HI qualification may
        // already have happened without any B or warm-host permit.
        start_case();
        page_active = 0;
        post_valid = 1;
        tick();
        ck(!post_ready && !busy && !writer_req_valid && !post_rsp_valid,
            "unpaid page qualified a post");
        post_valid = 0;
        page_active = 1;
        post_page_epoch = EPOCH ^ 32'h0000_0100;
        post_valid = 1;
        repeat (2) begin
            tick();
            ck(!post_ready && !busy && !writer_req_valid && !post_rsp_valid,
                "stale upper page escaped known matching epoch");
        end
        post_valid = 0;
        post_page_epoch = EPOCH;
        staged_tail = 192;
        post_valid = 1;
        tick();
        ck(!post_ready && !busy && !writer_req_valid && !post_rsp_valid,
            "single real stage qualified two-entry post");
        post_valid = 0;
        staged_tail = 256;
        slot_live = 1;
        #1;
        ck(!post_ready,"wrong slot custody qualified post");
        slot_live = 3;
        book();
        offer(LO);
        repeat (2) begin
            tick();
            ck(writer_req_valid && writer_req_kind == LO && !post_rsp_valid,
                "stalled fixed LO offer changed");
        end
        take_req();
        repeat (2) begin
            tick();
            ck(!writer_req_valid && !writer_result_ready && !post_rsp_valid,
                "prospective writer or held raw booking invented AW/W join");
        end
        join_word(LO);
        writer_result_kind = LO;
        #1;
        ck(writer_result_ready && !writer_result_valid && !writer_req_valid,
            "prospective B ready not distinguishable from pay");
        tick();
        ck(!writer_req_valid && !post_rsp_valid,"prospective B ready launched HI");
        pay_b(LO,0);
        high_join();
        qualified_tail = 256;
        repeat (4) begin
            tick();
            ck(!post_rsp_valid && !warm_host_allow && !parked,
                "legitimate HI qualification before paid B is neither a fault nor a report");
        end
        pay_b(HI,0);
        ck(!post_rsp_valid && !warm_host_allow, "HI B did not have a separate checked frontier edge");
        tick();
        repeat (3) begin
            rsp(0,3,0,0);
            tick();
        end
        post_rsp_ready = 1;
        #1;
        ck(!warm_host_allow, "same-edge REPORT offer gave warm host permission");
        tick();
        ck(warm_host_allow && !post_rsp_valid && !parked && !busy, "true aggregate public pay lost");
        retired_tail = 192;
        slot_live = 2;
        tick();
        retired_tail = 256;
        slot_live = 0;
        post_valid = 1;
        tick();
        ck(warm_host_allow && !protocol_fault && !post_ready && !writer_req_valid,
            "ordinary retirement changed old entitlement or reused the owner");
        independent_fault = 1;
        tick();
        ck(warm_host_allow && parked && !post_ready,
            "later independent fault retracted already earned exact warm report route");

        // 2: no writer work when a booked command loses safety before offer.
        start_case();
        book();
        independent_fault = 1;
        tick();
        rsp(4,0,0,0);
        pay_closed();

        // 3: authentic failed LO pays its own B only; no HI follows.
        start_case();
        book(); offer(LO); take_req(); join_word(LO);
        pay_b(LO,2);
        rsp(1,1,2,0);
        tick();
        rsp(1,1,2,0);
        ck(!protocol_fault && qualified_tail == 128,"known LO error was not separate");
        pay_closed();

        // 4: failed HI has already become visible without constituting
        // outward success; this owner cannot revert the real tail.
        start_case();
        low_ok(); high_join();
        qualified_tail = 256;
        tick();
        ck(!post_rsp_valid && !warm_host_allow && !parked, "HI effect mistaken for B");
        pay_b(HI,3);
        rsp(2,3,0,3);
        ck(!protocol_fault && qualified_tail == 256,"known HI error became rollback or protocol");
        pay_closed();

        // 5: two actual OK B receipts without the real qualified frontier
        // do not constitute successful queue authorization.
        start_case();
        low_ok(); high_join();
        pay_b(HI,0);
        tick();
        rsp(3,3,0,0);
        qualified_tail = 256;
        tick();
        rsp(3,3,0,0);
        ck(protocol_fault,"late qualified frontier repaired a failed proof");
        pay_closed();

        // 6: early join/B and foreign owned B cannot become authoritative
        // just from an FSM advance or editing an asserted reply's kind.
        start_case();
        book(); offer(LO);
        writer_req_ready = 1;
        writer_taken = 1;
        writer_taken_kind = LO;
        writer_result_valid = 1;
        writer_result_kind = LO;
        #1;
        ck(!dut.halves_paid && !writer_result_ready,"exact coincident early replies paid at book");
        tick();
        writer_req_ready = 0;
        repeat (3) begin
            ck(!dut.halves_paid && !writer_result_ready && protocol_fault
                && busy && !post_rsp_valid, "early held heads later requalified");
            tick();
        end
        writer_taken = 0;
        writer_result_valid = 0;
        tick();
        join_word(LO);
        writer_result_kind = HI;
        writer_result_valid = 1;
        tick();
        ck(!writer_result_ready && !post_rsp_valid && busy,"foreign owned B was accepted");
        writer_result_kind = LO;
        #1;
        ck(!writer_result_ready,"mutating the refused B while valid regained authority");
        writer_result_valid = 0;
        tick();
        pay_b(LO,0);
        rsp(3,1,0,0);
        pay_closed();

        // 7 and 8: after either previously exposed lower offer, a late
        // page or transport fault must not retract it or its real debt.
        for (int high = 0; high < 2; high++) begin
            start_case();
            if (high == 0) begin
                book();
                offer(LO);
            end else begin
                low_ok();
                offer(HI);
            end
            tick();
            if (high == 0) page_active = 0;
            else independent_fault = 1;
            tick();
            ck(writer_req_valid && writer_req_kind == ((high == 0) ? LO : HI) && parked,
                "late fault retracted an already stalled exact writer offer");
            take_req();
            join_word((high == 0) ? LO : HI);
            if (high != 0) qualified_tail = 256;
            pay_b((high == 0) ? LO : HI,0);
            rsp(4,(high == 0) ? 2'd1 : 2'd3,0,0);
            ck(!protocol_fault,"authentic older B/authority loss was not independent transport");
            pay_closed();
        end

        // 9: held OK history is immutable under later safety loss, but
        // cannot register a new host authorization when actually paid.
        start_case();
        low_ok(); high_join();
        qualified_tail = 256;
        pay_b(HI,0);
        tick();
        rsp(0,3,0,0);
        independent_fault = 1;
        tick();
        rsp(0,3,0,0);
        ck(parked,"late independent fault was not retained");
        pay_closed();

        // 10: premature qualified tail with no real HI is a protocol fault,
        // not a shortcut to work or another testbench-generated POST.
        start_case();
        book();
        qualified_tail = 256;
        tick();
        rsp(3,0,0,0);
        ck(protocol_fault,"qualification without earlier HI was accepted");
        pay_closed();

        // 11: preserve unpayable debt across a permanently foreign B
        // until coordinated reset, rather than synthesizing any completion.
        start_case();
        book(); offer(LO); take_req(); join_word(LO);
        writer_result_kind = HI;
        writer_result_valid = 1;
        repeat (4) begin
            tick();
            ck(busy && parked && protocol_fault && !writer_result_ready && !post_rsp_valid
                && !warm_host_allow && !writer_req_valid,
                "unmatched permanently held B synthesized a report or released its old debt");
        end
        blank();
        ck(books == 11 && requests == 14 && joins == 14 && b_pays == 13
            && reports == 10 && permits == 1, "real isolated edge accounting mismatch");
        $display("P187_WARM_POST_OWNER_PASS checks=%0d cases=%0d bookings=%0d requests=%0d joins=%0d b_pays=%0d reports=%0d permits=%0d",
                 checks,cases,books,requests,joins,b_pays,reports,permits);
        $finish;
    end
endmodule
