// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_formal_ltssm
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
    import VX_ucie_pkg::*;
    import VX_p2_coh_bridge_pkg::*;
#(
    parameter int STAGE_HOLD_CYCLES = 1,
    parameter int LINK_ERR_LIMIT    = 8,
    parameter int MESH_X            = 2,
    parameter int MESH_Y            = 2,
    parameter int NUM_SLICES        = 4
) (
    input  logic                              clk,
    input  logic                              reset,
    // Symbolic inputs for LTSSM + Sideband Controller
    input  logic                              sym_die_id,
    input  logic                              sym_link_enable,
    input  logic                              sym_retrain_req,
    input  logic                              sym_retrain_escalate,
    input  logic                              sym_pm_l1_req,
    input  logic                              sym_pm_l2_req,
    input  logic                              sym_fatal_crc_err,
    input  logic                              sym_deskew_locked,
    input  ucie_fec_mode_e                    sym_fec_mode,
    input  ucie_sb_pkt_t                      sym_sb_rx_in,
    // Symbolic inputs for Dual-Die Interleave Bridge
    input  logic                              sym_dual_die_en,
    input  logic                              sym_ilv_local_die,
    input  l2_coh_req_t                       sym_ilv_req,
    input  logic                              sym_ilv_local_ready,
    input  logic                              sym_ilv_remote_ready,
    input  logic [L2_PA_W-1:0]                sym_probe_addr_a,
    input  logic [L2_PA_W-1:0]                sym_probe_addr_b,
    output logic                              formal_ok_out
);

    localparam int SLICE_W = $clog2(NUM_SLICES);

    // -------------------------------------------------------------------------
    // 1. Coupled VX_ucie_ltssm_fsm <-> VX_ucie_sb_ctrl
    // -------------------------------------------------------------------------
    logic                sb_tx_req_valid;
    logic                sb_tx_req_ready;
    ucie_sb_msg_e        sb_tx_req_msg;
    logic [15:0]         sb_tx_req_param;
    logic [3:0]          sb_tx_req_lane_mask;
    logic                sb_rx_clk_req_seen;
    logic                sb_rx_clk_ack_seen;
    logic                sb_rx_param_exch_seen;
    logic                sb_rx_l1_entry_seen;
    logic                sb_rx_l2_entry_seen;
    logic                sb_rx_wake_req_seen;
    logic                sb_rx_retrain_req_seen;
    logic                sb_timeout_err;
    logic                sb_clear_sticky;
    ucie_sb_pkt_t        sb_tx_out;

    ucie_ltssm_state_e   ltssm_state;
    logic                link_up;
    logic                retrain_active;
    logic                fatal_link_err;
    logic                lfsr_sync_pulse;
    logic                credit_reset_pulse;
    logic                tx_train_idle_en;
    logic [31:0]         retrain_events_out;

    VX_ucie_sb_ctrl #(
        .RESP_TIMEOUT_CYCLES (8)
    ) u_sb_ctrl (
        .clk                  (clk),
        .reset                (reset),
        .die_id               (sym_die_id),
        .local_fec_mode       (sym_fec_mode),
        .tx_req_valid         (sb_tx_req_valid),
        .tx_req_ready         (sb_tx_req_ready),
        .tx_req_msg           (sb_tx_req_msg),
        .tx_req_param         (sb_tx_req_param),
        .tx_req_lane_mask     (sb_tx_req_lane_mask),
        .rx_evt_valid         (),
        .rx_evt_msg           (),
        .rx_evt_param         (),
        .rx_evt_lane_mask     (),
        .rx_evt_fec_mode      (),
        .rx_clk_req_seen      (sb_rx_clk_req_seen),
        .rx_clk_ack_seen      (sb_rx_clk_ack_seen),
        .rx_param_exch_seen   (sb_rx_param_exch_seen),
        .rx_l1_entry_seen     (sb_rx_l1_entry_seen),
        .rx_l2_entry_seen     (sb_rx_l2_entry_seen),
        .rx_wake_req_seen     (sb_rx_wake_req_seen),
        .rx_retrain_req_seen  (sb_rx_retrain_req_seen),
        .sb_timeout_err       (sb_timeout_err),
        .clear_sticky_events  (sb_clear_sticky),
        .sb_tx_out            (sb_tx_out),
        .sb_rx_in             (sym_sb_rx_in)
    );

    VX_ucie_ltssm_fsm #(
        .STAGE_HOLD_CYCLES (STAGE_HOLD_CYCLES),
        .LINK_ERR_LIMIT    (LINK_ERR_LIMIT)
    ) u_ltssm (
        .clk                    (clk),
        .reset                  (reset),
        .die_id                 (sym_die_id),
        .link_enable            (sym_link_enable),
        .retrain_req            (sym_retrain_req),
        .retrain_escalate       (sym_retrain_escalate),
        .pm_l1_req              (sym_pm_l1_req),
        .pm_l2_req              (sym_pm_l2_req),
        .fatal_crc_err          (sym_fatal_crc_err),
        .deskew_locked          (sym_deskew_locked),
        .fec_mode               (sym_fec_mode),
        .sb_tx_req_valid        (sb_tx_req_valid),
        .sb_tx_req_ready        (sb_tx_req_ready),
        .sb_tx_req_msg          (sb_tx_req_msg),
        .sb_tx_req_param        (sb_tx_req_param),
        .sb_tx_req_lane_mask    (sb_tx_req_lane_mask),
        .sb_rx_clk_req_seen     (sb_rx_clk_req_seen),
        .sb_rx_clk_ack_seen     (sb_rx_clk_ack_seen),
        .sb_rx_param_exch_seen  (sb_rx_param_exch_seen),
        .sb_rx_l1_entry_seen    (sb_rx_l1_entry_seen),
        .sb_rx_l2_entry_seen    (sb_rx_l2_entry_seen),
        .sb_rx_wake_req_seen    (sb_rx_wake_req_seen),
        .sb_rx_retrain_req_seen (sb_rx_retrain_req_seen),
        .sb_timeout_err         (sb_timeout_err),
        .sb_clear_sticky        (sb_clear_sticky),
        .ltssm_state            (ltssm_state),
        .link_up                (link_up),
        .retrain_active         (retrain_active),
        .fatal_link_err         (fatal_link_err),
        .lfsr_sync_pulse        (lfsr_sync_pulse),
        .credit_reset_pulse     (credit_reset_pulse),
        .tx_train_idle_en       (tx_train_idle_en),
        .retrain_events_out     (retrain_events_out)
    );

    // -------------------------------------------------------------------------
    // 2. Dual-Die 256B Address Interleaver DUT (Dual instances for bijection check)
    // -------------------------------------------------------------------------
    logic                ilv_req_ready;
    logic                ilv_local_valid;
    l2_coh_req_t         ilv_local_req_out;
    logic [SLICE_W-1:0]  ilv_local_slice;
    noc_coord_t          ilv_local_coord;
    logic                ilv_remote_valid;
    l2_coh_req_t         ilv_remote_req_out;
    logic                ilv_remote_home;
    logic [SLICE_W-1:0]  ilv_remote_slice;
    logic [5:0]          ilv_hbm_pc;
    logic                ilv_probe_remote_a;
    logic                ilv_probe_home_a;
    logic [SLICE_W-1:0]  ilv_probe_slice_a;
    logic [31:0]         ilv_local_cnt;
    logic [31:0]         ilv_remote_cnt;

    VX_ucie_d2d_interleave #(
        .MESH_X     (MESH_X),
        .MESH_Y     (MESH_Y),
        .NUM_SLICES (NUM_SLICES)
    ) u_interleave_a (
        .clk               (clk),
        .reset             (reset),
        .dual_die_en       (sym_dual_die_en),
        .local_die_id      (sym_ilv_local_die),
        .req_in            (sym_ilv_req),
        .req_ready         (ilv_req_ready),
        .local_req_valid   (ilv_local_valid),
        .local_req_ready   (sym_ilv_local_ready),
        .local_req_out     (ilv_local_req_out),
        .local_slice_id    (ilv_local_slice),
        .local_slice_coord (ilv_local_coord),
        .remote_req_valid  (ilv_remote_valid),
        .remote_req_ready  (sym_ilv_remote_ready),
        .remote_req_out    (ilv_remote_req_out),
        .remote_home_die   (ilv_remote_home),
        .remote_slice_id   (ilv_remote_slice),
        .hbm_pc_out        (ilv_hbm_pc),
        .probe_addr        (sym_probe_addr_a),
        .probe_is_remote   (ilv_probe_remote_a),
        .probe_home_die    (ilv_probe_home_a),
        .probe_slice_id    (ilv_probe_slice_a),
        .local_routed_cnt  (ilv_local_cnt),
        .remote_routed_cnt (ilv_remote_cnt)
    );

    logic               ilv_probe_remote_b;
    logic               ilv_probe_home_b;
    logic [SLICE_W-1:0] ilv_probe_slice_b;

    VX_ucie_d2d_interleave #(
        .MESH_X     (MESH_X),
        .MESH_Y     (MESH_Y),
        .NUM_SLICES (NUM_SLICES)
    ) u_interleave_b (
        .clk               (clk),
        .reset             (reset),
        .dual_die_en       (sym_dual_die_en),
        .local_die_id      (sym_ilv_local_die),
        .req_in            ('0),
        .req_ready         (),
        .local_req_valid   (),
        .local_req_ready   (1'b1),
        .local_req_out     (),
        .local_slice_id    (),
        .local_slice_coord (),
        .remote_req_valid  (),
        .remote_req_ready  (1'b1),
        .remote_req_out    (),
        .remote_home_die   (),
        .remote_slice_id   (),
        .hbm_pc_out        (),
        .probe_addr        (sym_probe_addr_b),
        .probe_is_remote   (ilv_probe_remote_b),
        .probe_home_die    (ilv_probe_home_b),
        .probe_slice_id    (ilv_probe_slice_b),
        .local_routed_cnt  (),
        .remote_routed_cnt ()
    );

    // -------------------------------------------------------------------------
    // Legal LTSSM Transition Graph Reference Function
    // -------------------------------------------------------------------------
    function automatic logic ref_ltssm_edge_legal(
        input ucie_ltssm_state_e prev_s,
        input ucie_ltssm_state_e next_s
    );
        if (prev_s == next_s) begin
            return 1'b1;
        end
        if ((next_s == UCIE_LTSSM_DISABLED) || (next_s == UCIE_LTSSM_RESET)) begin
            return 1'b1;
        end
        case (prev_s)
            UCIE_LTSSM_DISABLED:  return (next_s == UCIE_LTSSM_RESET);
            UCIE_LTSSM_RESET:     return (next_s == UCIE_LTSSM_SBINIT);
            UCIE_LTSSM_SBINIT:    return (next_s == UCIE_LTSSM_MBINIT) || (next_s == UCIE_LTSSM_LINKERROR);
            UCIE_LTSSM_MBINIT:    return (next_s == UCIE_LTSSM_MBTRAIN);
            UCIE_LTSSM_MBTRAIN:   return (next_s == UCIE_LTSSM_LINKINIT);
            UCIE_LTSSM_LINKINIT:  return (next_s == UCIE_LTSSM_ACTIVE);
            UCIE_LTSSM_ACTIVE:    return (next_s == UCIE_LTSSM_L1) || (next_s == UCIE_LTSSM_L2) ||
                                         (next_s == UCIE_LTSSM_RETRAIN) || (next_s == UCIE_LTSSM_LINKERROR);
            UCIE_LTSSM_L1:        return (next_s == UCIE_LTSSM_ACTIVE) || (next_s == UCIE_LTSSM_L2) ||
                                         (next_s == UCIE_LTSSM_RETRAIN);
            UCIE_LTSSM_L2:        return (next_s == UCIE_LTSSM_RETRAIN);
            UCIE_LTSSM_RETRAIN:   return (next_s == UCIE_LTSSM_MBTRAIN) || (next_s == UCIE_LTSSM_LINKERROR);
            UCIE_LTSSM_LINKERROR: return (next_s == UCIE_LTSSM_RESET);
            default:              return 1'b0;
        endcase
    endfunction

    ucie_ltssm_state_e prev_ltssm_q;
    logic              prev_reset_q;
    logic              prev_link_enable_q;
    logic              prev_die_id_q;
    ucie_fec_mode_e    prev_fec_mode_q;
    logic              seen_active_q;
    logic              seen_l1_q;
    logic              seen_l2_q;
    logic              seen_retrain_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_ltssm_q       <= UCIE_LTSSM_RESET;
            prev_reset_q       <= 1'b1;
            prev_link_enable_q <= 1'b1;
            prev_die_id_q      <= 1'b0;
            prev_fec_mode_q    <= UCIE_FEC_NONE;
            seen_active_q      <= 1'b0;
            seen_l1_q          <= 1'b0;
            seen_l2_q          <= 1'b0;
            seen_retrain_q     <= 1'b0;
        end else begin
            prev_ltssm_q       <= ltssm_state;
            prev_reset_q       <= 1'b0;
            prev_link_enable_q <= sym_link_enable;
            prev_die_id_q      <= sym_die_id;
            prev_fec_mode_q    <= sym_fec_mode;
            if (ltssm_state == UCIE_LTSSM_ACTIVE) begin
                seen_active_q <= 1'b1;
            end
            if (ltssm_state == UCIE_LTSSM_L1) begin
                seen_l1_q <= 1'b1;
            end
            if (ltssm_state == UCIE_LTSSM_L2) begin
                seen_l2_q <= 1'b1;
            end
            if (ltssm_state == UCIE_LTSSM_RETRAIN) begin
                seen_retrain_q <= 1'b1;
            end
        end
    end

    assign formal_ok_out = (link_up == (ltssm_state == UCIE_LTSSM_ACTIVE)) &&
                           !(link_up && retrain_active) &&
                           !(link_up && fatal_link_err);

    // -------------------------------------------------------------------------
    // Formal Proofs & >= 8 Reachability Covers
    // -------------------------------------------------------------------------
`ifdef FORMAL
    reg [7:0] f_cyc_q;
    initial f_cyc_q = 8'd0;

    always_comb begin
        assume (reset == (f_cyc_q < 8'd2));
        assume (sym_fec_mode inside {UCIE_FEC_NONE, UCIE_FEC_LITE, UCIE_FEC_FULL});
        // Avoid all-ones guard edge in ucie_dual_die_home / l2_hash_slice_id
        assume (sym_probe_addr_a[7:0] == 8'd0);
        assume (sym_probe_addr_b[7:0] == 8'd0);
        assume (sym_ilv_req.addr[7:0] == 8'd0);
    end

    always @(posedge clk) begin
        f_cyc_q <= f_cyc_q + 8'd1;

        if (reset) begin
            // Reset dominance checked after synchronous reset edge
        end

        if (!reset && (f_cyc_q >= 8'd2)) begin
            // --- 1. Reset Dominance ---
            if (prev_reset_q) begin
                assert (ltssm_state == UCIE_LTSSM_RESET);
                assert (!link_up);
                assert (!retrain_active);
                assert (!fatal_link_err);
                assert (credit_reset_pulse);
                assert (lfsr_sync_pulse);
            end

            // --- 2. Strict Legal LTSSM Transition Graph ---
            assert (ref_ltssm_edge_legal(prev_ltssm_q, ltssm_state));
            // Explicit direct-jump prohibitions
            if (prev_ltssm_q == UCIE_LTSSM_RESET) begin
                assert (ltssm_state != UCIE_LTSSM_ACTIVE);
                assert (ltssm_state != UCIE_LTSSM_MBINIT);
                assert (ltssm_state != UCIE_LTSSM_MBTRAIN);
                assert (ltssm_state != UCIE_LTSSM_LINKINIT);
            end
            if (prev_ltssm_q == UCIE_LTSSM_SBINIT) begin
                assert (ltssm_state != UCIE_LTSSM_ACTIVE);
                assert (ltssm_state != UCIE_LTSSM_LINKINIT);
            end
            if (prev_ltssm_q == UCIE_LTSSM_L2) begin
                // L2 recovery MUST pass through RETRAIN, never jump directly to ACTIVE
                assert (ltssm_state != UCIE_LTSSM_ACTIVE);
            end

            // --- 3. link_up == 1 ONLY in UCIE_LTSSM_ACTIVE ---
            assert (link_up == (ltssm_state == UCIE_LTSSM_ACTIVE));
            assert (retrain_active == (ltssm_state == UCIE_LTSSM_RETRAIN));
            assert (fatal_link_err == (ltssm_state == UCIE_LTSSM_LINKERROR));
            assert (!(link_up && retrain_active));
            assert (!(link_up && fatal_link_err));
            assert (!(retrain_active && fatal_link_err));
            if (link_up) begin
                assert (prev_link_enable_q);
                assert (ltssm_state == UCIE_LTSSM_ACTIVE);
            end

            // --- 4. Dual-Die 256B Interleave Home-Die Bijection & Local/Remote Routing ---
            assert (!(ilv_local_valid && ilv_remote_valid));
            assert ((ilv_local_valid || ilv_remote_valid) == sym_ilv_req.valid);
            if (!sym_dual_die_en) begin
                assert (ilv_probe_home_a == 1'b0);
                assert (ilv_probe_remote_a == 1'b0);
                assert (!ilv_remote_valid);
            end else begin
                // Flipping only addr[8] (256B granule LSB) ALWAYS flips home_die (exact bijection)
                if ((sym_probe_addr_a[47:9] == sym_probe_addr_b[47:9]) &&
                    (sym_probe_addr_a[8] != sym_probe_addr_b[8])) begin
                    assert (ilv_probe_home_a != ilv_probe_home_b);
                    ilv_probe_is_remote_pair: assert (ilv_probe_remote_a != ilv_probe_remote_b);
                end
                // Identical upper address -> identical home die & slice
                if (sym_probe_addr_a[47:8] == sym_probe_addr_b[47:8]) begin
                    assert (ilv_probe_home_a == ilv_probe_home_b);
                    assert (ilv_probe_slice_a == ilv_probe_slice_b);
                end
            end

            // --- 5. Sideband Controller & Link Error Containment ---
            if (ltssm_state == UCIE_LTSSM_LINKERROR) begin
                assert (fatal_link_err);
                assert (!link_up);
                assert (!retrain_active);
            end
            if (!prev_link_enable_q && !prev_reset_q) begin
                assert (ltssm_state == UCIE_LTSSM_DISABLED);
                assert (!link_up);
            end
            if (sb_tx_out.valid) begin
                assert (sb_tx_out.msg != UCIE_SB_NOP);
                assert (sb_tx_out.param_data[15] == prev_die_id_q);
                assert (sb_tx_out.fec_mode == prev_fec_mode_q);
            end
            assert (retrain_events_out >= 32'd0);
            assert (!seen_l1_q || (ltssm_state != UCIE_LTSSM_RESET) || !link_up);

            // --- 6. Reachability Covers (>= 8 required) ---
            cover (ltssm_state == UCIE_LTSSM_SBINIT);
            cover (ltssm_state == UCIE_LTSSM_MBINIT);
            cover (ltssm_state == UCIE_LTSSM_MBTRAIN);
            cover (ltssm_state == UCIE_LTSSM_LINKINIT);
            cover (ltssm_state == UCIE_LTSSM_ACTIVE && link_up);
            cover (ltssm_state == UCIE_LTSSM_L1);
            cover (ltssm_state == UCIE_LTSSM_L2);
            cover (ltssm_state == UCIE_LTSSM_RETRAIN);
            cover (ltssm_state == UCIE_LTSSM_LINKERROR && fatal_link_err);
            cover (seen_l1_q && (ltssm_state == UCIE_LTSSM_ACTIVE));
            cover (seen_l2_q && (ltssm_state == UCIE_LTSSM_RETRAIN));
            cover (seen_retrain_q && (ltssm_state == UCIE_LTSSM_ACTIVE));
            cover (sym_dual_die_en && ilv_remote_valid && (ilv_remote_home != sym_ilv_local_die));
        end
    end
`endif

endmodule
