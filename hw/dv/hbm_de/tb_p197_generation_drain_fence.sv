// SPDX-License-Identifier: Apache-2.0

module tb_p197_generation_drain_fence;
    logic clk = 1'b0, reset = 1'b1;
    logic independent_fault, old_routes_quiet;
    logic scope_valid, ledger_booked, ledger_settled, ledger_sealed;
    logic [31:0] scope_epoch, ledger_epoch, ledger_sealed_epoch;
    logic [63:0] scope_base, scope_first, scope_last, ledger_base, ledger_first, ledger_last;
    logic [63:0] ledger_sealed_end, staged_tail, qualified_tail, retired_tail;
    logic [1:0] ledger_host_paid, ledger_retire_seen, slot_live;
    logic dispatch_owed, queue_busy;
    wire scope_identity, drain_proven;
    int unsigned checks = 0, unknown_cases = 0;

    VX_dxa_v2_b2_generation_drain_fence dut (
        .clk, .reset, .independent_fault, .old_routes_quiet,
        .scope_valid, .scope_epoch, .scope_base, .scope_first, .scope_last,
        .ledger_booked, .ledger_epoch, .ledger_base, .ledger_first, .ledger_last,
        .ledger_settled, .ledger_sealed, .ledger_sealed_epoch, .ledger_sealed_end,
        .ledger_host_paid, .ledger_retire_seen, .staged_tail, .qualified_tail, .retired_tail,
        .slot_live, .dispatch_owed, .queue_busy, .scope_identity, .drain_proven
    );

    task automatic tick;
        #1;
        clk = 1'b1;
        #1;
        clk = 1'b0;
    endtask

    task automatic expect_levels(input logic expected_identity, expected_proven, input string label);
        #1;
        ++checks;
        if ({scope_identity,drain_proven} !== {expected_identity,expected_proven})
            $fatal(1,"%s: identity=%b proven=%b expected %b/%b epoch=%h end=%h",
                label,scope_identity,drain_proven,expected_identity,expected_proven,scope_epoch,scope_last);
    endtask

    task automatic set_tuple(
        input logic [31:0] epoch,
        input logic [63:0] base, first, last
    );
        {scope_epoch,scope_base,scope_first,scope_last} = {epoch,base,first,last};
        {ledger_epoch,ledger_base,ledger_first,ledger_last} = {epoch,base,first,last};
        ledger_sealed_epoch = epoch;
        ledger_sealed_end = last;
        staged_tail = last;
        qualified_tail = last;
        retired_tail = last;
    endtask

`ifdef P197_TRUE_FOUR_STATE
    task automatic unknown_levels(input logic expected_identity, expected_proven, input string label);
        expect_levels(expected_identity,expected_proven,label);
        ++unknown_cases;
    endtask
`endif

    initial begin
        independent_fault = 1'b0;
        old_routes_quiet = 1'b1;
        scope_valid = 1'b1;
        ledger_booked = 1'b1;
        ledger_settled = 1'b1;
        ledger_sealed = 1'b1;
        ledger_host_paid = 2'b11;
        ledger_retire_seen = 2'b11;
        slot_live = 2'b00;
        dispatch_owed = 1'b0;
        queue_busy = 1'b0;
        set_tuple(32'd40,64'd384,64'd448,64'd512);
        tick();
        expect_levels(1'b0,1'b0,"known reset suppresses all ownership");
        reset = 1'b0;
        expect_levels(1'b1,1'b0,"raw settled observation is not yet aged");
        tick();
        expect_levels(1'b1,1'b1,"one exact quiet settled edge");
        tick();
        expect_levels(1'b1,1'b1,"retained old identity can hold independently of a reader");

        old_routes_quiet = 1'b0;
        expect_levels(1'b1,1'b0,"same-edge fresh old-route debt veto");
        old_routes_quiet = 1'b1;
        independent_fault = 1'b1;
        expect_levels(1'b1,1'b0,"hard fault moves no ownership but kills proof immediately");
        independent_fault = 1'b0;
        dispatch_owed = 1'b1;
        expect_levels(1'b1,1'b0,"original dispatch remains owed");
        dispatch_owed = 1'b0;
        queue_busy = 1'b1;
        expect_levels(1'b1,1'b0,"queue has actual work");
        queue_busy = 1'b0;
        slot_live = 2'b10;
        expect_levels(1'b1,1'b0,"live slot veto despite matching tails");
        slot_live = 2'b00;
        staged_tail = 64'h0000_0001_0000_0200;
        expect_levels(1'b1,1'b0,"staged high-bit alias");
        staged_tail = 64'd512;
        qualified_tail = 64'd448;
        expect_levels(1'b1,1'b0,"qualified tail is earlier than seal");
        qualified_tail = 64'd512;
        retired_tail = 64'd384;
        expect_levels(1'b1,1'b0,"real retained older retirement frontier");
        retired_tail = 64'd512;
        ledger_sealed = 1'b0;
        expect_levels(1'b1,1'b0,"historical seal is not valid");
        ledger_sealed = 1'b1;
        ledger_host_paid = 2'b01;
        expect_levels(1'b1,1'b0,"only one accepted original host receipt");
        ledger_host_paid = 2'b11;
        ledger_retire_seen = 2'b01;
        expect_levels(1'b1,1'b0,"only one physical original retirement");
        ledger_retire_seen = 2'b11;
        ledger_sealed_end = 64'h0000_0001_0000_0200;
        expect_levels(1'b1,1'b0,"seal high-bit alias");
        ledger_sealed_end = 64'd512;
        ledger_sealed_epoch = 32'd39;
        expect_levels(1'b1,1'b0,"seal belongs to older epoch despite exact numeric end");
        ledger_sealed_epoch = 32'd40;
        expect_levels(1'b1,1'b1,"all live old debt predicates restored without any bad sampled edge");

        old_routes_quiet = 1'b0;
        tick();
        old_routes_quiet = 1'b1;
        expect_levels(1'b1,1'b0,"sampled bad quiet invalidates the age");
        tick();
        expect_levels(1'b1,1'b1,"a later original settled sample is required");
        ledger_settled = 1'b0;
        expect_levels(1'b1,1'b1,"raw combinational ledger level is not in the live READY cut");
        tick();
        expect_levels(1'b1,1'b0,"unsettled ledger sampled low invalidates the proof");
        ledger_settled = 1'b1;
        expect_levels(1'b1,1'b0,"raw ledger high cannot restore age");
        tick();
        expect_levels(1'b1,1'b1,"settled old proof returns on actual edge");

        set_tuple(32'd41,64'd384,64'd448,64'd512);
        expect_levels(1'b1,1'b0,"new exact epoch cannot borrow same-tail old sample");
        tick();
        expect_levels(1'b1,1'b1,"new identity independently sampled");
        ledger_epoch = 32'd40;
        expect_levels(1'b0,1'b0,"booked ledger must own current exact epoch");
        ledger_epoch = 32'd41;
        ledger_first = 64'h0000_0001_0000_01c0;
        expect_levels(1'b0,1'b0,"ledger exact first high-bit alias");
        ledger_first = 64'd448;
        ledger_booked = 1'b0;
        expect_levels(1'b0,1'b0,"no booked ledger identity");
        ledger_booked = 1'b1;
        scope_valid = 1'b0;
        expect_levels(1'b0,1'b0,"no retained allocator scope");
        scope_valid = 1'b1;

        set_tuple(32'd42,64'd448,64'd512,64'd576);
        expect_levels(1'b0,1'b0,"64-byte-only aligned predecessor is not a two-slot base");
        set_tuple(32'd42,64'hffff_ffff_ffff_ff80,64'hffff_ffff_ffff_ffc0,64'd0);
        expect_levels(1'b0,1'b0,"full pair end carries even though first fits");
        set_tuple(32'd0,64'd512,64'd576,64'd640);
        expect_levels(1'b0,1'b0,"epoch zero is never an owned tuple");
        set_tuple(32'd42,64'h0000_0000_ffff_ff80,64'h0000_0000_ffff_ffc0,64'h0000_0001_0000_0000);
        expect_levels(1'b1,1'b0,"true 32-bit carry is representable but has no prior sample");
        tick();
        expect_levels(1'b1,1'b1,"exact high-word end can genuinely age");

`ifdef P197_TRUE_FOUR_STATE
        independent_fault = 1'bx;
        unknown_levels(1'b1,1'b0,"unknown live fault veto");
        independent_fault = 1'b0;
        old_routes_quiet = 1'bz;
        unknown_levels(1'b1,1'b0,"unknown raw route not quiet");
        old_routes_quiet = 1'b1;
        ledger_base[39] = 1'bx;
        unknown_levels(1'b0,1'b0,"unknown full ledger tuple");
        ledger_base[39] = 1'b0;
        slot_live = 2'bx0;
        unknown_levels(1'b1,1'b0,"unknown slot is not empty");
        slot_live = 2'b00;
        ledger_host_paid = 2'b1z;
        unknown_levels(1'b1,1'b0,"unknown original payment not complete");
        ledger_host_paid = 2'b11;
        ledger_settled = 1'bx;
        unknown_levels(1'b1,1'b1,"raw unsettled four-state source is isolated from live READY");
        tick();
        unknown_levels(1'b1,1'b0,"unknown settle input cannot be enrolled on edge");
        ledger_settled = 1'b1;
        tick();
        reset = 1'bx;
        unknown_levels(1'b0,1'b0,"unknown reset is not a usable scope");
        tick();
        reset = 1'b0;
        unknown_levels(1'b1,1'b0,"sampled X reset invalidates age before the next edge");
        tick();
        unknown_levels(1'b1,1'b1,"first later settled edge earns proof after X reset");

        reset = 1'bz;
        unknown_levels(1'b0,1'b0,"high-impedance reset is not a usable scope");
        tick();
        reset = 1'b0;
        unknown_levels(1'b1,1'b0,"sampled Z reset invalidates age before the next edge");
        tick();
        unknown_levels(1'b1,1'b1,"first later settled edge earns proof after Z reset");
`endif

        reset = 1'b1;
        tick();
        reset = 1'b0;
        expect_levels(1'b1,1'b0,"coordinated reset clears sampled authority");
        tick();
        expect_levels(1'b1,1'b1,"reset-separated genuine sample");
        $display("P197_GENERATION_DRAIN_FENCE_PASS checks=%0d known=%0d unknown=%0d",
            checks,checks-unknown_cases,unknown_cases);
        $finish;
    end
endmodule
