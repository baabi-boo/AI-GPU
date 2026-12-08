// SPDX-License-Identifier: Apache-2.0
//
// Address/partition admission for the opt-in die-zero two-home clean P2
// profile. The directory still owns *whole* 128-byte lines; independent
// sector rows do not imply distinct ownership of two halves of a line.
// Windows must therefore be non-overlapping at whole-line boundaries.
package VX_p2_disjoint_clean_home_policy_pkg;
    import VX_l2_moesi_pkg::*;

    typedef logic [47:0] p2_clean_pa_t;
    typedef logic [1:0][47:0] p2_clean_windows_t;
    typedef logic [1:0][2:0] p2_clean_partitions_t;

    localparam logic [48:0] P2_CLEAN_PHYSICAL_LIMIT = 49'h1_0000_0000;
    localparam bit P2_CLEAN_GEOMETRY_OK =
        L2_PA_W == 48 && L2_LINE_BYTES == 128 && L2_SECTOR_BYTES == 64
        && L2_SECTORS_PER_LINE == 2 && L2_INTERLEAVE_BYTES == 256;

    // Index the actual die-zero two-slice interleave, never the caller.
    function automatic logic p2_clean_home_for_addr(input p2_clean_pa_t addr);
        return 1'(l2_hash_slice_id(addr, 1'b0));
    endfunction

    // These are physical home policies, not request-selected modes.
    function automatic logic [1:0] p2_clean_sector_mask(input logic home);
        case (home)
            1'b0: return 2'b01;
            1'b1: return 2'b10;
            default: return 2'b00;
        endcase
    endfunction

    function automatic bit p2_clean_mask_matches(input logic home, input logic [1:0] mask);
        logic [1:0] expected;
        expected = p2_clean_sector_mask(home);
        return expected != 2'b00 && mask == expected;
    endfunction

    // Clean directory PUTS is allowed between the core and directory.
    // It is never an authorization to issue a PUTS/WRITE to storage.
    function automatic bit p2_clean_core_op_allowed(input coh_req_op_e op);
        return op == COH_REQ_GETS || op == COH_REQ_PUTS;
    endfunction

    // [base, limit) comprises complete directory lines inside one page.
    // Inspect the last included byte, not the exclusive limit, so a page
    // boundary (including the exact 4 GiB boundary) can be a legal limit.
    // bit results deliberately coerce unknown comparisons to rejection.
    function automatic bit p2_clean_window_valid(input p2_clean_pa_t base, input p2_clean_pa_t limit);
        logic [36:0] last_page;
        last_page = 37'(({1'b0, limit} - 49'd1) >> 12);
        return P2_CLEAN_GEOMETRY_OK
            && base[6:0] == 7'd0 && limit[6:0] == 7'd0
            && {1'b0, base} < {1'b0, limit} && {1'b0, limit} <= P2_CLEAN_PHYSICAL_LIMIT
            && {1'b0, base[47:12]} == last_page;
    endfunction

    // A wrapper with both physical homes must check this before enabling
    // fresh traffic. Either window may precede the other in address space.
    // A structurally valid window alone does not grant any address whose
    // stock hash belongs to a different home.
    function automatic bit p2_clean_pair_valid(
        input p2_clean_windows_t base, input p2_clean_windows_t limit
    );
        return p2_clean_window_valid(base[0], limit[0]) && p2_clean_window_valid(base[1], limit[1])
            && !(base[0] < limit[1] && base[1] < limit[0]);
    endfunction

    // Check a full aligned 64-byte beat against the trusted *physical*
    // home's window. A 49-bit end rules out wraparound of the 48-bit PA.
    // This check does not replace p2_clean_pair_valid in the wrapper.
    function automatic bit p2_clean_home_address_ok(
        input logic home, input p2_clean_pa_t addr,
        input p2_clean_pa_t base, input p2_clean_pa_t limit
    );
        logic [48:0] beat_limit;
        bit sector_offset_ok;
        beat_limit = {1'b0, addr} + 49'd64;
        case (home)
            1'b0: sector_offset_ok = addr[6:0] == 7'h00;
            1'b1: sector_offset_ok = addr[6:0] == 7'h40;
            default: sector_offset_ok = 1'b0;
        endcase
        return p2_clean_window_valid(base, limit) && sector_offset_ok
            && p2_clean_home_for_addr(addr) == home
            && {1'b0, addr} >= {1'b0, base}
            && beat_limit <= {1'b0, limit} && beat_limit <= P2_CLEAN_PHYSICAL_LIMIT;
    endfunction

    // Admission geometry only: callers still validate operation, source,
    // request operands, current media gates and directory authority.
    function automatic bit p2_clean_request_ok(
        input logic home, input p2_clean_pa_t addr,
        input logic [1:0] mask, input logic [2:0] partition, input logic [2:0] trusted_partition,
        input p2_clean_pa_t base, input p2_clean_pa_t limit
    );
        return partition == trusted_partition && p2_clean_mask_matches(home, mask)
            && p2_clean_home_address_ok(home, addr, base, limit);
    endfunction
endpackage
