// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_sb_ctrl #(
    parameter int RESP_TIMEOUT_CYCLES = 64
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              die_id,
    input  VX_ucie_pkg::ucie_fec_mode_e       local_fec_mode,
    // Handshake commands from LTSSM FSM
    input  logic                              tx_req_valid,
    output logic                              tx_req_ready,
    input  VX_ucie_pkg::ucie_sb_msg_e         tx_req_msg,
    input  logic [15:0]                       tx_req_param,
    input  logic [3:0]                        tx_req_lane_mask,
    // Decoded remote sideband packet events to LTSSM FSM
    output logic                              rx_evt_valid,
    output VX_ucie_pkg::ucie_sb_msg_e         rx_evt_msg,
    output logic [15:0]                       rx_evt_param,
    output logic [3:0]                        rx_evt_lane_mask,
    output VX_ucie_pkg::ucie_fec_mode_e       rx_evt_fec_mode,
    output logic                              rx_clk_req_seen,
    output logic                              rx_clk_ack_seen,
    output logic                              rx_param_exch_seen,
    output logic                              rx_l1_entry_seen,
    output logic                              rx_l2_entry_seen,
    output logic                              rx_wake_req_seen,
    output logic                              rx_retrain_req_seen,
    output logic                              sb_timeout_err,
    input  logic                              clear_sticky_events,
    // Physical sideband channel pins
    output VX_ucie_pkg::ucie_sb_pkt_t         sb_tx_out,
    input  VX_ucie_pkg::ucie_sb_pkt_t         sb_rx_in
);
    import VX_ucie_pkg::*;

    typedef enum logic [1:0] {
        SB_TX_IDLE    = 2'd0,
        SB_TX_DRIVING = 2'd1,
        SB_TX_COOLDWN = 2'd2
    } sb_tx_state_e;

    sb_tx_state_e sb_tx_st_q;
    ucie_sb_pkt_t tx_pkt_q;
    logic [7:0]   timeout_cnt_q;
    logic         awaiting_rsp_q;
    logic         timeout_err_q;

    // Sticky remote observation flags so single-cycle pulses are never missed
    logic         clk_req_seen_q;
    logic         clk_ack_seen_q;
    logic         param_seen_q;
    logic         l1_seen_q;
    logic         l2_seen_q;
    logic         wake_seen_q;
    logic         retrain_seen_q;

    logic         rx_valid_w;
    ucie_sb_msg_e rx_msg_w;

    assign rx_valid_w = sb_rx_in.valid && (sb_rx_in.msg != UCIE_SB_NOP);
    assign rx_msg_w   = sb_rx_in.msg;
    `UNUSED_VAR (tx_req_param[15])

    assign tx_req_ready = (sb_tx_st_q == SB_TX_IDLE);

    // Continuous pulse/latched decode to LTSSM
    assign rx_evt_valid     = rx_valid_w;
    assign rx_evt_msg       = sb_rx_in.msg;
    assign rx_evt_param     = sb_rx_in.param_data;
    assign rx_evt_lane_mask = sb_rx_in.lane_mask;
    assign rx_evt_fec_mode  = sb_rx_in.fec_mode;

    assign rx_clk_req_seen     = clk_req_seen_q || (rx_valid_w && (rx_msg_w == UCIE_SB_CLK_REQ));
    assign rx_clk_ack_seen     = clk_ack_seen_q || (rx_valid_w && (rx_msg_w == UCIE_SB_CLK_ACK));
    assign rx_param_exch_seen  = param_seen_q   || (rx_valid_w && (rx_msg_w == UCIE_SB_PARAM_EXCH));
    assign rx_l1_entry_seen    = l1_seen_q      || (rx_valid_w && (rx_msg_w == UCIE_SB_L1_ENTRY));
    assign rx_l2_entry_seen    = l2_seen_q      || (rx_valid_w && (rx_msg_w == UCIE_SB_L2_ENTRY));
    assign rx_wake_req_seen    = wake_seen_q    || (rx_valid_w && (rx_msg_w == UCIE_SB_WAKE_REQ));
    assign rx_retrain_req_seen = retrain_seen_q || (rx_valid_w && (rx_msg_w == UCIE_SB_RETRAIN_REQ));
    assign sb_timeout_err      = timeout_err_q;

    assign sb_tx_out = tx_pkt_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            sb_tx_st_q     <= SB_TX_IDLE;
            tx_pkt_q       <= '0;
            timeout_cnt_q  <= 8'd0;
            awaiting_rsp_q <= 1'b0;
            timeout_err_q  <= 1'b0;
            clk_req_seen_q <= 1'b0;
            clk_ack_seen_q <= 1'b0;
            param_seen_q   <= 1'b0;
            l1_seen_q      <= 1'b0;
            l2_seen_q      <= 1'b0;
            wake_seen_q    <= 1'b0;
            retrain_seen_q <= 1'b0;
        end else begin
            // Clear sticky flags on LTSSM stage transition
            if (clear_sticky_events) begin
                clk_req_seen_q <= 1'b0;
                clk_ack_seen_q <= 1'b0;
                param_seen_q   <= 1'b0;
                l1_seen_q      <= 1'b0;
                l2_seen_q      <= 1'b0;
                wake_seen_q    <= 1'b0;
                retrain_seen_q <= 1'b0;
                timeout_err_q  <= 1'b0;
                awaiting_rsp_q <= 1'b0;
                timeout_cnt_q  <= 8'd0;
            end else begin
                if (rx_valid_w) begin
                    case (rx_msg_w)
                        UCIE_SB_CLK_REQ:     clk_req_seen_q <= 1'b1;
                        UCIE_SB_CLK_ACK:     clk_ack_seen_q <= 1'b1;
                        UCIE_SB_PARAM_EXCH:  param_seen_q   <= 1'b1;
                        UCIE_SB_L1_ENTRY:    l1_seen_q      <= 1'b1;
                        UCIE_SB_L2_ENTRY:    l2_seen_q      <= 1'b1;
                        UCIE_SB_WAKE_REQ:    wake_seen_q    <= 1'b1;
                        UCIE_SB_RETRAIN_REQ: retrain_seen_q <= 1'b1;
                        default: ;
                    endcase
                    awaiting_rsp_q <= 1'b0;
                    timeout_cnt_q  <= 8'd0;
                end else if (awaiting_rsp_q) begin
                    if (timeout_cnt_q >= 8'(RESP_TIMEOUT_CYCLES)) begin
                        timeout_err_q <= 1'b1;
                    end else begin
                        timeout_cnt_q <= timeout_cnt_q + 8'd1;
                    end
                end
            end

            case (sb_tx_st_q)
                SB_TX_IDLE: begin
                    tx_pkt_q <= '0;
                    if (tx_req_valid && (tx_req_msg != UCIE_SB_NOP)) begin
                        tx_pkt_q.valid      <= 1'b1;
                        tx_pkt_q.msg        <= tx_req_msg;
                        tx_pkt_q.param_data <= {die_id, tx_req_param[14:0]};
                        tx_pkt_q.lane_mask  <= tx_req_lane_mask;
                        tx_pkt_q.fec_mode   <= local_fec_mode;
                        sb_tx_st_q          <= SB_TX_DRIVING;
                        awaiting_rsp_q      <= 1'b1;
                        timeout_cnt_q       <= 8'd0;
                    end
                end
                SB_TX_DRIVING: begin
                    tx_pkt_q.valid <= 1'b0;
                    sb_tx_st_q     <= SB_TX_COOLDWN;
                end
                SB_TX_COOLDWN: begin
                    tx_pkt_q   <= '0;
                    sb_tx_st_q <= SB_TX_IDLE;
                end
                default: begin
                    sb_tx_st_q <= SB_TX_IDLE;
                end
            endcase
        end
    end

endmodule
