// SPDX-License-Identifier: Apache-2.0

// Attribute a real bank full-write pulse only when every actual accepted
// crossbar lane contributing to that bank agrees on one stock ST owner.
// It cannot create commits, and a merged or unattributed write still occurs
// normally at the bank; only its optional ownership witness is withheld.
module VX_tmem_full_write_origin_reduce #(
    parameter integer BANKS=32,
    parameter integer LANES=8,
    parameter integer TOKEN_WIDTH=8,
    localparam integer BANK_WIDTH=$clog2(BANKS)
) (
    input wire reset,
    input wire [BANKS-1:0] commit_valid,
    input wire [LANES-1:0] lane_accepted,
    input wire [LANES-1:0][BANK_WIDTH-1:0] lane_bank,
    input wire [LANES-1:0][7:0] lane_byte_enable,
    input wire [LANES-1:0] lane_stock_owner,
    input wire [LANES-1:0][TOKEN_WIDTH-1:0] lane_owner_token,
    output logic [BANKS-1:0] owner_valid,
    output logic [BANKS-1:0][TOKEN_WIDTH-1:0] owner_token,
    output logic [BANKS-1:0] owner_conflict
);
    if (BANKS<2 || LANES<1 || TOKEN_WIDTH<1) begin : g_bad_shape
        initial $fatal(1,"invalid full-write origin reduction geometry");
    end
    function automatic bit known(input logic value);
        return (value===1'b0) || (value===1'b1);
    endfunction

    always_comb begin
        owner_valid='0;
        owner_token='0;
        owner_conflict='0;
        for (int bank=0;bank<BANKS;++bank) begin
            logic won, conflict;
            logic [TOKEN_WIDTH-1:0] identity;
            won=1'b0;
            conflict=1'b0;
            identity='0;
            for (int lane=0;lane<LANES;++lane) begin
                // An unknown accepted lane or bank can belong to this
                // bank, so it blocks attribution rather than being ignored.
                // A compatible zero-mask lane can be paid by the xbar
                // but it contributes no write bytes.
                if ((lane_accepted[lane] !== 1'b0) && (lane_byte_enable[lane] !== 8'd0)) begin
                    if (!known(^lane_bank[lane]) || {1'b0,lane_bank[lane]} >= (BANK_WIDTH+1)'(BANKS))
                        conflict=1'b1;
                    else if (lane_bank[lane] === BANK_WIDTH'(bank)) begin
                        if (lane_accepted[lane] !== 1'b1 || !known(^lane_byte_enable[lane])
                            || lane_stock_owner[lane] !== 1'b1
                            || !known(^lane_owner_token[lane]))
                            conflict=1'b1;
                        else if (!won) begin
                            won=1'b1;
                            identity=lane_owner_token[lane];
                        end else if (lane_owner_token[lane] !== identity)
                            conflict=1'b1;
                    end
                end
            end
            if ((reset === 1'b0) && (commit_valid[bank] === 1'b1)) begin
                owner_valid[bank]=won && !conflict;
                owner_conflict[bank]=!won || conflict;
                owner_token[bank]=owner_valid[bank] ? identity : '0;
            end
        end
    end
endmodule
