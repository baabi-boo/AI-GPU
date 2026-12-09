// SPDX-License-Identifier: Apache-2.0

// Private AXI READ adapter for the unchanged LE128 descriptor fetcher.
// One accepted guard request owns one fixed full-line AXI read and its
// returned guard record. This block neither parses nor stages a descriptor.
// The binder provides exclusive immutable host storage for both reads; a
// fixed AXI ID does not prove an atomic host write or detect same-ID replay.
module VX_dxa_v2_b2_descriptor_axi_reader #(
    parameter logic [63:0] META_BASE = 64'h8000,
    parameter int GUARD_TAG_W = 8,
    parameter int AXI_ID_W = 8,
    parameter logic [AXI_ID_W-1:0] AXI_ID = '0
) (
    input  wire clk,
    input  wire reset,
    input  wire slot_valid,
    input  wire slot_select,

    input  wire guard_req_valid,
    output wire guard_req_ready,
    input  wire [1:0] guard_req_op,
    input  wire [24:0] guard_req_beat,
    input  wire [GUARD_TAG_W-1:0] guard_req_tag,
    input  wire [511:0] guard_req_data,
    input  wire [63:0] guard_req_strobe,

    output wire guard_rsp_valid,
    input  wire guard_rsp_ready,
    output wire [1:0] guard_rsp_op,
    output wire [GUARD_TAG_W-1:0] guard_rsp_tag,
    output wire [511:0] guard_rsp_data,
    output wire guard_rsp_corrected,
    output wire guard_rsp_error,

    output wire axi_arvalid,
    input  wire axi_arready,
    output wire [63:0] axi_araddr,
    output wire [AXI_ID_W-1:0] axi_arid,
    output wire [7:0] axi_arlen,
    output wire [2:0] axi_arsize,
    output wire [1:0] axi_arburst,

    input  wire axi_rvalid,
    output wire axi_rready,
    input  wire [AXI_ID_W-1:0] axi_rid,
    input  wire [511:0] axi_rdata,
    input  wire axi_rlast,
    input  wire [1:0] axi_rresp,

    output wire busy,
    output wire parked,
    output wire protocol_fault
);
    localparam logic [64:0] META_END = {1'b0, META_BASE} + 65'd256;
    localparam bit CONFIG_OK = GUARD_TAG_W > 0 && AXI_ID_W > 0
        && (META_BASE[6:0] === 7'd0) && ((META_END <= 65'h8000_0000) === 1'b1)
        && (((^AXI_ID) === 1'b0) || ((^AXI_ID) === 1'b1));
    localparam logic [24:0] META_FIRST_BEAT = 25'(META_BASE >> 6);
    localparam logic [1:0] READ = 2'd0, OKAY = 2'b00;
    if (!CONFIG_OK) begin : g_bad_config
        initial $fatal(1, "VX_dxa_v2_b2_descriptor_axi_reader: invalid aperture or ID geometry");
    end

    typedef enum logic [1:0] {IDLE, AR_OFFER, R_WAIT, GUARD_REPLY} state_t;
    state_t state_q;
    logic slot_booked_q, selected_q, upper_q, slot_done_q;
    logic protocol_q, r_rejected_q;
    logic [24:0] beat_q;
    logic [GUARD_TAG_W-1:0] tag_q;
    logic [511:0] data_q;
    logic error_q;

    function automatic bit known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction

    wire live = CONFIG_OK && (reset === 1'b0);
    wire slot_known = (slot_valid === 1'b1) && known(slot_select);
    wire same_slot = (slot_select === selected_q);
    wire selected = slot_booked_q ? selected_q : slot_select;
    wire [24:0] expected_beat = META_FIRST_BEAT + (selected ? 25'd2 : 25'd0) + 25'(upper_q);
    wire scope_open = slot_known && (!slot_booked_q || same_slot) && !slot_done_q;
    wire scope_lost = ((slot_valid !== 1'b0) && !slot_known) || (slot_booked_q
        && (((slot_valid === 1'b0) && !slot_done_q) || (slot_known && !same_slot)));
    wire req_shape = (guard_req_op === READ) && (guard_req_beat === expected_beat)
        && known(^guard_req_tag) && (guard_req_data === '0) && (guard_req_strobe === '0);
    wire bad_guard = (state_q == IDLE) && (guard_req_valid !== 1'b0)
        && ((guard_req_valid !== 1'b1) || !scope_open || !req_shape);

    // The full byte address is reconstructed only from an accepted,
    // already range-qualified native beat. The offer is never revoked.
    assign axi_arvalid = live && (state_q == AR_OFFER);
    assign axi_araddr = axi_arvalid ? {33'd0, beat_q, 6'd0} : '0;
    assign axi_arid = AXI_ID;
    assign axi_arlen = 8'd0;
    assign axi_arsize = 3'd6;
    assign axi_arburst = 2'b01;
    wire ar_take = axi_arvalid && (axi_arready === 1'b1);

    // A responder may present a correct R on the AR acceptance edge and
    // hold it until WAIT. It never transfers before registered AR debt.
    // READY depends only on that debt, not on any current AXI R input.
    // A malformed consumed bus beat does not pay the logical READ. A
    // rejected head never becomes eligible from later address/phase changes.
    wire reply_shape = (axi_rid === AXI_ID) && (axi_rlast === 1'b1) && known(^axi_rresp)
        && ((axi_rresp != OKAY) || known(^axi_rdata));
    wire bad_r = (axi_rvalid !== 1'b0)
        && ((axi_rvalid !== 1'b1) || !reply_shape || !((state_q == R_WAIT) || ar_take));
    assign axi_rready = live && (state_q == R_WAIT) && !r_rejected_q;
    wire r_pay = axi_rready && (axi_rvalid === 1'b1) && reply_shape;

    wire fault_now = scope_lost || bad_guard || bad_r;
    wire fault_active = protocol_q || fault_now;
    assign protocol_fault = live && fault_active;
    assign parked = protocol_fault;
    assign busy = live && ((state_q != IDLE) || slot_booked_q);

    assign guard_req_ready = live && (state_q == IDLE) && scope_open && req_shape && !fault_active;
    wire guard_take = guard_req_ready && (guard_req_valid === 1'b1);
    assign guard_rsp_valid = live && (state_q == GUARD_REPLY);
    assign guard_rsp_op = READ;
    assign guard_rsp_tag = guard_rsp_valid ? tag_q : '0;
    assign guard_rsp_data = guard_rsp_valid ? data_q : '0;
    // AXI has no correction bit. This is not evidence of clean media.
    assign guard_rsp_corrected = 1'b0;
    assign guard_rsp_error = guard_rsp_valid && error_q;
    wire guard_pay = guard_rsp_valid && (guard_rsp_ready === 1'b1);

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            {slot_booked_q, selected_q, upper_q, slot_done_q} <= '0;
            {protocol_q, r_rejected_q} <= '0;
            {beat_q, tag_q, data_q, error_q} <= '0;
        end else if (live) begin
            if (fault_now)
                protocol_q <= 1'b1;
            if (bad_r)
                r_rejected_q <= 1'b1;

            // A later job requires a sampled low after both guard replies
            // paid, or after a real matched read error paid. This only
            // delimits this reader; it does not retire a queued job.
            if (slot_booked_q && slot_done_q && (slot_valid === 1'b0) && !fault_active)
                {slot_booked_q, selected_q, upper_q, slot_done_q} <= '0;

            case (state_q)
                IDLE: begin
                    if (guard_take) begin
                        if (!slot_booked_q) begin
                            slot_booked_q <= 1'b1;
                            selected_q <= slot_select;
                        end
                        {beat_q, tag_q} <= {guard_req_beat, guard_req_tag};
                        state_q <= AR_OFFER;
                    end
                end
                AR_OFFER: begin
                    if (ar_take)
                        state_q <= R_WAIT;
                end
                R_WAIT: begin
                    if (r_pay) begin
                        data_q <= (axi_rresp == OKAY) ? axi_rdata : '0;
                        error_q <= (axi_rresp != OKAY);
                        state_q <= GUARD_REPLY;
                    end
                end
                GUARD_REPLY: begin
                    if (guard_pay) begin
                        if (error_q || upper_q)
                            slot_done_q <= 1'b1;
                        else
                            upper_q <= 1'b1;
                        state_q <= IDLE;
                    end
                end
                default: state_q <= IDLE;
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        guard_take |-> req_shape && scope_open && !fault_active && !ar_take && !r_pay);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        guard_take |=> axi_arvalid && (axi_araddr == $past({33'd0, guard_req_beat, 6'd0})));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        axi_arvalid && !ar_take |=> axi_arvalid
            && $stable({axi_araddr, axi_arid, axi_arlen, axi_arsize, axi_arburst}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        ar_take |-> !axi_rready && !r_pay);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        bad_r && (state_q == R_WAIT) |=> (state_q == R_WAIT)
            && !axi_rready && !guard_rsp_valid && protocol_fault);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        r_pay |=> guard_rsp_valid && (guard_rsp_tag == $past(tag_q))
            && (guard_rsp_error == $past(axi_rresp != OKAY)));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        guard_rsp_valid && !guard_pay |=> guard_rsp_valid
            && $stable({guard_rsp_op, guard_rsp_tag, guard_rsp_data, guard_rsp_corrected, guard_rsp_error}));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        guard_rsp_error |-> guard_rsp_data == '0 && !guard_rsp_corrected);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        (slot_done_q || protocol_q) |-> !guard_req_ready);
`endif
endmodule
