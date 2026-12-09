// SPDX-License-Identifier: Apache-2.0

// Positive, static aperture policy for one trusted patrol ARM. The
// original lease still owns the epoch, exact range, and earned finish.
// This selector neither arbitrates requesters nor issues or retires RUNs.
module VX_hbm3e_rs_patrol_aperture_select #(
    parameter logic [1:0] APERTURE_ENABLE = 2'b11,
    parameter logic [1:0][32:0] APERTURE_BASE = {33'h0_0000_2480, 33'h0_0000_2440},
    parameter logic [1:0][32:0] APERTURE_END = {33'h0_0000_2500, 33'h0_0000_2480},
    parameter logic [1:0][26:0] APERTURE_MAX_BEATS = {27'd2, 27'd1}
) (
    input  wire        clk,
    input  wire        reset,

    input  wire [31:0] candidate_epoch,
    input  wire [32:0] candidate_start,
    input  wire [32:0] candidate_end,
    output wire        candidate_ok,
    input  wire        scope_accept,

    input  wire        scope_finish,
    input  wire [31:0] finish_epoch,
    input  wire        finish_debt_left,

    output wire        scope_live,
    output wire [31:0] scope_epoch,
    output wire [32:0] scope_start,
    output wire [32:0] scope_end,
    output wire [26:0] scope_beats,
    output wire [3:0]  scope_target_mask,
    output wire        protocol_fault,
    output wire        configuration_ok,
    output wire [1:0]  scope_aperture_mask
);
    localparam logic [32:0] PHYSICAL_END = 33'h1_0000_0000;

    function automatic bit valid_row(
        input logic [32:0] base,
        input logic [32:0] limit,
        input logic [26:0] cap
    );
        return ((base[5:0] == '0 && limit[5:0] == '0 && base < limit
            && limit <= PHYSICAL_END && cap != 0 && cap <= 27'd256) === 1'b1);
    endfunction

    localparam bit ENABLE_OK = (APERTURE_ENABLE === 2'b01)
        || (APERTURE_ENABLE === 2'b10) || (APERTURE_ENABLE === 2'b11);
    localparam bit BOTH = APERTURE_ENABLE === 2'b11;
    localparam bit DISJOINT = ((APERTURE_END[0] <= APERTURE_BASE[1]
        || APERTURE_END[1] <= APERTURE_BASE[0]) === 1'b1);
    localparam bit POLICY_OK = ENABLE_OK && (!BOTH || DISJOINT)
        && (!APERTURE_ENABLE[0] || valid_row(APERTURE_BASE[0], APERTURE_END[0], APERTURE_MAX_BEATS[0]))
        && (!APERTURE_ENABLE[1] || valid_row(APERTURE_BASE[1], APERTURE_END[1], APERTURE_MAX_BEATS[1]));
    assign configuration_ok = POLICY_OK;

    // The lease envelope is a second bound, not authority for its gaps
    // or for a request that would cross two rows. For an invalid table,
    // instantiate a legal inert envelope and deny every policy admission.
    localparam bit LOWER_ROW = (APERTURE_ENABLE === 2'b10)
        || (BOTH && APERTURE_BASE[1] < APERTURE_BASE[0]);
    localparam bit UPPER_ROW = BOTH ? !LOWER_ROW : LOWER_ROW;
    localparam bit CAP_ROW = (APERTURE_ENABLE === 2'b10)
        || (BOTH && APERTURE_MAX_BEATS[1] > APERTURE_MAX_BEATS[0]);
    localparam logic [32:0] LEASE_BASE = POLICY_OK ? APERTURE_BASE[LOWER_ROW] : 33'd64;
    localparam logic [32:0] LEASE_END = POLICY_OK ? APERTURE_END[UPPER_ROW] : 33'd128;
    localparam logic [26:0] LEASE_CAP = POLICY_OK ? APERTURE_MAX_BEATS[CAP_ROW] : 27'd1;

    wire live = reset === 1'b0;
    wire well_formed = ((candidate_start[5:0] == '0 && candidate_end[5:0] == '0
        && candidate_start < candidate_end) === 1'b1);
    wire [26:0] requested_beats = candidate_end[32:6] - candidate_start[32:6];
    wire [1:0] row_hit;
    for (genvar row = 0; row < 2; ++row) begin : g_row
        assign row_hit[row] = (APERTURE_ENABLE[row] === 1'b1) && well_formed
            && ((candidate_start >= APERTURE_BASE[row] && candidate_end <= APERTURE_END[row]
                && requested_beats <= APERTURE_MAX_BEATS[row]) === 1'b1);
    end
    wire unique_row = (row_hit === 2'b01) || (row_hit === 2'b10);
    logic [1:0] aperture_q;
    logic policy_fault_q;
    wire lease_ok, lease_fault;
    wire allow_candidate = live && POLICY_OK && unique_row && (policy_fault_q === 1'b0);
    assign candidate_ok = allow_candidate && lease_ok;
    wire take = candidate_ok && (scope_accept === 1'b1);
    wire forbidden_accept = !allow_candidate && (scope_accept !== 1'b0);

    VX_hbm3e_rs_patrol_window_lease #(
        .APERTURE_BASE(LEASE_BASE), .APERTURE_END(LEASE_END), .MAX_BEATS(LEASE_CAP)
    ) u_lease (
        .clk, .reset, .candidate_epoch, .candidate_start, .candidate_end,
        .candidate_ok(lease_ok), .scope_accept(allow_candidate ? scope_accept : 1'b0),
        .scope_finish, .finish_epoch, .finish_debt_left,
        .scope_live, .scope_epoch, .scope_start, .scope_end, .scope_beats,
        .scope_target_mask, .protocol_fault(lease_fault)
    );

    assign scope_aperture_mask = scope_live ? aperture_q : '0;
    assign protocol_fault = live && ((policy_fault_q === 1'b1) || lease_fault);
    always_ff @(posedge clk) begin
        if (reset) begin
            aperture_q <= '0;
            policy_fault_q <= 1'b0;
        end else if (live) begin
            // Only an internal booking pulse can make a policy violation
            // sticky. Changing a denied candidate is not an earned event.
            if (forbidden_accept)
                policy_fault_q <= 1'b1;
            if (take)
                aperture_q <= row_hit;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        take |=> scope_live && scope_aperture_mask == $past(row_hit));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        scope_live |=> !scope_live || $stable(scope_aperture_mask));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        scope_live |-> $onehot(scope_aperture_mask) && (scope_aperture_mask & ~APERTURE_ENABLE) == '0);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !configuration_ok |-> !candidate_ok && !scope_live);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        forbidden_accept |=> protocol_fault);
    for (genvar row = 0; row < 2; ++row) begin : g_scope_contract
        assert property (@(posedge clk) disable iff (reset !== 1'b0)
            scope_aperture_mask[row] |-> scope_start >= APERTURE_BASE[row] && scope_end <= APERTURE_END[row]
            && scope_beats <= APERTURE_MAX_BEATS[row]);
    end
`endif
endmodule
