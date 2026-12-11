// SPDX-License-Identifier: Apache-2.0

// Observe the actual paid load-readback receipt before admitting a second
// compute. This owner does not infer success from parser or publication
// status, and does not create an export or result authorization.
module VX_dxa_v2_second_compute_admission (
    input wire clk, reset, independent_fault,
    input wire second_lease_live, second_import_published,
    input wire [31:0] confirmed_epoch, confirmed_prepare_id,
    input wire readback_take,
    input wire [31:0] readback_epoch, readback_prepare_id,
    input wire [7:0] readback_tag,
    input wire [1:0] readback_status, readback_stock_paid,
    input wire [127:0] retired_read_tag_classes,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch,
    input wire [7:0] cmd_desc_id,
    input wire stock_load_route_ready,
    input wire compute_ready,
    output wire compute_valid,
    output wire [31:0] compute_epoch,
    output wire [7:0] compute_desc_id,
    input wire abort_valid,
    output wire abort_ready,
    input wire [31:0] abort_epoch,
    input wire [7:0] abort_desc_id,
    output wire cancel_pending,
    output wire cancel_valid,
    input wire cancel_ready,
    output wire [31:0] cancel_epoch,
    output wire [7:0] cancel_desc_id,
    output wire readback_qualified,
    output wire protocol_fault
);
    typedef enum logic [2:0] { WAIT_READBACK, ARMED, OFFER, SPENT, CANCEL, CLOSED, PARK } phase_t;
    phase_t phase_q;
    logic [31:0] epoch_q, cookie_q;
    logic [127:0] retired_tags_q;
    logic fault_q;
    logic [7:0] desc_q;

    function automatic bit known(input logic reduced_value);
        return reduced_value===1'b0 || reduced_value===1'b1;
    endfunction
    wire live = reset===1'b0;
    wire lease_live = second_lease_live===1'b1 && second_import_published===1'b1;
    wire match_receipt = readback_take===1'b1 && phase_q==WAIT_READBACK && lease_live
        && known(^{readback_epoch,readback_prepare_id,readback_tag,readback_stock_paid,
                   confirmed_epoch,confirmed_prepare_id,retired_read_tag_classes})
        && confirmed_epoch!=32'd0 && confirmed_prepare_id!=32'd0
        && readback_epoch===confirmed_epoch && readback_prepare_id===confirmed_prepare_id
        && retired_read_tag_classes[readback_tag[6:0]]===1'b0;
    wire good_receipt = match_receipt && readback_status===2'd0 && readback_stock_paid===2'b11;
    wire typed_failure = match_receipt && readback_status===2'd1
        && (readback_stock_paid===2'b01 || readback_stock_paid===2'b11);
    wire owned_lease = lease_live && confirmed_epoch===epoch_q && confirmed_prepare_id===cookie_q;
    wire cmd_match = known(^{cmd_epoch,cmd_desc_id}) && cmd_epoch===epoch_q
        && retired_tags_q[cmd_desc_id[6:0]]===1'b0;

    // The 7-bit class includes both actual LD row tags (bit 7 selects
    // the second row). Capture the consumed readback's class as retired.
    wire fault_now = live && ((independent_fault!==1'b0)
        || (readback_take!==1'b0 && !good_receipt && !typed_failure)
        || ((phase_q==ARMED || phase_q==OFFER) && !owned_lease)
        || (phase_q==OFFER && stock_load_route_ready!==1'b1)
        || (phase_q==ARMED && cmd_valid!==1'b0 && (cmd_valid!==1'b1 || !cmd_match)));
    assign cmd_ready = live && !fault_q && !fault_now && phase_q==ARMED && cmd_match
        && (stock_load_route_ready===1'b1);
    wire cmd_take = cmd_ready && (cmd_valid===1'b1);
    // Internal atomic handoff: a queued exact identity is presented to the
    // native intake independently of VALID. The native READY does not inspect
    // VALID in this mode; a transfer is a pulse only on matching permission.
    // Consequently no stalled native command can become a second obligation.
    wire queued = live && phase_q==OFFER;
    assign abort_ready = queued && known(^{abort_epoch,abort_desc_id})
        && abort_epoch===epoch_q && abort_desc_id===desc_q;
    wire abort_take = abort_valid===1'b1 && abort_ready;
    assign cancel_pending = queued && (abort_take || fault_now || fault_q);
    assign compute_valid = queued && !cancel_pending
        && (stock_load_route_ready===1'b1) && (compute_ready===1'b1);
    assign compute_epoch = queued ? epoch_q : '0;
    assign compute_desc_id = queued ? desc_q : '0;
    assign readback_qualified = live && !fault_q && !fault_now && owned_lease
        && (phase_q==ARMED || phase_q==OFFER || phase_q==SPENT);
    // The earlier public intake remains booked even when no native work
    // started. Retire it on a separate immutable, exact cancel terminal.
    assign cancel_valid = live && phase_q==CANCEL;
    assign cancel_epoch = cancel_valid ? epoch_q : '0;
    assign cancel_desc_id = cancel_valid ? desc_q : '0;
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if(reset===1'b1) begin
            phase_q<=WAIT_READBACK;
            {epoch_q,cookie_q,retired_tags_q,desc_q,fault_q}<='0;
        end else if(live) begin
            if(fault_now) fault_q<=1'b1;
            if (phase_q==CANCEL) begin
                if (cancel_ready===1'b1) phase_q<=CLOSED;
            end else if(abort_take) begin
                phase_q<=CANCEL;
            end else if(fault_now || fault_q) begin
                if (phase_q==OFFER) phase_q<=CANCEL;
                else phase_q<=PARK;
                fault_q<=1'b1;
            end else begin
                case(phase_q)
                    WAIT_READBACK: if(good_receipt) begin
                        epoch_q<=readback_epoch;
                        cookie_q<=readback_prepare_id;
                        retired_tags_q<=retired_read_tag_classes | (128'b1 << readback_tag[6:0]);
                        phase_q<=ARMED;
                    end else if(typed_failure)
                        phase_q<=CLOSED;
                    ARMED: if(cmd_take) begin
                        desc_q<=cmd_desc_id;
                        phase_q<=OFFER;
                    end
                    OFFER: if(compute_valid) phase_q<=SPENT;
                    SPENT,CANCEL,CLOSED,PARK: begin end
                    default: begin phase_q<=PARK; fault_q<=1'b1; end
                endcase
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        compute_valid |-> readback_qualified && owned_lease && stock_load_route_ready && compute_ready);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        queued && !compute_valid && !fault_now |=> !queued || $stable({compute_epoch, compute_desc_id}));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        compute_valid |=> !cmd_ready && !compute_valid);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        cancel_valid && !(cancel_ready===1'b1) |=> cancel_valid && $stable({cancel_epoch, cancel_desc_id}));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        cancel_valid |-> !compute_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        protocol_fault |-> !compute_valid && !cmd_ready);
`endif
endmodule
