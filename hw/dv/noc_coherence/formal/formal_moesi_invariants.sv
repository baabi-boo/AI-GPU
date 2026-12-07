// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_formal_moesi_invariants
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;
#(
    parameter int SF_WAYS = 2
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              sym_local_die_id,
    input  l2_repl_policy_e                   sym_repl_policy,
    // Symbolic inputs driving MOESI FSM + Sharer Tracker
    input  logic                              sym_eval_valid,
    input  l2_coh_req_t                       sym_eval_req,
    input  logic                              sym_eval_dir_hit,
    input  logic [0:0]                        sym_eval_dir_way,
    input  l2_dir_entry_t                     sym_eval_dir_entry,
    input  logic                              sym_eval_need_alloc,
    input  logic [0:0]                        sym_eval_alloc_way,
    input  logic                              sym_eval_need_back_inv,
    input  l2_dir_entry_t                     sym_eval_victim_entry,
    input  logic [L2_PA_W-1:0]                sym_eval_victim_addr,
    input  logic                              sym_eval_cap_stall,
    input  logic                              sym_eval_ecc_ce,
    input  logic                              sym_eval_ecc_ue,
    input  logic                              sym_dir_upd_ready,
    input  logic                              sym_snp_cmd_ready,
    input  logic                              sym_ack_arm_ready,
    input  logic                              sym_ack_done_valid,
    input  logic                              sym_ack_done_dirty,
    input  logic                              sym_ack_done_clean,
    input  logic [L2_SECTOR_BITS-1:0]         sym_ack_done_data,
    input  logic [1:0]                        sym_ack_done_smask,
    input  logic                              sym_ack_done_nack,
    input  logic                              sym_ack_done_poison,
    input  logic                              sym_ack_done_ce,
    input  logic                              sym_ack_done_ue,
    input  logic                              sym_slc_cmd_ready,
    input  logic                              sym_slc_rsp_valid,
    input  logic                              sym_slc_rsp_hit,
    input  logic                              sym_slc_rsp_dirty,
    input  logic [L2_SECTOR_BITS-1:0]         sym_slc_rsp_rdata,
    input  logic                              sym_slc_rsp_ce,
    input  logic                              sym_slc_rsp_ue,
    input  logic                              sym_slc_mshr_ready,
    input  logic                              sym_slc_mshr_full,
    input  logic                              sym_mem_req_ready,
    input  p2_backing_mem_rsp_t               sym_mem_fill_rsp,
    input  logic                              sym_coh_rsp_ready,
    // Symbolic inputs for race resolver (bypassed racing request)
    input  logic                              sym_race_req_valid,
    input  l2_coh_req_t                       sym_race_req,
    input  logic                              sym_race_rsp_ready,
    // Symbolic inputs for standalone sharer tracker & proto checker
    input  logic                              sym_trk_chk_valid,
    input  l2_dir_entry_t                     sym_trk_chk_entry,
    input  logic                              sym_proto_raw_upd_valid,
    input  logic [L2_PA_W-1:0]                sym_proto_raw_addr,
    input  moesi_dir_state_e                  sym_proto_raw_prev_st,
    input  l2_dir_entry_t                     sym_proto_raw_entry,
    input  coh_req_op_e                       sym_proto_raw_op,
    output logic                              formal_ok_out
);

    localparam int WAY_W = (SF_WAYS > 1) ? $clog2(SF_WAYS) : 1;

    // -------------------------------------------------------------------------
    // Independent SWMR & Transition Reference Functions
    // -------------------------------------------------------------------------
    function automatic logic [4:0] ref_popcnt16(
        input logic [15:0] v
    );
        logic [4:0] c;
        c = 5'd0;
        for (int b = 0; b < 16; ++b) begin
            c = c + {4'd0, v[b]};
        end
        return c;
    endfunction

    function automatic logic [15:0] ref_node_mask(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic [15:0] m;
        m = '0;
        m[nid[3:0]] = 1'b1;
        return m;
    endfunction

    function automatic logic ref_swmr_ok(
        input l2_dir_entry_t ent
    );
        logic [4:0]  pc;
        logic [15:0] om;
        if (!ent.valid) begin
            return ((ent.state == DIR_ST_I) || (ent.state == DIR_ST_POISON)) &&
                   (ent.sharer_vec == 16'd0);
        end
        pc = ref_popcnt16(ent.sharer_vec);
        om = ref_node_mask(ent.owner_node);
        case (ent.state)
            DIR_ST_I: return (ent.sharer_vec == 16'd0);
            DIR_ST_S: return (pc >= 5'd1);
            DIR_ST_E,
            DIR_ST_M: return (pc == 5'd1) && ((ent.sharer_vec & om) == om);
            DIR_ST_O: return (pc >= 5'd1) && ((ent.sharer_vec & om) == om);
            default:  return 1'b1;
        endcase
    endfunction

    function automatic logic ref_dir_entry_legal_input(
        input l2_dir_entry_t ent,
        input logic [L2_PA_W-1:0] addr
    );
        if (!ent.valid) begin
            return (ent.state == DIR_ST_I) && (ent.sharer_vec == 16'd0) && !ent.poison;
        end
        if (ent.line_tag != addr[L2_PA_W-1:7]) begin
            return 1'b0;
        end
        if (int'(ent.owner_node) >= L2_MAX_SHARERS) begin
            return 1'b0;
        end
        return l2_state_is_stable(ent.state) && ref_swmr_ok(ent) && !ent.poison;
    endfunction

    // -------------------------------------------------------------------------
    // 1. MOESI FSM <-> Sharer Tracker <-> Race Resolver Coupled Subsystem
    // -------------------------------------------------------------------------
    logic                         fsm_eval_ready;
    moesi_dir_state_e             trk_cur_state;
    logic [L2_MAX_SHARERS-1:0]    trk_cur_sharer_vec;
    logic [L2_NODE_ID_W-1:0]      trk_cur_owner_node;
    logic                         trk_cur_dirty_in_llc;
    coh_req_op_e                  trk_req_op;
    logic [L2_NODE_ID_W-1:0]      trk_req_src_node;
    logic                         trk_req_src_die;
    logic [L2_MAX_SHARERS-1:0]    trk_snoop_tgt_mask;
    logic [4:0]                   trk_snoop_ack_cnt;
    coh_snp_op_e                  trk_snoop_op;
    logic                         trk_snoop_needed;
    logic                         trk_snp_owner_only;
    logic                         trk_snp_remote_die;
    logic                         trk_req_is_sharer;
    logic                         trk_req_is_owner;
    logic                         trk_has_other_sharers;
    logic [L2_MAX_SHARERS-1:0]    trk_other_sharers;
    logic [L2_MAX_SHARERS-1:0]    trk_next_sharer_vec;
    logic [L2_NODE_ID_W-1:0]      trk_next_owner_node;
    logic                         trk_next_dirty_in_llc;
    logic                         trk_allow_excl;
    logic                         trk_check_valid;
    l2_dir_entry_t                trk_check_entry;
    logic                         trk_invariant_ok;
    logic                         trk_inv_err_sticky;

    logic                         ord_alloc_valid;
    logic [L2_PA_W-1:0]           ord_alloc_addr;
    logic [L2_TXN_ID_W-1:0]       ord_alloc_txn_id;
    moesi_dir_state_e             ord_alloc_state;
    logic                         ord_retire_valid;
    logic [L2_PA_W-1:0]           ord_retire_addr;
    logic [L2_TXN_ID_W-1:0]       ord_retire_txn_id;

    logic                         dir_upd_valid;
    logic [L2_PA_W-1:0]           dir_upd_addr;
    logic [WAY_W-1:0]             dir_upd_way;
    l2_dir_entry_t                dir_upd_entry;

    logic                         snp_cmd_valid;
    logic [L2_TXN_ID_W-1:0]       snp_cmd_txn_id;
    logic [L2_MAX_SHARERS-1:0]    snp_cmd_tgt_mask;
    coh_snp_op_e                  snp_cmd_op;
    logic [L2_PA_W-1:0]           snp_cmd_addr;
    logic                         snp_cmd_need_data;

    logic                         ack_arm_valid;
    logic [L2_TXN_ID_W-1:0]       ack_arm_txn_id;
    logic [L2_PA_W-1:0]           ack_arm_addr;
    logic [L2_MAX_SHARERS-1:0]    ack_arm_expected_mask;
    logic                         ack_arm_expect_data;

    logic                         slc_cmd_valid;
    logic                         slc_cmd_is_write;
    logic                         slc_cmd_is_fill;
    logic                         slc_cmd_is_evict;
    logic                         slc_cmd_is_amo;
    l2_amo_op_e                   slc_cmd_amo_op;
    l2_dtype_e                    slc_cmd_dtype;
    l2_repl_policy_e              slc_repl_policy;
    logic [L2_TXN_ID_W-1:0]       slc_cmd_txn_id;
    logic [L2_PA_W-1:0]           slc_cmd_addr;
    logic [1:0]                   slc_cmd_sector_mask;
    logic [L2_SECTOR_BITS-1:0]    slc_cmd_wdata;
    logic [63:0]                  slc_cmd_cmp_data;
    logic [2:0]                   slc_cmd_mig_part_id;
    logic [3:0]                   slc_cmd_way_override;
    logic                         slc_cmd_way_override_en;

    logic                         slc_rsp_ready;
    logic                         slc_mshr_alloc_valid;
    l2_mshr_entry_t               slc_mshr_alloc_entry;
    logic                         slc_mshr_retire_valid;
    logic [L2_TXN_ID_W-1:0]       slc_mshr_retire_txn_id;

    p2_backing_mem_req_t          mem_fill_req;
    logic                         mem_fill_rsp_ready;
    l2_coh_rsp_t                  coh_rsp_out;
    logic                         ack_done_ready;

    logic                         race_fsm_busy;
    logic [L2_TXN_ID_W-1:0]       race_fsm_txn_id;
    l2_coh_req_t                  race_fsm_active_req;
    moesi_dir_state_e             race_fsm_dir_state;
    logic [L2_NODE_ID_W-1:0]      race_fsm_owner_node;
    logic [L2_MAX_SHARERS-1:0]    race_fsm_snp_mask;
    logic                         race_fsm_ecc_ue_seen;
    logic                         race_force_poison;
    logic                         race_absorb_wb_data;
    logic [L2_SECTOR_BITS-1:0]    race_wb_data_buf;
    logic                         race_upgrade_loser_nack;

    logic                         race_req_ready;
    logic                         synth_ack_valid;
    logic [L2_TXN_ID_W-1:0]       synth_ack_txn_id;
    logic [L2_NODE_ID_W-1:0]      synth_ack_src_node;
    logic                         synth_ack_has_data;
    logic                         synth_ack_dirty;
    logic [L2_SECTOR_BITS-1:0]    synth_ack_data;
    logic                         synth_ack_poison;
    l2_coh_rsp_t                  race_rsp_out;
    logic [31:0]                  wb_snoop_races_cnt;
    logic [31:0]                  upgrade_races_cnt;
    logic [31:0]                  evict_snoop_races_cnt;
    logic [31:0]                  poison_events_cnt;

    VX_l2_sharer_tracker u_trk (
        .clk                      (clk),
        .reset                    (reset),
        .cur_state                (trk_cur_state),
        .cur_sharer_vec           (trk_cur_sharer_vec),
        .cur_owner_node           (trk_cur_owner_node),
        .cur_dirty_in_llc         (trk_cur_dirty_in_llc),
        .req_op                   (trk_req_op),
        .req_src_node             (trk_req_src_node),
        .req_src_die              (trk_req_src_die),
        .local_die_id             (sym_local_die_id),
        .snoop_tgt_mask           (trk_snoop_tgt_mask),
        .snoop_ack_cnt            (trk_snoop_ack_cnt),
        .snoop_op_out             (trk_snoop_op),
        .snoop_needed             (trk_snoop_needed),
        .snoop_targets_owner_only (trk_snp_owner_only),
        .snoop_targets_remote_die (trk_snp_remote_die),
        .req_is_already_sharer    (trk_req_is_sharer),
        .req_is_owner             (trk_req_is_owner),
        .has_other_sharers        (trk_has_other_sharers),
        .other_sharers_mask       (trk_other_sharers),
        .next_sharer_vec          (trk_next_sharer_vec),
        .next_owner_node          (trk_next_owner_node),
        .next_dirty_in_llc        (trk_next_dirty_in_llc),
        .allow_exclusive_grant    (trk_allow_excl),
        .check_valid              (trk_check_valid),
        .check_entry              (trk_check_entry),
        .invariant_ok             (trk_invariant_ok),
        .invariant_err_sticky     (trk_inv_err_sticky),
        .owner_xfer_cnt_out       (),
        .dirty_share_cnt_out      (),
        .remote_sharer_hits_out   ()
    );

    VX_l2_moesi_fsm #(
        .SF_WAYS (SF_WAYS)
    ) u_fsm (
        .clk                       (clk),
        .reset                     (reset),
        .local_die_id              (sym_local_die_id),
        .repl_policy               (sym_repl_policy),
        .eval_valid                (sym_eval_valid),
        .eval_ready                (fsm_eval_ready),
        .eval_req                  (sym_eval_req),
        .eval_dir_hit              (sym_eval_dir_hit),
        .eval_dir_way              (sym_eval_dir_way),
        .eval_dir_entry            (sym_eval_dir_entry),
        .eval_need_alloc           (sym_eval_need_alloc),
        .eval_alloc_way            (sym_eval_alloc_way),
        .eval_need_back_inv        (sym_eval_need_back_inv),
        .eval_victim_entry         (sym_eval_victim_entry),
        .eval_victim_addr          (sym_eval_victim_addr),
        .eval_capacity_stall       (sym_eval_cap_stall),
        .eval_ecc_ce               (sym_eval_ecc_ce),
        .eval_ecc_ue               (sym_eval_ecc_ue),
        .trk_cur_state             (trk_cur_state),
        .trk_cur_sharer_vec        (trk_cur_sharer_vec),
        .trk_cur_owner_node        (trk_cur_owner_node),
        .trk_cur_dirty_in_llc      (trk_cur_dirty_in_llc),
        .trk_req_op                (trk_req_op),
        .trk_req_src_node          (trk_req_src_node),
        .trk_req_src_die           (trk_req_src_die),
        .trk_snoop_tgt_mask        (trk_snoop_tgt_mask),
        .trk_snoop_op              (trk_snoop_op),
        .trk_snoop_needed          (trk_snoop_needed),
        .trk_next_sharer_vec       (trk_next_sharer_vec),
        .trk_next_owner_node       (trk_next_owner_node),
        .trk_next_dirty_in_llc     (trk_next_dirty_in_llc),
        .trk_allow_exclusive_grant (trk_allow_excl),
        .trk_check_valid           (trk_check_valid),
        .trk_check_entry           (trk_check_entry),
        .ord_alloc_valid           (ord_alloc_valid),
        .ord_alloc_addr            (ord_alloc_addr),
        .ord_alloc_txn_id          (ord_alloc_txn_id),
        .ord_alloc_state           (ord_alloc_state),
        .ord_retire_valid          (ord_retire_valid),
        .ord_retire_addr           (ord_retire_addr),
        .ord_retire_txn_id         (ord_retire_txn_id),
        .dir_upd_valid             (dir_upd_valid),
        .dir_upd_ready             (sym_dir_upd_ready),
        .dir_upd_addr              (dir_upd_addr),
        .dir_upd_way               (dir_upd_way),
        .dir_upd_entry             (dir_upd_entry),
        .snp_cmd_valid             (snp_cmd_valid),
        .snp_cmd_ready             (sym_snp_cmd_ready),
        .snp_cmd_txn_id            (snp_cmd_txn_id),
        .snp_cmd_tgt_mask          (snp_cmd_tgt_mask),
        .snp_cmd_op                (snp_cmd_op),
        .snp_cmd_addr              (snp_cmd_addr),
        .snp_cmd_need_data         (snp_cmd_need_data),
        .ack_arm_valid             (ack_arm_valid),
        .ack_arm_ready             (sym_ack_arm_ready),
        .ack_arm_txn_id            (ack_arm_txn_id),
        .ack_arm_addr              (ack_arm_addr),
        .ack_arm_expected_mask     (ack_arm_expected_mask),
        .ack_arm_expect_data       (ack_arm_expect_data),
        .ack_done_valid            (sym_ack_done_valid),
        .ack_done_ready            (ack_done_ready),
        .ack_done_txn_id           (snp_cmd_txn_id),
        .ack_done_dirty_data_valid (sym_ack_done_dirty),
        .ack_done_clean_data_valid (sym_ack_done_clean),
        .ack_done_data_buf         (sym_ack_done_data),
        .ack_done_sector_mask      (sym_ack_done_smask),
        .ack_done_nack_seen        (sym_ack_done_nack),
        .ack_done_poison_seen      (sym_ack_done_poison),
        .ack_done_ecc_ce_seen      (sym_ack_done_ce),
        .ack_done_ecc_ue_seen      (sym_ack_done_ue),
        .slc_cmd_valid             (slc_cmd_valid),
        .slc_cmd_ready             (sym_slc_cmd_ready),
        .slc_cmd_is_write          (slc_cmd_is_write),
        .slc_cmd_is_fill           (slc_cmd_is_fill),
        .slc_cmd_is_evict          (slc_cmd_is_evict),
        .slc_cmd_is_amo            (slc_cmd_is_amo),
        .slc_cmd_amo_op            (slc_cmd_amo_op),
        .slc_cmd_dtype             (slc_cmd_dtype),
        .slc_repl_policy           (slc_repl_policy),
        .slc_cmd_txn_id            (slc_cmd_txn_id),
        .slc_cmd_addr              (slc_cmd_addr),
        .slc_cmd_sector_mask       (slc_cmd_sector_mask),
        .slc_cmd_wdata             (slc_cmd_wdata),
        .slc_cmd_cmp_data          (slc_cmd_cmp_data),
        .slc_cmd_mig_part_id       (slc_cmd_mig_part_id),
        .slc_cmd_way_override      (slc_cmd_way_override),
        .slc_cmd_way_override_en   (slc_cmd_way_override_en),
        .slc_rsp_valid             (sym_slc_rsp_valid),
        .slc_rsp_ready             (slc_rsp_ready),
        .slc_rsp_txn_id            (slc_cmd_txn_id),
        .slc_rsp_hit               (sym_slc_rsp_hit),
        .slc_rsp_dirty             (sym_slc_rsp_dirty),
        .slc_rsp_way               (4'd0),
        .slc_rsp_rdata             (sym_slc_rsp_rdata),
        .slc_rsp_victim_addr       (48'd0),
        .slc_rsp_victim_valid      (1'b0),
        .slc_rsp_victim_dirty      (1'b0),
        .slc_rsp_victim_data       ('0),
        .slc_rsp_ecc_ce            (sym_slc_rsp_ce),
        .slc_rsp_ecc_ue            (sym_slc_rsp_ue),
        .slc_mshr_alloc_valid      (slc_mshr_alloc_valid),
        .slc_mshr_alloc_ready      (sym_slc_mshr_ready),
        .slc_mshr_alloc_entry      (slc_mshr_alloc_entry),
        .slc_mshr_retire_valid     (slc_mshr_retire_valid),
        .slc_mshr_retire_txn_id    (slc_mshr_retire_txn_id),
        .slc_mshr_full             (sym_slc_mshr_full),
        .mem_fill_req              (mem_fill_req),
        .mem_fill_req_ready        (sym_mem_req_ready),
        .mem_fill_rsp              (sym_mem_fill_rsp),
        .mem_fill_rsp_ready        (mem_fill_rsp_ready),
        .coh_rsp_out               (coh_rsp_out),
        .coh_rsp_out_ready         (sym_coh_rsp_ready),
        .race_fsm_busy             (race_fsm_busy),
        .race_fsm_txn_id           (race_fsm_txn_id),
        .race_fsm_active_req       (race_fsm_active_req),
        .race_fsm_dir_state        (race_fsm_dir_state),
        .race_fsm_owner_node       (race_fsm_owner_node),
        .race_fsm_snoop_pend_mask  (race_fsm_snp_mask),
        .race_fsm_ecc_ue_seen      (race_fsm_ecc_ue_seen),
        .race_force_poison         (race_force_poison),
        .race_absorb_wb_data       (race_absorb_wb_data),
        .race_wb_data_buf          (race_wb_data_buf),
        .race_upgrade_loser_nack   (race_upgrade_loser_nack),
        .perf_req_valid            (),
        .perf_req_op               (),
        .perf_l2_hit               (),
        .perf_l2_miss              (),
        .perf_snoop_sent           (),
        .perf_snoop_hit            (),
        .perf_wb_commit            (),
        .perf_mshr_stall           (),
        .perf_ecc_ce               (),
        .perf_ecc_ue               (),
        .perf_poison_seen          ()
    );

    VX_l2_race_resolver u_race (
        .clk                   (clk),
        .reset                 (reset),
        .race_req_valid        (sym_race_req_valid),
        .race_req_ready        (race_req_ready),
        .race_req              (sym_race_req),
        .fsm_busy              (race_fsm_busy),
        .fsm_txn_id            (race_fsm_txn_id),
        .fsm_active_req        (race_fsm_active_req),
        .fsm_dir_state         (race_fsm_dir_state),
        .fsm_owner_node        (race_fsm_owner_node),
        .fsm_snoop_pend_mask   (race_fsm_snp_mask),
        .fsm_ecc_ue_seen       (race_fsm_ecc_ue_seen),
        .synth_ack_valid       (synth_ack_valid),
        .synth_ack_txn_id      (synth_ack_txn_id),
        .synth_ack_src_node    (synth_ack_src_node),
        .synth_ack_has_data    (synth_ack_has_data),
        .synth_ack_dirty       (synth_ack_dirty),
        .synth_ack_data        (synth_ack_data),
        .synth_ack_poison      (synth_ack_poison),
        .race_rsp_out          (race_rsp_out),
        .race_rsp_ready        (sym_race_rsp_ready),
        .fsm_force_poison      (race_force_poison),
        .fsm_absorb_wb_data    (race_absorb_wb_data),
        .fsm_wb_data_buf       (race_wb_data_buf),
        .fsm_upgrade_loser_nack(race_upgrade_loser_nack),
        .wb_snoop_races_out    (wb_snoop_races_cnt),
        .upgrade_races_out     (upgrade_races_cnt),
        .evict_snoop_races_out (evict_snoop_races_cnt),
        .poison_events_out     (poison_events_cnt)
    );

    // -------------------------------------------------------------------------
    // 2. Protocol Checker Attached Live to FSM Directory Updates & Responses
    // -------------------------------------------------------------------------
    logic             proto_alert;
    logic [7:0]       proto_code;
    logic [L2_PA_W-1:0] proto_addr;
    moesi_dir_state_e proto_state;
    logic [31:0]      proto_checks_cnt;
    logic [31:0]      proto_violations_cnt;
    logic [31:0]      proto_swmr_errs;
    logic [31:0]      proto_trans_errs;
    logic [31:0]      proto_rsp_errs;
    logic [31:0]      proto_dwell_errs;

    moesi_dir_state_e fsm_prev_dir_st_q;
    logic [L2_MAX_SHARERS-1:0] fsm_prev_sharer_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            fsm_prev_dir_st_q <= DIR_ST_I;
            fsm_prev_sharer_q <= 16'd0;
        end else begin
            if (sym_eval_valid && fsm_eval_ready) begin
                fsm_prev_dir_st_q <= sym_eval_dir_entry.state;
                fsm_prev_sharer_q <= sym_eval_dir_entry.sharer_vec;
            end
            if (dir_upd_valid && sym_dir_upd_ready) begin
                fsm_prev_dir_st_q <= dir_upd_entry.state;
                fsm_prev_sharer_q <= dir_upd_entry.sharer_vec;
            end
        end
    end

    logic live_proto_chk_en;
    assign live_proto_chk_en = !(
        (dir_upd_valid && (fsm_prev_dir_st_q == DIR_ST_O) &&
         ((dir_upd_entry.state == DIR_ST_MO_A) || (dir_upd_entry.state == DIR_ST_SI_A))) ||
        (dir_upd_valid && (dir_upd_entry.state == DIR_ST_II_A))
    );

    VX_l2_proto_checker #(
        .TRACK_SLOTS   (4),
        .DWELL_MAX_DEF (64),
        .MAX_SHARERS   (L2_MAX_SHARERS)
    ) u_proto_live (
        .clk                        (clk),
        .reset                      (reset),
        .chk_en                     (live_proto_chk_en),
        .clear_sticky               (1'b0),
        .dwell_thresh_cfg           (12'd64),
        .dir_upd_valid              (dir_upd_valid && sym_dir_upd_ready),
        .dir_upd_addr               (dir_upd_addr),
        .dir_prev_state             (fsm_prev_dir_st_q),
        .dir_new_entry              (dir_upd_entry),
        .dir_cause_op               (COH_REQ_NONE),
        .coh_rsp_valid              (coh_rsp_out.valid && sym_coh_rsp_ready),
        .coh_rsp                    (coh_rsp_out),
        .coh_cur_sharer_vec         (fsm_prev_sharer_q),
        .coh_cur_dir_state          (fsm_prev_dir_st_q),
        .txn_start_valid            (ord_alloc_valid),
        .txn_start_id               (ord_alloc_txn_id),
        .txn_start_addr             (ord_alloc_addr),
        .txn_start_state            (ord_alloc_state),
        .txn_done_valid             (ord_retire_valid),
        .txn_done_id                (ord_retire_txn_id),
        .proto_violation_alert      (proto_alert),
        .proto_violation_code       (proto_code),
        .proto_violation_addr       (proto_addr),
        .proto_violation_state      (proto_state),
        .proto_checks_cnt_out       (proto_checks_cnt),
        .proto_violations_cnt_out   (proto_violations_cnt),
        .proto_swmr_errs_cnt_out    (proto_swmr_errs),
        .proto_trans_errs_cnt_out   (proto_trans_errs),
        .proto_rsp_errs_cnt_out     (proto_rsp_errs),
        .proto_dwell_errs_cnt_out   (proto_dwell_errs),
        .proto_max_dwell_out        (),
        .proto_active_trans_cnt_out (),
        .proto_last_err_code_out    (),
        .proto_last_err_cycle_out   (),
        .proto_err_hist_codes_out   (),
        .proto_err_hist_cycles_out  ()
    );

    // -------------------------------------------------------------------------
    // 3. Standalone Protocol Checker & Sharer Tracker for Fault-Rejection Check
    // -------------------------------------------------------------------------
    logic       raw_proto_alert;
    logic [7:0] raw_proto_code;

    VX_l2_proto_checker #(
        .TRACK_SLOTS   (4),
        .DWELL_MAX_DEF (64),
        .MAX_SHARERS   (L2_MAX_SHARERS)
    ) u_proto_raw (
        .clk                        (clk),
        .reset                      (reset),
        .chk_en                     (1'b1),
        .clear_sticky               (1'b0),
        .dwell_thresh_cfg           (12'd64),
        .dir_upd_valid              (sym_proto_raw_upd_valid),
        .dir_upd_addr               (sym_proto_raw_addr),
        .dir_prev_state             (sym_proto_raw_prev_st),
        .dir_new_entry              (sym_proto_raw_entry),
        .dir_cause_op               (sym_proto_raw_op),
        .coh_rsp_valid              (1'b0),
        .coh_rsp                    ('0),
        .coh_cur_sharer_vec         (16'd0),
        .coh_cur_dir_state          (DIR_ST_I),
        .txn_start_valid            (1'b0),
        .txn_start_id               (8'd0),
        .txn_start_addr             (48'd0),
        .txn_start_state            (DIR_ST_I),
        .txn_done_valid             (1'b0),
        .txn_done_id                (8'd0),
        .proto_violation_alert      (raw_proto_alert),
        .proto_violation_code       (raw_proto_code),
        .proto_violation_addr       (),
        .proto_violation_state      (),
        .proto_checks_cnt_out       (),
        .proto_violations_cnt_out   (),
        .proto_swmr_errs_cnt_out    (),
        .proto_trans_errs_cnt_out   (),
        .proto_rsp_errs_cnt_out     (),
        .proto_dwell_errs_cnt_out   (),
        .proto_max_dwell_out        (),
        .proto_active_trans_cnt_out (),
        .proto_last_err_code_out    (),
        .proto_last_err_cycle_out   (),
        .proto_err_hist_codes_out   (),
        .proto_err_hist_cycles_out  ()
    );

    logic trk_standalone_ok;
    VX_l2_sharer_tracker u_trk_standalone (
        .clk                      (clk),
        .reset                    (reset),
        .cur_state                (DIR_ST_I),
        .cur_sharer_vec           (16'd0),
        .cur_owner_node           (5'd0),
        .cur_dirty_in_llc         (1'b0),
        .req_op                   (COH_REQ_NONE),
        .req_src_node             (5'd0),
        .req_src_die              (1'b0),
        .local_die_id             (1'b0),
        .snoop_tgt_mask           (),
        .snoop_ack_cnt            (),
        .snoop_op_out             (),
        .snoop_needed             (),
        .snoop_targets_owner_only (),
        .snoop_targets_remote_die (),
        .req_is_already_sharer    (),
        .req_is_owner             (),
        .has_other_sharers        (),
        .other_sharers_mask       (),
        .next_sharer_vec          (),
        .next_owner_node          (),
        .next_dirty_in_llc        (),
        .allow_exclusive_grant    (),
        .check_valid              (sym_trk_chk_valid),
        .check_entry              (sym_trk_chk_entry),
        .invariant_ok             (trk_standalone_ok),
        .invariant_err_sticky     (),
        .owner_xfer_cnt_out       (),
        .dirty_share_cnt_out      (),
        .remote_sharer_hits_out   ()
    );

    // Shadow tracking for race resolver & raw proto checker
    logic                         prev_wb_race_hit_q;
    logic                         prev_wb_race_retry_q;
    logic [L2_SECTOR_BITS-1:0]    prev_wb_race_data_q;
    logic [L2_TXN_ID_W-1:0]       prev_wb_race_txn_q;
    logic                         prev_upg_race_hit_q;
    logic [L2_NODE_ID_W-1:0]      prev_upg_race_node_q;
    logic                         prev_raw_swmr_bad_q;
    logic                         prev_raw_trans_bad_q;
    logic                         prev_raw_tag_bad_q;
    moesi_dir_state_e             last_committed_st_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_wb_race_hit_q   <= 1'b0;
            prev_wb_race_retry_q <= 1'b0;
            prev_wb_race_data_q  <= '0;
            prev_wb_race_txn_q   <= 8'd0;
            prev_upg_race_hit_q  <= 1'b0;
            prev_upg_race_node_q <= 5'd0;
            prev_raw_swmr_bad_q  <= 1'b0;
            prev_raw_trans_bad_q <= 1'b0;
            prev_raw_tag_bad_q   <= 1'b0;
            last_committed_st_q  <= DIR_ST_I;
        end else begin
            logic r_fire;
            logic same_l;
            logic snooped;
            logic was_own;
            r_fire  = sym_race_req_valid && race_req_ready && !sym_race_req.poison &&
                      !(race_fsm_busy && (sym_race_req.addr[L2_PA_W-1:7] == race_fsm_active_req.addr[L2_PA_W-1:7]) &&
                        race_fsm_ecc_ue_seen);
            same_l  = race_fsm_busy && (sym_race_req.addr[L2_PA_W-1:7] == race_fsm_active_req.addr[L2_PA_W-1:7]);
            snooped = race_fsm_snp_mask[sym_race_req.src_node[3:0]];
            was_own = (sym_race_req.src_node == race_fsm_owner_node);

            prev_wb_race_hit_q   <= r_fire && same_l && ((sym_race_req.op == COH_REQ_PUTM) || (sym_race_req.op == COH_REQ_PUTO)) &&
                                    (snooped || was_own);
            prev_wb_race_retry_q <= r_fire && (!same_l || !(snooped || was_own)) &&
                                    ((sym_race_req.op == COH_REQ_PUTM) || (sym_race_req.op == COH_REQ_PUTO));
            prev_wb_race_data_q  <= sym_race_req.wdata;
            prev_wb_race_txn_q   <= race_fsm_txn_id;
            prev_upg_race_hit_q  <= r_fire && same_l && (sym_race_req.op == COH_REQ_UPGRADE) &&
                                    ((race_fsm_active_req.op == COH_REQ_UPGRADE) || (race_fsm_active_req.op == COH_REQ_GETM));
            prev_upg_race_node_q <= sym_race_req.src_node;

            prev_raw_swmr_bad_q  <= sym_proto_raw_upd_valid && sym_proto_raw_entry.valid &&
                                    ((sym_proto_raw_entry.state == DIR_ST_M) || (sym_proto_raw_entry.state == DIR_ST_E)) &&
                                    (ref_popcnt16(sym_proto_raw_entry.sharer_vec) > 5'd1);
            prev_raw_trans_bad_q <= sym_proto_raw_upd_valid &&
                                    (sym_proto_raw_prev_st == DIR_ST_POISON) &&
                                    (sym_proto_raw_entry.state == DIR_ST_M);
            prev_raw_tag_bad_q   <= sym_proto_raw_upd_valid && sym_proto_raw_entry.valid &&
                                    (sym_proto_raw_entry.line_tag != sym_proto_raw_addr[L2_PA_W-1:7]);

            if (dir_upd_valid && sym_dir_upd_ready) begin
                last_committed_st_q <= dir_upd_entry.state;
            end
        end
    end

    assign formal_ok_out = !proto_alert && !trk_inv_err_sticky;

    // -------------------------------------------------------------------------
    // Formal Assumptions, SWMR & Race Proofs, and >= 10 Reachability Covers
    // -------------------------------------------------------------------------
`ifdef FORMAL
    reg [7:0] f_cyc_q;
    initial f_cyc_q = 8'd0;

    logic stale_accepted_q;
    logic stale_response_due_q;
    logic [L2_TXN_ID_W-1:0] stale_txn_q, stale_response_txn_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            stale_accepted_q     <= 1'b0;
            stale_response_due_q <= 1'b0;
            stale_txn_q          <= '0;
            stale_response_txn_q <= '0;
        end else begin
            stale_accepted_q <= sym_eval_valid && fsm_eval_ready &&
                (sym_eval_req.op == COH_REQ_UPGRADE) &&
                (!sym_eval_dir_hit || !sym_eval_dir_entry.sharer_vec[sym_eval_req.src_node[3:0]]) &&
                (!coh_rsp_out.valid || sym_coh_rsp_ready);
            stale_txn_q          <= sym_eval_req.txn_id;
            stale_response_due_q <= stale_accepted_q;
            stale_response_txn_q <= stale_txn_q;
        end
    end

    always_comb begin
        assume (reset == (f_cyc_q < 8'd2));

        // Legal coherence request encodings & node IDs [0..15]
        assume (int'(sym_eval_req.src_node) < L2_MAX_SHARERS);
        assume (sym_eval_req.op inside {
            COH_REQ_GETS, COH_REQ_GETM, COH_REQ_UPGRADE,
            COH_REQ_PUTS, COH_REQ_PUTE, COH_REQ_PUTO, COH_REQ_PUTM,
            COH_REQ_ATOMIC, COH_REQ_FLUSH_INV
        });
        assume (ref_dir_entry_legal_input(sym_eval_dir_entry, sym_eval_req.addr));
        assume (!sym_eval_need_back_inv);
        assume (!sym_eval_cap_stall);

        // A tracked upgrade may be legitimate or stale after an earlier invalidation.
        if (sym_eval_req.op == COH_REQ_UPGRADE) begin
            assume (sym_eval_dir_hit == sym_eval_dir_entry.valid);
            if (sym_eval_dir_hit && sym_eval_dir_entry.sharer_vec[sym_eval_req.src_node[3:0]]) begin
                assume ((sym_eval_dir_entry.state == DIR_ST_S) ||
                        (sym_eval_dir_entry.state == DIR_ST_O) ||
                        (sym_eval_dir_entry.state == DIR_ST_E));
            end
        end
        if (sym_eval_req.op == COH_REQ_PUTM) begin
            assume (sym_eval_dir_entry.valid && (sym_eval_dir_entry.state == DIR_ST_M));
            assume (sym_eval_dir_entry.owner_node == sym_eval_req.src_node);
        end
        if (sym_eval_req.op == COH_REQ_PUTO) begin
            assume (sym_eval_dir_entry.valid && (sym_eval_dir_entry.state == DIR_ST_O));
            assume (sym_eval_dir_entry.owner_node == sym_eval_req.src_node);
        end
        if (sym_eval_req.op == COH_REQ_PUTE) begin
            assume (sym_eval_dir_entry.valid && (sym_eval_dir_entry.state == DIR_ST_E));
            assume (sym_eval_dir_entry.owner_node == sym_eval_req.src_node);
        end
        if (sym_eval_req.op == COH_REQ_PUTS) begin
            assume (sym_eval_dir_entry.valid &&
                    ((sym_eval_dir_entry.state == DIR_ST_S) ||
                     ((sym_eval_dir_entry.state == DIR_ST_O) &&
                      (sym_eval_dir_entry.owner_node != sym_eval_req.src_node))));
            assume (sym_eval_dir_entry.sharer_vec[sym_eval_req.src_node[3:0]]);
        end

        // Race request node ID bounded
        assume (int'(sym_race_req.src_node) < L2_MAX_SHARERS);

        // Standalone raw proto checker avoids the debug guard all-ones corner
        assume (sym_proto_raw_entry.poison == 1'b0);
        assume (sym_proto_raw_entry.rrpv == 2'd0);
        assume (sym_proto_raw_addr[6:0] == 7'd0);
        assume (int'(sym_proto_raw_entry.owner_node) < L2_MAX_SHARERS);
        assume (int'(sym_trk_chk_entry.owner_node) < L2_MAX_SHARERS);
    end

    always @(posedge clk) begin
        f_cyc_q <= f_cyc_q + 8'd1;

        if (!reset && (f_cyc_q >= 8'd2)) begin
            // --- 1. Live MOESI FSM SWMR Invariants on Every Directory Update ---
            assert (!proto_alert);
            assert (proto_violations_cnt == 32'd0);
            assert (!trk_inv_err_sticky);

            if (dir_upd_valid) begin
                assert (ref_swmr_ok(dir_upd_entry));
                if (dir_upd_entry.state == DIR_ST_M) begin
                    assert (dir_upd_entry.valid);
                    assert (ref_popcnt16(dir_upd_entry.sharer_vec) == 5'd1);
                    assert (dir_upd_entry.sharer_vec[dir_upd_entry.owner_node[3:0]]);
                end else if (dir_upd_entry.state == DIR_ST_E) begin
                    assert (dir_upd_entry.valid);
                    assert (ref_popcnt16(dir_upd_entry.sharer_vec) == 5'd1);
                    assert (dir_upd_entry.sharer_vec[dir_upd_entry.owner_node[3:0]]);
                end else if (dir_upd_entry.state == DIR_ST_O) begin
                    assert (dir_upd_entry.valid);
                    assert (ref_popcnt16(dir_upd_entry.sharer_vec) >= 5'd1);
                    assert (dir_upd_entry.sharer_vec[dir_upd_entry.owner_node[3:0]]);
                end else if (dir_upd_entry.state == DIR_ST_I) begin
                    assert (dir_upd_entry.sharer_vec == 16'd0);
                end
            end

            // Standalone sharer_tracker invariant_ok exact equivalence with SWMR
            if (sym_trk_chk_entry.valid && l2_state_is_stable(sym_trk_chk_entry.state)) begin
                assert (trk_standalone_ok == ref_swmr_ok(sym_trk_chk_entry));
            end

            // Standalone proto_checker catches illegal SWMR, illegal transitions, and tag mismatches
            if (prev_raw_swmr_bad_q || prev_raw_trans_bad_q || prev_raw_tag_bad_q) begin
                assert (raw_proto_alert);
                assert (raw_proto_code != 8'h00);
            end

            // --- 2. Snoop-vs-Writeback Race Preserves Dirty Data & Acks Cleanly ---
            if (prev_wb_race_hit_q) begin
                assert (synth_ack_valid);
                assert (synth_ack_txn_id == prev_wb_race_txn_q);
                assert (synth_ack_has_data);
                assert (synth_ack_dirty);
                assert (synth_ack_data == prev_wb_race_data_q);
                assert (race_absorb_wb_data);
                assert (race_wb_data_buf == prev_wb_race_data_q);
                assert (race_rsp_out.valid);
                assert (race_rsp_out.rsp_op == COH_RSP_WB_ACK);
            end
            if (prev_wb_race_retry_q) begin
                assert (race_rsp_out.valid && race_rsp_out.rsp_op == COH_RSP_NACK);
                assert (!synth_ack_valid && !race_absorb_wb_data);
            end
            if (ack_done_ready) begin
                assert (!snp_cmd_valid && !ack_arm_valid);
            end
            cover (prev_wb_race_retry_q && race_rsp_out.valid && race_rsp_out.rsp_op == COH_RSP_NACK);

            // --- 3. Concurrent Upgrade Race Grants at Most 1 Writer (NACKs Loser) ---
            if (prev_upg_race_hit_q) begin
                assert (race_upgrade_loser_nack);
                assert (race_rsp_out.valid);
                assert (race_rsp_out.rsp_op == COH_RSP_NACK);
                assert (race_rsp_out.dst_node == prev_upg_race_node_q);
                assert (race_rsp_out.grant_state == MOESI_I);
            end

            if (stale_accepted_q) begin
                assert (!dir_upd_valid && !snp_cmd_valid && !slc_cmd_valid);
            end
            if (stale_response_due_q) begin
                assert (coh_rsp_out.valid && coh_rsp_out.txn_id == stale_response_txn_q);
                assert (coh_rsp_out.grant_state == MOESI_I);
                assert (coh_rsp_out.poison || (coh_rsp_out.rsp_op == COH_RSP_NACK));
            end
            cover (stale_response_due_q && coh_rsp_out.valid && (coh_rsp_out.rsp_op == COH_RSP_NACK));

            // --- 4. Reachability Covers (>= 10 required) ---
            cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_I));
            cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_S) && (ref_popcnt16(dir_upd_entry.sharer_vec) >= 5'd2));
            cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_E) && (ref_popcnt16(dir_upd_entry.sharer_vec) == 5'd1));
            cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_O) && (ref_popcnt16(dir_upd_entry.sharer_vec) >= 5'd2));
            cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_M) && (ref_popcnt16(dir_upd_entry.sharer_vec) == 5'd1));
            cover (dir_upd_valid && (fsm_prev_dir_st_q == DIR_ST_MO_A) && (dir_upd_entry.state == DIR_ST_O));
            cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_SM_A));
            cover (snp_cmd_valid && (snp_cmd_op == COH_SNP_MAKE_INV));
            cover (coh_rsp_out.valid && (coh_rsp_out.rsp_op == COH_RSP_ACK));
            cover (prev_wb_race_hit_q && synth_ack_valid && (race_wb_data_buf != '0));
            cover (prev_upg_race_hit_q && race_upgrade_loser_nack && (race_rsp_out.rsp_op == COH_RSP_NACK));
            cover (raw_proto_alert && (raw_proto_code == 8'h01));
            cover (dir_upd_valid && (dir_upd_entry.state == DIR_ST_POISON) && (last_committed_st_q != DIR_ST_POISON));
        end
    end
`endif

endmodule
