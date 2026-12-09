// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"

// Dedicated write-only AXI-Lite master for the guarded QID0 transport.
// The composer owns scope authorization and LO/HI order. This owner books
// one decoded word, then separately reports the AW/W join and the paid B.
module VX_dxa_v2_b2_scoped_transport_axil_writer #(
    parameter bit ENABLE_WARM_FIXED_KINDS = 1'b0
) (
    input wire clk,
    input wire reset,

    input wire req_valid,
    output wire req_ready,
    input wire [2:0] req_kind,
    input wire req_pair, req_half_hi,
    input wire [31:0] req_scope_epoch,
    input wire [63:0] req_scope_base, req_scope_first, req_scope_last,

    output wire taken,
    output wire [2:0] taken_kind,
    output wire taken_pair, taken_half_hi,
    output wire [31:0] taken_scope_epoch,
    output wire [63:0] taken_scope_last,
    output wire result_valid,
    input wire result_ready,
    output wire [2:0] result_kind,
    output wire result_pair, result_half_hi,
    output wire [31:0] result_scope_epoch,
    output wire [63:0] result_scope_last,
    output wire [1:0] result_bresp,

    output wire idle,
    output wire protocol_fault,
    VX_cp_axil_s_if.master axil
);
    if ($bits(axil.awaddr) != 16 || $bits(axil.wdata) != 32
        || $bits(axil.wstrb) != 4) begin : g_bad_axil_geometry
        initial $fatal(1, "fixed descriptor transport requires stock AXI-Lite width");
    end

    typedef struct packed {
        logic defined_kind;
        logic [15:0] address;
        logic [31:0] data;
    } fixed_write_t;

    function automatic fixed_write_t decode(input logic [2:0] kind);
        case (kind)
            3'd0: return {1'b1, 16'h0110, 32'h0000_1000}; // Completion aperture LO
            3'd1: return {1'b1, 16'h0114, 32'd0};          // Completion aperture HI
            3'd2: return {1'b1, 16'h0000, 32'd1};          // Global enable, not reset
            3'd3: return {1'b1, 16'h011c, 32'd1};          // QID0 enable, not clear
            3'd4: return {1'b1, 16'h0120, 32'd128};        // Fixed two-entry tail LO
            3'd5: return {1'b1, 16'h0124, 32'd0};          // Tail HI atomically commits
            3'd6: return ENABLE_WARM_FIXED_KINDS
                ? {1'b1, 16'h0120, 32'd256} : '0;           // Fixed warm-page tail LO
            3'd7: return ENABLE_WARM_FIXED_KINDS
                ? {1'b1, 16'h0120, 32'd384} : '0;           // Fixed third-page tail LO
            default: return '0;
        endcase
    endfunction

    typedef enum logic [2:0] {EMPTY, BOOKED, SEND, WAIT_B, PARK} state_t;
    state_t state_q;
    logic [2:0] kind_q;
    logic aw_paid_q, w_paid_q, taken_q;
    logic fault_q, bad_b_q;
    logic pair_q, half_hi_q;
    logic [31:0] scope_epoch_q;
    logic [63:0] scope_last_q;
    fixed_write_t saved_q;
    wire pair_plan_valid;
    wire [15:0] pair_addr;
    wire [31:0] pair_data;
    wire [3:0] pair_strb;
    VX_dxa_v2_b2_qualified_tail_word_plan pair_plan (
        .scope_epoch(req_scope_epoch),.base_ticket(req_scope_base),.first_ticket(req_scope_first),
        .last_ticket(req_scope_last),.half_hi(req_half_hi),
        .plan_valid(pair_plan_valid),.word_addr(pair_addr),.word_data(pair_data),.word_strobe(pair_strb)
    );
    wire fixed_write_t decoded_legacy = decode(req_kind);
    wire fixed_write_t selected = (req_pair === 1'b1)
        ? fixed_write_t'{(pair_plan_valid === 1'b1) && (pair_strb === 4'hf),pair_addr,pair_data}
        : ((req_pair === 1'b0) ? decoded_legacy : '0);
    wire supported_kind = (selected.defined_kind === 1'b1);

    wire live = (reset === 1'b0);
    wire owned_b = state_q == WAIT_B && aw_paid_q && w_paid_q;
    wire exact_b = owned_b && (axil.bvalid === 1'b1)
        && (((^axil.bresp) === 1'b0) || ((^axil.bresp) === 1'b1));
    wire bad_b_now = (axil.bvalid !== 1'b0) && !exact_b;
    wire unexpected_read = (axil.rvalid !== 1'b0);
    wire raw_fault = bad_b_now || unexpected_read;
    wire fresh = live && state_q == EMPTY && !fault_q && !raw_fault;
    wire request_valid_known = (req_valid === 1'b0) || (req_valid === 1'b1);
    wire bad_req_now = fresh && (req_valid !== 1'b0)
        && (!request_valid_known || !supported_kind);

    assign req_ready = fresh && request_valid_known && supported_kind;
    wire book = req_ready && (req_valid === 1'b1);
    assign idle = fresh;
    assign protocol_fault = live && fault_q;

    // Registered first offer. Once exposed, neither half can be withdrawn
    // or retargeted by a later fault, even if only the other half has paid.
    wire send_offer = live && state_q == SEND && saved_q.defined_kind;
    assign axil.awvalid = send_offer && !aw_paid_q;
    assign axil.awaddr = axil.awvalid ? saved_q.address : '0;
    assign axil.wvalid = send_offer && !w_paid_q;
    assign axil.wdata = axil.wvalid ? saved_q.data : '0;
    assign axil.wstrb = axil.wvalid ? 4'hf : '0;
    wire aw_take = axil.awvalid && (axil.awready === 1'b1);
    wire w_take = axil.wvalid && (axil.wready === 1'b1);
    wire joined = state_q == SEND && (aw_paid_q || aw_take) && (w_paid_q || w_take);
    assign taken = live && taken_q;
    assign taken_kind = taken && !pair_q ? kind_q : '0;
    assign taken_pair = taken && pair_q;
    assign taken_half_hi = taken_pair && half_hi_q;
    assign taken_scope_epoch = taken_pair ? scope_epoch_q : '0;
    assign taken_scope_last = taken_pair ? scope_last_q : '0;

    // The stock slave registers B only after its own write commit. A bad or
    // premature head is sticky: this ID-less interface cannot identify a
    // replacement as authentic. An unrelated sticky fault cannot revoke an
    // already exposed, well-formed B. Stock supplies stability under stall.
    // Neither the AW/W join nor the taken notification pays this B.
    assign result_valid = live && exact_b && !bad_b_q && !taken_q;
    assign result_kind = result_valid && !pair_q ? kind_q : '0;
    assign result_pair = result_valid && pair_q;
    assign result_half_hi = result_pair && half_hi_q;
    assign result_scope_epoch = result_pair ? scope_epoch_q : '0;
    assign result_scope_last = result_pair ? scope_last_q : '0;
    assign result_bresp = result_valid ? axil.bresp : '0;
    assign axil.bready = result_valid && (result_ready === 1'b1);
    wire result_pay = axil.bready && (axil.bvalid === 1'b1);

    assign axil.arvalid = 1'b0;
    assign axil.araddr = '0;
    assign axil.rready = 1'b0;
    `UNUSED_VAR ({axil.arready, axil.rdata, axil.rresp})

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            state_q <= EMPTY;
            {kind_q, pair_q, half_hi_q, scope_epoch_q, scope_last_q, saved_q} <= '0;
            {aw_paid_q, w_paid_q, taken_q, fault_q, bad_b_q} <= '0;
        end else if (live) begin
            taken_q <= 1'b0;
            if (bad_b_now)
                bad_b_q <= 1'b1;
            if (raw_fault || bad_req_now)
                fault_q <= 1'b1;

            case (state_q)
                EMPTY: begin
                    if (raw_fault || bad_req_now) begin
                        state_q <= PARK;
                    end else if (book) begin
                        kind_q <= req_pair ? '0 : req_kind;
                        pair_q <= req_pair;
                        half_hi_q <= req_pair && req_half_hi;
                        scope_epoch_q <= req_pair ? req_scope_epoch : '0;
                        scope_last_q <= req_pair ? req_scope_last : '0;
                        saved_q <= selected;
                        aw_paid_q <= 1'b0;
                        w_paid_q <= 1'b0;
                        state_q <= BOOKED;
                    end
                end
                BOOKED: begin
                    // A bad head before first exposure affects no stock
                    // transaction. The failed book has no synthetic result.
                    state_q <= (fault_q || raw_fault) ? PARK : SEND;
                end
                SEND: begin
                    if (aw_take) aw_paid_q <= 1'b1;
                    if (w_take) w_paid_q <= 1'b1;
                    if (joined) begin
                        taken_q <= 1'b1;
                        state_q <= WAIT_B;
                    end
                end
                WAIT_B: begin
                    if (result_pay)
                        state_q <= (fault_q || raw_fault) ? PARK : EMPTY;
                end
                PARK: begin end
                default: begin
                    state_q <= PARK;
                    fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        axil.awvalid && axil.awready !== 1'b1 |=> axil.awvalid && $stable(axil.awaddr));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        axil.wvalid && axil.wready !== 1'b1 |=> axil.wvalid && $stable({axil.wdata, axil.wstrb}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        result_valid && result_ready !== 1'b1 |=>
        result_valid && $stable({result_kind, result_bresp, result_pair, result_half_hi,
                                   result_scope_epoch,result_scope_last}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        book |-> !aw_take && !w_take && !taken && !result_pay);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        taken |-> $past(joined) && !result_valid && !axil.bready);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        result_pay |-> owned_b && result_valid && result_ready === 1'b1);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        protocol_fault |=> protocol_fault);
`endif
endmodule
