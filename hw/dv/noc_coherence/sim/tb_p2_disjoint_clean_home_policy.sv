// SPDX-License-Identifier: Apache-2.0
//
// Narrow compile-time and dynamic wiring probe; no cache or fabric model.
module tb_p2_disjoint_clean_home_policy import VX_l2_moesi_pkg::*;
    import VX_p2_disjoint_clean_home_policy_pkg::*; #(
    parameter bit INJECT_OVERLAP = 1'b0
) (
    input wire p2_clean_windows_t base_in,
    input wire p2_clean_windows_t limit_in,
    input wire p2_clean_partitions_t grants,
    input wire p2_clean_pa_t addr,
    input wire [1:0] mask,
    input wire [2:0] part,
    input wire coh_req_op_e op,
    input wire actual_home,
    output wire pair_valid,
    output wire actual_hash_home,
    output wire [1:0] actual_home_mask,
    output wire allowed,
    output wire static_witness
);
    localparam p2_clean_windows_t BASE = {48'h0000_ffff_ff00, 48'h0000_0000_2000};
    localparam p2_clean_windows_t LIMIT = {48'h0001_0000_0000, 48'h0000_0000_2100};

    localparam p2_clean_windows_t PROBE_BASE =
        INJECT_OVERLAP ? {48'h0000_0000_2080, BASE[0]} : BASE;
    localparam p2_clean_windows_t PROBE_LIMIT =
        INJECT_OVERLAP ? {48'h0000_0000_2180, LIMIT[0]} : LIMIT;
    localparam bit STATIC_OK = p2_clean_pair_valid(PROBE_BASE, PROBE_LIMIT)
        && p2_clean_pair_valid({48'h0000_0000_2080, 48'h0000_0000_2000},
                              {48'h0000_0000_2100, 48'h0000_0000_2080})
        && !p2_clean_pair_valid({48'h0000_0000_2080, 48'h0000_0000_2000},
                               {48'h0000_0000_2180, 48'h0000_0000_2100})
        && !p2_clean_pair_valid(BASE, {LIMIT[1], 48'h0000_0000_2040})
        && !p2_clean_pair_valid(BASE, {LIMIT[1], BASE[0]})
        && !p2_clean_window_valid(48'h0000_0000_2f80, 48'h0000_0000_3080)
        && p2_clean_window_valid(48'h0000_0000_2f80, 48'h0000_0000_3000)
        && !p2_clean_window_valid(BASE[1], 48'h0001_0000_0080)
        && !p2_clean_window_valid(48'hffff_ffff_ff80, 48'h0000_0000_0000)
        && p2_clean_request_ok(1'b0, 48'h2000, 2'b01, 3'd1, 3'd1, BASE[0], LIMIT[0])
        && p2_clean_request_ok(1'b0, 48'h2080, 2'b01, 3'd1, 3'd1, BASE[0], LIMIT[0])
        && p2_clean_request_ok(1'b1, 48'hffff_ff40, 2'b10, 3'd6, 3'd6, BASE[1], LIMIT[1])
        && p2_clean_request_ok(1'b1, 48'hffff_ffc0, 2'b10, 3'd6, 3'd6, BASE[1], LIMIT[1])
        && !p2_clean_request_ok(1'b0, 48'h2040, 2'b10, 3'd1, 3'd1, BASE[0], LIMIT[0])
        && !p2_clean_request_ok(1'b1, 48'hffff_ff80, 2'b01, 3'd6, 3'd6, BASE[1], LIMIT[1])
        && !p2_clean_request_ok(1'b0, 48'h2000, 2'b11, 3'd1, 3'd1, BASE[0], LIMIT[0])
        && !p2_clean_request_ok(1'b0, 48'h2000, 2'b01, 3'd6, 3'd1, BASE[0], LIMIT[0])
        && !p2_clean_home_address_ok(1'b1, 48'h2040, BASE[0], LIMIT[0])
        && !p2_clean_home_address_ok(1'b0, 48'h2100, BASE[0], LIMIT[0])
        && !p2_clean_home_address_ok(1'b1, 48'h1_0000_0040, BASE[1], LIMIT[1])
        && !p2_clean_home_address_ok(1'b1, 48'hffff_ffff_ffc0, BASE[1], LIMIT[1])
        && p2_clean_core_op_allowed(COH_REQ_GETS) && p2_clean_core_op_allowed(COH_REQ_PUTS)
        && !p2_clean_core_op_allowed(COH_REQ_GETM) && !p2_clean_core_op_allowed(COH_REQ_PUTM);

    // Strict lint resolves [1:1] for all passing compile-time probes. A
    // test configuration with overlapping, individually valid windows
    // yields an ascending [0:1] and fails without running a native model.
    localparam int RESULT_MSB = STATIC_OK ? 1 : 0;
    wire [RESULT_MSB:1] static_check = '1;
    assign static_witness = &static_check;

    assign pair_valid = p2_clean_pair_valid(base_in, limit_in);
    assign actual_hash_home = p2_clean_home_for_addr(addr);
    assign actual_home_mask = p2_clean_sector_mask(actual_home);
    assign allowed = pair_valid && p2_clean_core_op_allowed(op)
        && p2_clean_request_ok(actual_home, addr, mask, part, grants[actual_home],
                               base_in[actual_home], limit_in[actual_home]);
endmodule
