// SPDX-License-Identifier: Apache-2.0

module tb_ucie_replay_wrap;
    import VX_ucie_pkg::*;

    logic clk = 1'b0;
    logic reset = 1'b1;
    logic push_valid = 1'b0;
    logic push_ready;
    ucie_flit_256b_t push_flit = '0;
    logic rx_ack_valid = 1'b0;
    logic [7:0] rx_ack_seq = '0;
    logic rx_nak_valid = 1'b0;
    logic [7:0] rx_nak_seq = '0;
    logic replay_valid;
    logic replay_ready = 1'b0;
    ucie_flit_256b_t replay_flit;
    logic replay_active;
    logic [7:0] tx_next_seq;
    logic [7:0] tx_ack_seq;
    logic [7:0] occupancy;
    int checks_passed = 0;

    VX_ucie_replay_buf #(.RETRY_ENTRIES(128)) dut (
        .clk(clk),
        .reset(reset),
        .link_reset(1'b0),
        .push_valid(push_valid),
        .push_ready(push_ready),
        .push_flit(push_flit),
        .rx_ack_valid(rx_ack_valid),
        .rx_ack_seq(rx_ack_seq),
        .rx_nak_valid(rx_nak_valid),
        .rx_nak_seq(rx_nak_seq),
        .replay_timeout_pulse(1'b0),
        .replay_valid(replay_valid),
        .replay_ready(replay_ready),
        .replay_flit(replay_flit),
        .replay_active(replay_active),
        .tx_next_seq(tx_next_seq),
        .tx_ack_seq(tx_ack_seq),
        .occupancy_out(occupancy),
        .buffer_full(),
        .retrain_escalate(),
        .replay_events_out(),
        .tx_retries_out()
    );

    task automatic cycle;
        #1 clk = 1'b1;
        #1 clk = 1'b0;
    endtask

    task automatic check(input logic condition, input string message);
        assert (condition) else $fatal(1, "%s", message);
        checks_passed++;
    endtask

    task automatic push(input logic [7:0] seq_num);
        check(push_ready && tx_next_seq == seq_num, "Wrong push sequence");
        push_flit.valid = 1'b1;
        push_flit.hdr.seq_num = seq_num;
        push_flit.slots[0][7:0] = seq_num ^ 8'ha5;
        push_valid = 1'b1;
        cycle();
        push_valid = 1'b0;
    endtask

    task automatic ack(input logic [7:0] seq_num);
        rx_ack_seq = seq_num;
        rx_ack_valid = 1'b1;
        cycle();
        rx_ack_valid = 1'b0;
    endtask

    initial begin
        cycle();
        reset = 1'b0;
        for (int i = 0; i < 254; ++i) begin
            push(8'(i));
            ack(8'(i + 1));
        end
        push(8'd254);
        push(8'd255);
        push(8'd0);
        push(8'd1);
        check(occupancy == 4 && tx_ack_seq == 254 && tx_next_seq == 2, "Replay window did not cross sequence wrap");

        rx_nak_seq = 8'd254;
        rx_nak_valid = 1'b1;
        cycle();
        rx_nak_valid = 1'b0;
        check(replay_active && replay_valid && replay_flit.hdr.seq_num == 254, "NAK did not start replay at the window tail");

        ack(8'd253);
        check(replay_active && occupancy == 4 && tx_ack_seq == 254, "Stale ACK moved the live replay window");

        // ACK 1 covers wire flits 254, 255 and 0; the stalled replay must skip them.
        ack(8'd1);
        check(replay_active && replay_valid && occupancy == 1 && tx_ack_seq == 1 &&
                replay_flit.hdr.seq_num == 1 && replay_flit.slots[0][7:0] == 8'ha4, "Cumulative ACK did not steer replay to the retained flit");

        replay_ready = 1'b1;
        cycle();
        check(!replay_active && !replay_valid && occupancy == 1, "Replay did not stop at the end of its window");

        ack(8'd2);
        check(occupancy == 0 && tx_ack_seq == tx_next_seq, "Final ACK did not drain the window");

        // At the maximum supported window size, both occupancy and the
        // cumulative distance remain representable across modulo-256 wrap.
        for (int i = 0; i < 128; ++i) begin
            push(8'(2 + i));
        end
        check(occupancy == 8'd128 && !push_ready, "Replay window reached its supported capacity");
        ack(8'd130);
        check(occupancy == 0 && tx_ack_seq == 8'd130 && push_ready,
              "Cumulative ACK drained the maximum-depth window");
        $display("[tb_ucie_replay_wrap] PASS: stalled replay preserved the surviving flit across cumulative ACK");
        $display("[tb_ucie_replay_wrap] CHECKS_PASSED=%0d CHECKS_FAILED=0 SVA_FAILURES=0", checks_passed);
        $finish;
    end
endmodule
