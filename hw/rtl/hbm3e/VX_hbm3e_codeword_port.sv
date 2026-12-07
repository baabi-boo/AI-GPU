// SPDX-License-Identifier: Apache-2.0
//
// One tagged encode or correcting-decode transaction. No memory command,
// physical commit, format detection, or implicit writeback is implemented.
// ECC_FORMAT is the static on-media contract, not request metadata. The
// two 576-bit layouts at DATA_BITS=512 are deliberately incompatible.
module VX_hbm3e_codeword_port #(
    parameter integer ECC_FORMAT = 0,
    parameter integer DATA_BITS = 512,
    parameter integer TAG_BITS = 8,
    localparam integer CODE_BITS = (DATA_BITS / 64) * 72
) (
    input  wire                  clk,
    input  wire                  reset,
    output wire [1:0]            storage_format,

    input  wire                  req_valid,
    output wire                  req_ready,
    input  wire                  req_decode,
    input  wire [TAG_BITS-1:0]   req_tag,
    input  wire [DATA_BITS-1:0]  req_data,
    input  wire [CODE_BITS-1:0]  req_code,

    output wire                  rsp_valid,
    input  wire                  rsp_ready,
    output wire                  rsp_decode,
    output wire [TAG_BITS-1:0]   rsp_tag,
    output wire [DATA_BITS-1:0]  rsp_data,
    output wire [CODE_BITS-1:0]  rsp_code,
    output wire                  rsp_corrected,
    output wire                  rsp_error
);
    localparam integer SECDED_72_64_V1 = 0, SYMBOL_RS_36_32X2_V1 = 1;
    localparam bit USE_SECDED = ECC_FORMAT == SECDED_72_64_V1
                             && DATA_BITS >= 64 && DATA_BITS % 64 == 0 && TAG_BITS >= 1;
    localparam bit USE_SYMBOL = ECC_FORMAT == SYMBOL_RS_36_32X2_V1 && DATA_BITS == 512 && TAG_BITS >= 1;
    assign storage_format = USE_SECDED ? 2'd0 : USE_SYMBOL ? 2'd1 : 2'd3;

    wire codec_ready, result_valid, result_corrected, result_error;
    wire [DATA_BITS-1:0] result_data;
    wire [CODE_BITS-1:0] result_code;
    reg [TAG_BITS-1:0] accepted_tag;
    reg accepted_decode;

    assign req_ready = !reset && codec_ready;
    wire accept_request = req_valid && req_ready;
    assign rsp_valid = !reset && result_valid;
    assign rsp_tag = rsp_valid ? accepted_tag : '0;
    assign rsp_decode = rsp_valid && accepted_decode;
    assign rsp_error = rsp_valid && result_error;
    assign rsp_corrected = rsp_decode && !rsp_error && result_corrected;
    assign rsp_data = rsp_valid && !rsp_error ? result_data : '0;
    assign rsp_code = rsp_valid && !rsp_error ? result_code : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            accepted_tag <= '0;
            accepted_decode <= 0;
        end else if (accept_request) begin
            accepted_tag <= req_tag;
            accepted_decode <= req_decode;
        end
    end

    if (USE_SECDED) begin : g_secded
        localparam integer LANES = DATA_BITS / 64;
        wire [CODE_BITS-1:0] encoded, corrected_code;
        wire [DATA_BITS-1:0] decoded;
        wire [LANES-1:0] lane_corrected, lane_error;
        reg full, corrected_q, error_q;
        reg [DATA_BITS-1:0] data_q;
        reg [CODE_BITS-1:0] code_q;

        for (genvar lane = 0; lane < LANES; ++lane) begin : g_lane
            VX_hbm3e_secded u_lane (
                .data_in(req_data[lane*64 +: 64]), .encoded(encoded[lane*72 +: 72]),
                .code_in(req_code[lane*72 +: 72]), .decoded(decoded[lane*64 +: 64]),
                .corrected_code(corrected_code[lane*72 +: 72]),
                .corrected(lane_corrected[lane]), .uncorrectable(lane_error[lane])
            );
        end

        assign codec_ready = !full;
        assign result_valid = full;
        assign result_data = data_q;
        assign result_code = code_q;
        assign result_corrected = corrected_q;
        assign result_error = error_q;

        always_ff @(posedge clk) begin
            if (reset) begin
                full <= 0;
                corrected_q <= 0;
                error_q <= 0;
                data_q <= '0;
                code_q <= '0;
            end else if (accept_request) begin
                full <= 1;
                corrected_q <= req_decode && (|lane_corrected);
                error_q <= req_decode && (|lane_error);
                data_q <= req_decode ? decoded : req_data;
                code_q <= req_decode ? corrected_code : encoded;
            end else if (full && rsp_ready) begin
                full <= 0;
            end
        end
    end else if (USE_SYMBOL) begin : g_symbol
        wire [1:0] unused_corrected_lanes, unused_failed_lanes;
        VX_hbm3e_symbol_ecc u_symbol (
            .clk, .reset, .req_valid, .req_ready(codec_ready), .req_decode, .req_correct(1'b1),
            .req_data, .req_code, .rsp_valid(result_valid), .rsp_ready, .rsp_data(result_data),
            .rsp_code(result_code), .rsp_corrected(result_corrected), .rsp_error(result_error),
            .rsp_corrected_lanes(unused_corrected_lanes), .rsp_failed_lanes(unused_failed_lanes)
        );
    end else begin : g_unsupported
        // Never substitute another format, even if assertions were disabled.
        assign codec_ready = 0;
        assign result_valid = 0;
        assign result_corrected = 0;
        assign result_error = 0;
        assign result_data = '0;
        assign result_code = '0;
`ifndef SYNTHESIS
        initial $fatal(1, "unsupported HBM codeword format or geometry");
`endif
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid
        && $stable({rsp_decode, rsp_tag, rsp_data, rsp_code, rsp_corrected, rsp_error}));
    assert property (@(posedge clk) disable iff (reset) accept_request |=> !req_ready);
    assert property (@(posedge clk) disable iff (reset) rsp_valid |-> !req_ready);
    assert property (@(posedge clk) disable iff (reset)
        rsp_error |-> rsp_decode && !rsp_corrected && rsp_data == 0 && rsp_code == 0);
`endif
endmodule
