// SPDX-License-Identifier: Apache-2.0
//
// Bounded independent transaction scoreboard. All event fields and sink ready
// are unconstrained after reset, including malformed arm/done pairs and illegal
// launch-fire attempts. Coverage outputs are separate persistent SAT goals.
module formal_dxa_v2_completion_receiver (
    input wire clk,
    input wire launch_fire,
    input wire [1:0] launch_tag,
    input wire [2:0] launch_cta_mask,
    input wire [2:0] launch_expected_bytes,
    input wire expect_valid,
    input wire [1:0] expect_tag,
    input wire [2:0] expect_cta_mask,
    input wire [2:0] expect_bytes,
    input wire done_valid,
    input wire [1:0] done_tag,
    input wire [2:0] done_cta_mask,
    input wire [3:0] done_status,
    input wire [2:0] done_codec_status,
    input wire [2:0][2:0] done_bytes,
    input wire retire_ready,
    output wire cover_success,
    output wire cover_preflight,
    output wire cover_partial_transfer,
    output wire cover_zero_transfer,
    output wire cover_full_transfer,
    output wire cover_held_success,
    output wire cover_held_error,
    output wire cover_stale_then_success,
    output wire cover_bad_arm_protocol,
    output wire cover_reuse,
    output wire cover_single_cta,
    output wire cover_simultaneous
);
    dxa_completion_formal_scoreboard #(.CTAS(3)) u_three (
        .clk, .launch_fire, .launch_tag, .launch_cta_mask, .launch_expected_bytes,
        .expect_valid, .expect_tag, .expect_cta_mask, .expect_bytes,
        .done_valid, .done_tag, .done_cta_mask, .done_status, .done_codec_status, .done_bytes, .retire_ready,
        .cover_success, .cover_preflight, .cover_partial_transfer, .cover_zero_transfer,
        .cover_full_transfer, .cover_held_success, .cover_held_error, .cover_stale_then_success,
        .cover_bad_arm_protocol, .cover_reuse, .cover_simultaneous
    );

    wire unused_preflight, unused_partial, unused_zero, unused_full, unused_held_success, unused_held_error;
    wire unused_stale, unused_bad_arm, unused_reuse, unused_simultaneous;
    dxa_completion_formal_scoreboard #(.CTAS(1)) u_one (
        .clk, .launch_fire, .launch_tag, .launch_cta_mask(launch_cta_mask[0]), .launch_expected_bytes,
        .expect_valid, .expect_tag, .expect_cta_mask(expect_cta_mask[0]), .expect_bytes,
        .done_valid, .done_tag, .done_cta_mask(done_cta_mask[0]), .done_status, .done_codec_status,
        .done_bytes(done_bytes[0]), .retire_ready,
        .cover_success(cover_single_cta), .cover_preflight(unused_preflight),
        .cover_partial_transfer(unused_partial), .cover_zero_transfer(unused_zero),
        .cover_full_transfer(unused_full), .cover_held_success(unused_held_success), .cover_held_error(unused_held_error),
        .cover_stale_then_success(unused_stale), .cover_bad_arm_protocol(unused_bad_arm),
        .cover_reuse(unused_reuse), .cover_simultaneous(unused_simultaneous)
    );
endmodule

module dxa_completion_formal_scoreboard #(parameter int CTAS = 3) (
    input wire clk,
    input wire launch_fire,
    input wire [1:0] launch_tag,
    input wire [CTAS-1:0] launch_cta_mask,
    input wire [2:0] launch_expected_bytes,
    input wire expect_valid,
    input wire [1:0] expect_tag,
    input wire [CTAS-1:0] expect_cta_mask,
    input wire [2:0] expect_bytes,
    input wire done_valid,
    input wire [1:0] done_tag,
    input wire [CTAS-1:0] done_cta_mask,
    input wire [3:0] done_status,
    input wire [2:0] done_codec_status,
    input wire [CTAS-1:0][2:0] done_bytes,
    input wire retire_ready,
    output reg cover_success,
    output reg cover_preflight,
    output reg cover_partial_transfer,
    output reg cover_zero_transfer,
    output reg cover_full_transfer,
    output reg cover_held_success,
    output reg cover_held_error,
    output reg cover_stale_then_success,
    output reg cover_bad_arm_protocol,
    output reg cover_reuse,
    output reg cover_simultaneous
);
    localparam [1:0] SUCCESS = 0, PREFLIGHT = 1, TRANSFER = 2, PROTOCOL = 3;
    // Two startup clocks reset both reference and DUT; it never reasserts.
    reg [1:0] age = 0;
    wire reset = !age[1];
    always @(posedge clk) if (reset) age <= age + 2'd1;

    wire launch_ready, expect_ready, done_ready, retire_valid, fault;
    wire [1:0] retire_outcome, retire_tag;
    wire [CTAS-1:0] retire_cta_mask;
    wire [3:0] retire_status;
    wire [2:0] retire_codec_status;
    wire [CTAS-1:0][2:0] retire_bytes;
    VX_dxa_v2_completion_receiver #(.NUM_CTA(CTAS), .TAG_WIDTH(2), .LMEM_ADDR_WIDTH(2)) dut (
        .clk, .reset, .launch_ready, .launch_fire, .launch_tag, .launch_cta_mask, .launch_expected_bytes,
        .expect_valid, .expect_ready, .expect_tag, .expect_cta_mask, .expect_bytes,
        .done_valid, .done_ready, .done_tag, .done_cta_mask, .done_status, .done_codec_status, .done_bytes,
        .retire_valid, .retire_ready, .retire_outcome, .retire_tag, .retire_cta_mask, .retire_status,
        .retire_codec_status, .retire_bytes, .protocol_fault(fault)
    );

    // Reference bookkeeping uses separate live/sink slots. The only event
    // that fills the sink is an actual terminal for the booked tag.
    reg booked, reserved, poisoned, sink_full, fault_seen;
    reg [1:0] booked_tag;
    reg [CTAS-1:0] booked_mask;
    reg [2:0] booked_bytes;
    reg foreign_before_terminal, tag_reused, had_retirement;
    reg [1:0] previous_retired_tag;
    reg [5:0] launch_count, terminal_count, retire_count;
    reg [1:0] sink_type, stall_count;
    reg [3:0] sink_status;
    reg [2:0] sink_codec;
    reg [CTAS-1:0][2:0] sink_bytes;
    reg sink_exact_counts, sink_earlier_poison, sink_coincident_arm;

    wire vacant = !booked && !sink_full;
    wire accept_launch = vacant && launch_fire;
    wire own_expect = booked && expect_valid && expect_tag == booked_tag;
    wire own_done = booked && done_valid && done_tag == booked_tag;
    wire accepted_foreign = (expect_valid && !own_expect) || (done_valid && !own_done);
    wire good_reservation = !reserved && expect_cta_mask == booked_mask && expect_bytes == booked_bytes
                          && booked_mask != '0 && booked_bytes >= 3'd1 && booked_bytes <= 3'd4;
    wire arm_invalid = own_expect && (!good_reservation || own_done);
    reg [CTAS-1:0][2:0] quota;
    reg counts_bounded;
    reg [1:0] verdict;
    always @* begin
        counts_bounded = 1'b1;
        for (int i = 0; i < CTAS; ++i) begin
            quota[i] = booked_mask[i] ? booked_bytes : 3'd0;
            if (done_bytes[i] > quota[i]) counts_bounded = 1'b0;
        end
        verdict = PROTOCOL;
        if (!poisoned && !own_expect && done_cta_mask == booked_mask) begin
            if (!reserved) begin
                if (done_status == 4'd1 && done_codec_status == 0 && done_bytes == '0) verdict = PREFLIGHT;
            end else begin
                case (done_status)
                    4'd0: if (done_bytes == quota && done_codec_status == 0) verdict = SUCCESS;
                    4'd2, 4'd3, 4'd4, 4'd5, 4'd6: if (counts_bounded) verdict = TRANSFER;
                    default: ;
                endcase
            end
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            booked <= 1'b0;
            reserved <= 1'b0;
            poisoned <= 1'b0;
            sink_full <= 1'b0;
            fault_seen <= 1'b0;
            booked_tag <= '0;
            booked_mask <= '0;
            booked_bytes <= '0;
            foreign_before_terminal <= 1'b0;
            tag_reused <= 1'b0;
            had_retirement <= 1'b0;
            previous_retired_tag <= '0;
            launch_count <= '0;
            terminal_count <= '0;
            retire_count <= '0;
            sink_type <= '0;
            sink_status <= '0;
            sink_codec <= '0;
            sink_bytes <= '0;
            stall_count <= '0;
            sink_exact_counts <= 1'b0;
            sink_earlier_poison <= 1'b0;
            sink_coincident_arm <= 1'b0;
            cover_success <= 1'b0;
            cover_preflight <= 1'b0;
            cover_partial_transfer <= 1'b0;
            cover_zero_transfer <= 1'b0;
            cover_full_transfer <= 1'b0;
            cover_held_success <= 1'b0;
            cover_held_error <= 1'b0;
            cover_stale_then_success <= 1'b0;
            cover_bad_arm_protocol <= 1'b0;
            cover_reuse <= 1'b0;
            cover_simultaneous <= 1'b0;
        end else begin
            assert (expect_ready && done_ready);
            assert (launch_ready == vacant);
            assert (retire_valid == sink_full);
            assert (fault == fault_seen);
            assert (launch_count == terminal_count + 6'(booked));
            assert (terminal_count == retire_count + 6'(sink_full));

            if (sink_full) begin
                // Full tuple equality every cycle, including unsolicited events
                // during a stall and the final cycle with retire_ready asserted.
                assert ({retire_outcome, retire_tag, retire_cta_mask, retire_status, retire_codec_status, retire_bytes}
                        == {sink_type, booked_tag, booked_mask, sink_status, sink_codec, sink_bytes});
                assert (!launch_ready);
                if (retire_outcome == PROTOCOL || retire_outcome == PREFLIGHT) assert (retire_bytes == '0);
                for (int i = 0; i < CTAS; ++i) begin
                    assert (retire_bytes[i] <= quota[i]);
                    if (retire_outcome == SUCCESS) assert (retire_bytes[i] == quota[i]);
                end
            end

            if (accepted_foreign || arm_invalid || (launch_fire && !vacant) || (own_done && verdict == PROTOCOL))
                fault_seen <= 1'b1;

            if (accept_launch) begin
                launch_count <= launch_count + 1'b1;
                booked <= 1'b1;
                booked_tag <= launch_tag;
                booked_mask <= launch_cta_mask;
                booked_bytes <= launch_expected_bytes;
                reserved <= 1'b0;
                poisoned <= 1'b0;
                foreign_before_terminal <= 1'b0;
                tag_reused <= had_retirement && launch_tag == previous_retired_tag;
            end else if (booked && accepted_foreign) begin
                foreign_before_terminal <= 1'b1;
            end

            if (own_done) begin
                terminal_count <= terminal_count + 1'b1;
                booked <= 1'b0;
                sink_full <= 1'b1;
                sink_type <= verdict;
                sink_status <= done_status;
                sink_codec <= done_codec_status;
                sink_bytes <= (verdict == SUCCESS || verdict == TRANSFER) ? done_bytes : '0;
                sink_exact_counts <= done_bytes == quota;
                sink_coincident_arm <= own_expect;
                sink_earlier_poison <= poisoned;
                stall_count <= '0;
            end else if (own_expect) begin
                if (!good_reservation) poisoned <= 1'b1;
                else if (!poisoned) reserved <= 1'b1;
            end

            if (sink_full && !retire_ready && stall_count != 2'd3)
                stall_count <= stall_count + 1'b1;
            if (sink_full && retire_ready) begin
                sink_full <= 1'b0;
                retire_count <= retire_count + 1'b1;
                had_retirement <= 1'b1;
                previous_retired_tag <= booked_tag;
                if (sink_type == SUCCESS) begin
                    if (CTAS == 1 ? (booked_mask == CTAS'(1) && booked_bytes == 3'd4) : booked_mask == CTAS'(5))
                        cover_success <= 1'b1;
                    if (stall_count >= 2'd2) cover_held_success <= 1'b1;
                    if (foreign_before_terminal) cover_stale_then_success <= 1'b1;
                    if (tag_reused) cover_reuse <= 1'b1;
                end else begin
                    if (stall_count >= 2'd2) cover_held_error <= 1'b1;
                    if (sink_type == PREFLIGHT && (booked_mask == '0 || booked_bytes == '0))
                        cover_preflight <= 1'b1;
                    if (sink_type == TRANSFER) begin
                        if (sink_bytes == '0) cover_zero_transfer <= 1'b1;
                        else if (!sink_exact_counts) cover_partial_transfer <= 1'b1;
                        else if (sink_codec != 0) cover_full_transfer <= 1'b1;
                    end
                    if (sink_type == PROTOCOL && sink_earlier_poison) cover_bad_arm_protocol <= 1'b1;
                    if (sink_type == PROTOCOL && sink_coincident_arm) cover_simultaneous <= 1'b1;
                end
            end
        end
    end
endmodule
