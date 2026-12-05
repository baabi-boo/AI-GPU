// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_adv_ext #(
    parameter int SUBFLIT_BITS   = VX_ucie_pkg::UCIE_SUBFLIT_BITS,
    parameter int NUM_INTERLEAVE = 4,
    parameter int LOGICAL_LANES  = VX_ucie_pkg::UCIE_LANES_PER_MODULE,
    parameter int SPARE_LANES    = 4,
    parameter int NUM_VCS        = VX_ucie_pkg::UCIE_CREDIT_VCS,
    parameter int CREDIT_INIT    = VX_ucie_pkg::UCIE_CREDIT_INIT,
    parameter int CNT_W          = VX_ucie_pkg::UCIE_CREDIT_CNT_W
) (
    input  logic                                            clk,
    input  logic                                            reset,
    input  logic                                            die_id,
    input  VX_ucie_pkg::ucie_ltssm_state_e                  ltssm_state,
    input  logic                                            link_up,
    input  VX_ucie_pkg::ucie_fec_mode_e                     fec_mode,
    // RS-FEC TX encoder & RX decoder datapaths (512-bit sub-flits)
    input  logic                                            fec_enc_valid,
    output logic                                            fec_enc_ready,
    input  logic [SUBFLIT_BITS-1:0]                         fec_enc_data_in,
    input  logic                                            fec_err_inj_en,
    input  logic [3:0]                                      fec_err_inj_lane,
    input  logic [7:0]                                      fec_err_inj_mask,
    output logic                                            fec_enc_out_valid,
    input  logic                                            fec_enc_out_ready,
    output logic [SUBFLIT_BITS-1:0]                         fec_enc_data_out,
    output logic [NUM_INTERLEAVE-1:0][31:0]                 fec_encoded_parity,
    input  logic                                            fec_dec_valid,
    output logic                                            fec_dec_ready,
    input  logic [SUBFLIT_BITS-1:0]                         fec_dec_data_in,
    input  logic [NUM_INTERLEAVE-1:0][31:0]                 fec_dec_parity_in,
    output logic                                            fec_dec_out_valid,
    input  logic                                            fec_dec_out_ready,
    output logic [SUBFLIT_BITS-1:0]                         fec_corrected_data,
    output logic [31:0]                                     fec_corr_cnt,
    output logic                                            fec_uncorr_alert,
    // Lane BER/eye monitor & 64+4 spare-lane remapper
    input  logic                                            lane_sample_valid,
    input  logic [LOGICAL_LANES+SPARE_LANES-1:0]            lane_err_pulse,
    input  logic [LOGICAL_LANES+SPARE_LANES-1:0][7:0]       lane_eye_margin_mv,
    input  logic                                            lane_force_remap,
    input  logic                                            lane_clear_errs,
    input  logic [LOGICAL_LANES+SPARE_LANES-1:0][7:0]       lane_rx_phys_bytes,
    output logic [LOGICAL_LANES+SPARE_LANES-1:0][7:0]       lane_tx_phys_bytes,
    output logic [LOGICAL_LANES-1:0][7:0]                   lane_rx_logical_bytes,
    output logic                                            lane_remap_active,
    output logic [LOGICAL_LANES-1:0]                        lane_health_mask,
    output logic                                            lane_retrain_needed,
    // Multi-channel coherent VC bandwidth shaper
    input  logic [NUM_VCS-1:0]                              bw_vc_req_valid,
    input  VX_ucie_pkg::ucie_fdi_flit_t [NUM_VCS-1:0]       bw_vc_req_flit,
    output logic [NUM_VCS-1:0]                              bw_vc_req_ready,
    input  logic [NUM_VCS-1:0][CNT_W-1:0]                   bw_phys_credits,
    input  logic [NUM_VCS-1:0][7:0]                         bw_vc_quantum,
    input  logic [3:0]                                      bw_coh_headroom_res,
    output logic                                            bw_out_valid,
    input  logic                                            bw_out_ready,
    output VX_ucie_pkg::ucie_fdi_flit_t                     bw_out_flit,
    output logic [NUM_VCS-1:0]                              bw_vc_grant,
    // SipHash-2-4 flit authentication & anti-replay verifier
    input  logic                                            auth_enable,
    input  logic [127:0]                                    auth_key,
    input  logic                                            auth_nonce_reset,
    input  logic                                            auth_tx_valid,
    output logic                                            auth_tx_ready,
    input  logic [SUBFLIT_BITS-1:0]                         auth_tx_data_in,
    input  logic [VX_ucie_pkg::UCIE_SEQ_W-1:0]              auth_tx_seq_in,
    output logic                                            auth_tx_out_valid,
    input  logic                                            auth_tx_out_ready,
    output logic [SUBFLIT_BITS-1:0]                         auth_tx_data_out,
    output logic [63:0]                                     auth_tag_out,
    output logic [63:0]                                     auth_tx_nonce_out,
    input  logic                                            auth_rx_valid,
    output logic                                            auth_rx_ready,
    input  logic [SUBFLIT_BITS-1:0]                         auth_rx_data_in,
    input  logic [VX_ucie_pkg::UCIE_SEQ_W-1:0]              auth_rx_seq_in,
    input  logic [63:0]                                     auth_rx_tag_in,
    input  logic [63:0]                                     auth_rx_nonce_in,
    output logic                                            auth_rx_out_valid,
    input  logic                                            auth_rx_out_ready,
    output logic [SUBFLIT_BITS-1:0]                         auth_rx_data_out,
    output logic                                            auth_rx_pass_out,
    output logic                                            auth_fail_alert,
    // Dual-die timestamp sync & RTT calibration
    input  logic                                            ts_sync_enable,
    input  logic                                            ts_manual_ping,
    output logic                                            sb_ping_tx_valid,
    input  logic                                            sb_ping_tx_ready,
    output logic [63:0]                                     sb_ping_tx_ts,
    output logic                                            sb_ping_is_pong,
    input  logic                                            sb_ping_rx_valid,
    input  logic [63:0]                                     sb_ping_rx_ts,
    input  logic                                            sb_ping_rx_is_pong,
    output logic [63:0]                                     d2d_sync_ts_out,
    output logic [15:0]                                     d2d_rtt_cycles,
    output logic                                            d2d_sync_locked,
    output logic                                            d2d_drift_alarm,
    // Link diagnostics & LTSSM history ring buffer
    input  logic                                            diag_retry_event,
    input  logic                                            diag_retrain_event,
    input  logic [3:0]                                      diag_hist_rd_idx,
    output VX_ucie_pkg::ucie_ltssm_state_e                  diag_hist_prev_state,
    output VX_ucie_pkg::ucie_ltssm_state_e                  diag_hist_next_state,
    output logic [63:0]                                     diag_hist_timestamp,
    output logic                                            diag_retry_storm_alert,
    output logic [7:0]                                      diag_health_score,
    output logic [63:0]                                     diag_summary_out
);
    import VX_ucie_pkg::*;

    localparam int PHYS_LANES = LOGICAL_LANES + SPARE_LANES;

    // -------------------------------------------------------------------------
    // Internal Interconnect Wires Across All 7 Extension Submodules
    // -------------------------------------------------------------------------
    logic [127:0]                      enc_parity_flat_w;
    ucie_fec_mode_e                    enc_active_mode_w;
    logic [31:0]                       enc_total_cnt_w;
    logic [31:0]                       enc_light_cnt_w;
    logic [31:0]                       enc_strong_cnt_w;
    logic [31:0]                       enc_inj_cnt_w;

    logic [NUM_INTERLEAVE-1:0][31:0]   dec_parity_corr_w;
    logic [NUM_INTERLEAVE-1:0]         dec_lane_det_w;
    logic [NUM_INTERLEAVE-1:0]         dec_lane_corr_w;
    logic [NUM_INTERLEAVE-1:0]         dec_lane_uncorr_w;
    logic [31:0]                       dec_decoded_cnt_w;
    logic [31:0]                       dec_corr_flit_cnt_w;
    logic [31:0]                       dec_uncorr_flit_cnt_w;

    logic [LOGICAL_LANES-1:0][7:0]     tx_logical_bytes_w;
    logic [LOGICAL_LANES-1:0][6:0]     lane_remap_idx_w;
    logic [PHYS_LANES-1:0]             lane_bad_mask_w;
    logic [SPARE_LANES-1:0]            spare_used_mask_w;
    logic                              lane_degraded_w;
    logic                              lane_exhausted_w;
    logic [2:0]                        bad_lane_cnt_w;
    logic [31:0]                       total_lane_errs_w;
    logic [31:0]                       remap_events_w;

    logic [1:0]                        bw_grant_id_w;
    logic [NUM_VCS-1:0][CNT_W-1:0]     bw_virt_credits_w;
    logic [NUM_VCS-1:0][31:0]          bw_grant_cnt_w;
    logic [NUM_VCS-1:0][31:0]          bw_throttle_cnt_w;
    logic                              bw_headroom_active_w;
    logic                              bw_starve_mit_w;

    logic                              auth_rx_fail_pulse_w;
    logic [63:0]                       auth_tx_nonce_cur_w;
    logic [63:0]                       auth_rx_nonce_exp_w;
    logic [31:0]                       auth_tx_cnt_w;
    logic [31:0]                       auth_rx_cnt_w;
    logic [31:0]                       auth_fail_cnt_w;

    logic [63:0]                       ts_local_w;
    logic signed [63:0]                ts_offset_w;
    logic [15:0]                       ts_rtt_last_w;
    logic [15:0]                       ts_rtt_min_w;
    logic [15:0]                       ts_rtt_max_w;
    logic [31:0]                       ts_sync_exch_cnt_w;
    logic [31:0]                       ts_drift_cnt_w;

    logic [4:0]                        diag_hist_cnt_w;
    logic [3:0]                        diag_hist_wr_ptr_w;
    logic [7:0]                        diag_tx_util_w;
    logic [7:0]                        diag_rx_util_w;
    logic [15:0]                       diag_win_retry_w;
    logic [31:0]                       diag_ltssm_trans_cnt_w;
    logic [31:0]                       diag_storm_cnt_w;

    // Map encoded 512-bit sub-flit bytes into the 64 logical TX lanes of the lane remapper
    always_comb begin
        for (int b = 0; b < LOGICAL_LANES; ++b) begin
            tx_logical_bytes_w[b] = fec_enc_data_out[b*8 +: 8];
        end
    end

    // -------------------------------------------------------------------------
    // 1. GF(2^8) Reed-Solomon FEC Encoder (512b Sub-Flit, 4-Way Interleaved)
    // -------------------------------------------------------------------------
    VX_ucie_rs_fec_enc #(
        .SUBFLIT_BITS   (SUBFLIT_BITS),
        .NUM_INTERLEAVE (NUM_INTERLEAVE),
        .PIPE_STAGE     (1'b1)
    ) u_rs_fec_enc (
        .clk             (clk),
        .reset           (reset),
        .in_valid        (fec_enc_valid),
        .in_ready        (fec_enc_ready),
        .data_in         (fec_enc_data_in),
        .fec_mode        (fec_mode),
        .err_inj_en      (fec_err_inj_en),
        .err_inj_lane    (fec_err_inj_lane),
        .err_inj_mask    (fec_err_inj_mask),
        .out_valid       (fec_enc_out_valid),
        .out_ready       (fec_enc_out_ready),
        .data_out        (fec_enc_data_out),
        .parity_out      (fec_encoded_parity),
        .parity_flat_out (enc_parity_flat_w),
        .active_mode_out (enc_active_mode_w),
        .encoded_cnt_out (enc_total_cnt_w),
        .light_cnt_out   (enc_light_cnt_w),
        .strong_cnt_out  (enc_strong_cnt_w),
        .inj_cnt_out     (enc_inj_cnt_w)
    );

    // -------------------------------------------------------------------------
    // 2. GF(2^8) Reed-Solomon FEC Decoder (Syndrome + PGZ/Chien/Forney)
    // -------------------------------------------------------------------------
    VX_ucie_rs_fec_dec #(
        .SUBFLIT_BITS   (SUBFLIT_BITS),
        .NUM_INTERLEAVE (NUM_INTERLEAVE),
        .PIPE_STAGE     (1'b1)
    ) u_rs_fec_dec (
        .clk                 (clk),
        .reset               (reset),
        .in_valid            (fec_dec_valid),
        .in_ready            (fec_dec_ready),
        .data_in             (fec_dec_data_in),
        .parity_in           (fec_dec_parity_in),
        .fec_mode            (fec_mode),
        .out_valid           (fec_dec_out_valid),
        .out_ready           (fec_dec_out_ready),
        .data_out            (fec_corrected_data),
        .parity_corr_out     (dec_parity_corr_w),
        .lane_err_detected   (dec_lane_det_w),
        .lane_err_corrected  (dec_lane_corr_w),
        .lane_uncorrectable  (dec_lane_uncorr_w),
        .uncorr_alert_out    (fec_uncorr_alert),
        .decoded_cnt_out     (dec_decoded_cnt_w),
        .corr_symbol_cnt_out (fec_corr_cnt),
        .corr_flit_cnt_out   (dec_corr_flit_cnt_w),
        .uncorr_flit_cnt_out (dec_uncorr_flit_cnt_w)
    );

    // -------------------------------------------------------------------------
    // 3. Per-Lane BER/Eye Monitor & 64+4 Spare-Lane Shift-Around Remapper
    // -------------------------------------------------------------------------
    VX_ucie_lane_repair #(
        .LOGICAL_LANES (LOGICAL_LANES),
        .SPARE_LANES   (SPARE_LANES),
        .BER_THRESH    (8),
        .EYE_MIN_MV    (12)
    ) u_lane_repair (
        .clk                  (clk),
        .reset                (reset),
        .ltssm_state          (ltssm_state),
        .sample_valid         (lane_sample_valid),
        .lane_err_pulse       (lane_err_pulse),
        .lane_eye_margin_mv   (lane_eye_margin_mv),
        .force_remap_req      (lane_force_remap),
        .clear_err_cnts       (lane_clear_errs),
        .tx_logical_bytes     (tx_logical_bytes_w),
        .tx_phys_bytes        (lane_tx_phys_bytes),
        .rx_phys_bytes        (lane_rx_phys_bytes),
        .rx_logical_bytes     (lane_rx_logical_bytes),
        .lane_remap_idx       (lane_remap_idx_w),
        .lane_bad_mask        (lane_bad_mask_w),
        .lane_health_mask     (lane_health_mask),
        .spare_used_mask      (spare_used_mask_w),
        .remap_active_out     (lane_remap_active),
        .degraded_mode_out    (lane_degraded_w),
        .repair_exhausted_out (lane_exhausted_w),
        .retrain_needed_out   (lane_retrain_needed),
        .bad_lane_count_out   (bad_lane_cnt_w),
        .total_lane_errs_out  (total_lane_errs_w),
        .remap_events_out     (remap_events_w)
    );

    // -------------------------------------------------------------------------
    // 4. Multi-Channel Coherent VC Credit Virtualizer & DRR Bandwidth Shaper
    // -------------------------------------------------------------------------
    VX_ucie_bw_shaper #(
        .NUM_VCS     (NUM_VCS),
        .CREDIT_INIT (CREDIT_INIT),
        .CNT_W       (CNT_W)
    ) u_bw_shaper (
        .clk                      (clk),
        .reset                    (reset),
        .link_up                  (link_up),
        .vc_req_valid             (bw_vc_req_valid),
        .vc_req_flit              (bw_vc_req_flit),
        .vc_req_ready             (bw_vc_req_ready),
        .phys_credits_avail       (bw_phys_credits),
        .vc_quantum               (bw_vc_quantum),
        .coh_headroom_reserve     (bw_coh_headroom_res),
        .starve_limit_cycles      (8'd16),
        .out_valid                (bw_out_valid),
        .out_ready                (bw_out_ready),
        .out_flit                 (bw_out_flit),
        .vc_grant_vec             (bw_vc_grant),
        .vc_grant_id              (bw_grant_id_w),
        .virt_credits_avail       (bw_virt_credits_w),
        .vc_grant_cnt_out         (bw_grant_cnt_w),
        .vc_throttle_cnt_out      (bw_throttle_cnt_w),
        .headroom_active_out      (bw_headroom_active_w),
        .starvation_mitigated_out (bw_starve_mit_w)
    );

    // -------------------------------------------------------------------------
    // 5. SipHash-2-4 64-bit Flit Authenticator & Anti-Replay Verifier
    // -------------------------------------------------------------------------
    VX_ucie_flit_auth #(
        .SUBFLIT_BITS (SUBFLIT_BITS),
        .PIPE_STAGE   (1'b1)
    ) u_flit_auth (
        .clk                 (clk),
        .reset               (reset),
        .auth_enable         (auth_enable),
        .auth_key            (auth_key),
        .nonce_reset         (auth_nonce_reset),
        .tx_valid            (auth_tx_valid),
        .tx_ready            (auth_tx_ready),
        .tx_data_in          (auth_tx_data_in),
        .tx_seq_in           (auth_tx_seq_in),
        .tx_out_valid        (auth_tx_out_valid),
        .tx_out_ready        (auth_tx_out_ready),
        .tx_data_out         (auth_tx_data_out),
        .tx_tag_out          (auth_tag_out),
        .tx_nonce_out        (auth_tx_nonce_out),
        .rx_valid            (auth_rx_valid),
        .rx_ready            (auth_rx_ready),
        .rx_data_in          (auth_rx_data_in),
        .rx_seq_in           (auth_rx_seq_in),
        .rx_tag_in           (auth_rx_tag_in),
        .rx_nonce_in         (auth_rx_nonce_in),
        .rx_out_valid        (auth_rx_out_valid),
        .rx_out_ready        (auth_rx_out_ready),
        .rx_data_out         (auth_rx_data_out),
        .rx_auth_pass_out    (auth_rx_pass_out),
        .rx_auth_fail_out    (auth_rx_fail_pulse_w),
        .tx_nonce_cur_out    (auth_tx_nonce_cur_w),
        .rx_nonce_exp_out    (auth_rx_nonce_exp_w),
        .tx_authed_cnt_out   (auth_tx_cnt_w),
        .rx_verified_cnt_out (auth_rx_cnt_w),
        .auth_fail_cnt_out   (auth_fail_cnt_w),
        .auth_fail_alert_out (auth_fail_alert)
    );

    // -------------------------------------------------------------------------
    // 6. Dual-Die Global Timestamp Synchronizer & RTT Calibrator
    // -------------------------------------------------------------------------
    VX_ucie_d2d_ts_sync #(
        .TS_W          (64),
        .SYNC_PERIOD   (64),
        .DRIFT_THRESH  (8),
        .RTT_AVG_SHIFT (2)
    ) u_d2d_ts_sync (
        .clk                 (clk),
        .reset               (reset),
        .die_id              (die_id),
        .link_up             (link_up),
        .sync_enable         (ts_sync_enable),
        .manual_ping_req     (ts_manual_ping),
        .sb_ping_tx_valid    (sb_ping_tx_valid),
        .sb_ping_tx_ready    (sb_ping_tx_ready),
        .sb_ping_tx_ts       (sb_ping_tx_ts),
        .sb_ping_is_pong     (sb_ping_is_pong),
        .sb_ping_rx_valid    (sb_ping_rx_valid),
        .sb_ping_rx_ts       (sb_ping_rx_ts),
        .sb_ping_rx_is_pong  (sb_ping_rx_is_pong),
        .local_ts_out        (ts_local_w),
        .sync_ts_out         (d2d_sync_ts_out),
        .offset_comp_out     (ts_offset_w),
        .rtt_last_cycles_out (ts_rtt_last_w),
        .rtt_avg_cycles_out  (d2d_rtt_cycles),
        .rtt_min_cycles_out  (ts_rtt_min_w),
        .rtt_max_cycles_out  (ts_rtt_max_w),
        .sync_locked_out     (d2d_sync_locked),
        .drift_alarm_out     (d2d_drift_alarm),
        .sync_exch_cnt_out   (ts_sync_exch_cnt_w),
        .drift_alarm_cnt_out (ts_drift_cnt_w)
    );

    // -------------------------------------------------------------------------
    // 7. Link Diagnostics, 16-Entry LTSSM History Ring & Health Scorer
    // -------------------------------------------------------------------------
    logic tx_activity_w;
    logic rx_activity_w;
    logic fec_corr_evt_w;
    logic fec_uncorr_evt_w;
    logic eff_retrain_evt_w;
    logic [63:0] raw_diag_summary_w;
    logic [7:0]  integrity_flags_w;
    logic [1:0]  tx_subflit_phase_q;
    logic [1:0]  rx_subflit_phase_q;
    logic [31:0] flit_256b_tx_cnt_q;
    logic [31:0] flit_256b_rx_cnt_q;
    logic [31:0] tx_crc32_acc_q;
    logic [31:0] rx_crc32_acc_q;

    assign tx_activity_w     = (fec_enc_out_valid && fec_enc_out_ready) ||
                               (bw_out_valid && bw_out_ready) ||
                               (auth_tx_out_valid && auth_tx_out_ready);
    assign rx_activity_w     = (fec_dec_out_valid && fec_dec_out_ready) ||
                               (auth_rx_out_valid && auth_rx_out_ready);
    assign fec_corr_evt_w    = fec_dec_out_valid && (|dec_lane_corr_w);
    assign fec_uncorr_evt_w  = fec_uncorr_alert;
    assign eff_retrain_evt_w = diag_retrain_event || lane_retrain_needed;

    always_ff @(posedge clk) begin
        if (reset) begin
            tx_subflit_phase_q <= 2'd0;
            rx_subflit_phase_q <= 2'd0;
            flit_256b_tx_cnt_q <= 32'd0;
            flit_256b_rx_cnt_q <= 32'd0;
            tx_crc32_acc_q     <= 32'hFFFF_FFFF;
            rx_crc32_acc_q     <= 32'hFFFF_FFFF;
        end else begin
            if (fec_enc_out_valid && fec_enc_out_ready) begin
                tx_crc32_acc_q <= tx_crc32_acc_q ^ ucie_crc32_512b(fec_enc_data_out);
                if (tx_subflit_phase_q == 2'd3) begin
                    tx_subflit_phase_q <= 2'd0;
                    flit_256b_tx_cnt_q <= flit_256b_tx_cnt_q + 32'd1;
                end else begin
                    tx_subflit_phase_q <= tx_subflit_phase_q + 2'd1;
                end
            end
            if (fec_dec_out_valid && fec_dec_out_ready) begin
                rx_crc32_acc_q <= rx_crc32_acc_q ^ ucie_crc32_512b(fec_corrected_data);
                if (rx_subflit_phase_q == 2'd3) begin
                    rx_subflit_phase_q <= 2'd0;
                    flit_256b_rx_cnt_q <= flit_256b_rx_cnt_q + 32'd1;
                end else begin
                    rx_subflit_phase_q <= rx_subflit_phase_q + 2'd1;
                end
            end
        end
    end

    VX_ucie_link_diag_mon #(
        .HIST_DEPTH      (16),
        .WINDOW_CYCLES   (64),
        .RETRY_STORM_LIM (4)
    ) u_link_diag_mon (
        .clk                    (clk),
        .reset                  (reset),
        .sync_ts_in             (d2d_sync_ts_out),
        .ltssm_state            (ltssm_state),
        .link_up                (link_up),
        .tx_flit_fire           (tx_activity_w),
        .rx_flit_fire           (rx_activity_w),
        .retry_event            (diag_retry_event),
        .retrain_event          (eff_retrain_evt_w),
        .fec_corr_event         (fec_corr_evt_w),
        .fec_uncorr_event       (fec_uncorr_evt_w),
        .auth_fail_event        (auth_rx_fail_pulse_w),
        .lane_degraded          (lane_degraded_w),
        .hist_rd_idx            (diag_hist_rd_idx),
        .hist_rd_prev_state     (diag_hist_prev_state),
        .hist_rd_next_state     (diag_hist_next_state),
        .hist_rd_timestamp      (diag_hist_timestamp),
        .hist_count_out         (diag_hist_cnt_w),
        .hist_wr_ptr_out        (diag_hist_wr_ptr_w),
        .tx_util_pct_out        (diag_tx_util_w),
        .rx_util_pct_out        (diag_rx_util_w),
        .window_retry_cnt_out   (diag_win_retry_w),
        .retry_storm_alert_out  (diag_retry_storm_alert),
        .link_health_score_out  (diag_health_score),
        .ltssm_trans_cnt_out    (diag_ltssm_trans_cnt_w),
        .retry_storm_cnt_out    (diag_storm_cnt_w),
        .diag_summary_out       (raw_diag_summary_w)
    );

    // Cross-module integrity rollup registers & adaptive health flags
    logic        prev_sync_locked_q;
    logic        prev_remap_active_q;
    logic [31:0] adv_ext_epoch_cnt_q;
    logic [31:0] cross_fault_cnt_q;
    logic [31:0] fec_with_degraded_cnt_q;
    logic [7:0]  last_fec_mode_hist_q;
    logic [3:0]  vc_grant_sticky_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_sync_locked_q      <= 1'b0;
            prev_remap_active_q     <= 1'b0;
            adv_ext_epoch_cnt_q     <= 32'd0;
            cross_fault_cnt_q       <= 32'd0;
            fec_with_degraded_cnt_q <= 32'd0;
            last_fec_mode_hist_q    <= 8'd0;
            vc_grant_sticky_q       <= 4'd0;
        end else begin
            prev_sync_locked_q   <= d2d_sync_locked;
            prev_remap_active_q  <= lane_remap_active;
            last_fec_mode_hist_q <= {last_fec_mode_hist_q[5:0], fec_mode};
            if (bw_out_valid && bw_out_ready) begin
                vc_grant_sticky_q <= vc_grant_sticky_q | bw_vc_grant;
            end

            if ((d2d_sync_locked && !prev_sync_locked_q) ||
                (lane_remap_active && !prev_remap_active_q)) begin
                adv_ext_epoch_cnt_q <= adv_ext_epoch_cnt_q + 32'd1;
            end
            if (fec_uncorr_evt_w || auth_rx_fail_pulse_w || d2d_drift_alarm || lane_exhausted_w) begin
                cross_fault_cnt_q <= cross_fault_cnt_q + 32'd1;
            end
            if (fec_corr_evt_w && lane_degraded_w) begin
                fec_with_degraded_cnt_q <= fec_with_degraded_cnt_q + 32'd1;
            end
        end
    end

    assign integrity_flags_w = {
        fec_uncorr_alert,
        auth_fail_alert,
        d2d_drift_alarm,
        lane_exhausted_w,
        lane_remap_active,
        d2d_sync_locked,
        bw_headroom_active_w,
        bw_starve_mit_w
    };

    // Fold live cross-module integrity flags into upper reserved bits while preserving
    // health_score[63:56], tx_util[55:48], rx_util[47:40], ltssm_state[39:36], flags, retry & trans_cnt
    assign diag_summary_out = {
        raw_diag_summary_w[63:32],
        (raw_diag_summary_w[31:24] | integrity_flags_w),
        raw_diag_summary_w[23:0]
    };

    // Mark diagnostic/secondary internal telemetry wires as consumed for lint cleanliness
    `UNUSED_VAR (enc_parity_flat_w)
    `UNUSED_VAR (enc_active_mode_w)
    `UNUSED_VAR (enc_total_cnt_w)
    `UNUSED_VAR (enc_light_cnt_w)
    `UNUSED_VAR (enc_strong_cnt_w)
    `UNUSED_VAR (enc_inj_cnt_w)
    `UNUSED_VAR (dec_parity_corr_w)
    `UNUSED_VAR (dec_lane_det_w)
    `UNUSED_VAR (dec_lane_uncorr_w)
    `UNUSED_VAR (dec_decoded_cnt_w)
    `UNUSED_VAR (dec_corr_flit_cnt_w)
    `UNUSED_VAR (dec_uncorr_flit_cnt_w)
    `UNUSED_VAR (lane_remap_idx_w)
    `UNUSED_VAR (lane_bad_mask_w)
    `UNUSED_VAR (spare_used_mask_w)
    `UNUSED_VAR (bad_lane_cnt_w)
    `UNUSED_VAR (total_lane_errs_w)
    `UNUSED_VAR (remap_events_w)
    `UNUSED_VAR (bw_grant_id_w)
    `UNUSED_VAR (bw_virt_credits_w)
    `UNUSED_VAR (bw_grant_cnt_w)
    `UNUSED_VAR (bw_throttle_cnt_w)
    `UNUSED_VAR (auth_tx_nonce_cur_w)
    `UNUSED_VAR (auth_rx_nonce_exp_w)
    `UNUSED_VAR (auth_tx_cnt_w)
    `UNUSED_VAR (auth_rx_cnt_w)
    `UNUSED_VAR (auth_fail_cnt_w)
    `UNUSED_VAR (ts_local_w)
    `UNUSED_VAR (ts_offset_w)
    `UNUSED_VAR (ts_rtt_last_w)
    `UNUSED_VAR (ts_rtt_min_w)
    `UNUSED_VAR (ts_rtt_max_w)
    `UNUSED_VAR (ts_sync_exch_cnt_w)
    `UNUSED_VAR (ts_drift_cnt_w)
    `UNUSED_VAR (diag_hist_cnt_w)
    `UNUSED_VAR (diag_hist_wr_ptr_w)
    `UNUSED_VAR (diag_tx_util_w)
    `UNUSED_VAR (diag_rx_util_w)
    `UNUSED_VAR (diag_win_retry_w)
    `UNUSED_VAR (diag_ltssm_trans_cnt_w)
    `UNUSED_VAR (diag_storm_cnt_w)
    `UNUSED_VAR (adv_ext_epoch_cnt_q)
    `UNUSED_VAR (cross_fault_cnt_q)
    `UNUSED_VAR (last_fec_mode_hist_q)
    `UNUSED_VAR (flit_256b_tx_cnt_q)
    `UNUSED_VAR (flit_256b_rx_cnt_q)
    `UNUSED_VAR (tx_crc32_acc_q)
    `UNUSED_VAR (rx_crc32_acc_q)
    `UNUSED_VAR (fec_with_degraded_cnt_q)
    `UNUSED_VAR (vc_grant_sticky_q)

endmodule
