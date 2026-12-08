// SPDX-License-Identifier: Apache-2.0
//
// Demand-only snapshot of up to two previously read, immutable source
// beats for one protected stock job. It is not a cache for arbitrary
// memory. The real selected loan holder excludes writers for this whole
// physical span until the original job's checked retirement/release.
// A hit uses bytes already sampled cleanly in that scope; it does not
// re-observe media or run ECC again. No prefetch, coherence, or replay.
module VX_dxa_v2_guarded_source_read_buffer #(
    parameter integer GUARD_TAG_WIDTH = 8
) (
    input wire clk,
    input wire reset,

    // Actual joint bind and later checked scope-clear edges, not offers.
    // The caller presents the full same selected record through closure.
    input wire scope_open_fire,
    input wire scope_close_fire,
    input wire scope_lease_active,
    input wire scope_transport_fault,
    input wire scope_slot,
    input wire [31:0] scope_source_epoch,
    input wire [31:0] scope_group_epoch,
    input wire [31:0] scope_source_base,
    input wire [31:0] scope_source_end,

    input wire                          client_req_valid,
    output wire                         client_req_ready,
    input wire [1:0]                    client_req_op,
    input wire [24:0]                   client_req_beat,
    input wire [GUARD_TAG_WIDTH-1:0]     client_req_tag,
    input wire [511:0]                  client_req_data,
    input wire [63:0]                   client_req_strobe,
    output wire                         client_rsp_valid,
    input wire                          client_rsp_ready,
    output wire [1:0]                   client_rsp_op,
    output wire [GUARD_TAG_WIDTH-1:0]    client_rsp_tag,
    output wire [511:0]                 client_rsp_data,
    output wire                         client_rsp_corrected,
    output wire                         client_rsp_error,

    output wire                         guard_req_valid,
    input wire                          guard_req_ready,
    output wire [1:0]                   guard_req_op,
    output wire [25:0]                  guard_req_beat,
    output wire [GUARD_TAG_WIDTH-1:0]    guard_req_tag,
    output wire [511:0]                 guard_req_data,
    output wire [63:0]                  guard_req_strobe,
    input wire                          guard_rsp_valid,
    output wire                         guard_rsp_ready,
    input wire [1:0]                    guard_rsp_op,
    input wire [GUARD_TAG_WIDTH-1:0]     guard_rsp_tag,
    input wire [511:0]                  guard_rsp_data,
    input wire                          guard_rsp_corrected,
    input wire                          guard_rsp_error,

    output wire scope_active,
    output wire idle,
    output wire scope_read_error,
    output logic protocol_fault,
    output wire [1:0] snapshot_valid_mask,
    output wire demand_fire,
    output wire hit_fire,
    output wire miss_fire,
    output wire guard_pay_fire,
    output wire snapshot_fill_fire
);
    localparam logic [1:0] READ = 2'd0;
    localparam logic [32:0] LOW_HALF_END = 33'h08000_0000;
    if (GUARD_TAG_WIDTH < 1) begin : g_bad_tag
        initial $fatal(1, "guarded source read buffer: guard tag must be nonempty");
    end

    typedef enum logic [1:0] {IDLE, MISS_OFFER, MISS_WAIT, REPLY} state_t;
    state_t state_q;
    logic active_q, slot_q, media_error_q;
    logic [31:0] source_epoch_q, group_epoch_q;
    logic [24:0] first_beat_q;
    logic [1:0] snapshot_valid_q;
    logic [1:0][511:0] snapshot_data_q;

    logic upper_q;
    logic [GUARD_TAG_WIDTH-1:0] tag_q;
    logic [511:0] reply_data_q;
    logic reply_corrected_q, reply_error_q;

    wire [32:0] candidate_end = {1'b0, scope_source_base} + 33'd128;
    wire scope_shape = scope_source_epoch != 0 && scope_group_epoch != 0
                    && scope_source_base[6:0] == 0 && candidate_end <= LOW_HALF_END
                    && scope_source_end == candidate_end[31:0];
    wire [31:0] held_base = {1'b0, first_beat_q, 6'b0};
    // This addition is already aperture-checked on the accepted open.
    wire [31:0] held_end = held_base + 32'd128;
    wire owned_scope = active_q && scope_slot == slot_q
                    && scope_source_epoch == source_epoch_q && scope_group_epoch == group_epoch_q
                    && scope_source_base == held_base && scope_source_end == held_end;

    assign scope_active = !reset && active_q;
    assign idle = !reset && state_q == IDLE;
    assign scope_read_error = scope_active && media_error_q;
    assign snapshot_valid_mask = scope_active ? snapshot_valid_q : '0;

    // The stock path cannot request data on the bind or checked clear
    // edge. Still match the authentic earlier OPEN even if a late platform
    // fault would now forbid fresh requests into that already bound scope.
    wire legal_open = !active_q && idle && scope_shape && scope_lease_active
                   && !scope_close_fire && !client_req_valid && !guard_rsp_valid;
    wire legal_close = owned_scope && idle && !scope_open_fire && !client_req_valid
                    && !guard_rsp_valid && !scope_transport_fault && !protocol_fault && !media_error_q;
    wire open_take = !reset && scope_open_fire && legal_open;
    wire close_take = !reset && scope_close_fire && legal_close;

    // The widened open check plus 128-byte alignment makes the adjacent
    // upper beat representable before this exact 25-to-26 expansion.
    wire [24:0] upper_beat = first_beat_q + 25'd1;
    wire request_upper = client_req_beat == upper_beat;
    wire request_shape = (client_req_beat == first_beat_q || request_upper)
                      && client_req_op == READ && client_req_data == '0 && client_req_strobe == '0;

    assign guard_req_valid = !reset && state_q == MISS_OFFER;
    assign guard_req_op = READ;
    assign guard_req_beat = guard_req_valid ? {1'b0, (upper_q ? upper_beat : first_beat_q)} : '0;
    assign guard_req_tag = guard_req_valid ? tag_q : '0;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire guard_req_fire = guard_req_valid && guard_req_ready;

    // The attached guard's true terminal is registered. An earlier echo,
    // wrong phase/direction/tag, or unrelated return cannot spend a miss.
    // Keep the debt and poison its eventual checked result. Once a result
    // is offered upstream it is immutable even on a later unrelated fault.
    assign guard_rsp_ready = !reset;
    wire received = guard_rsp_valid && guard_rsp_ready;
    assign guard_pay_fire = received && state_q == MISS_WAIT
                         && guard_rsp_op == READ && guard_rsp_tag == tag_q;
    wire foreign_reply = received && !guard_pay_fire;
    wire malformed_reply = guard_pay_fire && guard_rsp_error
                        && (guard_rsp_corrected || (|guard_rsp_data));
    wire fault_now = !reset && (
        (scope_open_fire && !legal_open)
        || (scope_close_fire && !legal_close)
        || (active_q && !owned_scope)
        || (state_q != IDLE && !scope_lease_active)
        || (client_req_valid && (!owned_scope || !request_shape))
        || foreign_reply || malformed_reply);

    assign client_req_ready = idle && owned_scope && scope_lease_active && request_shape
                           && !scope_open_fire && !scope_close_fire && !protocol_fault
                           && !scope_transport_fault && !media_error_q && !fault_now;
    assign demand_fire = client_req_valid && client_req_ready;
    assign hit_fire = demand_fire && snapshot_valid_q[request_upper];
    assign miss_fire = demand_fire && !snapshot_valid_q[request_upper];
    wire reply_bad = guard_rsp_error || protocol_fault || fault_now;
    assign snapshot_fill_fire = guard_pay_fire && !reply_bad && !guard_rsp_corrected
                              && !scope_transport_fault && scope_lease_active && owned_scope;

    assign client_rsp_valid = !reset && state_q == REPLY;
    assign client_rsp_op = READ;
    assign client_rsp_tag = client_rsp_valid ? tag_q : '0;
    assign client_rsp_data = client_rsp_valid ? reply_data_q : '0;
    assign client_rsp_corrected = client_rsp_valid && reply_corrected_q;
    assign client_rsp_error = client_rsp_valid && reply_error_q;
    wire client_rsp_fire = client_rsp_valid && client_rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            active_q <= 1'b0;
            slot_q <= 1'b0;
            media_error_q <= 1'b0;
            source_epoch_q <= '0;
            group_epoch_q <= '0;
            first_beat_q <= '0;
            snapshot_valid_q <= '0;
            snapshot_data_q <= '0;
            upper_q <= 1'b0;
            tag_q <= '0;
            reply_data_q <= '0;
            reply_corrected_q <= 1'b0;
            reply_error_q <= 1'b0;
            protocol_fault <= 1'b0;
        end else begin
            if (fault_now)
                protocol_fault <= 1'b1;
            if (open_take) begin
                active_q <= 1'b1;
                slot_q <= scope_slot;
                source_epoch_q <= scope_source_epoch;
                group_epoch_q <= scope_group_epoch;
                first_beat_q <= scope_source_base[30:6];
            end else if (close_take) begin
                active_q <= 1'b0;
            end
            // Forget authority, not an erasure claim. Neither transition
            // cancels a held or owed request/response.
            if (open_take || close_take) begin
                snapshot_valid_q <= '0;
                media_error_q <= 1'b0;
            end else if (snapshot_fill_fire) begin
                snapshot_valid_q[upper_q] <= 1'b1;
                snapshot_data_q[upper_q] <= guard_rsp_data;
            end else if (guard_pay_fire && guard_rsp_error && !malformed_reply) begin
                media_error_q <= 1'b1;
            end

            case (state_q)
                IDLE: if (demand_fire) begin
                    tag_q <= client_req_tag;
                    upper_q <= request_upper;
                    if (hit_fire) begin
                        reply_data_q <= snapshot_data_q[request_upper];
                        reply_corrected_q <= 1'b0;
                        reply_error_q <= 1'b0;
                        state_q <= REPLY;
                    end else
                        state_q <= MISS_OFFER;
                end
                MISS_OFFER: if (guard_req_fire)
                    state_q <= MISS_WAIT;
                MISS_WAIT: if (guard_pay_fire) begin
                    reply_data_q <= reply_bad ? '0 : guard_rsp_data;
                    reply_corrected_q <= !reply_bad && guard_rsp_corrected;
                    reply_error_q <= reply_bad;
                    state_q <= REPLY;
                end
                REPLY: if (client_rsp_fire)
                    state_q <= IDLE;
                default: protocol_fault <= 1'b1;
            endcase
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        client_req_valid && !client_req_ready |=> client_req_valid &&
        $stable({client_req_op, client_req_beat, client_req_tag, client_req_data, client_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid &&
        $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        client_rsp_valid && !client_rsp_ready |=> client_rsp_valid &&
        $stable({client_rsp_op, client_rsp_tag, client_rsp_data, client_rsp_corrected, client_rsp_error}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid |-> scope_active && !guard_req_beat[25] && guard_req_op == READ);
    assert property (@(posedge clk) disable iff (reset)
        guard_pay_fire |-> $past(state_q == MISS_WAIT || guard_req_fire));
    assert property (@(posedge clk) disable iff (reset)
        state_q == MISS_WAIT && foreign_reply |=> state_q == MISS_WAIT);
    assert property (@(posedge clk) disable iff (reset)
        snapshot_fill_fire |-> guard_pay_fire && !guard_rsp_error && !guard_rsp_corrected);
    assert property (@(posedge clk) disable iff (reset)
        hit_fire |-> !guard_req_valid && !guard_pay_fire);
    assert property (@(posedge clk) disable iff (reset)
        scope_active && !close_take |=> scope_active &&
        $stable({slot_q, source_epoch_q, group_epoch_q, first_beat_q}));
    assert property (@(posedge clk) disable iff (reset)
        (open_take || close_take) |=> snapshot_valid_mask == 0);
    assert property (@(posedge clk) disable iff (reset)
        scope_read_error |-> !demand_fire);
    assert property (@(posedge clk) disable iff (reset)
        client_rsp_valid && client_rsp_error |-> client_rsp_data == 0 && !client_rsp_corrected);
`endif
endmodule
