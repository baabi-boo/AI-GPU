// SPDX-License-Identifier: Apache-2.0

// Optional local ticketed staging for one B2 doorbell and one serial
// guarded descriptor service. This block owns two trusted records; it does
// not create grants or interpret an untrusted CP ring. Only an independent
// matching reusable retirement proof releases the old slot. The wrapper
// owes that proof from the genuine descriptor and host retirement path.
module VX_dxa_v2_b2_descriptor_stage_owner #(
    parameter integer CMD_WIDTH = 32
) (
    input  wire clk,
    input  wire reset,
    input  wire enable,
    input  wire stop_new,
    input  wire queue_clear,
    input  wire independent_fault,

    // Actual registered stock q_state.tail, in bytes. This is not the
    // uncommitted LO write and it is never a descriptor or grant pointer.
    input  wire [63:0] committed_tail,

    input  wire stage_valid,
    output wire stage_ready,
    input  wire [63:0] stage_ticket,
    input  wire [31:0] stage_epoch,
    input  wire [CMD_WIDTH-1:0] stage_cmd,

    output wire dispatch_valid,
    input  wire dispatch_ready,
    output wire [63:0] dispatch_ticket,
    output wire [31:0] dispatch_epoch,
    output wire [CMD_WIDTH-1:0] dispatch_cmd,

    input  wire retire_valid,
    output wire retire_ready,
    input  wire [63:0] retire_ticket,
    input  wire [31:0] retire_epoch,
    input  wire retire_reusable,

    output wire [63:0] staged_tail,
    output wire [63:0] qualified_tail,
    output wire [63:0] retired_tail,
    output wire [1:0] slot_live,
    output wire dispatch_owed,
    output wire busy,
    output wire parked,
    output wire protocol_fault
);
    if (CMD_WIDTH < 1) begin : g_bad_width
        initial $fatal(1, "VX_dxa_v2_b2_descriptor_stage_owner: command width must be positive");
    end

    typedef struct packed {
        logic [63:0] ticket;
        logic [31:0] epoch;
        logic [CMD_WIDTH-1:0] command;
    } entry_t;

    entry_t slot_q[2];
    logic [1:0] live_slot_q;
    logic offered_q, owed_q;
    logic protocol_q, transport_park_q;
    logic [63:0] staged_q, aged_staged_q, qualified_q, retired_q;

    function automatic bit known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire run_new = (enable === 1'b1) && (stop_new === 1'b0);
    wire [64:0] next_stage = {1'b0, staged_q} + 65'd64;
    wire [64:0] next_dispatch = {1'b0, retired_q} + 65'd64;
    // The first end ticket (64) occupies slot zero. Select from the
    // preceding aligned logical frontier, never an unchecked tail pin.
    wire stage_index = staged_q[6];
    wire front_index = retired_q[6];
    wire entry_t front = slot_q[front_index];

    // An extra registered age is necessary here. q_state.tail and staged_q
    // can both change on the *same* physical edge. Using staged_q directly
    // would let a coincident trusted push authorize that HI doorbell.
    wire tail_ok = known(^committed_tail) && (committed_tail[5:0] == 0)
        && (committed_tail >= qualified_q) && (committed_tail <= aged_staged_q);
    wire bad_tail = !tail_ok;
    wire stage_shape = !next_stage[64] && (stage_ticket === next_stage[63:0])
        && known(^{stage_epoch, stage_cmd}) && (stage_epoch != 32'd0);
    wire bad_stage = run_new && (stage_valid !== 1'b0) && ((stage_valid !== 1'b1) || !stage_shape);

    // A proof is owed only *after* actual dispatch acceptance. A matched
    // known nonreusable proof parks the old record without consuming it.
    // This port does not acknowledge or backpressure the host transaction.
    wire retire_match = owed_q && live_slot_q[front_index] && (retire_ticket === front.ticket)
        && (retire_epoch === front.epoch);
    wire bad_retire = (retire_valid !== 1'b0)
        && ((retire_valid !== 1'b1) || !retire_match || !known(retire_reusable));
    wire nonreusable = (retire_valid === 1'b1) && retire_match && (retire_reusable === 1'b0);

    // Clear is not a local reset or cancel. Soft enable/stop controls only
    // fresh traffic; genuine old proofs remain eligible in a soft stop.
    wire bad_protocol = bad_tail || bad_stage || bad_retire || (queue_clear !== 1'b0);
    wire bad_transport = (independent_fault !== 1'b0) || nonreusable;
    wire protocol_active = protocol_q || bad_protocol;
    wire hard_park = protocol_active || transport_park_q || bad_transport;

    assign stage_ready = live && run_new && !hard_park && stage_shape && !live_slot_q[stage_index];
    wire stage_fire = (stage_valid === 1'b1) && stage_ready;
    wire post_tail = live && !hard_park && tail_ok && (committed_tail != qualified_q);

    wire next_ready = !next_dispatch[64] && live_slot_q[front_index]
        && (front.ticket == next_dispatch[63:0]) && (front.ticket <= qualified_q);
    wire book_offer = live && run_new && !hard_park && !offered_q && !owed_q && next_ready;

    // Once registered, an offer remains the same old packet irrespective
    // of stop, clear, tail mutation, or another independent hard fault.
    assign dispatch_valid = live && offered_q;
    assign dispatch_ticket = dispatch_valid ? front.ticket : '0;
    assign dispatch_epoch = dispatch_valid ? front.epoch : '0;
    assign dispatch_cmd = dispatch_valid ? front.command : '0;
    wire dispatch_fire = dispatch_valid && (dispatch_ready === 1'b1);

    assign retire_ready = live && !hard_park && retire_match && (retire_reusable === 1'b1);
    wire retire_fire = (retire_valid === 1'b1) && retire_ready;

    assign staged_tail = live ? staged_q : '0;
    assign qualified_tail = live ? qualified_q : '0;
    assign retired_tail = live ? retired_q : '0;
    assign slot_live = live ? live_slot_q : '0;
    assign dispatch_owed = live && owed_q;
    assign busy = live && (|live_slot_q);
    assign parked = live && hard_park;
    assign protocol_fault = live && protocol_active;

    always_ff @(posedge clk) begin
        if (reset) begin
            {staged_q, aged_staged_q, qualified_q, retired_q} <= '0;
            {offered_q, owed_q, protocol_q, transport_park_q} <= '0;
        end else if (live) begin
            aged_staged_q <= staged_q;
            if (bad_protocol)
                protocol_q <= 1'b1;
            if (bad_transport)
                transport_park_q <= 1'b1;

            if (stage_fire)
                staged_q <= stage_ticket;
            if (post_tail)
                qualified_q <= committed_tail;
            if (book_offer)
                offered_q <= 1'b1;
            if (dispatch_fire) begin
                offered_q <= 1'b0;
                owed_q <= 1'b1;
            end
            if (retire_fire) begin
                owed_q <= 1'b0;
                retired_q <= front.ticket;
            end
        end
    end

    for (genvar slot = 0; slot < 2; ++slot) begin : g_slot
        localparam logic INDEX = 1'(slot);
        wire push = stage_fire && (stage_index == INDEX);
        wire release_slot = retire_fire && (front_index == INDEX);
        always_ff @(posedge clk) begin
            if (reset) begin
                live_slot_q[slot] <= 1'b0;
                slot_q[slot] <= '0;
            end else if (live) begin
                if (push) begin
                    live_slot_q[slot] <= 1'b1;
                    slot_q[slot] <= '{stage_ticket, stage_epoch, stage_cmd};
                end else if (release_slot) begin
                    live_slot_q[slot] <= 1'b0;
                    slot_q[slot] <= '0;
                end
            end
        end

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset !== 1'b0)
            live_slot_q[slot] && !release_slot |=> live_slot_q[slot] && $stable(slot_q[slot]));
        assert property (@(posedge clk) disable iff (reset !== 1'b0)
            push |-> !live_slot_q[slot] && !release_slot);
`endif
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        retired_q <= qualified_q && qualified_q <= aged_staged_q && aged_staged_q <= staged_q
        && (staged_q - retired_q <= 64'd128));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        post_tail |-> committed_tail > qualified_q && committed_tail <= aged_staged_q);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        (committed_tail > aged_staged_q) |-> !post_tail && !book_offer);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        post_tail |=> qualified_q == $past(committed_tail));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        book_offer |=> dispatch_valid && (dispatch_ticket == $past(front.ticket)));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        dispatch_valid |-> !dispatch_owed && next_ready);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        dispatch_valid && !dispatch_fire |=> dispatch_valid && $stable({dispatch_ticket, dispatch_epoch, dispatch_cmd}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        dispatch_fire |=> dispatch_owed && !dispatch_valid);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        dispatch_owed && !retire_fire |=> dispatch_owed && $stable(retired_tail));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        retire_fire |-> dispatch_owed && retire_match && !dispatch_fire && !hard_park);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        retire_fire |=> !dispatch_owed && !dispatch_valid && (retired_tail == $past(retire_ticket)));
`endif
endmodule
