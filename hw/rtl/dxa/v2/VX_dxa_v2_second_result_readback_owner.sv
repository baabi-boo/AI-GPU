// SPDX-License-Identifier: Apache-2.0

// One read of the stock result row, after proved second-result writeback.
// The host/result-window guard must consume only a paid success receipt.
// Comparison against the writer's captured tile detects disagreement; it
// does not replace the independent arithmetic and file-backed checks.
module VX_dxa_v2_second_result_readback_owner
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
(
    input wire clk, reset,
    input wire upstream_fault, allocation_live,
    input wire [31:0] live_epoch, live_prepare_id,
    input wire store_paid_take,
    input wire [31:0] store_epoch,
    input wire [TCU_V2_DESC_ID_W-1:0] store_desc_id,
    input wire [1:0] store_status,
    input wire store_st_paid,
    input tmem_status_e store_st_status,
    input wire [7:0] store_lane_evidence,
    input wire [511:0] store_tile_data,
    input wire [127:0] excluded_tag_classes,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch, cmd_prepare_id,
    input wire [TCU_V2_DESC_ID_W-1:0] cmd_desc_id,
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
    output wire [TCU_V2_DESC_ID_W-1:0] rsp_desc_id,
    output wire [7:0] rsp_read_tag,
    output wire [1:0] rsp_status,
    output wire rsp_ld_paid,
    output tmem_status_e rsp_ld_status,
    output wire rsp_ld_ce, rsp_ld_ue,
    output wire [511:0] rsp_payload,
    output wire protocol_fault
);
    localparam logic [1:0] OK=2'd0, LOAD_ERROR=2'd1, DATA_MISMATCH=2'd2, PROTOCOL=2'd3;
    localparam logic [4:0] OWNER_WARP=5'd2;
    localparam logic [TMEM_ROW_W-1:0] RESULT_ROW=TMEM_ROW_W'(4);
    typedef enum logic [2:0] { WAIT_STORE, ARMED, OFFER_LD, WAIT_LD, REPORT, DONE, PARK } phase_t;
    phase_t phase_q;
    logic [31:0] epoch_q, prepare_q;
    logic [TCU_V2_DESC_ID_W-1:0] desc_q;
    logic [7:0] read_tag_q;
    logic [511:0] expected_q, observed_q;
    logic [127:0] excluded_q;
    logic held_q, fault_q, refused_q, paid_q, ce_q, ue_q;
    logic [1:0] status_q;
    tmem_status_e ld_status_q;

    function automatic bit known(input logic reduced);
        return reduced === 1'b0 || reduced === 1'b1;
    endfunction

    wire running = reset===1'b0;
    wire scope_ok = allocation_live===1'b1 && live_epoch===epoch_q && live_prepare_id===prepare_q;
    wire store_boundary = phase_q==WAIT_STORE && store_paid_take===1'b1
        && known(^{store_epoch,store_desc_id,live_prepare_id,store_status})
        && store_epoch!=0 && store_epoch===live_epoch && live_prepare_id!=0
        && allocation_live===1'b1;
    wire store_ok = store_boundary && store_status===OK && store_st_paid===1'b1
        && store_st_status===TMEM_STATUS_OK && store_lane_evidence===8'hff
        && known(^{store_tile_data,excluded_tag_classes});
    wire store_failed = store_boundary && store_status!=OK && store_lane_evidence==='0;

    wire cmd_match = known(^{cmd_read_tag,cmd_epoch,cmd_prepare_id,cmd_desc_id})
        && cmd_epoch===epoch_q && cmd_prepare_id===prepare_q && cmd_desc_id===desc_q
        && excluded_q[cmd_read_tag[6:0]]===1'b0
        && excluded_tag_classes[cmd_read_tag[6:0]]===1'b0;

    wire status_shape = (ld_rsp.status===TMEM_STATUS_OK && ld_rsp.lane_mask===8'hff && ld_rsp.ecc_ue===1'b0)
        || (ld_rsp.status===TMEM_STATUS_ECC_UE && ld_rsp.lane_mask===8'hff && ld_rsp.ecc_ue===1'b1)
        || (ld_rsp.status===TMEM_STATUS_NOT_ALLOCED && ld_rsp.lane_mask===8'h0 && ld_rsp.data==='0
            && {ld_rsp.ecc_ce,ld_rsp.ecc_ue}===2'b00);
    wire rsp_owned = phase_q==WAIT_LD && !refused_q && ld_rsp_valid===1'b1
        && ld_rsp.tag===read_tag_q && ld_rsp.warp_id===OWNER_WARP && ld_rsp.last===1'b1
        && known(^{ld_rsp.status,ld_rsp.lane_mask,ld_rsp.ecc_ce,ld_rsp.ecc_ue}) && status_shape;
    wire bad_head = ld_rsp_valid!==1'b0 && !rsp_owned;
    wire bad = upstream_fault!==1'b0 || (store_paid_take!==1'b0 && !store_ok && !store_failed)
        || (cmd_valid!==1'b0 && ((phase_q==ARMED && (!cmd_match || cmd_valid!==1'b1))
                    || phase_q==DONE))
        || ((phase_q==ARMED || phase_q==OFFER_LD || phase_q==WAIT_LD) && !scope_ok)
        || bad_head;

    assign cmd_ready = running && phase_q==ARMED && scope_ok && cmd_match && !fault_q && !bad;
    // VALID persists only after an offer was exposed to a stalled recipient.
    // Loss of permission may prevent a fresh offer, not retract existing debt.
    assign ld_valid = running && phase_q==OFFER_LD && (held_q || (scope_ok && !fault_q && !bad));
    assign ld.tag = ld_valid ? read_tag_q : '0;
    assign ld.row = ld_valid ? RESULT_ROW : '0;
    assign ld.col = '0;
    assign ld_rsp_ready = running && rsp_owned;
    assign rsp_valid = running && phase_q==REPORT;
    assign rsp_epoch = rsp_valid ? epoch_q : '0;
    assign rsp_prepare_id = rsp_valid ? prepare_q : '0;
    assign rsp_desc_id = rsp_valid ? desc_q : '0;
    assign rsp_read_tag = rsp_valid ? read_tag_q : '0;
    assign rsp_status = rsp_valid ? status_q : OK;
    assign rsp_ld_paid = rsp_valid && paid_q;
    always_comb begin
        if (rsp_valid) rsp_ld_status=ld_status_q;
        else rsp_ld_status=TMEM_STATUS_OK;
    end
    assign rsp_ld_ce = rsp_valid && ce_q;
    assign rsp_ld_ue = rsp_valid && ue_q;
    assign rsp_payload = rsp_valid && status_q==OK ? observed_q : '0;
    assign protocol_fault = running && fault_q;

    always_ff @(posedge clk) begin
        if (reset===1'b1) begin
            phase_q<=WAIT_STORE;
            {epoch_q,prepare_q,desc_q,read_tag_q,expected_q,observed_q,excluded_q,
             held_q,fault_q,refused_q,paid_q,ce_q,ue_q,status_q}<='0;
            ld_status_q<=TMEM_STATUS_OK;
        end else if (running) begin
            if (bad) fault_q<=1'b1;
            if (ld_rsp_valid===1'b0) refused_q<=1'b0;
            else if (bad_head) refused_q<=1'b1;
            case (phase_q)
                WAIT_STORE: if (bad || fault_q) phase_q<=PARK;
                    else if (store_ok) begin
                        {epoch_q,prepare_q,desc_q} <= {store_epoch,live_prepare_id,store_desc_id};
                        expected_q<=store_tile_data;
                        excluded_q<=excluded_tag_classes;
                        phase_q<=ARMED;
                    end else if (store_failed) phase_q<=DONE;
                ARMED: if (bad || fault_q) phase_q<=PARK;
                    else if (cmd_ready && cmd_valid===1'b1) begin
                        read_tag_q<=cmd_read_tag;
                        phase_q<=OFFER_LD;
                    end
                OFFER_LD: if (ld_valid && ld_ready===1'b1) begin
                        held_q<=1'b0;
                        phase_q<=WAIT_LD;
                    end else if (ld_valid) held_q<=1'b1;
                    else if (bad || fault_q) begin
                        status_q<=PROTOCOL;
                        phase_q<=REPORT;
                    end
                WAIT_LD: if (ld_rsp_ready) begin
                    paid_q<=1'b1;
                    {ld_status_q,ce_q,ue_q}<={ld_rsp.status,ld_rsp.ecc_ce,ld_rsp.ecc_ue};
                    if (bad || fault_q || (ld_rsp.status===TMEM_STATUS_OK && !known(^ld_rsp.data))) begin
                        status_q<=PROTOCOL;
                        fault_q<=1'b1;
                    end else if (ld_rsp.status!==TMEM_STATUS_OK || ld_rsp.ecc_ce!==1'b0)
                        status_q<=LOAD_ERROR;
                    else if (ld_rsp.data!==expected_q)
                        status_q<=DATA_MISMATCH;
                    else begin
                        status_q<=OK;
                        observed_q<=ld_rsp.data;
                    end
                    phase_q<=REPORT;
                end
                REPORT: if (rsp_ready===1'b1) phase_q<=DONE;
                DONE,PARK: ;
                default: begin fault_q<=1'b1; phase_q<=PARK; end
            endcase
        end
    end
endmodule
