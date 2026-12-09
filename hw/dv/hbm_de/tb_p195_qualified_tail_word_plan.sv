// SPDX-License-Identifier: Apache-2.0

module tb_p195_qualified_tail_word_plan;
    logic [31:0] scope_epoch;
    logic [63:0] base_ticket, first_ticket, last_ticket;
    logic half_hi;
    wire plan_valid;
    wire [15:0] word_addr;
    wire [31:0] word_data;
    wire [3:0] word_strobe;
    int unsigned checks = 0;
    int unsigned unknown_cases = 0;

    VX_dxa_v2_b2_qualified_tail_word_plan dut (
        .scope_epoch, .base_ticket, .first_ticket, .last_ticket, .half_hi,
        .plan_valid, .word_addr, .word_data, .word_strobe
    );

    task automatic drive_scope(
        input logic [31:0] epoch,
        input logic [63:0] base, first, last
    );
        scope_epoch = epoch;
        base_ticket = base;
        first_ticket = first;
        last_ticket = last;
    endtask

    task automatic check_word(
        input logic expected_valid,
        input logic [15:0] expected_addr,
        input logic [31:0] expected_data,
        input logic [3:0] expected_strobe
    );
        #1;
        ++checks;
        if ({plan_valid,word_addr,word_data,word_strobe} !==
            {expected_valid,expected_addr,expected_data,expected_strobe})
            $fatal(1, "epoch=%h base=%h first=%h last=%h hi=%b, got %b:%h:%h:%h expected %b:%h:%h:%h",
                scope_epoch,base_ticket,first_ticket,last_ticket,half_hi,
                plan_valid,word_addr,word_data,word_strobe,
                expected_valid,expected_addr,expected_data,expected_strobe);
    endtask

    task automatic expect_pair(
        input logic [31:0] epoch,
        input logic [63:0] base, first, last,
        input logic [31:0] lo, hi
    );
        drive_scope(epoch,base,first,last);
        half_hi = 1'b0;
        check_word(1'b1,16'h0120,lo,4'hf);
        half_hi = 1'b1;
        check_word(1'b1,16'h0124,hi,4'hf);
    endtask

    task automatic refuse_pair(
        input logic [31:0] epoch,
        input logic [63:0] base, first, last
    );
        drive_scope(epoch,base,first,last);
        half_hi = 1'b0;
        check_word(1'b0,'0,'0,'0);
        half_hi = 1'b1;
        check_word(1'b0,'0,'0,'0);
    endtask

`ifdef P195_TRUE_FOUR_STATE
    task automatic refuse_unknown;
        check_word(1'b0,'0,'0,'0);
        ++unknown_cases;
    endtask
`endif

    initial begin
        expect_pair(32'd1,64'd0,64'd64,64'd128,32'h0000_0080,32'd0);
        // This wire planner validates alignment of a 64-byte ticket, not
        // admission to an actual window with a stronger alignment policy.
        expect_pair(32'd2,64'd64,64'd128,64'd192,32'h0000_00c0,32'd0);
        expect_pair(32'd4,64'd384,64'd448,64'd512,32'h0000_0200,32'd0);
        expect_pair(32'hffff_ffff,64'h0000_0000_ffff_ff80,64'h0000_0000_ffff_ffc0,
            64'h0000_0001_0000_0000,32'd0,32'd1);
        expect_pair(32'd9,64'h0123_4567_89ab_c000,64'h0123_4567_89ab_c040,
            64'h0123_4567_89ab_c080,32'h89ab_c080,32'h0123_4567);
        expect_pair(32'd10,64'hffff_ffff_ffff_ff40,64'hffff_ffff_ffff_ff80,
            64'hffff_ffff_ffff_ffc0,32'hffff_ffc0,32'hffff_ffff);

        refuse_pair(32'd0,64'd384,64'd448,64'd512);
        // The first still fits in the first case; both carry in the second.
        refuse_pair(32'd11,64'hffff_ffff_ffff_ff80,64'hffff_ffff_ffff_ffc0,64'd0);
        refuse_pair(32'd12,64'hffff_ffff_ffff_ffc0,64'd0,64'd64);
        refuse_pair(32'd13,64'd384,64'd512,64'd448);
        for (int offset = 1; offset < 64; ++offset)
            refuse_pair(32'd4,64'd384 + 64'(offset),64'd448 + 64'(offset),
                64'd512 + 64'(offset));

        // Even a single high-bit alias outside the selected output word
        // denies both halves. The unchanged opposite ticket is complete.
        for (int bit_index = 0; bit_index < 64; ++bit_index) begin
            refuse_pair(32'd4,64'd384,64'd448 ^ (64'd1 << bit_index),64'd512);
            refuse_pair(32'd4,64'd384,64'd448,64'd512 ^ (64'd1 << bit_index));
        end

`ifdef P195_TRUE_FOUR_STATE
        drive_scope(32'd4,64'd384,64'd448,64'd512);
        half_hi = 1'bx;
        refuse_unknown();
        half_hi = 1'bz;
        refuse_unknown();

        half_hi = 1'b0;
        scope_epoch[31] = 1'bx;
        refuse_unknown();
        drive_scope(32'd4,64'd384,64'd448,64'd512);
        base_ticket[44] = 1'bz;
        refuse_unknown();
        drive_scope(32'd4,64'd384,64'd448,64'd512);
        first_ticket[39] = 1'bx;
        refuse_unknown();
        drive_scope(32'd4,64'd384,64'd448,64'd512);
        last_ticket[52] = 1'bz;
        refuse_unknown();
        drive_scope(32'd4,64'd384,64'd448,64'd512);
        half_hi = 1'b1;
        last_ticket[3] = 1'bx;
        refuse_unknown();
`endif
        expect_pair(32'd4,64'd384,64'd448,64'd512,32'h0000_0200,32'd0);
        $display("P195_QUALIFIED_TAIL_WORD_PLAN_PASS checks=%0d known=%0d unknown=%0d",
            checks,checks-unknown_cases,unknown_cases);
        $finish;
    end
endmodule
