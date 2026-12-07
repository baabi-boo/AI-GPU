// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_ack_nak_ctrl #(
    parameter int REPLAY_TIMEOUT_CYCLES = 64,
    parameter int ACK_COALESCE_CYCLES   = 4
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              link_up,
    input  logic                              link_reset,
    // Checked RX flit from VX_ucie_crc_chk
    input  logic                              rx_chk_valid,
    output logic                              rx_chk_ready,
    input  VX_ucie_pkg::ucie_flit_256b_t      rx_chk_flit,
    input  logic                              rx_hdr_crc_err,
    input  logic                              rx_payload_crc_err,
    // Accepted in-order data flit forwarded to deframer
    output logic                              rx_accept_valid,
    input  logic                              rx_accept_ready,
    output VX_ucie_pkg::ucie_flit_256b_t      rx_accept_flit,
    // Decoded peer ACK/NAK feedback to local TX replay buffer
    output logic                              peer_ack_valid,
    output logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] peer_ack_seq,
    output logic                              peer_nak_valid,
    output logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] peer_nak_seq,
    // Decoded peer credit return to credit manager
    output logic                              peer_cred_ret_valid,
    output logic [VX_ucie_pkg::UCIE_CREDIT_VCS-1:0][3:0] peer_cred_ret_vec,
    // Local ACK/NAK generation toward TX path (piggyback + standalone control flit)
    output logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] local_ack_seq,
    output logic                              piggy_ack_valid,
    input  logic                              piggy_ack_consumed,
    output logic                              ctrl_flit_valid,
    input  logic                              ctrl_flit_ready,
    output logic                              ctrl_flit_is_nak,
    output logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] ctrl_flit_seq,
    // Replay timeout trigger when local TX has unacknowledged flits
    input  logic                              tx_inflight_nonempty,
    output logic                              replay_timeout_pulse,
    // Telemetry & status
    output logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] rx_exp_seq_out,
    output logic                              crc_err_latched_out,
    output logic [31:0]                       rx_crc_errors_out,
    output logic [31:0]                       ack_count_out,
    output logic [31:0]                       nak_count_out,
    output logic [31:0]                       nak_recv_out
);
    import VX_ucie_pkg::*;

    `STATIC_ASSERT(REPLAY_TIMEOUT_CYCLES >= 8, ("REPLAY_TIMEOUT_CYCLES must be >= 8"))

    logic [UCIE_SEQ_W-1:0] rx_exp_seq_q;
    logic                  nak_recovery_q;
    logic                  pend_ack_q;
    logic                  pend_nak_q;
    logic [7:0]            ack_coalesce_cnt_q;
    logic [15:0]           replay_timer_q;
    logic                  replay_to_pulse_q;
    logic                  crc_err_latched_q;

    logic [31:0]           rx_crc_err_cnt_q;
    logic [31:0]           ack_sent_cnt_q;
    logic [31:0]           nak_sent_cnt_q;
    logic [31:0]           nak_recv_cnt_q;

    logic                  rx_any_crc_err_w;
    logic                  rx_has_data_w;
    logic                  rx_seq_match_w;
    logic                  rx_accept_en_w;

    assign rx_any_crc_err_w = rx_hdr_crc_err || rx_payload_crc_err;
    assign rx_has_data_w    = |rx_chk_flit.hdr.slot_valid_mask;
    assign rx_seq_match_w   = (rx_chk_flit.hdr.seq_num == rx_exp_seq_q);

    // Only data-bearing flits that pass CRC and match rx_exp_seq_q advance to the deframer
    assign rx_accept_en_w  = rx_chk_valid && !rx_any_crc_err_w && rx_has_data_w && rx_seq_match_w;
    assign rx_accept_valid = rx_accept_en_w;
    assign rx_accept_flit  = rx_chk_flit;
    assign rx_chk_ready    = rx_accept_en_w ? rx_accept_ready : 1'b1;

    // Peer ACK/NAK/credit extraction (qualified by rx_chk_ready so stalled flits are consumed once)
    assign peer_ack_valid      = rx_chk_valid && rx_chk_ready && !rx_hdr_crc_err && rx_chk_flit.hdr.ack_valid;
    assign peer_ack_seq        = rx_chk_flit.hdr.ack_seq;
    assign peer_nak_valid      = rx_chk_valid && rx_chk_ready && !rx_hdr_crc_err && rx_chk_flit.hdr.nak_valid;
    assign peer_nak_seq        = rx_chk_flit.hdr.ack_seq;
    // A replay preserves the original credit-return delta. Retire the
    // delta only with accepted data, or with a standalone control header.
    assign peer_cred_ret_valid = rx_chk_valid && rx_chk_ready && !rx_hdr_crc_err &&
                                 (!rx_has_data_w || rx_accept_en_w);
    assign peer_cred_ret_vec   = rx_chk_flit.hdr.credit_return;

    // Piggyback ACK onto outgoing TX data flits whenever available
    assign local_ack_seq   = rx_exp_seq_q;
    assign piggy_ack_valid = pend_ack_q;

    // Standalone control flit: immediate for NAK, or after coalesce timer for ACK
    assign ctrl_flit_valid  = link_up && (pend_nak_q || (pend_ack_q && (ack_coalesce_cnt_q >= 8'(ACK_COALESCE_CYCLES))));
    assign ctrl_flit_is_nak = pend_nak_q;
    assign ctrl_flit_seq    = rx_exp_seq_q;

    assign replay_timeout_pulse = replay_to_pulse_q;
    assign rx_exp_seq_out       = rx_exp_seq_q;
    assign crc_err_latched_out  = crc_err_latched_q;
    assign rx_crc_errors_out    = rx_crc_err_cnt_q;
    assign ack_count_out        = ack_sent_cnt_q;
    assign nak_count_out        = nak_sent_cnt_q;
    assign nak_recv_out         = nak_recv_cnt_q;

    always_ff @(posedge clk) begin
        if (reset || link_reset) begin
            rx_exp_seq_q       <= 8'd0;
            nak_recovery_q     <= 1'b0;
            pend_ack_q         <= 1'b0;
            pend_nak_q         <= 1'b0;
            ack_coalesce_cnt_q <= 8'd0;
            replay_timer_q     <= 16'd0;
            replay_to_pulse_q  <= 1'b0;
            crc_err_latched_q  <= 1'b0;
            rx_crc_err_cnt_q   <= 32'd0;
            ack_sent_cnt_q     <= 32'd0;
            nak_sent_cnt_q     <= 32'd0;
            nak_recv_cnt_q     <= 32'd0;
        end else begin
            logic rx_consumed;
            logic ctrl_sent;
            logic piggy_sent;

            replay_to_pulse_q <= 1'b0;
            rx_consumed       = rx_chk_valid && rx_chk_ready;
            ctrl_sent         = ctrl_flit_valid && ctrl_flit_ready;
            piggy_sent        = piggy_ack_valid && piggy_ack_consumed;

            if (peer_nak_valid && rx_consumed) begin
                nak_recv_cnt_q <= nak_recv_cnt_q + 32'd1;
            end

            // Standalone or piggybacked ACK/NAK consumption bookkeeping
            if (ctrl_sent) begin
                if (pend_nak_q) begin
                    pend_nak_q     <= 1'b0;
                    nak_sent_cnt_q <= nak_sent_cnt_q + 32'd1;
                end else if (pend_ack_q) begin
                    pend_ack_q         <= 1'b0;
                    ack_coalesce_cnt_q <= 8'd0;
                    ack_sent_cnt_q     <= ack_sent_cnt_q + 32'd1;
                end
            end else if (piggy_sent) begin
                pend_ack_q         <= 1'b0;
                ack_coalesce_cnt_q <= 8'd0;
                ack_sent_cnt_q     <= ack_sent_cnt_q + 32'd1;
            end else if (pend_ack_q && (ack_coalesce_cnt_q < 8'(ACK_COALESCE_CYCLES))) begin
                ack_coalesce_cnt_q <= ack_coalesce_cnt_q + 8'd1;
            end

            // RX flit sequence & CRC evaluation
            if (rx_consumed) begin
                if (rx_any_crc_err_w) begin
                    crc_err_latched_q <= 1'b1;
                    rx_crc_err_cnt_q  <= rx_crc_err_cnt_q + 32'd1;
                    if (!nak_recovery_q) begin
                        pend_nak_q     <= 1'b1;
                        nak_recovery_q <= 1'b1;
                    end
                end else if (rx_has_data_w) begin
                    if (rx_seq_match_w) begin
                        rx_exp_seq_q       <= rx_exp_seq_q + 8'd1;
                        nak_recovery_q     <= 1'b0;
                        pend_ack_q         <= 1'b1;
                        ack_coalesce_cnt_q <= 8'd0;
                    end else begin
                        // Duplicate or out-of-order flit: request Go-Back-N from rx_exp_seq_q
                        if (!nak_recovery_q) begin
                            pend_nak_q     <= 1'b1;
                            nak_recovery_q <= 1'b1;
                        end
                    end
                end
            end

            // Replay timeout timer for unacknowledged TX flits
            if (!link_up || !tx_inflight_nonempty || (peer_ack_valid && rx_consumed)) begin
                replay_timer_q <= 16'd0;
            end else begin
                if (replay_timer_q >= 16'(REPLAY_TIMEOUT_CYCLES)) begin
                    replay_timer_q    <= 16'd0;
                    replay_to_pulse_q <= 1'b1;
                end else begin
                    replay_timer_q <= replay_timer_q + 16'd1;
                end
            end
        end
    end

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset && !link_reset) begin
            assert (!(rx_accept_valid && (rx_hdr_crc_err || rx_payload_crc_err)))
                else $error("VX_ucie_ack_nak_ctrl: accepted flit with CRC error");
            assert (!(rx_accept_valid && (rx_accept_flit.hdr.seq_num != rx_exp_seq_q)))
                else $error("VX_ucie_ack_nak_ctrl: out-of-order flit accepted");
        end
    end
`endif

endmodule
