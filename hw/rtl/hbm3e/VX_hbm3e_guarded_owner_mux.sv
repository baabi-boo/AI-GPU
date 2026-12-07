// SPDX-License-Identifier: Apache-2.0
//
// Explicitly time-share one guarded HBM requester port between two owners.
// A switch stops intake, not an already accepted transaction. The old
// escrow, real guard debt, and held original-owner result must all drain.
// The selector moves only when the held switch receipt transfers.
// This is one port's boundary, not a flush of either requester's upstream
// queues. It does not mount media, create maintenance, or change the guard.
// Reset must flush the attached guard and media; no stand-alone cancel.
module VX_hbm3e_guarded_owner_mux #(
    parameter integer ADDR_BITS = 25,
    parameter integer CLIENT_TAG_BITS = 8,
    parameter integer SWITCH_TAG_BITS = 8,
    parameter integer DATA_BITS = 512,
    localparam integer BEAT_BYTES = DATA_BITS / 8
) (
    input  wire                       clk,
    input  wire                       reset,

    input  wire                       switch_valid,
    output wire                       switch_ready,
    input  wire                       switch_target_owner,
    input  wire [SWITCH_TAG_BITS-1:0]  switch_tag,
    output wire                       switch_rsp_valid,
    input  wire                       switch_rsp_ready,
    output wire                       switch_rsp_from_owner,
    output wire                       switch_rsp_to_owner,
    output wire [SWITCH_TAG_BITS-1:0]  switch_rsp_tag,
    output wire                       active_owner,

    input  wire [1:0]                 req_valid,
    output wire [1:0]                 req_ready,
    input  wire [1:0]                 req_op [2],
    input  wire [ADDR_BITS-1:0]        req_beat [2],
    input  wire [CLIENT_TAG_BITS-1:0]  req_tag [2],
    input  wire [DATA_BITS-1:0]        req_data [2],
    input  wire [BEAT_BYTES-1:0]       req_strobe [2],
    output wire [1:0]                 rsp_valid,
    input  wire [1:0]                 rsp_ready,
    output wire [1:0]                 rsp_op [2],
    output wire [CLIENT_TAG_BITS-1:0]  rsp_tag [2],
    output wire [DATA_BITS-1:0]        rsp_data [2],
    output wire [1:0]                 rsp_corrected,
    output wire [1:0]                 rsp_error,

    output wire                       guard_req_valid,
    input  wire                       guard_req_ready,
    output wire [1:0]                 guard_req_op,
    output wire [ADDR_BITS-1:0]        guard_req_beat,
    output wire [CLIENT_TAG_BITS-1:0]  guard_req_tag,
    output wire [DATA_BITS-1:0]        guard_req_data,
    output wire [BEAT_BYTES-1:0]       guard_req_strobe,
    input  wire                       guard_rsp_valid,
    output wire                       guard_rsp_ready,
    input  wire [1:0]                 guard_rsp_op,
    input  wire [CLIENT_TAG_BITS-1:0]  guard_rsp_tag,
    input  wire [DATA_BITS-1:0]        guard_rsp_data,
    input  wire                       guard_rsp_corrected,
    input  wire                       guard_rsp_error,
    output logic                      protocol_fault
);
    localparam [1:0] READ = 2'd0, WRITE = 2'd1;

    if (ADDR_BITS < 1 || ADDR_BITS > 25 || CLIENT_TAG_BITS < 1 || SWITCH_TAG_BITS < 1 || DATA_BITS != 512) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_guarded_owner_mux: unsupported guard or switch geometry");
    end

    typedef enum logic [1:0] {H_OPEN, H_DRAIN, H_RECEIPT} handoff_state_t;
    typedef enum logic [1:0] {Q_IDLE, Q_OFFER, Q_WAIT, Q_RESPONSE} request_state_t;
    handoff_state_t handoff_state_q;
    request_state_t request_state_q;
    reg active_owner_q, switch_from_q, switch_to_q;
    reg [SWITCH_TAG_BITS-1:0] switch_tag_q;

    // One complete request escrow. It captures the original requester
    // and survives closing intake, independent of downstream READY.
    reg request_owner_q;
    reg [1:0] request_op_q;
    reg [ADDR_BITS-1:0] request_beat_q;
    reg [CLIENT_TAG_BITS-1:0] request_tag_q;
    reg [DATA_BITS-1:0] request_data_q;
    reg [BEAT_BYTES-1:0] request_strobe_q;
    reg response_suspect_q;
    reg [DATA_BITS-1:0] result_data_q;
    reg result_corrected_q, result_error_q;

    assign active_owner = active_owner_q;
    assign switch_ready = !reset && handoff_state_q == H_OPEN;
    wire switch_fire = switch_valid && switch_ready;
    assign switch_rsp_valid = !reset && handoff_state_q == H_RECEIPT;
    assign switch_rsp_from_owner = switch_rsp_valid && switch_from_q;
    assign switch_rsp_to_owner = switch_rsp_valid && switch_to_q;
    assign switch_rsp_tag = switch_rsp_valid ? switch_tag_q : '0;
    wire switch_rsp_fire = switch_rsp_valid && switch_rsp_ready;

    // Closing wins a same-edge intake; an upstream offer not yet accepted
    // is not in the scope of this drain. A same-owner switch is a fence.
    wire intake_open = !reset && handoff_state_q == H_OPEN && request_state_q == Q_IDLE && !switch_fire;
    wire request_fire = |(req_valid & req_ready);
    wire owner_rsp_fire = |(rsp_valid & rsp_ready);
    for (genvar c = 0; c < 2; ++c) begin : g_owner
        assign req_ready[c] = intake_open && active_owner_q == 1'(c);
        assign rsp_valid[c] = !reset && request_state_q == Q_RESPONSE && request_owner_q == 1'(c);
        assign rsp_op[c] = rsp_valid[c] ? request_op_q : '0;
        assign rsp_tag[c] = rsp_valid[c] ? request_tag_q : '0;
        assign rsp_data[c] = rsp_valid[c] ? result_data_q : '0;
        assign rsp_corrected[c] = rsp_valid[c] && result_corrected_q;
        assign rsp_error[c] = rsp_valid[c] && result_error_q;
    end

    assign guard_req_valid = !reset && request_state_q == Q_OFFER;
    assign guard_req_op = guard_req_valid ? request_op_q : '0;
    assign guard_req_beat = guard_req_valid ? request_beat_q : '0;
    assign guard_req_tag = guard_req_valid ? request_tag_q : '0;
    assign guard_req_data = guard_req_valid ? request_data_q : '0;
    assign guard_req_strobe = guard_req_valid ? request_strobe_q : '0;
    wire guard_req_fire = guard_req_valid && guard_req_ready;

    // A real guard result is registered after accepted admission. Reject
    // an unsolicited (including coincident-offer) echo, never using it to
    // pay a new request. Keep the actual debt until the matching result;
    // no timeout or replay guarantee for indistinguishable reused tags.
    assign guard_rsp_ready = !reset;
    wire guard_rsp_fire = guard_rsp_valid && guard_rsp_ready;
    wire guard_terminal = guard_rsp_fire && request_state_q == Q_WAIT
                       && guard_rsp_op == request_op_q && guard_rsp_tag == request_tag_q;
    wire guard_foreign = guard_rsp_fire && !guard_terminal;
    // A successful masked WRITE may report correction from the old read.
    // The real guard returns no data for WRITE or any failed read, and no
    // correction on error. Bad payload on the exact filled debt is error.
    wire malformed_terminal = guard_terminal
                           && (((request_op_q == WRITE || guard_rsp_error) && (|guard_rsp_data))
                               || (guard_rsp_error && guard_rsp_corrected));
    wire result_failed = guard_rsp_error || response_suspect_q || malformed_terminal;

    always_ff @(posedge clk) begin
        if (reset) begin
            handoff_state_q <= H_OPEN;
            active_owner_q <= 0;
            switch_from_q <= 0;
            switch_to_q <= 0;
            switch_tag_q <= '0;
        end else begin
            case (handoff_state_q)
                H_OPEN: if (switch_fire) begin
                    switch_from_q <= active_owner_q;
                    switch_to_q <= switch_target_owner;
                    switch_tag_q <= switch_tag;
                    handoff_state_q <= H_DRAIN;
                end
                H_DRAIN: if (request_state_q == Q_IDLE)
                    handoff_state_q <= H_RECEIPT;
                H_RECEIPT: if (switch_rsp_fire) begin
                    active_owner_q <= switch_to_q;
                    handoff_state_q <= H_OPEN;
                end
                default: handoff_state_q <= H_DRAIN;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            request_state_q <= Q_IDLE;
            request_owner_q <= 0;
            request_op_q <= '0;
            request_beat_q <= '0;
            request_tag_q <= '0;
            request_data_q <= '0;
            request_strobe_q <= '0;
            response_suspect_q <= 0;
            result_data_q <= '0;
            result_corrected_q <= 0;
            result_error_q <= 0;
            protocol_fault <= 0;
        end else begin
            if (guard_foreign || malformed_terminal)
                protocol_fault <= 1;

            case (request_state_q)
                Q_IDLE: if (request_fire) begin
                    request_owner_q <= active_owner_q;
                    request_op_q <= req_op[active_owner_q];
                    request_beat_q <= req_beat[active_owner_q];
                    request_tag_q <= req_tag[active_owner_q];
                    request_data_q <= req_data[active_owner_q];
                    request_strobe_q <= req_strobe[active_owner_q];
                    response_suspect_q <= guard_foreign;
                    result_data_q <= '0;
                    result_corrected_q <= 0;
                    if (req_op[active_owner_q] == READ || req_op[active_owner_q] == WRITE) begin
                        result_error_q <= 0;
                        request_state_q <= Q_OFFER;
                    end else begin
                        // No maintenance operation is generated here.
                        // An unsupported request still has an owned result.
                        result_error_q <= 1;
                        request_state_q <= Q_RESPONSE;
                    end
                end
                Q_OFFER: begin
                    if (guard_foreign)
                        response_suspect_q <= 1;
                    if (guard_req_fire)
                        request_state_q <= Q_WAIT;
                end
                Q_WAIT: begin
                    if (guard_foreign)
                        response_suspect_q <= 1;
                    if (guard_terminal) begin
                        result_data_q <= result_failed ? '0 : guard_rsp_data;
                        result_corrected_q <= !result_failed && guard_rsp_corrected;
                        result_error_q <= result_failed;
                        request_state_q <= Q_RESPONSE;
                    end
                end
                // Guard retirement is not requester consumption. Keep the
                // actual result assigned to its saved owner even on error.
                Q_RESPONSE: if (owner_rsp_fire)
                    request_state_q <= Q_IDLE;
                default: request_state_q <= Q_IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    for (genvar c = 0; c < 2; ++c) begin : g_hold
        assert property (@(posedge clk) disable iff (reset)
            rsp_valid[c] && !rsp_ready[c] |=> rsp_valid[c]
            && $stable({rsp_op[c], rsp_tag[c], rsp_data[c], rsp_corrected[c], rsp_error[c]}));
    end
    assert property (@(posedge clk) disable iff (reset)
        switch_fire |-> !request_fire);
    assert property (@(posedge clk) disable iff (reset)
        switch_rsp_valid |-> request_state_q == Q_IDLE && req_ready == '0
        && rsp_valid == '0 && !guard_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        switch_rsp_valid && !switch_rsp_ready |=> switch_rsp_valid
        && $stable({switch_rsp_from_owner, switch_rsp_to_owner, switch_rsp_tag, active_owner}));
    assert property (@(posedge clk) disable iff (reset)
        $changed(active_owner_q) |-> $past(switch_rsp_fire));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        request_state_q == Q_WAIT && !guard_terminal |=> request_state_q == Q_WAIT
        && $stable({request_owner_q, request_op_q, request_tag_q}));
`endif
endmodule
