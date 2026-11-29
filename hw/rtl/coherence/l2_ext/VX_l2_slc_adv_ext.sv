// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_slc_adv_ext #(
    parameter int NUM_WAYS       = VX_l2_moesi_pkg::L2_ARCH_WAYS,
    parameter int NUM_SETS       = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_BANKS      = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int NUM_MIG_PARTS  = 8,
    parameter int NUM_BAR_SLOTS  = 16,
    parameter int NUM_NODES      = VX_l2_moesi_pkg::L2_MAX_NODES,
    parameter int PA_W           = VX_l2_moesi_pkg::L2_PA_W,
    parameter int SECTOR_BITS    = VX_l2_moesi_pkg::L2_SECTOR_BITS,
    parameter int NODE_ID_W      = VX_l2_moesi_pkg::L2_NODE_ID_W,
    parameter int TXN_ID_W       = VX_l2_moesi_pkg::L2_TXN_ID_W,
    parameter int SET_W          = (NUM_SETS > 1) ? $clog2(NUM_SETS) : 1,
    parameter int PART_W         = (NUM_MIG_PARTS > 1) ? $clog2(NUM_MIG_PARTS) : 1,
    parameter int SLOT_W         = (NUM_BAR_SLOTS > 1) ? $clog2(NUM_BAR_SLOTS) : 1,
    parameter int BANK_W         = (NUM_BANKS > 1) ? $clog2(NUM_BANKS) : 1
) (
    input  logic                                            clk,
    input  logic                                            reset,

    // Global feature enables
    input  logic                                            prefetch_en,
    input  logic                                            codec_en,
    input  logic                                            mig_en,
    input  logic                                            barrier_en,
    input  logic                                            victim_en,
    input  logic                                            ecc_log_en,

    // Prefetcher control & demand miss observation
    input  logic                                            pf_2d_mode,
    input  logic [2:0]                                      pf_max_degree,
    input  logic [4:0]                                      pf_mshr_thresh,
    input  logic [7:0]                                      pf_tile_cols,
    input  logic [7:0]                                      pf_tile_rows,
    input  logic signed [23:0]                              pf_row_pitch,
    input  logic                                            obs_valid,
    input  logic                                            obs_miss,
    input  logic                                            obs_hit,
    input  logic                                            obs_is_write,
    input  logic [PA_W-1:0]                                 obs_addr,
    input  logic [NODE_ID_W-1:0]                            obs_src_node,
    input  logic [PART_W-1:0]                               obs_mig_part_id,
    input  logic [4:0]                                      mshr_occ_count,
    input  logic                                            mshr_full,
    output logic                                            prefetch_valid,
    input  logic                                            prefetch_ready,
    output logic [PA_W-1:0]                                 prefetch_addr,
    output logic [NODE_ID_W-1:0]                            prefetch_src_node,
    output logic [2:0]                                      prefetch_mig_part_id,

    // Line codec ingress/egress
    input  logic                                            codec_enc_valid_in,
    input  logic [SECTOR_BITS-1:0]                          codec_enc_sector_in,
    input  logic [7:0]                                      codec_enc_tag_in,
    output logic                                            codec_enc_valid_out,
    output logic [1:0]                                      codec_mode_out,
    output logic [SECTOR_BITS-1:0]                          codec_comp_data_out,
    output logic [6:0]                                      codec_comp_bytes_out,
    output logic                                            codec_roundtrip_ok,
    input  logic                                            codec_dec_valid_in,
    input  logic [1:0]                                      codec_dec_mode_in,
    input  logic [SECTOR_BITS-1:0]                          codec_dec_data_in,
    input  logic [6:0]                                      codec_dec_bytes_in,
    input  logic [7:0]                                      codec_dec_crc8_in,
    input  logic                                            codec_dec_chk_en,
    output logic                                            codec_dec_valid_out,
    output logic [SECTOR_BITS-1:0]                          codec_dec_sector_out,
    output logic                                            codec_dec_err_out,

    // MIG way-partitioning & QoS control
    input  logic                                            mig_cfg_wr_en,
    input  logic [PART_W-1:0]                               mig_cfg_part_id,
    input  logic [NUM_WAYS-1:0]                             mig_cfg_way_mask,
    input  logic [15:0]                                     mig_cfg_hard_cap,
    input  logic [15:0]                                     mig_cfg_soft_cap,
    input  logic                                            mig_cfg_steal_en,
    input  logic [1:0]                                      mig_cfg_qos_prio,
    input  logic [PART_W-1:0]                               mig_query_part_id,
    input  logic [SET_W-1:0]                                mig_query_set_idx,
    input  logic                                            mig_evt_alloc,
    input  logic                                            mig_evt_evict,
    input  logic [PART_W-1:0]                               mig_evt_evict_part_id,
    output logic [NUM_WAYS-1:0]                             mig_way_mask_out,
    output logic                                            mig_steal_active_out,
    output logic                                            mig_at_hard_cap_out,
    output logic                                            mig_throttle_hint_out,

    // Hardware barrier & Kahan collective reduction interface
    input  logic                                            bar_cfg_valid,
    input  logic [SLOT_W-1:0]                               bar_cfg_slot_id,
    input  logic [NUM_NODES-1:0]                            bar_cfg_member_mask,
    input  logic                                            bar_cfg_is_collective,
    input  VX_l2_moesi_pkg::l2_dtype_e                      bar_cfg_dtype,
    input  logic [1:0]                                      bar_cfg_red_op,
    input  logic                                            bar_cfg_clear,
    input  logic [15:0]                                     bar_timeout_cycles,
    input  logic                                            bar_arrive_valid,
    output logic                                            bar_arrive_ready,
    input  logic [SLOT_W-1:0]                               bar_arrive_slot_id,
    input  logic [NODE_ID_W-1:0]                            bar_arrive_node_id,
    input  logic                                            bar_arrive_phase,
    input  logic [31:0]                                     bar_arrive_payload,
    output logic                                            bar_release_valid,
    input  logic                                            bar_release_ready,
    output logic [SLOT_W-1:0]                               bar_release_slot_id,
    output logic [NUM_NODES-1:0]                            barrier_release_mask,
    output logic                                            bar_release_phase_out,
    output logic                                            kahan_valid,
    output logic [31:0]                                     kahan_sum_out,
    output logic [31:0]                                     kahan_comp_out,
    output logic                                            kahan_nan_flag,

    // Victim rescue cache interface
    input  logic                                            victim_lookup_valid,
    input  logic [PA_W-1:0]                                 victim_lookup_addr,
    input  logic                                            victim_consume_on_hit,
    output logic                                            victim_hit_out,
    output logic                                            victim_dirty_out,
    output logic [SECTOR_BITS-1:0]                          victim_rdata_out,
    output logic                                            victim_ecc_err_out,
    input  logic                                            victim_insert_valid,
    output logic                                            victim_insert_ready,
    input  logic [PA_W-1:0]                                 victim_insert_addr,
    input  logic [SECTOR_BITS-1:0]                          victim_insert_data,
    input  logic                                            victim_insert_dirty,
    input  logic [2:0]                                      victim_insert_mig_part_id,
    input  logic [TXN_ID_W-1:0]                             victim_insert_txn_id,
    input  logic                                            victim_inv_valid,
    input  logic [PA_W-1:0]                                 victim_inv_addr,
    output VX_p2_coh_bridge_pkg::p2_backing_mem_req_t       victim_wb_mem_req,
    input  logic                                            victim_wb_mem_req_ready,

    // ECC history & CE storm monitor
    input  logic [15:0]                                     ecc_decay_interval,
    input  logic [15:0]                                     ecc_storm_thresh,
    input  logic                                            ecc_clear_sticky,
    input  logic                                            ecc_evt_valid,
    input  logic                                            ecc_evt_ce,
    input  logic                                            ecc_evt_ue,
    input  logic [PA_W-1:0]                                 ecc_evt_addr,
    input  logic [7:0]                                      ecc_evt_syndrome,
    input  logic [BANK_W-1:0]                               ecc_evt_bank_id,
    input  logic [3:0]                                      ecc_evt_way_id,
    input  logic [2:0]                                      ecc_rd_log_idx,
    output logic                                            ecc_rd_entry_valid,
    output logic [PA_W-1:0]                                 ecc_rd_entry_addr,
    output logic                                            ecc_warn_alert,
    output logic                                            ecc_storm_alert,
    output logic                                            ecc_retire_page_valid,
    output logic [PA_W-1:0]                                 ecc_retire_page_addr,
    output logic                                            ecc_sticky_ue_valid,
    output logic [PA_W-1:0]                                 ecc_sticky_ue_addr,

    // Unified extension performance telemetry bus
    output logic [31:0]                                     l2_ext_perf_out
);
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    // -------------------------------------------------------------------------
    // 1. Multi-Stream 1D/2D Stride Prefetcher
    // -------------------------------------------------------------------------
    logic [2:0]  pf_degree_w;
    logic        pf_is_2d_w;
    logic [31:0] pf_issued_w;
    logic [31:0] pf_filtered_w;
    logic [31:0] pf_throttled_w;
    logic [31:0] pf_useful_w;
    logic [31:0] pf_acc_q8_w;
    logic [4:0]  pf_active_streams_w;

    VX_l2_stride_prefetcher #(
        .NUM_STREAMS    (16),
        .DUP_FIFO_DEPTH (16),
        .MAX_DEGREE     (4),
        .PA_W           (PA_W),
        .NODE_ID_W      (NODE_ID_W),
        .MSHR_CNT_W     (5)
    ) u_stride_prefetcher (
        .clk                  (clk),
        .reset                (reset),
        .enable               (prefetch_en),
        .cfg_2d_mode          (pf_2d_mode),
        .cfg_max_degree       (pf_max_degree),
        .cfg_mshr_thresh      (pf_mshr_thresh),
        .cfg_tile_cols        (pf_tile_cols),
        .cfg_tile_rows        (pf_tile_rows),
        .cfg_row_pitch        (pf_row_pitch),
        .obs_valid            (obs_valid),
        .obs_miss             (obs_miss),
        .obs_hit              (obs_hit),
        .obs_is_write         (obs_is_write),
        .obs_addr             (obs_addr),
        .obs_src_node         (obs_src_node),
        .obs_mig_part_id      (obs_mig_part_id),
        .mshr_occ_count       (mshr_occ_count),
        .mshr_full            (mshr_full),
        .inv_valid            (victim_inv_valid),
        .inv_addr             (victim_inv_addr),
        .prefetch_valid       (prefetch_valid),
        .prefetch_ready       (prefetch_ready),
        .prefetch_addr        (prefetch_addr),
        .prefetch_src_node    (prefetch_src_node),
        .prefetch_mig_part_id (prefetch_mig_part_id),
        .prefetch_degree_out  (pf_degree_w),
        .prefetch_is_2d_out   (pf_is_2d_w),
        .pf_issued_cnt        (pf_issued_w),
        .pf_filtered_cnt      (pf_filtered_w),
        .pf_throttled_cnt     (pf_throttled_w),
        .pf_useful_cnt        (pf_useful_w),
        .pf_accuracy_q8_cnt   (pf_acc_q8_w),
        .active_streams_out   (pf_active_streams_w)
    );

    // -------------------------------------------------------------------------
    // 2. Lossless Cache-Line Compression / Decompression Codec
    // -------------------------------------------------------------------------
    logic [7:0]  codec_tag_out_w;
    logic [7:0]  codec_crc8_out_w;
    logic        codec_compressed_w;
    logic        codec_dec_crc_err_w;
    logic        codec_dec_fmt_err_w;
    logic [31:0] codec_dec_err_cnt_w;
    logic [31:0] codec_rt_fail_w;
    logic [31:0] codec_cnt_zero_w;
    logic [31:0] codec_cnt_rep_w;
    logic [31:0] codec_cnt_bdi_w;
    logic [31:0] codec_cnt_raw_w;
    logic [47:0] codec_uncomp_bytes_w;
    logic [47:0] codec_comp_bytes_w;
    logic [47:0] codec_bw_saved_w;
    logic [15:0] codec_ratio_q8_8_w;
    logic [15:0] codec_recent_ratio_w;

    VX_l2_line_codec #(
        .SECTOR_BITS     (SECTOR_BITS),
        .COMP_DATA_W     (SECTOR_BITS),
        .PIPELINE_STAGES (1'b1)
    ) u_line_codec (
        .clk                    (clk),
        .reset                  (reset),
        .enable                 (codec_en),
        .allow_zero_mode        (1'b1),
        .allow_repeat64_mode    (1'b1),
        .allow_bdi_mode         (1'b1),
        .roundtrip_chk_en       (1'b1),
        .enc_valid_in           (codec_enc_valid_in),
        .enc_sector_in          (codec_enc_sector_in),
        .enc_tag_id_in          (codec_enc_tag_in),
        .enc_valid_out          (codec_enc_valid_out),
        .enc_mode_out           (codec_mode_out),
        .enc_comp_data_out      (codec_comp_data_out),
        .enc_comp_bytes_out     (codec_comp_bytes_out),
        .enc_tag_id_out         (codec_tag_out_w),
        .enc_chk_crc8_out       (codec_crc8_out_w),
        .enc_compressed_out     (codec_compressed_w),
        .dec_valid_in           (codec_dec_valid_in),
        .dec_mode_in            (codec_dec_mode_in),
        .dec_comp_data_in       (codec_dec_data_in),
        .dec_comp_bytes_in      (codec_dec_bytes_in),
        .dec_chk_crc8_in        (codec_dec_crc8_in),
        .dec_chk_en_in          (codec_dec_chk_en),
        .dec_valid_out          (codec_dec_valid_out),
        .dec_sector_out         (codec_dec_sector_out),
        .dec_err_out            (codec_dec_err_out),
        .dec_crc_err_out        (codec_dec_crc_err_w),
        .dec_fmt_err_out        (codec_dec_fmt_err_w),
        .codec_roundtrip_ok     (codec_roundtrip_ok),
        .roundtrip_fail_cnt     (codec_rt_fail_w),
        .dec_err_cnt            (codec_dec_err_cnt_w),
        .cnt_zero_lines         (codec_cnt_zero_w),
        .cnt_repeat64_lines     (codec_cnt_rep_w),
        .cnt_bdi_lines          (codec_cnt_bdi_w),
        .cnt_raw_lines          (codec_cnt_raw_w),
        .uncomp_bytes_total     (codec_uncomp_bytes_w),
        .comp_bytes_total       (codec_comp_bytes_w),
        .bw_saved_bytes_total   (codec_bw_saved_w),
        .comp_ratio_q8_8        (codec_ratio_q8_8_w),
        .recent_comp_ratio_q8_8 (codec_recent_ratio_w)
    );

    // -------------------------------------------------------------------------
    // 3. MIG 8-Partition Way-Allocation & QoS Quota Controller
    // -------------------------------------------------------------------------
    logic [NUM_WAYS-1:0]                 mig_steal_mask_w;
    logic                                mig_over_soft_w;
    logic [1:0]                          mig_qos_tier_w;
    logic [NUM_MIG_PARTS-1:0][15:0]      mig_part_occ_w;
    logic [NUM_MIG_PARTS-1:0][15:0]      mig_part_peak_w;
    logic [NUM_MIG_PARTS-1:0][31:0]      mig_part_hits_w;
    logic [NUM_MIG_PARTS-1:0][31:0]      mig_part_misses_w;
    logic [NUM_MIG_PARTS-1:0][31:0]      mig_part_steals_w;
    logic [NUM_MIG_PARTS-1:0][31:0]      mig_part_evicts_w;
    logic [NUM_MIG_PARTS-1:0][15:0]      mig_part_hit_rate_w;
    logic [NUM_MIG_PARTS-1:0]            mig_part_idle_w;
    logic                                mig_rebalance_needed_w;
    logic [PART_W-1:0]                   mig_rebalance_needy_w;
    logic [PART_W-1:0]                   mig_rebalance_donor_w;
    logic [31:0]                         mig_total_steals_w;
    logic [31:0]                         mig_total_cap_blocks_w;

    VX_l2_mig_way_ctrl #(
        .NUM_PARTS (NUM_MIG_PARTS),
        .NUM_WAYS  (NUM_WAYS),
        .NUM_SETS  (NUM_SETS),
        .SET_W     (SET_W),
        .PART_W    (PART_W)
    ) u_mig_way_ctrl (
        .clk                      (clk),
        .reset                    (reset),
        .enable                   (mig_en),
        .cfg_wr_en                (mig_cfg_wr_en),
        .cfg_wr_part_id           (mig_cfg_part_id),
        .cfg_wr_way_mask          (mig_cfg_way_mask),
        .cfg_wr_hard_cap          (mig_cfg_hard_cap),
        .cfg_wr_soft_cap          (mig_cfg_soft_cap),
        .cfg_wr_steal_en          (mig_cfg_steal_en),
        .cfg_wr_qos_prio          (mig_cfg_qos_prio),
        .cfg_idle_thresh          (16'd64),
        .query_part_id            (mig_query_part_id),
        .query_set_idx            (mig_query_set_idx),
        .mig_way_mask_out         (mig_way_mask_out),
        .mig_steal_mask_out       (mig_steal_mask_w),
        .mig_over_soft_cap_out    (mig_over_soft_w),
        .mig_at_hard_cap_out      (mig_at_hard_cap_out),
        .mig_steal_active_out     (mig_steal_active_out),
        .mig_qos_tier_out         (mig_qos_tier_w),
        .mig_throttle_hint_out    (mig_throttle_hint_out),
        .evt_valid                (obs_valid),
        .evt_part_id              (obs_mig_part_id),
        .evt_hit                  (obs_hit),
        .evt_miss                 (obs_miss),
        .evt_alloc                (mig_evt_alloc),
        .evt_evict                (mig_evt_evict),
        .evt_evict_part_id        (mig_evt_evict_part_id),
        .part_occ_lines_out       (mig_part_occ_w),
        .part_peak_lines_out      (mig_part_peak_w),
        .part_hits_out            (mig_part_hits_w),
        .part_misses_out          (mig_part_misses_w),
        .part_steals_out          (mig_part_steals_w),
        .part_evicts_out          (mig_part_evicts_w),
        .part_hit_rate_q8_8_out   (mig_part_hit_rate_w),
        .part_idle_vec_out        (mig_part_idle_w),
        .rebalance_needed_out     (mig_rebalance_needed_w),
        .rebalance_needy_part_out (mig_rebalance_needy_w),
        .rebalance_donor_part_out (mig_rebalance_donor_w),
        .total_steal_grants_out   (mig_total_steals_w),
        .total_cap_blocks_out     (mig_total_cap_blocks_w)
    );

    // -------------------------------------------------------------------------
    // 4 & 5. Multi-Cluster Barrier Sequencer + Compensated Kahan FP ALU
    // -------------------------------------------------------------------------
    logic                alu_req_valid_w;
    logic                alu_req_ready_w;
    logic [SLOT_W-1:0]   alu_req_slot_w;
    l2_dtype_e           alu_req_dtype_w;
    logic [1:0]          alu_req_op_w;
    logic                alu_req_first_w;
    logic [31:0]         alu_req_acc_in_w;
    logic [31:0]         alu_req_operand_w;

    logic                alu_rsp_valid_w;
    logic [SLOT_W-1:0]   alu_rsp_slot_w;
    logic [31:0]         alu_rsp_result_w;
    logic [31:0]         alu_rsp_comp_w;
    logic                       alu_rsp_nan_w;
    logic                       alu_rsp_inf_w;
    logic                       alu_rsp_subnorm_w;

    logic [31:0]                        bar_rel_val_w;
    logic                               bar_rel_nan_w;
    logic [NUM_BAR_SLOTS-1:0]           bar_active_vec_w;
    logic [NUM_BAR_SLOTS-1:0]           bar_phase_vec_w;
    logic [NUM_BAR_SLOTS-1:0]           bar_timeout_vec_w;
    logic [NUM_BAR_SLOTS-1:0][NUM_NODES-1:0] bar_missing_vec_w;
    logic [31:0]                        bar_done_cnt_w;
    logic [31:0]                        coll_done_cnt_w;
    logic [31:0]                        aba_def_cnt_w;
    logic [31:0]                        dup_ign_cnt_w;
    logic [31:0]                        bar_timeout_cnt_w;

    logic [31:0]                        kahan_ops_cnt_w;
    logic [31:0]                        kahan_nan_cnt_w;
    logic [31:0]                        kahan_inf_cnt_w;
    logic [31:0]                        kahan_subnorm_cnt_w;
    logic [NUM_BAR_SLOTS-1:0]           kahan_comp_nz_w;

    VX_l2_barrier_coll_seq #(
        .NUM_SLOTS (NUM_BAR_SLOTS),
        .NUM_NODES (NUM_NODES),
        .SLOT_W    (SLOT_W),
        .NODE_ID_W (NODE_ID_W)
    ) u_barrier_coll_seq (
        .clk                     (clk),
        .reset                   (reset),
        .enable                  (barrier_en),
        .slot_cfg_valid          (bar_cfg_valid),
        .slot_cfg_id             (bar_cfg_slot_id),
        .slot_cfg_member_mask    (bar_cfg_member_mask),
        .slot_cfg_is_collective  (bar_cfg_is_collective),
        .slot_cfg_dtype          (bar_cfg_dtype),
        .slot_cfg_red_op         (bar_cfg_red_op),
        .slot_cfg_clear          (bar_cfg_clear),
        .arrive_valid            (bar_arrive_valid),
        .arrive_ready            (bar_arrive_ready),
        .arrive_slot_id          (bar_arrive_slot_id),
        .arrive_node_id          (bar_arrive_node_id),
        .arrive_phase_parity     (bar_arrive_phase),
        .arrive_payload          (bar_arrive_payload),
        .alu_req_valid           (alu_req_valid_w),
        .alu_req_ready           (alu_req_ready_w),
        .alu_req_slot_id         (alu_req_slot_w),
        .alu_req_dtype           (alu_req_dtype_w),
        .alu_req_op              (alu_req_op_w),
        .alu_req_first_term      (alu_req_first_w),
        .alu_req_acc_in          (alu_req_acc_in_w),
        .alu_req_operand         (alu_req_operand_w),
        .alu_rsp_valid           (alu_rsp_valid_w),
        .alu_rsp_slot_id         (alu_rsp_slot_w),
        .alu_rsp_result          (alu_rsp_result_w),
        .alu_rsp_nan_flag        (alu_rsp_nan_w),
        .release_valid           (bar_release_valid),
        .release_ready           (bar_release_ready),
        .release_slot_id         (bar_release_slot_id),
        .release_mask_out        (barrier_release_mask),
        .release_phase_out       (bar_release_phase_out),
        .release_red_val_out     (bar_rel_val_w),
        .release_nan_out         (bar_rel_nan_w),
        .cfg_timeout_cycles      (bar_timeout_cycles),
        .slot_active_vec         (bar_active_vec_w),
        .slot_phase_vec          (bar_phase_vec_w),
        .slot_timeout_vec        (bar_timeout_vec_w),
        .slot_missing_mask_vec   (bar_missing_vec_w),
        .barrier_completed_cnt   (bar_done_cnt_w),
        .coll_completed_cnt      (coll_done_cnt_w),
        .aba_race_deferred_cnt   (aba_def_cnt_w),
        .dup_arrival_ignored_cnt (dup_ign_cnt_w),
        .timeout_alert_cnt       (bar_timeout_cnt_w)
    );

    VX_l2_fp_kahan_reduce #(
        .NUM_SLOTS (NUM_BAR_SLOTS),
        .SLOT_W    (SLOT_W)
    ) u_fp_kahan_reduce (
        .clk                   (clk),
        .reset                 (reset),
        .enable                (barrier_en),
        .req_valid             (alu_req_valid_w),
        .req_ready             (alu_req_ready_w),
        .req_slot_id           (alu_req_slot_w),
        .req_dtype             (alu_req_dtype_w),
        .req_op                (alu_req_op_w),
        .req_first_term        (alu_req_first_w),
        .req_acc_in            (alu_req_acc_in_w),
        .req_operand           (alu_req_operand_w),
        .rsp_valid             (alu_rsp_valid_w),
        .rsp_slot_id           (alu_rsp_slot_w),
        .rsp_result            (alu_rsp_result_w),
        .rsp_comp_out          (alu_rsp_comp_w),
        .rsp_nan_flag          (alu_rsp_nan_w),
        .rsp_inf_flag          (alu_rsp_inf_w),
        .rsp_subnorm_flag      (alu_rsp_subnorm_w),
        .kahan_ops_cnt         (kahan_ops_cnt_w),
        .nan_events_cnt        (kahan_nan_cnt_w),
        .inf_events_cnt        (kahan_inf_cnt_w),
        .subnorm_events_cnt    (kahan_subnorm_cnt_w),
        .slot_comp_nonzero_vec (kahan_comp_nz_w)
    );

    assign kahan_valid    = alu_rsp_valid_w || bar_release_valid;
    assign kahan_sum_out  = bar_release_valid ? bar_rel_val_w : alu_rsp_result_w;
    assign kahan_comp_out = alu_rsp_comp_w;
    assign kahan_nan_flag = bar_release_valid ? bar_rel_nan_w : alu_rsp_nan_w;

    // -------------------------------------------------------------------------
    // 6. 8-Entry Fully-Associative Victim Rescue Cache
    // -------------------------------------------------------------------------
    logic [2:0]              vc_mig_part_w;
    logic [2:0]              vc_hit_idx_w;
    logic                    vc_inv_hit_w;
    logic                    vc_inv_hit_dirty_w;
    logic [SECTOR_BITS-1:0]  vc_inv_hit_data_w;
    logic [7:0]              vc_valid_vec_w;
    logic [7:0]              vc_dirty_vec_w;
    logic [3:0]              vc_occ_w;
    logic [31:0]             vc_rescue_hits_w;
    logic [31:0]             vc_dirty_rescues_w;
    logic [31:0]             vc_bypass_hits_w;
    logic [31:0]             vc_lookups_w;
    logic [31:0]             vc_inserts_w;
    logic [31:0]             vc_inv_hits_w;
    logic [31:0]             vc_wb_drains_w;

    VX_l2_victim_cache #(
        .NUM_ENTRIES (8),
        .PA_W        (PA_W),
        .SECTOR_BITS (SECTOR_BITS),
        .TXN_ID_W    (TXN_ID_W)
    ) u_victim_cache (
        .clk                   (clk),
        .reset                 (reset),
        .enable                (victim_en),
        .lookup_valid          (victim_lookup_valid),
        .lookup_addr           (victim_lookup_addr),
        .lookup_consume_on_hit (victim_consume_on_hit),
        .victim_hit_out        (victim_hit_out),
        .victim_dirty_out      (victim_dirty_out),
        .victim_mig_part_out   (vc_mig_part_w),
        .victim_rdata_out      (victim_rdata_out),
        .victim_hit_idx_out    (vc_hit_idx_w),
        .victim_ecc_err_out    (victim_ecc_err_out),
        .insert_valid          (victim_insert_valid),
        .insert_ready          (victim_insert_ready),
        .insert_addr           (victim_insert_addr),
        .insert_data           (victim_insert_data),
        .insert_dirty          (victim_insert_dirty),
        .insert_mig_part_id    (victim_insert_mig_part_id),
        .insert_txn_id         (victim_insert_txn_id),
        .inv_valid             (victim_inv_valid),
        .inv_addr              (victim_inv_addr),
        .inv_hit_out           (vc_inv_hit_w),
        .inv_hit_dirty_out     (vc_inv_hit_dirty_w),
        .inv_hit_data_out      (vc_inv_hit_data_w),
        .mem_wb_req            (victim_wb_mem_req),
        .mem_wb_req_ready      (victim_wb_mem_req_ready),
        .entry_valid_vec       (vc_valid_vec_w),
        .entry_dirty_vec       (vc_dirty_vec_w),
        .occupancy_out         (vc_occ_w),
        .rescue_hit_cnt        (vc_rescue_hits_w),
        .dirty_rescue_cnt      (vc_dirty_rescues_w),
        .bypass_hit_cnt        (vc_bypass_hits_w),
        .lookup_cnt            (vc_lookups_w),
        .insert_cnt            (vc_inserts_w),
        .inv_hit_cnt           (vc_inv_hits_w),
        .wb_drain_cnt          (vc_wb_drains_w)
    );

    // -------------------------------------------------------------------------
    // 7. Hardware ECC Error History Ring Log & CE-Storm Monitor
    // -------------------------------------------------------------------------
    logic                      ecc_rd_is_ue_w;
    logic [7:0]                ecc_rd_syn_w;
    logic [BANK_W-1:0]         ecc_rd_bank_w;
    logic [3:0]                ecc_rd_way_w;
    logic [31:0]               ecc_rd_ts_w;
    logic [15:0]               ecc_rd_repeat_w;
    logic [NUM_BANKS-1:0]      ecc_bank_storm_w;
    logic [NUM_BANKS-1:0][15:0] ecc_bank_buckets_w;
    logic [NUM_BANKS-1:0][15:0] ecc_bank_peaks_w;
    logic [7:0]                ecc_retire_cnt_w;
    logic                      ecc_scrub_rec_valid_w;
    logic [BANK_W-1:0]         ecc_scrub_rec_bank_w;
    logic [7:0]                ecc_syn_hot_bits_w;
    logic [7:0]                ecc_ue_syn_w;
    logic [BANK_W-1:0]         ecc_ue_bank_w;
    logic [3:0]                ecc_ue_way_w;
    logic [3:0]                ecc_log_occ_w;
    logic [31:0]               ecc_ce_total_w;
    logic [31:0]               ecc_ue_total_w;
    logic [31:0]               ecc_dedup_cnt_w;

    VX_l2_ecc_hist_log #(
        .LOG_ENTRIES (8),
        .NUM_BANKS   (NUM_BANKS),
        .PA_W        (PA_W),
        .BANK_W      (BANK_W)
    ) u_ecc_hist_log (
        .clk                   (clk),
        .reset                 (reset),
        .enable                (ecc_log_en),
        .cfg_decay_interval    (ecc_decay_interval),
        .cfg_storm_thresh      (ecc_storm_thresh),
        .cfg_clear_sticky      (ecc_clear_sticky),
        .evt_valid             (ecc_evt_valid),
        .evt_ce                (ecc_evt_ce),
        .evt_ue                (ecc_evt_ue),
        .evt_addr              (ecc_evt_addr),
        .evt_syndrome          (ecc_evt_syndrome),
        .evt_bank_id           (ecc_evt_bank_id),
        .evt_way_id            (ecc_evt_way_id),
        .rd_log_idx            (ecc_rd_log_idx),
        .rd_entry_valid        (ecc_rd_entry_valid),
        .rd_entry_is_ue        (ecc_rd_is_ue_w),
        .rd_entry_addr         (ecc_rd_entry_addr),
        .rd_entry_syndrome     (ecc_rd_syn_w),
        .rd_entry_bank         (ecc_rd_bank_w),
        .rd_entry_way          (ecc_rd_way_w),
        .rd_entry_timestamp    (ecc_rd_ts_w),
        .rd_entry_repeat_cnt   (ecc_rd_repeat_w),
        .ecc_warn_alert        (ecc_warn_alert),
        .ecc_storm_alert       (ecc_storm_alert),
        .bank_storm_vec        (ecc_bank_storm_w),
        .bank_bucket_levels    (ecc_bank_buckets_w),
        .bank_peak_levels      (ecc_bank_peaks_w),
        .retire_page_valid     (ecc_retire_page_valid),
        .retire_page_addr      (ecc_retire_page_addr),
        .retire_page_count     (ecc_retire_cnt_w),
        .scrub_recommend_valid (ecc_scrub_rec_valid_w),
        .scrub_recommend_bank  (ecc_scrub_rec_bank_w),
        .syndrome_hot_bits     (ecc_syn_hot_bits_w),
        .sticky_ue_valid       (ecc_sticky_ue_valid),
        .sticky_ue_addr        (ecc_sticky_ue_addr),
        .sticky_ue_syndrome    (ecc_ue_syn_w),
        .sticky_ue_bank        (ecc_ue_bank_w),
        .sticky_ue_way         (ecc_ue_way_w),
        .log_occ_out           (ecc_log_occ_w),
        .total_ce_logged       (ecc_ce_total_w),
        .total_ue_logged       (ecc_ue_total_w),
        .dedup_merged_cnt      (ecc_dedup_cnt_w)
    );

    // -------------------------------------------------------------------------
    // Unified Extension Performance & Health Telemetry Fold
    // -------------------------------------------------------------------------
    assign l2_ext_perf_out = pf_issued_w + pf_useful_w + vc_rescue_hits_w +
                             vc_bypass_hits_w + bar_done_cnt_w + coll_done_cnt_w +
                             kahan_ops_cnt_w + mig_total_steals_w + codec_cnt_zero_w +
                             codec_cnt_rep_w + codec_cnt_bdi_w + ecc_ce_total_w +
                             ecc_ue_total_w + bar_timeout_cnt_w;

    `UNUSED_VAR (pf_degree_w)
    `UNUSED_VAR (pf_is_2d_w)
    `UNUSED_VAR (pf_filtered_w)
    `UNUSED_VAR (pf_throttled_w)
    `UNUSED_VAR (pf_acc_q8_w)
    `UNUSED_VAR (pf_active_streams_w)
    `UNUSED_VAR (codec_tag_out_w)
    `UNUSED_VAR (codec_crc8_out_w)
    `UNUSED_VAR (codec_compressed_w)
    `UNUSED_VAR (codec_dec_crc_err_w)
    `UNUSED_VAR (codec_dec_fmt_err_w)
    `UNUSED_VAR (codec_dec_err_cnt_w)
    `UNUSED_VAR (codec_rt_fail_w)
    `UNUSED_VAR (codec_cnt_raw_w)
    `UNUSED_VAR (codec_uncomp_bytes_w)
    `UNUSED_VAR (codec_comp_bytes_w)
    `UNUSED_VAR (codec_bw_saved_w)
    `UNUSED_VAR (codec_ratio_q8_8_w)
    `UNUSED_VAR (codec_recent_ratio_w)
    `UNUSED_VAR (mig_steal_mask_w)
    `UNUSED_VAR (mig_over_soft_w)
    `UNUSED_VAR (mig_qos_tier_w)
    `UNUSED_VAR (mig_part_occ_w)
    `UNUSED_VAR (mig_part_peak_w)
    `UNUSED_VAR (mig_part_hits_w)
    `UNUSED_VAR (mig_part_misses_w)
    `UNUSED_VAR (mig_part_steals_w)
    `UNUSED_VAR (mig_part_evicts_w)
    `UNUSED_VAR (mig_part_hit_rate_w)
    `UNUSED_VAR (mig_part_idle_w)
    `UNUSED_VAR (mig_rebalance_needed_w)
    `UNUSED_VAR (mig_rebalance_needy_w)
    `UNUSED_VAR (mig_rebalance_donor_w)
    `UNUSED_VAR (mig_total_cap_blocks_w)
    `UNUSED_VAR (bar_active_vec_w)
    `UNUSED_VAR (bar_phase_vec_w)
    `UNUSED_VAR (bar_timeout_vec_w)
    `UNUSED_VAR (bar_missing_vec_w)
    `UNUSED_VAR (aba_def_cnt_w)
    `UNUSED_VAR (dup_ign_cnt_w)
    `UNUSED_VAR (alu_rsp_inf_w)
    `UNUSED_VAR (alu_rsp_subnorm_w)
    `UNUSED_VAR (kahan_nan_cnt_w)
    `UNUSED_VAR (kahan_inf_cnt_w)
    `UNUSED_VAR (kahan_subnorm_cnt_w)
    `UNUSED_VAR (kahan_comp_nz_w)
    `UNUSED_VAR (vc_mig_part_w)
    `UNUSED_VAR (vc_hit_idx_w)
    `UNUSED_VAR (vc_inv_hit_w)
    `UNUSED_VAR (vc_inv_hit_dirty_w)
    `UNUSED_VAR (vc_inv_hit_data_w)
    `UNUSED_VAR (vc_valid_vec_w)
    `UNUSED_VAR (vc_dirty_vec_w)
    `UNUSED_VAR (vc_occ_w)
    `UNUSED_VAR (vc_dirty_rescues_w)
    `UNUSED_VAR (vc_lookups_w)
    `UNUSED_VAR (vc_inserts_w)
    `UNUSED_VAR (vc_inv_hits_w)
    `UNUSED_VAR (vc_wb_drains_w)
    `UNUSED_VAR (ecc_rd_is_ue_w)
    `UNUSED_VAR (ecc_rd_syn_w)
    `UNUSED_VAR (ecc_rd_bank_w)
    `UNUSED_VAR (ecc_rd_way_w)
    `UNUSED_VAR (ecc_rd_ts_w)
    `UNUSED_VAR (ecc_rd_repeat_w)
    `UNUSED_VAR (ecc_bank_storm_w)
    `UNUSED_VAR (ecc_bank_buckets_w)
    `UNUSED_VAR (ecc_bank_peaks_w)
    `UNUSED_VAR (ecc_retire_cnt_w)
    `UNUSED_VAR (ecc_scrub_rec_valid_w)
    `UNUSED_VAR (ecc_scrub_rec_bank_w)
    `UNUSED_VAR (ecc_syn_hot_bits_w)
    `UNUSED_VAR (ecc_ue_syn_w)
    `UNUSED_VAR (ecc_ue_bank_w)
    `UNUSED_VAR (ecc_ue_way_w)
    `UNUSED_VAR (ecc_log_occ_w)
    `UNUSED_VAR (ecc_dedup_cnt_w)

endmodule
