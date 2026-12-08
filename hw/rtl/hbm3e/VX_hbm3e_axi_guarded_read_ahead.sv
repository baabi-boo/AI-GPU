// SPDX-License-Identifier: Apache-2.0
//
// Opt-in AXI read side for a dedicated native HBM-guard client.
// One validated aligned/full-width INCR burst can reserve two beats.
// Native replies can reorder; only host R transfers release the slots.
// There is no additional AXI mode, write side or guard bypass here.
module VX_hbm3e_axi_guarded_read_ahead #(
    parameter integer AXI_ADDR_BITS = 48,
    parameter integer AXI_ID_BITS = 8,
    parameter integer GUARD_ADDR_BITS = 25,
    parameter integer GUARD_TAG_BITS = 8,
    parameter integer DATA_BITS = 512,
    localparam integer BEAT_BYTES = DATA_BITS / 8,
    localparam integer BEAT_SHIFT = $clog2(BEAT_BYTES)
) (
    input wire clk,
    input wire reset,

    input wire s_arvalid,
    output wire s_arready,
    input wire [AXI_ADDR_BITS-1:0] s_araddr,
    input wire [AXI_ID_BITS-1:0] s_arid,
    input wire [7:0] s_arlen,
    input wire [2:0] s_arsize,
    input wire [1:0] s_arburst,
    input wire s_arlock,

    output wire s_rvalid,
    input wire s_rready,
    output wire [AXI_ID_BITS-1:0] s_rid,
    output wire [DATA_BITS-1:0] s_rdata,
    output wire s_rlast,
    output wire [1:0] s_rresp,

    output wire guard_req_valid,
    input wire guard_req_ready,
    output wire [1:0] guard_req_op,
    output wire [GUARD_ADDR_BITS-1:0] guard_req_beat,
    output wire [GUARD_TAG_BITS-1:0] guard_req_tag,
    output wire [DATA_BITS-1:0] guard_req_data,
    output wire [BEAT_BYTES-1:0] guard_req_strobe,
    input wire guard_rsp_valid,
    output wire guard_rsp_ready,
    input wire [1:0] guard_rsp_op,
    input wire [GUARD_TAG_BITS-1:0] guard_rsp_tag,
    input wire [DATA_BITS-1:0] guard_rsp_data,
    input wire guard_rsp_corrected,
    input wire guard_rsp_error,

    output logic axi_protocol_fault,
    output wire read_drained,
    output wire read_corrected_pulse
);
    localparam logic [1:0] OKAY = 2'b00, SLVERR = 2'b10, DECERR = 2'b11;
    localparam logic [1:0] GUARD_READ = 2'd0;
    localparam integer APERTURE_BITS = GUARD_ADDR_BITS + BEAT_SHIFT;
    // Maximum span is 256 * BEAT_BYTES. Keep a carry over the larger
    // operand (byte address or span), even for a very narrow aperture.
    localparam integer SPAN_BITS = BEAT_SHIFT + 8;
    localparam integer BOUND_BITS = (AXI_ADDR_BITS > SPAN_BITS ? AXI_ADDR_BITS : SPAN_BITS) + 1;
    localparam logic GEOMETRY_OK = DATA_BITS >= 64 && DATA_BITS % 8 == 0
        && (BEAT_BYTES & (BEAT_BYTES - 1)) == 0
        && BEAT_SHIFT <= 7 && AXI_ADDR_BITS >= 12 && APERTURE_BITS <= AXI_ADDR_BITS
        && GUARD_ADDR_BITS >= 1 && GUARD_TAG_BITS >= 1 && AXI_ID_BITS >= 1;

    if (!GEOMETRY_OK) begin : g_bad_geometry
        initial $fatal(1, "AXI guarded read-ahead: unsupported full-beat bridge geometry");
    end

    // The frozen VX_hbm3e_axi validator is the policy reference,
    // including when a malformed shape wins over an outside address.
    function automatic [1:0] validate_burst(
        input logic [AXI_ADDR_BITS-1:0] byte_addr,
        input logic [7:0] length,
        input logic [2:0] size,
        input logic [1:0] burst,
        input logic locked
    );
        // Widen for 256 beats and for addresses at the upper aperture boundary.
        logic [BOUND_BITS-1:0] last_byte, byte_count;
        byte_count = BOUND_BITS'({1'b0, length} + 9'd1) << BEAT_SHIFT;
        last_byte = BOUND_BITS'(byte_addr) + byte_count - 1'b1;
        if (locked || burst != 2'b01 || size != 3'(BEAT_SHIFT)
            || (byte_addr & AXI_ADDR_BITS'(BEAT_BYTES - 1)) != 0)
            validate_burst = SLVERR;
        else if ((BOUND_BITS'(byte_addr) >> APERTURE_BITS) != 0)
            validate_burst = DECERR;
        else if (byte_count > BOUND_BITS'(4096))
            validate_burst = SLVERR;
        else if ((last_byte >> APERTURE_BITS) != 0)
            validate_burst = DECERR;
        else if ((last_byte >> 12) != (BOUND_BITS'(byte_addr) >> 12))
            validate_burst = SLVERR;
        else
            validate_burst = OKAY;
    endfunction

    typedef enum logic [1:0] {EMPTY, OFFER, OWED, COMPLETE} slot_state_t;
    slot_state_t state_q [2];
    logic [GUARD_ADDR_BITS-1:0] beat_q [2];
    logic [GUARD_TAG_BITS-1:0] token_q [2];
    logic [DATA_BITS-1:0] result_q [2];
    logic [1:0] status_q [2];

    logic active_q, head_q, tail_q;
    logic [AXI_ID_BITS-1:0] rid_q;
    logic [1:0] reject_q;
    logic [8:0] to_queue_q, to_retire_q;
    logic [GUARD_ADDR_BITS-1:0] next_beat_q;
    logic [GUARD_TAG_BITS-1:0] next_token_q;

    wire [1:0] packed_offer = {state_q[1] == OFFER, state_q[0] == OFFER};
    wire offer_live = |packed_offer;
    wire offer_slot = packed_offer[1];
    assign guard_req_valid = !reset && offer_live;
    assign guard_req_op = GUARD_READ;
    assign guard_req_beat = guard_req_valid ? beat_q[offer_slot] : '0;
    assign guard_req_tag = guard_req_valid ? token_q[offer_slot] : '0;
    assign guard_req_data = '0;
    assign guard_req_strobe = '0;
    wire guard_take = guard_req_valid && guard_req_ready;

    assign guard_rsp_ready = !reset;
    wire guard_return = guard_rsp_valid && guard_rsp_ready;
    wire [1:0] matching_slot;
    // The direct native predecessor supports a same-edge exact reply.
    // A merely held offer without this edge is not yet a lower debt.
    for (genvar s = 0; s < 2; ++s) begin : g_match
        assign matching_slot[s] = guard_return && guard_rsp_op == GUARD_READ
            && guard_rsp_tag == token_q[s]
            && (state_q[s] == OWED || (guard_take && offer_slot == 1'(s)));
    end
    wire paid_response = ^matching_slot;
    wire foreign_response = guard_return && !paid_response;
    wire malformed_response = paid_response && guard_rsp_error
                             && (guard_rsp_corrected || guard_rsp_data != 0);
    wire protocol_now = foreign_response || malformed_response;
    wire clean_response = paid_response && !guard_rsp_error && !axi_protocol_fault && !protocol_now;
    assign read_corrected_pulse = clean_response && guard_rsp_corrected;

    // A completed lower operation cannot free an upper credit. An
    // OFFER, OWED, or COMPLETE entry occupies its ring slot until the
    // real ordered R handshake. Reserve only a truly empty tail.
    wire queue_next = !reset && active_q && to_queue_q != 0 && !offer_live && state_q[tail_q] == EMPTY;
    wire queue_native = queue_next && reject_q == OKAY && !axi_protocol_fault && !protocol_now;
    wire [1:0] local_error = reject_q == OKAY ? SLVERR : reject_q;
    assign s_rvalid = !reset && active_q && state_q[head_q] == COMPLETE;
    assign s_rid = s_rvalid ? rid_q : '0;
    assign s_rdata = s_rvalid ? result_q[head_q] : '0;
    assign s_rlast = s_rvalid && to_retire_q == 9'd1;
    assign s_rresp = s_rvalid ? status_q[head_q] : '0;
    wire r_take = s_rvalid && s_rready;

    assign read_drained = !reset && GEOMETRY_OK && !axi_protocol_fault && !guard_rsp_valid
                        && !active_q && state_q[0] == EMPTY && state_q[1] == EMPTY;
    assign s_arready = read_drained;
    wire ar_take = s_arvalid && s_arready;
    wire [1:0] ar_status = validate_burst(s_araddr, s_arlen, s_arsize, s_arburst, s_arlock);

    always_ff @(posedge clk) begin
        if (reset) begin
            active_q <= 1'b0;
            head_q <= 1'b0;
            tail_q <= 1'b0;
            rid_q <= '0;
            reject_q <= OKAY;
            to_queue_q <= '0;
            to_retire_q <= '0;
            next_beat_q <= '0;
            next_token_q <= '0;
            axi_protocol_fault <= 1'b0;
        end else begin
            if (protocol_now)
                axi_protocol_fault <= 1'b1;
            if (guard_take)
                next_token_q <= next_token_q + GUARD_TAG_BITS'(1);
            if (ar_take) begin
                active_q <= 1'b1;
                head_q <= 1'b0;
                tail_q <= 1'b0;
                rid_q <= s_arid;
                reject_q <= ar_status;
                to_queue_q <= {1'b0, s_arlen} + 9'd1;
                to_retire_q <= {1'b0, s_arlen} + 9'd1;
                next_beat_q <= ar_status == OKAY ? GUARD_ADDR_BITS'(s_araddr >> BEAT_SHIFT) : '0;
            end else begin
                if (queue_next) begin
                    tail_q <= !tail_q;
                    to_queue_q <= to_queue_q - 9'd1;
                    if (queue_native)
                        next_beat_q <= next_beat_q + GUARD_ADDR_BITS'(1);
                end
                if (r_take) begin
                    head_q <= !head_q;
                    to_retire_q <= to_retire_q - 9'd1;
                    if (s_rlast)
                        active_q <= 1'b0;
                end
            end
        end
    end

    for (genvar s = 0; s < 2; ++s) begin : g_slot
        wire enqueue_here = queue_next && tail_q == 1'(s);
        wire issue_here = guard_take && offer_slot == 1'(s);
        wire retire_here = r_take && head_q == 1'(s);
        always_ff @(posedge clk) begin
            if (reset) begin
                state_q[s] <= EMPTY;
                beat_q[s] <= '0;
                token_q[s] <= '0;
                result_q[s] <= '0;
                status_q[s] <= OKAY;
            end else if (enqueue_here) begin
                state_q[s] <= queue_native ? OFFER : COMPLETE;
                beat_q[s] <= queue_native ? next_beat_q : '0;
                token_q[s] <= queue_native ? next_token_q : '0;
                result_q[s] <= '0;
                status_q[s] <= queue_native ? OKAY : local_error;
            end else if (paid_response && matching_slot[s]) begin
                // A matched but corrupted terminal settles only its own
                // owed beat and can never publish successful read data.
                state_q[s] <= COMPLETE;
                result_q[s] <= clean_response ? guard_rsp_data : '0;
                status_q[s] <= clean_response ? OKAY : SLVERR;
            end else if (issue_here) begin
                state_q[s] <= OWED;
            end else if (retire_here) begin
                state_q[s] <= EMPTY;
            end
        end
    end

    // A protocol fault quarantines new AR and new native offers. An
    // already accepted burst can finish after existing debts drain; its
    // remaining unissued beats receive only local errors. A missing true
    // return needs coordinated reset, not successful speculative credit.
    // Finite client tags do not identify identical replays after reuse.
`ifndef SYNTHESIS
    wire [1:0] occupied = 2'(state_q[0] != EMPTY) + 2'(state_q[1] != EMPTY);
    assert property (@(posedge clk) disable iff (reset)
        active_q |-> 10'(to_retire_q) == 10'(to_queue_q) + 10'(occupied));
    assert property (@(posedge clk) disable iff (reset)
        !active_q |-> occupied == 0 && to_retire_q == 0 && to_queue_q == 0);
    assert property (@(posedge clk) disable iff (reset) $onehot0(packed_offer));
    assert property (@(posedge clk) disable iff (reset)
        (state_q[0] == OFFER || state_q[0] == OWED)
        && (state_q[1] == OFFER || state_q[1] == OWED) |-> token_q[0] != token_q[1]);
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        s_rvalid && !s_rready |=> s_rvalid && $stable({s_rid, s_rlast, s_rresp, s_rdata}));
    assert property (@(posedge clk) disable iff (reset)
        (axi_protocol_fault || protocol_now) |-> !queue_native && !s_arready);
`endif
endmodule
