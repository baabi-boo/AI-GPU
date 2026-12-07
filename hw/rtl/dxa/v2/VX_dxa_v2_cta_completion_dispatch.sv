// SPDX-License-Identifier: Apache-2.0
//
// Local typed delivery only. A wrapper gates the engine and the existing
// receiver with launch_ready and supplies their real launch/expect transfers.
// This module does not issue a warp arrival, touch memory or roll it back.
module VX_dxa_v2_cta_completion_dispatch #(
    parameter int NUM_CTA = 8,
    parameter int TAG_WIDTH = 8,
    parameter int LMEM_ADDR_WIDTH = 18,
    localparam int COUNT_WIDTH = LMEM_ADDR_WIDTH + 1
) (
    input wire clk,
    input wire reset,

    output wire launch_ready,
    input wire launch_fire,
    input wire [TAG_WIDTH-1:0] launch_tag,
    input wire [NUM_CTA-1:0] launch_cta_mask,
    input wire [COUNT_WIDTH-1:0] launch_expected_bytes,

    input wire expect_fire,
    input wire [TAG_WIDTH-1:0] expect_tag,
    input wire [NUM_CTA-1:0] expect_cta_mask,
    input wire [COUNT_WIDTH-1:0] expect_bytes,

    input wire retire_valid,
    output wire retire_ready,
    input wire [TAG_WIDTH-1:0] retire_tag,
    input wire [NUM_CTA-1:0] retire_cta_mask,
    input wire [1:0] retire_outcome,
    input wire [3:0] retire_status,
    input wire [2:0] retire_codec_status,
    input wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] retire_bytes,

    output wire [NUM_CTA-1:0] cta_valid,
    input wire [NUM_CTA-1:0] cta_ready,
    output wire [NUM_CTA-1:0][TAG_WIDTH-1:0] cta_tag,
    output wire [NUM_CTA-1:0][1:0] cta_outcome,
    output wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] cta_bytes,

    output wire agg_valid,
    input wire agg_ready,
    output wire [TAG_WIDTH-1:0] agg_tag,
    output wire [NUM_CTA-1:0] agg_cta_mask,
    output logic [NUM_CTA-1:0] agg_notified_mask,
    output logic [1:0] agg_outcome,
    output logic [3:0] agg_status,
    output logic [2:0] agg_codec_status,
    output logic [NUM_CTA-1:0][COUNT_WIDTH-1:0] agg_bytes,
    output logic protocol_fault
);
    localparam logic [COUNT_WIDTH-1:0] LMEM_CAPACITY = COUNT_WIDTH'(1) << LMEM_ADDR_WIDTH;
    localparam logic [1:0] SUCCESS = 2'd0, PREFLIGHT_FAIL = 2'd1,
                           TRANSFER_FAIL = 2'd2, PROTOCOL_FAIL = 2'd3;
    localparam logic [3:0] STATUS_OK = 4'd0, STATUS_BAD_DESC = 4'd1,
                           STATUS_SOURCE_OVERFLOW = 4'd2, STATUS_DE_LENGTH = 4'd6;
    typedef enum logic [1:0] {IDLE, OWNED, DELIVER_CTA, AGGREGATE} state_t;
    state_t state_r;

    logic [TAG_WIDTH-1:0] tag_r;
    logic [NUM_CTA-1:0] mask_r, pending_r;
    logic [COUNT_WIDTH-1:0] bytes_r;
    logic armed_r, poisoned_r;
    logic [1:0] checked_outcome;

`ifndef SYNTHESIS
    initial begin
        if (NUM_CTA < 1 || TAG_WIDTH < 1 || LMEM_ADDR_WIDTH < 1 || LMEM_ADDR_WIDTH > 30)
            $fatal(1, "VX_dxa_v2_cta_completion_dispatch: unsupported geometry");
    end
`endif

    assign launch_ready = !reset && state_r == IDLE;
    // Unowned results cannot park in front of the next legitimate owner.
    // This is tag correlation, not same-tag replay/generation protection.
    assign retire_ready = !reset;
    assign agg_valid = !reset && state_r == AGGREGATE;
    assign agg_tag = tag_r;
    assign agg_cta_mask = mask_r;
    assign cta_valid = (!reset && state_r == DELIVER_CTA) ? pending_r : '0;

    wire retire_fire = retire_valid && retire_ready;
    wire owner_retire = retire_fire && state_r == OWNED && retire_tag == tag_r;
    wire owner_expect = expect_fire && state_r == OWNED && expect_tag == tag_r;
    wire expect_exact = expect_cta_mask == mask_r && expect_bytes == bytes_r &&
                        mask_r != '0 && bytes_r != '0 && bytes_r <= LMEM_CAPACITY;
    wire bad_expect = owner_expect && (armed_r || !expect_exact || owner_retire);
    wire [NUM_CTA-1:0] recipients = armed_r ? mask_r : '0;
    wire [NUM_CTA-1:0] after_cta = pending_r & ~cta_ready;
    wire [NUM_CTA-1:0] bounded, complete;

    for (genvar q = 0; q < NUM_CTA; ++q) begin : g_endpoint
        assign bounded[q] = mask_r[q] ? retire_bytes[q] <= bytes_r : retire_bytes[q] == '0;
        assign complete[q] = retire_bytes[q] == (mask_r[q] ? bytes_r : '0);
        assign cta_tag[q] = cta_valid[q] ? tag_r : '0;
        assign cta_outcome[q] = cta_valid[q] ? agg_outcome : '0;
        assign cta_bytes[q] = cta_valid[q] ? agg_bytes[q] : '0;
`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            cta_valid[q] && !cta_ready[q] |=> cta_valid[q] &&
                $stable({cta_tag[q], cta_outcome[q], cta_bytes[q]}));
        assert property (@(posedge clk) disable iff (reset)
            $rose(cta_valid[q]) |-> $past(owner_retire && armed_r && mask_r[q]));
`endif
    end

    // Preserve the receiver's typed outcome only if the owner and exact
    // bound agree. Raw status fields are diagnostics, not a success grant.
    always_comb begin
        checked_outcome = PROTOCOL_FAIL;
        if (!poisoned_r && !bad_expect && retire_cta_mask == mask_r) begin
            case (retire_outcome)
                SUCCESS: if (armed_r && (&complete) && retire_status == STATUS_OK &&
                             retire_codec_status == '0)
                    checked_outcome = SUCCESS;
                PREFLIGHT_FAIL: if (!armed_r && retire_status == STATUS_BAD_DESC &&
                                    retire_codec_status == '0 && retire_bytes == '0)
                    checked_outcome = PREFLIGHT_FAIL;
                TRANSFER_FAIL: if (armed_r && (&bounded) && retire_status >= STATUS_SOURCE_OVERFLOW &&
                                   retire_status <= STATUS_DE_LENGTH)
                    checked_outcome = TRANSFER_FAIL;
                default: ;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            tag_r <= '0;
            mask_r <= '0;
            bytes_r <= '0;
            armed_r <= 1'b0;
            poisoned_r <= 1'b0;
            pending_r <= '0;
            agg_notified_mask <= '0;
            agg_outcome <= '0;
            agg_status <= '0;
            agg_codec_status <= '0;
            agg_bytes <= '0;
            protocol_fault <= 1'b0;
        end else begin
            if ((launch_fire && !launch_ready) || (expect_fire && !owner_expect) ||
                (retire_fire && !owner_retire) || bad_expect ||
                (owner_retire && checked_outcome == PROTOCOL_FAIL))
                protocol_fault <= 1'b1;

            case (state_r)
                IDLE: if (launch_fire) begin
                    tag_r <= launch_tag;
                    mask_r <= launch_cta_mask;
                    bytes_r <= launch_expected_bytes;
                    armed_r <= 1'b0;
                    poisoned_r <= 1'b0;
                    state_r <= OWNED;
                end
                OWNED: begin
                    if (bad_expect)
                        poisoned_r <= 1'b1;
                    else if (owner_expect && !poisoned_r)
                        armed_r <= 1'b1;
                    if (owner_retire) begin
                        // Never create recipient work from merely offered
                        // receiver data or an expect observed on this edge.
                        pending_r <= recipients;
                        agg_notified_mask <= recipients;
                        agg_outcome <= checked_outcome;
                        agg_status <= retire_status;
                        agg_codec_status <= retire_codec_status;
                        agg_bytes <= (checked_outcome == SUCCESS || checked_outcome == TRANSFER_FAIL)
                                  ? retire_bytes : '0;
                        state_r <= recipients == '0 ? AGGREGATE : DELIVER_CTA;
                    end
                end
                DELIVER_CTA: begin
                    pending_r <= after_cta;
                    if (after_cta == '0)
                        state_r <= AGGREGATE;
                end
                AGGREGATE: if (agg_ready)
                    state_r <= IDLE;
                default: state_r <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        agg_valid && !agg_ready |=> agg_valid &&
            $stable({agg_tag, agg_cta_mask, agg_notified_mask, agg_outcome,
                     agg_status, agg_codec_status, agg_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        agg_valid |-> (pending_r == '0 && cta_valid == '0));
    assert property (@(posedge clk) disable iff (reset)
        $rose(agg_valid) && agg_notified_mask != '0 |->
            $past(state_r == DELIVER_CTA && after_cta == '0));
    assert property (@(posedge clk) disable iff (reset)
        agg_valid && (agg_outcome == PREFLIGHT_FAIL || agg_outcome == PROTOCOL_FAIL)
            |-> agg_bytes == '0);
    assert property (@(posedge clk) disable iff (reset) protocol_fault |=> protocol_fault);
`endif
endmodule
