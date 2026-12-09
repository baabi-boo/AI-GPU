// SPDX-License-Identifier: Apache-2.0

// Standalone queue-owner boundary test. The register below models only the
// stock HI tail visibility edge. This does not run an AXI-Lite slave, a
// descriptor service, a completion writer or physical lease machinery.
module tb_p163_descriptor_stage_owner;
    localparam int CMD_WIDTH = 73;
    typedef struct packed {
        logic [63:0] ticket;
        logic [31:0] epoch;
        logic [CMD_WIDTH-1:0] command;
    } entry_t;

    localparam entry_t A = '{64'd64, 32'h1357_2468, {9'h101, 64'h25d4_c795_82a0_55c3}};
    localparam entry_t B = '{64'd128, 32'hf357_2468, {9'h086, 64'h3988_a9d3_019a_09dc}};
    localparam entry_t C = '{64'd192, 32'h1357_2468, {9'h18d, 64'ha441_0102_ba74_126c}};
    localparam entry_t RESTART = '{64'd64, 32'h0080_007b, {9'h012, 64'h351f_0cd6_21ef_21a3}};

    logic clk, reset, enable, stop_new, queue_clear, independent_fault;
    logic [63:0] committed_tail, hi_value;
    logic hi_commit;

    logic stage_valid, stage_ready;
    logic [63:0] stage_ticket;
    logic [31:0] stage_epoch;
    logic [CMD_WIDTH-1:0] stage_cmd;

    logic dispatch_valid, dispatch_ready;
    logic [63:0] dispatch_ticket;
    logic [31:0] dispatch_epoch;
    logic [CMD_WIDTH-1:0] dispatch_cmd;

    logic retire_valid, retire_ready, retire_reusable;
    logic [63:0] retire_ticket;
    logic [31:0] retire_epoch;

    logic [63:0] staged_tail, qualified_tail, retired_tail;
    logic [1:0] slot_live;
    logic dispatch_owed, busy, parked, protocol_fault;

    VX_dxa_v2_b2_descriptor_stage_owner #(.CMD_WIDTH(CMD_WIDTH)) u_dut (
        .clk, .reset, .enable, .stop_new, .queue_clear, .independent_fault,
        .committed_tail,
        .stage_valid, .stage_ready, .stage_ticket, .stage_epoch, .stage_cmd,
        .dispatch_valid, .dispatch_ready, .dispatch_ticket, .dispatch_epoch, .dispatch_cmd,
        .retire_valid, .retire_ready, .retire_ticket, .retire_epoch, .retire_reusable,
        .staged_tail, .qualified_tail, .retired_tail, .slot_live, .dispatch_owed,
        .busy, .parked, .protocol_fault
    );

    // Changes only after the shared physical edge, never before a coincident
    // stage READY sample. The DUT must compare the observed tail to its own
    // previously eligible history, not to this test's proposed value.
    always_ff @(posedge clk) begin
        if (reset)
            committed_tail <= '0;
        else if (hi_commit)
            committed_tail <= hi_value;
    end

    entry_t accepted[3];
    int pushed, issued, paid, checks, cases, cycle;
    string scenario;

    task automatic check(input logic ok, input string why);
        checks++;
        if (ok !== 1'b1)
            $fatal(1, "%s c%0d: %s", scenario, cycle, why);
    endtask

    task automatic expect_offer(input entry_t item);
        check(dispatch_valid && ({dispatch_ticket, dispatch_epoch, dispatch_cmd} === item),
            "original full dispatch tuple must remain offered");
    endtask

    task automatic expect_frontiers(
        input logic [63:0] staged, qualified, retired, input logic [1:0] slots
    );
        check({staged_tail, qualified_tail, retired_tail, slot_live} ===
            {staged, qualified, retired, slots}, "exact frontiers and live physical slots");
    endtask

    task automatic expect_counts(input int stages, sends, receipts);
        check(pushed == stages && issued == sends && paid == receipts,
            "unexpected actual stage/dispatch/retire edge counts");
    endtask

    // Ledger is built strictly from public transfers. Compare against the
    // older ledger before crediting this edge, not from the DUT's pointers.
    task automatic step();
        bit stage_fire, dispatch_fire, retire_fire;
        #1;
        if (!reset) begin
            check(staged_tail == (64'(pushed) * 64'd64) &&
                retired_tail == (64'(paid) * 64'd64), "frontiers must follow actual edge counts");
            check($countones(slot_live) == (pushed - paid) && busy == (pushed != paid) &&
                dispatch_owed == (issued != paid), "precise retained ownership at the pins");
            stage_fire = (stage_valid === 1'b1) && (stage_ready === 1'b1);
            dispatch_fire = (dispatch_valid === 1'b1) && (dispatch_ready === 1'b1);
            retire_fire = (retire_valid === 1'b1) && (retire_ready === 1'b1);
            if (dispatch_fire) begin
                check(issued == paid && issued < pushed, "dispatch needs earlier capture and no old debt");
                check({dispatch_ticket, dispatch_epoch, dispatch_cmd} === accepted[issued],
                    "accepted dispatch must be the original oldest staged record");
            end
            if (retire_fire) begin
                check(issued == (paid + 1), "reusable proof needs an earlier actual dispatch");
                check(retire_reusable && (retire_ticket === accepted[paid].ticket) &&
                    (retire_epoch === accepted[paid].epoch), "retire must match the full oldest identity");
            end
            if (stage_fire) begin
                check(pushed < $size(accepted), "fixture history exceeded");
                check((pushed - paid) < 2, "edge must not borrow the retiring slot");
                check(stage_ticket == ((64'(pushed) + 64'd1) * 64'd64), "exact staged end ticket");
                accepted[pushed] = '{stage_ticket, stage_epoch, stage_cmd};
            end
            pushed += int'(stage_fire);
            issued += int'(dispatch_fire);
            paid += int'(retire_fire);
        end
        clk = 1'b1;
        #1;
        clk = 1'b0;
        cycle++;
        #1;
    endtask

    task automatic start_case(input string name);
        scenario = name;
        cases++;
        cycle = 0;
        {pushed, issued, paid} = '0;
        clk = 0;
        reset = 1;
        enable = 1;
        stop_new = 0;
        queue_clear = 0;
        independent_fault = 0;
        {hi_commit, hi_value} = '0;
        {stage_valid, stage_ticket, stage_epoch, stage_cmd} = '0;
        dispatch_ready = 0;
        {retire_valid, retire_ticket, retire_epoch, retire_reusable} = '0;
        step();
        check(!stage_ready && !dispatch_valid && !retire_ready && !dispatch_owed &&
            !busy && !parked && !protocol_fault, "nothing transfers or survives in coordinated reset");
        expect_frontiers(0, 0, 0, 2'b00);
        reset = 0;
        #1;
        check(committed_tail == 0 && !busy && !parked && !protocol_fault,
            "coordinated tail and owner reset leave an empty, usable queue");
    endtask

    task automatic drive_stage(input entry_t item);
        stage_valid = 1;
        {stage_ticket, stage_epoch, stage_cmd} = item;
    endtask

    task automatic push(input entry_t item);
        drive_stage(item);
        #1;
        check(stage_ready && !parked, "sequential staged record must actually be accepted");
        step();
        stage_valid = 0;
        #1;
    endtask

    task automatic write_hi(input logic [63:0] tail);
        hi_commit = 1;
        hi_value = tail;
        step();
        hi_commit = 0;
        #1;
        check(committed_tail === tail, "modeled committed tail changes on the HI edge");
    endtask

    task automatic proof(input logic [63:0] ticket, input logic [31:0] epoch, input bit reusable);
        retire_ticket = ticket;
        retire_epoch = epoch;
        retire_reusable = reusable;
        retire_valid = 1;
    endtask

    task automatic finish_record(input logic [63:0] ticket, input logic [31:0] epoch);
        proof(ticket, epoch, 1'b1);
        #1;
        check(retire_ready && dispatch_owed && !dispatch_valid, "accept an exact previously owed reusable proof");
        step();
        retire_valid = 0;
        #1;
        check(retired_tail === ticket && !dispatch_owed && !dispatch_valid,
            "payment clears only old debt; no same-edge next dispatch");
    endtask

    task automatic send_record(input entry_t item);
        expect_offer(item);
        dispatch_ready = 1;
        step();
        dispatch_ready = 0;
        #1;
        check(!dispatch_valid && dispatch_owed, "old offer has turned into actual accepted debt");
    endtask

    task automatic book_one(input entry_t item);
        push(item);
        write_hi(item.ticket);
        check(!parked && !dispatch_valid && (qualified_tail == 0), "legal aged ticket awaits validation");
        step();
        check((qualified_tail == item.ticket) && !dispatch_valid, "qualification is not dispatch");
        step();
        expect_offer(item);
    endtask

    task automatic ordered_reuse();
        start_case("two slots, ordered dispatch, no same-edge reuse");
        push(A);
        expect_frontiers(64, 0, 0, 2'b01);
        check(!dispatch_valid, "a trusted stage is not a committed doorbell");

        // Book B on the physical HI edge for A. A is old enough; B has
        // no authorization from that HI despite its own real capture.
        drive_stage(B);
        hi_commit = 1;
        hi_value = A.ticket;
        #1;
        check(stage_ready && committed_tail == 0, "prior A and incoming B before actual HI");
        step();
        stage_valid = 0;
        hi_commit = 0;
        #1;
        expect_frontiers(128, 0, 0, 2'b11);
        check(!parked && !dispatch_valid && committed_tail == A.ticket, "only older A is legal on that HI");
        step();
        expect_frontiers(128, 64, 0, 2'b11);
        check(!dispatch_valid, "published older tail is not a combinational offer");
        step();
        expect_offer(A);

        drive_stage(C);
        #1;
        check(!stage_ready && !parked, "third correct tuple backpressured without fault");
        write_hi(B.ticket);
        step();
        expect_frontiers(128, 128, 0, 2'b11);
        expect_offer(A);
        write_hi(B.ticket);
        expect_offer(A);
        expect_frontiers(128, 128, 0, 2'b11);
        expect_counts(2, 0, 0);

        // Even anticipatory matching fields on an invalid proof channel are
        // not an entitlement to READY before the actual dispatch take.
        {retire_ticket, retire_epoch, retire_reusable} = {A.ticket, A.epoch, 1'b1};
        #1;
        check(!retire_ready && !stage_ready, "no old proof READY or slot reuse before actual dispatch");
        send_record(A);
        proof(A.ticket, A.epoch, 1'b1);
        #1;
        check(retire_ready && !stage_ready && !dispatch_valid, "can't use retiring slot on the payment edge");
        step();
        retire_valid = 0;
        #1;
        expect_frontiers(128, 128, 64, 2'b10);
        check(stage_ready && !dispatch_valid, "freed slot is visible only after payment");
        step();
        stage_valid = 0;
        #1;
        expect_frontiers(192, 128, 64, 2'b11);
        expect_offer(B);

        send_record(B);
        finish_record(B.ticket, B.epoch);
        write_hi(B.ticket);
        step();
        expect_frontiers(192, 128, 128, 2'b01);
        check(!dispatch_valid && !dispatch_owed && !parked, "repeated older tail cannot dispatch younger C");
        expect_counts(3, 2, 2);

        write_hi(C.ticket);
        step();
        check(!dispatch_valid, "later C still needs its own registered offer");
        step();
        send_record(C);
        finish_record(C.ticket, C.epoch);
        write_hi(C.ticket);
        repeat (2) step();
        expect_frontiers(192, 192, 192, 2'b00);
        expect_counts(3, 3, 3);
        check(!dispatch_valid && !busy && !parked, "repeat is idempotent after all exact payments");
    endtask

    task automatic simultaneous_hi();
        start_case("same physical stage and HI must never qualify");
        drive_stage(A);
        dispatch_ready = 1;
        hi_commit = 1;
        hi_value = A.ticket;
        #1;
        check(stage_ready && !parked && committed_tail == 0, "before N both stage and HI are genuine");
        step();
        stage_valid = 0;
        hi_commit = 0;
        #1;
        check(committed_tail == A.ticket && parked && protocol_fault && !dispatch_valid,
            "N+1 sees a tail unsupported by previously staged data");
        expect_frontiers(64, 0, 0, 2'b01);
        repeat (4) step();
        expect_frontiers(64, 0, 0, 2'b01);
        check(parked && protocol_fault && !dispatch_owed && !dispatch_valid,
            "aging into alignment later may not authorize refused HI");
        expect_counts(1, 0, 0);
    endtask

    task automatic soft_stop(input bit disable_enable);
        start_case(disable_enable ? "disable enable with old offer" : "stop_new with old offer");
        push(A);
        push(B);
        write_hi(B.ticket);
        step();
        step();
        expect_offer(A);
        if (disable_enable)
            enable = 0;
        else
            stop_new = 1;
        drive_stage(C);
        #1;
        expect_offer(A);
        check(!stage_ready && !parked && !protocol_fault, "soft stop preserves already exposed original");
        step();
        send_record(A);
        finish_record(A.ticket, A.epoch);
        repeat (2) step();
        expect_frontiers(128, 128, 64, 2'b10);
        check(!stage_ready && !dispatch_valid && !parked, "soft closure after payment, even with free slot");
        expect_counts(2, 1, 1);
        enable = 1;
        stop_new = 0;
        #1;
        check(stage_ready && !dispatch_valid, "fresh ingress can now take; issue remains registered");
        step();
        stage_valid = 0;
        #1;
        send_record(B);
        finish_record(B.ticket, B.epoch);
        expect_frontiers(192, 128, 128, 2'b01);
        expect_counts(3, 2, 2);
    endtask

    task automatic held_hard_stop(input bit clear_path);
        start_case(clear_path ? "unsupported clear with old offer" : "independent fault with old offer");
        book_one(A);
        drive_stage(B);
        #1;
        check(stage_ready, "spare slot genuinely eligible immediately before hard stop");
        queue_clear = clear_path;
        independent_fault = !clear_path;
        #1;
        expect_offer(A);
        check(!stage_ready && parked && (protocol_fault == clear_path) && !dispatch_owed,
            "hard closure vetoes only fresh work; classify unsupported clear separately");
        step();
        queue_clear = 0;
        independent_fault = 0;
        #1;
        expect_offer(A);
        check(!stage_ready && parked && (protocol_fault == clear_path), "hard closure must stick");
        step();
        send_record(A);
        proof(A.ticket, A.epoch, 1'b1);
        #1;
        check(!retire_ready && parked && (protocol_fault == clear_path),
            "hard park does not manufacture slot release even after true old dispatch");
        step();
        retire_valid = 0;
        #1;
        expect_frontiers(64, 64, 0, 2'b01);
        expect_counts(1, 1, 0);
        check(dispatch_owed && busy && parked, "reset, not clear, is required for that retained debt");
    endtask

    typedef enum logic [1:0] {BAD_TICKET, BAD_EPOCH, NOT_REUSABLE, EARLY_PROOF} late_case_t;

    task automatic refuse_proof(input late_case_t reason, input string name);
        start_case(name);
        book_one(A);
        if (reason != EARLY_PROOF)
            send_record(A);
        // Flip only the top bit. Truncating proof comparisons to low IDs or
        // choosing a slot from the observed proof would miss these cases.
        proof(reason == BAD_TICKET ? (A.ticket ^ 64'h8000_0000_0000_0000) : A.ticket,
              reason == BAD_EPOCH ? (A.epoch ^ 32'h8000_0000) : A.epoch,
              reason != NOT_REUSABLE);
        dispatch_ready = reason == EARLY_PROOF;
        #1;
        check(!retire_ready && parked && (protocol_fault == (reason != NOT_REUSABLE)),
            "bad, premature or known nonreusable observation cannot pay");
        if (reason == EARLY_PROOF) begin
            expect_offer(A);
            check(!dispatch_owed, "cannot borrow the simultaneous original dispatch edge");
        end
        step();
        dispatch_ready = 0;
        retire_valid = 0;
        #1;
        check(dispatch_owed && !dispatch_valid && parked, "old accepted debt remains");
        proof(A.ticket, A.epoch, 1'b1);
        #1;
        check(!retire_ready && (protocol_fault == (reason != NOT_REUSABLE)),
            "later valid exact proof cannot legalize sticky refusal");
        step();
        retire_valid = 0;
        #1;
        expect_frontiers(64, 64, 0, 2'b01);
        expect_counts(1, 1, 0);
    endtask

    task automatic refuse_tail(input logic [63:0] bad_value, input string name);
        start_case(name);
        book_one(A);
        write_hi(bad_value);
        expect_offer(A);
        check(parked && protocol_fault, "invalid observed tail is not another authorization");
        step();
        write_hi(A.ticket);
        expect_offer(A);
        step();
        expect_frontiers(64, 64, 0, 2'b01);
        expect_counts(1, 0, 0);
        check(parked && protocol_fault && !dispatch_owed,
            "return to aligned historical value doesn't clear the refusal");
    endtask

    initial begin
        checks = 0;
        cases = 0;
        ordered_reuse();
        simultaneous_hi();
        soft_stop(1'b0);
        soft_stop(1'b1);
        held_hard_stop(1'b1);
        refuse_proof(BAD_TICKET, "wrong full retire ticket");
        refuse_proof(BAD_EPOCH, "wrong full retire epoch");
        refuse_proof(NOT_REUSABLE, "known matched nonreusable terminal");
        refuse_proof(EARLY_PROOF, "premature exact proof on actual dispatch edge");
        refuse_tail(64'd0, "decreasing observed tail");
        refuse_tail(64'd65, "unaligned observed tail");
        held_hard_stop(1'b0);
        start_case("coordinated reset after hard-parked accepted debt");
        book_one(RESTART);
        send_record(RESTART);
        finish_record(RESTART.ticket, RESTART.epoch);
        expect_frontiers(64, 64, 64, 2'b00);
        expect_counts(1, 1, 1);
        check(!busy && !parked && !protocol_fault, "exact new reset-era record paid");
        $display("PASS p163_descriptor_stage_owner checks=%0d scenarios=%0d", checks, cases);
        $finish;
    end
endmodule
