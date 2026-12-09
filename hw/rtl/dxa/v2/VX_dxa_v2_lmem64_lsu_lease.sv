// SPDX-License-Identifier: Apache-2.0
//
// Exclusive CTA0 LSU handoff for the compounded profile. The diagnostic
// host side is restricted to one registered native READ obligation. A
// fresh snapshot lease never strands a held host offer or its reply.
module VX_dxa_v2_lmem64_lsu_lease (
    input wire clk,
    input wire reset,
    input wire acquire_valid,
    output wire acquire_ready,
    output wire snapshot_start_valid,
    input wire snapshot_start_ready,
    input wire snapshot_result_paid,
    output wire snapshot_owns,

    input wire host_req_valid,
    input wire host_native_ready,
    input wire host_response_paid,
    output wire host_request_open,
    output wire host_response_owned,
    output wire protocol_fault
);
    logic lease_q, host_offer_q, host_debt_q, fault_q;

    wire live = reset === 1'b0;
    wire book_open = live && !lease_q && !host_offer_q && !host_debt_q && !fault_q;
    assign snapshot_start_valid = book_open && (acquire_valid === 1'b1);
    assign acquire_ready = book_open && (snapshot_start_ready === 1'b1);
    wire booked = snapshot_start_valid && acquire_ready;

    // A new incoming lease wins against a new host request. An offer
    // already visible to the LSU keeps its route until native acceptance.
    assign host_request_open = live && !lease_q && !host_debt_q
        && (host_offer_q || (!fault_q && acquire_valid === 1'b0));
    wire host_offer = host_request_open && (host_req_valid === 1'b1);
    wire host_take = host_offer && (host_native_ready === 1'b1);

    assign host_response_owned = live && !lease_q && host_debt_q;
    assign snapshot_owns = live && lease_q;
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            lease_q <= 1'b0;
            host_offer_q <= 1'b0;
            host_debt_q <= 1'b0;
            fault_q <= 1'b0;
        end else begin
            if (booked) lease_q <= 1'b1;
            if (snapshot_result_paid === 1'b1) begin
                if (lease_q) lease_q <= 1'b0;
                else fault_q <= 1'b1;
            end

            if (host_offer && !host_take) host_offer_q <= 1'b1;
            if (host_take) begin
                host_offer_q <= 1'b0;
                host_debt_q <= 1'b1;
            end
            if (host_offer_q && host_req_valid !== 1'b1) fault_q <= 1'b1;
            if (host_response_paid === 1'b1) begin
                if (host_response_owned) host_debt_q <= 1'b0;
                else fault_q <= 1'b1;
            end
            if (!((acquire_valid === 1'b0) || (acquire_valid === 1'b1))) fault_q <= 1'b1;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        snapshot_owns |-> !host_offer_q && !host_response_owned && !host_request_open);
    assert property (@(posedge clk) disable iff (reset)
        booked |-> !host_take && !host_response_owned && !host_offer_q);
`endif
endmodule
