// SPDX-License-Identifier: Apache-2.0
//
// Route exactly one full physical beat to the guard selected by its low
// channel bits. Each logical client can retain two live request identities
// but only one offered request. An identity stays booked through the
// actual host response handshake, not just native or guard completion.
//
// The selected response borrows an authentic guard's held result. Its
// lane is pinned until delivery; the original lower port must honor its
// valid/ready hold contract. No other port may access these physical beats.
// Coordinate reset across router, guards and PHY and flush old returns;
// identical replays across tag reuse cannot be discovered here.
module VX_hbm3e_channel_guard_router #(
    parameter integer CLIENTS = 4,
    parameter integer CHANNELS = 4,
    parameter integer LOCAL_ADDR_BITS = 24,
    parameter integer DATA_BITS = 512,
    parameter integer CLIENT_TAG_BITS = 8,
    localparam integer CHANNEL_BITS = (CHANNELS > 1 ? $clog2(CHANNELS) : 1),
    localparam integer ADDR_BITS = LOCAL_ADDR_BITS + CHANNEL_BITS,
    localparam integer BEAT_BYTES = DATA_BITS / 8
) (
    input  wire                     clk,
    input  wire                     reset,
    input  wire [CLIENTS-1:0]       req_valid,
    output wire [CLIENTS-1:0]       req_ready,
    input  wire [1:0]               req_op [CLIENTS],
    input  wire [ADDR_BITS-1:0]     req_beat [CLIENTS],
    input  wire [CLIENT_TAG_BITS-1:0] req_tag [CLIENTS],
    input  wire [DATA_BITS-1:0]     req_data [CLIENTS],
    input  wire [BEAT_BYTES-1:0]    req_strobe [CLIENTS],
    output wire [CLIENTS-1:0]       rsp_valid,
    input  wire [CLIENTS-1:0]       rsp_ready,
    output wire [1:0]               rsp_op [CLIENTS],
    output wire [CLIENT_TAG_BITS-1:0] rsp_tag [CLIENTS],
    output wire [DATA_BITS-1:0]     rsp_data [CLIENTS],
    output wire [CLIENTS-1:0]       rsp_corrected,
    output wire [CLIENTS-1:0]       rsp_error,

    output wire [CLIENTS-1:0]       lane_req_valid [CHANNELS],
    input  wire [CLIENTS-1:0]       lane_req_ready [CHANNELS],
    output wire [1:0]               lane_req_op [CHANNELS][CLIENTS],
    output wire [LOCAL_ADDR_BITS-1:0] lane_req_beat [CHANNELS][CLIENTS],
    output wire [CLIENT_TAG_BITS-1:0] lane_req_tag [CHANNELS][CLIENTS],
    output wire [DATA_BITS-1:0]     lane_req_data [CHANNELS][CLIENTS],
    output wire [BEAT_BYTES-1:0]    lane_req_strobe [CHANNELS][CLIENTS],
    input  wire [CLIENTS-1:0]       lane_rsp_valid [CHANNELS],
    output wire [CLIENTS-1:0]       lane_rsp_ready [CHANNELS],
    input  wire [1:0]               lane_rsp_op [CHANNELS][CLIENTS],
    input  wire [CLIENT_TAG_BITS-1:0] lane_rsp_tag [CHANNELS][CLIENTS],
    input  wire [DATA_BITS-1:0]     lane_rsp_data [CHANNELS][CLIENTS],
    input  wire [CLIENTS-1:0]       lane_rsp_corrected [CHANNELS],
    input  wire [CLIENTS-1:0]       lane_rsp_error [CHANNELS],
    output logic [CLIENTS-1:0]      router_protocol_fault
);
    localparam bit GEOMETRY_OK = (CHANNELS == 2 || CHANNELS == 4)
        && CLIENTS >= 1 && LOCAL_ADDR_BITS >= 1 && DATA_BITS == 512 && CLIENT_TAG_BITS >= 1;
    localparam [1:0] READ = 2'd0, INVALID = 2'd3;

    if (!GEOMETRY_OK) begin : g_bad_geometry
        initial $fatal(1, "VX_hbm3e_channel_guard_router: unsupported guard geometry");
    end

    for (genvar c = 0; c < CLIENTS; c = c + 1) begin : g_client
        logic [1:0] booked_q, paid_q;
        logic [1:0][CHANNEL_BITS-1:0] lane_q;
        logic [1:0][1:0] op_q;
        logic [1:0][CLIENT_TAG_BITS-1:0] tag_q;

        logic offer_valid_q, offer_slot_q;
        logic [LOCAL_ADDR_BITS-1:0] offer_beat_q;
        logic [DATA_BITS-1:0] offer_data_q;
        logic [BEAT_BYTES-1:0] offer_strobe_q;

        logic selected_valid_q, selected_slot_q;
        logic [CHANNEL_BITS-1:0] selected_lane_q, rr_q;
        wire [CHANNEL_BITS-1:0] offer_lane = lane_q[offer_slot_q];
        wire free_slot = booked_q[0];
        wire duplicate_tag = (booked_q[0] && tag_q[0] == req_tag[c])
                           || (booked_q[1] && tag_q[1] == req_tag[c]);
        wire [CHANNELS-1:0] lane_request_fire, eligible, answer_slot, foreign_echo;
`ifdef ASSERTIONS
        wire [CHANNELS-1:0] lane_response_fire;
`endif
        wire selected_match = eligible[selected_lane_q] && answer_slot[selected_lane_q] == selected_slot_q;
        wire broken_selection = selected_valid_q && !selected_match;
        wire fault_now = (|foreign_echo) || broken_selection;

        // A foreign reply can diagnose this client only. It does not end
        // any debt, bypass its tag booking, or revoke any older offer.
        assign req_ready[c] = !reset && GEOMETRY_OK && !offer_valid_q && !(&booked_q)
                           && !duplicate_tag && !router_protocol_fault[c] && !fault_now;
        wire host_request_fire = req_valid[c] && req_ready[c];
        wire offer_fire = |lane_request_fire;

        // The owned lower result is held by the actual lane guard, so no
        // new payload buffer or combinational READY-to-VALID path is needed.
        assign rsp_valid[c] = !reset && GEOMETRY_OK && selected_valid_q && selected_match;
        assign rsp_op[c] = rsp_valid[c] ? lane_rsp_op[selected_lane_q][c] : '0;
        assign rsp_tag[c] = rsp_valid[c] ? lane_rsp_tag[selected_lane_q][c] : '0;
        assign rsp_data[c] = rsp_valid[c] ? lane_rsp_data[selected_lane_q][c] : '0;
        assign rsp_corrected[c] = rsp_valid[c] && lane_rsp_corrected[selected_lane_q][c];
        assign rsp_error[c] = rsp_valid[c] && lane_rsp_error[selected_lane_q][c];
        wire host_response_fire = rsp_valid[c] && rsp_ready[c];

        for (genvar l = 0; l < CHANNELS; l = l + 1) begin : g_lane
            localparam [CHANNEL_BITS-1:0] THIS_LANE = CHANNEL_BITS'(l);
            wire this_offer = !reset && GEOMETRY_OK && offer_valid_q && offer_lane == THIS_LANE;
            assign lane_req_valid[l][c] = this_offer;
            assign lane_req_op[l][c] = this_offer ? op_q[offer_slot_q] : '0;
            assign lane_req_beat[l][c] = this_offer ? offer_beat_q : '0;
            assign lane_req_tag[l][c] = this_offer ? tag_q[offer_slot_q] : '0;
            assign lane_req_data[l][c] = this_offer ? offer_data_q : '0;
            assign lane_req_strobe[l][c] = this_offer ? offer_strobe_q : '0;
            assign lane_request_fire[l] = this_offer && lane_req_ready[l][c];

            wire match0 = booked_q[0] && paid_q[0] && lane_q[0] == THIS_LANE
                       && op_q[0] == lane_rsp_op[l][c] && tag_q[0] == lane_rsp_tag[l][c];
            wire match1 = booked_q[1] && paid_q[1] && lane_q[1] == THIS_LANE
                       && op_q[1] == lane_rsp_op[l][c] && tag_q[1] == lane_rsp_tag[l][c];
            // Clean masked WRITE or scrub can retain correction telemetry.
            // Data is only valid on a successful READ, never on an error.
            wire data_zero = lane_rsp_data[l][c] == '0;
            wire result_shape = lane_rsp_error[l][c] ? (data_zero && !lane_rsp_corrected[l][c])
                              : (lane_rsp_op[l][c] != INVALID
                                && (lane_rsp_op[l][c] == READ || data_zero));
            assign eligible[l] = lane_rsp_valid[l][c] && result_shape && (match0 ^ match1);
            assign answer_slot[l] = match1;
            assign foreign_echo[l] = lane_rsp_valid[l][c] && !eligible[l];

            wire this_selection = selected_valid_q && selected_lane_q == THIS_LANE;
            // Unselected foreign echoes are drained diagnostically; a
            // wrong echo on a selected lane cannot settle the held owner.
            assign lane_rsp_ready[l][c] = !reset && GEOMETRY_OK
                                       && (this_selection ? host_response_fire : foreign_echo[l]);

`ifdef ASSERTIONS
            assign lane_response_fire[l] = this_selection && lane_rsp_valid[l][c] && lane_rsp_ready[l][c];
            localparam integer LANE_OFFER_PROOF_BITS = 2 + LOCAL_ADDR_BITS
                + CLIENT_TAG_BITS + DATA_BITS + BEAT_BYTES;
            wire [LANE_OFFER_PROOF_BITS-1:0] lane_offer_proof = {
                lane_req_op[l][c], lane_req_beat[l][c], lane_req_tag[l][c],
                lane_req_data[l][c], lane_req_strobe[l][c]};
            logic previous_lane_hold;
            logic [LANE_OFFER_PROOF_BITS-1:0] previous_lane_offer;
            always_ff @(posedge clk) begin
                if (reset) begin
                    previous_lane_hold <= 1'b0;
                    previous_lane_offer <= '0;
                end else begin
                    if (previous_lane_hold)
                        assert (lane_req_valid[l][c] && lane_offer_proof == previous_lane_offer);
                    previous_lane_hold <= lane_req_valid[l][c] && !lane_req_ready[l][c];
                    previous_lane_offer <= lane_offer_proof;
                end
            end
            assert property (@(posedge clk) disable iff (reset)
                lane_response_fire[l] |-> eligible[l] && answer_slot[l] == selected_slot_q);
`endif
        end

        // After a public acceptance, skip only its current result; that
        // child may have more results after the edge. A lane which remains
        // eligible receives service within a turn of the public RR, given
        // the host eventually takes the selected results.
        wire [CHANNEL_BITS-1:0] scan_start = selected_valid_q ? selected_lane_q + 1'b1 : rr_q;
        logic next_valid, next_slot;
        logic [CHANNEL_BITS-1:0] next_lane;
        always_comb begin
            next_valid = 1'b0;
            next_slot = 1'b0;
            next_lane = '0;
            for (integer offset = 0; offset < CHANNELS; offset = offset + 1) begin
                logic [CHANNEL_BITS-1:0] lane;
                lane = scan_start + CHANNEL_BITS'(offset);
                if (!next_valid && eligible[lane] && !(selected_valid_q && selected_lane_q == lane)) begin
                    next_valid = 1'b1;
                    next_slot = answer_slot[lane];
                    next_lane = lane;
                end
            end
        end

        always_ff @(posedge clk) begin
            if (reset) begin
                {booked_q, paid_q, lane_q, op_q, tag_q} <= '0;
                {offer_valid_q, offer_slot_q, offer_beat_q, offer_data_q, offer_strobe_q} <= '0;
                {selected_valid_q, selected_slot_q, selected_lane_q, rr_q} <= '0;
                router_protocol_fault[c] <= 1'b0;
            end else begin
                if (fault_now) router_protocol_fault[c] <= 1'b1;

                if (host_request_fire) begin
                    booked_q[free_slot] <= 1'b1;
                    paid_q[free_slot] <= 1'b0;
                    lane_q[free_slot] <= req_beat[c][CHANNEL_BITS-1:0];
                    op_q[free_slot] <= req_op[c];
                    tag_q[free_slot] <= req_tag[c];
                    offer_valid_q <= 1'b1;
                    offer_slot_q <= free_slot;
                    offer_beat_q <= req_beat[c][ADDR_BITS-1:CHANNEL_BITS];
                    offer_data_q <= req_data[c];
                    offer_strobe_q <= req_strobe[c];
                end
                if (offer_fire) begin
                    offer_valid_q <= 1'b0;
                    paid_q[offer_slot_q] <= 1'b1;
                end
                if (host_response_fire) begin
                    booked_q[selected_slot_q] <= 1'b0;
                    paid_q[selected_slot_q] <= 1'b0;
                    rr_q <= selected_lane_q + 1'b1;
                end

                if (!selected_valid_q || host_response_fire) begin
                    selected_valid_q <= next_valid;
                    if (next_valid) begin
                        selected_slot_q <= next_slot;
                        selected_lane_q <= next_lane;
                    end
                end
            end
        end

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            (paid_q & ~booked_q) == '0 && $onehot0(lane_request_fire) && $onehot0(lane_response_fire));
        assert property (@(posedge clk) disable iff (reset)
            offer_valid_q |-> booked_q[offer_slot_q] && !paid_q[offer_slot_q]);
        // Store per-client assertion samples explicitly. This avoids relying on
        // front-end merging of a temporal antecedent over packed client ports.
        localparam integer REQUEST_PROOF_BITS = 2 + ADDR_BITS
            + CLIENT_TAG_BITS + DATA_BITS + BEAT_BYTES;
        localparam integer RESPONSE_PROOF_BITS = CHANNEL_BITS + 1 + 2
            + CLIENT_TAG_BITS + DATA_BITS + 2;
        wire [REQUEST_PROOF_BITS-1:0] request_proof = {
            req_beat[c], req_op[c], req_tag[c], req_data[c], req_strobe[c]};
        wire [REQUEST_PROOF_BITS-1:0] captured_proof = {
            offer_beat_q, offer_lane, op_q[offer_slot_q], tag_q[offer_slot_q], offer_data_q, offer_strobe_q};
        wire [RESPONSE_PROOF_BITS-1:0] response_proof = {
            selected_lane_q, selected_slot_q, rsp_op[c], rsp_tag[c], rsp_data[c], rsp_corrected[c], rsp_error[c]};
        logic [REQUEST_PROOF_BITS-1:0] previous_request;
        logic [RESPONSE_PROOF_BITS-1:0] previous_response;
        logic previous_cycle, previous_request_fire, previous_offer_fire, previous_response_fire, previous_response_hold;
        logic previous_offer_slot, previous_selected_slot;
        logic [CHANNEL_BITS-1:0] previous_selected_lane, previous_rr;
        always_ff @(posedge clk) begin
            if (reset) begin
                {previous_cycle, previous_request_fire, previous_offer_fire,
                 previous_response_fire, previous_response_hold} <= '0;
                {previous_request, previous_response, previous_offer_slot, previous_selected_slot,
                 previous_selected_lane, previous_rr} <= '0;
            end else begin
                if (previous_request_fire)
                    assert (offer_valid_q && captured_proof == previous_request);
                if (previous_offer_fire)
                    assert (!offer_valid_q && paid_q[previous_offer_slot]);
                if (previous_response_fire)
                    assert (!booked_q[previous_selected_slot]
                            && rr_q == previous_selected_lane + CHANNEL_BITS'(1));
                if (previous_response_hold)
                    assert (rsp_valid[c] && response_proof == previous_response);
                if (previous_cycle && !previous_response_fire)
                    assert (rr_q == previous_rr);
                previous_cycle <= 1'b1;
                previous_request_fire <= host_request_fire;
                previous_offer_fire <= offer_fire;
                previous_response_fire <= host_response_fire;
                previous_response_hold <= rsp_valid[c] && !rsp_ready[c];
                previous_request <= request_proof;
                previous_response <= response_proof;
                previous_offer_slot <= offer_slot_q;
                previous_selected_slot <= selected_slot_q;
                previous_selected_lane <= selected_lane_q;
                previous_rr <= rr_q;
            end
        end
        assert property (@(posedge clk) disable iff (reset)
            booked_q == 2'b11 |-> tag_q[0] != tag_q[1]);
        assert property (@(posedge clk) disable iff (reset)
            selected_valid_q |-> selected_match && booked_q[selected_slot_q] && paid_q[selected_slot_q]);
        assert property (@(posedge clk) disable iff (reset)
            host_response_fire == (|lane_response_fire));
        assert property (@(posedge clk) disable iff (reset)
            router_protocol_fault[c] |-> !req_ready[c]);
`endif
    end
endmodule
