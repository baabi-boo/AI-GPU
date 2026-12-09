// SPDX-License-Identifier: Apache-2.0

// Preserve the settled old-generation proof across the deliberate reader
// close. A matching allocation is not itself proof of drained stock debt.
module VX_dxa_v2_b2_generation_drain_fence (
    input  wire        clk,
    input  wire        reset,
    input  wire        independent_fault,
    input  wire        old_routes_quiet,

    input  wire        scope_valid,
    input  wire [31:0] scope_epoch,
    input  wire [63:0] scope_base, scope_first, scope_last,
    input  wire        ledger_booked,
    input  wire [31:0] ledger_epoch,
    input  wire [63:0] ledger_base, ledger_first, ledger_last,
    input  wire        ledger_settled,
    input  wire        ledger_sealed,
    input  wire [31:0] ledger_sealed_epoch,
    input  wire [63:0] ledger_sealed_end,
    input  wire [1:0]  ledger_host_paid, ledger_retire_seen,

    input  wire [63:0] staged_tail, qualified_tail, retired_tail,
    input  wire [1:0]  slot_live,
    input  wire        dispatch_owed,
    input  wire        queue_busy,

    output wire        scope_identity,
    output wire        drain_proven
);
    typedef struct packed {
        logic [31:0] epoch;
        logic [63:0] base, first_ticket, last_ticket;
    } scope_t;

    function automatic bit known(input logic reduced);
        return (reduced === 1'b0) || (reduced === 1'b1);
    endfunction

    wire [64:0] first_wide = {1'b0, scope_base} + 65'd64;
    wire [64:0] last_wide  = {1'b0, scope_base} + 65'd128;
    wire live = reset === 1'b0;
    wire scope_t scope_now  = {scope_epoch, scope_base, scope_first, scope_last};
    wire scope_t ledger_now = {ledger_epoch, ledger_base, ledger_first, ledger_last};
    wire scope_shape = known(^scope_now) && (scope_epoch != 32'd0)
        && (scope_base[6:0] == 7'd0)
        && (first_wide === {1'b0, scope_first}) && (last_wide === {1'b0, scope_last});

    assign scope_identity = live && (scope_valid === 1'b1) && scope_shape
        && (ledger_booked === 1'b1) && (ledger_now === scope_now);

    wire exact_drain = scope_identity && (ledger_sealed === 1'b1)
        && (ledger_sealed_epoch === scope_epoch) && (ledger_sealed_end === scope_last)
        && (ledger_host_paid === 2'b11) && (ledger_retire_seen === 2'b11)
        && (staged_tail === scope_last) && (qualified_tail === scope_last)
        && (retired_tail === scope_last) && (slot_live === 2'b00)
        && (dispatch_owed === 1'b0) && (queue_busy === 1'b0)
        && (old_routes_quiet === 1'b1) && (independent_fault === 1'b0);

    // The ledger's live drain can depend on accepted interface events.
    // Sample it, but do not feed that combinational dependency onward.
    // Current identity, quiet and fault can still veto on the same edge.
    wire sample = exact_drain && (ledger_settled === 1'b1);
    logic sampled_q;
    scope_t saved_q;
    assign drain_proven = exact_drain && (sampled_q === 1'b1) && (saved_q === scope_now);

    always_ff @(posedge clk) begin
        if (reset !== 1'b0) begin
            sampled_q <= 1'b0;
            saved_q <= '0;
        end else begin
            sampled_q <= sample;
            if (sample)
                saved_q <= scope_now;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        sample |=> (sampled_q === 1'b1) && (saved_q === $past(scope_now)));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !sample |=> (sampled_q === 1'b0));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        drain_proven |-> $past(sample) && (scope_now === $past(scope_now)));
`endif
endmodule
