// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_ltssm_fsm #(
    parameter int STAGE_HOLD_CYCLES = 2,
    parameter int LINK_ERR_LIMIT    = 255
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              die_id,
    input  logic                              link_enable,
    input  logic                              retrain_req,
    input  logic                              retrain_escalate,
    input  logic                              pm_l1_req,
    input  logic                              pm_l2_req,
    input  logic                              fatal_crc_err,
    input  logic                              deskew_locked,
    input  VX_ucie_pkg::ucie_fec_mode_e       fec_mode,
    // Sideband controller interface
    output logic                              sb_tx_req_valid,
    input  logic                              sb_tx_req_ready,
    output VX_ucie_pkg::ucie_sb_msg_e         sb_tx_req_msg,
    output logic [15:0]                       sb_tx_req_param,
    output logic [3:0]                        sb_tx_req_lane_mask,
    input  logic                              sb_rx_clk_req_seen,
    input  logic                              sb_rx_clk_ack_seen,
    input  logic                              sb_rx_param_exch_seen,
    input  logic                              sb_rx_l1_entry_seen,
    input  logic                              sb_rx_l2_entry_seen,
    input  logic                              sb_rx_wake_req_seen,
    input  logic                              sb_rx_retrain_req_seen,
    input  logic                              sb_timeout_err,
    output logic                              sb_clear_sticky,
    // Link control outputs
    output VX_ucie_pkg::ucie_ltssm_state_e    ltssm_state,
    output logic                              link_up,
    output logic                              retrain_active,
    output logic                              fatal_link_err,
    output logic                              lfsr_sync_pulse,
    output logic                              credit_reset_pulse,
    output logic                              tx_train_idle_en,
    output logic [31:0]                       retrain_events_out
);
    import VX_ucie_pkg::*;

    `STATIC_ASSERT(STAGE_HOLD_CYCLES >= 1, ("STAGE_HOLD_CYCLES must be >= 1"))

    ucie_ltssm_state_e state_q, next_state_w;
    logic [7:0]        dwell_cnt_q;
    logic              sb_sent_stage_q;
    logic              lfsr_sync_q;
    logic              cred_rst_q;
    logic              clear_sticky_q;
    logic [31:0]       retrain_cnt_q;
    logic [3:0]        consec_retrain_q;

    // Determine which sideband message corresponds to each training/PM stage
    logic              want_sb_tx_w;
    ucie_sb_msg_e      stage_sb_msg_w;
    logic [15:0]       stage_sb_param_w;

    always_comb begin
        want_sb_tx_w     = 1'b0;
        stage_sb_msg_w   = UCIE_SB_NOP;
        stage_sb_param_w = {die_id, 7'd0, 8'(state_q)};

        case (state_q)
            UCIE_LTSSM_SBINIT: begin
                want_sb_tx_w     = !sb_sent_stage_q;
                stage_sb_msg_w   = UCIE_SB_CLK_REQ;
                stage_sb_param_w = {die_id, 15'h0001};
            end
            UCIE_LTSSM_MBINIT: begin
                want_sb_tx_w     = !sb_sent_stage_q;
                stage_sb_msg_w   = UCIE_SB_CLK_ACK;
                stage_sb_param_w = {die_id, 13'h0002, fec_mode};
            end
            UCIE_LTSSM_MBTRAIN: begin
                want_sb_tx_w     = !sb_sent_stage_q;
                stage_sb_msg_w   = UCIE_SB_PARAM_EXCH;
                stage_sb_param_w = {die_id, 13'h0003, fec_mode};
            end
            UCIE_LTSSM_LINKINIT: begin
                want_sb_tx_w     = !sb_sent_stage_q;
                stage_sb_msg_w   = UCIE_SB_CLK_ACK;
                stage_sb_param_w = {die_id, 15'h0004};
            end
            UCIE_LTSSM_ACTIVE: begin
                if (retrain_req || retrain_escalate) begin
                    want_sb_tx_w     = 1'b1;
                    stage_sb_msg_w   = UCIE_SB_RETRAIN_REQ;
                    stage_sb_param_w = {die_id, 15'h0010};
                end else if (pm_l2_req) begin
                    want_sb_tx_w     = !sb_sent_stage_q;
                    stage_sb_msg_w   = UCIE_SB_L2_ENTRY;
                    stage_sb_param_w = {die_id, 15'h0020};
                end else if (pm_l1_req) begin
                    want_sb_tx_w     = !sb_sent_stage_q;
                    stage_sb_msg_w   = UCIE_SB_L1_ENTRY;
                    stage_sb_param_w = {die_id, 15'h0021};
                end
            end
            UCIE_LTSSM_L1,
            UCIE_LTSSM_L2: begin
                if (!pm_l1_req && !pm_l2_req) begin
                    want_sb_tx_w     = !sb_sent_stage_q;
                    stage_sb_msg_w   = UCIE_SB_WAKE_REQ;
                    stage_sb_param_w = {die_id, 15'h0030};
                end
            end
            UCIE_LTSSM_RETRAIN: begin
                want_sb_tx_w     = !sb_sent_stage_q;
                stage_sb_msg_w   = UCIE_SB_RETRAIN_REQ;
                stage_sb_param_w = {die_id, 15'h0040};
            end
            default: begin
                want_sb_tx_w = 1'b0;
            end
        endcase
    end

    assign sb_tx_req_valid     = want_sb_tx_w;
    assign sb_tx_req_msg       = stage_sb_msg_w;
    assign sb_tx_req_param     = stage_sb_param_w;
    assign sb_tx_req_lane_mask = 4'b1111;

    always_comb begin
        next_state_w = state_q;

        if (!link_enable) begin
            next_state_w = UCIE_LTSSM_DISABLED;
        end else begin
            case (state_q)
                UCIE_LTSSM_DISABLED: begin
                    if (link_enable) begin
                        next_state_w = UCIE_LTSSM_RESET;
                    end
                end

                UCIE_LTSSM_RESET: begin
                    if (dwell_cnt_q >= 8'(STAGE_HOLD_CYCLES)) begin
                        next_state_w = UCIE_LTSSM_SBINIT;
                    end
                end

                UCIE_LTSSM_SBINIT: begin
                    if (sb_timeout_err && (dwell_cnt_q >= 8'(LINK_ERR_LIMIT))) begin
                        next_state_w = UCIE_LTSSM_LINKERROR;
                    end else if (sb_sent_stage_q &&
                                 (sb_rx_clk_req_seen || sb_rx_clk_ack_seen) &&
                                 (dwell_cnt_q >= 8'(STAGE_HOLD_CYCLES))) begin
                        next_state_w = UCIE_LTSSM_MBINIT;
                    end
                end

                UCIE_LTSSM_MBINIT: begin
                    if (sb_sent_stage_q &&
                        (sb_rx_clk_ack_seen || sb_rx_param_exch_seen) &&
                        (dwell_cnt_q >= 8'(STAGE_HOLD_CYCLES))) begin
                        next_state_w = UCIE_LTSSM_MBTRAIN;
                    end
                end

                UCIE_LTSSM_MBTRAIN: begin
                    if (sb_sent_stage_q &&
                        (sb_rx_param_exch_seen || sb_rx_clk_ack_seen) &&
                        deskew_locked &&
                        (dwell_cnt_q >= 8'(STAGE_HOLD_CYCLES))) begin
                        next_state_w = UCIE_LTSSM_LINKINIT;
                    end
                end

                UCIE_LTSSM_LINKINIT: begin
                    if (sb_sent_stage_q &&
                        (sb_rx_clk_ack_seen || sb_rx_param_exch_seen) &&
                        (dwell_cnt_q >= 8'(STAGE_HOLD_CYCLES))) begin
                        next_state_w = UCIE_LTSSM_ACTIVE;
                    end
                end

                UCIE_LTSSM_ACTIVE: begin
                    if (fatal_crc_err || (consec_retrain_q >= 4'd8)) begin
                        next_state_w = UCIE_LTSSM_LINKERROR;
                    end else if (retrain_req || retrain_escalate || sb_rx_retrain_req_seen) begin
                        next_state_w = UCIE_LTSSM_RETRAIN;
                    end else if (pm_l2_req && (sb_sent_stage_q || sb_rx_l2_entry_seen)) begin
                        next_state_w = UCIE_LTSSM_L2;
                    end else if (pm_l1_req && (sb_sent_stage_q || sb_rx_l1_entry_seen)) begin
                        next_state_w = UCIE_LTSSM_L1;
                    end
                end

                UCIE_LTSSM_L1: begin
                    if (retrain_req || sb_rx_retrain_req_seen) begin
                        next_state_w = UCIE_LTSSM_RETRAIN;
                    end else if ((!pm_l1_req && (sb_sent_stage_q || sb_rx_wake_req_seen)) ||
                                 sb_rx_wake_req_seen) begin
                        next_state_w = UCIE_LTSSM_ACTIVE;
                    end else if (pm_l2_req) begin
                        next_state_w = UCIE_LTSSM_L2;
                    end
                end

                UCIE_LTSSM_L2: begin
                    if (!pm_l2_req && !pm_l1_req && (sb_sent_stage_q || sb_rx_wake_req_seen)) begin
                        next_state_w = UCIE_LTSSM_RETRAIN;
                    end
                end

                UCIE_LTSSM_RETRAIN: begin
                    if (consec_retrain_q >= 4'd8) begin
                        next_state_w = UCIE_LTSSM_LINKERROR;
                    end else if (sb_sent_stage_q &&
                                 (dwell_cnt_q >= 8'(STAGE_HOLD_CYCLES)) &&
                                 !retrain_req &&
                                 !retrain_escalate) begin
                        next_state_w = UCIE_LTSSM_MBTRAIN;
                    end
                end

                UCIE_LTSSM_LINKERROR: begin
                    if (retrain_req) begin
                        next_state_w = UCIE_LTSSM_RESET;
                    end
                end

                default: begin
                    next_state_w = UCIE_LTSSM_RESET;
                end
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q          <= UCIE_LTSSM_RESET;
            dwell_cnt_q      <= 8'd0;
            sb_sent_stage_q  <= 1'b0;
            lfsr_sync_q      <= 1'b1;
            cred_rst_q       <= 1'b1;
            clear_sticky_q   <= 1'b1;
            retrain_cnt_q    <= 32'd0;
            consec_retrain_q <= 4'd0;
        end else begin
            lfsr_sync_q    <= 1'b0;
            cred_rst_q     <= 1'b0;
            clear_sticky_q <= 1'b0;

            if (next_state_w != state_q) begin
                state_q         <= next_state_w;
                dwell_cnt_q     <= 8'd0;
                sb_sent_stage_q <= 1'b0;
                clear_sticky_q  <= 1'b1;

                if (next_state_w == UCIE_LTSSM_RETRAIN) begin
                    retrain_cnt_q    <= retrain_cnt_q + 32'd1;
                    consec_retrain_q <= consec_retrain_q + 4'd1;
                    lfsr_sync_q      <= 1'b1;
                end else if (next_state_w == UCIE_LTSSM_ACTIVE) begin
                    consec_retrain_q <= 4'd0;
                end else if (next_state_w == UCIE_LTSSM_RESET) begin
                    lfsr_sync_q      <= 1'b1;
                    cred_rst_q       <= 1'b1;
                    consec_retrain_q <= 4'd0;
                end else if (next_state_w == UCIE_LTSSM_LINKINIT) begin
                    lfsr_sync_q <= 1'b1;
                end
            end else begin
                if (dwell_cnt_q != 8'hFF) begin
                    dwell_cnt_q <= dwell_cnt_q + 8'd1;
                end
                if (want_sb_tx_w && sb_tx_req_ready) begin
                    sb_sent_stage_q <= 1'b1;
                end
            end
        end
    end

    assign ltssm_state        = state_q;
    assign link_up            = (state_q == UCIE_LTSSM_ACTIVE);
    assign retrain_active     = (state_q == UCIE_LTSSM_RETRAIN);
    assign fatal_link_err     = (state_q == UCIE_LTSSM_LINKERROR);
    assign lfsr_sync_pulse    = lfsr_sync_q;
    assign credit_reset_pulse = cred_rst_q;
    assign sb_clear_sticky    = clear_sticky_q;
    assign tx_train_idle_en   = (state_q == UCIE_LTSSM_MBTRAIN) || (state_q == UCIE_LTSSM_LINKINIT);
    assign retrain_events_out = retrain_cnt_q;

    // Training & power-management residency telemetry
    logic [31:0] active_cycles_q;
    logic [31:0] l1_cycles_q;
    logic [31:0] l2_cycles_q;
    logic [31:0] train_cycles_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            active_cycles_q <= 32'd0;
            l1_cycles_q     <= 32'd0;
            l2_cycles_q     <= 32'd0;
            train_cycles_q  <= 32'd0;
        end else begin
            case (state_q)
                UCIE_LTSSM_ACTIVE:   active_cycles_q <= active_cycles_q + 32'd1;
                UCIE_LTSSM_L1:       l1_cycles_q     <= l1_cycles_q + 32'd1;
                UCIE_LTSSM_L2:       l2_cycles_q     <= l2_cycles_q + 32'd1;
                UCIE_LTSSM_SBINIT,
                UCIE_LTSSM_MBINIT,
                UCIE_LTSSM_MBTRAIN,
                UCIE_LTSSM_LINKINIT: train_cycles_q  <= train_cycles_q + 32'd1;
                default: ;
            endcase
        end
    end

    `UNUSED_VAR (active_cycles_q)
    `UNUSED_VAR (l1_cycles_q)
    `UNUSED_VAR (l2_cycles_q)
    `UNUSED_VAR (train_cycles_q)

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            assert (!(link_up && retrain_active))
                else $error("VX_ucie_ltssm_fsm: link_up and retrain_active mutually exclusive");
            assert (!(link_up && fatal_link_err))
                else $error("VX_ucie_ltssm_fsm: link_up and fatal_link_err mutually exclusive");
        end
    end
`endif

endmodule
