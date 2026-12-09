// SPDX-License-Identifier: Apache-2.0
//
// A paid cold LO128 then HI0 grants the warm writer exclusive ownership of
// the write channels. The cold master retains its independent read channels.
module VX_dxa_v2_b2_warm_axil_handoff (
    input wire clk,
    input wire reset,
    output wire warm_route,
    output wire protocol_fault,
    VX_cp_axil_s_if.slave cold,
    VX_cp_axil_s_if.slave warm,
    VX_cp_axil_s_if.master queue
);
    logic aw_booked_q, w_booked_q, cold_lo_q, warm_q, fault_q;
    logic [15:0] cold_addr_q;
    logic [31:0] cold_data_q;
    logic [3:0] cold_strb_q;

    wire live = (reset === 1'b0);
    wire cold_route = live && !warm_q;
    assign warm_route = live && warm_q;
    assign protocol_fault = live && fault_q;

    assign queue.awvalid = (cold_route && cold.awvalid) || (warm_route && warm.awvalid);
    assign queue.awaddr = warm_route ? warm.awaddr : cold.awaddr;
    assign queue.wvalid = (cold_route && cold.wvalid) || (warm_route && warm.wvalid);
    assign queue.wdata = warm_route ? warm.wdata : cold.wdata;
    assign queue.wstrb = warm_route ? warm.wstrb : cold.wstrb;
    assign queue.bready = (cold_route && cold.bready) || (warm_route && warm.bready);

    assign cold.awready = cold_route && queue.awready;
    assign cold.wready = cold_route && queue.wready;
    assign cold.bvalid = cold_route && queue.bvalid;
    assign cold.bresp = cold_route ? queue.bresp : '0;
    assign warm.awready = warm_route && queue.awready;
    assign warm.wready = warm_route && queue.wready;
    assign warm.bvalid = warm_route && queue.bvalid;
    assign warm.bresp = warm_route ? queue.bresp : '0;

    assign queue.arvalid = live && cold.arvalid;
    assign queue.araddr = cold.araddr;
    assign queue.rready = live && cold.rready;
    assign cold.arready = live && queue.arready;
    assign cold.rvalid = live && queue.rvalid;
    assign cold.rdata = queue.rdata;
    assign cold.rresp = queue.rresp;
    assign warm.arready = 1'b0;
    assign warm.rvalid = 1'b0;
    assign warm.rdata = '0;
    assign warm.rresp = '0;

    wire aw_take = cold_route && (cold.awvalid === 1'b1) && (queue.awready === 1'b1);
    wire w_take = cold_route && (cold.wvalid === 1'b1) && (queue.wready === 1'b1);
    wire b_visible = cold_route && (queue.bvalid !== 1'b0);
    wire b_take = cold_route && (queue.bvalid === 1'b1) && (cold.bready === 1'b1);
    wire collision = (aw_take && aw_booked_q) || (w_take && w_booked_q);
    wire unexpected_b = b_visible && (!aw_booked_q || !w_booked_q ||
                                      (queue.bvalid !== 1'b1) || !(((^queue.bresp) === 1'b0) || ((^queue.bresp) === 1'b1)));
    wire warm_read = warm_route && ((warm.arvalid !== 1'b0) || (warm.rready !== 1'b0));
    wire owns_b = b_take && aw_booked_q && w_booked_q && !collision;
    wire good_b = owns_b && (queue.bresp === 2'b00) && (cold_strb_q === 4'hf);
    wire lo = owns_b && (cold_addr_q === 16'h0120);
    wire hi = owns_b && (cold_addr_q === 16'h0124);
    wire exact_hi = hi && good_b && (cold_data_q === 32'd0) && cold_lo_q;
    wire cold_pay_handoff = exact_hi && !fault_q && !unexpected_b &&
                   (cold.awvalid === 1'b0) && (cold.wvalid === 1'b0);

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            {aw_booked_q,w_booked_q,cold_lo_q,warm_q,fault_q} <= '0;
            {cold_addr_q,cold_data_q,cold_strb_q} <= '0;
        end else if (live) begin
            if (collision || unexpected_b || warm_read || (exact_hi && !cold_pay_handoff))
                fault_q <= 1'b1;
            if (aw_take && !aw_booked_q) begin
                aw_booked_q <= 1'b1;
                cold_addr_q <= cold.awaddr;
            end
            if (w_take && !w_booked_q) begin
                w_booked_q <= 1'b1;
                cold_data_q <= cold.wdata;
                cold_strb_q <= cold.wstrb;
            end
            if (owns_b) begin
                aw_booked_q <= 1'b0;
                w_booked_q <= 1'b0;
                if (lo) cold_lo_q <= good_b && (cold_data_q === 32'd128);
                if (hi) cold_lo_q <= 1'b0;
            end
            if (cold_pay_handoff) warm_q <= 1'b1;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0) cold_pay_handoff |=> warm_route);
    assert property (@(posedge clk) disable iff (reset !== 1'b0) warm_route |=> warm_route);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        warm_route |-> !aw_booked_q && !w_booked_q && !cold.bvalid && !cold.awready && !cold.wready);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        !warm_route |-> !warm.awready && !warm.wready && !warm.bvalid);
`endif
endmodule
