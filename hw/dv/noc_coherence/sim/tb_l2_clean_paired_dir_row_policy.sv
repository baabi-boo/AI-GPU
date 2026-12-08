// SPDX-License-Identifier: Apache-2.0
//
// Package-only contract: decoded payloads and UE qualifiers are inputs
// to pure functions. No SRAM write, ECC correction, or grant is modeled.
module tb_l2_clean_paired_dir_row_policy;
    import VX_l2_clean_paired_dir_row_pkg::*;

    localparam logic [40:0] TAG = 41'h40;
    localparam logic [2:0] PART = 3'd1;
    localparam l2_clean_paired_dir_row_t ZERO = '0;
    localparam l2_clean_pair_edit_t LO =
        l2_clean_pair_edit(ZERO, 1'b0, TAG, PART, 1'b0, 5'd0, 1'b1);
    localparam l2_clean_pair_edit_t BOTH =
        l2_clean_pair_edit(LO.next_row, 1'b0, TAG, PART, 1'b1, 5'd1, 1'b1);
    localparam l2_clean_pair_edit_t NONREADER =
        l2_clean_pair_edit(BOTH.next_row, 1'b0, TAG, PART, 1'b1, 5'd0, 1'b0);
    localparam l2_clean_pair_edit_t HI =
        l2_clean_pair_edit(BOTH.next_row, 1'b0, TAG, PART, 1'b0, 5'd0, 1'b0);
    localparam l2_clean_pair_edit_t LAST =
        l2_clean_pair_edit(HI.next_row, 1'b0, TAG, PART, 1'b1, 5'd1, 1'b0);
    localparam l2_clean_pair_edit_t AGAIN =
        l2_clean_pair_edit(LO.next_row, 1'b0, TAG, PART, 1'b0, 5'd0, 1'b1);
    localparam l2_clean_pair_edit_t OTHER_PART =
        l2_clean_pair_edit(BOTH.next_row, 1'b0, TAG, 3'd6, 1'b1, 5'd0, 1'b1);
    localparam l2_clean_pair_edit_t TAG_ALIAS =
        l2_clean_pair_edit(BOTH.next_row, 1'b0, TAG ^ (41'd1 << 40), PART, 1'b1, 5'd0, 1'b1);
    localparam l2_clean_pair_edit_t BAD_NODE =
        l2_clean_pair_edit(BOTH.next_row, 1'b0, TAG, PART, 1'b0, 5'd16, 1'b0);
    localparam l2_clean_pair_edit_t UE_EMPTY =
        l2_clean_pair_edit(ZERO, 1'b1, TAG, PART, 1'b0, 5'd0, 1'b1);
    localparam l2_clean_pair_edit_t UE_LIVE =
        l2_clean_pair_edit(BOTH.next_row, 1'b1, TAG, PART, 1'b0, 5'd0, 1'b0);

    function automatic bit exact_edit(
        input l2_clean_pair_edit_t got,
        input l2_clean_pair_edit_status_e expected_status,
        input l2_clean_paired_dir_row_t expected_row
    );
        return (got.status === expected_status) && (got.next_row === expected_row);
    endfunction

    if ($bits(l2_clean_paired_dir_row_t) != 64 || $bits(l2_clean_pair_edit_t) != 67) begin : g_bad_packed_shape
        $error("P132 packed row/edit shape changed");
    end

    if (!exact_edit(LO, L2_CLEAN_PAIR_EDIT_WRITE, 64'h8051)
        || !exact_edit(BOTH, L2_CLEAN_PAIR_EDIT_WRITE, 64'h8079)
        || !exact_edit(HI, L2_CLEAN_PAIR_EDIT_WRITE, 64'h8068)
        || !exact_edit(LAST, L2_CLEAN_PAIR_EDIT_WRITE, ZERO)
        || !l2_clean_pair_row_matches(HI.next_row, 1'b0, TAG, PART)
        || l2_clean_pair_half_readers(HI.next_row, 1'b0, 1'b0) !== 2'b00
        || l2_clean_pair_half_readers(HI.next_row, 1'b0, 1'b1) !== 2'b10) begin : g_bad_half_transition
        $error("P132 selected half, sibling preservation, or last-reader clearing changed");
    end

    if (!exact_edit(NONREADER, L2_CLEAN_PAIR_EDIT_NOT_READER, BOTH.next_row)
        || !exact_edit(AGAIN, L2_CLEAN_PAIR_EDIT_UNCHANGED, LO.next_row)
        || !exact_edit(OTHER_PART, L2_CLEAN_PAIR_EDIT_WRONG_KEY, BOTH.next_row)
        || !exact_edit(TAG_ALIAS, L2_CLEAN_PAIR_EDIT_WRONG_KEY, BOTH.next_row)
        || !exact_edit(BAD_NODE, L2_CLEAN_PAIR_EDIT_BAD_FIELDS, BOTH.next_row)) begin : g_bad_denied_edit
        $error("P132 denied or redundant edit changed an existing row");
    end

    if (!l2_clean_pair_row_empty(ZERO, 1'b0)
        || l2_clean_pair_row_empty(ZERO, 1'b1)
        || l2_clean_pair_row_canonical(64'h8040, 1'b0)
        || l2_clean_pair_row_canonical(64'h8041, 1'b0)
        || l2_clean_pair_row_canonical(64'h8000_0000_0000_8051, 1'b0)
        || !exact_edit(UE_EMPTY, L2_CLEAN_PAIR_EDIT_INTEGRITY, ZERO)
        || !exact_edit(UE_LIVE, L2_CLEAN_PAIR_EDIT_INTEGRITY, BOTH.next_row)) begin : g_bad_integrity_state
        $error("P132 malformed or UE-qualified decoded payload appeared usable");
    end

`ifdef P132_ROW_POLICY_FOUR_STATE
`ifdef VERILATOR
    $error("P132_ROW_POLICY_FOUR_STATE requires a simulator preserving X and Z");
`else
    localparam logic XBIT = 1'bx;
    localparam logic ZBIT = 1'bz;
    localparam l2_clean_paired_dir_row_t UNKNOWN_TAG =
        l2_clean_paired_dir_row_t'({BOTH.next_row[63:50], XBIT, BOTH.next_row[48:0]});
    localparam l2_clean_pair_edit_t UNKNOWN_HALF =
        l2_clean_pair_edit(BOTH.next_row, 1'b0, TAG, PART, XBIT, 5'd0, 1'b1);
    localparam l2_clean_pair_edit_t UNKNOWN_OP =
        l2_clean_pair_edit(BOTH.next_row, 1'b0, TAG, PART, 1'b0, 5'd0, XBIT);
    localparam l2_clean_pair_edit_t UNKNOWN_NODE =
        l2_clean_pair_edit(BOTH.next_row, 1'b0, TAG, PART, 1'b0, {4'd0, ZBIT}, 1'b0);

    if (!$isunknown(UNKNOWN_TAG) || !$isunknown(ZBIT)
        || l2_clean_pair_row_canonical(UNKNOWN_TAG, 1'b0)
        || l2_clean_pair_row_empty(ZERO, XBIT) || l2_clean_pair_row_canonical(ZERO, ZBIT)
        || l2_clean_pair_row_matches(BOTH.next_row, 1'b0, TAG, {2'd0, XBIT})
        || l2_clean_pair_half_readers(BOTH.next_row, 1'b0, XBIT) !== 2'b00
        || !exact_edit(UNKNOWN_HALF, L2_CLEAN_PAIR_EDIT_BAD_FIELDS, BOTH.next_row)
        || !exact_edit(UNKNOWN_OP, L2_CLEAN_PAIR_EDIT_BAD_FIELDS, BOTH.next_row)
        || !exact_edit(UNKNOWN_NODE, L2_CLEAN_PAIR_EDIT_BAD_FIELDS, BOTH.next_row)) begin : g_bad_unknown_state
        $error("P132 unknown state did not fail closed");
    end

    initial begin
        $display("PASS l2_clean_paired_dir_row_policy_four_state");
        $finish;
    end
`endif
`else
    initial begin
        $display("PASS l2_clean_paired_dir_row_policy_known_values");
        $finish;
    end
`endif
endmodule
