#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the frozen MOESI FSM and slice into the optional typed storage profile.

The original directory/control sources remain untouched. The generated pair
retains the real order queue, snoop filter, directory SRAM and sharer tracker,
and binds one local lower-sector command at a time to an external typed lane.
Only these exact two inputs and their pinned nonoverlapping spans are accepted.
No stock or default route is selected by the projector.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys


FSM_SOURCE = "VX_l2_moesi_fsm.sv"
SLICE_SOURCE = "VX_l2_coh_slice_top.sv"
MANIFEST_NAME = "paired-sector-typed-slice.json"
RECIPE = "p118-local-no-snoop-typed-slice-v1"
# Inclusive original line spans are only coordinates. Full source and
# interval digests plus exact uniqueness are checked before any replacement.
SPECS = {
    "VX_l2_moesi_fsm.sv": (
        "ac64cce1eca02fa5d4d05a111b14654185fde8facd24f5b330a7e0c229a2925d",
        "VX_l2_moesi_paired_sector_typed_fsm.sv",
        (
            ("F00_MODULE", 4, 4, "3bfa6e59fa567845e89cf2faacfe7d2a1ceb22df1a339237e777573e9a28e8b8"),
            ("F01_CFG_PORTS", 5, 9, "842290fd328be365d7fc32236c0f6db53361e6f28d22e112e03d478ba06d0e83"),
            ("F02_STORAGE_RSP_PORTS", 101, 113, "2fc82beb341d4010aaa326eda256921779e196e5f6417b2793cda974341ba881"),
            ("F03_OWNER_CONTEXT", 203, 212, "7a2812b9d6e796199c014b3c167bf11baaf4dc13dba4ba488d4a9dcb4dc3a4d9"),
            ("F04_EVAL_AND_SETTLEMENT_READY", 482, 495, "5753bd51d6f60757244203713bf46c0c28e1553bc0585c54482e6ce51eef1466"),
            ("F05_TRANSIENT_RESET", 591, 604, "f179153a6c2a806afaef2b5c79dd3e5cc50d83e8f4407ed6296d446912b0a540"),
            ("F06_PUBLIC_FIRE_RETIRE", 708, 710, "c6fbe7bbc66354df874c55c04b9f3bccf39df7cf887b358d4cfe03c26c9b2cc2"),
            ("F07_INITIAL_PREFLIGHT", 714, 766, "160c5ccc0a37d8463fb00817df3409e8dc6d3302376aa29da86cff905826bfaa"),
            ("F08_PLAN_FENCE", 837, 896, "082aabf204d57ada6a904f05685f8fc1e341f243843c14f8552a2c209f8704d2"),
            ("F09_STABLE_STORAGE_OFFER", 987, 1028, "f5eb2851206bcde5fcf9155d29bf96c7bd6ea5f72b65a9949ef7de77d8876ade"),
            ("F10_TYPED_STORAGE_WAIT", 1029, 1065, "ceaff73f4e17ef89e3aeee1f5f3f2ef47afbed65e6b9f9231744956238a15db2"),
            ("F11_REAL_ABORT_AND_COMMIT", 1158, 1211, "202d1d3b02f5a0f3d8a10334b7cb338893f0bf3b10366c2a299e09284d07663d"),
            ("F12_CANONICAL_HELD_RESULT", 1212, 1244, "e96b24177ba29fe8f3aa9c12fdf33eb3284a8ebf0a56384e85d2dbd229299604"),
            ("F13_UNUSED_TAIL", 1266, 1275, "97b4cd7a31e8b9e80ddd4c3f75113298fc0ca3de25b8cdb0eb896b600d4237c8"),
            ("F14_FSM_END", 1276, 1276, "b612108444b2dbdaa84b8acd08ee531139862b57debf86e360b9f73568ce51e4"),
        ),
    ),
    "VX_l2_coh_slice_top.sv": (
        "99b2f44281de486903c0e8a2fa83d89e2ab5b47d686a7f4d53a1a90115370892",
        "VX_l2_coh_paired_sector_typed_slice_top.sv",
        (
            ("T00_MODULE", 4, 4, "23470ccd994fb9a3032e5ffbf33cb1cd7bbaf6e830e4639f38ff89b28be2c985"),
            ("T01_LOCAL_PROFILE_PORTS", 5, 47, "e366bfd4b2adc2e2659a95c7824f9a0e5d2c3fd987da5f479c13a4158336ff68"),
            ("T02_SINGLE_INFLIGHT_QUEUE", 79, 122, "19c55efed80a59f5d4fed476654493117c3c9710b04b9ffa63d8491eef7f613a"),
            ("T03_TYPED_STORAGE_LANE", 421, 524, "bbc3730fa14827f6e84a3f21a18c07a8f6e1b4e37a9a2cdc19538f9d51b44fed"),
            ("T04_FSM_MODULE_AND_PARAMS", 543, 549, "aa076a89eed4d9b69dfcab4b85deaffa9cee9d13604b84a18e1d81baa469e839"),
            ("T05_TYPED_BINDINGS", 616, 655, "f14366e0fb2b56f7d7c0441c3ee2e4347cc043fdc0f554d020705bb3fec131ea"),
            ("T06_EXCLUSIVE_BACKING", 682, 713, "b0ff7702ac71a67f79e76cf5b262885e8f5259e6452bf0c76045548f86ff3fb4"),
            ("T07_ELIMINATE_RESPONSE_BORROW", 714, 745, "c4fb3c582844496e1ca1eabfb50dcfe0c1d4ee9eb3006ecbadf77e98bc511b5b"),
            ("T08_TRUTHFUL_FILTER_COUNTER", 757, 761, "0a03db4bba5b9cf4a590f2be2d782d3cfc8a4edfb8601f7f1bdf858f3d2d17f0"),
            ("T09_REAL_ECC_AGGREGATE", 793, 806, "5d317185e7cc765d2e9cceeb4b3406ffbe6ed4f6db4fcf867e2995d4e5ff9a19"),
            ("T10_STATIC_CONFIG", 52, 52, "d799e2ab2c11c9bfecbb0d63669a1ce92c3a9facfeafd37c5fc558dd8fd8d544"),
            ("T11_OLD_FILL_READY", 527, 527, "bed0377f3a8bac4215e053497c8667f87a86075acfe63508726ea69f5118e8f5"),
            ("T12_OLD_BUF_COUNT", 876, 876, "a429592556a819cce057b87709e5fdf0ef7f02e5bc33002eafbe391aa3872946"),
            ("T13_SLICE_END", 883, 883, "b612108444b2dbdaa84b8acd08ee531139862b57debf86e360b9f73568ce51e4"),
        ),
    ),
}
# Sealed generated digest values; original input digests are separate above.
EXPECTED = {
    "VX_l2_moesi_fsm.sv": "ab0a53f2dc8158042ac2e64ca3685ce49ab5ef82192c913da8b89df3017b1482",
    "VX_l2_coh_slice_top.sv": "6d59ec987c971f9f2f8e940dbb5918aed569322f93b3268a51646c9c8d6ea093"
}


FSM_REPLACEMENTS = {
    "F00_MODULE": b"module VX_l2_moesi_paired_sector_typed_fsm #(\n",
    "F01_CFG_PORTS": b"""    parameter int SF_WAYS = VX_l2_moesi_pkg::L2_SIM_SF_WAYS,
    parameter int SLICE_ID = 0,
    parameter logic [2:0] TRUSTED_PARTITION = '0,
    parameter logic [47:0] WINDOW_BASE = '0,
    parameter logic [47:0] WINDOW_END = '0
) (
    input  logic                                   clk,
    input  logic                                   reset,
    input  logic                                   local_die_id,
    input  logic                                   storage_parked,
""",
    "F02_STORAGE_RSP_PORTS": b"""    input  logic                                   slc_rsp_valid,
    output logic                                   slc_rsp_ready,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] slc_rsp_txn_id,
    input  logic                                   slc_rsp_dirty,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] slc_rsp_rdata,
    input  logic                                   slc_rsp_ecc_ce,
    input  logic                                   slc_rsp_ecc_ue,
    input  VX_l2_moesi_pkg::coh_req_op_e           storage_rsp_op,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] storage_rsp_src_node,
    input  logic                                   storage_rsp_src_die,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    storage_rsp_addr,
    input  logic [2:0]                             storage_rsp_partition,
    input  logic [1:0]                             storage_rsp_sector_mask,
    input  logic [3:0]                             storage_rsp_status,
    output VX_l2_moesi_pkg::coh_req_op_e           storage_cmd_op,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] storage_cmd_src_node,
    output logic                                   storage_cmd_src_die,
    output logic                                   storage_cmd_putm_authorized,
    output logic                                   profile_protocol_fault,
    output logic [2:0]                             rsp_reason,
    output logic                                   rsp_storage_valid,
    output logic [3:0]                             rsp_storage_status,
""",
    "F03_OWNER_CONTEXT": b"""    logic                       l2_hit_r;
    logic                       mshr_alloc_done_r;
    logic                       poison_r;
    logic                       ecc_ce_r;
    logic                       ecc_ue_r;
    logic                       race_nack_r;
    logic                       slc_amo_after_fill_r;
    logic                       is_wb_commit_r;
    logic                       back_inv_wb_pend_r;
    logic                       ord_active_r;

    localparam logic [2:0] PROFILE_OK = 3'd0, PROFILE_SHAPE = 3'd1, PROFILE_CAP = 3'd2,
        PROFILE_OWNER = 3'd3, PROFILE_RECALL = 3'd4, PROFILE_STORAGE = 3'd5,
        PROFILE_DIRTY_READ = 3'd6, PROFILE_DIR_INTEGRITY = 3'd7;
    // Exact terminal-kind ABI of VX_l2_coherent_typed_storage_lane.
    localparam logic [3:0] READ_HIT = 4'd0, READ_FILLED = 4'd1, DIRTY_RESIDENT = 4'd2,
        DIRECT_WRITE_COMMITTED = 4'd3, PROTOCOL_ERROR = 4'd13;
    localparam logic [48:0] PHYSICAL_END = 49'h1_0000_0000;
    localparam logic [L2_MAX_SHARERS-1:0] LOCAL_SHARERS = L2_MAX_SHARERS'(3);
    logic [2:0] profile_reason_r;
    logic profile_status_valid_r, profile_putm_authorized_r, profile_refused_r;
    logic [3:0] profile_status_r;
""",
    "F04_EVAL_AND_SETTLEMENT_READY": b"""    wire profile_eval_read = eval_req.op == COH_REQ_GETS || eval_req.op == COH_REQ_GETM;
    wire profile_eval_home = 1'(l2_hash_slice_id(eval_req.addr, 1'b0));
    wire [48:0] profile_eval_end = {1'b0, eval_req.addr} + 49'd64;
    wire profile_eval_shape = !local_die_id && !eval_req.src_die && eval_req.src_node < L2_NODE_ID_W'(2)
        && !eval_req.poison && (profile_eval_read || eval_req.op == COH_REQ_PUTM)
        && eval_req.amo_op == L2_AMO_NONE && eval_req.cmp_data == '0
        && (!profile_eval_read || eval_req.wdata == '0)
        && eval_req.addr[6:0] == 0 && eval_req.sector_mask == 2'b01
        && eval_req.mig_part_id == TRUSTED_PARTITION && profile_eval_home == 1'(SLICE_ID)
        && {1'b0, eval_req.addr} >= {1'b0, WINDOW_BASE}
        && profile_eval_end <= {1'b0, WINDOW_END} && profile_eval_end <= PHYSICAL_END;
    wire profile_eval_hit = eval_dir_hit && eval_dir_entry.valid
        && eval_dir_entry.line_tag == eval_req.addr[L2_PA_W-1:7];
    wire [L2_MAX_SHARERS-1:0] profile_eval_src_mask = L2_MAX_SHARERS'(1) << eval_req.src_node;
    wire profile_eval_owned = profile_eval_hit && eval_dir_entry.state == DIR_ST_M
        && eval_dir_entry.owner_node == eval_req.src_node && eval_dir_entry.sharer_vec == profile_eval_src_mask;
    wire profile_eval_capacity = !eval_capacity_stall && !eval_need_back_inv
        && (profile_eval_hit || (eval_need_alloc && !eval_dir_hit && !eval_dir_entry.valid));

    wire profile_req_read = req_r.op == COH_REQ_GETS || req_r.op == COH_REQ_GETM;
    wire profile_read_kind = storage_rsp_status == READ_HIT || storage_rsp_status == READ_FILLED;
    wire profile_write_kind = storage_rsp_status == DIRTY_RESIDENT || storage_rsp_status == DIRECT_WRITE_COMMITTED;
    wire profile_error_kind = storage_rsp_status > DIRECT_WRITE_COMMITTED && storage_rsp_status <= PROTOCOL_ERROR;
    wire profile_result_shape = ((profile_req_read && profile_read_kind)
            || (req_r.op == COH_REQ_PUTM && profile_write_kind) || profile_error_kind)
        && (profile_read_kind || (slc_rsp_rdata == '0 && slc_rsp_dirty == (storage_rsp_status == DIRTY_RESIDENT)));
    // FSM_SLC_WAIT follows the offer, not the accept. The original valid
    // register clears only after a real take; no same-edge reply credit.
    wire profile_match = !reset && stage_r == FSM_SLC_WAIT && !slc_cmd_valid_r && !profile_refused_r
        && slc_rsp_txn_id == req_r.txn_id && storage_rsp_op == req_r.op && storage_rsp_addr == req_r.addr
        && storage_rsp_partition == req_r.mig_part_id && storage_rsp_sector_mask == req_r.sector_mask
        && storage_rsp_src_node == req_r.src_node && storage_rsp_src_die == req_r.src_die
        && profile_result_shape;
    wire profile_refuse_now = !reset && slc_rsp_valid && !profile_match;

    assign eval_ready         = !reset && stage_r == FSM_IDLE && !coh_rsp_out_r.valid
                                 && !ord_retire_valid_r && !profile_refused_r && !slc_rsp_valid;
    assign ack_done_ready     = ((stage_r == FSM_SNOOP_WAIT) || (stage_r == FSM_BACK_INV_WAIT)) &&
                                 !snp_cmd_valid_r && !ack_arm_valid_r;
    assign slc_rsp_ready      = slc_rsp_valid && profile_match;
    assign mem_fill_rsp_ready = (stage_r == FSM_MEM_FILL_WAIT);
    assign storage_cmd_op = req_r.op;
    assign storage_cmd_src_node = req_r.src_node;
    assign storage_cmd_src_die = req_r.src_die;
    assign storage_cmd_putm_authorized = profile_putm_authorized_r;
    assign profile_protocol_fault = !reset && (profile_refused_r || profile_refuse_now);
    assign rsp_reason = coh_rsp_out_r.valid ? profile_reason_r : PROFILE_OK;
    assign rsp_storage_valid = coh_rsp_out_r.valid && profile_status_valid_r;
    assign rsp_storage_status = rsp_storage_valid ? profile_status_r : '0;

""",
    "F05_TRANSIENT_RESET": b"""            data_buf_r              <= '0;
            sector_mask_r           <= 2'b11;
            have_data_r             <= 1'b0;
            data_is_dirty_r         <= 1'b0;
            l2_hit_r                <= 1'b0;
            mshr_alloc_done_r       <= 1'b0;
            poison_r                <= 1'b0;
            ecc_ce_r                <= 1'b0;
            ecc_ue_r                <= 1'b0;
            race_nack_r             <= 1'b0;
            slc_amo_after_fill_r    <= 1'b0;
            is_wb_commit_r          <= 1'b0;
            back_inv_wb_pend_r      <= 1'b0;
            ord_active_r            <= 1'b0;
            profile_reason_r         <= PROFILE_OK;
            profile_status_valid_r   <= 1'b0;
            profile_putm_authorized_r <= 1'b0;
            profile_refused_r        <= 1'b0;
            profile_status_r         <= '0;
""",
    "F06_PUBLIC_FIRE_RETIRE": b"""            if (profile_refuse_now)
                profile_refused_r <= 1'b1;
            if (stage_r == FSM_SEND_RSP && dir_upd_valid_r && dir_upd_ready) begin
                trk_check_valid_r <= 1'b1;
                trk_check_entry_r <= dir_upd_entry_r;
            end
            if (coh_rsp_out_r.valid && coh_rsp_out_ready) begin
                coh_rsp_out_r.valid <= 1'b0;
                if (ord_active_r) begin
                    ord_retire_valid_r  <= 1'b1;
                    ord_retire_addr_r   <= req_r.addr;
                    ord_retire_txn_id_r <= req_r.txn_id;
                    ord_active_r        <= 1'b0;
                end
            end
""",

    "F07_INITIAL_PREFLIGHT": b"""                FSM_IDLE: begin
                    if (eval_valid && eval_ready) begin
                        moesi_dir_state_e order_st;
                        logic [2:0] preflight;
                        preflight = PROFILE_OK;
                        if (!profile_eval_shape)
                            preflight = PROFILE_SHAPE;
                        else if (eval_ecc_ue || eval_dir_entry.poison)
                            preflight = PROFILE_DIR_INTEGRITY;
                        else if (eval_req.op == COH_REQ_PUTM && !profile_eval_owned)
                            preflight = PROFILE_OWNER;
                        else if (!profile_eval_capacity)
                            preflight = PROFILE_CAP;
                        else if (storage_parked)
                            preflight = PROFILE_STORAGE;
                        order_st = preflight == PROFILE_OK
                            ? calc_transient_state(eval_dir_entry.state, eval_req.op, 1'b0) : DIR_ST_II_A;

                        req_r                    <= eval_req;
                        dir_hit_r                <= profile_eval_hit;
                        dir_way_r                <= profile_eval_hit ? eval_dir_way : eval_alloc_way;
                        dir_ent_r                <= eval_dir_entry;
                        need_back_inv_r          <= eval_need_alloc && eval_need_back_inv;
                        vic_ent_r                <= eval_victim_entry;
                        vic_addr_r               <= eval_victim_addr;
                        cap_stall_r              <= eval_capacity_stall;
                        data_buf_r               <= eval_req.wdata;
                        sector_mask_r            <= eval_req.sector_mask;
                        have_data_r              <= eval_req.op == COH_REQ_PUTM;
                        data_is_dirty_r          <= 1'b0;
                        l2_hit_r                 <= 1'b0;
                        mshr_alloc_done_r        <= 1'b0;
                        poison_r                 <= 1'b0;
                        ecc_ce_r                 <= eval_ecc_ce;
                        ecc_ue_r                 <= eval_ecc_ue;
                        race_nack_r              <= 1'b0;
                        slc_amo_after_fill_r     <= 1'b0;
                        is_wb_commit_r           <= 1'b0;
                        back_inv_wb_pend_r       <= 1'b0;
                        profile_reason_r         <= preflight;
                        profile_status_valid_r   <= 1'b0;
                        profile_status_r         <= '0;
                        profile_putm_authorized_r <= preflight == PROFILE_OK && eval_req.op == COH_REQ_PUTM
                                                  && profile_eval_owned;

                        perf_req_valid_r         <= 1'b1;
                        perf_req_op_r            <= eval_req.op;
                        perf_mshr_stall_r        <= preflight == PROFILE_CAP && eval_capacity_stall;
                        // The original queue already issued this exact record.
                        // Reserve real order context even for a negative reply;
                        // this does not create a directory transient.
                        ord_alloc_valid_r        <= 1'b1;
                        ord_alloc_addr_r         <= eval_req.addr;
                        ord_alloc_txn_id_r       <= eval_req.txn_id;
                        ord_alloc_state_r        <= order_st;
                        ord_active_r             <= 1'b1;
                        stage_r                  <= preflight == PROFILE_OK ? FSM_PLAN_LOOKUP : FSM_SEND_RSP;
                    end
                end

""",
    "F08_PLAN_FENCE": b"""                FSM_PLAN_LOOKUP: begin
                    moesi_dir_state_e t_st;
                    moesi_dir_state_e f_st;
                    logic             is_cur_own;
                    logic [2:0]       blocked;
                    logic [L2_MAX_SHARERS-1:0] caller_mask;

                    caller_mask = L2_MAX_SHARERS'(1) << req_r.src_node;
                    blocked = PROFILE_OK;
                    if (storage_parked)
                        blocked = PROFILE_STORAGE;
                    else if (trk_snoop_needed || trk_snoop_tgt_mask != '0
                        // Even a same-owner return here could use stale
                        // LLC/media bytes while the core owns newer data.
                        || (profile_req_read && dir_hit_r
                            && (dir_ent_r.state != DIR_ST_S || dir_ent_r.owner_node != '0
                                || dir_ent_r.sharer_vec == '0
                                || |(dir_ent_r.sharer_vec & ~LOCAL_SHARERS)
                                || (req_r.op == COH_REQ_GETM && |(dir_ent_r.sharer_vec & ~caller_mask)))))
                        blocked = PROFILE_RECALL;

                    if (blocked != PROFILE_OK) begin
                        profile_reason_r <= blocked;
                        stage_r          <= FSM_SEND_RSP;
                    end else begin
                        is_cur_own = profile_putm_authorized_r;
                        // GETS(I) is intentionally Shared, not the legacy
                        // speculative Exclusive grant. Keep the real tracker
                        // sharer set and clear its proposed new E owner.
                        t_st = calc_transient_state(dir_ent_r.state, req_r.op, 1'b0);
                        f_st = calc_final_state(dir_ent_r.state, req_r.op, trk_next_sharer_vec,
                                                1'b0, 1'b0, is_cur_own);
                        trans_state_r    <= t_st;
                        final_state_r    <= f_st;
                        grant_stable_r   <= dir_to_stable_grant(req_r.op, f_st, dir_ent_r.state, 1'b0);
                        snp_mask_r       <= '0;
                        snp_op_r         <= COH_SNP_NONE;
                        snp_needed_r     <= 1'b0;
                        next_sharers_r   <= trk_next_sharer_vec;
                        next_owner_r     <= req_r.op == COH_REQ_GETS ? '0 : trk_next_owner_node;
                        next_dirty_llc_r <= 1'b0;

                        if (!l2_state_is_stable(t_st)) begin
                            dir_upd_valid_r              <= 1'b1;
                            dir_upd_addr_r               <= req_r.addr;
                            dir_upd_way_r                <= dir_way_r;
                            dir_upd_entry_r              <= dir_ent_r;
                            dir_upd_entry_r.valid        <= 1'b1;
                            dir_upd_entry_r.state        <= t_st;
                            dir_upd_entry_r.line_tag     <= req_r.addr[L2_PA_W-1:7];
                            dir_upd_entry_r.sf_tracked   <= 1'b1;
                        end
                        stage_r <= FSM_SLC_CMD;
                    end
                end

""",
    "F09_STABLE_STORAGE_OFFER": b"""                FSM_SLC_CMD: begin
                    if (!slc_cmd_valid_r && !dir_upd_valid_r) begin
                        if (storage_parked) begin
                            // No storage offer has escaped yet. Settle the
                            // original ordered transaction by restoring first.
                            profile_reason_r <= PROFILE_STORAGE;
                            stage_r          <= FSM_DIR_COMMIT;
                        end else begin
                            slc_cmd_valid_r       <= 1'b1;
                            slc_cmd_txn_id_r      <= req_r.txn_id;
                            slc_cmd_addr_r        <= req_r.addr;
                            slc_cmd_sector_mask_r <= req_r.sector_mask;
                            slc_cmd_mig_part_id_r <= req_r.mig_part_id;
                            slc_cmd_cmp_data_r    <= '0;
                            slc_cmd_amo_op_r      <= L2_AMO_NONE;
                            slc_cmd_dtype_r       <= req_r.dtype;
                            slc_cmd_is_write_r    <= req_r.op == COH_REQ_PUTM;
                            slc_cmd_is_fill_r     <= 1'b0;
                            slc_cmd_is_evict_r    <= 1'b0;
                            slc_cmd_is_amo_r      <= 1'b0;
                            slc_cmd_wdata_r       <= (req_r.op == COH_REQ_PUTM) ? req_r.wdata : '0;
                            stage_r               <= FSM_SLC_WAIT;
                        end
                    end
                end

""",
    "F10_TYPED_STORAGE_WAIT": b"""                FSM_SLC_WAIT: begin
                    if (slc_rsp_valid && slc_rsp_ready) begin
                        profile_status_valid_r <= 1'b1;
                        profile_status_r       <= storage_rsp_status;
                        ecc_ce_r               <= ecc_ce_r || slc_rsp_ecc_ce;
                        ecc_ue_r               <= ecc_ue_r || slc_rsp_ecc_ue;
                        perf_ecc_ce_r          <= slc_rsp_ecc_ce;
                        perf_ecc_ue_r          <= slc_rsp_ecc_ue;

                        if (slc_rsp_ecc_ue || profile_error_kind) begin
                            profile_reason_r <= PROFILE_STORAGE;
                        end else if (profile_req_read && profile_read_kind) begin
                            l2_hit_r       <= storage_rsp_status == READ_HIT;
                            perf_l2_hit_r  <= storage_rsp_status == READ_HIT;
                            perf_l2_miss_r <= storage_rsp_status == READ_FILLED;
                            if (slc_rsp_dirty) begin
                                profile_reason_r <= PROFILE_DIRTY_READ;
                            end else begin
                                data_buf_r      <= slc_rsp_rdata;
                                have_data_r     <= 1'b1;
                                data_is_dirty_r <= 1'b0;
                            end
                        end else begin
                            // Only the exact accepted PUTM terminal reaches
                            // here. A direct media commit owns no dirty row.
                            is_wb_commit_r   <= storage_rsp_status == DIRTY_RESIDENT;
                            next_dirty_llc_r <= storage_rsp_status == DIRTY_RESIDENT;
                            perf_wb_commit_r <= 1'b1;
                        end
                        // READ_FILLED already owns the real P117/P97 fill;
                        // neither it nor a failure creates a legacy MSHR.
                        stage_r <= FSM_DIR_COMMIT;
                    end
                end

""",
    "F11_REAL_ABORT_AND_COMMIT": b"""                FSM_DIR_COMMIT: begin
                    if (!dir_upd_valid_r && !slc_cmd_valid_r) begin
                        l2_dir_entry_t commit_ent;

                        if (profile_reason_r != PROFILE_OK) begin
                            // Exact old hit state, or invalidate the vacant
                            // slot used by an actual fresh allocation. Never
                            // poison or release a retained owner on failure.
                            if (dir_hit_r && dir_ent_r.valid) begin
                                commit_ent = dir_ent_r;
                            end else begin
                                commit_ent = '0;
                                commit_ent.state = DIR_ST_I;
                            end
                        end else begin
                            commit_ent.valid        = (final_state_r != DIR_ST_I);
                            commit_ent.state        = final_state_r;
                            commit_ent.line_tag     = req_r.addr[L2_PA_W-1:7];
                            commit_ent.owner_node   = next_owner_r;
                            commit_ent.sharer_vec   = next_sharers_r;
                            commit_ent.dirty_in_llc = next_dirty_llc_r || is_wb_commit_r;
                            commit_ent.sf_tracked   = 1'b1;
                            commit_ent.rrpv         = 2'd0;
                            commit_ent.poison       = 1'b0;
                        end
                        dir_upd_valid_r   <= 1'b1;
                        dir_upd_addr_r    <= req_r.addr;
                        dir_upd_way_r     <= dir_way_r;
                        dir_upd_entry_r   <= commit_ent;
                        stage_r <= FSM_SEND_RSP;
                    end
                end

""",
    "F12_CANONICAL_HELD_RESULT": b"""                FSM_SEND_RSP: begin
                    if (!dir_upd_valid_r && !coh_rsp_out_r.valid) begin
                        moesi_stable_e eff_grant;
                        coh_rsp_op_e   eff_op;
                        logic          data_reply;

                        eff_grant = profile_reason_r == PROFILE_OK ? grant_stable_r : MOESI_I;
                        eff_op = profile_reason_r == PROFILE_OK
                            ? choose_rsp_op(req_r.op, eff_grant, 1'b0, 1'b0, 1'b0) : COH_RSP_NACK;
                        data_reply = eff_op == COH_RSP_DATA_S || eff_op == COH_RSP_DATA_M;

                        coh_rsp_out_r.valid       <= 1'b1;
                        coh_rsp_out_r.txn_id      <= req_r.txn_id;
                        coh_rsp_out_r.src_node    <= {4'd0, local_die_id};
                        coh_rsp_out_r.dst_node    <= req_r.src_node;
                        coh_rsp_out_r.rsp_op      <= eff_op;
                        coh_rsp_out_r.grant_state <= eff_grant;
                        coh_rsp_out_r.addr        <= req_r.addr;
                        coh_rsp_out_r.data        <= data_reply ? data_buf_r : '0;
                        coh_rsp_out_r.sector_mask <= sector_mask_r;
                        coh_rsp_out_r.dirty       <= 1'b0;
                        coh_rsp_out_r.ecc_ce      <= ecc_ce_r;
                        coh_rsp_out_r.ecc_ue      <= ecc_ue_r;
                        coh_rsp_out_r.poison      <= 1'b0;
                        stage_r                  <= FSM_IDLE;
                    end
                end

""",
}

SLICE_REPLACEMENTS = {
    "T00_MODULE": b"module VX_l2_coh_paired_sector_typed_slice_top #(\n",
    "T01_LOCAL_PROFILE_PORTS": b"""    parameter int SLICE_ID = 0,
    parameter logic [2:0] TRUSTED_PARTITION = '0,
    parameter logic [47:0] WINDOW_BASE = '0,
    parameter logic [47:0] WINDOW_END = '0,
    parameter logic [1:0] REPL_WAY = '0
) (
    input  logic                                   clk,
    input  logic                                   reset,
    input  logic                                   storage_admit,
    input  logic                                   storage_parked,
    output logic                                   configuration_ok,
    output logic                                   profile_busy,
    output logic                                   profile_protocol_fault,

    input  VX_l2_moesi_pkg::l2_coh_req_t           req_in,
    output logic                                   req_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t           rsp_out,
    input  logic                                   rsp_out_ready,
    output logic [2:0]                             rsp_reason,
    output logic                                   rsp_storage_valid,
    output logic [3:0]                             rsp_storage_status,

    output logic                                   storage_cmd_valid,
    input  logic                                   storage_cmd_ready,
    output VX_l2_moesi_pkg::coh_req_op_e           storage_cmd_op,
    output logic [7:0]                             storage_cmd_id,
    output logic [4:0]                             storage_cmd_src_node,
    output logic                                   storage_cmd_src_die,
    output logic [47:0]                            storage_cmd_addr,
    output logic [2:0]                             storage_cmd_partition,
    output logic [1:0]                             storage_cmd_sector_mask,
    output logic [511:0]                           storage_cmd_data,
    output logic [1:0]                             storage_cmd_repl_way,
    output logic                                   storage_cmd_putm_authorized,

    input  logic                                   storage_rsp_valid,
    output logic                                   storage_rsp_ready,
    input  logic [3:0]                             storage_rsp_status,
    input  VX_l2_moesi_pkg::coh_req_op_e           storage_rsp_op,
    input  logic [7:0]                             storage_rsp_id,
    input  logic [4:0]                             storage_rsp_src_node,
    input  logic                                   storage_rsp_src_die,
    input  logic [47:0]                            storage_rsp_addr,
    input  logic [2:0]                             storage_rsp_partition,
    input  logic [1:0]                             storage_rsp_sector_mask,
    input  logic [1:0]                             storage_rsp_way,
    input  logic [511:0]                           storage_rsp_data,
    input  logic                                   storage_rsp_dirty,
    input  logic                                   storage_rsp_ecc_ce,
    input  logic                                   storage_rsp_ecc_ue,

    output VX_l2_moesi_pkg::l2_ecc_status_t        ecc_status_out,
    output VX_l2_moesi_pkg::l2_perf_cnt_t          perf_cnt_out,
    output logic                                   dir_obs_upd_valid_out,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    dir_obs_upd_addr_out,
    output VX_l2_moesi_pkg::moesi_dir_state_e      dir_obs_prev_state_out,
    output VX_l2_moesi_pkg::l2_dir_entry_t         dir_obs_new_entry_out,
    output VX_l2_moesi_pkg::coh_req_op_e           dir_obs_cause_op_out,
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] dir_obs_cur_sharer_vec_out,
    output VX_l2_moesi_pkg::moesi_dir_state_e      dir_obs_cur_dir_state_out
);
""",
    "T03_TYPED_STORAGE_LANE": b"""    // The sole data plane is the separately mounted typed backend lane.
    // Do not instantiate an old SLC, old fill, or a shadow data directory.
    logic legacy_slc_write, legacy_slc_fill, legacy_slc_evict, legacy_slc_amo;
    logic legacy_mshr_alloc, legacy_mshr_retire;
    assign storage_cmd_repl_way = REPL_WAY;
    `UNUSED_VAR (storage_rsp_way)

    // Truthful transaction counters are driven by the real typed
    // settlement events below. No independent legacy SLC snapshots.
    wire [31:0] slc_atomic_ops = '0;
    wire [31:0] slc_wb_count = '0;
    wire l2_ecc_status_t slc_ecc_status = '0;

""",
    "T04_FSM_MODULE_AND_PARAMS": b"""    VX_l2_moesi_paired_sector_typed_fsm #(
        .SF_WAYS                    (SF_WAYS),
        .SLICE_ID                   (SLICE_ID),
        .TRUSTED_PARTITION          (TRUSTED_PARTITION),
        .WINDOW_BASE                (WINDOW_BASE),
        .WINDOW_END                 (WINDOW_END)
    ) u_moesi_fsm (
        .clk                       (clk),
        .reset                     (reset),
        .local_die_id              (local_die_id),
        .storage_parked            (storage_parked),
        .repl_policy               (repl_policy),
""",
    "T05_TYPED_BINDINGS": b"""        .slc_cmd_valid             (storage_cmd_valid),
        .slc_cmd_ready             (storage_cmd_ready),
        .slc_cmd_is_write          (legacy_slc_write),
        .slc_cmd_is_fill           (legacy_slc_fill),
        .slc_cmd_is_evict          (legacy_slc_evict),
        .slc_cmd_is_amo            (legacy_slc_amo),
        `UNUSED_PIN (slc_cmd_amo_op),
        `UNUSED_PIN (slc_cmd_dtype),
        `UNUSED_PIN (slc_repl_policy),
        .slc_cmd_txn_id            (storage_cmd_id),
        .slc_cmd_addr              (storage_cmd_addr),
        .slc_cmd_sector_mask       (storage_cmd_sector_mask),
        .slc_cmd_wdata             (storage_cmd_data),
        `UNUSED_PIN (slc_cmd_cmp_data),
        .slc_cmd_mig_part_id       (storage_cmd_partition),
        `UNUSED_PIN (slc_cmd_way_override),
        `UNUSED_PIN (slc_cmd_way_override_en),
        .slc_rsp_valid             (storage_rsp_valid),
        .slc_rsp_ready             (storage_rsp_ready),
        .slc_rsp_txn_id            (storage_rsp_id),
        .slc_rsp_dirty             (storage_rsp_dirty),
        .slc_rsp_rdata             (storage_rsp_data),
        .slc_rsp_ecc_ce            (storage_rsp_ecc_ce),
        .slc_rsp_ecc_ue            (storage_rsp_ecc_ue),
        .storage_rsp_op            (storage_rsp_op),
        .storage_rsp_src_node      (storage_rsp_src_node),
        .storage_rsp_src_die       (storage_rsp_src_die),
        .storage_rsp_addr          (storage_rsp_addr),
        .storage_rsp_partition     (storage_rsp_partition),
        .storage_rsp_sector_mask   (storage_rsp_sector_mask),
        .storage_rsp_status        (storage_rsp_status),
        .storage_cmd_op            (storage_cmd_op),
        .storage_cmd_src_node      (storage_cmd_src_node),
        .storage_cmd_src_die       (storage_cmd_src_die),
        .storage_cmd_putm_authorized (storage_cmd_putm_authorized),
        .profile_protocol_fault    (profile_protocol_fault),
        .rsp_reason                (rsp_reason),
        .rsp_storage_valid         (rsp_storage_valid),
        .rsp_storage_status        (rsp_storage_status),
        .slc_mshr_alloc_valid      (legacy_mshr_alloc),
        .slc_mshr_alloc_ready      (1'b0),
        `UNUSED_PIN (slc_mshr_alloc_entry),
        .slc_mshr_retire_valid     (legacy_mshr_retire),
        `UNUSED_PIN (slc_mshr_retire_txn_id),
        .slc_mshr_full             (1'b0),
        .mem_fill_req              (fsm_fill_mem_req),
        .mem_fill_req_ready        (1'b0),
        .mem_fill_rsp              ('0),
        `UNUSED_PIN (mem_fill_rsp_ready),
""",
    "T06_EXCLUSIVE_BACKING": b"""    // No legacy fill request/return dispatcher in the optional slice.
    // Leave old unsupported producer READY low; never manufacture a pay.
    `UNUSED_VAR (fsm_fill_mem_req)
    `UNUSED_VAR (legacy_slc_write)
    `UNUSED_VAR (legacy_slc_fill)
    `UNUSED_VAR (legacy_slc_evict)
    `UNUSED_VAR (legacy_slc_amo)
    `UNUSED_VAR (legacy_mshr_alloc)
    `UNUSED_VAR (legacy_mshr_retire)

""",
    "T07_ELIMINATE_RESPONSE_BORROW": b"""    // A race result is not authorized to spend the original public slot.
    assign rsp_out = fsm_coh_rsp_out;
    assign fsm_coh_rsp_out_ready = rsp_out_ready;
    assign race_rsp_ready = 1'b0;
    `UNUSED_VAR (race_rsp_out)

""",
    "T08_TRUTHFUL_FILTER_COUNTER": b"""    assign race_resolved_pulse_w = race_synth_ack_valid || race_upgrade_loser_nack;
    assign sf_hit_pulse_w        = sf_eval_valid && sf_eval_ready && sf_eval_dir_hit;
    assign sf_filt_pulse_w       = sf_eval_valid && sf_eval_ready && sf_eval_snoop_filtered;
    // Looking at a blocked candidate did not perform a directory eviction.
    assign sf_evict_pulse_w      = 1'b0;

""",
    "T09_REAL_ECC_AGGREGATE": b"""    // Typed bank ECC and raw directory ECC contribute only genuine events.
    // The existing location fields describe directory syndrome when valid;
    // the typed backend does not export a bank syndrome/location.
    always_comb begin
        ecc_status_out = '0;
        ecc_status_out.ce_detected = perf_ecc_ce || dir_ecc_ce_pulse;
        ecc_status_out.ue_detected = perf_ecc_ue || dir_ecc_ue_pulse;
        if (dir_ecc_ue_pulse || dir_ecc_ce_pulse) begin
            ecc_status_out.last_syndrome = dir_ecc_last_syn;
            ecc_status_out.last_set      = dir_ecc_last_set;
            ecc_status_out.last_way      = dir_ecc_last_way;
        end
        ecc_status_out.ce_total = perf_cnt_out.ecc_ce_count;
        ecc_status_out.ue_total = perf_cnt_out.ecc_ue_count;
    end

""",
}

SLICE_PRIVATE_CONFIG = b"""    // Only two local slices, four directory ways/eight sets. Keep the
    // genuine stock order table and SF; one profile transaction is public.
    localparam int SF_SETS = 8;
    localparam int SF_WAYS = 4;
    localparam int MSHR_DEPTH = 2; // existing order active table width, not a legacy fill MSHR
    localparam bit PROFILE_GEOMETRY = (SLICE_ID == 0 || SLICE_ID == 1)
        && L2_PA_W == 48 && L2_NODE_ID_W == 5 && L2_TXN_ID_W == 8 && L2_SECTOR_BITS == 512
        && WINDOW_BASE[6:0] == 0 && WINDOW_END[5:0] == 0 && WINDOW_BASE < WINDOW_END
        && {1'b0, WINDOW_END} <= 49'h1_0000_0000
        && (WINDOW_BASE >> 12) == ((WINDOW_END - 48'd1) >> 12);
    wire local_die_id = 1'b0;
    localparam l2_repl_policy_e repl_policy = L2_REPL_SRRIP;
    wire ecc_inj_en = 1'b0;
    wire [71:0] ecc_inj_mask = '0;
    wire l2_coh_rsp_t snp_rsp_in = '0;
    logic snp_rsp_ready;
    l2_coh_snp_t snp_out;
    wire snp_out_ready = 1'b0;
    `UNUSED_VAR (snp_rsp_ready)
    `UNUSED_VAR (snp_out)
    assign configuration_ok = PROFILE_GEOMETRY;

"""

SLICE_QUEUE_OWNER = b"""    logic profile_owned_q;
    logic order_req_ready;
    l2_coh_req_t order_req_in;
    wire profile_fresh = !reset && configuration_ok && storage_admit && !storage_parked
        && !profile_protocol_fault && !profile_owned_q && !ord_retire_valid;
    assign req_ready = profile_fresh && order_req_ready;
    assign profile_busy = !reset && (profile_owned_q || ord_retire_valid);
    // Queue READY is its original free-slot indication, independent of
    // valid. Pass a joint capture, not a retriable internal stalled offer.
    always_comb begin
        order_req_in = req_in;
        order_req_in.valid = req_in.valid && req_ready;
    end
    always_ff @(posedge clk) begin
        if (reset)
            profile_owned_q <= 1'b0;
        else if (req_in.valid && req_ready)
            profile_owned_q <= 1'b1;
        else if (rsp_out.valid && rsp_out_ready)
            profile_owned_q <= 1'b0;
    end

"""


FSM_REPLACEMENTS.update({
    "F13_UNUSED_TAIL": b"""    `UNUSED_VAR (ack_done_txn_id)
    `UNUSED_VAR (trk_next_dirty_in_llc)
    `UNUSED_VAR (trk_allow_exclusive_grant)
    // The no-snoop typed path does not consume the legacy opcode or the
    // legacy dirty/race bookkeeping. Retain their frozen declarations.
    `UNUSED_VAR (trk_snoop_op)
    `UNUSED_VAR (data_is_dirty_r)
    `UNUSED_VAR (race_nack_r)
    `UNUSED_VAR (mem_fill_rsp.txn_id)
    `UNUSED_VAR (mem_fill_rsp.addr)

""",
    "F14_FSM_END": b"""`ifdef ASSERTIONS
    // Restore or final directory publication must be paid before the public
    // receipt is exposed. Do not use an unaccepted typed offer as progress.
    logic profile_check_hold_q, profile_check_take_q;
    l2_coh_rsp_t profile_check_rsp_q;
    logic [7:0] profile_check_status_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            profile_check_hold_q <= 1'b0;
            profile_check_take_q <= 1'b0;
            profile_check_rsp_q <= '0;
            profile_check_status_q <= '0;
        end else begin
            if (profile_check_hold_q) begin
                assert (coh_rsp_out_r == profile_check_rsp_q);
                assert ({rsp_storage_valid, rsp_storage_status, rsp_reason} == profile_check_status_q);
            end
            if (ord_retire_valid_r)
                assert (profile_check_take_q);
            if (coh_rsp_out_r.valid)
                assert (!dir_upd_valid_r && ord_active_r);
            if (slc_rsp_valid && slc_rsp_ready)
                assert (!slc_cmd_valid_r && profile_match);
            profile_check_hold_q <= coh_rsp_out_r.valid && !coh_rsp_out_ready;
            profile_check_take_q <= coh_rsp_out_r.valid && coh_rsp_out_ready;
            profile_check_rsp_q <= coh_rsp_out_r;
            profile_check_status_q <= {rsp_storage_valid, rsp_storage_status, rsp_reason};
        end
    end
`endif

endmodule
""",
})

SLICE_REPLACEMENTS.update({
    "T11_OLD_FILL_READY": b"",
    "T12_OLD_BUF_COUNT": b"",
    "T13_SLICE_END": b"""`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            assert (!snp_cmd_valid && !ack_arm_valid && !snp_out.valid);
            assert (!race_bypass_valid && !race_rsp_out.valid && !race_synth_ack_valid);
            assert (!fsm_fill_mem_req.valid && !legacy_mshr_alloc && !legacy_mshr_retire);
            if (storage_cmd_valid) begin
                assert (!legacy_slc_fill && !legacy_slc_evict && !legacy_slc_amo);
                assert (legacy_slc_write == (storage_cmd_op == COH_REQ_PUTM));
                assert (storage_cmd_putm_authorized == (storage_cmd_op == COH_REQ_PUTM));
            end
            if (rsp_out.valid)
                assert (profile_owned_q);
            if (ord_retire_valid)
                assert (!req_ready);
        end
    end
`endif

endmodule
""",
})


class ProjectionError(ValueError):
    """The exact source-bound projection or out-of-tree path is invalid."""


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def replace_once(raw: bytes, old: bytes, new: bytes) -> bytes:
    if raw.count(old) != 1 or new in raw:
        raise ProjectionError("missing or nonunique exact in-region edit")
    return raw.replace(old, new, 1)


def queue_replacement(original: bytes) -> bytes:
    raw = replace_once(original, b"    VX_l2_coh_order_q #(\n",
                       SLICE_QUEUE_OWNER + b"    VX_l2_coh_order_q #(\n")
    raw = replace_once(raw, b"        .req_in              (req_in),\n",
                       b"        .req_in              (order_req_in),\n")
    return replace_once(raw, b"        .req_ready           (req_ready),\n",
                        b"        .req_ready           (order_req_ready),\n")


def edits(source: bytes, role: str) -> tuple[tuple[int, int, bytes], ...]:
    original_sha, _, regions = SPECS[role]
    if digest(source) != original_sha:
        raise ProjectionError(f"{role}: source bytes do not match the frozen original")
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    out = []
    last = 0
    for tag, first, final, pin in sorted(regions, key=lambda row: row[1]):
        a, b = offsets[first - 1], offsets[final]
        old = source[a:b]
        if a < last or not old or digest(old) != pin or source.count(old) != 1:
            raise ProjectionError(f"{role}: source context {tag} is missing or ambiguous")
        if tag == "T02_SINGLE_INFLIGHT_QUEUE":
            new = queue_replacement(old)
        elif tag == "T10_STATIC_CONFIG":
            new = SLICE_PRIVATE_CONFIG + old
        else:
            new = (FSM_REPLACEMENTS if role == FSM_SOURCE else SLICE_REPLACEMENTS)[tag]
        if new == old:
            raise ProjectionError(f"{role}: no-op projection at {tag}")
        out.append((a, b, new))
        last = b
    return tuple(out)


def restore(original: bytes, projected: bytes, role: str) -> bytes:
    """Check every replacement and unchanged span, then restore exact old bytes."""
    if EXPECTED is not None and digest(projected) != EXPECTED[role]:
        raise ProjectionError(f"{role}: output is not the pinned projection")
    i, pos = 0, 0
    restored = bytearray()
    for a, b, new in edits(original, role):
        gap = a - i
        end = pos + gap + len(new)
        if projected[pos:pos + gap] != original[i:a] or projected[pos + gap:end] != new:
            raise ProjectionError(f"{role}: projected region did not match its reversible edit")
        restored += projected[pos:pos + gap] + original[a:b]
        i, pos = b, end
    if projected[pos:] != original[i:]:
        raise ProjectionError(f"{role}: projected final untouched bytes changed")
    restored += projected[pos:]
    if bytes(restored) != original:
        raise ProjectionError(f"{role}: inverse did not restore exact input")
    return bytes(restored)


def derive(source: bytes, role: str) -> bytes:
    changes = edits(source, role)
    data = source
    for a, b, replacement in reversed(changes):
        data = data[:a] + replacement + data[b:]
    if restore(source, data, role) != source:
        raise ProjectionError(f"{role}: exact inverse failed")
    return data


def manifest() -> bytes:
    if EXPECTED is None:
        raise ProjectionError("projected artifact digests are not sealed")
    receipt = {
        "format_version": 1,
        "recipe": RECIPE,
        "inverse_verified": True,
        "sources": {key: {"sha256": value[0], "edit_regions": len(value[2])} for key, value in SPECS.items()},
        "artifacts": {value[1]: EXPECTED[key] for key, value in SPECS.items()},
    }
    return (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("ascii")


def load_exact(path: Path, basename: str) -> bytes:
    if path.name != basename or not path.is_file() or path.resolve(strict=True) != path.absolute():
        raise ProjectionError(f"{basename}: expected a canonical regular input")
    with path.open("rb") as stream:
        return stream.read(1 << 20)


_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def reject_checkout(parent: int) -> None:
    try:
        marker = os.stat(".git", dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    message = "output must be outside Git checkouts/worktrees"
    if not stat.S_ISDIR(marker.st_mode):
        raise ProjectionError(message)
    fd = os.open(".git", _DIR, dir_fd=parent)
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (marker.st_dev, marker.st_ino):
            raise ProjectionError(message)
        # Ignore only inert sandbox placeholders without Git identity.
        for name in ("HEAD", "objects", "refs", "commondir", "gitdir", "config", "index"):
            try:
                os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ProjectionError(message)
    finally:
        os.close(fd)


def write_fresh(directory: Path, artifacts: dict[str, bytes]) -> None:
    absolute = directory.absolute()
    if absolute.anchor != "/" or ".." in absolute.parts or not absolute.name:
        raise ProjectionError("output must name a fresh non-aliased directory")
    fd = os.open("/", _DIR)
    try:
        reject_checkout(fd)
        for component in absolute.parts[1:-1]:
            child = os.open(component, _DIR, dir_fd=fd)
            os.close(fd)
            fd = child
            reject_checkout(fd)
        os.mkdir(absolute.name, mode=0o700, dir_fd=fd)
        out = os.open(absolute.name, _DIR, dir_fd=fd)
        try:
            for name, body in artifacts.items():
                handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o644, dir_fd=out)
                with os.fdopen(handle, "wb") as stream:
                    stream.write(body)
        finally:
            os.close(out)
    finally:
        os.close(fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fsm-source", type=Path, required=True, help=FSM_SOURCE)
    parser.add_argument("--slice-source", type=Path, required=True, help=SLICE_SOURCE)
    parser.add_argument("--out-dir", type=Path, required=True, help="fresh out-of-tree output directory")
    args = parser.parse_args(argv)
    try:
        into = {
            SPECS[role][1]: derive(load_exact(path, role), role)
            for role, path in ((FSM_SOURCE, args.fsm_source), (SLICE_SOURCE, args.slice_source))
        }
        receipt = manifest()
        write_fresh(args.out_dir, {**into, MANIFEST_NAME: receipt})
    except (OSError, ProjectionError) as error:
        print(f"P118 paired-sector slice projection: {error}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(receipt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
