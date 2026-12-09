// SPDX-License-Identifier: Apache-2.0

// Route identity for the one booked word in the shared QID0 AXI-Lite writer.
// The selected lane still owns its exposed request until the writer books it.
// After that actual handshake, only the saved lane owns the taken pulse and
// the typed B result. Raw AXI channels and scope grants are not inputs here.
module VX_dxa_v2_b2_post_writer_debt_lane #(
    parameter int unsigned LANES = 3,
    localparam int unsigned LANE_BITS = (LANES == 0) ? 1 : LANES
) (
    input  wire clk,
    input  wire reset,
    input  wire [LANE_BITS-1:0] selected_lane,
    input  wire writer_req_valid,
    input  wire writer_req_ready,
    input  wire writer_taken,
    input  wire writer_result_valid,
    input  wire writer_result_ready,
    output wire request_allowed,
    output wire [LANE_BITS-1:0] debt_lane,
    output wire book_fire,
    output wire release_fire,
    output wire busy,
    output wire protocol_fault
);
    if (LANES == 0) begin : g_bad_lane_count
        initial $fatal(1, "the POST writer needs at least one requester lane");
    end

    function automatic bit known_onehot(input logic [LANE_BITS-1:0] mask);
        bit matched;
        matched = 1'b0;
        for (int unsigned i = 0; i < LANE_BITS; ++i)
            matched |= (mask === (LANE_BITS'(1) << i));
        return matched;
    endfunction

    logic [LANE_BITS-1:0] lane_q;
    logic fault_q;

    wire live = (reset === 1'b0) && (LANES != 0);
    wire empty = lane_q === '0;
    wire owned = known_onehot(lane_q);
    wire orphan = !owned && ((writer_taken !== 1'b0) || (writer_result_valid !== 1'b0));
    wire unknown_return = ((writer_taken !== 1'b0) && (writer_taken !== 1'b1))
        || ((writer_result_valid !== 1'b0) && (writer_result_valid !== 1'b1));
    wire overlapping_return = (writer_taken === 1'b1) && (writer_result_valid === 1'b1);
    wire actual_book = (writer_req_valid === 1'b1) && (writer_req_ready === 1'b1);
    wire actual_pay = (writer_result_valid === 1'b1) && (writer_result_ready === 1'b1);

    // This permits presentation on a lane, not acceptance of a command.
    // In particular it must not qualify away malformed VALID on that lane:
    // the actual writer still decides whether the offered request books.
    assign request_allowed = live && empty && (fault_q === 1'b0) && !orphan
        && known_onehot(selected_lane);
    assign book_fire = request_allowed && actual_book;

    assign busy = live && owned;
    assign debt_lane = busy ? lane_q : '0;
    assign protocol_fault = live && (fault_q === 1'b1);

    // The writer's real typed return pays the original B. A taken pulse
    // does not release the lane; neither selection nor a later diagnostic
    // can change the owner of a previously booked word.
    assign release_fire = busy && actual_pay;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            lane_q  <= '0;
            fault_q <= 1'b0;
        end else if (live) begin
            if (orphan || unknown_return || overlapping_return || (actual_book && !book_fire))
                fault_q <= 1'b1;
            if (release_fire)
                lane_q <= '0;
            else if (book_fire)
                lane_q <= selected_lane;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        book_fire |=> busy && (debt_lane === $past(selected_lane)));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        busy && !release_fire |=> busy && $stable(debt_lane));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        release_fire |-> !request_allowed && !book_fire);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        release_fire |=> !busy);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        protocol_fault |=> protocol_fault);
`endif
endmodule
