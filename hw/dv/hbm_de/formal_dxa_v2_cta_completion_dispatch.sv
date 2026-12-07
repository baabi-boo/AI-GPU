// SPDX-License-Identifier: Apache-2.0
//
// Independent ledger of launched owners, delivered per-lane events, and
// aggregate transfers. Symbolic inputs include malformed/crossed records,
// illegal busy fire attempts, and arbitrary independently ready mailboxes.
module formal_dxa_v2_cta_completion_dispatch (
    input wire clk,
    input wire launch_fire,
    input wire [1:0] launch_tag,
    input wire [2:0] launch_cta_mask,
    input wire [2:0] launch_expected_bytes,
    input wire expect_fire,
    input wire [1:0] expect_tag,
    input wire [2:0] expect_cta_mask,
    input wire [2:0] expect_bytes,
    input wire retire_valid,
    input wire [1:0] retire_tag,
    input wire [2:0] retire_cta_mask,
    input wire [1:0] retire_outcome,
    input wire [3:0] retire_status,
    input wire [2:0] retire_codec_status,
    input wire [2:0][2:0] retire_bytes,
    input wire [2:0] cta_ready,
    input wire agg_ready,
    output wire cover_sparse_out_of_order,
    output wire cover_held_success,
    output wire cover_held_error,
    output wire cover_preflight,
    output wire cover_partial_transfer,
    output wire cover_full_transfer,
    output wire cover_zero_transfer,
    output wire cover_poison_armed,
    output wire cover_poison_unarmed,
    output wire cover_foreign_success,
    output wire cover_reuse,
    output wire cover_single_cta
);
    wire unused_three_single;
    dxa_cta_dispatch_formal_book #(.CTAS(3)) u_three (
        .clk, .launch_fire, .launch_tag, .launch_cta_mask, .launch_expected_bytes,
        .expect_fire, .expect_tag, .expect_cta_mask, .expect_bytes,
        .retire_valid, .retire_tag, .retire_cta_mask, .retire_outcome, .retire_status, .retire_codec_status, .retire_bytes,
        .cta_ready, .agg_ready, .cover_sparse_out_of_order, .cover_held_success, .cover_held_error,
        .cover_preflight, .cover_partial_transfer, .cover_full_transfer, .cover_zero_transfer,
        .cover_poison_armed, .cover_poison_unarmed, .cover_foreign_success, .cover_reuse,
        .cover_single_cta(unused_three_single)
    );

    wire unused_order, unused_held_success, unused_held_error, unused_preflight, unused_partial, unused_full;
    wire unused_zero, unused_arm, unused_noarm, unused_foreign, unused_reuse;
    dxa_cta_dispatch_formal_book #(.CTAS(1)) u_one (
        .clk, .launch_fire, .launch_tag, .launch_cta_mask(launch_cta_mask[0]), .launch_expected_bytes,
        .expect_fire, .expect_tag, .expect_cta_mask(expect_cta_mask[0]), .expect_bytes,
        .retire_valid, .retire_tag, .retire_cta_mask(retire_cta_mask[0]), .retire_outcome, .retire_status,
        .retire_codec_status, .retire_bytes(retire_bytes[0]), .cta_ready(cta_ready[0]), .agg_ready,
        .cover_sparse_out_of_order(unused_order), .cover_held_success(unused_held_success),
        .cover_held_error(unused_held_error), .cover_preflight(unused_preflight),
        .cover_partial_transfer(unused_partial), .cover_full_transfer(unused_full), .cover_zero_transfer(unused_zero),
        .cover_poison_armed(unused_arm), .cover_poison_unarmed(unused_noarm),
        .cover_foreign_success(unused_foreign), .cover_reuse(unused_reuse), .cover_single_cta
    );
endmodule

module dxa_cta_dispatch_formal_book #(parameter int CTAS = 3) (
    input wire clk,
    input wire launch_fire,
    input wire [1:0] launch_tag,
    input wire [CTAS-1:0] launch_cta_mask,
    input wire [2:0] launch_expected_bytes,
    input wire expect_fire,
    input wire [1:0] expect_tag,
    input wire [CTAS-1:0] expect_cta_mask,
    input wire [2:0] expect_bytes,
    input wire retire_valid,
    input wire [1:0] retire_tag,
    input wire [CTAS-1:0] retire_cta_mask,
    input wire [1:0] retire_outcome,
    input wire [3:0] retire_status,
    input wire [2:0] retire_codec_status,
    input wire [CTAS-1:0][2:0] retire_bytes,
    input wire [CTAS-1:0] cta_ready,
    input wire agg_ready,
    output reg cover_sparse_out_of_order,
    output reg cover_held_success,
    output reg cover_held_error,
    output reg cover_preflight,
    output reg cover_partial_transfer,
    output reg cover_full_transfer,
    output reg cover_zero_transfer,
    output reg cover_poison_armed,
    output reg cover_poison_unarmed,
    output reg cover_foreign_success,
    output reg cover_reuse,
    output reg cover_single_cta
);
    localparam [1:0] SUCCESS = 0, PREFLIGHT = 1, TRANSFER = 2, PROTOCOL = 3;

    reg [1:0] age = 0;
    wire reset = !age[1];
    always @(posedge clk) if (reset) age <= age + 2'd1;

    wire launch_ready, retire_ready, agg_valid, fault;
    wire [CTAS-1:0] cta_valid, agg_cta_mask, agg_notified_mask;
    wire [CTAS-1:0][1:0] cta_tag, cta_outcome;
    wire [CTAS-1:0][2:0] cta_bytes, agg_bytes;
    wire [1:0] agg_tag, agg_outcome;
    wire [3:0] agg_status;
    wire [2:0] agg_codec_status;
    VX_dxa_v2_cta_completion_dispatch #(.NUM_CTA(CTAS), .TAG_WIDTH(2), .LMEM_ADDR_WIDTH(2)) dut (
        .clk, .reset, .launch_ready, .launch_fire, .launch_tag, .launch_cta_mask, .launch_expected_bytes,
        .expect_fire, .expect_tag, .expect_cta_mask, .expect_bytes,
        .retire_valid, .retire_ready, .retire_tag, .retire_cta_mask, .retire_outcome, .retire_status,
        .retire_codec_status, .retire_bytes, .cta_valid, .cta_ready, .cta_tag, .cta_outcome, .cta_bytes,
        .agg_valid, .agg_ready, .agg_tag, .agg_cta_mask, .agg_notified_mask, .agg_outcome,
        .agg_status, .agg_codec_status, .agg_bytes, .protocol_fault(fault)
    );

    // Treat a terminal and mailbox delivery as different obligations for a
    // single launch. Each selected obligation can discharge independently.
    reg owns, legally_armed, poisoned, record_live, fault_seen;
    reg saw_foreign, first_lane2, reused, previous_valid;
    reg [1:0] tag, prior_tag, result_type, aggregate_wait;
    reg [CTAS-1:0] mask, recipients, delivered;
    reg [2:0] quota, result_codec;
    reg [3:0] result_status;
    reg [CTAS-1:0][2:0] result_bytes;
    reg result_exact, result_poisoned;
    reg [5:0] launches, terminals, aggregates;

    wire vacant = !owns && !record_live;
    wire acquire = vacant && launch_fire;
    wire terminal = owns && retire_valid && retire_tag == tag;
    wire arm = owns && expect_fire && expect_tag == tag;
    wire stray = (retire_valid && !terminal) || (expect_fire && !arm);
    wire arm_counts = mask != '0 && quota > 3'd0 && quota <= 3'd4
                    && expect_cta_mask == mask && expect_bytes == quota;
    wire bad_arm = arm && (legally_armed || !arm_counts || terminal);
    wire [CTAS-1:0] offered = record_live ? recipients & ~delivered : '0;
    wire [CTAS-1:0] accepted = offered & cta_ready;
    wire aggregate_expected = record_live && offered == '0;
    wire [2:0] accepted_three = 3'(accepted);
    wire [2:0] ready_three = 3'(cta_ready);

    reg [CTAS-1:0][2:0] limits;
    reg bounded;
    reg [1:0] predicted;
    always @* begin
        bounded = 1'b1;
        for (int i = 0; i < CTAS; ++i) begin
            limits[i] = mask[i] ? quota : 3'd0;
            if (retire_bytes[i] > limits[i]) bounded = 1'b0;
        end
        predicted = PROTOCOL;
        if (!poisoned && !arm && retire_cta_mask == mask) begin
            case (retire_status)
                4'd0: if (retire_outcome == SUCCESS && legally_armed && retire_codec_status == 0
                          && retire_bytes == limits)
                    predicted = SUCCESS;
                4'd1: if (retire_outcome == PREFLIGHT && !legally_armed && retire_codec_status == 0
                          && retire_bytes == '0)
                    predicted = PREFLIGHT;
                4'd2, 4'd3, 4'd4, 4'd5, 4'd6: if (retire_outcome == TRANSFER && legally_armed && bounded)
                    predicted = TRANSFER;
                default: ;
            endcase
        end
    end

    always @(posedge clk) begin
        if (reset) begin
            owns <= 1'b0;
            legally_armed <= 1'b0;
            poisoned <= 1'b0;
            record_live <= 1'b0;
            fault_seen <= 1'b0;
            saw_foreign <= 1'b0;
            first_lane2 <= 1'b0;
            reused <= 1'b0;
            previous_valid <= 1'b0;
            tag <= '0;
            prior_tag <= '0;
            result_type <= '0;
            aggregate_wait <= '0;
            mask <= '0;
            recipients <= '0;
            delivered <= '0;
            quota <= '0;
            result_codec <= '0;
            result_status <= '0;
            result_bytes <= '0;
            result_exact <= 1'b0;
            result_poisoned <= 1'b0;
            launches <= '0;
            terminals <= '0;
            aggregates <= '0;
            cover_sparse_out_of_order <= 1'b0;
            cover_held_success <= 1'b0;
            cover_held_error <= 1'b0;
            cover_preflight <= 1'b0;
            cover_partial_transfer <= 1'b0;
            cover_full_transfer <= 1'b0;
            cover_zero_transfer <= 1'b0;
            cover_poison_armed <= 1'b0;
            cover_poison_unarmed <= 1'b0;
            cover_foreign_success <= 1'b0;
            cover_reuse <= 1'b0;
            cover_single_cta <= 1'b0;
        end else begin
            assert (retire_ready && (launch_ready == vacant));
            assert (cta_valid == offered);
            assert (agg_valid == aggregate_expected);
            assert (fault == fault_seen);
            assert (!(owns && record_live));
            assert (launches == terminals + 6'(owns));
            assert (terminals == aggregates + 6'(record_live));
            assert ((delivered & ~recipients) == '0);

            for (int c = 0; c < CTAS; ++c) begin
                if (offered[c]) begin
                    // Exact stable fields for every currently owed CTA, no
                    // matter which other endpoint acknowledges on this edge.
                    assert (cta_tag[c] == tag && cta_outcome[c] == result_type && cta_bytes[c] == result_bytes[c]);
                end else begin
                    assert (cta_tag[c] == 0 && cta_outcome[c] == 0 && cta_bytes[c] == 0);
                end
            end
            if (aggregate_expected) begin
                assert (delivered == recipients);
                assert (!launch_ready);
                assert ({agg_tag, agg_cta_mask, agg_notified_mask, agg_outcome, agg_status, agg_codec_status, agg_bytes}
                        == {tag, mask, delivered, result_type, result_status, result_codec, result_bytes});
                if (agg_outcome == PREFLIGHT || agg_outcome == PROTOCOL) assert (agg_bytes == '0);
            end

            if (stray || (launch_fire && !vacant) || bad_arm || (terminal && predicted == PROTOCOL))
                fault_seen <= 1'b1;
            if (acquire) begin
                launches <= launches + 1'b1;
                owns <= 1'b1;
                tag <= launch_tag;
                mask <= launch_cta_mask;
                quota <= launch_expected_bytes;
                legally_armed <= 1'b0;
                poisoned <= 1'b0;
                saw_foreign <= 1'b0;
                reused <= previous_valid && launch_tag == prior_tag;
            end else if (owns && stray) begin
                saw_foreign <= 1'b1;
            end

            if (terminal) begin
                terminals <= terminals + 1'b1;
                owns <= 1'b0;
                record_live <= 1'b1;
                recipients <= legally_armed ? mask : '0;
                delivered <= '0;
                result_type <= predicted;
                result_status <= retire_status;
                result_codec <= retire_codec_status;
                result_bytes <= predicted == SUCCESS || predicted == TRANSFER ? retire_bytes : '0;
                result_exact <= retire_bytes == limits;
                result_poisoned <= poisoned || arm;
                first_lane2 <= 1'b0;
                aggregate_wait <= '0;
            end else if (arm) begin
                if (!arm_counts || legally_armed) poisoned <= 1'b1;
                else if (!poisoned) legally_armed <= 1'b1;
            end

            if (record_live) begin
                delivered <= delivered | accepted;
                if (CTAS == 3 && recipients == CTAS'(5) && delivered == '0
                    && accepted_three[2] && !ready_three[0])
                    first_lane2 <= 1'b1;
                if (aggregate_expected && !agg_ready && aggregate_wait != 2'd3)
                    aggregate_wait <= aggregate_wait + 1'b1;
                if (aggregate_expected && agg_ready) begin
                    aggregates <= aggregates + 1'b1;
                    record_live <= 1'b0;
                    previous_valid <= 1'b1;
                    prior_tag <= tag;
                    if (first_lane2 && result_type == SUCCESS) cover_sparse_out_of_order <= 1'b1;
                    if (result_type == SUCCESS) begin
                        if (aggregate_wait >= 2'd2) cover_held_success <= 1'b1;
                        if (saw_foreign) cover_foreign_success <= 1'b1;
                        if (reused) cover_reuse <= 1'b1;
                        if (CTAS == 1 && recipients == CTAS'(1) && quota == 3'd4) cover_single_cta <= 1'b1;
                    end else begin
                        if (aggregate_wait >= 2'd2) cover_held_error <= 1'b1;
                        if (result_type == PREFLIGHT && (mask == '0 || quota == '0)) cover_preflight <= 1'b1;
                        if (result_type == TRANSFER) begin
                            if (result_bytes == '0) cover_zero_transfer <= 1'b1;
                            else if (!result_exact) cover_partial_transfer <= 1'b1;
                            else if (result_codec != 0) cover_full_transfer <= 1'b1;
                        end
                        if (result_type == PROTOCOL && result_poisoned) begin
                            if (recipients == '0) cover_poison_unarmed <= 1'b1;
                            else cover_poison_armed <= 1'b1;
                        end
                    end
                end
            end
        end
    end
endmodule
