// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_moesi_cluster_top #(
    parameter int NUM_SLICES = 4,
    parameter int NUM_SETS   = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS   = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int NUM_BANKS  = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int MSHR_DEPTH = VX_l2_moesi_pkg::L2_SIM_MSHR_DEPTH,
    parameter int WB_DEPTH   = VX_l2_moesi_pkg::L2_SIM_WB_DEPTH,
    parameter int SF_SETS    = VX_l2_moesi_pkg::L2_SIM_SF_SETS,
    parameter int SF_WAYS    = VX_l2_moesi_pkg::L2_SIM_SF_WAYS
) (
    input  logic                                                      clk,
    input  logic                                                      reset,
    input  logic                                                      dual_die_en,
    input  logic                                                      local_die_id,
    input  VX_l2_moesi_pkg::l2_repl_policy_e                          repl_policy,
    input  logic                                                      scrub_en,
    // Incoming coherence requests (from local NoC or UCIe D2D proxy)
    input  VX_l2_moesi_pkg::l2_coh_req_t [NUM_SLICES-1:0]             req_in,
    output logic [NUM_SLICES-1:0]                                     req_ready,
    // Incoming snoop responses / inv acks from requesters
    input  VX_l2_moesi_pkg::l2_coh_rsp_t [NUM_SLICES-1:0]             snp_rsp_in,
    output logic [NUM_SLICES-1:0]                                     snp_rsp_ready,
    // Outgoing snoops to NoC / UCIe D2D
    output VX_l2_moesi_pkg::l2_coh_snp_t [NUM_SLICES-1:0]             snp_out,
    input  logic [NUM_SLICES-1:0]                                     snp_out_ready,
    // Outgoing coherence responses to NoC / UCIe D2D
    output VX_l2_moesi_pkg::l2_coh_rsp_t [NUM_SLICES-1:0]             rsp_out,
    input  logic [NUM_SLICES-1:0]                                     rsp_out_ready,
    // Backing memory (HBM3E) fill & writeback port per slice
    output VX_p2_coh_bridge_pkg::p2_backing_mem_req_t [NUM_SLICES-1:0] mem_req_out,
    input  logic [NUM_SLICES-1:0]                                      mem_req_ready,
    input  VX_p2_coh_bridge_pkg::p2_backing_mem_rsp_t [NUM_SLICES-1:0] mem_rsp_in,
    output logic [NUM_SLICES-1:0]                                      mem_rsp_ready,
    // Fault injection & cluster telemetry
    input  logic                                                      ecc_inj_en,
    input  logic [71:0]                                               ecc_inj_mask,
    output VX_l2_moesi_pkg::l2_ecc_status_t                           ecc_status_out,
    output VX_l2_moesi_pkg::l2_perf_cnt_t                             perf_cnt_out
);

    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int SLICE_ID_W = (NUM_SLICES > 1) ? $clog2(NUM_SLICES) : 1;

    `STATIC_ASSERT(NUM_SLICES >= 1 && NUM_SLICES <= P2_MAX_SLICES, ("NUM_SLICES must be in [1, 8]"))

    // Per-slice hash router & cross-slice ingress arbitration
    logic [NUM_SLICES-1:0][NUM_SLICES-1:0] port_to_slice_valid_w;
    logic [NUM_SLICES-1:0][NUM_SLICES-1:0] port_to_slice_ready_w;
    l2_coh_req_t [NUM_SLICES-1:0]          hashed_req_w;
    logic [NUM_SLICES-1:0]                 port_remote_die_valid_w;
    logic [NUM_SLICES-1:0][SLICE_ID_W-1:0] port_routed_slice_w;
    logic [NUM_SLICES-1:0][5:0]            port_routed_hbm_pc_w;

    l2_coh_req_t [NUM_SLICES-1:0]          slice_req_in_w;
    logic [NUM_SLICES-1:0]                 slice_req_ready_w;

    l2_ecc_status_t [NUM_SLICES-1:0]       slice_ecc_status_w;
    l2_perf_cnt_t   [NUM_SLICES-1:0]       slice_perf_cnt_w;
    logic [NUM_SLICES-1:0]                 slice_dir_upd_v_w;
    logic [NUM_SLICES-1:0][L2_PA_W-1:0]    slice_dir_upd_addr_w;
    moesi_dir_state_e [NUM_SLICES-1:0]     slice_dir_prev_st_w;
    l2_dir_entry_t [NUM_SLICES-1:0]        slice_dir_new_ent_w;
    coh_req_op_e [NUM_SLICES-1:0]          slice_dir_cause_op_w;
    logic [NUM_SLICES-1:0][L2_MAX_SHARERS-1:0] slice_cur_sharer_vec_w;
    moesi_dir_state_e [NUM_SLICES-1:0]     slice_cur_dir_st_w;

    // Instantiate per-ingress VX_l2_slice_hash_router to map req_in[p].addr -> home slice
    for (genvar p = 0; p < NUM_SLICES; ++p) begin : g_hash_router
        logic [NUM_SLICES-1:0] router_slice_ready_w;
        logic                  remote_die_ready_w;

        // Remote-die requests delivered to this home cluster fall back to slice p
        assign remote_die_ready_w = port_to_slice_ready_w[p][p];

        for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_map_rdy
            assign router_slice_ready_w[s] = port_to_slice_ready_w[p][s];
        end

        VX_l2_slice_hash_router #(
            .NUM_SLICES (NUM_SLICES)
        ) u_slice_hash_router (
            .clk                  (clk),
            .reset                (reset),
            .dual_die_en          (dual_die_en),
            .local_die_id         (local_die_id),
            .req_in               (req_in[p]),
            .req_ready            (req_ready[p]),
            .slice_req_valid      (port_to_slice_valid_w[p]),
            .slice_req_ready      (router_slice_ready_w),
            .slice_req_out        (hashed_req_w[p]),
            .remote_die_req_valid (port_remote_die_valid_w[p]),
            .remote_die_req_ready (remote_die_ready_w),
            .routed_slice_id      (port_routed_slice_w[p]),
            .routed_hbm_pc        (port_routed_hbm_pc_w[p])
        );

        `UNUSED_VAR (port_routed_slice_w[p])
        `UNUSED_VAR (port_routed_hbm_pc_w[p])
    end

    // Per-slice round-robin arbiter across the NUM_SLICES ingress hash-router ports
    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_slice_arb
        logic [NUM_SLICES-1:0] req_cand_vec_w;
        logic [SLICE_ID_W-1:0] rr_ptr_r;
        logic                  grant_found_w;
        logic [SLICE_ID_W-1:0] grant_port_w;

        for (genvar p = 0; p < NUM_SLICES; ++p) begin : g_cand
            // Accept either direct slice match or local-fallthrough when address hashed to peer
            assign req_cand_vec_w[p] = port_to_slice_valid_w[p][s] ||
                                       ((p == s) && port_remote_die_valid_w[p]);
        end

        always_comb begin
            grant_found_w = 1'b0;
            grant_port_w  = '0;
            for (int off = 0; off < NUM_SLICES; ++off) begin
                logic [SLICE_ID_W-1:0] cand_p;
                cand_p = SLICE_ID_W'((int'(rr_ptr_r) + off) % NUM_SLICES);
                if (req_cand_vec_w[cand_p] && !grant_found_w) begin
                    grant_found_w = 1'b1;
                    grant_port_w  = cand_p;
                end
            end
        end

        always_ff @(posedge clk) begin
            if (reset) begin
                rr_ptr_r <= '0;
            end else if (grant_found_w && slice_req_ready_w[s]) begin
                rr_ptr_r <= SLICE_ID_W'((int'(grant_port_w) + 1) % NUM_SLICES);
            end
        end

        always_comb begin
            slice_req_in_w[s]       = hashed_req_w[grant_port_w];
            slice_req_in_w[s].valid = grant_found_w;
            for (int p = 0; p < NUM_SLICES; ++p) begin
                port_to_slice_ready_w[p][s] = grant_found_w &&
                                              (SLICE_ID_W'(p) == grant_port_w) &&
                                              slice_req_ready_w[s];
            end
        end
    end

    // Instantiate NUM_SLICES coherent L2/SLC slice controllers
    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_coh_slices
        VX_l2_coh_slice_top #(
            .SLICE_ID   (s),
            .NUM_SETS   (NUM_SETS),
            .NUM_WAYS   (NUM_WAYS),
            .NUM_BANKS  (NUM_BANKS),
            .MSHR_DEPTH (MSHR_DEPTH),
            .WB_DEPTH   (WB_DEPTH),
            .SF_SETS    (SF_SETS),
            .SF_WAYS    (SF_WAYS)
        ) u_coh_slice (
            .clk            (clk),
            .reset          (reset),
            .local_die_id   (local_die_id),
            .repl_policy    (repl_policy),
            .scrub_en       (scrub_en),
            .req_in         (slice_req_in_w[s]),
            .req_ready      (slice_req_ready_w[s]),
            .snp_rsp_in     (snp_rsp_in[s]),
            .snp_rsp_ready  (snp_rsp_ready[s]),
            .snp_out        (snp_out[s]),
            .snp_out_ready  (snp_out_ready[s]),
            .rsp_out        (rsp_out[s]),
            .rsp_out_ready  (rsp_out_ready[s]),
            .mem_req_out    (mem_req_out[s]),
            .mem_req_ready  (mem_req_ready[s]),
            .mem_rsp_in     (mem_rsp_in[s]),
            .mem_rsp_ready  (mem_rsp_ready[s]),
            .ecc_inj_en     (ecc_inj_en && (s == 0)),
            .ecc_inj_mask   (ecc_inj_mask),
            .ecc_status_out (slice_ecc_status_w[s]),
            .perf_cnt_out   (slice_perf_cnt_w[s]),
            .dir_obs_upd_valid_out      (slice_dir_upd_v_w[s]),
            .dir_obs_upd_addr_out       (slice_dir_upd_addr_w[s]),
            .dir_obs_prev_state_out     (slice_dir_prev_st_w[s]),
            .dir_obs_new_entry_out      (slice_dir_new_ent_w[s]),
            .dir_obs_cause_op_out       (slice_dir_cause_op_w[s]),
            .dir_obs_cur_sharer_vec_out (slice_cur_sharer_vec_w[s]),
            .dir_obs_cur_dir_state_out  (slice_cur_dir_st_w[s])
        );
    end

    if (NUM_SLICES > 1) begin : g_unused_slice_obs
        `UNUSED_VAR (slice_dir_upd_v_w[NUM_SLICES-1:1])
        `UNUSED_VAR (slice_dir_upd_addr_w[NUM_SLICES-1:1])
        `UNUSED_VAR (slice_dir_prev_st_w[NUM_SLICES-1:1])
        `UNUSED_VAR (slice_dir_new_ent_w[NUM_SLICES-1:1])
        `UNUSED_VAR (slice_dir_cause_op_w[NUM_SLICES-1:1])
        `UNUSED_VAR (slice_cur_sharer_vec_w[NUM_SLICES-1:1])
        `UNUSED_VAR (slice_cur_dir_st_w[NUM_SLICES-1:1])
    end

    // -------------------------------------------------------------------------
    // L2/SLC Advanced Extension (Prefetcher, Line Codec, MIG, Barrier/Kahan,
    // Victim Rescue Cache, ECC Storm History Log)
    // -------------------------------------------------------------------------
    localparam int SLC_SET_W  = (NUM_SETS > 1) ? $clog2(NUM_SETS) : 1;
    localparam int SLC_BANK_W = (NUM_BANKS > 1) ? $clog2(NUM_BANKS) : 1;

    logic                        slc_ext_obs_valid_w;
    logic                        slc_ext_obs_miss_w;
    logic                        slc_ext_obs_hit_w;
    logic                        slc_ext_obs_write_w;
    logic [L2_PA_W-1:0]          slc_ext_obs_addr_w;
    logic [L2_NODE_ID_W-1:0]     slc_ext_obs_src_node_w;
    logic [2:0]                  slc_ext_obs_mig_part_w;
    logic                        slc_ext_codec_enc_valid_w;
    logic [L2_SECTOR_BITS-1:0]   slc_ext_codec_sector_w;
    logic                        slc_ext_victim_ins_valid_w;
    logic [L2_PA_W-1:0]          slc_ext_victim_ins_addr_w;
    logic [L2_SECTOR_BITS-1:0]   slc_ext_victim_ins_data_w;
    logic                        slc_ext_victim_ins_dirty_w;
    logic [2:0]                  slc_ext_victim_ins_part_w;
    logic [L2_TXN_ID_W-1:0]      slc_ext_victim_ins_txn_w;
    logic                        slc_ext_victim_lookup_valid_w;
    logic [L2_PA_W-1:0]          slc_ext_victim_lookup_addr_w;
    logic                        slc_ext_ecc_evt_valid_w;
    logic                        slc_ext_ecc_evt_ce_w;
    logic                        slc_ext_ecc_evt_ue_w;
    logic [L2_PA_W-1:0]          slc_ext_ecc_evt_addr_w;
    logic [7:0]                  slc_ext_ecc_evt_syn_w;
    logic [SLC_BANK_W-1:0]       slc_ext_ecc_evt_bank_w;
    logic [3:0]                  slc_ext_ecc_evt_way_w;

    logic                        slc_ext_pf_valid_w;
    logic [L2_PA_W-1:0]          slc_ext_pf_addr_w;
    logic [L2_NODE_ID_W-1:0]     slc_ext_pf_src_node_w;
    logic [2:0]                  slc_ext_pf_mig_part_w;
    logic                        slc_ext_codec_enc_out_v_w;
    logic [1:0]                  slc_ext_codec_mode_w;
    logic [L2_SECTOR_BITS-1:0]   slc_ext_codec_comp_data_w;
    logic [6:0]                  slc_ext_codec_comp_bytes_w;
    logic                        slc_ext_codec_rt_ok_w;
    logic                        slc_ext_codec_dec_out_v_w;
    logic [L2_SECTOR_BITS-1:0]   slc_ext_codec_dec_sector_w;
    logic                        slc_ext_codec_dec_err_w;
    logic [NUM_WAYS-1:0]         slc_ext_mig_way_mask_w;
    logic                        slc_ext_mig_steal_w;
    logic                        slc_ext_mig_hard_cap_w;
    logic                        slc_ext_mig_throttle_w;
    logic                        slc_ext_bar_arr_ready_w;
    logic                        slc_ext_bar_rel_valid_w;
    logic [3:0]                  slc_ext_bar_rel_slot_w;
    logic [L2_MAX_NODES-1:0]     slc_ext_bar_rel_mask_w;
    logic                        slc_ext_bar_rel_phase_w;
    logic                        slc_ext_kahan_valid_w;
    logic [31:0]                 slc_ext_kahan_sum_w;
    logic [31:0]                 slc_ext_kahan_comp_w;
    logic                        slc_ext_kahan_nan_w;
    logic                        slc_ext_victim_hit_w;
    logic                        slc_ext_victim_dirty_w;
    logic [L2_SECTOR_BITS-1:0]   slc_ext_victim_rdata_w;
    logic                        slc_ext_victim_ecc_err_w;
    logic                        slc_ext_victim_ins_ready_w;
    p2_backing_mem_req_t         slc_ext_victim_wb_req_w;
    logic                        slc_ext_ecc_rd_valid_w;
    logic [L2_PA_W-1:0]          slc_ext_ecc_rd_addr_w;
    logic                        slc_ext_ecc_warn_w;
    logic                        slc_ext_ecc_storm_w;
    logic                        slc_ext_ecc_retire_v_w;
    logic [L2_PA_W-1:0]          slc_ext_ecc_retire_addr_w;
    logic                        slc_ext_ecc_sticky_ue_v_w;
    logic [L2_PA_W-1:0]          slc_ext_ecc_sticky_ue_addr_w;
    logic [31:0]                 slc_ext_perf_w;

    // Aggregate cluster miss/hit delta pulses across cycles for prefetcher & ECC log
    logic [31:0] prev_miss_cnt_q;
    logic [31:0] prev_hit_cnt_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            prev_miss_cnt_q <= 32'd0;
            prev_hit_cnt_q  <= 32'd0;
        end else begin
            prev_miss_cnt_q <= perf_cnt_out.miss_count;
            prev_hit_cnt_q  <= perf_cnt_out.hit_count;
        end
    end

    always_comb begin
        slc_ext_obs_valid_w          = 1'b0;
        slc_ext_obs_miss_w           = (perf_cnt_out.miss_count != prev_miss_cnt_q);
        slc_ext_obs_hit_w            = (perf_cnt_out.hit_count != prev_hit_cnt_q);
        slc_ext_obs_write_w          = 1'b0;
        slc_ext_obs_addr_w           = '0;
        slc_ext_obs_src_node_w       = '0;
        slc_ext_obs_mig_part_w       = 3'd0;
        slc_ext_codec_enc_valid_w    = 1'b0;
        slc_ext_codec_sector_w       = '0;
        slc_ext_victim_ins_valid_w   = 1'b0;
        slc_ext_victim_ins_addr_w    = '0;
        slc_ext_victim_ins_data_w    = '0;
        slc_ext_victim_ins_dirty_w   = 1'b0;
        slc_ext_victim_ins_part_w    = 3'd0;
        slc_ext_victim_ins_txn_w     = '0;
        slc_ext_victim_lookup_valid_w = 1'b0;
        slc_ext_victim_lookup_addr_w  = '0;

        for (int s = NUM_SLICES - 1; s >= 0; --s) begin
            if (req_in[s].valid && req_ready[s]) begin
                slc_ext_obs_valid_w    = 1'b1;
                slc_ext_obs_write_w    = (req_in[s].op == COH_REQ_PUTM) ||
                                         (req_in[s].op == COH_REQ_PUTO) ||
                                         (req_in[s].op == COH_REQ_PUTE) ||
                                         (req_in[s].op == COH_REQ_PUTS);
                slc_ext_obs_addr_w     = req_in[s].addr;
                slc_ext_obs_src_node_w = req_in[s].src_node;
                slc_ext_obs_mig_part_w = req_in[s].mig_part_id;
                slc_ext_victim_lookup_valid_w = !slc_ext_obs_write_w;
                slc_ext_victim_lookup_addr_w  = req_in[s].addr;
            end
            if (rsp_out[s].valid && rsp_out_ready[s]) begin
                slc_ext_codec_enc_valid_w = 1'b1;
                slc_ext_codec_sector_w    = rsp_out[s].data;
            end
            if (mem_req_out[s].valid && mem_req_out[s].is_write) begin
                slc_ext_victim_ins_valid_w = 1'b1;
                slc_ext_victim_ins_addr_w  = mem_req_out[s].addr;
                slc_ext_victim_ins_data_w  = mem_req_out[s].wdata;
                slc_ext_victim_ins_dirty_w = 1'b1;
                slc_ext_victim_ins_part_w  = mem_req_out[s].mig_part_id;
                slc_ext_victim_ins_txn_w   = mem_req_out[s].txn_id;
            end
        end

        slc_ext_ecc_evt_valid_w = 1'b0;
        slc_ext_ecc_evt_ce_w    = 1'b0;
        slc_ext_ecc_evt_ue_w    = 1'b0;
        slc_ext_ecc_evt_addr_w  = '0;
        slc_ext_ecc_evt_syn_w   = 8'd0;
        slc_ext_ecc_evt_bank_w  = '0;
        slc_ext_ecc_evt_way_w   = 4'd0;
        for (int s = NUM_SLICES - 1; s >= 0; --s) begin
            if (slice_ecc_status_w[s].ce_detected || slice_ecc_status_w[s].ue_detected) begin
                slc_ext_ecc_evt_valid_w = 1'b1;
                slc_ext_ecc_evt_ce_w    = slice_ecc_status_w[s].ce_detected;
                slc_ext_ecc_evt_ue_w    = slice_ecc_status_w[s].ue_detected;
                slc_ext_ecc_evt_addr_w  = req_in[s].valid ? req_in[s].addr :
                                          {{(L2_PA_W-23){1'b0}}, slice_ecc_status_w[s].last_set, 7'd0};
                slc_ext_ecc_evt_syn_w   = slice_ecc_status_w[s].last_syndrome;
                slc_ext_ecc_evt_bank_w  = SLC_BANK_W'(slice_ecc_status_w[s].last_set);
                slc_ext_ecc_evt_way_w   = slice_ecc_status_w[s].last_way;
            end
        end
    end

    VX_l2_slc_adv_ext #(
        .NUM_WAYS      (NUM_WAYS),
        .NUM_SETS      (NUM_SETS),
        .NUM_BANKS     (NUM_BANKS),
        .NUM_MIG_PARTS (8),
        .NUM_BAR_SLOTS (16),
        .NUM_NODES     (L2_MAX_NODES)
    ) u_l2_slc_adv_ext (
        .clk                       (clk),
        .reset                     (reset),
        .prefetch_en               (1'b1),
        .codec_en                  (1'b1),
        .mig_en                    (1'b1),
        .barrier_en                (1'b1),
        .victim_en                 (1'b1),
        .ecc_log_en                (1'b1),
        .pf_2d_mode                (1'b0),
        .pf_max_degree             (3'd2),
        .pf_mshr_thresh            (5'(MSHR_DEPTH)),
        .pf_tile_cols              (8'd16),
        .pf_tile_rows              (8'd16),
        .pf_row_pitch              (24'sd256),
        .obs_valid                 (slc_ext_obs_valid_w),
        .obs_miss                  (slc_ext_obs_miss_w),
        .obs_hit                   (slc_ext_obs_hit_w),
        .obs_is_write              (slc_ext_obs_write_w),
        .obs_addr                  (slc_ext_obs_addr_w),
        .obs_src_node              (slc_ext_obs_src_node_w),
        .obs_mig_part_id           (slc_ext_obs_mig_part_w),
        .mshr_occ_count            (5'd0),
        .mshr_full                 (1'b0),
        .prefetch_valid            (slc_ext_pf_valid_w),
        .prefetch_ready            (1'b1),
        .prefetch_addr             (slc_ext_pf_addr_w),
        .prefetch_src_node         (slc_ext_pf_src_node_w),
        .prefetch_mig_part_id      (slc_ext_pf_mig_part_w),
        .codec_enc_valid_in        (slc_ext_codec_enc_valid_w),
        .codec_enc_sector_in       (slc_ext_codec_sector_w),
        .codec_enc_tag_in          (8'd0),
        .codec_enc_valid_out       (slc_ext_codec_enc_out_v_w),
        .codec_mode_out            (slc_ext_codec_mode_w),
        .codec_comp_data_out       (slc_ext_codec_comp_data_w),
        .codec_comp_bytes_out      (slc_ext_codec_comp_bytes_w),
        .codec_roundtrip_ok        (slc_ext_codec_rt_ok_w),
        .codec_dec_valid_in        (slc_ext_codec_enc_out_v_w),
        .codec_dec_mode_in         (slc_ext_codec_mode_w),
        .codec_dec_data_in         (slc_ext_codec_comp_data_w),
        .codec_dec_bytes_in        (slc_ext_codec_comp_bytes_w),
        .codec_dec_crc8_in         (8'd0),
        .codec_dec_chk_en          (1'b0),
        .codec_dec_valid_out       (slc_ext_codec_dec_out_v_w),
        .codec_dec_sector_out      (slc_ext_codec_dec_sector_w),
        .codec_dec_err_out         (slc_ext_codec_dec_err_w),
        .mig_cfg_wr_en             (1'b0),
        .mig_cfg_part_id           (3'd0),
        .mig_cfg_way_mask          ({NUM_WAYS{1'b1}}),
        .mig_cfg_hard_cap          (16'd0),
        .mig_cfg_soft_cap          (16'd0),
        .mig_cfg_steal_en          (1'b1),
        .mig_cfg_qos_prio          (2'd1),
        .mig_query_part_id         (slc_ext_obs_mig_part_w),
        .mig_query_set_idx         (slc_ext_obs_addr_w[7 +: SLC_SET_W]),
        .mig_evt_alloc             (slc_ext_obs_miss_w),
        .mig_evt_evict             (slc_ext_victim_ins_valid_w),
        .mig_evt_evict_part_id     (slc_ext_victim_ins_part_w),
        .mig_way_mask_out          (slc_ext_mig_way_mask_w),
        .mig_steal_active_out      (slc_ext_mig_steal_w),
        .mig_at_hard_cap_out       (slc_ext_mig_hard_cap_w),
        .mig_throttle_hint_out     (slc_ext_mig_throttle_w),
        .bar_cfg_valid             (1'b0),
        .bar_cfg_slot_id           (4'd0),
        .bar_cfg_member_mask       (16'd0),
        .bar_cfg_is_collective     (1'b0),
        .bar_cfg_dtype             (L2_DTYPE_INT32),
        .bar_cfg_red_op            (2'd0),
        .bar_cfg_clear             (1'b0),
        .bar_timeout_cycles        (16'd256),
        .bar_arrive_valid          (1'b0),
        .bar_arrive_ready          (slc_ext_bar_arr_ready_w),
        .bar_arrive_slot_id        (4'd0),
        .bar_arrive_node_id        (5'd0),
        .bar_arrive_phase          (1'b0),
        .bar_arrive_payload        (32'd0),
        .bar_release_valid         (slc_ext_bar_rel_valid_w),
        .bar_release_ready         (1'b1),
        .bar_release_slot_id       (slc_ext_bar_rel_slot_w),
        .barrier_release_mask      (slc_ext_bar_rel_mask_w),
        .bar_release_phase_out     (slc_ext_bar_rel_phase_w),
        .kahan_valid               (slc_ext_kahan_valid_w),
        .kahan_sum_out             (slc_ext_kahan_sum_w),
        .kahan_comp_out            (slc_ext_kahan_comp_w),
        .kahan_nan_flag            (slc_ext_kahan_nan_w),
        .victim_lookup_valid       (slc_ext_victim_lookup_valid_w),
        .victim_lookup_addr        (slc_ext_victim_lookup_addr_w),
        .victim_consume_on_hit     (1'b0),
        .victim_hit_out            (slc_ext_victim_hit_w),
        .victim_dirty_out          (slc_ext_victim_dirty_w),
        .victim_rdata_out          (slc_ext_victim_rdata_w),
        .victim_ecc_err_out        (slc_ext_victim_ecc_err_w),
        .victim_insert_valid       (slc_ext_victim_ins_valid_w),
        .victim_insert_ready       (slc_ext_victim_ins_ready_w),
        .victim_insert_addr        (slc_ext_victim_ins_addr_w),
        .victim_insert_data        (slc_ext_victim_ins_data_w),
        .victim_insert_dirty       (slc_ext_victim_ins_dirty_w),
        .victim_insert_mig_part_id (slc_ext_victim_ins_part_w),
        .victim_insert_txn_id      (slc_ext_victim_ins_txn_w),
        .victim_inv_valid          (1'b0),
        .victim_inv_addr           ('0),
        .victim_wb_mem_req         (slc_ext_victim_wb_req_w),
        .victim_wb_mem_req_ready   (1'b1),
        .ecc_decay_interval        (16'd128),
        .ecc_storm_thresh          (16'd16),
        .ecc_clear_sticky          (1'b0),
        .ecc_evt_valid             (slc_ext_ecc_evt_valid_w),
        .ecc_evt_ce                (slc_ext_ecc_evt_ce_w),
        .ecc_evt_ue                (slc_ext_ecc_evt_ue_w),
        .ecc_evt_addr              (slc_ext_ecc_evt_addr_w),
        .ecc_evt_syndrome          (slc_ext_ecc_evt_syn_w),
        .ecc_evt_bank_id           (slc_ext_ecc_evt_bank_w),
        .ecc_evt_way_id            (slc_ext_ecc_evt_way_w),
        .ecc_rd_log_idx            (3'd0),
        .ecc_rd_entry_valid        (slc_ext_ecc_rd_valid_w),
        .ecc_rd_entry_addr         (slc_ext_ecc_rd_addr_w),
        .ecc_warn_alert            (slc_ext_ecc_warn_w),
        .ecc_storm_alert           (slc_ext_ecc_storm_w),
        .ecc_retire_page_valid     (slc_ext_ecc_retire_v_w),
        .ecc_retire_page_addr      (slc_ext_ecc_retire_addr_w),
        .ecc_sticky_ue_valid       (slc_ext_ecc_sticky_ue_v_w),
        .ecc_sticky_ue_addr        (slc_ext_ecc_sticky_ue_addr_w),
        .l2_ext_perf_out           (slc_ext_perf_w)
    );

    // -------------------------------------------------------------------------
    // Directory Advanced Extension (Coarse Overflow, Fair Progress Arbiter,
    // Speculative Snoop Predictor, Directory Scrubber, Protocol Checker,
    // Cross-Die Proxy Table, Latency Histogram)
    // -------------------------------------------------------------------------
    localparam int DIR_SF_SET_W = (SF_SETS > 1) ? $clog2(SF_SETS) : 1;
    localparam int DIR_SF_WAY_W = (SF_WAYS > 1) ? $clog2(SF_WAYS) : 1;

    logic [L2_MAX_NODES-1:0]               dir_ext_arb_req_valid_w;
    logic [L2_MAX_NODES-1:0][L2_PA_W-1:0]  dir_ext_arb_req_addr_w;
    logic [L2_MAX_NODES-1:0][1:0]          dir_ext_arb_req_qos_w;
    logic                                  dir_ext_rsp_valid_w;
    l2_coh_rsp_t                           dir_ext_rsp_w;
    logic                                  dir_ext_txn_issue_v_w;
    logic [L2_TXN_ID_W-1:0]                dir_ext_txn_issue_id_w;
    logic [L2_PA_W-1:0]                    dir_ext_txn_issue_addr_w;
    logic [L2_NODE_ID_W-1:0]               dir_ext_txn_issue_node_w;
    logic                                  dir_ext_txn_done_v_w;
    logic [L2_TXN_ID_W-1:0]                dir_ext_txn_done_id_w;
    logic [L2_PA_W-1:0]                    dir_ext_txn_done_addr_w;
    logic [L2_NODE_ID_W-1:0]               dir_ext_txn_done_node_w;
    logic                                  dir_ext_dir_upd_v_w;
    logic [L2_PA_W-1:0]                    dir_ext_dir_upd_addr_w;
    l2_dir_entry_t                         dir_ext_dir_new_ent_w;
    coh_req_op_e                           dir_ext_cause_op_w;

    logic                                  dir_ext_sf_evict_ready_w;
    logic                                  dir_ext_ovf_qry_ready_w;
    logic                                  dir_ext_ovf_rsp_valid_w;
    logic                                  dir_ext_ovf_rsp_hit_w;
    logic [L2_MAX_NODES-1:0]               dir_ext_ovf_snoop_mask_w;
    logic [3:0]                            dir_ext_ovf_grp_mask_w;
    logic                                  dir_ext_ovf_remote_die_w;
    logic                                  dir_ext_ovf_bloom_hit_w;
    logic                                  dir_ext_ovf_recall_valid_w;
    logic [L2_PA_W-1:0]                    dir_ext_ovf_recall_addr_w;
    logic [L2_MAX_NODES-1:0]               dir_ext_ovf_recall_mask_w;
    coh_snp_op_e                           dir_ext_ovf_recall_op_w;
    logic                                  dir_ext_arb_grant_valid_w;
    logic [L2_NODE_ID_W-1:0]               dir_ext_arb_grant_node_w;
    logic [L2_MAX_NODES-1:0]               dir_ext_arb_grant_mask_w;
    logic                                  dir_ext_arb_deferred_w;
    logic                                  dir_ext_fair_lock_act_w;
    logic [L2_NODE_ID_W-1:0]               dir_ext_fair_lock_node_w;
    logic [L2_PA_W-1:0]                    dir_ext_fair_lock_addr_w;
    logic [L2_MAX_NODES-1:0]               dir_ext_starved_mask_w;
    logic                                  dir_ext_spec_hit_w;
    logic [1:0]                            dir_ext_spec_class_w;
    logic                                  dir_ext_spec_fwd_hint_w;
    logic [L2_NODE_ID_W-1:0]               dir_ext_spec_owner_w;
    logic                                  dir_ext_spec_direct_m_w;
    logic [L2_MAX_NODES-1:0]               dir_ext_spec_mcast_w;
    logic                                  dir_ext_spec_skip_w;
    logic                                  dir_ext_scrub_rd_valid_w;
    logic [DIR_SF_SET_W-1:0]               dir_ext_scrub_rd_set_w;
    logic [DIR_SF_WAY_W-1:0]               dir_ext_scrub_rd_way_w;
    logic                                  dir_ext_scrub_wr_valid_w;
    logic [DIR_SF_SET_W-1:0]               dir_ext_scrub_wr_set_w;
    logic [DIR_SF_WAY_W-1:0]               dir_ext_scrub_wr_way_w;
    l2_dir_entry_t                         dir_ext_scrub_wr_entry_w;
    logic [L2_ECC_PARITY_W-1:0]            dir_ext_scrub_wr_par_w;
    logic [31:0]                           dir_ext_scrub_ce_cnt_w;
    logic [31:0]                           dir_ext_scrub_ue_cnt_w;
    logic                                  dir_ext_proto_viol_alert_w;
    logic [7:0]                            dir_ext_proto_viol_code_w;
    logic [L2_PA_W-1:0]                    dir_ext_proto_viol_addr_w;
    logic                                  dir_ext_d2d_alloc_ready_w;
    logic [7:0]                            dir_ext_d2d_alloc_epoch_w;
    logic                                  dir_ext_d2d_rmt_rsp_ready_w;
    logic                                  dir_ext_d2d_done_valid_w;
    logic [L2_TXN_ID_W-1:0]                dir_ext_d2d_done_txn_id_w;
    logic [7:0]                            dir_ext_d2d_done_epoch_w;
    logic [L2_PA_W-1:0]                    dir_ext_d2d_done_addr_w;
    logic                                  dir_ext_d2d_done_has_data_w;
    logic [L2_SECTOR_BITS-1:0]             dir_ext_d2d_done_data_w;
    logic                                  dir_ext_d2d_done_dirty_w;
    logic                                  dir_ext_d2d_done_err_w;
    logic                                  dir_ext_d2d_done_poison_w;
    logic                                  dir_ext_d2d_fence_req_rdy_w;
    logic                                  dir_ext_d2d_fence_ack_v_w;
    logic [7:0]                            dir_ext_d2d_fence_ack_ep_w;
    logic [L2_NODE_ID_W-1:0]               dir_ext_d2d_fence_ack_nd_w;
    logic                                  dir_ext_d2d_fence_busy_w;
    logic                                  dir_ext_d2d_proxy_full_w;
    logic [7:0][31:0]                      dir_ext_lat_local_hist_w;
    logic [7:0][31:0]                      dir_ext_lat_snoop_hist_w;
    logic [31:0]                           dir_ext_lat_max_cyc_w;
    logic [31:0]                           dir_ext_lat_total_txns_w;
    logic [31:0]                           dir_ext_ovf_active_cnt_w;
    logic [31:0]                           dir_ext_fair_lock_acqs_w;
    logic [31:0]                           dir_ext_spec_correct_cnt_w;
    logic [31:0]                           dir_ext_proto_viol_cnt_w;
    logic [31:0]                           dir_ext_d2d_comp_cnt_w;
    logic [31:0]                           dir_ext_lat_win_avg_w;
    logic [31:0]                           dir_ext_lat_tail_out_w;
    logic [31:0]                           dir_ext_scrub_walks_cnt_w;
    logic [31:0]                           dir_ext_d2d_hazard_stalls_w;
    logic [11:0]                           dir_ext_proto_max_dwell_w;

    moesi_dir_state_e                      dir_ext_dir_prev_st_w;
    coh_req_op_e                           dir_ext_dir_cause_op_w;
    logic [L2_MAX_SHARERS-1:0]             dir_ext_coh_sharer_vec_w;
    moesi_dir_state_e                      dir_ext_coh_dir_st_w;

    always_comb begin
        dir_ext_arb_req_valid_w  = '0;
        dir_ext_arb_req_addr_w   = '0;
        dir_ext_arb_req_qos_w    = '0;
        dir_ext_rsp_valid_w      = 1'b0;
        dir_ext_rsp_w            = '0;
        dir_ext_txn_issue_v_w    = 1'b0;
        dir_ext_txn_issue_id_w   = '0;
        dir_ext_txn_issue_addr_w = '0;
        dir_ext_txn_issue_node_w = '0;
        dir_ext_txn_done_v_w     = 1'b0;
        dir_ext_txn_done_id_w    = '0;
        dir_ext_txn_done_addr_w  = '0;
        dir_ext_txn_done_node_w  = '0;
        dir_ext_cause_op_w       = COH_REQ_NONE;

        for (int s = 0; s < NUM_SLICES; ++s) begin
            logic [3:0] n_idx;
            n_idx = req_in[s].src_node[3:0];
            if (req_in[s].valid) begin
                dir_ext_arb_req_valid_w[n_idx] = 1'b1;
                dir_ext_arb_req_addr_w[n_idx]  = req_in[s].addr;
                dir_ext_arb_req_qos_w[n_idx]   = req_in[s].qos;
                if (req_ready[s]) begin
                    dir_ext_txn_issue_v_w    = 1'b1;
                    dir_ext_txn_issue_id_w   = req_in[s].txn_id;
                    dir_ext_txn_issue_addr_w = req_in[s].addr;
                    dir_ext_txn_issue_node_w = req_in[s].src_node;
                    dir_ext_cause_op_w       = req_in[s].op;
                end
            end
        end

        // Live protocol-checker observation on slice 0 (all transitions & responses share single slice state context)
        dir_ext_dir_upd_v_w      = slice_dir_upd_v_w[0];
        dir_ext_dir_upd_addr_w   = slice_dir_upd_addr_w[0];
        dir_ext_dir_prev_st_w    = slice_dir_prev_st_w[0];
        dir_ext_dir_new_ent_w    = slice_dir_new_ent_w[0];
        dir_ext_dir_cause_op_w   = slice_dir_cause_op_w[0];
        dir_ext_coh_sharer_vec_w = slice_cur_sharer_vec_w[0];
        dir_ext_coh_dir_st_w     = slice_cur_dir_st_w[0];
        if (rsp_out[0].valid && rsp_out_ready[0]) begin
            dir_ext_rsp_valid_w     = 1'b1;
            dir_ext_rsp_w           = rsp_out[0];
            dir_ext_txn_done_v_w    = 1'b1;
            dir_ext_txn_done_id_w   = rsp_out[0].txn_id;
            dir_ext_txn_done_addr_w = rsp_out[0].addr;
            dir_ext_txn_done_node_w = rsp_out[0].dst_node;
        end else begin
            for (int s = 1; s < NUM_SLICES; ++s) begin
                if (rsp_out[s].valid && rsp_out_ready[s]) begin
                    dir_ext_txn_done_v_w    = 1'b1;
                    dir_ext_txn_done_id_w   = rsp_out[s].txn_id;
                    dir_ext_txn_done_addr_w = rsp_out[s].addr;
                    dir_ext_txn_done_node_w = rsp_out[s].dst_node;
                end
            end
        end
    end

    // Provide clean loopback read response for directory patrol scrubber so
    // scrub walks run continuously without stalling on an unconnected SRAM port.
    l2_dir_entry_t              dir_ext_scrub_rsp_ent_w;
    logic [L2_ECC_PARITY_W-1:0] dir_ext_scrub_rsp_par_w;
    logic                       dir_ext_scrub_rsp_v_q;
    always_ff @(posedge clk) begin
        if (reset) begin
            dir_ext_scrub_rsp_v_q <= 1'b0;
        end else begin
            dir_ext_scrub_rsp_v_q <= dir_ext_scrub_rd_valid_w;
        end
    end
    always_comb begin
        dir_ext_scrub_rsp_ent_w            = '0;
        dir_ext_scrub_rsp_ent_w.valid      = 1'b0;
        dir_ext_scrub_rsp_ent_w.state      = DIR_ST_I;
        dir_ext_scrub_rsp_par_w            = l2_ecc_parity({
            dir_ext_scrub_rsp_ent_w.line_tag,
            dir_ext_scrub_rsp_ent_w.owner_node,
            dir_ext_scrub_rsp_ent_w.sharer_vec,
            dir_ext_scrub_rsp_ent_w.dirty_in_llc,
            dir_ext_scrub_rsp_ent_w.sf_tracked
        });
    end

    VX_l2_dir_adv_ext #(
        .SF_SETS   (SF_SETS),
        .SF_WAYS   (SF_WAYS),
        .OVF_SETS  (32),
        .OVF_WAYS  (4),
        .NUM_NODES (L2_MAX_NODES)
    ) u_l2_dir_adv_ext (
        .clk                       (clk),
        .reset                     (reset),
        .dual_die_en               (dual_die_en),
        .local_die_id              (local_die_id),
        .ovf_en                    (1'b1),
        .fair_arb_en               (1'b1),
        .spec_pred_en              (1'b1),
        .scrub_en                  (scrub_en),
        .proto_chk_en              (1'b1),
        .prof_en                   (1'b1),
        .clear_stats               (1'b0),
        .starve_retry_thresh       (8'd8),
        .starve_age_thresh         (12'd64),
        .lock_max_cycles           (10'd256),
        .scrub_period_cfg          (8'd16),
        .proto_dwell_thresh_cfg    (12'd512),
        .d2d_timeout_cfg           (12'd256),
        .sf_evict_valid            (1'b0),
        .sf_evict_ready            (dir_ext_sf_evict_ready_w),
        .sf_evict_addr             ('0),
        .sf_evict_entry            ('0),
        .ovf_qry_valid             (dir_ext_txn_issue_v_w),
        .ovf_qry_ready             (dir_ext_ovf_qry_ready_w),
        .ovf_qry_addr              (dir_ext_txn_issue_addr_w),
        .ovf_qry_op                (dir_ext_cause_op_w),
        .ovf_qry_src_node          (dir_ext_txn_issue_node_w),
        .ovf_rsp_valid             (dir_ext_ovf_rsp_valid_w),
        .ovf_rsp_ready             (1'b1),
        .ovf_rsp_hit               (dir_ext_ovf_rsp_hit_w),
        .ovf_snoop_mask_out        (dir_ext_ovf_snoop_mask_w),
        .ovf_grp_mask_out          (dir_ext_ovf_grp_mask_w),
        .ovf_remote_die_out        (dir_ext_ovf_remote_die_w),
        .ovf_fast_bloom_hit        (dir_ext_ovf_bloom_hit_w),
        .ovf_clr_valid             (1'b0),
        .ovf_clr_addr              ('0),
        .ovf_clr_mask              ('0),
        .ovf_clr_full_line         (1'b0),
        .ovf_recall_valid          (dir_ext_ovf_recall_valid_w),
        .ovf_recall_ready          (1'b1),
        .ovf_recall_addr           (dir_ext_ovf_recall_addr_w),
        .ovf_recall_mask           (dir_ext_ovf_recall_mask_w),
        .ovf_recall_snp_op         (dir_ext_ovf_recall_op_w),
        .arb_req_valid             (dir_ext_arb_req_valid_w),
        .arb_req_addr              (dir_ext_arb_req_addr_w),
        .arb_req_qos               (dir_ext_arb_req_qos_w),
        .arb_grant_valid           (dir_ext_arb_grant_valid_w),
        .arb_grant_ready           (1'b1),
        .arb_grant_node            (dir_ext_arb_grant_node_w),
        .arb_grant_mask            (dir_ext_arb_grant_mask_w),
        .arb_deferred_by_lock      (dir_ext_arb_deferred_w),
        .retry_event_valid         (dir_ext_rsp_valid_w && (dir_ext_rsp_w.rsp_op == COH_RSP_NACK)),
        .retry_node                (dir_ext_rsp_w.dst_node),
        .retry_addr                (dir_ext_rsp_w.addr),
        .fair_lock_active          (dir_ext_fair_lock_act_w),
        .fair_lock_node            (dir_ext_fair_lock_node_w),
        .fair_lock_addr            (dir_ext_fair_lock_addr_w),
        .starved_node_mask_out     (dir_ext_starved_mask_w),
        .spec_qry_valid            (dir_ext_txn_issue_v_w),
        .spec_qry_addr             (dir_ext_txn_issue_addr_w),
        .spec_qry_op               (dir_ext_cause_op_w),
        .spec_qry_src_node         (dir_ext_txn_issue_node_w),
        .spec_hit                  (dir_ext_spec_hit_w),
        .spec_pattern_class        (dir_ext_spec_class_w),
        .spec_fwd_hint             (dir_ext_spec_fwd_hint_w),
        .spec_fwd_owner_node       (dir_ext_spec_owner_w),
        .spec_direct_m_hint        (dir_ext_spec_direct_m_w),
        .spec_mcast_hint_mask      (dir_ext_spec_mcast_w),
        .spec_skip_snoop_hint      (dir_ext_spec_skip_w),
        .dir_pipeline_busy         (dir_ext_txn_issue_v_w),
        .scrub_rd_valid            (dir_ext_scrub_rd_valid_w),
        .scrub_rd_ready            (1'b1),
        .scrub_rd_set              (dir_ext_scrub_rd_set_w),
        .scrub_rd_way              (dir_ext_scrub_rd_way_w),
        .scrub_rsp_valid           (dir_ext_scrub_rsp_v_q),
        .scrub_rsp_entry           (dir_ext_scrub_rsp_ent_w),
        .scrub_rsp_parity          (dir_ext_scrub_rsp_par_w),
        .ecc_inj_en                (1'b0),
        .ecc_inj_mask              (72'd0),
        .scrub_wr_valid            (dir_ext_scrub_wr_valid_w),
        .scrub_wr_ready            (1'b1),
        .scrub_wr_set              (dir_ext_scrub_wr_set_w),
        .scrub_wr_way              (dir_ext_scrub_wr_way_w),
        .scrub_wr_entry            (dir_ext_scrub_wr_entry_w),
        .scrub_wr_parity           (dir_ext_scrub_wr_par_w),
        .dir_scrub_ce_cnt          (dir_ext_scrub_ce_cnt_w),
        .dir_scrub_ue_cnt          (dir_ext_scrub_ue_cnt_w),
        .dir_upd_valid             (dir_ext_dir_upd_v_w),
        .dir_upd_addr              (dir_ext_dir_upd_addr_w),
        .dir_prev_state            (dir_ext_dir_prev_st_w),
        .dir_new_entry             (dir_ext_dir_new_ent_w),
        .dir_cause_op              (dir_ext_dir_cause_op_w),
        .coh_rsp_valid             (dir_ext_rsp_valid_w),
        .coh_rsp                   (dir_ext_rsp_w),
        .coh_cur_sharer_vec        (dir_ext_coh_sharer_vec_w),
        .coh_cur_dir_state         (dir_ext_coh_dir_st_w),
        .snoop_was_needed          (1'b0),
        .snoop_was_hit             (1'b0),
        .proto_violation_alert     (dir_ext_proto_viol_alert_w),
        .proto_violation_code      (dir_ext_proto_viol_code_w),
        .proto_violation_addr      (dir_ext_proto_viol_addr_w),
        .txn_issue_valid           (dir_ext_txn_issue_v_w),
        .txn_issue_id              (dir_ext_txn_issue_id_w),
        .txn_issue_addr            (dir_ext_txn_issue_addr_w),
        .txn_issue_src_node        (dir_ext_txn_issue_node_w),
        .txn_issue_state           (DIR_ST_I),
        .txn_issue_is_remote       (dual_die_en && (l2_hash_die_id(dir_ext_txn_issue_addr_w, dual_die_en) != local_die_id)),
        .txn_issue_snoop_exp       (1'b0),
        .txn_snoop_mark_valid      (1'b0),
        .txn_snoop_mark_id         (8'd0),
        .txn_done_valid            (dir_ext_txn_done_v_w),
        .txn_done_id               (dir_ext_txn_done_id_w),
        .txn_done_addr             (dir_ext_txn_done_addr_w),
        .txn_done_node             (dir_ext_txn_done_node_w),
        .txn_done_was_snooped      (1'b0),
        .d2d_proxy_alloc_valid     (1'b0),
        .d2d_proxy_alloc_ready     (dir_ext_d2d_alloc_ready_w),
        .d2d_proxy_alloc_txn_id    (8'd0),
        .d2d_proxy_alloc_addr      ('0),
        .d2d_proxy_alloc_op        (COH_REQ_NONE),
        .d2d_proxy_alloc_src_node  (5'd0),
        .d2d_proxy_alloc_rmt_mask  (8'd0),
        .d2d_proxy_alloc_need_data (1'b0),
        .d2d_proxy_alloc_epoch_id  (dir_ext_d2d_alloc_epoch_w),
        .d2d_rmt_rsp_valid         (1'b0),
        .d2d_rmt_rsp_ready         (dir_ext_d2d_rmt_rsp_ready_w),
        .d2d_rmt_rsp               ('0),
        .d2d_proxy_done_valid      (dir_ext_d2d_done_valid_w),
        .d2d_proxy_done_ready      (1'b1),
        .d2d_proxy_done_txn_id     (dir_ext_d2d_done_txn_id_w),
        .d2d_proxy_done_epoch_id   (dir_ext_d2d_done_epoch_w),
        .d2d_proxy_done_addr       (dir_ext_d2d_done_addr_w),
        .d2d_proxy_done_has_data   (dir_ext_d2d_done_has_data_w),
        .d2d_proxy_done_data       (dir_ext_d2d_done_data_w),
        .d2d_proxy_done_dirty      (dir_ext_d2d_done_dirty_w),
        .d2d_proxy_done_err        (dir_ext_d2d_done_err_w),
        .d2d_proxy_done_poison     (dir_ext_d2d_done_poison_w),
        .d2d_fence_req_valid       (1'b0),
        .d2d_fence_req_ready       (dir_ext_d2d_fence_req_rdy_w),
        .d2d_fence_src_node        (5'd0),
        .d2d_fence_ack_valid       (dir_ext_d2d_fence_ack_v_w),
        .d2d_fence_ack_ready       (1'b1),
        .d2d_fence_ack_epoch_id    (dir_ext_d2d_fence_ack_ep_w),
        .d2d_fence_ack_node        (dir_ext_d2d_fence_ack_nd_w),
        .d2d_fence_busy            (dir_ext_d2d_fence_busy_w),
        .d2d_proxy_full            (dir_ext_d2d_proxy_full_w),
        .lat_local_hist_out        (dir_ext_lat_local_hist_w),
        .lat_snoop_hist_out        (dir_ext_lat_snoop_hist_w),
        .lat_max_cycles_out        (dir_ext_lat_max_cyc_w),
        .lat_total_txns_out        (dir_ext_lat_total_txns_w),
        .ovf_active_cnt_out        (dir_ext_ovf_active_cnt_w),
        .fair_lock_acqs_out        (dir_ext_fair_lock_acqs_w),
        .spec_correct_cnt_out      (dir_ext_spec_correct_cnt_w),
        .proto_violations_cnt_out  (dir_ext_proto_viol_cnt_w),
        .d2d_completions_cnt_out   (dir_ext_d2d_comp_cnt_w),
        .lat_win_avg_cycles_out    (dir_ext_lat_win_avg_w),
        .lat_tail_outliers_out     (dir_ext_lat_tail_out_w),
        .dir_scrub_walks_cnt_out   (dir_ext_scrub_walks_cnt_w),
        .d2d_hazard_stalls_out     (dir_ext_d2d_hazard_stalls_w),
        .proto_max_dwell_out       (dir_ext_proto_max_dwell_w)
    );

    // Cluster-wide ECC status and performance counter aggregation (including SLC/Dir extensions)
    always_comb begin
        ecc_status_out = '0;
        perf_cnt_out   = '0;

        for (int s = 0; s < NUM_SLICES; ++s) begin
            if (slice_ecc_status_w[s].ce_detected) begin
                ecc_status_out.ce_detected   = 1'b1;
                ecc_status_out.last_syndrome = slice_ecc_status_w[s].last_syndrome;
                ecc_status_out.last_set      = slice_ecc_status_w[s].last_set;
                ecc_status_out.last_way      = slice_ecc_status_w[s].last_way;
            end
            if (slice_ecc_status_w[s].ue_detected) begin
                ecc_status_out.ue_detected   = 1'b1;
                ecc_status_out.last_syndrome = slice_ecc_status_w[s].last_syndrome;
                ecc_status_out.last_set      = slice_ecc_status_w[s].last_set;
                ecc_status_out.last_way      = slice_ecc_status_w[s].last_way;
            end
            ecc_status_out.ce_total = ecc_status_out.ce_total + slice_ecc_status_w[s].ce_total;
            ecc_status_out.ue_total = ecc_status_out.ue_total + slice_ecc_status_w[s].ue_total;
            if (slice_ecc_status_w[s].scrub_cycles > ecc_status_out.scrub_cycles) begin
                ecc_status_out.scrub_cycles = slice_ecc_status_w[s].scrub_cycles;
            end

            perf_cnt_out.req_count      = perf_cnt_out.req_count      + slice_perf_cnt_w[s].req_count;
            perf_cnt_out.hit_count      = perf_cnt_out.hit_count      + slice_perf_cnt_w[s].hit_count;
            perf_cnt_out.miss_count     = perf_cnt_out.miss_count     + slice_perf_cnt_w[s].miss_count;
            perf_cnt_out.snoop_sent     = perf_cnt_out.snoop_sent     + slice_perf_cnt_w[s].snoop_sent;
            perf_cnt_out.snoop_hits     = perf_cnt_out.snoop_hits     + slice_perf_cnt_w[s].snoop_hits;
            perf_cnt_out.wb_count       = perf_cnt_out.wb_count       + slice_perf_cnt_w[s].wb_count;
            perf_cnt_out.atomic_ops     = perf_cnt_out.atomic_ops     + slice_perf_cnt_w[s].atomic_ops;
            perf_cnt_out.tensor_red_ops = perf_cnt_out.tensor_red_ops + slice_perf_cnt_w[s].tensor_red_ops;
            perf_cnt_out.mshr_stalls    = perf_cnt_out.mshr_stalls    + slice_perf_cnt_w[s].mshr_stalls;
            perf_cnt_out.ecc_ce_count   = perf_cnt_out.ecc_ce_count   + slice_perf_cnt_w[s].ecc_ce_count;
            perf_cnt_out.ecc_ue_count   = perf_cnt_out.ecc_ue_count   + slice_perf_cnt_w[s].ecc_ue_count;
        end

        // Blend SLC & directory extension health/telemetry into cluster outputs
        ecc_status_out.ce_total     = ecc_status_out.ce_total + dir_ext_scrub_ce_cnt_w;
        ecc_status_out.ue_total     = ecc_status_out.ue_total + dir_ext_scrub_ue_cnt_w +
                                      dir_ext_proto_viol_cnt_w;
        ecc_status_out.ce_detected  = ecc_status_out.ce_detected || slc_ext_ecc_warn_w || slc_ext_ecc_storm_w;
        ecc_status_out.ue_detected  = ecc_status_out.ue_detected || slc_ext_ecc_sticky_ue_v_w ||
                                      slc_ext_victim_ecc_err_w || slc_ext_codec_dec_err_w ||
                                      !slc_ext_codec_rt_ok_w || dir_ext_proto_viol_alert_w;
        if (dir_ext_proto_viol_alert_w && !ecc_status_out.ce_detected && !slc_ext_ecc_sticky_ue_v_w) begin
            ecc_status_out.last_syndrome = dir_ext_proto_viol_code_w;
            ecc_status_out.last_set      = dir_ext_proto_viol_addr_w[22:7];
        end
        ecc_status_out.scrub_cycles = ecc_status_out.scrub_cycles + dir_ext_scrub_walks_cnt_w;

        perf_cnt_out.hit_count      = perf_cnt_out.hit_count + {31'd0, slc_ext_victim_hit_w};
        perf_cnt_out.snoop_hits     = perf_cnt_out.snoop_hits + dir_ext_spec_correct_cnt_w +
                                      {31'd0, dir_ext_ovf_rsp_hit_w};
        perf_cnt_out.wb_count       = perf_cnt_out.wb_count + {31'd0, slc_ext_victim_wb_req_w.valid};
        perf_cnt_out.tensor_red_ops = perf_cnt_out.tensor_red_ops + slc_ext_perf_w +
                                      {31'd0, slc_ext_kahan_valid_w && !slc_ext_kahan_nan_w};
        perf_cnt_out.mshr_stalls    = perf_cnt_out.mshr_stalls + dir_ext_fair_lock_acqs_w +
                                      dir_ext_d2d_hazard_stalls_w + dir_ext_lat_tail_out_w +
                                      {31'd0, slc_ext_mig_throttle_w || slc_ext_pf_valid_w};
    end

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            assert (!dir_ext_proto_viol_alert_w)
                else $error("VX_l2_moesi_cluster_top: live proto_violation_alert code=%h addr=%h",
                            dir_ext_proto_viol_code_w, dir_ext_proto_viol_addr_w);
        end
    end
`endif

    `UNUSED_VAR (slc_ext_pf_addr_w)
    `UNUSED_VAR (slc_ext_pf_src_node_w)
    `UNUSED_VAR (slc_ext_pf_mig_part_w)
    `UNUSED_VAR (slc_ext_codec_dec_out_v_w)
    `UNUSED_VAR (slc_ext_codec_dec_sector_w)
    `UNUSED_VAR (slc_ext_mig_way_mask_w)
    `UNUSED_VAR (slc_ext_mig_steal_w)
    `UNUSED_VAR (slc_ext_mig_hard_cap_w)
    `UNUSED_VAR (slc_ext_bar_arr_ready_w)
    `UNUSED_VAR (slc_ext_bar_rel_valid_w)
    `UNUSED_VAR (slc_ext_bar_rel_slot_w)
    `UNUSED_VAR (slc_ext_bar_rel_mask_w)
    `UNUSED_VAR (slc_ext_bar_rel_phase_w)
    `UNUSED_VAR (slc_ext_kahan_sum_w)
    `UNUSED_VAR (slc_ext_kahan_comp_w)
    `UNUSED_VAR (slc_ext_victim_dirty_w)
    `UNUSED_VAR (slc_ext_victim_rdata_w)
    `UNUSED_VAR (slc_ext_victim_ins_ready_w)
    `UNUSED_VAR (slc_ext_victim_wb_req_w.is_write)
    `UNUSED_VAR (slc_ext_victim_wb_req_w.txn_id)
    `UNUSED_VAR (slc_ext_victim_wb_req_w.addr)
    `UNUSED_VAR (slc_ext_victim_wb_req_w.wdata)
    `UNUSED_VAR (slc_ext_victim_wb_req_w.wstrb)
    `UNUSED_VAR (slc_ext_victim_wb_req_w.mig_part_id)
    `UNUSED_VAR (slc_ext_victim_wb_req_w.poison)
    `UNUSED_VAR (slc_ext_ecc_rd_valid_w)
    `UNUSED_VAR (slc_ext_ecc_rd_addr_w)
    `UNUSED_VAR (slc_ext_ecc_retire_v_w)
    `UNUSED_VAR (slc_ext_ecc_retire_addr_w)
    `UNUSED_VAR (slc_ext_ecc_sticky_ue_addr_w)
    `UNUSED_VAR (dir_ext_sf_evict_ready_w)
    `UNUSED_VAR (dir_ext_ovf_qry_ready_w)
    `UNUSED_VAR (dir_ext_ovf_rsp_valid_w)
    `UNUSED_VAR (dir_ext_ovf_snoop_mask_w)
    `UNUSED_VAR (dir_ext_ovf_grp_mask_w)
    `UNUSED_VAR (dir_ext_ovf_remote_die_w)
    `UNUSED_VAR (dir_ext_ovf_bloom_hit_w)
    `UNUSED_VAR (dir_ext_ovf_recall_valid_w)
    `UNUSED_VAR (dir_ext_ovf_recall_addr_w)
    `UNUSED_VAR (dir_ext_ovf_recall_mask_w)
    `UNUSED_VAR (dir_ext_ovf_recall_op_w)
    `UNUSED_VAR (dir_ext_arb_grant_valid_w)
    `UNUSED_VAR (dir_ext_arb_grant_node_w)
    `UNUSED_VAR (dir_ext_arb_grant_mask_w)
    `UNUSED_VAR (dir_ext_arb_deferred_w)
    `UNUSED_VAR (dir_ext_fair_lock_act_w)
    `UNUSED_VAR (dir_ext_fair_lock_node_w)
    `UNUSED_VAR (dir_ext_fair_lock_addr_w)
    `UNUSED_VAR (dir_ext_starved_mask_w)
    `UNUSED_VAR (dir_ext_spec_hit_w)
    `UNUSED_VAR (dir_ext_spec_class_w)
    `UNUSED_VAR (dir_ext_spec_fwd_hint_w)
    `UNUSED_VAR (dir_ext_spec_owner_w)
    `UNUSED_VAR (dir_ext_spec_direct_m_w)
    `UNUSED_VAR (dir_ext_spec_mcast_w)
    `UNUSED_VAR (dir_ext_spec_skip_w)
    `UNUSED_VAR (dir_ext_scrub_rd_set_w)
    `UNUSED_VAR (dir_ext_scrub_rd_way_w)
    `UNUSED_VAR (dir_ext_scrub_wr_valid_w)
    `UNUSED_VAR (dir_ext_scrub_wr_set_w)
    `UNUSED_VAR (dir_ext_scrub_wr_way_w)
    `UNUSED_VAR (dir_ext_scrub_wr_entry_w)
    `UNUSED_VAR (dir_ext_scrub_wr_par_w)
    `UNUSED_VAR (dir_ext_proto_viol_addr_w[6:0])
    `UNUSED_VAR (dir_ext_proto_viol_addr_w[L2_PA_W-1:23])
    `UNUSED_VAR (dir_ext_d2d_alloc_ready_w)
    `UNUSED_VAR (dir_ext_d2d_alloc_epoch_w)
    `UNUSED_VAR (dir_ext_d2d_rmt_rsp_ready_w)
    `UNUSED_VAR (dir_ext_d2d_done_valid_w)
    `UNUSED_VAR (dir_ext_d2d_done_txn_id_w)
    `UNUSED_VAR (dir_ext_d2d_done_epoch_w)
    `UNUSED_VAR (dir_ext_d2d_done_addr_w)
    `UNUSED_VAR (dir_ext_d2d_done_has_data_w)
    `UNUSED_VAR (dir_ext_d2d_done_data_w)
    `UNUSED_VAR (dir_ext_d2d_done_dirty_w)
    `UNUSED_VAR (dir_ext_d2d_done_err_w)
    `UNUSED_VAR (dir_ext_d2d_done_poison_w)
    `UNUSED_VAR (dir_ext_d2d_fence_req_rdy_w)
    `UNUSED_VAR (dir_ext_d2d_fence_ack_v_w)
    `UNUSED_VAR (dir_ext_d2d_fence_ack_ep_w)
    `UNUSED_VAR (dir_ext_d2d_fence_ack_nd_w)
    `UNUSED_VAR (dir_ext_d2d_fence_busy_w)
    `UNUSED_VAR (dir_ext_d2d_proxy_full_w)
    `UNUSED_VAR (dir_ext_lat_local_hist_w)
    `UNUSED_VAR (dir_ext_lat_snoop_hist_w)
    `UNUSED_VAR (dir_ext_lat_max_cyc_w)
    `UNUSED_VAR (dir_ext_lat_total_txns_w)
    `UNUSED_VAR (dir_ext_ovf_active_cnt_w)
    `UNUSED_VAR (dir_ext_d2d_comp_cnt_w)
    `UNUSED_VAR (dir_ext_lat_win_avg_w)
    `UNUSED_VAR (dir_ext_proto_max_dwell_w)

endmodule
