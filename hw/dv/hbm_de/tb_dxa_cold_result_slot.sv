// SPDX-License-Identifier: Apache-2.0
module tb_dxa_cold_result_slot;
    logic clk=0, reset, auth_valid, auth_ready, secondary_slot;
    logic [31:0] auth_epoch;
    wire [63:0] live_base, live_end, booked_base, booked_end;
    wire [63:0] fixed_auth_base, fixed_auth_end, fixed_base, fixed_end;
    wire slot_booked, fault, fixed_booked, fixed_fault;
    wire [31:0] booked_epoch, fixed_epoch;
    integer checks=0;

    VX_dxa_v2_cold_result_slot #(.ENABLE_SECOND_SLOT(1)) active (
        .clk, .reset, .auth_valid, .auth_ready, .auth_epoch, .secondary_slot,
        .auth_base(live_base), .auth_end(live_end), .slot_booked,
        .booked_epoch, .booked_base, .booked_end, .protocol_fault(fault)
    );
    VX_dxa_v2_cold_result_slot fixed_slot (
        .clk, .reset, .auth_valid, .auth_ready, .auth_epoch, .secondary_slot,
        .auth_base(fixed_auth_base), .auth_end(fixed_auth_end), .slot_booked(fixed_booked),
        .booked_epoch(fixed_epoch), .booked_base(fixed_base), .booked_end(fixed_end),
        .protocol_fault(fixed_fault)
    );

    task automatic tick;
        #2; clk=1;
        #2; clk=0;
        #2;
    endtask

    task automatic check(input logic okay,input string why);
        checks++;
        if (okay !== 1'b1)
            $fatal(1,"%s",why);
    endtask

    task automatic fixed_unchanged;
        check(!fixed_booked && !fixed_fault && fixed_epoch=='0 &&
              fixed_auth_base==64'h300 && fixed_auth_end==64'h340 &&
              fixed_base==64'h300 && fixed_end==64'h340,"disabled historical geometry changed");
    endtask

    task automatic init;
        reset=1; auth_valid=0; auth_ready=0; auth_epoch=0; secondary_slot=0;
        tick();
        reset=0;
        tick();
        check(!slot_booked && !fault && booked_epoch=='0 && booked_base=='0 && booked_end=='0,
              "reset retained previous destination ownership");
        fixed_unchanged();
    endtask

    task automatic require_booked(input logic [63:0] addr,input logic [31:0] epoch);
        check(slot_booked && booked_epoch==epoch && booked_base==addr && booked_end==addr+64,
              "booked address changed without a new lifecycle");
    endtask

    initial begin
        init();
        secondary_slot=1; auth_epoch=32'h728e123b;
        auth_valid=1;
        repeat (7) begin
            tick();
            check(live_base==64'h340 && live_end==64'h380,"second lane address not presented");
            check(!slot_booked && !fault,"stalled offer created ownership");
            fixed_unchanged();
        end
        auth_ready=1;
        tick();
        auth_valid=0;
        require_booked(64'h340,32'h728e123b);
        repeat (4) begin
            secondary_slot=~secondary_slot; auth_epoch=auth_epoch+1;
            tick();
            require_booked(64'h340,32'h728e123b);
        end
        secondary_slot=0; auth_valid=1; auth_epoch=32'hffe02351;
        tick();
        auth_valid=0;
        require_booked(64'h340,32'h728e123b);
        check(fault,"duplicate accepted AUTH did not flag impossible ownership");
        fixed_unchanged();

        init();
        auth_epoch=32'h7130aa55; auth_valid=1; auth_ready=1;
        tick();
        auth_valid=0; secondary_slot=1;
        tick();
        require_booked(64'h300,32'h7130aa55);
        check(!fault,"valid primary booking faulted");
        fixed_unchanged();

        init();
        auth_epoch=0; auth_valid=1; auth_ready=1;
        tick();
        auth_valid=0;
        check(fault && !slot_booked && booked_base=='0,"zero-epoch false booking");
        fixed_unchanged();

        $display("P222_COLD_RESULT_SLOT_PASS checks=%0d cases=3",checks);
        $finish;
    end
endmodule
