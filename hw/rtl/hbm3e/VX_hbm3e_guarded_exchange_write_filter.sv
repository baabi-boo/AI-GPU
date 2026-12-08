// SPDX-License-Identifier: Apache-2.0
//
// A bounded native client adapter for one shared exchange allocation.
// Protect the entire input beat and the two metadata beats from ordinary
// writes. Only the caller's one captured, qualified full source fill can
// write the input. This is not an alternate memory, RMW or global drain.
module VX_hbm3e_guarded_exchange_write_filter #(
    parameter integer GUARD_TAG_BITS = 8,
    parameter logic [25:0] SOURCE_BEAT = 26'hc0,
    parameter logic [25:0] METADATA_BEAT = 26'hc6
) (
    input wire clk,
    input wire reset,
    input wire permit_source_fill,

    input  wire                        client_req_valid,
    output wire                        client_req_ready,
    input  wire [1:0]                  client_req_op,
    input  wire [25:0]                 client_req_beat,
    input  wire [GUARD_TAG_BITS-1:0]    client_req_tag,
    input  wire [511:0]                client_req_data,
    input  wire [63:0]                 client_req_strobe,
    output wire                        client_rsp_valid,
    input  wire                        client_rsp_ready,
    output wire [1:0]                  client_rsp_op,
    output wire [GUARD_TAG_BITS-1:0]    client_rsp_tag,
    output wire [511:0]                client_rsp_data,
    output wire                        client_rsp_corrected,
    output wire                        client_rsp_error,

    output wire                        guard_req_valid,
    input  wire                        guard_req_ready,
    output wire [1:0]                  guard_req_op,
    output wire [25:0]                 guard_req_beat,
    output wire [GUARD_TAG_BITS-1:0]    guard_req_tag,
    output wire [511:0]                guard_req_data,
    output wire [63:0]                 guard_req_strobe,
    input  wire                        guard_rsp_valid,
    output wire                        guard_rsp_ready,
    input  wire [1:0]                  guard_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0]    guard_rsp_tag,
    input  wire [511:0]                guard_rsp_data,
    input  wire                        guard_rsp_corrected,
    input  wire                        guard_rsp_error,

    output wire fill_capture_fire,
    output wire deny_capture_fire,
    output wire filter_idle,
    output logic protocol_fault
);
    localparam [1:0] READ = 2'd0, WRITE = 2'd1;
    localparam logic [26:0] META_END = {1'b0, METADATA_BEAT} + 27'd2;
    localparam bit SHAPE_OK = GUARD_TAG_BITS >= 1 && META_END <= 27'h4000000
                           && (SOURCE_BEAT < METADATA_BEAT || {1'b0, SOURCE_BEAT} >= META_END);
    if (!SHAPE_OK) begin : g_bad_exchange_geometry
        initial $fatal(1, "VX_hbm3e_guarded_exchange_write_filter: invalid guarded exchange geometry");
    end

    typedef enum logic [1:0] {IDLE, OFFER, WAIT_RSP, DENIED} state_t;
    state_t state_q;
    logic [1:0] op_q;
    logic [25:0] beat_q;
    logic [GUARD_TAG_BITS-1:0] tag_q;
    logic [511:0] data_q;
    logic [63:0] strobe_q;

    wire input_beat = client_req_beat == SOURCE_BEAT;
    wire metadata_beat = client_req_beat >= METADATA_BEAT && {1'b0, client_req_beat} < META_END;
    wire fill_now = client_req_op == WRITE && input_beat && permit_source_fill && (&client_req_strobe);
    wire allow_now = (client_req_op == READ && client_req_strobe == 0)
                  || (client_req_op == WRITE && (!input_beat || fill_now) && !metadata_beat);

    // The producer still owns a stalled input. Remember its classification
    // on first exposure so a later arm cannot upgrade an older offer.
    // After real capture all downstream fields come from our single escrow.
    logic classification_held_q, held_allow_q, held_fill_q;
    wire approved = classification_held_q ? held_allow_q : allow_now;
    wire qualifying_fill = classification_held_q ? held_fill_q : fill_now;

    wire owed_reply = !reset && state_q == WAIT_RSP && guard_rsp_valid
                   && guard_rsp_op == op_q && guard_rsp_tag == tag_q;
    wire foreign_reply = !reset && guard_rsp_valid && !owed_reply;
    wire malformed_reply = owed_reply && (((op_q == WRITE || guard_rsp_error) && (|guard_rsp_data))
                                           || (guard_rsp_error && guard_rsp_corrected));
    assign client_req_ready = !reset && SHAPE_OK && state_q == IDLE && !protocol_fault && !foreign_reply;
    wire take = client_req_valid && client_req_ready;
    assign fill_capture_fire = take && approved && qualifying_fill;
    assign deny_capture_fire = take && !approved;
    assign filter_idle = client_req_ready && !classification_held_q;

    assign guard_req_valid = !reset && state_q == OFFER;
    assign guard_req_op = op_q;
    assign guard_req_beat = beat_q;
    assign guard_req_tag = tag_q;
    assign guard_req_data = data_q;
    assign guard_req_strobe = strobe_q;
    wire guard_take = guard_req_valid && guard_req_ready;

    // The guard holds the actual reply. A foreign return cannot settle our
    // debt; consume it diagnostically and leave the authentic owner owed.
    // A matched malformed payload settles only as a typed zero-data error.
    wire locally_denied = !reset && state_q == DENIED;
    wire clean_return = owed_reply && !malformed_reply && !guard_rsp_error;
    assign guard_rsp_ready = !reset && (foreign_reply || (owed_reply && client_rsp_ready));
    assign client_rsp_valid = locally_denied || owed_reply;
    assign client_rsp_op = client_rsp_valid ? op_q : '0;
    assign client_rsp_tag = client_rsp_valid ? tag_q : '0;
    assign client_rsp_data = clean_return ? guard_rsp_data : '0;
    assign client_rsp_corrected = clean_return && guard_rsp_corrected;
    assign client_rsp_error = client_rsp_valid && !clean_return;
    wire client_rsp_fire = client_rsp_valid && client_rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            classification_held_q <= 1'b0;
            held_allow_q <= 1'b0;
            held_fill_q <= 1'b0;
        end else if (take) begin
            classification_held_q <= 1'b0;
        end else if (!classification_held_q && client_req_valid && !client_req_ready) begin
            classification_held_q <= 1'b1;
            held_allow_q <= allow_now;
            held_fill_q <= fill_now;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            op_q <= '0;
            beat_q <= '0;
            tag_q <= '0;
            data_q <= '0;
            strobe_q <= '0;
            protocol_fault <= 1'b0;
        end else begin
            if (foreign_reply || malformed_reply)
                protocol_fault <= 1'b1;
            case (state_q)
                IDLE: if (take) begin
                    state_q <= approved ? OFFER : DENIED;
                    op_q <= client_req_op;
                    beat_q <= client_req_beat;
                    tag_q <= client_req_tag;
                    data_q <= client_req_data;
                    strobe_q <= client_req_strobe;
                end
                OFFER: if (guard_take)
                    state_q <= WAIT_RSP;
                WAIT_RSP, DENIED: if (client_rsp_fire)
                    state_q <= IDLE;
                default: state_q <= IDLE;
            endcase
        end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) disable iff (reset)
        client_req_valid && !client_req_ready |=> client_req_valid
        && $stable({client_req_op, client_req_beat, client_req_tag, client_req_data, client_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        guard_req_valid && !guard_req_ready |=> guard_req_valid
        && $stable({guard_req_op, guard_req_beat, guard_req_tag, guard_req_data, guard_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        client_rsp_valid && !client_rsp_ready |=> client_rsp_valid
        && $stable({client_rsp_op, client_rsp_tag, client_rsp_data, client_rsp_corrected, client_rsp_error}));
    assert property (@(posedge clk) disable iff (reset)
        locally_denied |-> !guard_req_valid && client_rsp_error && client_rsp_data == '0
                          && !client_rsp_corrected);
    assert property (@(posedge clk) disable iff (reset)
        foreign_reply && state_q == WAIT_RSP |=> state_q == WAIT_RSP);
    assert property (@(posedge clk) disable iff (reset)
        fill_capture_fire |-> client_req_op == WRITE && client_req_beat == SOURCE_BEAT
                              && (&client_req_strobe));
`endif
endmodule
