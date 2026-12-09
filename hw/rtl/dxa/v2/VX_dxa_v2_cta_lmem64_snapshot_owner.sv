// SPDX-License-Identifier: Apache-2.0
//
// Optional one-shot snapshot of CTA0's 64-byte result at [0x03c, 0x07c).
// The binder owns the accepted descriptor/service receipt, exclusive LSU
// route, and coordinated reset. The start tuple is an identity, not a lease
// or a caller-chosen address. No equal-tag replay defense across reset.
module VX_dxa_v2_cta_lmem64_snapshot_owner (
    input  wire           clk,
    input  wire           reset,

    input  wire           start_valid,
    output wire           start_ready,
    input  wire [63:0]    start_ticket,
    input  wire [31:0]    start_epoch,
    input  wire [7:0]     start_tag,

    output wire           lsu_req_valid,
    input  wire           lsu_req_ready,
    output wire [6:0]     lsu_req_row,
    output wire [7:0]     lsu_req_tag,

    input  wire           lsu_rsp_valid,
    output wire           lsu_rsp_ready,
    input  wire [7:0]     lsu_rsp_tag,
    input  wire [3:0]     lsu_rsp_mask,
    input  wire [255:0]   lsu_rsp_data,

    output wire           result_valid,
    input  wire           result_ready,
    output wire           result_success,
    output wire [63:0]    result_ticket,
    output wire [31:0]    result_epoch,
    output wire [7:0]     result_tag,
    output wire [511:0]   result_data,
    output wire           protocol_fault
);
    typedef enum logic [2:0] {IDLE, OFFER, OWNED, HOLD, DONE, PARK} state_t;
    state_t state_q;
    logic [1:0] part_q;
    logic [63:0] ticket_q;
    logic [31:0] epoch_q;
    logic [7:0] tag_q;
    logic [511:0] snapshot_q;
    logic success_q, fault_q, refused_head_q;

    function automatic bit known_bit(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction

    wire live = (reset === 1'b0);
    wire start_known = known_bit(^{start_ticket, start_epoch, start_tag});
    wire [7:0] part_tag = 8'hd8 + 8'(part_q);
    wire rsp_shape = (lsu_rsp_tag === part_tag) && (lsu_rsp_mask === 4'hf)
                  && known_bit(^lsu_rsp_data);

    // A fresh or stalled offer is not yet a read debt. An untrusted head is
    // refused until VALID has actually gone low, not reclassified from
    // changed fields on a continuously held VALID. A broken source can
    // park indefinitely; we cannot fabricate a completion for it.
    assign lsu_rsp_ready = live && (state_q == OWNED) && !refused_head_q && rsp_shape;
    wire rsp_take = (lsu_rsp_valid === 1'b1) && lsu_rsp_ready;
    wire bad_rsp = live && (lsu_rsp_valid !== 1'b0)
                && ((lsu_rsp_valid !== 1'b1) || !lsu_rsp_ready);

    assign start_ready = live && (state_q == IDLE) && !fault_q && !bad_rsp && start_known;
    wire start_take = (start_valid === 1'b1) && start_ready;
    wire bad_start = live && (state_q == IDLE) && (start_valid !== 1'b0)
                  && ((start_valid !== 1'b1) || !start_known);

    // Never revoke an already offered request, including after poisoning.
    assign lsu_req_valid = live && (state_q == OFFER);
    assign lsu_req_row = lsu_req_valid ? (7'd1 + 7'(part_q)) : '0;
    assign lsu_req_tag = lsu_req_valid ? part_tag : '0;
    wire req_take = lsu_req_valid && (lsu_req_ready === 1'b1);
    wire bad_req = lsu_req_valid && !known_bit(lsu_req_ready);

    assign result_valid = live && (state_q == HOLD);
    assign result_success = result_valid && success_q;
    assign result_ticket = result_valid ? ticket_q : '0;
    assign result_epoch = result_valid ? epoch_q : '0;
    assign result_tag = result_valid ? tag_q : '0;
    assign result_data = result_success ? snapshot_q : '0;
    wire result_take = result_valid && (result_ready === 1'b1);
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            part_q <= '0;
            {ticket_q, epoch_q, tag_q, snapshot_q} <= '0;
            success_q <= 1'b0;
            fault_q <= 1'b0;
            refused_head_q <= 1'b0;
        end else if (live) begin
            if (bad_start || bad_req || bad_rsp)
                fault_q <= 1'b1;
            if (lsu_rsp_valid === 1'b0)
                refused_head_q <= 1'b0;
            else if (bad_rsp)
                refused_head_q <= 1'b1;

            case (state_q)
                IDLE: begin
                    if (bad_start || bad_rsp) begin
                        state_q <= PARK;
                    end else if (start_take) begin
                        {ticket_q, epoch_q, tag_q} <= {start_ticket, start_epoch, start_tag};
                        state_q <= OFFER;
                    end
                end
                OFFER: begin
                    if (req_take)
                        state_q <= OWNED;
                end
                OWNED: begin
                    if (rsp_take) begin
                        if (fault_q) begin
                            // Pay the genuine old row, but publish no prefix.
                            snapshot_q <= '0;
                            success_q <= 1'b0;
                            state_q <= HOLD;
                        end else begin
                            // Actual LSU row byte zero is data bits 7:0.
                            case (part_q)
                                2'd0: snapshot_q[31:0] <= lsu_rsp_data[255:224];
                                2'd1: snapshot_q[287:32] <= lsu_rsp_data;
                                2'd2: snapshot_q[511:288] <= lsu_rsp_data[223:0];
                                default: begin end
                            endcase
                            if (part_q == 2'd2) begin
                                success_q <= 1'b1;
                                state_q <= HOLD;
                            end else begin
                                part_q <= part_q + 2'd1;
                                state_q <= OFFER;
                            end
                        end
                    end
                end
                HOLD: begin
                    if (result_take)
                        state_q <= DONE;
                end
                DONE, PARK: begin end
                default: begin
                    state_q <= PARK;
                    fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (!live)
        lsu_req_valid && !req_take |=> lsu_req_valid && $stable({lsu_req_row, lsu_req_tag}));
    assert property (@(posedge clk) disable iff (!live)
        req_take |=> state_q == OWNED && $stable(part_q));
    assert property (@(posedge clk) disable iff (!live)
        state_q == OWNED && !rsp_take |=> state_q == OWNED && $stable(part_q));
    assert property (@(posedge clk) disable iff (!live)
        lsu_rsp_ready |-> state_q == OWNED && !refused_head_q && rsp_shape);
    assert property (@(posedge clk) disable iff (!live)
        refused_head_q |-> !lsu_rsp_ready);
    assert property (@(posedge clk) disable iff (!live)
        lsu_req_valid |-> part_q <= 2'd2 && !result_valid);
    assert property (@(posedge clk) disable iff (!live)
        $rose(result_valid) |-> $past(rsp_take));
    assert property (@(posedge clk) disable iff (!live)
        $rose(result_valid) && result_success |-> $past(rsp_take && part_q == 2'd2 && !fault_q));
    assert property (@(posedge clk) disable iff (!live)
        result_valid && !result_take |=> result_valid &&
            $stable({result_success, result_ticket, result_epoch, result_tag, result_data}));
    assert property (@(posedge clk) disable iff (!live)
        result_valid && !result_success |-> result_data == '0);
`endif
endmodule
