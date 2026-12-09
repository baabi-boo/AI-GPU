// SPDX-License-Identifier: Apache-2.0
//
// Optional, one-shot egress ownership for a pre-authorized result.
// The three observed payments must be distinct and in order. This leaf
// does not issue memory requests, authorize a close, or backpressure a
// stock report. The released payload is the actual owned READ response.
module VX_dxa_v2_paid_result_latch #(
    parameter integer DESC_BITS = 8,
    parameter integer DST_BITS = 64,
    parameter integer DATA_BITS = 512
) (
    input  wire clk,
    input  wire reset,
    input  wire independent_fault,
    input  wire read_pay,
    input  wire read_clean_match,
    input  wire [31:0] read_epoch,
    input  wire [DESC_BITS-1:0] read_desc,
    input  wire [7:0] read_export_tag, read_verify_tag,
    input  wire [DST_BITS-1:0] read_dst,
    input  wire [DATA_BITS-1:0] read_payload,

    input  wire report_pay,
    input  wire report_clean_match,
    input  wire [31:0] report_epoch,
    input  wire [DESC_BITS-1:0] report_desc,
    input  wire [7:0] report_export_tag, report_verify_tag,
    input  wire [DST_BITS-1:0] report_dst,

    input  wire close_pay,
    input  wire close_revoked,
    input  wire [31:0] close_epoch,
    input  wire [DST_BITS-1:0] close_dst,

    output wire result_valid,
    input  wire result_ready,
    output wire [31:0] result_epoch,
    output wire [DESC_BITS-1:0] result_desc,
    output wire [7:0] result_export_tag, result_verify_tag,
    output wire [DST_BITS-1:0] result_dst,
    output wire [DATA_BITS-1:0] result_payload,
    output wire protocol_fault
);
    typedef enum logic [2:0] {IDLE, REPORT, CLOSE, HOLD, DONE, DENIED, FAULT} state_t;
    state_t state_q;
    logic [31:0] epoch_q;
    logic [DESC_BITS-1:0] desc_q;
    logic [7:0] export_tag_q, verify_tag_q;
    logic [DST_BITS-1:0] dst_q;
    logic [DATA_BITS-1:0] payload_q;
    logic late_fault_q;

    function automatic bit known(input logic reduced_value);
        return (reduced_value === 1'b0) || (reduced_value === 1'b1);
    endfunction

    wire events_collide = (read_pay && report_pay) || (read_pay && close_pay) || (report_pay && close_pay);
    // A clean report requires a recorded actual READ. A genuine failed
    // verifier can instead terminate before its guard ever supplied one.
    wire early_failed_report = report_pay && state_q == IDLE && (report_clean_match === 1'b0);
    wire invalid_order = events_collide
        || (read_pay && state_q != IDLE)
        || (report_pay && state_q != REPORT && state_q != DENIED && !early_failed_report)
        || (close_pay && state_q != CLOSE && state_q != DENIED);
    wire read_known = known(^{read_epoch,read_desc,read_export_tag,read_verify_tag,read_dst,read_payload});
    wire report_owned = (report_epoch === epoch_q) && (report_desc === desc_q)
        && (report_export_tag === export_tag_q) && (report_verify_tag === verify_tag_q)
        && (report_dst === dst_q);
    wire close_owned = (close_epoch === epoch_q) && (close_dst === dst_q);
    wire late_state = state_q == HOLD || state_q == DONE;
    wire fault_now = (independent_fault !== 1'b0) || invalid_order;

    assign protocol_fault = !reset && (state_q == FAULT || late_fault_q);
    assign result_valid = !reset && state_q == HOLD;
    assign result_epoch = result_valid ? epoch_q : '0;
    assign result_desc = result_valid ? desc_q : '0;
    assign result_export_tag = result_valid ? export_tag_q : '0;
    assign result_verify_tag = result_valid ? verify_tag_q : '0;
    assign result_dst = result_valid ? dst_q : '0;
    assign result_payload = result_valid ? payload_q : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            {epoch_q, desc_q, export_tag_q, verify_tag_q, dst_q, payload_q} <= '0;
            late_fault_q <= 1'b0;
        end else if (late_state) begin
            // The authenticated result is already public. Preserve a held
            // VALID and exact payload even if a later diagnostic arrives.
            if (fault_now)
                late_fault_q <= 1'b1;
            if (result_valid && result_ready) begin
                state_q <= DONE;
                payload_q <= '0;
            end
        end else if (fault_now) begin
            state_q <= FAULT;
            payload_q <= '0;
        end else begin
            case (state_q)
                IDLE: if (read_pay) begin
                    if (read_clean_match === 1'b1) begin
                        if (read_known && read_epoch != 0) begin
                            {epoch_q, desc_q, export_tag_q, verify_tag_q, dst_q, payload_q}
                                <= {read_epoch, read_desc, read_export_tag, read_verify_tag, read_dst, read_payload};
                            state_q <= REPORT;
                        end else begin
                            state_q <= FAULT;
                        end
                    end else begin
                        state_q <= DENIED;
                    end
                end else if (early_failed_report) begin
                    state_q <= DENIED;
                end
                REPORT: if (report_pay) begin
                    if (!report_owned) begin
                        payload_q <= '0;
                        state_q <= FAULT;
                    end else if (report_clean_match === 1'b1) begin
                        state_q <= CLOSE;
                    end else begin
                        payload_q <= '0;
                        state_q <= DENIED;
                    end
                end
                CLOSE: if (close_pay) begin
                    if (close_owned && (close_revoked === 1'b1)) begin
                        state_q <= HOLD;
                    end else begin
                        payload_q <= '0;
                        state_q <= FAULT;
                    end
                end
                DENIED, FAULT: begin end
                default: begin
                    state_q <= FAULT;
                    payload_q <= '0;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_ready |=>
            result_valid &&
            $stable({result_epoch,result_desc,result_export_tag,result_verify_tag,result_dst,result_payload}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(result_valid) |-> $past(close_pay && close_revoked && close_owned && state_q == CLOSE && !fault_now));
    assert property (@(posedge clk) disable iff (reset)
        result_valid && result_ready |=> !result_valid);
`endif
endmodule
