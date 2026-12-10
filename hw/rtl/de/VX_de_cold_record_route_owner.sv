// SPDX-License-Identifier: Apache-2.0
//
// One-shot cold record codec ownership. Invalid descriptors retire locally
// and cannot request either producer. An actual accepted descriptor keeps
// that producer's response path until its own payment; an unrelated head
// diagnoses a protocol problem but cannot take the older owner's READY.
module VX_de_cold_record_route_owner #(
    parameter bit ALLOW_REUSE = 1'b0
) (
    input  wire clk,
    input  wire reset,
    input  wire cmd_valid,
    output wire cmd_ready,
    input  wire [1:0] cmd_codec,
    input  wire cmd_crc_present,

    output wire gzip_cmd_valid,
    input  wire gzip_cmd_ready,
    output wire raw_cmd_valid,
    input  wire raw_cmd_ready,
    output wire raw_cmd_snappy,

    input  wire gzip_result_valid,
    output wire gzip_result_ready,
    input  wire raw_result_valid,
    output wire raw_result_ready,

    output wire result_valid,
    input  wire result_ready,
    output wire [1:0] result_codec,
    output wire result_rejected,
    output wire owner_gzip,
    output wire owner_raw,
    output wire protocol_fault,
    input wire cmd_budget_ok,
    input wire rearm
);
    localparam logic [1:0] GZIP=2'd0, LZ4=2'd1, SNAPPY=2'd2;
    typedef enum logic [2:0] {IDLE, OWN_GZIP, OWN_RAW, REJECT, DONE} phase_t;
    phase_t phase_q;
    logic [1:0] codec_q;
    logic fault_q;

    function automatic bit known(input logic reduced_value);
        return (reduced_value === 1'b0) || (reduced_value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire budget_ok = !ALLOW_REUSE || (cmd_budget_ok === 1'b1);
    wire legal_gzip = budget_ok && (cmd_codec === GZIP) && (cmd_crc_present === 1'b0);
    wire legal_raw = budget_ok && ((cmd_codec === LZ4) || (cmd_codec === SNAPPY)) && (cmd_crc_present === 1'b1);
    wire foreign_head = live && (((gzip_result_valid !== 1'b0) && phase_q != OWN_GZIP) ||
                                 ((raw_result_valid !== 1'b0) && phase_q != OWN_RAW));
    wire admit = live && phase_q == IDLE && !fault_q && !foreign_head;
    assign gzip_cmd_valid = admit && legal_gzip && (cmd_valid === 1'b1);
    assign raw_cmd_valid = admit && legal_raw && (cmd_valid === 1'b1);
    // The child validates this field to form READY. Keep it independent of VALID.
    assign raw_cmd_snappy = (cmd_codec === SNAPPY);
    assign cmd_ready = admit &&
        ((legal_gzip && (gzip_cmd_ready === 1'b1)) ||
         (legal_raw && (raw_cmd_ready === 1'b1)) || (!legal_gzip && !legal_raw));
    wire cmd_pay = cmd_ready && (cmd_valid === 1'b1);

    assign owner_gzip = live && phase_q == OWN_GZIP;
    assign owner_raw = live && phase_q == OWN_RAW;
    assign result_rejected = live && phase_q == REJECT;
    assign gzip_result_ready = owner_gzip && (result_ready === 1'b1);
    assign raw_result_ready = owner_raw && (result_ready === 1'b1);
    assign result_valid = result_rejected ||
        (owner_gzip && (gzip_result_valid === 1'b1)) ||
        (owner_raw && (raw_result_valid === 1'b1));
    assign result_codec = result_valid ? codec_q : '0;
    assign protocol_fault = live && fault_q;
    wire result_pay = result_valid && (result_ready === 1'b1);

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= IDLE;
            codec_q <= '0;
            fault_q <= 1'b0;
        end else begin
            if (foreign_head)
                fault_q <= 1'b1;
            if (cmd_pay) begin
                codec_q <= known(^cmd_codec) ? cmd_codec : 2'd3;
                if (legal_gzip) phase_q <= OWN_GZIP;
                else if (legal_raw) phase_q <= OWN_RAW;
                else phase_q <= REJECT;
            end else if (result_pay) begin
                phase_q <= DONE;
            end else if (ALLOW_REUSE && live && phase_q == DONE &&
                         (rearm === 1'b1) && !fault_q && !foreign_head) begin
                phase_q <= IDLE;
                codec_q <= '0;
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        !(gzip_cmd_valid && raw_cmd_valid) && !(gzip_result_ready && raw_result_ready));
    assert property (@(posedge clk) disable iff (reset)
        result_valid && !result_ready |=> result_valid && $stable({result_codec,result_rejected}));
    assert property (@(posedge clk) disable iff (reset)
        result_pay |=> !result_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset)
        result_rejected |-> !gzip_result_ready && !raw_result_ready);
`endif
endmodule
