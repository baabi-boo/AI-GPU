// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_moesi_fsm #(
    parameter int SF_WAYS = VX_l2_moesi_pkg::L2_SIM_SF_WAYS
) (
    input  logic                                   clk,
    input  logic                                   reset,
    input  logic                                   local_die_id,
    input  VX_l2_moesi_pkg::l2_repl_policy_e       repl_policy,
    // Evaluated request from snoop filter
    input  logic                                   eval_valid,
    output logic                                   eval_ready,
    input  VX_l2_moesi_pkg::l2_coh_req_t           eval_req,
    input  logic                                   eval_dir_hit,
    input  logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] eval_dir_way,
    input  VX_l2_moesi_pkg::l2_dir_entry_t         eval_dir_entry,
    input  logic                                   eval_need_alloc,
    input  logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] eval_alloc_way,
    input  logic                                   eval_need_back_inv,
    input  VX_l2_moesi_pkg::l2_dir_entry_t         eval_victim_entry,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    eval_victim_addr,
    input  logic                                   eval_capacity_stall,
    input  logic                                   eval_ecc_ce,
    input  logic                                   eval_ecc_ue,
    // Sharer tracker combinational plan interface
    output VX_l2_moesi_pkg::moesi_dir_state_e      trk_cur_state,
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] trk_cur_sharer_vec,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] trk_cur_owner_node,
    output logic                                   trk_cur_dirty_in_llc,
    output VX_l2_moesi_pkg::coh_req_op_e           trk_req_op,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] trk_req_src_node,
    output logic                                   trk_req_src_die,
    input  logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] trk_snoop_tgt_mask,
    input  VX_l2_moesi_pkg::coh_snp_op_e           trk_snoop_op,
    input  logic                                   trk_snoop_needed,
    input  logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] trk_next_sharer_vec,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] trk_next_owner_node,
    input  logic                                   trk_next_dirty_in_llc,
    input  logic                                   trk_allow_exclusive_grant,
    output logic                                   trk_check_valid,
    output VX_l2_moesi_pkg::l2_dir_entry_t         trk_check_entry,
    // Ordering queue active-line tracking interface
    output logic                                   ord_alloc_valid,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    ord_alloc_addr,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] ord_alloc_txn_id,
    output VX_l2_moesi_pkg::moesi_dir_state_e      ord_alloc_state,
    output logic                                   ord_retire_valid,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    ord_retire_addr,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] ord_retire_txn_id,
    // Directory SRAM / snoop filter commit interface
    output logic                                   dir_upd_valid,
    input  logic                                   dir_upd_ready,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    dir_upd_addr,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] dir_upd_way,
    output VX_l2_moesi_pkg::l2_dir_entry_t         dir_upd_entry,
    // Snoop generator command interface
    output logic                                   snp_cmd_valid,
    input  logic                                   snp_cmd_ready,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] snp_cmd_txn_id,
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] snp_cmd_tgt_mask,
    output VX_l2_moesi_pkg::coh_snp_op_e           snp_cmd_op,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    snp_cmd_addr,
    output logic                                   snp_cmd_need_data,
    // Ack collector arm & done handshake
    output logic                                   ack_arm_valid,
    input  logic                                   ack_arm_ready,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] ack_arm_txn_id,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    ack_arm_addr,
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] ack_arm_expected_mask,
    output logic                                   ack_arm_expect_data,
    input  logic                                   ack_done_valid,
    output logic                                   ack_done_ready,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] ack_done_txn_id,
    input  logic                                   ack_done_dirty_data_valid,
    input  logic                                   ack_done_clean_data_valid,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] ack_done_data_buf,
    input  logic [1:0]                             ack_done_sector_mask,
    input  logic                                   ack_done_nack_seen,
    input  logic                                   ack_done_poison_seen,
    input  logic                                   ack_done_ecc_ce_seen,
    input  logic                                   ack_done_ecc_ue_seen,
    // L2 SLC datapath command, response & MSHR bridge
    output logic                                   slc_cmd_valid,
    input  logic                                   slc_cmd_ready,
    output logic                                   slc_cmd_is_write,
    output logic                                   slc_cmd_is_fill,
    output logic                                   slc_cmd_is_evict,
    output logic                                   slc_cmd_is_amo,
    output VX_l2_moesi_pkg::l2_amo_op_e            slc_cmd_amo_op,
    output VX_l2_moesi_pkg::l2_dtype_e             slc_cmd_dtype,
    output VX_l2_moesi_pkg::l2_repl_policy_e       slc_repl_policy,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] slc_cmd_txn_id,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    slc_cmd_addr,
    output logic [1:0]                             slc_cmd_sector_mask,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] slc_cmd_wdata,
    output logic [63:0]                            slc_cmd_cmp_data,
    output logic [2:0]                             slc_cmd_mig_part_id,
    output logic [3:0]                             slc_cmd_way_override,
    output logic                                   slc_cmd_way_override_en,
    input  logic                                   slc_rsp_valid,
    output logic                                   slc_rsp_ready,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] slc_rsp_txn_id,
    input  logic                                   slc_rsp_hit,
    input  logic                                   slc_rsp_dirty,
    input  logic [3:0]                             slc_rsp_way,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] slc_rsp_rdata,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    slc_rsp_victim_addr,
    input  logic                                   slc_rsp_victim_valid,
    input  logic                                   slc_rsp_victim_dirty,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] slc_rsp_victim_data,
    input  logic                                   slc_rsp_ecc_ce,
    input  logic                                   slc_rsp_ecc_ue,
    output logic                                   slc_mshr_alloc_valid,
    input  logic                                   slc_mshr_alloc_ready,
    output VX_l2_moesi_pkg::l2_mshr_entry_t        slc_mshr_alloc_entry,
    output logic                                   slc_mshr_retire_valid,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] slc_mshr_retire_txn_id,
    input  logic                                   slc_mshr_full,
    // Backing memory fill port
    output VX_p2_coh_bridge_pkg::p2_backing_mem_req_t mem_fill_req,
    input  logic                                   mem_fill_req_ready,
    input  VX_p2_coh_bridge_pkg::p2_backing_mem_rsp_t mem_fill_rsp,
    output logic                                   mem_fill_rsp_ready,
    // Outgoing coherence response to requester
    output VX_l2_moesi_pkg::l2_coh_rsp_t           coh_rsp_out,
    input  logic                                   coh_rsp_out_ready,
    // Race resolver context & advisories
    output logic                                   race_fsm_busy,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0] race_fsm_txn_id,
    output VX_l2_moesi_pkg::l2_coh_req_t           race_fsm_active_req,
    output VX_l2_moesi_pkg::moesi_dir_state_e      race_fsm_dir_state,
    output logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] race_fsm_owner_node,
    output logic [VX_l2_moesi_pkg::L2_MAX_SHARERS-1:0] race_fsm_snoop_pend_mask,
    output logic                                   race_fsm_ecc_ue_seen,
    input  logic                                   race_force_poison,
    input  logic                                   race_absorb_wb_data,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] race_wb_data_buf,
    input  logic                                   race_upgrade_loser_nack,
    // Performance event strobes
    output logic                                   perf_req_valid,
    output VX_l2_moesi_pkg::coh_req_op_e           perf_req_op,
    output logic                                   perf_l2_hit,
    output logic                                   perf_l2_miss,
    output logic                                   perf_snoop_sent,
    output logic                                   perf_snoop_hit,
    output logic                                   perf_wb_commit,
    output logic                                   perf_mshr_stall,
    output logic                                   perf_ecc_ce,
    output logic                                   perf_ecc_ue,
    output logic                                   perf_poison_seen
);

    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int WAY_W = (SF_WAYS > 1) ? $clog2(SF_WAYS) : 1;

    typedef enum logic [3:0] {
        FSM_IDLE           = 4'd0,
        FSM_BACK_INV_SEND  = 4'd1,
        FSM_BACK_INV_WAIT  = 4'd2,
        FSM_DIR_ALLOC_UPD  = 4'd3,
        FSM_PLAN_LOOKUP    = 4'd4,
        FSM_SNOOP_SEND     = 4'd5,
        FSM_SNOOP_WAIT     = 4'd6,
        FSM_SLC_CMD        = 4'd7,
        FSM_SLC_WAIT       = 4'd8,
        FSM_MEM_FILL_REQ   = 4'd9,
        FSM_MEM_FILL_WAIT  = 4'd10,
        FSM_SLC_FILL_CMD   = 4'd11,
        FSM_SLC_FILL_WAIT  = 4'd12,
        FSM_DIR_COMMIT     = 4'd13,
        FSM_SEND_RSP       = 4'd14
    } fsm_stage_e;

    fsm_stage_e                 stage_r;
    l2_coh_req_t                req_r;
    logic [WAY_W-1:0]           dir_way_r;
    l2_dir_entry_t              dir_ent_r;
    logic                       dir_hit_r;
    logic                       need_back_inv_r;
    l2_dir_entry_t              vic_ent_r;
    logic [L2_PA_W-1:0]         vic_addr_r;
    logic                       cap_stall_r;

    // Transient MOESI state computed for current transaction
    moesi_dir_state_e           trans_state_r;
    moesi_dir_state_e           final_state_r;
    moesi_stable_e              grant_stable_r;
    logic [L2_MAX_SHARERS-1:0]  snp_mask_r;
    coh_snp_op_e                snp_op_r;
    logic                       snp_needed_r;
    logic [L2_MAX_SHARERS-1:0]  next_sharers_r;
    logic [L2_NODE_ID_W-1:0]    next_owner_r;
    logic                       next_dirty_llc_r;

    // Payload, L2 tag hit, and error tracking across FSM phases
    logic [L2_SECTOR_BITS-1:0]  data_buf_r;
    logic [1:0]                 sector_mask_r;
    logic                       have_data_r;
    logic                       data_is_dirty_r;
    logic                       l2_hit_r;
    logic                       mshr_alloc_done_r;
    logic                       poison_r;
    logic                       ecc_ce_r;
    logic                       ecc_ue_r;
    logic                       race_nack_r;
    logic                       slc_amo_after_fill_r;
    logic                       is_wb_commit_r;
    logic                       back_inv_wb_pend_r;
    logic                       ord_active_r;

    // Registered output interfaces
    logic                       dir_upd_valid_r;
    logic [L2_PA_W-1:0]         dir_upd_addr_r;
    logic [WAY_W-1:0]           dir_upd_way_r;
    l2_dir_entry_t              dir_upd_entry_r;

    logic                       snp_cmd_valid_r;
    logic [L2_TXN_ID_W-1:0]     snp_cmd_txn_id_r;
    logic [L2_MAX_SHARERS-1:0]  snp_cmd_mask_r;
    coh_snp_op_e                snp_cmd_op_r;
    logic [L2_PA_W-1:0]         snp_cmd_addr_r;
    logic                       snp_cmd_need_data_r;

    logic                       ack_arm_valid_r;
    logic [L2_TXN_ID_W-1:0]     ack_arm_txn_id_r;
    logic [L2_PA_W-1:0]         ack_arm_addr_r;
    logic [L2_MAX_SHARERS-1:0]  ack_arm_mask_r;
    logic                       ack_arm_expect_data_r;

    logic                       slc_cmd_valid_r;
    logic                       slc_cmd_is_write_r;
    logic                       slc_cmd_is_fill_r;
    logic                       slc_cmd_is_evict_r;
    logic                       slc_cmd_is_amo_r;
    l2_amo_op_e                 slc_cmd_amo_op_r;
    l2_dtype_e                  slc_cmd_dtype_r;
    logic [L2_TXN_ID_W-1:0]     slc_cmd_txn_id_r;
    logic [L2_PA_W-1:0]         slc_cmd_addr_r;
    logic [1:0]                 slc_cmd_sector_mask_r;
    logic [L2_SECTOR_BITS-1:0]  slc_cmd_wdata_r;
    logic [63:0]                slc_cmd_cmp_data_r;
    logic [2:0]                 slc_cmd_mig_part_id_r;

    logic                       slc_mshr_alloc_valid_r;
    l2_mshr_entry_t             slc_mshr_alloc_entry_r;
    logic                       slc_mshr_retire_valid_r;
    logic [L2_TXN_ID_W-1:0]     slc_mshr_retire_txn_id_r;

    p2_backing_mem_req_t        mem_fill_req_r;
    l2_coh_rsp_t                coh_rsp_out_r;

    logic                       ord_alloc_valid_r;
    logic [L2_PA_W-1:0]         ord_alloc_addr_r;
    logic [L2_TXN_ID_W-1:0]     ord_alloc_txn_id_r;
    moesi_dir_state_e           ord_alloc_state_r;
    logic                       ord_retire_valid_r;
    logic [L2_PA_W-1:0]         ord_retire_addr_r;
    logic [L2_TXN_ID_W-1:0]     ord_retire_txn_id_r;

    logic                       trk_check_valid_r;
    l2_dir_entry_t              trk_check_entry_r;

    // Performance pulse registers
    logic                       perf_req_valid_r;
    coh_req_op_e                perf_req_op_r;
    logic                       perf_l2_hit_r;
    logic                       perf_l2_miss_r;
    logic                       perf_snoop_sent_r;
    logic                       perf_snoop_hit_r;
    logic                       perf_wb_commit_r;
    logic                       perf_mshr_stall_r;
    logic                       perf_ecc_ce_r;
    logic                       perf_ecc_ue_r;
    logic                       perf_poison_seen_r;

    // An upgrade carries no data: only a requester that still has its copy
    // may take write permission. In O, both owner and clean sharers qualify.
    function automatic logic upgrade_entitled(
        input l2_dir_entry_t ent,
        input logic [L2_NODE_ID_W-1:0] src
    );
        return ent.valid && (int'(src) < L2_MAX_SHARERS)
            && ent.sharer_vec[src[$clog2(L2_MAX_SHARERS)-1:0]]
            && ((ent.state == DIR_ST_S) || (ent.state == DIR_ST_O)
                || ((ent.state == DIR_ST_E) && (ent.owner_node == src)));
    endfunction

    function automatic logic is_wb_or_evict_op(
        input coh_req_op_e op
    );
        return (op == COH_REQ_PUTS) ||
               (op == COH_REQ_PUTE) ||
               (op == COH_REQ_PUTO) ||
               (op == COH_REQ_PUTM);
    endfunction

    function automatic logic is_atomic_or_red_op(
        input coh_req_op_e op
    );
        return (op == COH_REQ_ATOMIC) || (op == COH_REQ_TENSOR_RED);
    endfunction

    function automatic moesi_dir_state_e calc_transient_state(
        input moesi_dir_state_e cur_st,
        input coh_req_op_e      op,
        input logic             allow_excl
    );
        case (op)
            COH_REQ_GETS: begin
                case (cur_st)
                    DIR_ST_I: return allow_excl ? DIR_ST_IE_D : DIR_ST_IS_D;
                    DIR_ST_S: return DIR_ST_S;
                    DIR_ST_E: return DIR_ST_IS_D;
                    DIR_ST_M: return DIR_ST_MO_A;
                    DIR_ST_O: return DIR_ST_MO_A;
                    default:  return DIR_ST_IS_D;
                endcase
            end
            COH_REQ_GETM,
            COH_REQ_D2D_FWD: begin
                case (cur_st)
                    DIR_ST_I: return DIR_ST_IM_D;
                    DIR_ST_S: return DIR_ST_SM_AD;
                    DIR_ST_E: return DIR_ST_EM_A;
                    DIR_ST_O: return DIR_ST_OM_A;
                    DIR_ST_M: return DIR_ST_IM_A;
                    default:  return DIR_ST_IM_AD;
                endcase
            end
            COH_REQ_UPGRADE: begin
                case (cur_st)
                    DIR_ST_E: return DIR_ST_EM_A;
                    DIR_ST_O: return DIR_ST_OM_A;
                    default:  return DIR_ST_SM_A;
                endcase
            end
            COH_REQ_PUTM:      return DIR_ST_MI_A;
            COH_REQ_PUTO:      return DIR_ST_OI_A;
            COH_REQ_PUTE:      return DIR_ST_EI_A;
            COH_REQ_PUTS:      return DIR_ST_SI_A;
            COH_REQ_FLUSH_INV: return DIR_ST_II_A;
            COH_REQ_ATOMIC,
            COH_REQ_TENSOR_RED: begin
                case (cur_st)
                    DIR_ST_I: return DIR_ST_IM_D;
                    DIR_ST_S: return DIR_ST_SM_A;
                    DIR_ST_E: return DIR_ST_EI_A;
                    DIR_ST_O: return DIR_ST_OI_A;
                    DIR_ST_M: return DIR_ST_MI_A;
                    default:  return DIR_ST_II_A;
                endcase
            end
            default: return DIR_ST_II_A;
        endcase
    endfunction

    function automatic moesi_dir_state_e calc_final_state(
        input moesi_dir_state_e          cur_st,
        input coh_req_op_e               op,
        input logic [L2_MAX_SHARERS-1:0] nxt_sharers,
        input logic                      allow_excl,
        input logic                      is_poison,
        input logic                      req_is_own
    );
        if (is_poison) begin
            return DIR_ST_POISON;
        end
        case (op)
            COH_REQ_GETS: begin
                case (cur_st)
                    DIR_ST_I: return allow_excl ? DIR_ST_E : DIR_ST_S;
                    DIR_ST_S,
                    DIR_ST_E: return DIR_ST_S;
                    DIR_ST_M,
                    DIR_ST_O: return (nxt_sharers == '0) ? DIR_ST_I : DIR_ST_O;
                    default:  return DIR_ST_S;
                endcase
            end
            COH_REQ_GETM,
            COH_REQ_UPGRADE,
            COH_REQ_D2D_FWD: begin
                return DIR_ST_M;
            end
            COH_REQ_PUTS: begin
                if (nxt_sharers == '0) begin
                    return DIR_ST_I;
                end else if (cur_st == DIR_ST_O) begin
                    return DIR_ST_O;
                end else begin
                    return DIR_ST_S;
                end
            end
            COH_REQ_PUTO: begin
                if (l2_state_has_owner(cur_st) && !req_is_own) begin
                    return (nxt_sharers == '0) ? DIR_ST_I : cur_st;
                end else begin
                    return (nxt_sharers == '0) ? DIR_ST_I : DIR_ST_S;
                end
            end
            COH_REQ_PUTE,
            COH_REQ_PUTM: begin
                if (l2_state_has_owner(cur_st) && !req_is_own) begin
                    return (nxt_sharers == '0) ? DIR_ST_I : cur_st;
                end else begin
                    return (nxt_sharers == '0) ? DIR_ST_I : DIR_ST_S;
                end
            end
            COH_REQ_ATOMIC,
            COH_REQ_TENSOR_RED,
            COH_REQ_FLUSH_INV: begin
                return DIR_ST_I;
            end
            default: begin
                return DIR_ST_I;
            end
        endcase
    endfunction

    function automatic moesi_stable_e dir_to_stable_grant(
        input coh_req_op_e      op,
        input moesi_dir_state_e final_st,
        input moesi_dir_state_e cur_st,
        input logic             allow_excl
    );
        if (final_st == DIR_ST_POISON) begin
            return MOESI_I;
        end
        case (op)
            COH_REQ_GETS: begin
                if ((cur_st == DIR_ST_I) && allow_excl) begin
                    return MOESI_E;
                end else begin
                    return MOESI_S;
                end
            end
            COH_REQ_GETM,
            COH_REQ_UPGRADE,
            COH_REQ_ATOMIC,
            COH_REQ_TENSOR_RED,
            COH_REQ_D2D_FWD: return MOESI_M;
            default:         return MOESI_I;
        endcase
    endfunction

    function automatic coh_rsp_op_e choose_rsp_op(
        input coh_req_op_e   op,
        input moesi_stable_e g_st,
        input logic          is_dirty,
        input logic          is_poison,
        input logic          is_nack
    );
        if (is_poison) begin
            return COH_RSP_ERR;
        end
        if (is_nack) begin
            return COH_RSP_NACK;
        end
        case (op)
            COH_REQ_GETS: begin
                if (g_st == MOESI_E) begin
                    return COH_RSP_DATA_E;
                end else if (is_dirty) begin
                    return COH_RSP_DATA_S;
                end else begin
                    return COH_RSP_DATA_S;
                end
            end
            COH_REQ_GETM,
            COH_REQ_D2D_FWD: return COH_RSP_DATA_M;
            COH_REQ_UPGRADE: return COH_RSP_ACK;
            COH_REQ_PUTS,
            COH_REQ_PUTE,
            COH_REQ_PUTO,
            COH_REQ_PUTM:    return COH_RSP_WB_ACK;
            COH_REQ_ATOMIC,
            COH_REQ_TENSOR_RED: return COH_RSP_DATA_M;
            COH_REQ_FLUSH_INV:  return COH_RSP_ACK;
            default:            return COH_RSP_ACK;
        endcase
    endfunction

    // Drive combinational inputs to VX_l2_sharer_tracker
    assign trk_cur_state        = dir_ent_r.state;
    assign trk_cur_sharer_vec   = dir_ent_r.sharer_vec;
    assign trk_cur_owner_node   = dir_ent_r.owner_node;
    assign trk_cur_dirty_in_llc = dir_ent_r.dirty_in_llc;
    assign trk_req_op           = req_r.op;
    assign trk_req_src_node     = req_r.src_node;
    assign trk_req_src_die      = req_r.src_die;

    // Input & downstream handshakes
    assign eval_ready         = (stage_r == FSM_IDLE) && (!eval_capacity_stall);
    assign ack_done_ready     = (stage_r == FSM_BACK_INV_WAIT) || (stage_r == FSM_SNOOP_WAIT);
    assign slc_rsp_ready      = (stage_r == FSM_SLC_WAIT) || (stage_r == FSM_SLC_FILL_WAIT) || (stage_r == FSM_DIR_ALLOC_UPD);
    assign mem_fill_rsp_ready = (stage_r == FSM_MEM_FILL_WAIT);

    // Output signal wiring
    assign dir_upd_valid = dir_upd_valid_r;
    assign dir_upd_addr  = dir_upd_addr_r;
    assign dir_upd_way   = dir_upd_way_r;
    assign dir_upd_entry = dir_upd_entry_r;

    assign snp_cmd_valid     = snp_cmd_valid_r;
    assign snp_cmd_txn_id    = snp_cmd_txn_id_r;
    assign snp_cmd_tgt_mask  = snp_cmd_mask_r;
    assign snp_cmd_op        = snp_cmd_op_r;
    assign snp_cmd_addr      = snp_cmd_addr_r;
    assign snp_cmd_need_data = snp_cmd_need_data_r;

    assign ack_arm_valid         = ack_arm_valid_r;
    assign ack_arm_txn_id        = ack_arm_txn_id_r;
    assign ack_arm_addr          = ack_arm_addr_r;
    assign ack_arm_expected_mask = ack_arm_mask_r;
    assign ack_arm_expect_data   = ack_arm_expect_data_r;

    assign slc_cmd_valid           = slc_cmd_valid_r;
    assign slc_cmd_is_write        = slc_cmd_is_write_r;
    assign slc_cmd_is_fill         = slc_cmd_is_fill_r;
    assign slc_cmd_is_evict        = slc_cmd_is_evict_r;
    assign slc_cmd_is_amo          = slc_cmd_is_amo_r;
    assign slc_cmd_amo_op          = slc_cmd_amo_op_r;
    assign slc_cmd_dtype           = slc_cmd_dtype_r;
    assign slc_repl_policy         = repl_policy;
    assign slc_cmd_txn_id          = slc_cmd_txn_id_r;
    assign slc_cmd_addr            = slc_cmd_addr_r;
    assign slc_cmd_sector_mask     = slc_cmd_sector_mask_r;
    assign slc_cmd_wdata           = slc_cmd_wdata_r;
    assign slc_cmd_cmp_data        = slc_cmd_cmp_data_r;
    assign slc_cmd_mig_part_id     = slc_cmd_mig_part_id_r;
    assign slc_cmd_way_override    = 4'd0;
    assign slc_cmd_way_override_en = 1'b0;

    assign slc_mshr_alloc_valid   = slc_mshr_alloc_valid_r;
    assign slc_mshr_alloc_entry   = slc_mshr_alloc_entry_r;
    assign slc_mshr_retire_valid  = slc_mshr_retire_valid_r;
    assign slc_mshr_retire_txn_id = slc_mshr_retire_txn_id_r;

    assign mem_fill_req = mem_fill_req_r;
    assign coh_rsp_out  = coh_rsp_out_r;

    assign ord_alloc_valid   = ord_alloc_valid_r;
    assign ord_alloc_addr    = ord_alloc_addr_r;
    assign ord_alloc_txn_id  = ord_alloc_txn_id_r;
    assign ord_alloc_state   = ord_alloc_state_r;
    assign ord_retire_valid  = ord_retire_valid_r;
    assign ord_retire_addr   = ord_retire_addr_r;
    assign ord_retire_txn_id = ord_retire_txn_id_r;

    assign trk_check_valid = trk_check_valid_r;
    assign trk_check_entry = trk_check_entry_r;

    assign race_fsm_busy            = (stage_r != FSM_IDLE);
    assign race_fsm_txn_id          = req_r.txn_id;
    assign race_fsm_active_req      = req_r;
    assign race_fsm_dir_state       = trans_state_r;
    assign race_fsm_owner_node      = dir_ent_r.owner_node;
    assign race_fsm_snoop_pend_mask = snp_mask_r;
    assign race_fsm_ecc_ue_seen     = ecc_ue_r || poison_r;

    assign perf_req_valid   = perf_req_valid_r;
    assign perf_req_op      = perf_req_op_r;
    assign perf_l2_hit      = perf_l2_hit_r;
    assign perf_l2_miss     = perf_l2_miss_r;
    assign perf_snoop_sent  = perf_snoop_sent_r;
    assign perf_snoop_hit   = perf_snoop_hit_r;
    assign perf_wb_commit   = perf_wb_commit_r;
    assign perf_mshr_stall  = perf_mshr_stall_r;
    assign perf_ecc_ce      = perf_ecc_ce_r;
    assign perf_ecc_ue      = perf_ecc_ue_r;
    assign perf_poison_seen = perf_poison_seen_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            stage_r                 <= FSM_IDLE;
            req_r                   <= '0;
            dir_way_r               <= '0;
            dir_ent_r               <= '0;
            dir_hit_r               <= 1'b0;
            need_back_inv_r         <= 1'b0;
            vic_ent_r               <= '0;
            vic_addr_r              <= '0;
            cap_stall_r             <= 1'b0;
            trans_state_r           <= DIR_ST_I;
            final_state_r           <= DIR_ST_I;
            grant_stable_r          <= MOESI_I;
            snp_mask_r              <= '0;
            snp_op_r                <= COH_SNP_NONE;
            snp_needed_r            <= 1'b0;
            next_sharers_r          <= '0;
            next_owner_r            <= '0;
            next_dirty_llc_r        <= 1'b0;
            data_buf_r              <= '0;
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
            dir_upd_valid_r         <= 1'b0;
            dir_upd_addr_r          <= '0;
            dir_upd_way_r           <= '0;
            dir_upd_entry_r         <= '0;
            snp_cmd_valid_r         <= 1'b0;
            snp_cmd_txn_id_r        <= '0;
            snp_cmd_mask_r          <= '0;
            snp_cmd_op_r            <= COH_SNP_NONE;
            snp_cmd_addr_r          <= '0;
            snp_cmd_need_data_r     <= 1'b0;
            ack_arm_valid_r         <= 1'b0;
            ack_arm_txn_id_r        <= '0;
            ack_arm_addr_r          <= '0;
            ack_arm_mask_r          <= '0;
            ack_arm_expect_data_r   <= 1'b0;
            slc_cmd_valid_r         <= 1'b0;
            slc_cmd_is_write_r      <= 1'b0;
            slc_cmd_is_fill_r       <= 1'b0;
            slc_cmd_is_evict_r      <= 1'b0;
            slc_cmd_is_amo_r        <= 1'b0;
            slc_cmd_amo_op_r        <= L2_AMO_NONE;
            slc_cmd_dtype_r         <= L2_DTYPE_INT32;
            slc_cmd_txn_id_r        <= '0;
            slc_cmd_addr_r          <= '0;
            slc_cmd_sector_mask_r   <= 2'b11;
            slc_cmd_wdata_r         <= '0;
            slc_cmd_cmp_data_r      <= 64'd0;
            slc_cmd_mig_part_id_r   <= 3'd0;
            slc_mshr_alloc_valid_r  <= 1'b0;
            slc_mshr_alloc_entry_r  <= '0;
            slc_mshr_retire_valid_r <= 1'b0;
            slc_mshr_retire_txn_id_r <= '0;
            mem_fill_req_r          <= '0;
            coh_rsp_out_r           <= '0;
            ord_alloc_valid_r       <= 1'b0;
            ord_alloc_addr_r        <= '0;
            ord_alloc_txn_id_r      <= '0;
            ord_alloc_state_r       <= DIR_ST_I;
            ord_retire_valid_r      <= 1'b0;
            ord_retire_addr_r       <= '0;
            ord_retire_txn_id_r     <= '0;
            trk_check_valid_r       <= 1'b0;
            trk_check_entry_r       <= '0;
            perf_req_valid_r        <= 1'b0;
            perf_req_op_r           <= COH_REQ_NONE;
            perf_l2_hit_r           <= 1'b0;
            perf_l2_miss_r          <= 1'b0;
            perf_snoop_sent_r       <= 1'b0;
            perf_snoop_hit_r        <= 1'b0;
            perf_wb_commit_r        <= 1'b0;
            perf_mshr_stall_r       <= 1'b0;
            perf_ecc_ce_r           <= 1'b0;
            perf_ecc_ue_r           <= 1'b0;
            perf_poison_seen_r      <= 1'b0;
        end else begin
            // Clear 1-cycle notification pulses
            ord_alloc_valid_r       <= 1'b0;
            ord_retire_valid_r      <= 1'b0;
            slc_mshr_retire_valid_r <= 1'b0;
            trk_check_valid_r       <= 1'b0;
            perf_req_valid_r        <= 1'b0;
            perf_l2_hit_r           <= 1'b0;
            perf_l2_miss_r          <= 1'b0;
            perf_snoop_sent_r       <= 1'b0;
            perf_snoop_hit_r        <= 1'b0;
            perf_wb_commit_r        <= 1'b0;
            perf_mshr_stall_r       <= 1'b0;
            perf_ecc_ce_r           <= 1'b0;
            perf_ecc_ue_r           <= 1'b0;
            perf_poison_seen_r      <= 1'b0;

            // Absorb race resolver advisories continuously while active
            if (stage_r != FSM_IDLE) begin
                if (race_force_poison) begin
                    poison_r <= 1'b1;
                end
                if (race_absorb_wb_data) begin
                    data_buf_r      <= race_wb_data_buf;
                    have_data_r     <= 1'b1;
                    data_is_dirty_r <= 1'b1;
                end
            end

            // Handshake auto-clears for registered valid/ready ports
            if (dir_upd_valid_r && dir_upd_ready) begin
                dir_upd_valid_r <= 1'b0;
            end
            if (snp_cmd_valid_r && snp_cmd_ready) begin
                snp_cmd_valid_r <= 1'b0;
            end
            if (ack_arm_valid_r && ack_arm_ready) begin
                ack_arm_valid_r <= 1'b0;
            end
            if (slc_cmd_valid_r && slc_cmd_ready) begin
                slc_cmd_valid_r <= 1'b0;
            end
            if (slc_mshr_alloc_valid_r && slc_mshr_alloc_ready) begin
                slc_mshr_alloc_valid_r <= 1'b0;
                mshr_alloc_done_r      <= 1'b1;
            end
            if (mem_fill_req_r.valid && mem_fill_req_ready) begin
                mem_fill_req_r.valid <= 1'b0;
            end
            if (coh_rsp_out_r.valid && coh_rsp_out_ready) begin
                coh_rsp_out_r.valid <= 1'b0;
            end

            // Main MOESI protocol state machine
            case (stage_r)
                FSM_IDLE: begin
                    if (eval_valid && eval_capacity_stall) begin
                        perf_mshr_stall_r <= 1'b1;
                    end
                    if (eval_valid && eval_ready) begin
                        req_r                <= eval_req;
                        dir_hit_r            <= eval_dir_hit;
                        dir_way_r            <= eval_dir_hit ? eval_dir_way : eval_alloc_way;
                        dir_ent_r            <= eval_dir_entry;
                        need_back_inv_r      <= eval_need_alloc && eval_need_back_inv;
                        vic_ent_r            <= eval_victim_entry;
                        vic_addr_r           <= eval_victim_addr;
                        cap_stall_r          <= eval_capacity_stall;
                        data_buf_r           <= eval_req.wdata;
                        sector_mask_r        <= eval_req.sector_mask;
                        have_data_r          <= (eval_req.op == COH_REQ_PUTM) || (eval_req.op == COH_REQ_PUTO);
                        data_is_dirty_r      <= (eval_req.op == COH_REQ_PUTM) || (eval_req.op == COH_REQ_PUTO);
                        l2_hit_r             <= 1'b0;
                        mshr_alloc_done_r    <= 1'b0;
                        poison_r             <= eval_req.poison || eval_ecc_ue || eval_dir_entry.poison;
                        ecc_ce_r             <= eval_ecc_ce;
                        ecc_ue_r             <= eval_ecc_ue;
                        race_nack_r          <= 1'b0;
                        slc_amo_after_fill_r <= 1'b0;
                        is_wb_commit_r       <= (eval_req.op == COH_REQ_PUTM) || (eval_req.op == COH_REQ_PUTO);
                        back_inv_wb_pend_r   <= 1'b0;

                        perf_req_valid_r     <= 1'b1;
                        perf_req_op_r        <= eval_req.op;
                        if (eval_ecc_ce) begin
                            perf_ecc_ce_r <= 1'b1;
                        end
                        if (eval_ecc_ue) begin
                            perf_ecc_ue_r <= 1'b1;
                        end

                        if ((eval_req.op == COH_REQ_UPGRADE) && !upgrade_entitled(eval_dir_entry, eval_req.src_node)
                            && !(eval_req.poison || eval_ecc_ue || eval_dir_entry.poison)) begin
                            // Reply before planning: no invalidation, allocation or directory commit.
                            // The existing response register retains the request identity on backpressure.
                            race_nack_r <= 1'b1;
                            stage_r     <= FSM_SEND_RSP;
                        end else if (eval_need_alloc && eval_need_back_inv) begin
                            // Evicting an active snoop-filter entry: back-invalidate its sharers first
                            ord_alloc_valid_r <= 1'b1;
                            ord_alloc_addr_r  <= eval_victim_addr;
                            ord_alloc_txn_id_r <= eval_req.txn_id;
                            ord_alloc_state_r <= DIR_ST_II_A;
                            ord_active_r      <= 1'b1;
                            stage_r           <= FSM_BACK_INV_SEND;
                        end else begin
                            stage_r           <= FSM_PLAN_LOOKUP;
                        end
                    end
                end

                FSM_BACK_INV_SEND: begin
                    if (!snp_cmd_valid_r && !ack_arm_valid_r) begin
                        snp_cmd_valid_r       <= 1'b1;
                        snp_cmd_txn_id_r      <= req_r.txn_id;
                        snp_cmd_mask_r        <= vic_ent_r.sharer_vec;
                        snp_cmd_op_r          <= COH_SNP_BACK_INV;
                        snp_cmd_addr_r        <= vic_addr_r;
                        snp_cmd_need_data_r   <= l2_state_is_dirty_owner(vic_ent_r.state);

                        ack_arm_valid_r       <= 1'b1;
                        ack_arm_txn_id_r      <= req_r.txn_id;
                        ack_arm_addr_r        <= vic_addr_r;
                        ack_arm_mask_r        <= vic_ent_r.sharer_vec;
                        ack_arm_expect_data_r <= l2_state_is_dirty_owner(vic_ent_r.state);

                        perf_snoop_sent_r     <= 1'b1;
                        stage_r               <= FSM_BACK_INV_WAIT;
                    end
                end

                FSM_BACK_INV_WAIT: begin
                    if (ack_done_valid && !snp_cmd_valid_r && !ack_arm_valid_r) begin
                        if (ack_done_poison_seen || ack_done_ecc_ue_seen) begin
                            poison_r <= 1'b1;
                        end
                        if (ack_done_ecc_ce_seen) begin
                            ecc_ce_r <= 1'b1;
                        end
                        // Clear victim entry in directory SRAM before allocating new line
                        dir_upd_valid_r            <= 1'b1;
                        dir_upd_addr_r             <= req_r.addr;
                        dir_upd_way_r              <= dir_way_r;
                        dir_upd_entry_r            <= '0;
                        dir_upd_entry_r.valid      <= 1'b0;
                        dir_upd_entry_r.state      <= DIR_ST_I;
                        dir_upd_entry_r.line_tag   <= req_r.addr[L2_PA_W-1:7];
                        dir_upd_entry_r.sf_tracked <= 1'b1;
                        // If back-inv returned dirty data, flush it to SLC before proceeding
                        if (ack_done_dirty_data_valid && !slc_cmd_valid_r) begin
                            slc_cmd_valid_r       <= 1'b1;
                            slc_cmd_is_write_r    <= 1'b1;
                            slc_cmd_is_fill_r     <= 1'b1;
                            slc_cmd_is_evict_r    <= 1'b0;
                            slc_cmd_is_amo_r      <= 1'b0;
                            slc_cmd_txn_id_r      <= req_r.txn_id;
                            slc_cmd_addr_r        <= vic_addr_r;
                            slc_cmd_sector_mask_r <= ack_done_sector_mask;
                            slc_cmd_wdata_r       <= ack_done_data_buf;
                            slc_cmd_mig_part_id_r <= req_r.mig_part_id;
                            back_inv_wb_pend_r    <= 1'b1;
                            perf_snoop_hit_r      <= 1'b1;
                            perf_wb_commit_r      <= 1'b1;
                        end
                        ord_retire_valid_r  <= 1'b1;
                        ord_retire_addr_r   <= vic_addr_r;
                        ord_retire_txn_id_r <= req_r.txn_id;
                        ord_active_r        <= 1'b0;
                        stage_r             <= FSM_DIR_ALLOC_UPD;
                    end
                end

                FSM_DIR_ALLOC_UPD: begin
                    if (back_inv_wb_pend_r && slc_rsp_valid) begin
                        back_inv_wb_pend_r <= 1'b0;
                    end
                    if (!dir_upd_valid_r && !slc_cmd_valid_r && (!back_inv_wb_pend_r || slc_rsp_valid)) begin
                        stage_r <= FSM_PLAN_LOOKUP;
                    end
                end

                FSM_PLAN_LOOKUP: begin
                    moesi_dir_state_e t_st;
                    moesi_dir_state_e f_st;
                    moesi_stable_e    g_st;
                    logic             is_cur_own;

                    is_cur_own = l2_state_has_owner(dir_ent_r.state) && (dir_ent_r.owner_node == req_r.src_node);
                    t_st = calc_transient_state(dir_ent_r.state, req_r.op, trk_allow_exclusive_grant);
                    f_st = calc_final_state(dir_ent_r.state, req_r.op, trk_next_sharer_vec,
                                            trk_allow_exclusive_grant, poison_r, is_cur_own);
                    g_st = dir_to_stable_grant(req_r.op, f_st, dir_ent_r.state, trk_allow_exclusive_grant);

                    trans_state_r    <= t_st;
                    final_state_r    <= f_st;
                    grant_stable_r   <= g_st;
                    snp_mask_r       <= trk_snoop_tgt_mask;
                    snp_op_r         <= trk_snoop_op;
                    snp_needed_r     <= trk_snoop_needed && !poison_r;
                    next_sharers_r   <= trk_next_sharer_vec;
                    next_owner_r     <= trk_next_owner_node;
                    next_dirty_llc_r <= trk_next_dirty_in_llc;

                    // Register active transient state in ordering queue & directory SRAM
                    ord_alloc_valid_r  <= 1'b1;
                    ord_alloc_addr_r   <= req_r.addr;
                    ord_alloc_txn_id_r <= req_r.txn_id;
                    ord_alloc_state_r  <= t_st;
                    ord_active_r       <= 1'b1;

                    // Write transient state to directory when non-trivial transition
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

                    if (poison_r) begin
                        perf_poison_seen_r <= 1'b1;
                        stage_r            <= FSM_DIR_COMMIT;
                    end else if (trk_snoop_needed && (trk_snoop_tgt_mask != '0)) begin
                        stage_r <= FSM_SNOOP_SEND;
                    end else if (is_wb_or_evict_op(req_r.op)) begin
                        if ((req_r.op == COH_REQ_PUTM) || (req_r.op == COH_REQ_PUTO)) begin
                            stage_r <= FSM_SLC_CMD;
                        end else begin
                            stage_r <= FSM_DIR_COMMIT;
                        end
                    end else if (req_r.op == COH_REQ_UPGRADE) begin
                        // Silent S->M upgrade with zero other sharers
                        stage_r <= FSM_DIR_COMMIT;
                    end else begin
                        stage_r <= FSM_SLC_CMD;
                    end
                end

                FSM_SNOOP_SEND: begin
                    if (!dir_upd_valid_r && !snp_cmd_valid_r && !ack_arm_valid_r) begin
                        logic need_data_w;
                        need_data_w = (snp_op_r == COH_SNP_SHARED) ||
                                      (snp_op_r == COH_SNP_UNIQUE) ||
                                      (snp_op_r == COH_SNP_CLEAN_INV);

                        snp_cmd_valid_r       <= 1'b1;
                        snp_cmd_txn_id_r      <= req_r.txn_id;
                        snp_cmd_mask_r        <= snp_mask_r;
                        snp_cmd_op_r          <= snp_op_r;
                        snp_cmd_addr_r        <= req_r.addr;
                        snp_cmd_need_data_r   <= need_data_w;

                        ack_arm_valid_r       <= 1'b1;
                        ack_arm_txn_id_r      <= req_r.txn_id;
                        ack_arm_addr_r        <= req_r.addr;
                        ack_arm_mask_r        <= snp_mask_r;
                        ack_arm_expect_data_r <= need_data_w;

                        perf_snoop_sent_r     <= 1'b1;
                        stage_r               <= FSM_SNOOP_WAIT;
                    end
                end

                FSM_SNOOP_WAIT: begin
                    if (ack_done_valid && !snp_cmd_valid_r && !ack_arm_valid_r) begin
                        if (ack_done_poison_seen || ack_done_ecc_ue_seen) begin
                            poison_r           <= 1'b1;
                            perf_poison_seen_r <= 1'b1;
                        end
                        if (ack_done_ecc_ce_seen) begin
                            ecc_ce_r      <= 1'b1;
                            perf_ecc_ce_r <= 1'b1;
                        end
                        if (ack_done_ecc_ue_seen) begin
                            ecc_ue_r      <= 1'b1;
                            perf_ecc_ue_r <= 1'b1;
                        end
                        if (ack_done_nack_seen) begin
                            race_nack_r <= 1'b1;
                        end

                        if (ack_done_dirty_data_valid) begin
                            data_buf_r      <= ack_done_data_buf;
                            sector_mask_r   <= ack_done_sector_mask;
                            have_data_r     <= 1'b1;
                            data_is_dirty_r <= 1'b1;
                            perf_snoop_hit_r <= 1'b1;
                        end else if (ack_done_clean_data_valid && !have_data_r) begin
                            data_buf_r      <= ack_done_data_buf;
                            sector_mask_r   <= ack_done_sector_mask;
                            have_data_r     <= 1'b1;
                            data_is_dirty_r <= 1'b0;
                            perf_snoop_hit_r <= 1'b1;
                        end

                        if (ack_done_poison_seen || ack_done_ecc_ue_seen) begin
                            final_state_r <= DIR_ST_POISON;
                            stage_r       <= FSM_DIR_COMMIT;
                        end else if ((req_r.op == COH_REQ_UPGRADE) && !ack_done_dirty_data_valid) begin
                            // Upgrade completes once all other sharers ack invalidation
                            stage_r <= FSM_DIR_COMMIT;
                        end else if (req_r.op == COH_REQ_FLUSH_INV) begin
                            if (ack_done_dirty_data_valid) begin
                                stage_r <= FSM_SLC_FILL_CMD;
                            end else begin
                                stage_r <= FSM_SLC_CMD;
                            end
                        end else if (is_atomic_or_red_op(req_r.op)) begin
                            if (ack_done_dirty_data_valid) begin
                                // Recall dirty data into L2 then perform in-place atomic RMW
                                slc_amo_after_fill_r <= 1'b1;
                                stage_r              <= FSM_SLC_FILL_CMD;
                            end else begin
                                stage_r              <= FSM_SLC_CMD;
                            end
                        end else if ((req_r.op == COH_REQ_GETS) && ((dir_ent_r.state == DIR_ST_M) || (dir_ent_r.state == DIR_ST_O)) && ack_done_dirty_data_valid) begin
                            // Dirty sharing M->O / O->O: forward dirty data directly to requester without forcing WB!
                            stage_r <= FSM_DIR_COMMIT;
                        end else if (ack_done_dirty_data_valid || ack_done_clean_data_valid) begin
                            // Update LLC cleanly or forward directly if GetM
                            stage_r <= (req_r.op == COH_REQ_GETM) ? FSM_DIR_COMMIT : FSM_SLC_FILL_CMD;
                        end else begin
                            // No snoop data returned: consult L2 SLC datapath
                            stage_r <= FSM_SLC_CMD;
                        end
                    end
                end

                FSM_SLC_CMD: begin
                    if (!slc_cmd_valid_r && !dir_upd_valid_r) begin
                        slc_cmd_valid_r       <= 1'b1;
                        slc_cmd_txn_id_r      <= req_r.txn_id;
                        slc_cmd_addr_r        <= req_r.addr;
                        slc_cmd_sector_mask_r <= req_r.sector_mask;
                        slc_cmd_mig_part_id_r <= req_r.mig_part_id;
                        slc_cmd_cmp_data_r    <= req_r.cmp_data;
                        slc_cmd_amo_op_r      <= req_r.amo_op;
                        slc_cmd_dtype_r       <= req_r.dtype;

                        if ((req_r.op == COH_REQ_PUTM) || (req_r.op == COH_REQ_PUTO)) begin
                            slc_cmd_is_write_r <= 1'b1;
                            slc_cmd_is_fill_r  <= 1'b0;
                            slc_cmd_is_evict_r <= 1'b0;
                            slc_cmd_is_amo_r   <= 1'b0;
                            slc_cmd_wdata_r    <= data_buf_r;
                            perf_wb_commit_r   <= 1'b1;
                        end else if (req_r.op == COH_REQ_FLUSH_INV) begin
                            slc_cmd_is_write_r <= 1'b0;
                            slc_cmd_is_fill_r  <= 1'b0;
                            slc_cmd_is_evict_r <= 1'b1;
                            slc_cmd_is_amo_r   <= 1'b0;
                            slc_cmd_wdata_r    <= '0;
                        end else if (is_atomic_or_red_op(req_r.op)) begin
                            slc_cmd_is_write_r <= 1'b0;
                            slc_cmd_is_fill_r  <= 1'b0;
                            slc_cmd_is_evict_r <= 1'b0;
                            slc_cmd_is_amo_r   <= 1'b1;
                            slc_cmd_wdata_r    <= req_r.wdata;
                        end else begin
                            // Read lookup in L2 SLC datapath
                            slc_cmd_is_write_r <= 1'b0;
                            slc_cmd_is_fill_r  <= 1'b0;
                            slc_cmd_is_evict_r <= 1'b0;
                            slc_cmd_is_amo_r   <= 1'b0;
                            slc_cmd_wdata_r    <= '0;
                        end
                        stage_r <= FSM_SLC_WAIT;
                    end
                end

                FSM_SLC_WAIT: begin
                    if (slc_rsp_valid) begin
                        if (slc_rsp_ecc_ce) begin
                            ecc_ce_r      <= 1'b1;
                            perf_ecc_ce_r <= 1'b1;
                        end
                        if (slc_rsp_ecc_ue) begin
                            ecc_ue_r           <= 1'b1;
                            poison_r           <= 1'b1;
                            perf_ecc_ue_r      <= 1'b1;
                            perf_poison_seen_r <= 1'b1;
                        end

                        if (slc_rsp_ecc_ue) begin
                            final_state_r <= DIR_ST_POISON;
                            stage_r       <= FSM_DIR_COMMIT;
                        end else if ((req_r.op == COH_REQ_PUTM) || (req_r.op == COH_REQ_PUTO) || (req_r.op == COH_REQ_FLUSH_INV)) begin
                            stage_r <= FSM_DIR_COMMIT;
                        end else if (slc_rsp_hit) begin
                            l2_hit_r        <= 1'b1;
                            data_buf_r      <= slc_rsp_rdata;
                            have_data_r     <= 1'b1;
                            data_is_dirty_r <= slc_rsp_dirty;
                            perf_l2_hit_r   <= 1'b1;
                            stage_r         <= FSM_DIR_COMMIT;
                        end else begin
                            // L2 miss: allocate MSHR and fetch 512b beat from backing HBM3E memory
                            l2_hit_r       <= 1'b0;
                            perf_l2_miss_r <= 1'b1;
                            if (slc_mshr_full) begin
                                perf_mshr_stall_r <= 1'b1;
                            end
                            stage_r <= FSM_MEM_FILL_REQ;
                        end
                    end
                end

                FSM_MEM_FILL_REQ: begin
                    if (!mshr_alloc_done_r && !slc_mshr_alloc_valid_r) begin
                        slc_mshr_alloc_valid_r                <= 1'b1;
                        slc_mshr_alloc_entry_r.valid          <= 1'b1;
                        slc_mshr_alloc_entry_r.txn_id         <= req_r.txn_id;
                        slc_mshr_alloc_entry_r.orig_op        <= req_r.op;
                        slc_mshr_alloc_entry_r.pend_state     <= trans_state_r;
                        slc_mshr_alloc_entry_r.addr           <= req_r.addr;
                        slc_mshr_alloc_entry_r.req_node       <= req_r.src_node;
                        slc_mshr_alloc_entry_r.ack_pend_vec   <= snp_mask_r;
                        slc_mshr_alloc_entry_r.data_pend      <= 1'b1;
                        slc_mshr_alloc_entry_r.mem_pend       <= 1'b1;
                        slc_mshr_alloc_entry_r.wb_pend        <= 1'b0;
                        slc_mshr_alloc_entry_r.race_nack      <= 1'b0;
                        slc_mshr_alloc_entry_r.age_cnt        <= 8'd0;
                    end
                    if (!mem_fill_req_r.valid && (mshr_alloc_done_r || !slc_mshr_full)) begin
                        mem_fill_req_r.valid       <= 1'b1;
                        mem_fill_req_r.is_write    <= 1'b0;
                        mem_fill_req_r.txn_id      <= req_r.txn_id;
                        mem_fill_req_r.addr        <= req_r.addr;
                        mem_fill_req_r.wdata       <= '0;
                        mem_fill_req_r.wstrb       <= '0;
                        mem_fill_req_r.mig_part_id <= req_r.mig_part_id;
                        mem_fill_req_r.poison      <= 1'b0;
                        stage_r                    <= FSM_MEM_FILL_WAIT;
                    end
                end

                FSM_MEM_FILL_WAIT: begin
                    if (mem_fill_rsp.valid && !mem_fill_req_r.valid) begin
                        data_buf_r      <= mem_fill_rsp.rdata;
                        have_data_r     <= 1'b1;
                        data_is_dirty_r <= 1'b0;
                        if (mem_fill_rsp.err || mem_fill_rsp.poison) begin
                            poison_r           <= 1'b1;
                            final_state_r      <= DIR_ST_POISON;
                            perf_poison_seen_r <= 1'b1;
                        end
                        if (is_atomic_or_red_op(req_r.op) && !(mem_fill_rsp.err || mem_fill_rsp.poison)) begin
                            slc_amo_after_fill_r <= 1'b1;
                        end
                        stage_r <= (mem_fill_rsp.err || mem_fill_rsp.poison) ? FSM_DIR_COMMIT : FSM_SLC_FILL_CMD;
                    end
                end

                FSM_SLC_FILL_CMD: begin
                    if (!slc_cmd_valid_r) begin
                        slc_cmd_valid_r       <= 1'b1;
                        slc_cmd_is_write_r    <= 1'b0;
                        slc_cmd_is_fill_r     <= 1'b1;
                        slc_cmd_is_evict_r    <= 1'b0;
                        slc_cmd_is_amo_r      <= 1'b0;
                        slc_cmd_txn_id_r      <= req_r.txn_id;
                        slc_cmd_addr_r        <= req_r.addr;
                        slc_cmd_sector_mask_r <= sector_mask_r;
                        slc_cmd_wdata_r       <= data_buf_r;
                        slc_cmd_cmp_data_r    <= req_r.cmp_data;
                        slc_cmd_amo_op_r      <= req_r.amo_op;
                        slc_cmd_dtype_r       <= req_r.dtype;
                        slc_cmd_mig_part_id_r <= req_r.mig_part_id;
                        stage_r               <= FSM_SLC_FILL_WAIT;
                    end
                end

                FSM_SLC_FILL_WAIT: begin
                    if (slc_rsp_valid) begin
                        if (slc_rsp_ecc_ce) begin
                            ecc_ce_r      <= 1'b1;
                            perf_ecc_ce_r <= 1'b1;
                        end
                        if (slc_rsp_ecc_ue) begin
                            ecc_ue_r           <= 1'b1;
                            poison_r           <= 1'b1;
                            final_state_r      <= DIR_ST_POISON;
                            perf_ecc_ue_r      <= 1'b1;
                            perf_poison_seen_r <= 1'b1;
                        end
                        if (mshr_alloc_done_r) begin
                            slc_mshr_retire_valid_r  <= 1'b1;
                            slc_mshr_retire_txn_id_r <= req_r.txn_id;
                            mshr_alloc_done_r        <= 1'b0;
                        end
                        if (slc_amo_after_fill_r && !slc_rsp_ecc_ue) begin
                            slc_amo_after_fill_r <= 1'b0;
                            stage_r              <= FSM_SLC_CMD;
                        end else begin
                            stage_r <= FSM_DIR_COMMIT;
                        end
                    end
                end

                FSM_DIR_COMMIT: begin
                    if (!dir_upd_valid_r && !slc_cmd_valid_r) begin
                        l2_dir_entry_t commit_ent;
                        moesi_dir_state_e commit_st;

                        if (poison_r) begin
                            commit_st               = DIR_ST_POISON;
                            commit_ent.valid        = 1'b1;
                            commit_ent.state        = commit_st;
                            commit_ent.line_tag     = req_r.addr[L2_PA_W-1:7];
                            commit_ent.owner_node   = '0;
                            commit_ent.sharer_vec   = '0;
                            commit_ent.dirty_in_llc = next_dirty_llc_r;
                            commit_ent.sf_tracked   = 1'b1;
                            commit_ent.rrpv         = 2'd0;
                            commit_ent.poison       = 1'b1;
                        end else if (race_nack_r) begin
                            // Aborted/NACKed transaction must restore prior stable directory state
                            commit_st               = dir_ent_r.state;
                            commit_ent              = dir_ent_r;
                            commit_ent.valid        = (commit_st != DIR_ST_I);
                            commit_ent.line_tag     = req_r.addr[L2_PA_W-1:7];
                            commit_ent.sf_tracked   = 1'b1;
                            commit_ent.poison       = 1'b0;
                        end else begin
                            commit_st               = final_state_r;
                            commit_ent.valid        = (commit_st != DIR_ST_I);
                            commit_ent.state        = commit_st;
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

                        trk_check_valid_r <= 1'b1;
                        trk_check_entry_r <= commit_ent;

                        if (mshr_alloc_done_r) begin
                            slc_mshr_retire_valid_r  <= 1'b1;
                            slc_mshr_retire_txn_id_r <= req_r.txn_id;
                            mshr_alloc_done_r        <= 1'b0;
                        end
                        stage_r <= FSM_SEND_RSP;
                    end
                end

                FSM_SEND_RSP: begin
                    if (!dir_upd_valid_r && !coh_rsp_out_r.valid) begin
                        moesi_stable_e eff_grant;
                        coh_rsp_op_e   eff_op;

                        eff_grant = (poison_r || race_nack_r) ? MOESI_I : grant_stable_r;
                        eff_op    = choose_rsp_op(req_r.op, eff_grant, data_is_dirty_r, poison_r, race_nack_r);

                        coh_rsp_out_r.valid       <= 1'b1;
                        coh_rsp_out_r.txn_id      <= req_r.txn_id;
                        coh_rsp_out_r.src_node    <= {4'd0, local_die_id};
                        coh_rsp_out_r.dst_node    <= req_r.src_node;
                        coh_rsp_out_r.rsp_op      <= eff_op;
                        coh_rsp_out_r.grant_state <= eff_grant;
                        coh_rsp_out_r.addr        <= req_r.addr;
                        coh_rsp_out_r.data        <= data_buf_r;
                        coh_rsp_out_r.sector_mask <= sector_mask_r;
                        coh_rsp_out_r.dirty       <= !race_nack_r && data_is_dirty_r && ((req_r.op == COH_REQ_GETM) || (req_r.op == COH_REQ_GETS));
                        coh_rsp_out_r.ecc_ce      <= ecc_ce_r;
                        coh_rsp_out_r.ecc_ue      <= ecc_ue_r;
                        coh_rsp_out_r.poison      <= poison_r;

                        if (ord_active_r) begin
                            ord_retire_valid_r  <= 1'b1;
                            ord_retire_addr_r   <= req_r.addr;
                            ord_retire_txn_id_r <= req_r.txn_id;
                            ord_active_r        <= 1'b0;
                        end

                        stage_r <= FSM_IDLE;
                    end
                end

                default: begin
                    stage_r <= FSM_IDLE;
                end
            endcase
        end
    end

    `UNUSED_VAR (race_upgrade_loser_nack)
    `UNUSED_VAR (cap_stall_r)
    `UNUSED_VAR (need_back_inv_r)
    `UNUSED_VAR (dir_hit_r)
    `UNUSED_VAR (l2_hit_r)
    `UNUSED_VAR (snp_needed_r)
    `UNUSED_VAR (have_data_r)
    `UNUSED_VAR (vic_ent_r.valid)
    `UNUSED_VAR (vic_ent_r.line_tag)
    `UNUSED_VAR (vic_ent_r.owner_node)
    `UNUSED_VAR (vic_ent_r.dirty_in_llc)
    `UNUSED_VAR (vic_ent_r.sf_tracked)
    `UNUSED_VAR (vic_ent_r.rrpv)
    `UNUSED_VAR (vic_ent_r.poison)
    `UNUSED_VAR (ack_done_txn_id)
    `UNUSED_VAR (slc_rsp_txn_id)
    `UNUSED_VAR (slc_rsp_way)
    `UNUSED_VAR (slc_rsp_victim_addr)
    `UNUSED_VAR (slc_rsp_victim_valid)
    `UNUSED_VAR (slc_rsp_victim_dirty)
    `UNUSED_VAR (slc_rsp_victim_data)
    `UNUSED_VAR (mem_fill_rsp.txn_id)
    `UNUSED_VAR (mem_fill_rsp.addr)

endmodule
