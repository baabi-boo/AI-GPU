// SPDX-License-Identifier: Apache-2.0
//
// Select one already prepared resident source for the sole stock pair.
// A private reservation freezes the source/group identities before the
// first routed VALID. It is not acceptance: the original binder's joint
// loan and stock handshake is still the only public completion of bind.
// The selector does not issue work, synthesize a receipt, or accept a
// release. The existing binder must verify and perform the latter.
module VX_dxa_v2_guarded_resident_source_select #(
    parameter logic [1:0][31:0] SOURCE_BASE = {32'h0000_3080, 32'h0000_3000},
    parameter logic [1:0][31:0] METADATA_BASE = {32'h0000_3200, 32'h0000_3180}
) (
    input wire clk,
    input wire reset,
    input wire media_open,

    input wire bind_valid,
    output wire bind_ready,
    // Pure structural preflight for the immutable public command. The
    // actual stock pair still checks phases, owner rules and tile readiness.
    input wire bind_context_ok,
    input wire bind_slot,
    input wire [31:0] bind_source_epoch,
    input wire [31:0] bind_epoch,
    input wire [1:0][31:0] bind_seq,

    input wire [1:0] source_prepared,
    input wire [1:0] source_lease_active,
    input wire [1:0][31:0] source_lease_epoch,
    input wire [1:0] source_quarantined,
    input wire [1:0] source_release_fire,

    input wire adapter_active,
    // From the exact binder, independent of lender READY, the lender's
    // current quarantine, and any combinational checked release pulse.
    input wire adapter_transport_fault,
    input wire tile_lease_active,
    output wire route_bind_valid,
    // This is the exact binder's accepted joint-loan/tile READY.
    input wire route_bind_ready,

    output wire [1:0] route_mask,
    output wire scope_valid,
    output wire scope_live,
    output wire selected_slot,
    output wire [31:0] selected_source_epoch,
    output wire [31:0] selected_group_epoch,
    output wire [1:0][31:0] selected_seq,
    output wire [31:0] selected_source_base,
    output wire [31:0] selected_source_end,
    output wire [31:0] selected_metadata_base,
    output wire [31:0] selected_metadata_end,
    output wire [1:0] slot_transport_fault,

    output wire configuration_ok,
    output wire scope_reserve_fire,
    output wire route_joint_fire,
    output wire scope_clear_fire,
    output logic protocol_fault
);
    localparam logic [32:0] LOW_HALF_END = 33'h08000_0000;
    localparam logic [1:0][32:0] SOURCE_START =
        {{1'b0, SOURCE_BASE[1]}, {1'b0, SOURCE_BASE[0]}};
    localparam logic [1:0][32:0] SOURCE_END =
        {SOURCE_START[1] + 33'd128, SOURCE_START[0] + 33'd128};
    localparam logic [1:0][32:0] META_START =
        {{1'b0, METADATA_BASE[1]}, {1'b0, METADATA_BASE[0]}};
    localparam logic [1:0][32:0] META_END =
        {META_START[1] + 33'd128, META_START[0] + 33'd128};

    function automatic logic disjoint(
        input logic [32:0] a_start, a_end, b_start, b_end
    );
        return a_end <= b_start || b_end <= a_start;
    endfunction

    localparam bit SHAPE_OK = SOURCE_BASE[0][6:0] == 0 && SOURCE_BASE[1][6:0] == 0
        && METADATA_BASE[0][5:0] == 0 && METADATA_BASE[1][5:0] == 0
        && SOURCE_END[0] <= LOW_HALF_END && SOURCE_END[1] <= LOW_HALF_END
        && META_END[0] <= LOW_HALF_END && META_END[1] <= LOW_HALF_END
        && disjoint(SOURCE_START[0], SOURCE_END[0], SOURCE_START[1], SOURCE_END[1])
        && disjoint(META_START[0], META_END[0], META_START[1], META_END[1])
        && disjoint(SOURCE_START[0], SOURCE_END[0], META_START[0], META_END[0])
        && disjoint(SOURCE_START[0], SOURCE_END[0], META_START[1], META_END[1])
        && disjoint(SOURCE_START[1], SOURCE_END[1], META_START[0], META_END[0])
        && disjoint(SOURCE_START[1], SOURCE_END[1], META_START[1], META_END[1]);
    if (!SHAPE_OK) begin : g_bad_geometry
        initial $fatal(1, "resident source selector: invalid or overlapping low-half reservations");
    end
    assign configuration_ok = SHAPE_OK;

    typedef enum logic [1:0] {IDLE, RESERVED, LIVE} state_t;
    state_t state_q;
    logic slot_q;
    logic [31:0] source_epoch_q, group_epoch_q, group_floor_q;
    logic [1:0][31:0] seq_q, seq_floor_q;
    logic offer_held_q, checked_release_q, old_idle_q;

    assign scope_valid = !reset && state_q != IDLE;
    assign scope_live = !reset && state_q == LIVE;
    assign selected_slot = scope_valid && slot_q;
    assign route_mask = scope_valid ? (slot_q ? 2'b10 : 2'b01) : 2'b00;
    assign selected_source_epoch = scope_valid ? source_epoch_q : '0;
    assign selected_group_epoch = scope_valid ? group_epoch_q : '0;
    assign selected_seq = scope_valid ? seq_q : '0;
    assign selected_source_base = scope_valid ? SOURCE_BASE[slot_q] : '0;
    assign selected_source_end = scope_valid ? SOURCE_END[slot_q][31:0] : '0;
    assign selected_metadata_base = scope_valid ? METADATA_BASE[slot_q] : '0;
    assign selected_metadata_end = scope_valid ? META_END[slot_q][31:0] : '0;

    wire selected_owned = scope_valid && source_lease_active[slot_q]
                       && source_lease_epoch[slot_q] == source_epoch_q;
    // The retained identity, not a current input selector or the lender's
    // combinational status/READY/release, chooses where this fault goes.
    // A newer arm after the old checked release is not this fault's owner.
    assign slot_transport_fault = route_mask
        & {2{selected_owned && (adapter_transport_fault || protocol_fault)}};

    wire stock_idle = !adapter_active && !tile_lease_active;
    wire health_ok = media_open && !adapter_transport_fault && !protocol_fault;
    wire request_fresh = bind_epoch > group_floor_q
                      && bind_seq[0] > seq_floor_q[0] && bind_seq[1] > seq_floor_q[1]
                      && bind_seq[0] != bind_seq[1];
    wire candidate_owned = bind_source_epoch != 0 && source_prepared[bind_slot]
                        && source_lease_active[bind_slot] && !source_quarantined[bind_slot]
                        && source_lease_epoch[bind_slot] == bind_source_epoch;
    assign scope_reserve_fire = !reset && state_q == IDLE && SHAPE_OK && health_ok && stock_idle
                             && source_release_fire == 0 && bind_valid && bind_context_ok
                             && request_fresh && candidate_owned;

    wire request_exact = bind_slot == slot_q && bind_source_epoch == source_epoch_q
                      && bind_epoch == group_epoch_q && bind_seq == seq_q;
    wire public_exact = bind_valid && bind_context_ok && request_exact;
    wire may_offer = public_exact && selected_owned && source_prepared[slot_q]
                  && !source_quarantined[slot_q] && health_ok && stock_idle && source_release_fire == 0;
    // The parent holds the complete public descriptor while stalled;
    // the exact next binder retains the wide job on its own held offer.
    // A late fault cannot change this already exposed route or its tuple.
    assign route_bind_valid = !reset && state_q == RESERVED && (offer_held_q || may_offer);
    assign route_joint_fire = route_bind_valid && route_bind_ready;
    assign bind_ready = route_joint_fire && public_exact && selected_owned;

    // Only the original selected checked release can arm scope clearance.
    // Observe slot idle on a later edge. A provably newer rearm after that
    // idle edge need not wait for this record to be removed.
    wire checked_release = scope_live && !checked_release_q && adapter_active
                        && !tile_lease_active && selected_owned && source_release_fire == route_mask;
    wire fault_now = !reset && (
        (state_q == IDLE && !stock_idle)
        || (state_q == RESERVED && (!public_exact || !selected_owned || !stock_idle))
        || (scope_live && !checked_release_q && (!adapter_active || !selected_owned))
        || ((|source_release_fire) && !checked_release));
    assign scope_clear_fire = scope_live && checked_release_q && old_idle_q
                           && stock_idle && !selected_owned && health_ok && !fault_now;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            slot_q <= 1'b0;
            source_epoch_q <= '0;
            group_epoch_q <= '0;
            seq_q <= '0;
            group_floor_q <= '0;
            seq_floor_q <= '0;
            offer_held_q <= 1'b0;
            checked_release_q <= 1'b0;
            old_idle_q <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            if (fault_now)
                protocol_fault <= 1'b1;
            case (state_q)
                IDLE: if (scope_reserve_fire) begin
                    state_q <= RESERVED;
                    slot_q <= bind_slot;
                    source_epoch_q <= bind_source_epoch;
                    group_epoch_q <= bind_epoch;
                    seq_q <= bind_seq;
                end
                RESERVED: begin
                    if (route_bind_valid && !route_bind_ready)
                        offer_held_q <= 1'b1;
                    if (route_joint_fire) begin
                        state_q <= LIVE;
                        offer_held_q <= 1'b0;
                        // Commit the stock identity floor on the true
                        // lower joint edge, never on simple reservation.
                        group_floor_q <= group_epoch_q;
                        seq_floor_q <= seq_q;
                    end
                end
                LIVE: begin
                    if (checked_release)
                        checked_release_q <= 1'b1;
                    if (checked_release_q && !source_lease_active[slot_q])
                        old_idle_q <= 1'b1;
                    if (scope_clear_fire) begin
                        state_q <= IDLE;
                        checked_release_q <= 1'b0;
                        old_idle_q <= 1'b0;
                    end
                end
                default: protocol_fault <= 1'b1;
            endcase
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        bind_valid && !bind_ready |=> bind_valid
        && $stable({bind_context_ok, bind_slot, bind_source_epoch, bind_epoch, bind_seq}));
    assert property (@(posedge clk) disable iff (reset)
        scope_valid |-> $onehot(route_mask));
    assert property (@(posedge clk) disable iff (reset)
        scope_reserve_fire |-> !route_bind_valid && !bind_ready && !scope_valid);
    assert property (@(posedge clk) disable iff (reset)
        scope_valid && !scope_clear_fire |=> scope_valid
        && $stable({selected_slot, selected_source_epoch, selected_group_epoch, selected_seq,
                    selected_source_base, selected_source_end, selected_metadata_base, selected_metadata_end}));
    assert property (@(posedge clk) disable iff (reset)
        route_bind_valid && !route_bind_ready |=> route_bind_valid);
    assert property (@(posedge clk) disable iff (reset)
        bind_valid && bind_ready |-> route_joint_fire && selected_owned && request_exact);
    assert property (@(posedge clk) disable iff (reset)
        route_joint_fire |=> scope_live);
    assert property (@(posedge clk) disable iff (reset)
        (|slot_transport_fault) |-> slot_transport_fault == route_mask && selected_owned);
    assert property (@(posedge clk) disable iff (reset)
        scope_clear_fire |-> checked_release_q && old_idle_q && !selected_owned && stock_idle);
    assert property (@(posedge clk) disable iff (reset)
        fault_now |=> protocol_fault);
`endif
endmodule
