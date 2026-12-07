// SPDX-License-Identifier: Apache-2.0
//
// A 64-byte beat protected by two alternating shortened RS(36,32)
// codewords. This is a logical, byte-symbol codec, not a claim about
// a DRAM device, a physical lane map, or Chipkill qualification.
//
// GF(256): x^8+x^4+x^3+x^2+1, primitive element 0x02.
// g(x) has four roots alpha^1 through alpha^4 and minimum distance 5.
// Correction mode repairs at most one byte symbol in EACH interleave;
// either interleave with two or three erroneous symbols is guaranteed
// to reject, not miscorrect, if neither has more than three errors.
// In detect-only mode, one through four errors per interleave are detected.
// No guarantee above those envelopes. A device failure fits only if an
// external physical interleaver keeps its affected symbols in the envelope.
//
// The wire layout is systematic and little-endian by byte: data bytes
// 0..63 first, then parity pairs p0_even, p0_odd, ..., p3_even, p3_odd.
// Interleave 0 contains bytes 0,2,...,70; interleave 1 contains 1,3,...,71.
// Within either interleave local symbol 0 is the coefficient of x^35.
// Despite its equal beat width, this encoding is incompatible with SECDED.
//
// Single transaction; synchronous reset cancels the work/response. Only
// ready/valid handshakes count. On failed decode no data OR scrub code is
// published. Otherwise rsp_code is the new or corrected systematic beat.
module VX_hbm3e_symbol_ecc (
    input  wire         clk,
    input  wire         reset,
    input  wire         req_valid,
    output wire         req_ready,
    input  wire         req_decode,
    input  wire         req_correct,
    input  wire [511:0] req_data,
    input  wire [575:0] req_code,
    output wire         rsp_valid,
    input  wire         rsp_ready,
    output wire [511:0] rsp_data,
    output wire [575:0] rsp_code,
    output wire         rsp_corrected,
    output wire         rsp_error,
    output wire [1:0]   rsp_corrected_lanes,
    output wire [1:0]   rsp_failed_lanes
);
    typedef enum logic [2:0] {
        IDLE, ENCODE, PACK_PARITY, SYNDROME, CHECK_SYNDROME, FIND_SYMBOL, RESPONSE
    } state_t;
    state_t state;

    reg repair_mode;
    reg [5:0] position;
    reg [575:0] codeword;
    reg [7:0] accum [0:1][0:3];
    reg [7:0] guess_s2 [0:1], guess_s3 [0:1], guess_s4 [0:1];
    reg [7:0] magnitude [0:1];
    reg [1:0] pending, repaired, failed;

    function automatic [7:0] xtime(input [7:0] a);
        xtime = {a[6:0], 1'b0} ^ (a[7] ? 8'h1d : 8'h00);
    endfunction

    function automatic [7:0] div_alpha(input [7:0] a);
        div_alpha = {1'b0, a[7:1]} ^ (a[0] ? 8'h8e : 8'h00);
    endfunction

    function automatic [7:0] mul(input [7:0] a, input [7:0] constant);
        reg [7:0] value, result;
        begin
            value = a;
            result = 0;
            for (integer i = 0; i < 8; ++i) begin
                if (constant[i])
                    result = result ^ value;
                value = xtime(value);
            end
            mul = result;
        end
    endfunction

    wire [15:0] pair = codeword[16 * position +: 16];
    wire [1:0] bad_syndrome, can_search, match_symbol;
    wire [1:0] next_pending = pending & ~match_symbol;
    wire [15:0] repair_pair;

    for (genvar lane = 0; lane < 2; ++lane) begin : g_candidate
        assign bad_syndrome[lane] = |{accum[lane][0], accum[lane][1],
                                      accum[lane][2], accum[lane][3]};
        // If the first syndrome is zero, a nonzero remaining syndrome
        // cannot be explained by one nonzero error symbol.
        assign can_search[lane] = bad_syndrome[lane] && repair_mode && (accum[lane][0] != 0);
        assign match_symbol[lane] = pending[lane] && (guess_s2[lane] == accum[lane][1])
                                                 && (guess_s3[lane] == accum[lane][2])
                                                 && (guess_s4[lane] == accum[lane][3]);
        assign repair_pair[8 * lane +: 8] = match_symbol[lane] ? magnitude[lane] : 8'd0;
    end

    assign req_ready = !reset && state == IDLE;
    assign rsp_valid = !reset && state == RESPONSE;
    assign rsp_failed_lanes = rsp_valid ? failed : 2'b00;
    assign rsp_error = |rsp_failed_lanes;
    assign rsp_corrected_lanes = rsp_valid && !rsp_error ? repaired : 2'b00;
    assign rsp_corrected = |rsp_corrected_lanes;
    assign rsp_code = rsp_valid && !rsp_error ? codeword : '0;
    assign rsp_data = rsp_code[511:0];

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            repair_mode <= 0;
            position <= 0;
            codeword <= 0;
            pending <= 0;
            repaired <= 0;
            failed <= 0;
            for (integer lane = 0; lane < 2; ++lane) begin
                for (integer j = 0; j < 4; ++j) accum[lane][j] <= 0;
                guess_s2[lane] <= 0;
                guess_s3[lane] <= 0;
                guess_s4[lane] <= 0;
                magnitude[lane] <= 0;
            end
        end else begin
            case (state)
                IDLE: if (req_valid && req_ready) begin
                    state <= req_decode ? SYNDROME : ENCODE;
                    repair_mode <= req_correct;
                    position <= 0;
                    codeword <= req_decode ? req_code : {64'b0, req_data};
                    pending <= 0;
                    repaired <= 0;
                    failed <= 0;
                    for (integer lane = 0; lane < 2; ++lane)
                        for (integer j = 0; j < 4; ++j) accum[lane][j] <= 0;
                end
                ENCODE: begin
                    // Remainder of x^4*D(x) / g(x). The generator's
                    // coefficients, high to low, are 01 1e d8 e7 74.
                    for (integer lane = 0; lane < 2; ++lane) begin
                        logic [7:0] feedback;
                        feedback = pair[8 * lane +: 8] ^ accum[lane][0];
                        accum[lane][0] <= accum[lane][1] ^ mul(feedback, 8'h1e);
                        accum[lane][1] <= accum[lane][2] ^ mul(feedback, 8'hd8);
                        accum[lane][2] <= accum[lane][3] ^ mul(feedback, 8'he7);
                        accum[lane][3] <= mul(feedback, 8'h74);
                    end
                    if (position == 31) state <= PACK_PARITY;
                    else position <= position + 1'b1;
                end
                PACK_PARITY: begin
                    for (integer j = 0; j < 4; ++j) begin
                        codeword[512 + 16*j +: 8] <= accum[0][j];
                        codeword[520 + 16*j +: 8] <= accum[1][j];
                    end
                    state <= RESPONSE;
                end
                SYNDROME: begin
                    for (integer lane = 0; lane < 2; ++lane) begin
                        accum[lane][0] <= mul(accum[lane][0], 8'h02) ^ pair[8 * lane +: 8];
                        accum[lane][1] <= mul(accum[lane][1], 8'h04) ^ pair[8 * lane +: 8];
                        accum[lane][2] <= mul(accum[lane][2], 8'h08) ^ pair[8 * lane +: 8];
                        accum[lane][3] <= mul(accum[lane][3], 8'h10) ^ pair[8 * lane +: 8];
                    end
                    if (position == 35) state <= CHECK_SYNDROME;
                    else position <= position + 1'b1;
                end
                CHECK_SYNDROME: begin
                    failed <= bad_syndrome & ~can_search;
                    pending <= can_search;
                    // Search in increasing polynomial degree, starting at
                    // local symbol 35 (degree zero). For e*X^j, using S1
                    // to predict S2, S3 and S4 proves the proposed correction
                    // removes all four syndromes, not just the ratio S2/S1.
                    for (integer lane = 0; lane < 2; ++lane) begin
                        guess_s2[lane] <= accum[lane][0];
                        guess_s3[lane] <= accum[lane][0];
                        guess_s4[lane] <= accum[lane][0];
                        magnitude[lane] <= accum[lane][0];
                    end
                    state <= (can_search != 0) ? FIND_SYMBOL : RESPONSE;
                end
                FIND_SYMBOL: begin
                    if (match_symbol != 0)
                        codeword[16 * position +: 16] <= pair ^ repair_pair;
                    repaired <= repaired | match_symbol;
                    pending <= next_pending;
                    if (position == 0 || next_pending == 0) begin
                        failed <= failed | next_pending;
                        state <= RESPONSE;
                    end else begin
                        position <= position - 1'b1;
                        for (integer lane = 0; lane < 2; ++lane) begin
                            guess_s2[lane] <= mul(guess_s2[lane], 8'h02);
                            guess_s3[lane] <= mul(guess_s3[lane], 8'h04);
                            guess_s4[lane] <= mul(guess_s4[lane], 8'h08);
                            magnitude[lane] <= div_alpha(magnitude[lane]);
                        end
                    end
                end
                RESPONSE: if (rsp_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        rsp_valid && !rsp_ready |=> rsp_valid &&
        $stable({rsp_data, rsp_code, rsp_corrected_lanes, rsp_failed_lanes}));
    assert property (@(posedge clk) disable iff (reset)
        rsp_error |-> !rsp_corrected && rsp_data == 0 && rsp_code == 0);
    assert property (@(posedge clk) disable iff (reset) state != IDLE |-> !req_ready);
    assert property (@(posedge clk) disable iff (reset)
        state == ENCODE |-> position < 32);
    assert property (@(posedge clk) disable iff (reset)
        (state == SYNDROME || state == FIND_SYMBOL) |-> position < 36);
`endif
endmodule
