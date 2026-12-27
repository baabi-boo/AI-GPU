// SPDX-License-Identifier: Apache-2.0

// Test-only composition. Drive a store receipt and a TMEM load return,
// and let the real row owner present the verifier with its paid payload.
// The C2 write receipt and the external Guard fabric remain fixtures.
import VX_tmem_pkg::*;
import VX_dxa_v2_tmem_shared_ports_pkg::*;

localparam logic [511:0] TILE = {16{32'h875b291f}};
localparam logic [7:0] ROW_TAG = 8'h52;
localparam logic [7:0] SALT = 8'h01;
typedef enum logic [2:0] {IDLE, COMMAND, HOLD_LOAD, LOAD, RETURN, HOLD_ROW, PAY, DONE} row_step_t;
row_step_t step;
wire row_cmd = step == COMMAND || row_replay;
wire row_ready, load_valid, load_rsp_ready, row_valid, row_ld_paid, row_ce, row_ue;
wire [31:0] row_epoch, row_prepare;
wire [7:0] row_desc, row_tag;
wire [1:0] row_status;
wire [511:0] row_bytes;
tile_load_t load;
tile_load_rsp_t returned;
tmem_status_e row_ld_status;
wire row_take = step == PAY && row_valid;
assign row_paid = step == DONE;

always_comb begin
    returned = '0;
    returned.tag = ROW_TAG;
    returned.warp_id = 5'd2;
    returned.status = TMEM_STATUS_OK;
    returned.lane_mask = '1;
    returned.last = 1'b1;
    returned.data = TILE;
end

VX_dxa_v2_second_result_readback_owner readback (
    .clk,
    .reset,
    .upstream_fault       (1'b0),
    .allocation_live      (lease_live),
    .live_epoch           (lease_epoch),
    .live_prepare_id      (lease_prepare),
    .store_paid_take      (row_begin),
    .store_epoch          (EPOCH),
    .store_desc_id        (DESC),
    .store_status         (2'd0),
    .store_st_paid        (1'b1),
    .store_st_status      (TMEM_STATUS_OK),
    .store_lane_evidence  (8'hff),
    .store_tile_data      (TILE),
    .excluded_tag_classes (128'd1),
    .cmd_valid            (row_cmd),
    .cmd_ready            (row_ready),
    .cmd_epoch            (EPOCH),
    .cmd_prepare_id       (PREPARE),
    .cmd_desc_id          (DESC),
    .cmd_read_tag         (ROW_TAG),
    .ld_valid             (load_valid),
    .ld_ready             (step == LOAD),
    .ld                   (load),
    .ld_rsp_valid         (step == RETURN),
    .ld_rsp_ready         (load_rsp_ready),
    .ld_rsp               (returned),
    .rsp_valid            (row_valid),
    .rsp_ready            (step == PAY),
    .rsp_epoch            (row_epoch),
    .rsp_prepare_id       (row_prepare),
    .rsp_desc_id          (row_desc),
    .rsp_read_tag         (row_tag),
    .rsp_status           (row_status),
    .rsp_ld_paid          (row_ld_paid),
    .rsp_ld_status        (row_ld_status),
    .rsp_ld_ce            (row_ce),
    .rsp_ld_ue            (row_ue),
    .rsp_payload          (row_bytes),
    .protocol_fault       (row_fault)
);

always_ff @(posedge clk) begin
    if (reset) begin
        step <= IDLE;
    end else begin
        if (row_begin && !(step == IDLE && source_fence_valid && lease_live)) begin
            $fatal(1, "new row without a spent source and live lease");
        end
        if (row_ready !== (step == COMMAND) || load_valid !== (step == HOLD_LOAD || step == LOAD)
            || load_rsp_ready !== (step == RETURN) || row_valid !== (step == HOLD_ROW || step == PAY)) begin
            $fatal(1, "unowned or missing row activity, including after payment");
        end
        if (load_valid && (load.tag != ROW_TAG || load.row != 4 || load.col != 0)) begin
            $fatal(1, "unexpected TMEM load");
        end
        if (row_valid && ({row_epoch,row_prepare,row_desc,row_tag,row_status,row_ld_paid,row_ce,row_ue,row_bytes}
                !== {EPOCH,PREPARE,DESC,ROW_TAG,2'd0,1'b1,2'd0,TILE} || row_ld_status != TMEM_STATUS_OK)) begin
            $fatal(1, "held TMEM result did not match the paid load");
        end
        case (step)
            IDLE: if (row_begin) begin
                step <= COMMAND;
            end
            COMMAND: step <= HOLD_LOAD;
            HOLD_LOAD: step <= LOAD;
            LOAD: step <= RETURN;
            RETURN: step <= HOLD_ROW;
            HOLD_ROW: step <= PAY;
            PAY: step <= DONE;
            DONE: ;
        endcase
    end
end

wire verify_cmd = verify_event == 2;
wire verify_accept = verify_event == 11;
wire guard_req_ready = verify_event == 6;
wire fabric_valid = verify_event == 7;
wire [511:0] fabric_data = media_error ? '0 : TILE;
wire verify_ready, cfg_valid, cfg_ready, cfg_enable, cfg_allow_read, cfg_allow_write, cfg_rsp_valid, cfg_rsp_ready;
wire [31:0] cfg_base, cfg_end, verify_epoch, verify_prepare;
wire [7:0] cfg_tag, cfg_rsp_tag, read_tag, read_rsp_tag, verify_desc, verify_write_tag, verify_read_tag;
wire [1:0] cfg_rsp_status, read_op, read_rsp_op, verify_status;
wire read_valid, read_ready, read_rsp_valid, read_rsp_ready, read_rsp_error, read_rsp_corrected;
wire [24:0] read_beat, guard_req_beat;
wire [511:0] read_rsp_payload, verify_payload, guard_req_data;
wire [2:0] read_rsp_status, verify_read_status;
wire verify_valid, verify_install_paid, verify_read_paid, verify_revoke_paid, verify_corrected;
wire [6:0] verify_bytes;
wire [63:0] verify_destination, guard_req_strobe;
wire guard_req_valid, guard_rsp_ready, window_fault, verifier_fault;
wire [1:0] guard_req_op;
wire [7:0] guard_req_tag;
wire [7:0] physical_tag = guard_req_tag ^ SALT;
logic [7:0] return_tag;
wire [7:0] response_tag = return_tag ^ (return_alias ? 8'h80 : 8'h00);
wire observer_quiet = data_quiet && !guard_req_valid && !fabric_valid && !read_valid && !read_rsp_valid;
wire observer_fault = independent_fault || row_fault || window_fault || verifier_fault;

VX_dxa_v2_second_guarded_result_verify_owner verifier (
    .clk,
    .reset,
    .independent_fault    (row_fault || window_fault || independent_fault),
    .lease_live,
    .lease_epoch,
    .lease_prepare_id     (lease_prepare),
    .row_take,
    .row_epoch,
    .row_prepare_id       (row_prepare),
    .row_desc,
    .row_tag,
    .row_status,
    .row_ld_paid,
    .row_payload          (row_bytes),
    .write_take           (verify_event == 1),
    .write_epoch          (EPOCH),
    .write_prepare_id     (PREPARE),
    .write_desc           (DESC),
    .write_tag            (WRITE),
    .write_destination    (BASE),
    .write_status         (2'd0),
    .write_paid           (1'b1),
    .write_window_status  (3'd0),
    .retired_tag_classes  (128'd1),
    .cmd_valid            (verify_cmd),
    .cmd_ready            (verify_ready),
    .cmd_epoch            (EPOCH),
    .cmd_prepare_id       (PREPARE),
    .cmd_desc             (DESC),
    .cmd_write_tag        (WRITE),
    .cmd_read_tag         (READ),
    .cfg_valid,
    .cfg_ready,
    .cfg_enable,
    .cfg_allow_read,
    .cfg_allow_write,
    .cfg_base,
    .cfg_end,
    .cfg_tag,
    .cfg_rsp_valid,
    .cfg_rsp_ready,
    .cfg_rsp_tag,
    .cfg_rsp_status,
    .read_valid,
    .read_ready,
    .read_op,
    .read_beat,
    .read_tag,
    .read_rsp_valid,
    .read_rsp_ready,
    .read_rsp_op,
    .read_rsp_tag,
    .read_rsp_payload,
    .read_rsp_status,
    .read_rsp_error,
    .read_rsp_corrected,
    .rsp_valid            (verify_valid),
    .rsp_ready            (verify_accept),
    .rsp_epoch            (verify_epoch),
    .rsp_prepare_id       (verify_prepare),
    .rsp_desc             (verify_desc),
    .rsp_write_tag        (verify_write_tag),
    .rsp_read_tag         (verify_read_tag),
    .rsp_destination      (verify_destination),
    .rsp_status           (verify_status),
    .rsp_install_paid     (verify_install_paid),
    .rsp_read_paid        (verify_read_paid),
    .rsp_revoke_paid      (verify_revoke_paid),
    .rsp_read_status      (verify_read_status),
    .rsp_read_corrected   (verify_corrected),
    .rsp_verified_bytes   (verify_bytes),
    .rsp_verified_payload (verify_payload),
    .protocol_fault       (verifier_fault)
);

VX_hbm3e_guarded_window_port #(
    .ADDR_BITS       (25),
    .CLIENT_TAG_BITS (8)
) read_window (
    .clk,
    .reset,
    .cfg_valid,
    .cfg_ready,
    .cfg_enable,
    .cfg_allow_read,
    .cfg_allow_write,
    .cfg_window_base      (cfg_base),
    .cfg_window_end       (cfg_end),
    .cfg_tag,
    .cfg_rsp_valid,
    .cfg_rsp_ready,
    .cfg_rsp_tag,
    .cfg_rsp_status,
    .client_req_valid     (read_valid),
    .client_req_ready     (read_ready),
    .client_req_op        (read_op),
    .client_req_beat      (read_beat),
    .client_req_tag       (read_tag),
    .client_req_data      ('0),
    .client_req_strobe    ('0),
    .client_rsp_valid     (read_rsp_valid),
    .client_rsp_ready     (read_rsp_ready),
    .client_rsp_op        (read_rsp_op),
    .client_rsp_tag       (read_rsp_tag),
    .client_rsp_data      (read_rsp_payload),
    .client_rsp_status    (read_rsp_status),
    .client_rsp_error     (read_rsp_error),
    .client_rsp_corrected (read_rsp_corrected),
    .guard_req_valid,
    .guard_req_ready,
    .guard_req_op,
    .guard_req_beat,
    .guard_req_tag,
    .guard_req_data,
    .guard_req_strobe,
    .guard_rsp_valid      (fabric_valid),
    .guard_rsp_ready,
    .guard_rsp_op         (2'd0),
    .guard_rsp_tag        (response_tag ^ SALT),
    .guard_rsp_data       (fabric_data),
    .guard_rsp_corrected  (1'b0),
    .guard_rsp_error      (media_error),
    .protocol_fault       (window_fault)
);

// Check the observed handshakes independently of the event schedule.
// An unscripted payment or a stalled command mistaken for a take fails.
wire [7:0] payments = {verify_cmd && verify_ready, cfg_valid && cfg_ready, cfg_rsp_valid && cfg_rsp_ready,
    read_valid && read_ready, guard_req_valid && guard_req_ready, fabric_valid && guard_rsp_ready,
    read_rsp_valid && read_rsp_ready, verify_valid && verify_accept};
`ifdef ASSERTIONS
    // The C3 window sees a single read from each reset, so its initial
    // physical token is zero before salting, independent of client tag.
    c3_identity: assert property (@(posedge clk) disable iff (reset)
        guard_req_valid |-> row_paid && physical_tag == SALT && !verify_valid && !read_rsp_valid && !cfg_valid);
    held_c3_report: assert property (@(posedge clk) disable iff (reset)
        verify_valid && !verify_accept |=> verify_valid
            && $stable({verify_epoch,verify_prepare,verify_desc,verify_write_tag,verify_read_tag,
                        verify_destination,verify_status,verify_install_paid,verify_read_paid,
                        verify_revoke_paid,verify_read_status,verify_corrected,verify_bytes,verify_payload}));
`endif
logic [7:0] expected;
always_comb begin
    case (verify_event)
        2: expected = 8'h80;
        3, 9: expected = 8'h40;
        4, 10: expected = 8'h20;
        5: expected = 8'h10;
        6: expected = 8'h08;
        7: expected = 8'h04;
        8: expected = 8'h02;
        11: expected = 8'h01;
        default: expected = '0;
    endcase
end
always_ff @(posedge clk) begin
    if (reset) begin
        return_tag <= '0;
    end else begin
        if (guard_req_valid && guard_req_ready) begin
            if (guard_req_op != 0 || guard_req_beat != 13 || guard_req_data != 0 || guard_req_strobe != 0) begin
                $fatal(1, "expected only the C3 result read");
            end
            return_tag <= physical_tag;
        end
        if (payments !== expected || (verify_event != 0 && !row_paid)) begin
            $fatal(1, "C3 step %0d expected %h observed %h", verify_event, expected, payments);
        end
        if (verify_valid && (verify_status !== {1'b0,media_error}
             || verify_read_status !== (media_error ? 3'd5 : 3'd0)
             || {verify_install_paid,verify_read_paid,verify_revoke_paid,verify_corrected} !== 4'b1110
             || verify_bytes !== (media_error ? 7'd0 : 7'd64) || verify_payload !== fabric_data)) begin
            $fatal(1, "paid verification lost native status or payload");
        end
    end
end
