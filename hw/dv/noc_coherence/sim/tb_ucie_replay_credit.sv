// SPDX-License-Identifier: Apache-2.0
module tb_ucie_replay_credit;
    import VX_ucie_pkg::*;

    bit clk, reset = 1, valid, bad_header, bad_payload, consume;
    bit allow_delivery = 1;
    logic [UCIE_CREDIT_VCS-1:0][3:0] credit_delta;
    logic [UCIE_CREDIT_VCS-1:0][UCIE_CREDIT_CNT_W-1:0] credits;
    logic credit_valid, ready, accepted;
    logic [UCIE_SEQ_W-1:0] expected_seq;
    logic [31:0] returned;
    ucie_flit_256b_t wire_flit = '0;
    int passed = 0;

    VX_ucie_ack_nak_ctrl ack (
        .clk, .reset, .link_up(1'b1), .link_reset(1'b0),
        .rx_chk_valid(valid), .rx_chk_ready(ready), .rx_chk_flit(wire_flit),
        .rx_hdr_crc_err(bad_header), .rx_payload_crc_err(bad_payload),
        .rx_accept_valid(accepted), .rx_accept_ready(allow_delivery), .rx_accept_flit(),
        .peer_ack_valid(), .peer_ack_seq(), .peer_nak_valid(), .peer_nak_seq(),
        .peer_cred_ret_valid(credit_valid), .peer_cred_ret_vec(credit_delta),
        .local_ack_seq(), .piggy_ack_valid(), .piggy_ack_consumed(1'b0),
        .ctrl_flit_valid(), .ctrl_flit_ready(1'b1), .ctrl_flit_is_nak(), .ctrl_flit_seq(),
        .tx_inflight_nonempty(1'b0), .replay_timeout_pulse(), .rx_exp_seq_out(expected_seq),
        .crc_err_latched_out(), .rx_crc_errors_out(), .ack_count_out(), .nak_count_out(), .nak_recv_out()
    );
    VX_ucie_credit_mgr #(.CREDIT_INIT(8)) credit_mgr (
        .clk, .reset, .link_up(1'b1), .credit_reset(1'b0),
        .tx_consume_en(consume), .tx_consume_vc(2'd0), .tx_vc_has_credit(), .tx_credits_avail(credits),
        .rx_ret_valid(credit_valid), .rx_ret_credits(credit_delta),
        .rx_release_en(1'b0), .rx_release_vc(2'd0),
        .tx_hdr_ret_ack(1'b0), .tx_hdr_ret_vec(), .credit_ret_urgent(),
        .tx_stall_sample(1'b0), .credit_stalls_out(), .credits_consumed_out(), .credits_returned_out()
    );

    // Score additive credits actually delivered on the peer-return interface.
    // The manager's returned telemetry instead counts local slot releases.
    always_ff @(posedge clk) begin
        if (reset) returned <= '0;
        else if (credit_valid) returned <= returned + 32'(credit_delta[0]);
    end

    task automatic cycle;
        #1 clk = 1;
        #1 clk = 0;
        #1;
    endtask
    task automatic check(input logic good, input string name);
        if (!good) $fatal(1, "%s", name);
        ++passed;
    endtask

    initial begin
        cycle();
        reset = 0;
        consume = 1;
        repeat (4) cycle();
        consume = 0;
        check(credits[0] == 4 && returned == 0, "test starts below credit saturation");

        valid = 1;
        wire_flit.valid = 1;
        wire_flit.hdr.slot_valid_mask = 4'b1001;
        wire_flit.hdr.credit_return[0] = 4'd1;
        bad_payload = 1;
        #1;
        check(ready && !accepted && !credit_valid, "bad payload must not grant its header delta");
        cycle();
        check(credits[0] == 4 && expected_seq == 0, "corrupt original left credit and sequence unchanged");

        bad_payload = 0;
        allow_delivery = 0;
        #1;
        check(accepted && !ready && !credit_valid, "backpressure prevents replay credit consumption");
        repeat (3) cycle();
        check(credits[0] == 4 && expected_seq == 0, "stalled replay did not duplicate credit");
        allow_delivery = 1;
        cycle();
        check(credits[0] == 5 && returned == 1 && expected_seq == 1, "clean replay grants exactly one credit");

        cycle();  // Same wire sequence is now a stale duplicate.
        check(credits[0] == 5 && returned == 1 && expected_seq == 1, "duplicate data grants no credit");
        wire_flit.hdr.seq_num = 8'd3;
        cycle();
        check(credits[0] == 5 && returned == 1 && expected_seq == 1, "out-of-order data grants no credit");

        wire_flit.hdr.slot_valid_mask = '0;
        wire_flit.hdr.credit_return[0] = 4'd2;
        bad_header = 1;
        cycle();
        check(credits[0] == 5 && returned == 1, "corrupt control header grants no credit");
        bad_header = 0;
        cycle();
        check(credits[0] == 7 && returned == 3 && expected_seq == 1, "standalone control grants its two credits");

        $display("CHECKS_PASSED=%0d CHECKS_FAILED=0 SVA_FAILURES=0", passed);
        $finish;
    end
endmodule
