// SPDX-License-Identifier: Apache-2.0

// Optional clean paired release policy. These pure checks do not own
// transport, state, commit verification, or authority to acknowledge.
package VX_l2_clean_paired_release_policy_pkg;
    import VX_l2_clean_paired_dir_row_pkg::*;
    import VX_p2_disjoint_clean_home_policy_pkg::*;

    // Retain the exact single-sector mapping. The caller must separately
    // qualify the original operation before enabling a paired span, and
    // qualify physical home, identity and partition where applicable.
    function automatic bit l2_clean_paired_release_span_ok(
        input logic allow_paired,
        input p2_clean_pa_t addr,
        input logic [1:0] mask,
        input p2_clean_pa_t base,
        input p2_clean_pa_t limit
    );
        logic [48:0] end_exclusive;
        case (mask)
            2'b01: if (addr[6:0] !== 7'h00) return 1'b0;
            2'b10: if (addr[6:0] !== 7'h40) return 1'b0;
            2'b11: if (allow_paired !== 1'b1 || addr[6:0] !== 7'h00) return 1'b0;
            default: return 1'b0;
        endcase
        end_exclusive = {1'b0, addr} + ((mask == 2'b11) ? 49'd128 : 49'd64);
        return p2_clean_window_valid(base, limit)
            && (({1'b0, addr} >= {1'b0, base} && end_exclusive <= {1'b0, limit}
                && end_exclusive <= P2_CLEAN_PHYSICAL_LIMIT) === 1'b1);
    endfunction

    // Two pure single-half removals compose one candidate row, not two
    // commits. If the second removal refuses, no partial first proposal
    // escapes. Clearing a last lower reader cannot erase a live upper one
    // in a canonical input, so success proves both original reader bits.
    function automatic l2_clean_pair_edit_t l2_clean_pair_release_both(
        input l2_clean_paired_dir_row_t row,
        input logic decoded_ue,
        input logic [40:0] line_tag,
        input logic [2:0] partition,
        input logic [4:0] requester
    );
        l2_clean_pair_edit_t result;
        result = l2_clean_pair_edit(row, decoded_ue, line_tag, partition, 1'b0, requester, 1'b0);
        if (result.status == L2_CLEAN_PAIR_EDIT_WRITE)
            result = l2_clean_pair_edit(result.next_row, decoded_ue, line_tag, partition,
                1'b1, requester, 1'b0);
        if (result.status != L2_CLEAN_PAIR_EDIT_WRITE)
            result.next_row = row;
        return result;
    endfunction

    // Independently check the two-bit delta, including peer retention,
    // shared key retention on a live row, and canonical all-zero release.
    // This does not substitute for a real same-way write/readback receipt.
    function automatic bit l2_clean_pair_release_both_delta_ok(
        input l2_clean_paired_dir_row_t before_row,
        input l2_clean_paired_dir_row_t after_row,
        input logic [4:0] requester
    );
        logic [1:0] actor;
        case (requester)
            5'd0: actor = 2'b01;
            5'd1: actor = 2'b10;
            default: return 1'b0;
        endcase
        return l2_clean_pair_row_canonical(before_row, 1'b0)
            && l2_clean_pair_row_canonical(after_row, 1'b0)
            && (|(before_row.readers[0] & actor)) && (|(before_row.readers[1] & actor))
            && after_row.readers[0] == (before_row.readers[0] & ~actor)
            && after_row.readers[1] == (before_row.readers[1] & ~actor)
            && (after_row == '0
                || (after_row.line_tag == before_row.line_tag
                    && after_row.partition == before_row.partition));
    endfunction
endpackage
