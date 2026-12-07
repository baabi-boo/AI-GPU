// SPDX-License-Identifier: Apache-2.0
//
// Extended Hamming (72,64). Code bits 0..70 have Hamming indices
// 1..71; bit 71 is the even parity across the first 71 bits.
// No validity claim is made for patterns with more than two flips.
module VX_hbm3e_secded (
    input  wire [63:0] data_in,
    output reg  [71:0] encoded,
    input  wire [71:0] code_in,
    output reg  [63:0] decoded,
    output reg  [71:0] corrected_code,
    output reg         corrected,
    output reg         uncorrectable
);
    function automatic bit is_parity(input integer position);
        is_parity = (position & (position - 1)) == 0;
    endfunction

    always_comb begin
        integer index;
        reg [6:0] parity;
        encoded = '0;
        parity = '0;
        index = 0;
        for (integer position = 1; position <= 71; position = position + 1) begin
            if (!is_parity(position)) begin
                encoded[position-1] = data_in[index];
                if (data_in[index])
                    parity = parity ^ 7'(position);
                index = index + 1;
            end
        end
        for (integer bit_index = 0; bit_index < 7; bit_index = bit_index + 1)
            encoded[(1 << bit_index)-1] = parity[bit_index];
        encoded[71] = ^encoded[70:0];
    end

    always_comb begin
        integer index;
        reg [6:0] syndrome;
        syndrome = '0;
        for (integer position = 1; position <= 71; position = position + 1)
            if (code_in[position-1])
                syndrome = syndrome ^ 7'(position);
        corrected_code = code_in;
        corrected = 0;
        uncorrectable = 0;
        if (^code_in) begin
            if (syndrome == 0) begin
                corrected_code[71] = ~code_in[71];
                corrected = 1;
            end else if (syndrome <= 7'd71) begin
                corrected_code[syndrome-1'b1] = ~code_in[syndrome-1'b1];
                corrected = 1;
            end else begin
                uncorrectable = 1;
            end
        end else if (syndrome != 0) begin
            uncorrectable = 1;
        end

        // Fail closed: a double error cannot produce a usable memory beat.
        decoded = '0;
        index = 0;
        for (integer position = 1; position <= 71; position = position + 1) begin
            if (!is_parity(position)) begin
                decoded[index] = corrected_code[position-1] && !uncorrectable;
                index = index + 1;
            end
        end
    end
endmodule
