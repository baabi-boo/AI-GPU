// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_d2d_top #(
    parameter int RETRY_ENTRIES = VX_ucie_pkg::UCIE_SIM_RETRY_ENTRIES,
    parameter int CREDIT_INIT   = VX_ucie_pkg::UCIE_CREDIT_INIT
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              die_id,
    input  logic                              link_enable,
    input  logic                              retrain_req,
    input  logic                              pm_l1_req,
    input  logic                              pm_l2_req,
    input  VX_ucie_pkg::ucie_fec_mode_e       fec_mode,
    // FDI TX/RX (coherent flit slots)
    input  VX_ucie_pkg::ucie_fdi_flit_t       fdi_tx_in,
    output logic                              fdi_tx_ready,
    output VX_ucie_pkg::ucie_fdi_flit_t       fdi_rx_out,
    input  logic                              fdi_rx_ready,
    // RDI PHY-facing TX/RX (wire loopback / cross-die channel)
    output VX_ucie_pkg::ucie_rdi_flit_t       rdi_tx_out,
    input  logic                              rdi_tx_ready,
    input  VX_ucie_pkg::ucie_rdi_flit_t       rdi_rx_in,
    output logic                              rdi_rx_ready,
    // Sideband training channel
    output VX_ucie_pkg::ucie_sb_pkt_t         sb_tx_out,
    input  VX_ucie_pkg::ucie_sb_pkt_t         sb_rx_in,
    // Fault injection & link status/telemetry
    input  logic                              crc_err_inj_en,
    output VX_ucie_pkg::ucie_link_status_t    link_status_out,
    output VX_ucie_pkg::ucie_perf_cnt_t       perf_cnt_out
);
    import VX_ucie_pkg::*;

    // LTSSM & sideband control signals
    ucie_ltssm_state_e ltssm_state_w;
    logic              link_up_w;
    logic              retrain_active_w;
    logic              fatal_link_err_w;
    logic              lfsr_sync_pulse_w;
    logic              credit_reset_pulse_w;
    logic              tx_train_idle_en_w;
    logic [31:0]       retrain_events_w;

    logic              sb_tx_req_valid_w;
    logic              sb_tx_req_ready_w;
    ucie_sb_msg_e      sb_tx_req_msg_w;
    logic [15:0]       sb_tx_req_param_w;
    logic [3:0]        sb_tx_req_lane_mask_w;
    logic              sb_rx_evt_valid_w;
    ucie_sb_msg_e      sb_rx_evt_msg_w;
    logic [15:0]       sb_rx_evt_param_w;
    logic [3:0]        sb_rx_evt_lane_mask_w;
    ucie_fec_mode_e    sb_rx_evt_fec_mode_w;
    logic              sb_rx_clk_req_seen_w;
    logic              sb_rx_clk_ack_seen_w;
    logic              sb_rx_param_exch_seen_w;
    logic              sb_rx_l1_entry_seen_w;
    logic              sb_rx_l2_entry_seen_w;
    logic              sb_rx_wake_req_seen_w;
    logic              sb_rx_retrain_req_seen_w;
    logic              sb_timeout_err_w;
    logic              sb_clear_sticky_w;

    // Deskew & RDI signals
    ucie_rdi_flit_t    deskew_rx_w;
    logic              deskew_rx_ready_w;
    logic              deskew_locked_w;
    logic [3:0]        lane_group_aligned_w;
    logic [3:0]        measured_skew_w;
    logic              elastic_overflow_w;
    logic              elastic_underflow_w;

    // FDI <-> Framer / Deframer <-> CRC <-> Replay / ACK-NAK <-> RDI signals
    logic              framer_slot_valid_w;
    logic              framer_slot_ready_w;
    ucie_fdi_flit_t    framer_slot_w;
    ucie_proto_e       framer_proto_w;

    logic              deframer_slot_valid_w;
    logic              deframer_slot_ready_w;
    ucie_fdi_flit_t    deframer_slot_w;

    logic [UCIE_CREDIT_VCS-1:0][3:0] rx_cred_ret_vec_w;
    logic                            rx_cred_ret_valid_w;
    logic [UCIE_CREDIT_VCS-1:0][3:0] tx_hdr_cred_ret_vec_w;
    logic                            tx_hdr_cred_ret_ack_w;
    logic                            credit_ret_urgent_w;

    logic [UCIE_CREDIT_VCS-1:0][UCIE_CREDIT_CNT_W-1:0] tx_credits_avail_w;
    logic [31:0]       credit_stalls_w;
    logic [31:0]       fdi_tx_slots_w;
    logic [31:0]       fdi_rx_slots_w;

    logic [UCIE_SEQ_W-1:0] tx_next_seq_w;
    logic [UCIE_SEQ_W-1:0] tx_ack_seq_w;
    logic [UCIE_SEQ_W-1:0] rx_exp_seq_w;
    logic [UCIE_SEQ_W-1:0] local_ack_seq_w;
    logic                  piggy_ack_valid_w;
    logic                  piggy_ack_consumed_w;
    logic                  ctrl_flit_valid_w;
    logic                  ctrl_flit_ready_w;
    logic                  ctrl_flit_is_nak_w;
    logic [UCIE_SEQ_W-1:0] ctrl_flit_seq_w;

    logic              framed_valid_w;
    logic              framed_ready_w;
    ucie_flit_256b_t   framed_flit_w;
    logic              framed_is_data_w;
    logic [31:0]       flits_framed_w;

    logic              crc_tx_valid_w;
    logic              crc_tx_ready_w;
    ucie_flit_256b_t   crc_tx_flit_w;
    logic [UCIE_CRC16_W-1:0] nc_crc16_w;
    logic [UCIE_CRC32_W-1:0] nc_crc32_w;
    logic [31:0]       crc_gen_cnt_w;
    logic [31:0]       err_inj_cnt_w;

    logic              replay_push_valid_w;
    logic              replay_push_ready_w;
    logic              replay_tx_valid_w;
    logic              replay_tx_ready_w;
    ucie_flit_256b_t   replay_tx_flit_w;
    logic              replay_active_w;
    logic [7:0]        retry_occ_w;
    logic              retry_buf_full_w;
    logic              retrain_escalate_w;
    logic [31:0]       replay_events_w;
    logic [31:0]       tx_retries_w;

    logic              peer_ack_valid_w;
    logic [UCIE_SEQ_W-1:0] peer_ack_seq_w;
    logic              peer_nak_valid_w;
    logic [UCIE_SEQ_W-1:0] peer_nak_seq_w;
    logic              replay_timeout_pulse_w;
    logic              tx_inflight_nonempty_w;

    logic              rdi_tx_mux_valid_w;
    logic              rdi_tx_mux_ready_w;
    ucie_flit_256b_t   rdi_tx_mux_flit_w;

    logic              rdi_rx_flit_valid_w;
    logic              rdi_rx_flit_ready_w;
    ucie_flit_256b_t   rdi_rx_flit_w;
    logic [31:0]       rdi_tx_subflits_w;
    logic [31:0]       rdi_rx_subflits_w;

    logic              crc_rx_valid_w;
    logic              crc_rx_ready_w;
    ucie_flit_256b_t   crc_rx_flit_w;
    logic              rx_hdr_crc_err_w;
    logic              rx_pay_crc_err_w;
    logic              rx_crc_err_any_w;
    logic [UCIE_CRC16_W-1:0] nc_rx_syn_w;
    logic [UCIE_CRC32_W-1:0] nc_rx_c32_w;
    logic [31:0]       crc_pass_cnt_w;
    logic [31:0]       crc_chk_err_cnt_w;

    logic              rx_accept_valid_w;
    logic              rx_accept_ready_w;
    ucie_flit_256b_t   rx_accept_flit_w;
    logic              crc_err_latched_w;
    logic [31:0]       rx_crc_errors_w;
    logic [31:0]       ack_count_w;
    logic [31:0]       nak_sent_w;
    logic [31:0]       nak_recv_w;
    logic [31:0]       flits_deframed_w;
    logic [31:0]       slots_unpacked_w;

    logic              link_reset_w;
    assign link_reset_w = credit_reset_pulse_w || retrain_active_w;
    assign tx_inflight_nonempty_w = (retry_occ_w != 8'd0);

    // 1. Sideband controller
    VX_ucie_sb_ctrl u_sb_ctrl (
        .clk                   (clk),
        .reset                 (reset),
        .die_id                (die_id),
        .local_fec_mode        (fec_mode),
        .tx_req_valid          (sb_tx_req_valid_w),
        .tx_req_ready          (sb_tx_req_ready_w),
        .tx_req_msg            (sb_tx_req_msg_w),
        .tx_req_param          (sb_tx_req_param_w),
        .tx_req_lane_mask      (sb_tx_req_lane_mask_w),
        .rx_evt_valid          (sb_rx_evt_valid_w),
        .rx_evt_msg            (sb_rx_evt_msg_w),
        .rx_evt_param          (sb_rx_evt_param_w),
        .rx_evt_lane_mask      (sb_rx_evt_lane_mask_w),
        .rx_evt_fec_mode       (sb_rx_evt_fec_mode_w),
        .rx_clk_req_seen       (sb_rx_clk_req_seen_w),
        .rx_clk_ack_seen       (sb_rx_clk_ack_seen_w),
        .rx_param_exch_seen    (sb_rx_param_exch_seen_w),
        .rx_l1_entry_seen      (sb_rx_l1_entry_seen_w),
        .rx_l2_entry_seen      (sb_rx_l2_entry_seen_w),
        .rx_wake_req_seen      (sb_rx_wake_req_seen_w),
        .rx_retrain_req_seen   (sb_rx_retrain_req_seen_w),
        .sb_timeout_err        (sb_timeout_err_w),
        .clear_sticky_events   (sb_clear_sticky_w),
        .sb_tx_out             (sb_tx_out),
        .sb_rx_in              (sb_rx_in)
    );
    `UNUSED_VAR (sb_rx_evt_lane_mask_w[3:1])
    `UNUSED_VAR (sb_rx_evt_fec_mode_w)

    // 2. LTSSM FSM
    VX_ucie_ltssm_fsm u_ltssm_fsm (
        .clk                    (clk),
        .reset                  (reset),
        .die_id                 (die_id),
        .link_enable            (link_enable),
        .retrain_req            (retrain_req),
        .retrain_escalate       (retrain_escalate_w),
        .pm_l1_req              (pm_l1_req),
        .pm_l2_req              (pm_l2_req),
        .fatal_crc_err          (1'b0),
        .deskew_locked          (deskew_locked_w),
        .fec_mode               (fec_mode),
        .sb_tx_req_valid        (sb_tx_req_valid_w),
        .sb_tx_req_ready        (sb_tx_req_ready_w),
        .sb_tx_req_msg          (sb_tx_req_msg_w),
        .sb_tx_req_param        (sb_tx_req_param_w),
        .sb_tx_req_lane_mask    (sb_tx_req_lane_mask_w),
        .sb_rx_clk_req_seen     (sb_rx_clk_req_seen_w),
        .sb_rx_clk_ack_seen     (sb_rx_clk_ack_seen_w),
        .sb_rx_param_exch_seen  (sb_rx_param_exch_seen_w),
        .sb_rx_l1_entry_seen    (sb_rx_l1_entry_seen_w),
        .sb_rx_l2_entry_seen    (sb_rx_l2_entry_seen_w),
        .sb_rx_wake_req_seen    (sb_rx_wake_req_seen_w),
        .sb_rx_retrain_req_seen (sb_rx_retrain_req_seen_w),
        .sb_timeout_err         (sb_timeout_err_w),
        .sb_clear_sticky        (sb_clear_sticky_w),
        .ltssm_state            (ltssm_state_w),
        .link_up                (link_up_w),
        .retrain_active         (retrain_active_w),
        .fatal_link_err         (fatal_link_err_w),
        .lfsr_sync_pulse        (lfsr_sync_pulse_w),
        .credit_reset_pulse     (credit_reset_pulse_w),
        .tx_train_idle_en       (tx_train_idle_en_w),
        .retrain_events_out     (retrain_events_w)
    );

    // 3. FDI adapter + Credit Manager
    VX_ucie_fdi_adapter #(
        .NUM_VCS     (UCIE_CREDIT_VCS),
        .CREDIT_INIT (CREDIT_INIT)
    ) u_fdi_adapter (
        .clk                  (clk),
        .reset                (reset),
        .link_up              (link_up_w),
        .credit_reset         (link_reset_w),
        .active_proto         (UCIE_PROTO_CXL_CACHE),
        .fdi_tx_in            (fdi_tx_in),
        .fdi_tx_ready         (fdi_tx_ready),
        .fdi_rx_out           (fdi_rx_out),
        .fdi_rx_ready         (fdi_rx_ready),
        .framer_slot_valid    (framer_slot_valid_w),
        .framer_slot_ready    (framer_slot_ready_w),
        .framer_slot_out      (framer_slot_w),
        .framer_proto_out     (framer_proto_w),
        .deframer_slot_valid  (deframer_slot_valid_w),
        .deframer_slot_ready  (deframer_slot_ready_w),
        .deframer_slot_in     (deframer_slot_w),
        .rx_cred_ret_valid    (rx_cred_ret_valid_w),
        .rx_cred_ret_vec      (rx_cred_ret_vec_w),
        .tx_hdr_cred_ret_ack  (tx_hdr_cred_ret_ack_w),
        .tx_hdr_cred_ret_vec  (tx_hdr_cred_ret_vec_w),
        .credit_ret_urgent    (credit_ret_urgent_w),
        .tx_credits_avail     (tx_credits_avail_w),
        .credit_stalls_out    (credit_stalls_w),
        .fdi_tx_slots_out     (fdi_tx_slots_w),
        .fdi_rx_slots_out     (fdi_rx_slots_w)
    );
    // 4. 256B Flit Framer
    VX_ucie_flit_framer u_flit_framer (
        .clk                (clk),
        .reset              (reset),
        .link_up            (link_up_w),
        .link_reset         (link_reset_w),
        .slot_valid         (framer_slot_valid_w),
        .slot_ready         (framer_slot_ready_w),
        .slot_in            (framer_slot_w),
        .proto_in           (framer_proto_w),
        .next_seq_num       (tx_next_seq_w),
        .local_ack_seq      (local_ack_seq_w),
        .piggy_ack_valid    (piggy_ack_valid_w),
        .piggy_ack_consumed (piggy_ack_consumed_w),
        .hdr_cred_ret_vec   (tx_hdr_cred_ret_vec_w),
        .hdr_cred_ret_ack   (tx_hdr_cred_ret_ack_w),
        .ctrl_flit_valid    (ctrl_flit_valid_w),
        .ctrl_flit_ready    (ctrl_flit_ready_w),
        .ctrl_flit_is_nak   (ctrl_flit_is_nak_w),
        .ctrl_flit_seq      (ctrl_flit_seq_w),
        .credit_ret_urgent  (credit_ret_urgent_w),
        .flit_out_valid     (framed_valid_w),
        .flit_out_ready     (framed_ready_w),
        .flit_out           (framed_flit_w),
        .flit_is_data_out   (framed_is_data_w),
        .flits_framed_out   (flits_framed_w)
    );

    // 5. TX CRC-16 + CRC-32C Generator (combinational stage before replay buffer)
    // Wait: if crc_err_inj_en is asserted on initial TX, replay buffer stores the
    // CLEAN flit or the injected flit?
    // CRITICAL! If replay buffer stored the CORRUPTED flit, then replaying it on NAK
    // would replay the SAME corrupted CRC forever until max retries!
    // Instead, the replay buffer MUST store the CLEAN CRC-protected flit, and
    // `crc_err_inj_en` should inject on the RDI wire path (only when not replaying,
    // or controlled by crc_err_inj_en on fresh TX)!
    // Let's check: if `VX_ucie_crc_gen` runs BEFORE `VX_ucie_replay_buf` with `crc_err_inj_en = 1'b0`,
    // then `VX_ucie_replay_buf` stores the CLEAN flit with valid `hdr_crc16` and `trailer_crc32`!
    // Wait — what if we instantiate `VX_ucie_crc_gen` on the path AFTER framing with `PIPE_STAGE=0`
    // and `crc_err_inj_en = crc_err_inj_en && !replay_active_w` on the wire mux, OR pass clean
    // flit into replay buffer and flip bit on the RDI TX mux when `crc_err_inj_en && !replay_active_w`?
    // Better yet: run `VX_ucie_crc_gen` (`PIPE_STAGE=0`) right BEFORE `replay_buf` for clean CRCs,
    // AND apply `crc_err_inj_en && !replay_active_w` on the wire output of `rdi_tx_mux_flit_w`!
    // Wait: let's pass `crc_err_inj_en` into `VX_ucie_crc_gen` ONLY if we also want `err_inj_cnt_w` counted,
    // OR let `VX_ucie_crc_gen` sit at the TX mux output?
    // Think! If `VX_ucie_crc_gen` sits BEFORE `replay_buf`, `replay_buf` gets valid `hdr_crc16` and `trailer_crc32`
    // and we flip `rdi_tx_mux_flit_w.slots[0][0] ^= (crc_err_inj_en && !replay_active_w && |rdi_tx_mux_flit_w.hdr.slot_valid_mask)`
    // at the TX mux! That way:
    // 1) `crc_err_inj_en` corrupts the wire flit during initial transmission (so RX `VX_ucie_crc_chk` catches it and sends NAK!).
    // 2) `VX_ucie_replay_buf` has the CLEAN original flit, so on Go-Back-N replay (or once `crc_err_inj_en` drops) the replayed flit has a VALID CRC and succeeds!
    // Let's also wire `crc_err_inj_en` to `VX_ucie_crc_gen`'s `crc_err_inj_en`? No, if `VX_ucie_crc_gen` corrupted the stored flit inside `replay_buf`, replay would fail forever!
    // Keeping clean CRC in `replay_buf` and applying `crc_err_inj_en` at the TX wire mux (gated by `!replay_active_w`) is the textbook hardware design!

    VX_ucie_crc_gen #(
        .PIPE_STAGE (1'b0)
    ) u_crc_gen (
        .clk              (clk),
        .reset            (reset),
        .in_valid         (framed_valid_w),
        .in_ready         (framed_ready_w),
        .flit_in          (framed_flit_w),
        .fec_mode         (fec_mode),
        .crc_err_inj_en   (1'b0),
        .crc_err_inj_hdr  (1'b0),
        .crc_err_inj_mask (32'd0),
        .out_valid        (crc_tx_valid_w),
        .out_ready        (crc_tx_ready_w),
        .flit_out         (crc_tx_flit_w),
        .crc16_out        (nc_crc16_w),
        .crc32_out        (nc_crc32_w),
        .crc_gen_cnt      (crc_gen_cnt_w),
        .err_inj_cnt      (err_inj_cnt_w)
    );
    `UNUSED_VAR (nc_crc16_w)
    `UNUSED_VAR (nc_crc32_w)
    `UNUSED_VAR (crc_gen_cnt_w)
    `UNUSED_VAR (err_inj_cnt_w)

    // 6. Go-Back-N Replay Buffer
    assign replay_push_valid_w = crc_tx_valid_w && framed_is_data_w && !replay_tx_valid_w && rdi_tx_mux_ready_w;

    VX_ucie_replay_buf #(
        .RETRY_ENTRIES (RETRY_ENTRIES)
    ) u_replay_buf (
        .clk                  (clk),
        .reset                (reset),
        .link_reset           (link_reset_w),
        .push_valid           (replay_push_valid_w),
        .push_ready           (replay_push_ready_w),
        .push_flit            (crc_tx_flit_w),
        .rx_ack_valid         (peer_ack_valid_w),
        .rx_ack_seq           (peer_ack_seq_w),
        .rx_nak_valid         (peer_nak_valid_w),
        .rx_nak_seq           (peer_nak_seq_w),
        .replay_timeout_pulse (replay_timeout_pulse_w),
        .replay_valid         (replay_tx_valid_w),
        .replay_ready         (replay_tx_ready_w),
        .replay_flit          (replay_tx_flit_w),
        .replay_active        (replay_active_w),
        .tx_next_seq          (tx_next_seq_w),
        .tx_ack_seq           (tx_ack_seq_w),
        .occupancy_out        (retry_occ_w),
        .buffer_full          (retry_buf_full_w),
        .retrain_escalate     (retrain_escalate_w),
        .replay_events_out    (replay_events_w),
        .tx_retries_out       (tx_retries_w)
    );
    `UNUSED_VAR (retry_buf_full_w)

    // TX Mux: replay stream has priority over fresh data/control flits;
    // fresh data flit must handshake both replay_buf push AND RDI TX acceptance.
    logic fresh_ctrl_valid_w;
    logic fresh_data_valid_w;
    assign fresh_ctrl_valid_w = crc_tx_valid_w && !framed_is_data_w;
    assign fresh_data_valid_w = crc_tx_valid_w && framed_is_data_w;

    always_comb begin
        rdi_tx_mux_valid_w = 1'b0;
        rdi_tx_mux_flit_w  = '0;
        replay_tx_ready_w  = 1'b0;
        crc_tx_ready_w     = 1'b0;

        if (replay_tx_valid_w) begin
            rdi_tx_mux_valid_w = 1'b1;
            rdi_tx_mux_flit_w  = replay_tx_flit_w;
            replay_tx_ready_w  = rdi_tx_mux_ready_w;
        end else if (fresh_ctrl_valid_w) begin
            rdi_tx_mux_valid_w = 1'b1;
            rdi_tx_mux_flit_w  = crc_tx_flit_w;
            crc_tx_ready_w     = rdi_tx_mux_ready_w;
        end else if (fresh_data_valid_w) begin
            rdi_tx_mux_valid_w = replay_push_ready_w;
            rdi_tx_mux_flit_w  = crc_tx_flit_w;
            // Optional fault injection on fresh data wire transmission
            if (crc_err_inj_en && (|crc_tx_flit_w.hdr.slot_valid_mask)) begin
                rdi_tx_mux_flit_w.slots[0][0] = !crc_tx_flit_w.slots[0][0];
            end
            crc_tx_ready_w     = replay_push_ready_w && rdi_tx_mux_ready_w;
        end
    end

    // 7. Lane Deskew on RX PHY boundary
    VX_ucie_lane_deskew u_lane_deskew (
        .clk                  (clk),
        .reset                (reset),
        .link_enable          (link_enable),
        .retrain_reset        (link_reset_w),
        .phy_rx_in            (rdi_rx_in),
        .phy_rx_ready         (rdi_rx_ready),
        .deskew_rx_out        (deskew_rx_w),
        .deskew_rx_ready      (deskew_rx_ready_w),
        .deskew_locked        (deskew_locked_w),
        .lane_group_aligned   (lane_group_aligned_w),
        .measured_skew_cycles (measured_skew_w),
        .elastic_overflow     (elastic_overflow_w),
        .elastic_underflow    (elastic_underflow_w)
    );
    `UNUSED_VAR (lane_group_aligned_w)
    `UNUSED_VAR (measured_skew_w)
    `UNUSED_VAR (elastic_overflow_w)
    `UNUSED_VAR (elastic_underflow_w)

    // 8. RDI Adapter (contains VX_ucie_scrambler)
    VX_ucie_rdi_adapter u_rdi_adapter (
        .clk                 (clk),
        .reset               (reset),
        .link_reset          (link_reset_w),
        .link_up             (link_up_w),
        .tx_train_idle_en    (tx_train_idle_en_w),
        .scramble_en         (1'b1),
        .lfsr_sync           (lfsr_sync_pulse_w),
        .tx_flit_valid       (rdi_tx_mux_valid_w),
        .tx_flit_ready       (rdi_tx_mux_ready_w),
        .tx_flit_in          (rdi_tx_mux_flit_w),
        .rx_flit_valid       (rdi_rx_flit_valid_w),
        .rx_flit_ready       (rdi_rx_flit_ready_w),
        .rx_flit_out         (rdi_rx_flit_w),
        .rdi_tx_out          (rdi_tx_out),
        .rdi_tx_ready        (rdi_tx_ready),
        .rdi_rx_in           (deskew_rx_w),
        .rdi_rx_ready        (deskew_rx_ready_w),
        .rdi_tx_subflits_out (rdi_tx_subflits_w),
        .rdi_rx_subflits_out (rdi_rx_subflits_w)
    );
    `UNUSED_VAR (rdi_tx_subflits_w)
    `UNUSED_VAR (rdi_rx_subflits_w)

    // 9. RX CRC-16 + CRC-32C Checker
    VX_ucie_crc_chk #(
        .PIPE_STAGE (1'b1)
    ) u_crc_chk (
        .clk               (clk),
        .reset             (reset),
        .in_valid          (rdi_rx_flit_valid_w),
        .in_ready          (rdi_rx_flit_ready_w),
        .flit_in           (rdi_rx_flit_w),
        .fec_mode          (fec_mode),
        .out_valid         (crc_rx_valid_w),
        .out_ready         (crc_rx_ready_w),
        .flit_out          (crc_rx_flit_w),
        .hdr_crc_err       (rx_hdr_crc_err_w),
        .payload_crc_err   (rx_pay_crc_err_w),
        .crc_err_any       (rx_crc_err_any_w),
        .last_hdr_syndrome (nc_rx_syn_w),
        .last_crc32_calc   (nc_rx_c32_w),
        .crc_pass_cnt      (crc_pass_cnt_w),
        .crc_err_cnt       (crc_chk_err_cnt_w)
    );
    `UNUSED_VAR (rx_crc_err_any_w)
    `UNUSED_VAR (nc_rx_syn_w)
    `UNUSED_VAR (nc_rx_c32_w)
    `UNUSED_VAR (crc_pass_cnt_w)
    `UNUSED_VAR (crc_chk_err_cnt_w)

    // 10. ACK/NAK Controller
    VX_ucie_ack_nak_ctrl u_ack_nak_ctrl (
        .clk                  (clk),
        .reset                (reset),
        .link_up              (link_up_w),
        .link_reset           (link_reset_w),
        .rx_chk_valid         (crc_rx_valid_w),
        .rx_chk_ready         (crc_rx_ready_w),
        .rx_chk_flit          (crc_rx_flit_w),
        .rx_hdr_crc_err       (rx_hdr_crc_err_w),
        .rx_payload_crc_err   (rx_pay_crc_err_w),
        .rx_accept_valid      (rx_accept_valid_w),
        .rx_accept_ready      (rx_accept_ready_w),
        .rx_accept_flit       (rx_accept_flit_w),
        .peer_ack_valid       (peer_ack_valid_w),
        .peer_ack_seq         (peer_ack_seq_w),
        .peer_nak_valid       (peer_nak_valid_w),
        .peer_nak_seq         (peer_nak_seq_w),
        .peer_cred_ret_valid  (rx_cred_ret_valid_w),
        .peer_cred_ret_vec    (rx_cred_ret_vec_w),
        .local_ack_seq        (local_ack_seq_w),
        .piggy_ack_valid      (piggy_ack_valid_w),
        .piggy_ack_consumed   (piggy_ack_consumed_w),
        .ctrl_flit_valid      (ctrl_flit_valid_w),
        .ctrl_flit_ready      (ctrl_flit_ready_w),
        .ctrl_flit_is_nak     (ctrl_flit_is_nak_w),
        .ctrl_flit_seq        (ctrl_flit_seq_w),
        .tx_inflight_nonempty (tx_inflight_nonempty_w),
        .replay_timeout_pulse (replay_timeout_pulse_w),
        .rx_exp_seq_out       (rx_exp_seq_w),
        .crc_err_latched_out  (crc_err_latched_w),
        .rx_crc_errors_out    (rx_crc_errors_w),
        .ack_count_out        (ack_count_w),
        .nak_count_out        (nak_sent_w),
        .nak_recv_out         (nak_recv_w)
    );
    `UNUSED_VAR (ack_count_w)

    // 11. 256B Flit Deframer
    VX_ucie_flit_deframer u_flit_deframer (
        .clk                (clk),
        .reset              (reset),
        .link_reset         (link_reset_w),
        .flit_in_valid      (rx_accept_valid_w),
        .flit_in_ready      (rx_accept_ready_w),
        .flit_in            (rx_accept_flit_w),
        .slot_out_valid     (deframer_slot_valid_w),
        .slot_out_ready     (deframer_slot_ready_w),
        .slot_out           (deframer_slot_w),
        .flits_deframed_out (flits_deframed_w),
        .slots_unpacked_out (slots_unpacked_w)
    );
    `UNUSED_VAR (slots_unpacked_w)

    // 12. UCIe 2.0 Advanced Extension (RS-FEC, 64+4 Lane Repair, BW Shaper,
    // SipHash-2-4 Flit Auth, D2D Timestamp Sync, LTSSM/Health Diagnostic Mon)
    // -------------------------------------------------------------------------
    localparam int ADV_LOG_LANES  = UCIE_LANES_PER_MODULE;
    localparam int ADV_SPARE_LANES = 4;
    localparam int ADV_PHYS_LANES = ADV_LOG_LANES + ADV_SPARE_LANES;

    logic                                        adv_fec_enc_ready_w;
    logic                                        adv_fec_enc_out_valid_w;
    logic [UCIE_SUBFLIT_BITS-1:0]                adv_fec_enc_data_out_w;
    logic [3:0][31:0]                            adv_fec_encoded_parity_w;
    logic                                        adv_fec_dec_ready_w;
    logic                                        adv_fec_dec_out_valid_w;
    logic [UCIE_SUBFLIT_BITS-1:0]                adv_fec_corrected_data_w;
    logic [31:0]                                 adv_fec_corr_cnt_w;
    logic                                        adv_fec_uncorr_alert_w;
    logic [ADV_PHYS_LANES-1:0]                   adv_lane_err_pulse_w;
    logic [ADV_PHYS_LANES-1:0][7:0]              adv_lane_eye_mv_w;
    logic [ADV_PHYS_LANES-1:0][7:0]              adv_lane_rx_phys_bytes_w;
    logic [ADV_PHYS_LANES-1:0][7:0]              adv_lane_tx_phys_bytes_w;
    logic [ADV_LOG_LANES-1:0][7:0]               adv_lane_rx_log_bytes_w;
    logic                                        adv_lane_remap_active_w;
    logic [ADV_LOG_LANES-1:0]                    adv_lane_health_mask_w;
    logic                                        adv_lane_retrain_needed_w;
    logic [UCIE_CREDIT_VCS-1:0]                  adv_bw_vc_req_valid_w;
    ucie_fdi_flit_t [UCIE_CREDIT_VCS-1:0]        adv_bw_vc_req_flit_w;
    logic [UCIE_CREDIT_VCS-1:0]                  adv_bw_vc_req_ready_w;
    logic [UCIE_CREDIT_VCS-1:0][7:0]             adv_bw_vc_quantum_w;
    logic                                        adv_bw_out_valid_w;
    ucie_fdi_flit_t                              adv_bw_out_flit_w;
    logic [UCIE_CREDIT_VCS-1:0]                  adv_bw_vc_grant_w;
    logic                                        adv_auth_tx_ready_w;
    logic                                        adv_auth_tx_out_valid_w;
    logic [UCIE_SUBFLIT_BITS-1:0]                adv_auth_tx_data_out_w;
    logic [63:0]                                 adv_auth_tag_out_w;
    logic [63:0]                                 adv_auth_tx_nonce_out_w;
    logic                                        adv_auth_rx_ready_w;
    logic                                        adv_auth_rx_out_valid_w;
    logic [UCIE_SUBFLIT_BITS-1:0]                adv_auth_rx_data_out_w;
    logic                                        adv_auth_rx_pass_out_w;
    logic                                        adv_auth_fail_alert_w;
    logic                                        adv_sb_ping_tx_valid_w;
    logic [63:0]                                 adv_sb_ping_tx_ts_w;
    logic                                        adv_sb_ping_is_pong_w;
    logic [63:0]                                 adv_d2d_sync_ts_out_w;
    logic [15:0]                                 adv_d2d_rtt_cycles_w;
    logic                                        adv_d2d_sync_locked_w;
    logic                                        adv_d2d_drift_alarm_w;
    ucie_ltssm_state_e                           adv_diag_hist_prev_w;
    ucie_ltssm_state_e                           adv_diag_hist_next_w;
    logic [63:0]                                 adv_diag_hist_ts_w;
    logic                                        adv_diag_retry_storm_w;
    logic [7:0]                                  adv_diag_health_score_w;
    logic [63:0]                                 adv_diag_summary_w;

    // Register previous-cycle CRC error counter & replay pulse for edge-safe events
    logic [31:0] prev_rx_crc_errors_q;
    logic [31:0] prev_replay_events_q;
    logic [31:0] prev_retrain_events_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_rx_crc_errors_q  <= 32'd0;
            prev_replay_events_q  <= 32'd0;
            prev_retrain_events_q <= 32'd0;
        end else begin
            prev_rx_crc_errors_q  <= rx_crc_errors_w;
            prev_replay_events_q  <= replay_events_w;
            prev_retrain_events_q <= retrain_events_w;
        end
    end

    always_comb begin
        adv_lane_err_pulse_w     = '0;
        adv_lane_err_pulse_w[0]  = (rx_crc_errors_w != prev_rx_crc_errors_q);
        for (int l = 0; l < ADV_PHYS_LANES; ++l) begin
            adv_lane_eye_mv_w[l] = 8'd48;
            if (l < ADV_LOG_LANES) begin
                adv_lane_rx_phys_bytes_w[l] = rdi_rx_in.data_chunk[l*8 +: 8];
            end else begin
                adv_lane_rx_phys_bytes_w[l] = 8'd0;
            end
        end

        adv_bw_vc_req_valid_w = '0;
        adv_bw_vc_req_flit_w  = '0;
        if (fdi_tx_in.valid && fdi_tx_ready) begin
            adv_bw_vc_req_valid_w[fdi_tx_in.vc_id] = 1'b1;
            adv_bw_vc_req_flit_w[fdi_tx_in.vc_id]  = fdi_tx_in;
        end
        adv_bw_vc_quantum_w = '{8'd16, 8'd16, 8'd24, 8'd32};
    end

    VX_ucie_adv_ext #(
        .SUBFLIT_BITS   (UCIE_SUBFLIT_BITS),
        .NUM_INTERLEAVE (4),
        .LOGICAL_LANES  (ADV_LOG_LANES),
        .SPARE_LANES    (ADV_SPARE_LANES),
        .NUM_VCS        (UCIE_CREDIT_VCS),
        .CREDIT_INIT    (CREDIT_INIT),
        .CNT_W          (UCIE_CREDIT_CNT_W)
    ) u_ucie_adv_ext (
        .clk                    (clk),
        .reset                  (reset),
        .die_id                 (die_id),
        .ltssm_state            (ltssm_state_w),
        .link_up                (link_up_w),
        .fec_mode               (fec_mode),
        .fec_enc_valid          (rdi_tx_out.valid && !rdi_tx_out.is_idle && rdi_tx_ready),
        .fec_enc_ready          (adv_fec_enc_ready_w),
        .fec_enc_data_in        (rdi_tx_out.data_chunk),
        .fec_err_inj_en         (1'b0),
        .fec_err_inj_lane       (4'd0),
        .fec_err_inj_mask       (8'd0),
        .fec_enc_out_valid      (adv_fec_enc_out_valid_w),
        .fec_enc_out_ready      (1'b1),
        .fec_enc_data_out       (adv_fec_enc_data_out_w),
        .fec_encoded_parity     (adv_fec_encoded_parity_w),
        .fec_dec_valid          (adv_fec_enc_out_valid_w),
        .fec_dec_ready          (adv_fec_dec_ready_w),
        .fec_dec_data_in        (adv_fec_enc_data_out_w),
        .fec_dec_parity_in      (adv_fec_encoded_parity_w),
        .fec_dec_out_valid      (adv_fec_dec_out_valid_w),
        .fec_dec_out_ready      (1'b1),
        .fec_corrected_data     (adv_fec_corrected_data_w),
        .fec_corr_cnt           (adv_fec_corr_cnt_w),
        .fec_uncorr_alert       (adv_fec_uncorr_alert_w),
        .lane_sample_valid      (rdi_rx_in.valid && !rdi_rx_in.is_idle),
        .lane_err_pulse         (adv_lane_err_pulse_w),
        .lane_eye_margin_mv     (adv_lane_eye_mv_w),
        .lane_force_remap       (1'b0),
        .lane_clear_errs        (link_reset_w),
        .lane_rx_phys_bytes     (adv_lane_rx_phys_bytes_w),
        .lane_tx_phys_bytes     (adv_lane_tx_phys_bytes_w),
        .lane_rx_logical_bytes  (adv_lane_rx_log_bytes_w),
        .lane_remap_active      (adv_lane_remap_active_w),
        .lane_health_mask       (adv_lane_health_mask_w),
        .lane_retrain_needed    (adv_lane_retrain_needed_w),
        .bw_vc_req_valid        (adv_bw_vc_req_valid_w),
        .bw_vc_req_flit         (adv_bw_vc_req_flit_w),
        .bw_vc_req_ready        (adv_bw_vc_req_ready_w),
        .bw_phys_credits        (tx_credits_avail_w),
        .bw_vc_quantum          (adv_bw_vc_quantum_w),
        .bw_coh_headroom_res    (4'd2),
        .bw_out_valid           (adv_bw_out_valid_w),
        .bw_out_ready           (1'b1),
        .bw_out_flit            (adv_bw_out_flit_w),
        .bw_vc_grant            (adv_bw_vc_grant_w),
        .auth_enable            (1'b1),
        .auth_key               (128'hA1B2_C3D4_E5F6_0718_293A_4B5C_6D7E_8F90),
        .auth_nonce_reset       (link_reset_w),
        .auth_tx_valid          (rdi_tx_out.valid && !rdi_tx_out.is_idle && rdi_tx_ready),
        .auth_tx_ready          (adv_auth_tx_ready_w),
        .auth_tx_data_in        (rdi_tx_out.data_chunk),
        .auth_tx_seq_in         (rdi_tx_out.seq_num),
        .auth_tx_out_valid      (adv_auth_tx_out_valid_w),
        .auth_tx_out_ready      (1'b1),
        .auth_tx_data_out       (adv_auth_tx_data_out_w),
        .auth_tag_out           (adv_auth_tag_out_w),
        .auth_tx_nonce_out      (adv_auth_tx_nonce_out_w),
        .auth_rx_valid          (adv_auth_tx_out_valid_w),
        .auth_rx_ready          (adv_auth_rx_ready_w),
        .auth_rx_data_in        (adv_auth_tx_data_out_w),
        .auth_rx_seq_in         (rdi_tx_out.seq_num),
        .auth_rx_tag_in         (adv_auth_tag_out_w),
        .auth_rx_nonce_in       (adv_auth_tx_nonce_out_w),
        .auth_rx_out_valid      (adv_auth_rx_out_valid_w),
        .auth_rx_out_ready      (1'b1),
        .auth_rx_data_out       (adv_auth_rx_data_out_w),
        .auth_rx_pass_out       (adv_auth_rx_pass_out_w),
        .auth_fail_alert        (adv_auth_fail_alert_w),
        .ts_sync_enable         (1'b1),
        .ts_manual_ping         (1'b0),
        .sb_ping_tx_valid       (adv_sb_ping_tx_valid_w),
        .sb_ping_tx_ready       (1'b1),
        .sb_ping_tx_ts          (adv_sb_ping_tx_ts_w),
        .sb_ping_is_pong        (adv_sb_ping_is_pong_w),
        .sb_ping_rx_valid       (sb_rx_evt_valid_w && (sb_rx_evt_msg_w == UCIE_SB_PARAM_EXCH)),
        .sb_ping_rx_ts          ({48'd0, sb_rx_evt_param_w}),
        .sb_ping_rx_is_pong     (sb_rx_evt_lane_mask_w[0]),
        .d2d_sync_ts_out        (adv_d2d_sync_ts_out_w),
        .d2d_rtt_cycles         (adv_d2d_rtt_cycles_w),
        .d2d_sync_locked        (adv_d2d_sync_locked_w),
        .d2d_drift_alarm        (adv_d2d_drift_alarm_w),
        .diag_retry_event       (replay_events_w != prev_replay_events_q),
        .diag_retrain_event     (retrain_events_w != prev_retrain_events_q),
        .diag_hist_rd_idx       (4'd0),
        .diag_hist_prev_state   (adv_diag_hist_prev_w),
        .diag_hist_next_state   (adv_diag_hist_next_w),
        .diag_hist_timestamp    (adv_diag_hist_ts_w),
        .diag_retry_storm_alert (adv_diag_retry_storm_w),
        .diag_health_score      (adv_diag_health_score_w),
        .diag_summary_out       (adv_diag_summary_w)
    );

    // Link status & telemetry outputs (preserving protocol state while propagating
    // genuine extension alerts and diagnostic counters)
    always_comb begin
        link_status_out.ltssm_state     = ltssm_state_w;
        link_status_out.link_up         = link_up_w;
        link_status_out.retrain_active  = retrain_active_w || adv_lane_remap_active_w;
        link_status_out.replay_active   = replay_active_w || adv_diag_retry_storm_w;
        link_status_out.crc_err_latched = crc_err_latched_w || adv_fec_uncorr_alert_w || adv_auth_fail_alert_w;
        link_status_out.fatal_link_err  = fatal_link_err_w ||
                                          (adv_lane_retrain_needed_w && adv_fec_uncorr_alert_w);
        link_status_out.tx_next_seq     = tx_next_seq_w;
        link_status_out.tx_ack_seq      = tx_ack_seq_w;
        link_status_out.rx_exp_seq      = rx_exp_seq_w;
        link_status_out.retry_occupancy = retry_occ_w;

        perf_cnt_out.flits_tx        = flits_framed_w + tx_retries_w;
        perf_cnt_out.flits_rx        = flits_deframed_w;
        perf_cnt_out.crc_errors      = rx_crc_errors_w + adv_fec_corr_cnt_w;
        perf_cnt_out.nak_sent        = nak_sent_w;
        perf_cnt_out.nak_recv        = nak_recv_w;
        perf_cnt_out.replay_events   = replay_events_w + {31'd0, adv_diag_retry_storm_w};
        perf_cnt_out.retrain_events  = retrain_events_w + {31'd0, adv_lane_retrain_needed_w};
        perf_cnt_out.credit_stalls   = credit_stalls_w + {31'd0, adv_bw_out_valid_w && !(|adv_bw_vc_grant_w)};
        perf_cnt_out.remote_fwd_reqs = fdi_tx_slots_w + fdi_rx_slots_w +
                                       {24'd0, adv_diag_health_score_w};
    end

    `UNUSED_VAR (adv_fec_enc_ready_w)
    `UNUSED_VAR (adv_fec_dec_ready_w)
    `UNUSED_VAR (adv_fec_dec_out_valid_w)
    `UNUSED_VAR (adv_fec_corrected_data_w)
    `UNUSED_VAR (adv_lane_tx_phys_bytes_w)
    `UNUSED_VAR (adv_lane_rx_log_bytes_w)
    `UNUSED_VAR (adv_lane_health_mask_w)
    `UNUSED_VAR (adv_bw_vc_req_ready_w)
    `UNUSED_VAR (adv_bw_out_flit_w)
    `UNUSED_VAR (adv_auth_tx_ready_w)
    `UNUSED_VAR (adv_auth_rx_ready_w)
    `UNUSED_VAR (adv_auth_rx_out_valid_w)
    `UNUSED_VAR (adv_auth_rx_data_out_w)
    `UNUSED_VAR (adv_auth_rx_pass_out_w)
    `UNUSED_VAR (adv_sb_ping_tx_valid_w)
    `UNUSED_VAR (adv_sb_ping_tx_ts_w)
    `UNUSED_VAR (adv_sb_ping_is_pong_w)
    `UNUSED_VAR (adv_d2d_sync_ts_out_w)
    `UNUSED_VAR (adv_d2d_rtt_cycles_w)
    `UNUSED_VAR (adv_d2d_sync_locked_w)
    `UNUSED_VAR (adv_d2d_drift_alarm_w)
    `UNUSED_VAR (adv_diag_hist_prev_w)
    `UNUSED_VAR (adv_diag_hist_next_w)
    `UNUSED_VAR (adv_diag_hist_ts_w)
    `UNUSED_VAR (adv_diag_summary_w)

endmodule
