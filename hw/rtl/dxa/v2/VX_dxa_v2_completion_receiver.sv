// SPDX-License-Identifier: Apache-2.0
//
// One DXA launch owner. The caller gates the engine's command acceptance
// with launch_ready and presents only the real acceptance as launch_fire.
// It does not issue memory requests, control a barrier or roll back writes.
module VX_dxa_v2_completion_receiver #(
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

    input wire expect_valid,
    output wire expect_ready,
    input wire [TAG_WIDTH-1:0] expect_tag,
    input wire [NUM_CTA-1:0] expect_cta_mask,
    input wire [COUNT_WIDTH-1:0] expect_bytes,

    input wire done_valid,
    output wire done_ready,
    input wire [TAG_WIDTH-1:0] done_tag,
    input wire [NUM_CTA-1:0] done_cta_mask,
    input wire [3:0] done_status,
    input wire [2:0] done_codec_status,
    input wire [NUM_CTA-1:0][COUNT_WIDTH-1:0] done_bytes,

    output wire retire_valid,
    input wire retire_ready,
    output logic [1:0] retire_outcome,
    output wire [TAG_WIDTH-1:0] retire_tag,
    output wire [NUM_CTA-1:0] retire_cta_mask,
    output logic [3:0] retire_status,
    output logic [2:0] retire_codec_status,
    output logic [NUM_CTA-1:0][COUNT_WIDTH-1:0] retire_bytes,
    output logic protocol_fault
);
    localparam logic [COUNT_WIDTH-1:0] LMEM_CAPACITY = COUNT_WIDTH'(1) << LMEM_ADDR_WIDTH;
    localparam logic [3:0] STATUS_OK = 4'd0;
    localparam logic [3:0] STATUS_BAD_DESC = 4'd1;
    localparam logic [3:0] STATUS_SOURCE_OVERFLOW = 4'd2;
    localparam logic [3:0] STATUS_DE_LENGTH = 4'd6;
    typedef enum logic [1:0] {IDLE, WAIT_ARM, ARMED, HELD} state_t;
    typedef enum logic [1:0] {
        SUCCESS = 2'd0, PREFLIGHT_FAIL = 2'd1, TRANSFER_FAIL = 2'd2, PROTOCOL_FAIL = 2'd3
    } result_t;

    state_t state_r;
    logic [TAG_WIDTH-1:0] tag_r;
    logic [NUM_CTA-1:0] mask_r;
    logic [COUNT_WIDTH-1:0] reserved_r;
    logic poisoned_r;
    result_t terminal_kind;

`ifndef SYNTHESIS
    initial begin
        if (NUM_CTA < 1 || TAG_WIDTH < 1 || LMEM_ADDR_WIDTH < 1 || LMEM_ADDR_WIDTH > 30)
            $fatal(1, "VX_dxa_v2_completion_receiver: unsupported geometry");
    end
`endif

    // A held retire keeps the launch slot busy, even though the engine can
    // be ready again. Expect/done are consumed when idle or held too, so a
    // stray message cannot remain parked to be taken by a later owner.
    // Tags alone do not identify a generation: this receiver cannot
    // distinguish a stale same-tag message from its new live owner.
    assign launch_ready = !reset && state_r == IDLE;
    assign expect_ready = !reset;
    assign done_ready = !reset;
    assign retire_valid = !reset && state_r == HELD;
    assign retire_tag = tag_r;
    assign retire_cta_mask = mask_r;

    wire owner_active = (state_r == WAIT_ARM || state_r == ARMED);
    wire arm_fire = expect_valid && expect_ready;
    wire terminal_fire = done_valid && done_ready;
    wire owner_arm = arm_fire && owner_active && expect_tag == tag_r;
    wire owner_terminal = terminal_fire && owner_active && done_tag == tag_r;
    wire arm_exact = expect_cta_mask == mask_r && expect_bytes == reserved_r &&
                     mask_r != '0 && reserved_r != '0 && reserved_r <= LMEM_CAPACITY;
    // A genuine engine cannot present its expect and done for one launch
    // on the same edge. A matched malformed/duplicate arm taints its owner
    // until that owner's terminal message, including on a coincident done.
    wire bad_arm = owner_arm && (state_r != WAIT_ARM || !arm_exact || owner_terminal);
    wire [NUM_CTA-1:0] bounded, complete;
    for (genvar q = 0; q < NUM_CTA; ++q) begin : g_counts
        assign bounded[q] = mask_r[q] ? (done_bytes[q] <= reserved_r) : (done_bytes[q] == '0);
        assign complete[q] = done_bytes[q] == (mask_r[q] ? reserved_r : '0);
    end

    always_comb begin
        terminal_kind = PROTOCOL_FAIL;
        if (!poisoned_r && !bad_arm && done_cta_mask == mask_r) begin
            if (state_r == WAIT_ARM) begin
                if (done_status == STATUS_BAD_DESC && done_codec_status == '0 && done_bytes == '0)
                    terminal_kind = PREFLIGHT_FAIL;
            end else if (state_r == ARMED && (&bounded)) begin
                if (done_status == STATUS_OK && done_codec_status == '0 && (&complete))
                    terminal_kind = SUCCESS;
                else if (done_status >= STATUS_SOURCE_OVERFLOW && done_status <= STATUS_DE_LENGTH)
                    terminal_kind = TRANSFER_FAIL;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r <= IDLE;
            tag_r <= '0;
            mask_r <= '0;
            reserved_r <= '0;
            poisoned_r <= 1'b0;
            retire_outcome <= SUCCESS;
            retire_status <= '0;
            retire_codec_status <= '0;
            retire_bytes <= '0;
            protocol_fault <= 1'b0;
        end else begin
            // A different tag is distinguishable stale traffic. Diagnose
            // it without overwriting or poisoning the current owner's work.
            if ((arm_fire && !owner_arm) || (terminal_fire && !owner_terminal) ||
                (launch_fire && !launch_ready) || bad_arm ||
                (owner_terminal && terminal_kind == PROTOCOL_FAIL))
                protocol_fault <= 1'b1;
            case (state_r)
                IDLE: if (launch_fire) begin
                    tag_r <= launch_tag;
                    mask_r <= launch_cta_mask;
                    reserved_r <= launch_expected_bytes;
                    poisoned_r <= 1'b0;
                    state_r <= WAIT_ARM;
                end
                WAIT_ARM, ARMED: begin
                    if (bad_arm)
                        poisoned_r <= 1'b1;
                    if (owner_terminal) begin
                        retire_outcome <= terminal_kind;
                        // These two fields are raw diagnostics. Only the
                        // typed outcome authorizes delivery of any bytes.
                        retire_status <= done_status;
                        retire_codec_status <= done_codec_status;
                        retire_bytes <= (terminal_kind == SUCCESS || terminal_kind == TRANSFER_FAIL)
                                     ? done_bytes : '0;
                        state_r <= HELD;
                    end else if (owner_arm && !bad_arm && !poisoned_r) begin
                        state_r <= ARMED;
                    end
                end
                HELD: if (retire_ready)
                    state_r <= IDLE;
                default: state_r <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        retire_valid && !retire_ready |=> retire_valid &&
            $stable({retire_outcome, retire_tag, retire_cta_mask,
                     retire_status, retire_codec_status, retire_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(retire_valid) |-> $past(owner_terminal));
    assert property (@(posedge clk) disable iff (reset)
        retire_valid && (retire_outcome == PREFLIGHT_FAIL || retire_outcome == PROTOCOL_FAIL)
            |-> retire_bytes == '0);
    assert property (@(posedge clk) disable iff (reset) protocol_fault |=> protocol_fault);
`endif
endmodule
