// SPDX-License-Identifier: Apache-2.0
//
// Observes the original stock AUTH ready/valid interface without creating
// another acceptance. Once that handshake occurs, later transfer addresses
// are carried from the booked slot, not the caller's live selector.
module VX_dxa_v2_cold_result_slot #(
    parameter bit ENABLE_SECOND_SLOT = 1'b0
) (
    input  wire clk,
    input  wire reset,
    input  wire auth_valid,
    input  wire auth_ready,
    input  wire [31:0] auth_epoch,
    input  wire secondary_slot,
    output wire [63:0] auth_base,
    output wire [63:0] auth_end,
    output wire slot_booked,
    output wire [31:0] booked_epoch,
    output wire [63:0] booked_base,
    output wire [63:0] booked_end,
    output wire protocol_fault
);
    localparam logic [63:0] FIRST = 64'h300, SECOND = 64'h340, SLOT_BYTES = 64'd64;
    wire select_second = ENABLE_SECOND_SLOT && secondary_slot;
    assign auth_base = select_second ? SECOND : FIRST;
    assign auth_end = auth_base + SLOT_BYTES;

    if (ENABLE_SECOND_SLOT) begin : g_select
        logic book_q, second_q, fault_q;
        logic [31:0] epoch_q;
        wire auth_pay = (auth_valid === 1'b1) && (auth_ready === 1'b1);
        function automatic bit known(input logic reduced_value);
            return (reduced_value === 1'b0) || (reduced_value === 1'b1);
        endfunction

        assign slot_booked = !reset && book_q;
        assign booked_epoch = slot_booked ? epoch_q : '0;
        assign booked_base = slot_booked ? (second_q ? SECOND : FIRST) : '0;
        assign booked_end = slot_booked ? booked_base + SLOT_BYTES : '0;
        assign protocol_fault = !reset && fault_q;

        always_ff @(posedge clk) begin
            if (reset) begin
                book_q <= 1'b0;
                second_q <= 1'b0;
                epoch_q <= '0;
                fault_q <= 1'b0;
            end else if (auth_pay) begin
                if (book_q || fault_q || !known(^{auth_epoch,secondary_slot}) || auth_epoch == 0) begin
                    // Retain old geometry if a later impossible duplicate
                    // payment is observed. Never relabel an active word.
                    fault_q <= 1'b1;
                end else begin
                    book_q <= 1'b1;
                    second_q <= secondary_slot;
                    epoch_q <= auth_epoch;
                end
            end
        end

`ifdef ASSERTIONS
        assert property (@(posedge clk) disable iff (reset)
            auth_valid && !auth_ready |=> auth_valid && $stable({auth_epoch,secondary_slot}));
        assert property (@(posedge clk) disable iff (reset)
            $rose(slot_booked) |-> $past(auth_pay && !book_q && !fault_q));
        assert property (@(posedge clk) disable iff (reset)
            slot_booked |=> slot_booked && $stable({booked_epoch,booked_base,booked_end}));
`endif
    end else begin : g_fixed
        wire unused_auth_history = &{1'b0,clk,reset,auth_valid,auth_ready,auth_epoch};
        assign slot_booked = 1'b0;
        assign booked_epoch = '0;
        assign booked_base = FIRST;
        assign booked_end = FIRST + SLOT_BYTES;
        assign protocol_fault = 1'b0;
    end
endmodule
