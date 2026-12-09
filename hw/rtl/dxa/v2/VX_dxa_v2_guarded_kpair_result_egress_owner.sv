// SPDX-License-Identifier: Apache-2.0

// Optional single-job P160 row-4 egress. The mounted grant provider books the
// original accepted source aperture and owns the paid write-only window
// installation; neither is inferred from client READY. The P160 read command
// remains the only path to the checked row data. Reset is coordinated with
// P160, the window and the shared guard. No retry, rollback or media readback.
module VX_dxa_v2_guarded_kpair_result_egress_owner
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
#(
    parameter integer HBM_ADDR_WIDTH = 25,
    parameter integer GUARD_TAG_BITS = 8
) (
    input  wire clk,
    input  wire reset,
    input  wire allocation_live,
    input  wire transport_protocol_fault,
    input  wire p160_protocol_fault,

    input  wire source_booked,
    input  wire [31:0] booked_source_epoch,
    input  wire [63:0] booked_source_base, booked_source_end,
    input  wire dest_grant_live,
    input  wire [31:0] dest_grant_epoch,
    input  wire [63:0] dest_grant_base, dest_grant_end,

    // Observed original write-report pay, not a second consumer or READY.
    input  wire p160_write_fire,
    input  wire [31:0] p160_write_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] p160_write_desc_id,
    input  wire [1:0] p160_write_status,
    input  wire p160_write_retired,

    input  wire export_cmd_valid,
    output wire export_cmd_ready,
    input  wire [31:0] export_cmd_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] export_cmd_desc_id,
    input  wire [7:0] export_cmd_tag,
    input  wire [63:0] export_cmd_dst,

    output wire row_read_cmd_valid,
    input  wire row_read_cmd_ready,
    output wire [31:0] row_read_cmd_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] row_read_cmd_desc_id,
    input  wire read_terminal_allow,
    input  wire row_read_rsp_valid,
    output wire row_read_rsp_ready,
    input  wire [31:0] row_read_rsp_epoch,
    input  wire [TCU_V2_DESC_ID_W-1:0] row_read_rsp_desc_id,
    input  wire [1:0] row_read_rsp_status,
    input  wire [7:0][63:0] row_read_rsp_data,
    input  wire row_read_rsp_ld_paid,
    input  tmem_status_e row_read_rsp_ld_status,
    input  wire [7:0] row_read_rsp_ld_lane_mask,
    input  wire row_read_rsp_ld_ecc_ce, row_read_rsp_ld_ecc_ue,

    // One native client of the real guarded WINDOW port, not raw PHY/AXI.
    output wire client_req_valid,
    input  wire client_req_ready,
    output wire [1:0] client_req_op,
    output wire [HBM_ADDR_WIDTH-1:0] client_req_beat,
    output wire [GUARD_TAG_BITS-1:0] client_req_tag,
    output wire [511:0] client_req_data,
    output wire [63:0] client_req_strobe,
    input  wire write_terminal_allow,
    input  wire client_rsp_valid,
    output wire client_rsp_ready,
    input  wire [1:0] client_rsp_op,
    input  wire [GUARD_TAG_BITS-1:0] client_rsp_tag,
    input  wire [511:0] client_rsp_data,
    input  wire client_rsp_corrected, client_rsp_error,
    input  wire [2:0] client_rsp_status,

    output wire export_rsp_valid,
    input  wire export_rsp_ready,
    output wire [31:0] export_rsp_epoch,
    output wire [TCU_V2_DESC_ID_W-1:0] export_rsp_desc_id,
    output wire [7:0] export_rsp_tag,
    output wire [63:0] export_rsp_dst,
    output wire [2:0] export_rsp_status,
    output wire [6:0] export_rsp_verified_bytes,
    output wire export_rsp_read_paid,
    output wire [1:0] export_rsp_read_status,
    output wire export_rsp_ld_paid,
    output wire tmem_status_e export_rsp_ld_status,
    output wire [7:0] export_rsp_ld_lane_mask,
    output wire export_rsp_ld_ecc_ce, export_rsp_ld_ecc_ue,
    output wire export_rsp_write_paid,
    output wire [2:0] export_rsp_write_status,
    output wire export_rsp_write_error, export_rsp_write_corrected,
    output wire busy,
    output wire parked,
    output wire protocol_fault
);
    localparam logic [2:0] OK = 3'd0, BAD_DEST = 3'd1, ROW4_LD_FAIL = 3'd2,
        ROW4_MISMATCH = 3'd3, WRITE_MEDIA = 3'd4, PROTOCOL = 3'd5;
    localparam logic [1:0] P160_WRITE_OK = 2'd0;
    localparam logic [1:0] ROW_OK = 2'd0, ROW_LD_FAIL = 2'd1, ROW_MISMATCH = 2'd2;
    localparam logic [1:0] WRITE = 2'd1;
    localparam logic [2:0] WINDOW_OK = 3'd0, WINDOW_MEDIA = 3'd5;
    localparam logic [64:0] APERTURE_END = 65'd1 << (HBM_ADDR_WIDTH + 6);

    if (HBM_ADDR_WIDTH < 1 || HBM_ADDR_WIDTH > 25 || GUARD_TAG_BITS < 8) begin : g_bad_geometry
        initial $fatal(1, "VX_dxa_v2_guarded_kpair_result_egress_owner: unsupported guard geometry");
    end

    typedef enum logic [2:0] {TRACK_RETIRE, ARMED, WAIT_ROW, OFFER_CLIENT, WAIT_CLIENT, HOLD, DONE, PARK} state_t;
    typedef struct packed {
        logic [1:0] status;
        logic ld_paid;
        tmem_status_e ld_status;
        logic [7:0] lane_mask;
        logic ce, ue;
    } read_audit_t;
    typedef struct packed {
        logic [2:0] status;
        logic error, corrected;
    } write_audit_t;

    state_t state_q;
    logic [31:0] epoch_q;
    logic [TCU_V2_DESC_ID_W-1:0] desc_id_q;
    logic [7:0] tag_q;
    logic [63:0] dst_q, dst_end_q, src_base_q, src_end_q;
    logic [511:0] payload_q;
    logic [2:0] status_q;
    logic scope_q, report_owed_q, read_paid_q, write_paid_q;
    logic row_cmd_held_q, client_req_held_q, row_refused_q, client_refused_q, fault_q;
    read_audit_t read_q;
    write_audit_t write_q;

    function automatic bit known(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire allocation_ok = allocation_live === 1'b1;
    wire source_present = source_booked === 1'b1;
    wire dest_present = dest_grant_live === 1'b1;
    wire retire_good = p160_write_retired === 1'b1;

    wire original_write = state_q == TRACK_RETIRE && source_present
        && known(^{p160_write_epoch, p160_write_desc_id, p160_write_status})
        && (p160_write_epoch !== 32'd0) && (p160_write_epoch === booked_source_epoch);
    wire observe_write = (p160_write_fire === 1'b1) && original_write;
    wire bad_write_observation = (p160_write_fire !== 1'b0) && !observe_write;

    wire epochs_bound = source_present && dest_present && (booked_source_epoch === epoch_q)
        && (dest_grant_epoch === epoch_q);
    wire pair_known = known(^{booked_source_base, booked_source_end, dest_grant_base, dest_grant_end});
    wire [64:0] src_first = {1'b0, booked_source_base}, src_limit = {1'b0, booked_source_end};
    wire [64:0] dst_first = {1'b0, dest_grant_base}, dst_limit = {1'b0, dest_grant_end};
    wire [64:0] cmd_first = {1'b0, export_cmd_dst};
    // Check both *whole* reservations and the exact beat before any
    // narrowing. The old source feeder additionally validates its byte span.
    wire exact_destination = pair_known && (booked_source_base[5:0] == 0)
        && (booked_source_end[5:0] == 0) && (src_first < src_limit) && (src_limit <= APERTURE_END)
        && (dest_grant_base[5:0] == 0) && (dst_first + 65'd64 == dst_limit)
        && (dst_limit <= APERTURE_END) && ((dst_limit <= src_first) || (src_limit <= dst_first))
        && (cmd_first == dst_first) && (cmd_first + 65'd64 == dst_limit);
    wire same_live_scope = epochs_bound && allocation_ok && retire_good
        && (booked_source_base === src_base_q) && (booked_source_end === src_end_q)
        && (dest_grant_base === dst_q) && (dest_grant_end === dst_end_q);
    wire lost_scope = scope_q && state_q != DONE && state_q != PARK && !same_live_scope;

    wire cmd_offer = export_cmd_valid === 1'b1;
    wire cmd_match = known(^{export_cmd_epoch, export_cmd_desc_id, export_cmd_tag, export_cmd_dst})
        && (export_cmd_epoch === epoch_q) && (export_cmd_desc_id === desc_id_q);
    wire held_cmd_match = cmd_match && (export_cmd_tag === tag_q) && (export_cmd_dst === dst_q);
    wire bad_held_cmd = row_cmd_held_q && (!cmd_offer || !held_cmd_match);

    wire row_offer = row_read_rsp_valid === 1'b1;
    wire row_owned = state_q == WAIT_ROW && !row_refused_q
        && (row_read_rsp_epoch === epoch_q) && (row_read_rsp_desc_id === desc_id_q)
        && known(^{row_read_rsp_status, row_read_rsp_ld_paid, row_read_rsp_ld_status,
                   row_read_rsp_ld_lane_mask, row_read_rsp_ld_ecc_ce, row_read_rsp_ld_ecc_ue});
    wire bad_row_head = (row_read_rsp_valid !== 1'b0) && (!row_offer || !row_owned);
    wire row_ld_ok = (row_read_rsp_ld_paid === 1'b1) && (row_read_rsp_ld_status === TMEM_STATUS_OK)
        && (row_read_rsp_ld_lane_mask === 8'hff) && !row_read_rsp_ld_ecc_ce && !row_read_rsp_ld_ecc_ue;
    wire row_ld_failed = (row_read_rsp_ld_paid === 1'b1)
        && (((row_read_rsp_ld_lane_mask === 8'hff) &&
             (((row_read_rsp_ld_status === TMEM_STATUS_OK) && row_read_rsp_ld_ecc_ce && !row_read_rsp_ld_ecc_ue)
              || ((row_read_rsp_ld_status === TMEM_STATUS_ECC_UE) && row_read_rsp_ld_ecc_ue)))
            || ((row_read_rsp_ld_status === TMEM_STATUS_NOT_ALLOCED) && (row_read_rsp_ld_lane_mask === 8'd0)
                && !row_read_rsp_ld_ecc_ce && !row_read_rsp_ld_ecc_ue));
    wire row_good = (row_read_rsp_status === ROW_OK) && row_ld_ok && known(^row_read_rsp_data);
    wire row_failed = (row_read_rsp_status === ROW_LD_FAIL) && row_ld_failed && (row_read_rsp_data === '0);
    wire row_mismatch = (row_read_rsp_status === ROW_MISMATCH) && row_ld_ok && (row_read_rsp_data === '0);
    wire bad_row_result = row_offer && row_owned && !(row_good || row_failed || row_mismatch);
    // Typed ROW_PROTOCOL also drains the actual matched transport without
    // conveying data or allowing any WRITE.
    assign row_read_rsp_ready = live && row_offer && row_owned && (read_terminal_allow === 1'b1);
    wire row_pay = row_offer && row_read_rsp_ready;

    wire client_offer = client_rsp_valid === 1'b1;
    wire client_owned = state_q == WAIT_CLIENT && !client_refused_q
        && (client_rsp_op === WRITE) && (client_rsp_tag === GUARD_TAG_BITS'(tag_q))
        && known(^{client_rsp_status, client_rsp_corrected, client_rsp_error});
    wire bad_client_head = (client_rsp_valid !== 1'b0) && (!client_offer || !client_owned);
    wire zero_write_receipt = (client_rsp_data === '0) && (client_rsp_corrected === 1'b0);
    wire clean_write = zero_write_receipt && (client_rsp_status === WINDOW_OK) && (client_rsp_error === 1'b0);
    wire media_write = zero_write_receipt && (client_rsp_status === WINDOW_MEDIA) && (client_rsp_error === 1'b1);
    wire bad_client_result = client_offer && client_owned && !(clean_write || media_write);
    assign client_rsp_ready = live && client_offer && client_owned && (write_terminal_allow === 1'b1);
    wire client_pay = client_offer && client_rsp_ready;

    // Independent gates only on P160 command VALID and joint public READY.
    // The P160 retirement diagnostic can depend on its command VALID. It
    // taints accepted work and future admission through the sticky history.
    wire independent_fault = (transport_protocol_fault !== 1'b0) || bad_write_observation
        || bad_held_cmd || lost_scope || bad_row_head || bad_row_result || bad_client_head || bad_client_result;
    wire fault_now = independent_fault || (p160_protocol_fault !== 1'b0);
    wire fault_active = fault_q || fault_now;
    wire fresh_cmd = state_q == ARMED && !row_cmd_held_q && cmd_match && epochs_bound
        && allocation_ok && retire_good && !fault_q && !independent_fault;
    assign row_read_cmd_valid = live && state_q == ARMED
        && (row_cmd_held_q || (fresh_cmd && exact_destination && cmd_offer));
    assign row_read_cmd_epoch = epoch_q;
    assign row_read_cmd_desc_id = desc_id_q;
    wire row_take = row_read_cmd_valid && (row_read_cmd_ready === 1'b1);
    assign export_cmd_ready = live && ((row_cmd_held_q && held_cmd_match && (row_read_cmd_ready === 1'b1))
        || (fresh_cmd && (!exact_destination || (row_read_cmd_ready === 1'b1))));
    wire export_take = cmd_offer && export_cmd_ready;
    wire local_reject = export_take && !row_take;

    assign client_req_valid = live && state_q == OFFER_CLIENT && (client_req_held_q || !fault_active);
    assign client_req_op = WRITE;
    assign client_req_beat = client_req_valid ? dst_q[HBM_ADDR_WIDTH+5:6] : '0;
    assign client_req_tag = client_req_valid ? GUARD_TAG_BITS'(tag_q) : '0;
    assign client_req_data = client_req_valid ? payload_q : '0;
    assign client_req_strobe = client_req_valid ? '1 : '0;
    wire client_take = client_req_valid && (client_req_ready === 1'b1);

    assign export_rsp_valid = live && state_q == HOLD;
    assign export_rsp_epoch = export_rsp_valid ? epoch_q : '0;
    assign export_rsp_desc_id = export_rsp_valid ? desc_id_q : '0;
    assign export_rsp_tag = export_rsp_valid ? tag_q : '0;
    assign export_rsp_dst = export_rsp_valid ? dst_q : '0;
    assign export_rsp_status = export_rsp_valid ? status_q : OK;
    assign export_rsp_verified_bytes = export_rsp_valid && status_q == OK ? 7'd64 : 7'd0;
    assign export_rsp_read_paid = export_rsp_valid && read_paid_q;
    assign export_rsp_read_status = export_rsp_read_paid ? read_q.status : ROW_OK;
    assign export_rsp_ld_paid = export_rsp_read_paid && read_q.ld_paid;
    assign export_rsp_ld_status = export_rsp_ld_paid ? read_q.ld_status : TMEM_STATUS_OK;
    assign export_rsp_ld_lane_mask = export_rsp_ld_paid ? read_q.lane_mask : '0;
    assign export_rsp_ld_ecc_ce = export_rsp_ld_paid && read_q.ce;
    assign export_rsp_ld_ecc_ue = export_rsp_ld_paid && read_q.ue;
    assign export_rsp_write_paid = export_rsp_valid && write_paid_q;
    assign export_rsp_write_status = export_rsp_write_paid ? write_q.status : WINDOW_OK;
    assign export_rsp_write_error = export_rsp_write_paid && write_q.error;
    assign export_rsp_write_corrected = export_rsp_write_paid && write_q.corrected;
    wire export_pay = export_rsp_valid && (export_rsp_ready === 1'b1);
    assign busy = live && (row_cmd_held_q || state_q == WAIT_ROW || state_q == OFFER_CLIENT
        || state_q == WAIT_CLIENT || state_q == HOLD);
    assign parked = live && (fault_active || state_q == PARK || (export_rsp_valid && status_q != OK));
    assign protocol_fault = live && fault_active;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= TRACK_RETIRE;
            {epoch_q, desc_id_q, tag_q, dst_q, dst_end_q, src_base_q, src_end_q, payload_q} <= '0;
            {scope_q, report_owed_q, read_paid_q, write_paid_q} <= '0;
            {row_cmd_held_q, client_req_held_q, row_refused_q, client_refused_q, fault_q} <= '0;
            read_q <= '0;
            write_q <= '0;
            status_q <= OK;
        end else if (live) begin
            if (fault_now) fault_q <= 1'b1;
            if (bad_row_head) row_refused_q <= 1'b1;
            if (bad_client_head) client_refused_q <= 1'b1;
            row_cmd_held_q <= row_read_cmd_valid && !row_take;
            client_req_held_q <= client_req_valid && !client_take;

            case (state_q)
                TRACK_RETIRE: if (observe_write) begin
                    if ((p160_write_status === P160_WRITE_OK) && !fault_active) begin
                        epoch_q <= p160_write_epoch;
                        desc_id_q <= p160_write_desc_id;
                        state_q <= ARMED;
                    end else begin
                        state_q <= PARK;
                    end
                end else if (fault_active) begin
                    state_q <= PARK;
                end
                ARMED: begin
                    if (row_read_cmd_valid && !row_cmd_held_q) begin
                        scope_q <= 1'b1;
                        tag_q <= export_cmd_tag;
                        dst_q <= export_cmd_dst;
                        dst_end_q <= dest_grant_end;
                        src_base_q <= booked_source_base;
                        src_end_q <= booked_source_end;
                    end
                    if (row_take) begin
                        // An illegal change of the caller's held offer does
                        // not erase the old P160 debt or mint an outward one.
                        report_owed_q <= export_take;
                        state_q <= WAIT_ROW;
                    end else if (local_reject) begin
                        report_owed_q <= 1'b1;
                        tag_q <= export_cmd_tag;
                        dst_q <= export_cmd_dst;
                        status_q <= fault_active ? PROTOCOL : BAD_DEST;
                        state_q <= HOLD;
                    end else if (fault_active && !row_read_cmd_valid) begin
                        state_q <= PARK;
                    end
                end
                WAIT_ROW: if (row_pay) begin
                    read_paid_q <= 1'b1;
                    read_q <= '{row_read_rsp_status, row_read_rsp_ld_paid, row_read_rsp_ld_status,
                        row_read_rsp_ld_lane_mask, row_read_rsp_ld_ecc_ce, row_read_rsp_ld_ecc_ue};
                    if (!report_owed_q) begin
                        state_q <= PARK;
                    end else if (row_good && !fault_active) begin
                        payload_q <= row_read_rsp_data;
                        state_q <= OFFER_CLIENT;
                    end else begin
                        status_q <= fault_active ? PROTOCOL : (row_failed ? ROW4_LD_FAIL : ROW4_MISMATCH);
                        state_q <= HOLD;
                    end
                end
                OFFER_CLIENT: if (client_take) begin
                    state_q <= WAIT_CLIENT;
                end else if (fault_active && !client_req_held_q) begin
                    status_q <= PROTOCOL;
                    state_q <= HOLD;
                end
                WAIT_CLIENT: if (client_pay) begin
                    write_paid_q <= 1'b1;
                    write_q <= '{client_rsp_status, client_rsp_error, client_rsp_corrected};
                    status_q <= fault_active ? PROTOCOL : (clean_write ? OK : WRITE_MEDIA);
                    state_q <= HOLD;
                end
                HOLD: if (export_pay)
                    state_q <= (!fault_active && status_q == OK) ? DONE : PARK;
                DONE, PARK: begin end
                default: begin
                    fault_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        fresh_cmd && exact_destination && export_take |-> row_take);
    assert property (@(posedge clk) disable iff (reset)
        row_read_cmd_valid && !row_take |=> row_read_cmd_valid &&
        $stable({row_read_cmd_epoch, row_read_cmd_desc_id}));
    assert property (@(posedge clk) disable iff (reset)
        local_reject |-> !row_read_cmd_valid && !client_req_valid);
    assert property (@(posedge clk) disable iff (reset)
        row_pay && row_good && !fault_active && report_owed_q |=> state_q == OFFER_CLIENT
        && payload_q == $past(row_read_rsp_data));
    assert property (@(posedge clk) disable iff (reset)
        client_req_valid |-> scope_q && report_owed_q && read_paid_q && read_q.status == ROW_OK
        && client_req_op == WRITE && client_req_strobe == '1 && dst_q[5:0] == 0
        && {1'b0, dst_q} + 65'd64 == {1'b0, dst_end_q} && {1'b0, dst_end_q} <= APERTURE_END
        && ((dst_end_q <= src_base_q) || (src_end_q <= dst_q)));
    assert property (@(posedge clk) disable iff (reset)
        client_req_valid && !client_take |=> client_req_valid
        && $stable({client_req_op, client_req_beat, client_req_tag, client_req_data, client_req_strobe}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(write_paid_q) |-> $past(client_pay));
    assert property (@(posedge clk) disable iff (reset)
        $rose(export_rsp_valid) && export_rsp_status == OK |-> $past(client_pay && clean_write && !fault_active));
    assert property (@(posedge clk) disable iff (reset)
        export_rsp_valid |-> report_owed_q && (export_rsp_status != OK
        || (export_rsp_verified_bytes == 7'd64 && export_rsp_read_paid && export_rsp_ld_paid
        && export_rsp_write_paid && export_rsp_write_status == WINDOW_OK
        && !export_rsp_write_error && !export_rsp_write_corrected)));
    assert property (@(posedge clk) disable iff (reset)
        export_rsp_valid && !export_pay |=> export_rsp_valid && $stable({export_rsp_epoch,
        export_rsp_desc_id, export_rsp_tag, export_rsp_dst, export_rsp_status, export_rsp_verified_bytes,
        export_rsp_read_paid, export_rsp_read_status, export_rsp_ld_paid, export_rsp_ld_status,
        export_rsp_ld_lane_mask, export_rsp_ld_ecc_ce, export_rsp_ld_ecc_ue, export_rsp_write_paid,
        export_rsp_write_status, export_rsp_write_error, export_rsp_write_corrected}));
`endif
endmodule
