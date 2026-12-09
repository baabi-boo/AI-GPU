// SPDX-License-Identifier: Apache-2.0

// Isolated receipt/admission oracle. Stock windows, media and queue state
// are not instantiated; the test drives their exact trusted pin contract.
module tb_p190_repeat_metadata_admission;
    logic clk;
    logic reset;
    logic independent_fault;
    logic first_activate_fire;
    logic [31:0] first_from_epoch;
    logic [31:0] first_to_epoch;
    logic [31:0] page_epoch;
    logic read_window_open;
    logic ledger_booked;
    logic [31:0] ledger_booked_epoch;
    logic [63:0] ledger_booked_base;
    logic [63:0] ledger_last_ticket;
    logic ledger_drained_now;
    logic ledger_sealed_valid;
    logic [31:0] ledger_sealed_epoch;
    logic [63:0] ledger_sealed_end_ticket;
    logic [63:0] staged_tail;
    logic [63:0] qualified_tail;
    logic [63:0] retired_tail;
    logic [1:0] slot_live;
    logic dispatch_owed;
    logic queue_busy;
    logic [31:0] repeat_from_epoch;
    logic [31:0] repeat_to_epoch;
    logic repeat_take;
    logic repeat_rsp_valid;
    logic repeat_rsp_ready;
    logic [31:0] repeat_rsp_from_epoch;
    logic [31:0] repeat_rsp_to_epoch;
    logic [3:0] repeat_rsp_status;
    logic [3:0] repeat_rsp_paid_mask;
    logic repeat_rsp_revoke_paid;
    logic repeat_rsp_install_paid;
    logic repeat_activate_fire;
    wire first_activated;
    wire repeat_admit;
    wire repeat_owned;
    wire repeat_activate_allowed;
    wire repeat_released;
    wire repeat_failed;
    wire repeat_page_permit;
    wire result_paid;
    wire [3:0] result_status;
    wire [3:0] result_paid_mask;
    wire result_revoke_paid;
    wire result_install_paid;
    wire protocol_fault;
    wire transport_fault;

    VX_dxa_v2_b2_repeat_metadata_admission dut (.*);

    localparam logic [31:0] COLD = 32'h2165;
    localparam logic [31:0] FIRST_WARM = 32'h4165;
    localparam logic [31:0] SECOND_WARM = 32'h6165;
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
        independent_fault = '0;
        first_activate_fire = '0;
        first_from_epoch = '0;
        first_to_epoch = '0;
        page_epoch = '0;
        read_window_open = '0;
        ledger_booked = '0;
        ledger_booked_epoch = '0;
        ledger_booked_base = '0;
        ledger_last_ticket = '0;
        ledger_drained_now = '0;
        ledger_sealed_valid = '0;
        ledger_sealed_epoch = '0;
        ledger_sealed_end_ticket = '0;
        staged_tail = '0;
        qualified_tail = '0;
        retired_tail = '0;
        slot_live = '0;
        dispatch_owed = '0;
        queue_busy = '0;
        repeat_from_epoch = '0;
        repeat_to_epoch = '0;
        repeat_take = '0;
        repeat_rsp_valid = '0;
        repeat_rsp_ready = '0;
        repeat_rsp_from_epoch = '0;
        repeat_rsp_to_epoch = '0;
        repeat_rsp_status = '0;
        repeat_rsp_paid_mask = '0;
        repeat_rsp_revoke_paid = '0;
        repeat_rsp_install_paid = '0;
        repeat_activate_fire = '0;
        tick();
        tick();
        reset = 1'b0;
        #1;
        check(!first_activated && !repeat_admit && !repeat_owned && !repeat_activate_allowed
              && !repeat_released && !repeat_failed && !repeat_page_permit && !result_paid
              && !protocol_fault && !transport_fault, "coordinated reset begins without authority");
    endtask

    task automatic first_page();
        first_from_epoch = COLD;
        first_to_epoch = FIRST_WARM;
        page_epoch = COLD;
        read_window_open = 1'b1;
        tick();
        check(!first_activated && !repeat_admit, "warm offered fields alone are not a paid activation");
        first_activate_fire = 1'b1;
        tick();
        first_activate_fire = 1'b0;
        page_epoch = FIRST_WARM;
        #1;
        check(first_activated && !repeat_admit && !repeat_owned, "genuine first activation is historical only");
    endtask

    task automatic exact_old_context();
        page_epoch = FIRST_WARM;
        read_window_open = 1'b1;
        ledger_booked = 1'b1;
        ledger_booked_epoch = FIRST_WARM;
        ledger_booked_base = 64'd128;
        ledger_last_ticket = 64'd256;
        ledger_drained_now = 1'b1;
        ledger_sealed_valid = 1'b1;
        ledger_sealed_epoch = FIRST_WARM;
        ledger_sealed_end_ticket = 64'd256;
        {staged_tail, qualified_tail, retired_tail} = {3{64'd256}};
        {slot_live, dispatch_owed, queue_busy} = '0;
        repeat_from_epoch = FIRST_WARM;
        repeat_to_epoch = SECOND_WARM;
        #1;
    endtask

    task automatic accept_rotate();
        #1;
        check(repeat_admit && !repeat_owned && !result_paid, "current exact first pair permits this candidate");
        tick();
        check(repeat_admit && !repeat_owned, "unaccepted candidate does not book");
        repeat_take = 1'b1;
        tick();
        repeat_take = 1'b0;
        #1;
        check(repeat_owned && !repeat_admit && !repeat_released && !repeat_failed && !result_paid,
              "true original join books one retained second rotation");
        // Falling read open is legitimate during the paid revoke/reseed.
        read_window_open = 1'b0;
        tick();
        check(repeat_owned && !protocol_fault && !transport_fault, "expected reader closure is not a lost old generation");
    endtask

    task automatic ready_to_book();
        first_page();
        exact_old_context();
        accept_rotate();
    endtask

    task automatic drive_reply(input logic [3:0] status, input logic [3:0] mask,
                               input bit revoke_paid, input bit install_paid);
        repeat_rsp_valid = 1'b1;
        repeat_rsp_from_epoch = FIRST_WARM;
        repeat_rsp_to_epoch = SECOND_WARM;
        repeat_rsp_status = status;
        repeat_rsp_paid_mask = mask;
        repeat_rsp_revoke_paid = revoke_paid;
        repeat_rsp_install_paid = install_paid;
    endtask

    task automatic check_old_result(input logic [3:0] status, input logic [3:0] mask,
                                    input bit revoke_paid, input bit install_paid);
        check(result_paid && result_status == status && result_paid_mask == mask
              && result_revoke_paid == revoke_paid && result_install_paid == install_paid,
              "preserved exact paid original outcome");
    endtask

    task automatic new_current_page();
        // Both stock lifecycle and P189 update on the real paid activation.
        page_epoch = SECOND_WARM;
        ledger_booked_epoch = SECOND_WARM;
        ledger_booked_base = 64'd256;
        ledger_last_ticket = 64'd384;
        ledger_drained_now = 1'b0;
    endtask

    initial begin
        new_case("live ledger and real first generation both necessary");
        exact_old_context();
        tick();
        check(!first_activated && !repeat_admit, "standalone current/tail certificate is not first activation");
        ledger_booked = 1'b0;
        ledger_drained_now = 1'b0;
        ledger_sealed_valid = 1'b0;
        first_page();
        exact_old_context();
        ledger_drained_now = 1'b0;
        tick();
        check(!repeat_admit && !protocol_fault, "historical 256 seal is not current drain");
        ledger_drained_now = 1'b1;
        ledger_sealed_epoch = COLD;
        tick();
        check(!repeat_admit && !protocol_fault, "wrong seal epoch cannot be used");
        ledger_sealed_epoch = FIRST_WARM;
        ledger_booked_epoch = COLD;
        tick();
        check(!repeat_admit, "same sealed epoch does not fix a foreign live ledger");
        ledger_booked_epoch = FIRST_WARM;
        ledger_booked_base = 0;
        tick();
        check(!repeat_admit, "old cold scope is not the first warm pair");
        ledger_booked_base = 128;
        retired_tail = 192;
        slot_live = 2'b10;
        dispatch_owed = 1'b1;
        queue_busy = 1'b1;
        tick();
        check(!repeat_admit && !protocol_fault, "genuine old job debt is wait, not denial");
        exact_old_context();
        repeat_from_epoch = COLD;
        tick();
        check(!repeat_admit && !protocol_fault, "stale page candidate not accepted");
        repeat_from_epoch = FIRST_WARM;
        repeat_to_epoch = FIRST_WARM;
        tick();
        check(!repeat_admit && !protocol_fault, "equal epoch cannot rearm");
        repeat_to_epoch = SECOND_WARM;
        accept_rotate();
        check(repeat_owned && !repeat_failed, "balanced frontier admits only real newer request");

        new_case("exact held original success only releases after its actual payment");
        ready_to_book();
        read_window_open = 1'b1;
        // The unaccepted command inputs may now change without changing
        // the old captured tuple or the owner's revoke/write-tag scope.
        repeat_from_epoch = SECOND_WARM;
        repeat_to_epoch = SECOND_WARM + 32'd1;
        drive_reply(0, 4'hf, 1, 1);
        repeat (3) begin
            tick();
            check(repeat_owned && !repeat_admit && !repeat_activate_allowed && !result_paid && !repeat_page_permit,
                  "held genuine OK is not a payment or fresh page grant");
        end
        repeat_rsp_ready = 1'b1;
        #1;
        check(repeat_activate_allowed && !repeat_released && !repeat_page_permit, "authorized actual paid edge only");
        repeat_activate_fire = 1'b1;
        tick();
        {repeat_activate_fire, repeat_rsp_valid, repeat_rsp_ready} = '0;
        new_current_page();
        #1;
        check_old_result(0, 4'hf, 1, 1);
        check(repeat_released && repeat_page_permit && !repeat_owned && !repeat_failed
              && !repeat_admit && !protocol_fault && !transport_fault,
              "current successor with real P189 rebooking, no further rotation");
        independent_fault = 1'b1;
        #1;
        check(!repeat_page_permit && repeat_released, "late raw fault vetoes new, not historical receipt");
        tick();
        independent_fault = 1'b0;
        #1;
        check(transport_fault && !repeat_page_permit && !repeat_admit, "scope cannot regain live admission from history");
        check_old_result(0, 4'hf, 1, 1);

        new_case("known warm replacement WRITE failure keeps the exact successful prefix");
        ready_to_book();
        drive_reply(3, 3, 1, 0);
        repeat (2) tick();
        check(repeat_owned && !result_paid && !repeat_page_permit, "held media failure has not paid");
        repeat_rsp_ready = 1'b1;
        #1;
        check(!repeat_activate_allowed, "matching paid candidate with media failure cannot activate");
        tick();
        {repeat_rsp_valid, repeat_rsp_ready} = '0;
        check_old_result(3, 3, 1, 0);
        check(repeat_failed && !repeat_released && !repeat_owned && !repeat_admit && !repeat_page_permit,
              "failure releases only monitoring debt, not authority");
        check(!(protocol_fault || transport_fault), "genuine typed denial is not a malformed observer event");

        new_case("late independent fault preserves old held OK but blocks new activation");
        ready_to_book();
        read_window_open = 1'b1;
        drive_reply(0, 4'hf, 1, 1);
        tick();
        independent_fault = 1'b1;
        ledger_drained_now = 1'b0;
        tick();
        check(repeat_owned && transport_fault && !protocol_fault && !result_paid, "old owed result survives new hard fault");
        repeat_rsp_ready = 1'b1;
        #1;
        check(!repeat_activate_allowed, "fault is veto before the true old pay");
        tick();
        {repeat_rsp_valid, repeat_rsp_ready} = '0;
        check_old_result(0, 4'hf, 1, 1);
        check(repeat_failed && !repeat_released && !repeat_page_permit, "paid historical OK is not new live success");

        new_case("no actual activation pulse despite a paid matching OK");
        ready_to_book();
        read_window_open = 1'b1;
        drive_reply(0, 4'hf, 1, 1);
        repeat_rsp_ready = 1'b1;
        #1;
        check(repeat_activate_allowed && !repeat_released, "permission is not proof of activation");
        tick();
        {repeat_rsp_valid, repeat_rsp_ready} = '0;
        check_old_result(0, 4'hf, 1, 1);
        check(repeat_failed && !repeat_released && !repeat_page_permit, "observer may not synthesize the missing activation");

        new_case("a historical paid activation does not replace the actual new ledger");
        ready_to_book();
        read_window_open = 1'b1;
        drive_reply(0, 4'hf, 1, 1);
        repeat_rsp_ready = 1'b1;
        #1;
        check(repeat_activate_allowed, "matching old grant can pay the actual activation");
        repeat_activate_fire = 1'b1;
        tick();
        {repeat_activate_fire, repeat_rsp_valid, repeat_rsp_ready} = '0;
        page_epoch = SECOND_WARM;
        #1;
        check(repeat_released && !repeat_page_permit, "success alone is not the missing current third-page scope");
        tick();
        new_current_page();
        #1;
        check(protocol_fault && !repeat_page_permit && repeat_released,
              "late post-pay witness replacement cannot erase the observed context loss");
        check_old_result(0, 4'hf, 1, 1);

        new_case("pre-edge falsely activated held response has no credit");
        ready_to_book();
        read_window_open = 1'b1;
        drive_reply(0, 4'hf, 1, 1);
        repeat_activate_fire = 1'b1;
        tick();
        repeat_activate_fire = 1'b0;
        check(protocol_fault && repeat_owned && !result_paid && !repeat_released, "early activate never retires old typed debt");
        repeat_rsp_ready = 1'b1;
        tick();
        {repeat_rsp_valid, repeat_rsp_ready} = '0;
        check_old_result(0, 4'hf, 1, 1);
        check(repeat_failed && !repeat_page_permit, "earlier spurious pulse did not become an activation");

        new_case("foreign head cannot requalify by changing epoch under VALID");
        ready_to_book();
        drive_reply(3, 3, 1, 0);
        repeat_rsp_to_epoch = FIRST_WARM;
        tick();
        repeat_rsp_to_epoch = SECOND_WARM;
        repeat_rsp_ready = 1'b1;
        tick();
        check(protocol_fault && repeat_owned && !result_paid, "mutated held foreign head remains unpaid");
        {repeat_rsp_valid, repeat_rsp_ready} = '0;
        tick();
        drive_reply(3, 3, 1, 0);
        repeat_rsp_ready = 1'b1;
        tick();
        {repeat_rsp_valid, repeat_rsp_ready} = '0;
        check_old_result(3, 3, 1, 0);
        check(repeat_failed && protocol_fault && !repeat_page_permit, "independent genuine later failed terminal retained");

        new_case("even a same-identity but changed held payload cannot pay");
        ready_to_book();
        drive_reply(3, 3, 1, 0);
        tick();
        repeat_rsp_paid_mask = 1;
        repeat_rsp_ready = 1'b1;
        tick();
        {repeat_rsp_valid, repeat_rsp_ready} = '0;
        check(protocol_fault && repeat_owned && !result_paid, "changed otherwise representable prefix rejected");

        new_case("cannot mint a response or new debt on the booking edge");
        first_page();
        exact_old_context();
        check(repeat_admit, "clean earlier scope qualifies before unowned response appears");
        drive_reply(0, 4'hf, 1, 1);
        repeat_rsp_ready = 1'b1;
        repeat_take = 1'b1;
        tick();
        {repeat_rsp_valid, repeat_rsp_ready, repeat_take} = '0;
        check(protocol_fault && !repeat_owned && !repeat_released && !result_paid && !repeat_admit,
              "same-edge unowned response and unentitled booking refused");

        new_case("contradictory success mask and unavailable repeated writer config");
        ready_to_book();
        read_window_open = 1'b1;
        drive_reply(0, 7, 1, 1);
        repeat_rsp_ready = 1'b1;
        tick();
        {repeat_rsp_valid, repeat_rsp_ready} = '0;
        check(protocol_fault && repeat_owned && !result_paid, "partial mask cannot assert installed");
        tick();
        drive_reply(2, 0, 0, 0);
        repeat_rsp_ready = 1'b1;
        tick();
        {repeat_rsp_valid, repeat_rsp_ready} = '0;
        check(repeat_owned && !result_paid && !repeat_page_permit,
              "writer configuration denial cannot come from this already retained grant");

        $display("P190_REPEAT_METADATA_ADMISSION_PASS checks=%0d cases=%0d", checks, cases);
        $finish;
    end
endmodule
