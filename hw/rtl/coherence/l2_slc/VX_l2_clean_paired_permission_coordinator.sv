// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Opt-in die-zero, one-home clean permission coordinator. It does not own a
// cache row or a permission bit: the typed storage lane pays for GETS data,
// and the paired permission SRAM controller separately pays for authority.
module VX_l2_clean_paired_permission_coordinator #(
    parameter int SLICE_INDEX = 0,
    parameter int DIRECTORY_WAYS = 4,
    parameter logic [1:0] STORAGE_REPL_WAY = 2'd0,
    parameter logic [2:0] TRUSTED_PARTITION = 3'd1,
    parameter logic [47:0] WINDOW_BASE = 48'h0000_0000_2000,
    parameter logic [47:0] WINDOW_END = 48'h0000_0000_2100
) (
    input wire clk,
    input wire reset,
    input wire media_open,
    input wire storage_configuration_ok,
    input wire storage_parked,
    input wire storage_protocol_fault,
    input wire dir_configuration_ok,
    input wire dir_init_done,
    input wire dir_parked,

    output wire configuration_ok,
    output wire init_done,
    output wire busy,
    output wire parked,
    output wire protocol_fault,

    input VX_l2_moesi_pkg::l2_coh_req_t req_in,
    output wire req_ready,
    output wire VX_l2_moesi_pkg::l2_coh_rsp_t rsp_out,
    input wire rsp_ready,
    output wire rsp_storage_paid,
    output wire [3:0] rsp_storage_status,
    output wire rsp_dir_paid,
    output wire [3:0] rsp_dir_status,

    output wire storage_cmd_valid,
    input wire storage_cmd_ready,
    output wire VX_l2_moesi_pkg::coh_req_op_e storage_cmd_op,
    output wire [7:0] storage_cmd_id,
    output wire [4:0] storage_cmd_src_node,
    output wire storage_cmd_src_die,
    output wire [47:0] storage_cmd_addr,
    output wire [2:0] storage_cmd_partition,
    output wire [1:0] storage_cmd_sector_mask,
    output wire [511:0] storage_cmd_data,
    output wire [1:0] storage_cmd_repl_way,
    output wire storage_cmd_putm_authorized,

    input wire storage_rsp_valid,
    output wire storage_rsp_ready,
    input wire [3:0] storage_rsp_status,
    input VX_l2_moesi_pkg::coh_req_op_e storage_rsp_op,
    input wire [7:0] storage_rsp_id,
    input wire [4:0] storage_rsp_src_node,
    input wire storage_rsp_src_die,
    input wire [47:0] storage_rsp_addr,
    input wire [2:0] storage_rsp_partition,
    input wire [1:0] storage_rsp_sector_mask,
    input wire [1:0] storage_rsp_way,
    input wire [511:0] storage_rsp_data,
    input wire storage_rsp_dirty,
    input wire storage_rsp_ecc_ce,
    input wire storage_rsp_ecc_ue,

    output wire dir_cmd_valid,
    input wire dir_cmd_ready,
    output wire [1:0] dir_cmd_op,
    output wire [7:0] dir_cmd_id,
    output wire [47:0] dir_cmd_addr,
    output wire [2:0] dir_cmd_partition,
    output wire [4:0] dir_cmd_requester,
    output wire [1:0] dir_cmd_sector_mask,

    input wire dir_rsp_valid,
    output wire dir_rsp_ready,
    input wire [1:0] dir_rsp_op,
    input wire [7:0] dir_rsp_id,
    input wire [47:0] dir_rsp_addr,
    input wire [2:0] dir_rsp_partition,
    input wire [4:0] dir_rsp_requester,
    input wire [1:0] dir_rsp_sector_mask,
    input wire [3:0] dir_rsp_status,
    input wire dir_rsp_way_valid,
    input wire [$clog2(DIRECTORY_WAYS > 1 ? DIRECTORY_WAYS : 2)-1:0] dir_rsp_way,
    input VX_l2_clean_paired_dir_row_pkg::l2_clean_paired_dir_row_t dir_rsp_before_row,
    input VX_l2_clean_paired_dir_row_pkg::l2_clean_paired_dir_row_t dir_rsp_after_row,
    input wire dir_rsp_commit_verified,
    input wire dir_rsp_fault_valid,
    input wire [$clog2(DIRECTORY_WAYS > 1 ? DIRECTORY_WAYS : 2)-1:0] dir_rsp_fault_way,
    input wire dir_rsp_ecc_ce,
    input wire dir_rsp_ecc_ue,
    input wire [7:0] dir_rsp_ecc_syndrome
);
    import VX_l2_moesi_pkg::*;
    import VX_p2_disjoint_clean_home_policy_pkg::*;
    import VX_l2_clean_paired_dir_row_pkg::*;

    localparam logic PHYSICAL_HOME = 1'(SLICE_INDEX);
    localparam int WAY_W = $clog2(DIRECTORY_WAYS > 1 ? DIRECTORY_WAYS : 2);
    localparam bit PROFILE_OK = (SLICE_INDEX == 0 || SLICE_INDEX == 1)
        && DIRECTORY_WAYS >= 1 && DIRECTORY_WAYS <= 8
        && L2_PA_W == 48 && L2_NODE_ID_W == 5 && L2_TXN_ID_W == 8 && L2_SECTOR_BITS == 512
        && l2_clean_pair_known_bit(^TRUSTED_PARTITION) && p2_clean_window_valid(WINDOW_BASE, WINDOW_END);

    // Existing clean typed storage receipt ABI. No write or dirty grant is
    // part of this request owner's scope.
    localparam logic [3:0] READ_HIT = 4'd0, READ_FILLED = 4'd1, STOR_BAD_CMD = 4'd4,
        STOR_ADDRESS = 4'd6, STOR_PARTITION = 4'd7, STOR_MEDIA = 4'd8, STOR_TAG = 4'd9,
        STOR_BANK = 4'd10, STOR_VICTIM = 4'd11, STOR_PROTOCOL = 4'd13;

    // Exact P132 command and result ABI, distinct from coherent opcodes.
    localparam logic [1:0] DIR_GETS = 2'd0, DIR_PUTS = 2'd1;
    localparam logic [3:0] DIR_APPLIED = 4'd0, DIR_ALREADY = 4'd1, DIR_BAD_CMD = 4'd2,
        DIR_FULL = 4'd3, DIR_NO_LINE = 4'd4, DIR_PARTITION = 4'd5, DIR_NOT_READER = 4'd6,
        DIR_CE = 4'd7, DIR_UE = 4'd8, DIR_INTEGRITY = 4'd9, DIR_UNVERIFIED = 4'd10;

    typedef enum logic [3:0] {
        IDLE, PREPARE, OFFER_STORAGE, WAIT_STORAGE, PREPARE_DIR, OFFER_DIR, WAIT_DIR, FINALIZE, HOLD_RSP
    } state_t;

    state_t state_q;
    l2_coh_req_t req_q;
    l2_coh_rsp_t rsp_q;
    logic [511:0] read_data_q;
    logic read_ce_q;
    logic storage_paid_q, dir_paid_q;
    logic [3:0] storage_status_q, dir_status_q;
    logic storage_refused_q, dir_refused_q, protocol_q, integrity_q;

    function automatic bit local_requester(input logic [4:0] node, input logic die);
        return die === 1'b0 && (node === 5'd0 || node === 5'd1);
    endfunction

    function automatic bit request_allowed(input l2_coh_req_t req);
        logic [48:0] beat_end;
        beat_end = {1'b0, req.addr} + 49'd64;
        return l2_clean_pair_known_bit(^req) && req.valid && local_requester(req.src_node, req.src_die)
            && p2_clean_core_op_allowed(req.op) && !req.poison && req.amo_op == L2_AMO_NONE
            && req.dtype == L2_DTYPE_INT32 && req.cmp_data == '0 && req.wdata == '0
            && req.mig_part_id == TRUSTED_PARTITION && req.addr[5:0] == '0
            && req.sector_mask == (req.addr[6] ? 2'b10 : 2'b01)
            && p2_clean_home_for_addr(req.addr) == PHYSICAL_HOME
            && {1'b0, req.addr} >= {1'b0, WINDOW_BASE}
            && beat_end <= {1'b0, WINDOW_END} && beat_end <= P2_CLEAN_PHYSICAL_LIMIT;
    endfunction

    function automatic bit read_kind(input logic [3:0] status);
        return status == READ_HIT || status == READ_FILLED;
    endfunction

    function automatic bit way_in_range(input logic [WAY_W-1:0] way);
        return l2_clean_pair_known_bit(^way) && int'(way) < DIRECTORY_WAYS;
    endfunction

    function automatic l2_coh_rsp_t terminal(
        input coh_rsp_op_e kind, input logic [511:0] payload, input logic real_ce
    );
        l2_coh_rsp_t result;
        result = '0;
        result.valid = 1'b1;
        result.txn_id = req_q.txn_id;
        result.src_node = L2_NODE_ID_W'(SLICE_INDEX);
        result.dst_node = req_q.src_node;
        result.rsp_op = kind;
        result.grant_state = kind == COH_RSP_DATA_S ? MOESI_S : MOESI_I;
        result.addr = req_q.addr;
        result.data = kind == COH_RSP_DATA_S ? payload : '0;
        result.sector_mask = req_q.sector_mask;
        result.ecc_ce = (kind == COH_RSP_DATA_S || kind == COH_RSP_ERR) && real_ce;
        result.ecc_ue = kind == COH_RSP_ERR;
        result.poison = kind == COH_RSP_ERR;
        return result;
    endfunction

    wire wants_read = req_q.op == COH_REQ_GETS;
    wire read_owned = storage_paid_q && read_kind(storage_status_q);

    assign storage_cmd_valid = !reset && state_q == OFFER_STORAGE;
    assign storage_cmd_op = COH_REQ_GETS;
    assign storage_cmd_id = req_q.txn_id;
    assign storage_cmd_src_node = req_q.src_node;
    assign storage_cmd_src_die = req_q.src_die;
    assign storage_cmd_addr = req_q.addr;
    assign storage_cmd_partition = req_q.mig_part_id;
    assign storage_cmd_sector_mask = req_q.sector_mask;
    assign storage_cmd_data = '0;
    assign storage_cmd_repl_way = STORAGE_REPL_WAY;
    assign storage_cmd_putm_authorized = 1'b0;
    wire storage_take = storage_cmd_valid && storage_cmd_ready;

    wire storage_receipt_read = read_kind(storage_rsp_status);
    wire storage_clean_error = storage_rsp_status inside {
        STOR_BAD_CMD, STOR_ADDRESS, STOR_PARTITION, STOR_MEDIA, STOR_TAG, STOR_PROTOCOL
    };
    wire storage_error_shape = storage_rsp_data == '0
        && ((storage_clean_error && !storage_rsp_ecc_ce && !storage_rsp_ecc_ue)
            || (storage_rsp_status == STOR_VICTIM && !storage_rsp_ecc_ue)
            || storage_rsp_status == STOR_BANK);
    wire storage_shape_exact = (
        l2_clean_pair_known_bit(^{storage_rsp_way, storage_rsp_ecc_ce, storage_rsp_ecc_ue})
        && !storage_rsp_dirty
        && ((storage_receipt_read && !storage_rsp_ecc_ue && l2_clean_pair_known_bit(^storage_rsp_data))
            || storage_error_shape)
    ) === 1'b1;
    wire storage_receipt_matches = state_q == WAIT_STORAGE && !storage_refused_q
        && storage_shape_exact
        && ((storage_rsp_op == req_q.op && storage_rsp_id == req_q.txn_id
            && storage_rsp_src_node == req_q.src_node && storage_rsp_src_die == req_q.src_die
            && storage_rsp_addr == req_q.addr && storage_rsp_partition == req_q.mig_part_id
            && storage_rsp_sector_mask == req_q.sector_mask) === 1'b1);
    assign storage_rsp_ready = !reset && (storage_rsp_valid === 1'b1) && storage_receipt_matches;
    wire storage_pay = storage_rsp_valid && storage_rsp_ready;
    wire bad_storage = !reset && (storage_rsp_valid !== 1'b0)
        && ((storage_rsp_valid !== 1'b1) || !storage_receipt_matches);

    assign dir_cmd_valid = !reset && state_q == OFFER_DIR;
    assign dir_cmd_op = wants_read ? DIR_GETS : DIR_PUTS;
    assign dir_cmd_id = req_q.txn_id;
    assign dir_cmd_addr = req_q.addr;
    assign dir_cmd_partition = req_q.mig_part_id;
    assign dir_cmd_requester = req_q.src_node;
    assign dir_cmd_sector_mask = req_q.sector_mask;
    wire dir_take = dir_cmd_valid && dir_cmd_ready;

    // Check the complete authoritative edit, not just which half is now
    // present. The input row must be the exact key or the known empty word;
    // the packed helper also checks the old selected reader and sibling.
    wire l2_clean_pair_edit_t dir_edit = l2_clean_pair_edit(dir_rsp_before_row, 1'b0,
        req_q.addr[47:7], req_q.mig_part_id, req_q.addr[6], req_q.src_node, wants_read);
    wire dir_no_fault = (!dir_rsp_fault_valid && dir_rsp_fault_way == '0
        && !dir_rsp_ecc_ce && !dir_rsp_ecc_ue && dir_rsp_ecc_syndrome == '0) === 1'b1;
    wire dir_no_row = (!dir_rsp_way_valid && dir_rsp_way == '0 && !dir_rsp_commit_verified
        && dir_rsp_before_row == '0 && dir_rsp_after_row == '0) === 1'b1;
    wire dir_fault_shape = (dir_rsp_fault_valid && way_in_range(dir_rsp_fault_way)
        && l2_clean_pair_known_bit(^{dir_rsp_ecc_ce, dir_rsp_ecc_ue, dir_rsp_ecc_syndrome})) === 1'b1;
    wire dir_row_shape = (dir_rsp_way_valid && way_in_range(dir_rsp_way)
        && dir_no_fault && l2_clean_pair_row_canonical(dir_rsp_after_row, 1'b0)) === 1'b1;
    wire dir_applied = (dir_rsp_status == DIR_APPLIED && dir_row_shape && dir_rsp_commit_verified
        && dir_edit.status == L2_CLEAN_PAIR_EDIT_WRITE && dir_rsp_after_row == dir_edit.next_row) === 1'b1;
    wire dir_already = (dir_rsp_status == DIR_ALREADY && dir_row_shape && !dir_rsp_commit_verified
        && wants_read && dir_edit.status == L2_CLEAN_PAIR_EDIT_UNCHANGED
        && dir_rsp_before_row == dir_rsp_after_row) === 1'b1;

    bit dir_error_shape;
    always_comb begin
        dir_error_shape = 1'b0;
        if (dir_no_row) begin
            case (dir_rsp_status)
                DIR_BAD_CMD, DIR_PARTITION: dir_error_shape = dir_no_fault;
                DIR_FULL: dir_error_shape = wants_read && dir_no_fault;
                DIR_NO_LINE, DIR_NOT_READER: dir_error_shape = !wants_read && dir_no_fault;
                DIR_CE: dir_error_shape = dir_fault_shape
                    && dir_rsp_ecc_ce && !dir_rsp_ecc_ue && dir_rsp_ecc_syndrome != '0;
                DIR_UE: dir_error_shape = dir_fault_shape
                    && dir_rsp_ecc_ue && dir_rsp_ecc_syndrome != '0;
                DIR_INTEGRITY: dir_error_shape = dir_fault_shape
                    && !dir_rsp_ecc_ce && !dir_rsp_ecc_ue && dir_rsp_ecc_syndrome == '0;
                DIR_UNVERIFIED: dir_error_shape = dir_fault_shape
                    && ((dir_rsp_ecc_ce || dir_rsp_ecc_ue) == (dir_rsp_ecc_syndrome != '0));
                default: ;
            endcase
        end
    end

    wire dir_receipt_matches = state_q == WAIT_DIR && !dir_refused_q
        && (dir_applied || dir_already || dir_error_shape)
        && ((dir_rsp_op == dir_cmd_op && dir_rsp_id == req_q.txn_id
            && dir_rsp_addr == req_q.addr && dir_rsp_partition == req_q.mig_part_id
            && dir_rsp_requester == req_q.src_node && dir_rsp_sector_mask == req_q.sector_mask) === 1'b1);
    assign dir_rsp_ready = !reset && (dir_rsp_valid === 1'b1) && dir_receipt_matches;
    wire dir_pay = dir_rsp_valid && dir_rsp_ready;
    wire bad_dir = !reset && (dir_rsp_valid !== 1'b0) && ((dir_rsp_valid !== 1'b1) || !dir_receipt_matches);

    // An unrouteable NoC identity may not create a terminal to a fictitious
    // core. Other accepted, malformed shapes get a clean local denial.
    wire actor_ok = local_requester(req_in.src_node, req_in.src_die)
        && l2_clean_pair_known_bit(^{req_in.addr, req_in.txn_id, req_in.sector_mask});
    wire bad_ingress = !reset && state_q == IDLE && (req_in.valid === 1'b1) && !actor_ok;
    wire hard_now = (storage_protocol_fault !== 1'b0) || bad_storage || bad_dir || bad_ingress;
    wire hard_before_public = hard_now || protocol_q || integrity_q;

    assign configuration_ok = PROFILE_OK && storage_configuration_ok && dir_configuration_ok;
    assign init_done = !reset && configuration_ok && dir_init_done;
    assign busy = !reset && state_q != IDLE;
    assign protocol_fault = !reset && (hard_now || protocol_q);
    assign parked = !reset && (hard_before_public || storage_parked || dir_parked);
    assign req_ready = !reset && state_q == IDLE && init_done && !parked && media_open
        && ((req_in.valid === 1'b0) || ((req_in.valid === 1'b1) && actor_ok));
    wire req_take = req_in.valid && req_ready;

    assign rsp_out = !reset && state_q == HOLD_RSP ? rsp_q : '0;
    assign rsp_storage_paid = rsp_out.valid && storage_paid_q;
    assign rsp_storage_status = rsp_storage_paid ? storage_status_q : '0;
    assign rsp_dir_paid = rsp_out.valid && dir_paid_q;
    assign rsp_dir_status = rsp_dir_paid ? dir_status_q : '0;
    wire rsp_pay = rsp_out.valid && rsp_ready;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            req_q <= '0;
            rsp_q <= '0;
            read_data_q <= '0;
            read_ce_q <= 1'b0;
            storage_paid_q <= 1'b0;
            storage_status_q <= '0;
            dir_paid_q <= 1'b0;
            dir_status_q <= '0;
            storage_refused_q <= 1'b0;
            dir_refused_q <= 1'b0;
            protocol_q <= 1'b0;
            integrity_q <= 1'b0;
        end else begin
            if (bad_storage)
                storage_refused_q <= 1'b1;
            if (bad_dir)
                dir_refused_q <= 1'b1;
            if (hard_now)
                protocol_q <= 1'b1;

            case (state_q)
                IDLE: if (req_take) begin
                    req_q <= req_in;
                    read_data_q <= '0;
                    read_ce_q <= 1'b0;
                    storage_paid_q <= 1'b0;
                    storage_status_q <= '0;
                    dir_paid_q <= 1'b0;
                    dir_status_q <= '0;
                    state_q <= PREPARE;
                end
                PREPARE: begin
                    // Current gates may stop a new offer, never retract
                    // one already visible or invalidate its accepted debt.
                    if (!request_allowed(req_q) || hard_before_public
                        || (wants_read && (!media_open || !storage_configuration_ok || storage_parked))) begin
                        rsp_q <= terminal(COH_RSP_NACK, '0, 1'b0);
                        state_q <= HOLD_RSP;
                    end else begin
                        state_q <= wants_read ? OFFER_STORAGE : PREPARE_DIR;
                    end
                end
                OFFER_STORAGE: if (storage_take)
                    state_q <= WAIT_STORAGE;
                WAIT_STORAGE: if (storage_pay) begin
                    storage_paid_q <= 1'b1;
                    storage_status_q <= storage_rsp_status;
                    if (storage_receipt_read) begin
                        read_data_q <= storage_rsp_data;
                        read_ce_q <= storage_rsp_ecc_ce;
                        // Even if the media gate now closes, the genuinely
                        // paid data remains retained. A hard fault is not
                        // permission to begin a fresh metadata operation.
                        state_q <= PREPARE_DIR;
                    end else begin
                        if (storage_rsp_status != STOR_MEDIA)
                            integrity_q <= 1'b1;
                        rsp_q <= terminal(storage_rsp_ecc_ue ? COH_RSP_ERR : COH_RSP_NACK,
                            '0, storage_rsp_ecc_ce);
                        state_q <= HOLD_RSP;
                    end
                end
                PREPARE_DIR: begin
                    if (hard_before_public || !dir_configuration_ok || !dir_init_done || dir_parked
                        || (wants_read && !read_owned)) begin
                        rsp_q <= terminal(COH_RSP_NACK, '0, 1'b0);
                        state_q <= HOLD_RSP;
                    end else begin
                        state_q <= OFFER_DIR;
                    end
                end
                OFFER_DIR: if (dir_take)
                    state_q <= WAIT_DIR;
                WAIT_DIR: if (dir_pay) begin
                    dir_paid_q <= 1'b1;
                    dir_status_q <= dir_rsp_status;
                    if (dir_error_shape) begin
                        // COMMIT_UNVERIFIED may follow a real SRAM write.
                        // This only withholds authority, never rolls it back.
                        if (dir_rsp_status inside {DIR_BAD_CMD, DIR_UE, DIR_INTEGRITY, DIR_UNVERIFIED})
                            integrity_q <= 1'b1;
                        rsp_q <= terminal(dir_rsp_ecc_ue ? COH_RSP_ERR : COH_RSP_NACK,
                            '0, dir_rsp_ecc_ce);
                        state_q <= HOLD_RSP;
                    end else begin
                        state_q <= FINALIZE;
                    end
                end
                FINALIZE: begin
                    // Reobserve hard evidence after the directory pays.
                    // A fault registered on that same edge cannot create
                    // new clean authority; no paid edit is rolled back.
                    if (hard_before_public || (wants_read && !read_owned))
                        rsp_q <= terminal(COH_RSP_NACK, '0, 1'b0);
                    else
                        rsp_q <= wants_read ? terminal(COH_RSP_DATA_S, read_data_q, read_ce_q)
                            : terminal(COH_RSP_WB_ACK, '0, 1'b0);
                    state_q <= HOLD_RSP;
                end
                HOLD_RSP: if (rsp_pay)
                    state_q <= IDLE;
                default: begin
                    state_q <= IDLE;
                    protocol_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    wire [586:0] storage_payload = {storage_cmd_op, storage_cmd_id, storage_cmd_src_node,
        storage_cmd_src_die, storage_cmd_addr, storage_cmd_partition, storage_cmd_sector_mask,
        storage_cmd_data, storage_cmd_repl_way, storage_cmd_putm_authorized};
    wire [67:0] dir_payload = {dir_cmd_op, dir_cmd_id, dir_cmd_addr, dir_cmd_partition,
        dir_cmd_requester, dir_cmd_sector_mask};
    wire [$bits(l2_coh_rsp_t)+9:0] result_payload = {rsp_out,
        rsp_storage_paid, rsp_storage_status, rsp_dir_paid, rsp_dir_status};
    wire [1:0] reader_bit = req_q.src_node == 5'd0 ? 2'b01 : 2'b10;
    wire half = req_q.addr[6];

    logic storage_hold_q, dir_hold_q, result_hold_q;
    logic [586:0] held_storage_q;
    logic [67:0] held_dir_q;
    logic [$bits(l2_coh_rsp_t)+9:0] held_result_q;
    logic owed_storage_q, owed_dir_q, proof_dir_q, proof_ue_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            storage_hold_q <= 1'b0;
            dir_hold_q <= 1'b0;
            result_hold_q <= 1'b0;
            held_storage_q <= '0;
            held_dir_q <= '0;
            held_result_q <= '0;
            owed_storage_q <= 1'b0;
            owed_dir_q <= 1'b0;
            proof_dir_q <= 1'b0;
            proof_ue_q <= 1'b0;
        end else begin
            storage_hold_q <= storage_cmd_valid && !storage_cmd_ready;
            dir_hold_q <= dir_cmd_valid && !dir_cmd_ready;
            result_hold_q <= rsp_out.valid && !rsp_ready;
            if (storage_cmd_valid && !storage_cmd_ready) held_storage_q <= storage_payload;
            if (dir_cmd_valid && !dir_cmd_ready) held_dir_q <= dir_payload;
            if (rsp_out.valid && !rsp_ready) held_result_q <= result_payload;
            if (storage_hold_q) assert (storage_cmd_valid && storage_payload == held_storage_q);
            if (dir_hold_q) assert (dir_cmd_valid && dir_payload == held_dir_q);
            if (result_hold_q) assert (rsp_out.valid && result_payload == held_result_q);

            if (req_take) begin
                proof_dir_q <= 1'b0;
                proof_ue_q <= 1'b0;
                assert (!owed_storage_q && !owed_dir_q);
            end
            if (storage_take) owed_storage_q <= 1'b1;
            if (dir_take) owed_dir_q <= 1'b1;
            if (storage_pay) begin
                owed_storage_q <= 1'b0;
                proof_ue_q <= storage_rsp_ecc_ue;
                assert (owed_storage_q && !storage_take && wants_read);
            end
            if (dir_pay) begin
                owed_dir_q <= 1'b0;
                proof_dir_q <= dir_applied || dir_already;
                proof_ue_q <= dir_rsp_ecc_ue;
                assert (owed_dir_q && !dir_take);
                if (dir_applied) begin
                    assert (dir_rsp_after_row.readers[!half] == dir_rsp_before_row.readers[!half]
                        && dir_rsp_after_row.half_live[!half] == dir_rsp_before_row.half_live[!half]);
                    assert ((dir_rsp_before_row.readers[half] ^ dir_rsp_after_row.readers[half]) == reader_bit
                        && ((dir_rsp_after_row.readers[half] & reader_bit) != '0) == wants_read);
                end
            end

            assert (!(storage_cmd_valid && dir_cmd_valid) && !(storage_pay && dir_pay));
            if (storage_cmd_valid) assert (wants_read && request_allowed(req_q));
            if (dir_cmd_valid) assert (request_allowed(req_q) && (!wants_read || read_owned));
            if (state_q == FINALIZE)
                assert (dir_paid_q && proof_dir_q && !owed_dir_q && !rsp_out.valid);
            if (rsp_out.valid) begin
                assert (!req_ready && !storage_cmd_valid && !dir_cmd_valid && !rsp_out.dirty);
                assert (rsp_out.addr == req_q.addr && rsp_out.txn_id == req_q.txn_id
                    && rsp_out.dst_node == req_q.src_node && rsp_out.src_node == L2_NODE_ID_W'(SLICE_INDEX)
                    && rsp_out.sector_mask == req_q.sector_mask);
                assert ((rsp_out.rsp_op == COH_RSP_ERR) == rsp_out.ecc_ue
                    && rsp_out.poison == rsp_out.ecc_ue && (!rsp_out.ecc_ue || proof_ue_q));
                if (rsp_out.rsp_op == COH_RSP_DATA_S) begin
                    assert (wants_read && read_owned && rsp_dir_paid && proof_dir_q
                        && rsp_out.grant_state == MOESI_S && rsp_out.data == read_data_q);
                end else begin
                    assert (rsp_out.grant_state == MOESI_I && rsp_out.data == '0);
                    if (rsp_out.rsp_op == COH_RSP_WB_ACK)
                        assert (!wants_read && !rsp_storage_paid && rsp_dir_paid
                            && rsp_dir_status == DIR_APPLIED && proof_dir_q);
                end
            end
        end
    end
`endif
endmodule
