// SPDX-License-Identifier: Apache-2.0

// Encode one of the two fixed QID0 tail words from a complete pair.
// The caller owns the scope and must retain it across the entire split
// transaction. This combinational plan does not grant or pay any work.
module VX_dxa_v2_b2_qualified_tail_word_plan (
    input  wire [31:0] scope_epoch,
    input  wire [63:0] base_ticket,
    input  wire [63:0] first_ticket,
    input  wire [63:0] last_ticket,
    input  wire        half_hi,
    output wire        plan_valid,
    output wire [15:0] word_addr,
    output wire [31:0] word_data,
    output wire [3:0]  word_strobe
);
    function automatic bit known(input logic reduced);
        return (reduced === 1'b0) || (reduced === 1'b1);
    endfunction

    wire [64:0] expected_first = {1'b0, base_ticket} + 65'd64;
    wire [64:0] expected_last  = {1'b0, base_ticket} + 65'd128;

    // Validate both full tickets and both carries before selecting one word.
    // Generation alignment and current page authorization belong upstream.
    assign plan_valid = known(^{scope_epoch, base_ticket, first_ticket, last_ticket, half_hi})
        && (scope_epoch != 32'd0) && (base_ticket[5:0] == 6'd0)
        && (expected_first === {1'b0, first_ticket})
        && (expected_last === {1'b0, last_ticket});

    assign word_addr   = plan_valid ? (half_hi ? 16'h0124 : 16'h0120) : '0;
    assign word_data   = plan_valid ? (half_hi ? last_ticket[63:32] : last_ticket[31:0]) : '0;
    assign word_strobe = plan_valid ? 4'hf : '0;
endmodule
