// SPDX-License-Identifier: Apache-2.0
//
// Pure policy, exhaustively testing the legal two-core reader masks.
// This does not observe SRAM, directory handshakes, or authority payment.
module tb_l2_clean_paired_release_policy;
    import VX_l2_clean_paired_dir_row_pkg::*;
    import VX_l2_clean_paired_release_policy_pkg::*;
    localparam logic [40:0] TAG = 41'h40;
    localparam logic [2:0] PART = 3'd1;
    localparam logic [47:0] BASE = 48'h2000;
    localparam logic [47:0] LIMIT = 48'h2100;
    localparam l2_clean_paired_dir_row_t ZERO = '0;
    int unsigned checks = 0;

    function automatic l2_clean_paired_dir_row_t known_row(
        input logic [1:0] lo, input logic [1:0] hi
    );
        l2_clean_paired_dir_row_t v;
        v = '0;
        if ({hi, lo} != '0) begin
            v.line_tag = TAG;
            v.partition = PART;
            v.half_live = {|hi, |lo};
            v.readers = {hi, lo};
        end
        return v;
    endfunction

    task automatic chk(input bit ok, input string reason);
        if (!ok)
            $fatal(1, "%s", reason);
        checks++;
    endtask

    initial begin
        l2_clean_paired_dir_row_t before_row, expected, wrong_row;
        l2_clean_pair_edit_t proposal;
        logic [1:0] bitmask;
        bit held_both;
        for (int core = 0; core < 2; core++) begin
            bitmask = 2'b01 << core;
            for (int lo = 0; lo < 4; lo++) begin
                for (int hi = 0; hi < 4; hi++) begin
                    before_row = known_row(2'(lo), 2'(hi));
                    held_both = ((2'(lo) & bitmask) != '0) && ((2'(hi) & bitmask) != '0);
                    expected = held_both ? known_row(2'(lo) & ~bitmask, 2'(hi) & ~bitmask) : before_row;
                    proposal = l2_clean_pair_release_both(before_row, 1'b0, TAG, PART, 5'(core));
                    chk(proposal.status == (held_both ? L2_CLEAN_PAIR_EDIT_WRITE
                                                    : L2_CLEAN_PAIR_EDIT_NOT_READER),
                        "wrong authoritative release/refusal status");
                    chk(proposal.next_row == expected, "atomic edit differs from independent bit-mask oracle");
                    chk(l2_clean_pair_release_both_delta_ok(before_row, expected, 5'(core)) == held_both,
                        "independent delta checker did not distinguish exact change from denial");
                    if (held_both) begin
                        wrong_row = known_row(2'(lo) & ~bitmask, 2'(hi));
                        chk(!l2_clean_pair_release_both_delta_ok(before_row, wrong_row, 5'(core)),
                            "one-half mutation was accepted as an atomic commit");
                        chk(!l2_clean_pair_release_both_delta_ok(before_row, ZERO, 5'(core)) || expected == ZERO,
                            "deleting peer authority was accepted as an atomic commit");
                        wrong_row = expected;
                        wrong_row.line_tag ^= 41'd1 << 40;
                        chk(!l2_clean_pair_release_both_delta_ok(before_row, wrong_row, 5'(core)),
                            "a wrong key passed the delta checker");
                    end
                end
            end
        end

        before_row = known_row(2'b11, 2'b11);
        proposal = l2_clean_pair_release_both(before_row, 1'b1, TAG, PART, 5'd0);
        chk(proposal.status == L2_CLEAN_PAIR_EDIT_INTEGRITY && proposal.next_row == before_row,
            "UE-qualified array operand permits a proposed write");
        proposal = l2_clean_pair_release_both(before_row, 1'b0, TAG ^ (41'd1 << 40), PART, 5'd0);
        chk(proposal.status == L2_CLEAN_PAIR_EDIT_WRONG_KEY && proposal.next_row == before_row,
            "upper alias key permits a proposed write");
        proposal = l2_clean_pair_release_both(before_row, 1'b0, TAG, 3'd2, 5'd0);
        chk(proposal.status == L2_CLEAN_PAIR_EDIT_WRONG_KEY && proposal.next_row == before_row,
            "foreign partition permits a proposed write");
        proposal = l2_clean_pair_release_both(before_row, 1'b0, TAG, PART, 5'd16);
        chk(proposal.status == L2_CLEAN_PAIR_EDIT_BAD_FIELDS && proposal.next_row == before_row,
            "foreign requester permits a proposed write");
        wrong_row = before_row;
        wrong_row.reserved[13] = 1'b1;
        proposal = l2_clean_pair_release_both(wrong_row, 1'b0, TAG, PART, 5'd0);
        chk(proposal.status == L2_CLEAN_PAIR_EDIT_INTEGRITY && proposal.next_row == wrong_row,
            "malformed reserved bits permits a proposed write");

        chk(l2_clean_paired_release_span_ok(1'b1, BASE, 2'b11, BASE, LIMIT), "aligned paired span denied");
        chk(!l2_clean_paired_release_span_ok(1'b0, BASE, 2'b11, BASE, LIMIT), "paired span overrides enable");
        chk(!l2_clean_paired_release_span_ok(1'b1, BASE + 48'd64, 2'b11, BASE, LIMIT),
            "upper half address borrowed authority for a whole line");
        chk(!l2_clean_paired_release_span_ok(1'b1, BASE, 2'b11, BASE, BASE + 48'd64),
            "partial aperture admitted a whole line");
        chk(!l2_clean_paired_release_span_ok(1'b1, BASE-48'd128, 2'b11, BASE, LIMIT),
            "below-window request admitted");
        chk(!l2_clean_paired_release_span_ok(1'b1, LIMIT, 2'b11, BASE, LIMIT),
            "exclusive end admitted");
        chk(l2_clean_paired_release_span_ok(1'b1, 48'hffff_ff80, 2'b11, 48'hffff_ff00, 48'h1_0000_0000),
            "the high whole-line request did not land exactly at the exclusive 4 GiB end");
        chk(!l2_clean_paired_release_span_ok(1'b1, 48'hffff_ffff_ff80, 2'b11, 48'hffff_ffff_ff80, 48'hffff_ffff_ffff),
            "48-bit end addition wrapped");
        chk(l2_clean_paired_release_span_ok(1'b0, BASE, 2'b01, BASE, LIMIT)
            && l2_clean_paired_release_span_ok(1'b0, BASE+48'd64, 2'b10, BASE, LIMIT),
            "ordinary half permission spans no longer accept exact original shapes");
        chk(!l2_clean_paired_release_span_ok(1'b1, BASE, 2'b10, BASE, LIMIT)
            && !l2_clean_paired_release_span_ok(1'b1, BASE, 2'b00, BASE, LIMIT),
            "wrong half or empty mask admitted");
        $display("PASS l2_clean_paired_release_policy checks=%0d", checks);
        $finish;
    end
endmodule
