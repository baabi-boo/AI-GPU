// SPDX-License-Identifier: Apache-2.0

// Inspect two actual stock LD terminals after a paid second-import receipt.
// Publication is not a substitute for either response. The returned rows
// are application data, not an independently validated expected value.
module VX_dxa_v2_second_import_readback_owner
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
(
    input wire clk, reset,
    input wire independent_fault, allocation_live,
    input wire second_import_take,
    input wire [31:0] import_epoch, confirmed_epoch, confirmed_prepare_id,
    input wire [1:0] import_status, import_tmem_paid,
    input wire [1:0][7:0] import_write_mask,
    input wire second_published,
    input wire [127:0] retired_read_tag_classes,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch, cmd_prepare_id,
    input wire [7:0] cmd_read_tag,

    output wire ld_valid,
    input wire ld_ready,
    output tile_load_t ld,
    input wire ld_rsp_valid,
    output wire ld_rsp_ready,
    input tile_load_rsp_t ld_rsp,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_epoch, rsp_prepare_id,
    output wire [7:0] rsp_tag,
    output wire [1:0] rsp_status, rsp_paid, rsp_corrected,
    output wire [1023:0] rsp_rows,
    output wire protocol_fault
);
    localparam logic [1:0] READ_OK=2'd0, READ_FAILED=2'd1, PROTOCOL_FAILED=2'd2;
    localparam logic [4:0] WARP=5'd2;
    typedef enum logic [2:0] { WAIT_IMPORT, READY, OFFER, WAIT_LD, REPORT, DONE, PARK } phase_t;
    phase_t phase_q;
    logic [31:0] epoch_q, prepare_q;
    logic [7:0] tag_q;
    logic [127:0] retired_tags_q;
    logic bank_q, fault_q, refused_q, offer_held_q;
    logic [1:0] paid_q, corrected_q, status_q;
    logic [1023:0] rows_q;

    function automatic bit known(input logic reduced_value);
        return reduced_value === 1'b0 || reduced_value === 1'b1;
    endfunction

    wire live = reset === 1'b0;
    wire receipt = (second_import_take === 1'b1) && phase_q == WAIT_IMPORT
        && known(^{import_epoch,confirmed_epoch,confirmed_prepare_id,retired_read_tag_classes})
        && import_epoch!=0 && import_epoch===confirmed_epoch && confirmed_prepare_id!=0
        && (allocation_live===1'b1) && import_status===2'd0 && import_tmem_paid===2'b11
        && import_write_mask===16'hffff;
    wire typed_decode_failure = (second_import_take===1'b1) && phase_q==WAIT_IMPORT
        && known(^{import_epoch,confirmed_epoch,confirmed_prepare_id})
        && import_epoch!=0 && import_epoch===confirmed_epoch && confirmed_prepare_id!=0
        && allocation_live===1'b1 && import_status===2'd1
        && import_tmem_paid===2'b00 && import_write_mask===16'h0000;
    wire allowed = (allocation_live===1'b1) && (second_published===1'b1)
        && confirmed_epoch===epoch_q && confirmed_prepare_id===prepare_q;
    wire cmd_match = known(^{cmd_epoch,cmd_prepare_id,cmd_read_tag})
        && cmd_epoch===epoch_q && cmd_prepare_id===prepare_q
        && retired_tags_q[cmd_read_tag[6:0]] === 1'b0;
    wire [7:0] selected_tag = tag_q ^ (bank_q ? 8'h80 : 8'h00);
    // Only an earlier exposed/stalled offer can survive later scope loss.
    // A newly entered OFFER was not yet presented to the stock recipient.
    assign ld_valid = live && phase_q == OFFER && (offer_held_q || (allowed && !path_fault && !fault_q));
    assign ld.tag = ld_valid ? selected_tag : '0;
    assign ld.row = ld_valid ? (bank_q ? TMEM_ROW_W'(6) : TMEM_ROW_W'(3)) : '0;
    assign ld.col = '0;
    wire ld_take = ld_valid && (ld_ready===1'b1);

    wire status_shape = (ld_rsp.status===TMEM_STATUS_OK && ld_rsp.lane_mask===8'hff
          && ld_rsp.ecc_ue===1'b0)
        || (ld_rsp.status===TMEM_STATUS_ECC_UE && ld_rsp.lane_mask===8'hff && ld_rsp.ecc_ue===1'b1)
        || (ld_rsp.status===TMEM_STATUS_NOT_ALLOCED && ld_rsp.lane_mask==='0
            && {ld_rsp.ecc_ce,ld_rsp.ecc_ue}===2'b00);
    wire matching_head = phase_q == WAIT_LD && !refused_q && (ld_rsp_valid===1'b1)
        && ld_rsp.tag===selected_tag && ld_rsp.warp_id===WARP
        && known(^{ld_rsp.status,ld_rsp.lane_mask,ld_rsp.last,ld_rsp.ecc_ce,ld_rsp.ecc_ue})
        && ld_rsp.last===1'b1 && status_shape;
    assign ld_rsp_ready = live && matching_head;
    wire pay = ld_rsp_ready;
    wire head_is_good = ld_rsp.status===TMEM_STATUS_OK && ld_rsp.lane_mask===8'hff
        && ld_rsp.ecc_ue===1'b0 && known(^ld_rsp.data);
    wire bad_head = (ld_rsp_valid !== 1'b0) && !matching_head;
    wire path_fault = live && ((independent_fault!==1'b0)
        || (second_import_take!==1'b0 && !receipt && !typed_decode_failure) || bad_head
        || ((phase_q inside {OFFER,WAIT_LD}) && !allowed)
        || (phase_q==READY && cmd_valid!==1'b0 && ((cmd_valid!==1'b1) || !cmd_match)));
    assign cmd_ready = live && phase_q==READY && allowed && cmd_match && !fault_q && !path_fault;
    wire cmd_take = cmd_ready && (cmd_valid===1'b1);
    assign rsp_valid = live && phase_q==REPORT;
    assign rsp_epoch = rsp_valid ? epoch_q : '0;
    assign rsp_prepare_id = rsp_valid ? prepare_q : '0;
    assign rsp_tag = rsp_valid ? tag_q : '0;
    assign rsp_status = rsp_valid ? status_q : '0;
    assign rsp_paid = rsp_valid ? paid_q : '0;
    assign rsp_corrected = rsp_valid ? corrected_q : '0;
    assign rsp_rows = rsp_valid && status_q==READ_OK ? rows_q : '0;
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset===1'b1) begin
            phase_q<=WAIT_IMPORT;
            {epoch_q,prepare_q,tag_q,retired_tags_q,bank_q,fault_q,refused_q,offer_held_q,paid_q,corrected_q,status_q,rows_q}<='0;
        end else if (live) begin
            if (path_fault) fault_q<=1'b1;
            if (ld_rsp_valid===1'b0) refused_q<=1'b0;
            else if (bad_head) refused_q<=1'b1;
            case (phase_q)
                WAIT_IMPORT: if (path_fault || fault_q) phase_q<=PARK;
                    else if (receipt) begin
                        epoch_q<=import_epoch;
                        prepare_q<=confirmed_prepare_id;
                        retired_tags_q<=retired_read_tag_classes;
                        phase_q<=READY;
                    end else if (typed_decode_failure)
                        phase_q<=DONE;
                READY: if (path_fault || fault_q) phase_q<=PARK;
                    else if (cmd_take) begin
                        tag_q<=cmd_read_tag;
                        phase_q<=OFFER;
                    end
                OFFER: if (ld_take) begin
                    offer_held_q<=1'b0;
                    phase_q<=WAIT_LD;
                end else if (ld_valid)
                    offer_held_q<=1'b1;
                else if (path_fault || fault_q) begin
                    status_q<=PROTOCOL_FAILED;
                    phase_q<=REPORT;
                end
                WAIT_LD: if (pay) begin
                    paid_q[bank_q]<=1'b1;
                    corrected_q[bank_q]<=ld_rsp.ecc_ce;
                    if (fault_q || path_fault || !head_is_good) begin
                        status_q<=fault_q || path_fault ? PROTOCOL_FAILED : READ_FAILED;
                        phase_q<=REPORT;
                    end else begin
                        rows_q[512*bank_q +: 512]<=ld_rsp.data;
                        if (bank_q) phase_q<=REPORT;
                        else begin
                            bank_q<=1'b1;
                            phase_q<=OFFER;
                        end
                    end
                end
                REPORT: if (rsp_ready===1'b1) phase_q<=DONE;
                DONE,PARK: begin end
                default: begin phase_q<=PARK; fault_q<=1'b1; end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        ld_valid && !ld_take |=> ld_valid && $stable(ld));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        rsp_valid && (rsp_ready!==1'b1) |=> rsp_valid
            && $stable({rsp_epoch,rsp_prepare_id,rsp_tag,rsp_status,rsp_paid,rsp_corrected,rsp_rows}));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        rsp_valid && rsp_status==READ_OK |-> rsp_paid==2'b11);
`endif
endmodule
