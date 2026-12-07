// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_replay_buf #(
    parameter int RETRY_ENTRIES = VX_ucie_pkg::UCIE_SIM_RETRY_ENTRIES
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              link_reset,
    // Fresh TX data-bearing flit insertion (after seq_num assignment & CRC gen)
    input  logic                              push_valid,
    output logic                              push_ready,
    input  VX_ucie_pkg::ucie_flit_256b_t      push_flit,
    // Cumulative ACK retirement & NAK / timeout replay triggers
    input  logic                              rx_ack_valid,
    input  logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] rx_ack_seq,
    input  logic                              rx_nak_valid,
    input  logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] rx_nak_seq,
    input  logic                              replay_timeout_pulse,
    // Replay stream output (takes priority over fresh TX in link mux)
    output logic                              replay_valid,
    input  logic                              replay_ready,
    output VX_ucie_pkg::ucie_flit_256b_t      replay_flit,
    output logic                              replay_active,
    // Sequence status & escalation
    output logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] tx_next_seq,
    output logic [VX_ucie_pkg::UCIE_SEQ_W-1:0] tx_ack_seq,
    output logic [7:0]                        occupancy_out,
    output logic                              buffer_full,
    output logic                              retrain_escalate,
    output logic [31:0]                       replay_events_out,
    output logic [31:0]                       tx_retries_out
);
    import VX_ucie_pkg::*;

    // Keep outstanding sequence numbers within half the modulo-256 space.
    `STATIC_ASSERT(`IS_POW2(RETRY_ENTRIES) && (RETRY_ENTRIES >= 4) && (RETRY_ENTRIES <= 128),
                   ("RETRY_ENTRIES must be power of 2 in [4, 128]"))

    localparam int PTR_W = $clog2(RETRY_ENTRIES);

    ucie_flit_256b_t           buf_mem      [RETRY_ENTRIES];

    logic [PTR_W-1:0]          head_ptr_q;
    logic [PTR_W-1:0]          tail_ptr_q;
    logic [PTR_W-1:0]          replay_ptr_q;
    logic [PTR_W:0]            occ_cnt_q;

    logic [UCIE_SEQ_W-1:0]     next_seq_q;
    logic [UCIE_SEQ_W-1:0]     acked_seq_q;   // oldest unacknowledged sequence number
    logic                      replay_mode_q;
    logic [3:0]                retry_cnt_q;
    logic                      retrain_esc_q;

    logic [31:0]               replay_events_q;
    logic [31:0]               tx_retries_q;

    logic                    ack_advances_w;
    logic [UCIE_SEQ_W-1:0]   ack_delta_w;
    logic [PTR_W:0]          retire_cnt_w;
    logic                    trigger_replay_w;
    logic                    buf_full_w;
    logic                    buf_empty_w;

    assign buf_full_w  = (occ_cnt_q == (PTR_W+1)'(RETRY_ENTRIES));
    assign buf_empty_w = (occ_cnt_q == {(PTR_W+1){1'b0}});
    assign buffer_full = buf_full_w;
    assign push_ready  = !buf_full_w && !replay_mode_q;

    always_comb begin
        ack_advances_w = 1'b0;
        ack_delta_w    = 8'd0;
        retire_cnt_w   = {(PTR_W+1){1'b0}};
        if (rx_ack_valid && !buf_empty_w && (rx_ack_seq != acked_seq_q)) begin
            if (ucie_seq_in_ack_window(acked_seq_q, rx_ack_seq, next_seq_q + 8'd1)) begin
                ack_delta_w = rx_ack_seq - acked_seq_q;
                if ({1'b0, ack_delta_w} <= (9)'(occ_cnt_q)) begin
                    ack_advances_w = 1'b1;
                    retire_cnt_w   = ack_delta_w[PTR_W:0];
                end
            end
        end
    end

    // Trigger replay if NAK arrives for an in-flight flit, or replay timeout fires while unacked flits exist
    logic nak_hits_inflight_w;
    assign nak_hits_inflight_w = rx_nak_valid && !buf_empty_w &&
                                 ucie_seq_in_ack_window(acked_seq_q, rx_nak_seq, next_seq_q);
    assign trigger_replay_w    = !replay_mode_q && !buf_empty_w &&
                                 (nak_hits_inflight_w || replay_timeout_pulse);

    logic [PTR_W-1:0]        rptr_off_w;
    logic [PTR_W-1:0]        cur_rptr_w;
    logic [PTR_W:0]          cur_occ_w;
    logic                    rptr_retired_w;

    assign rptr_off_w     = replay_ptr_q - tail_ptr_q;
    assign rptr_retired_w = ack_advances_w && ({1'b0, rptr_off_w} < retire_cnt_w);
    assign cur_rptr_w     = rptr_retired_w ? (tail_ptr_q + retire_cnt_w[PTR_W-1:0]) : replay_ptr_q;
    assign cur_occ_w      = ack_advances_w ? (occ_cnt_q - retire_cnt_w) : occ_cnt_q;

    assign replay_valid  = replay_mode_q && (cur_occ_w != {(PTR_W+1){1'b0}});
    assign replay_flit   = buf_mem[cur_rptr_w];
    assign replay_active = replay_mode_q;

    assign tx_next_seq       = next_seq_q;
    assign tx_ack_seq        = acked_seq_q;
    assign occupancy_out     = 8'(occ_cnt_q);
    assign retrain_escalate  = retrain_esc_q;
    assign replay_events_out = replay_events_q;
    assign tx_retries_out    = tx_retries_q;

    always_ff @(posedge clk) begin
        if (reset || link_reset) begin
            head_ptr_q      <= '0;
            tail_ptr_q      <= '0;
            replay_ptr_q    <= '0;
            occ_cnt_q       <= '0;
            next_seq_q      <= 8'd0;
            acked_seq_q     <= 8'd0;
            replay_mode_q   <= 1'b0;
            retry_cnt_q     <= 4'd0;
            retrain_esc_q   <= 1'b0;
            replay_events_q <= 32'd0;
            tx_retries_q    <= 32'd0;
            for (int i = 0; i < RETRY_ENTRIES; ++i) begin
                buf_mem[i] <= '0;
            end
        end else begin
            logic                  do_push;
            logic [PTR_W-1:0]      new_tail_ptr;
            logic [PTR_W:0]        new_occ;
            logic [UCIE_SEQ_W-1:0] new_acked_seq;

            do_push       = push_valid && push_ready && push_flit.valid;
            new_tail_ptr  = tail_ptr_q;
            new_occ       = occ_cnt_q;
            new_acked_seq = acked_seq_q;

            // Step 1: Retire acknowledged flits from tail
            if (ack_advances_w) begin
                new_tail_ptr  = tail_ptr_q + retire_cnt_w[PTR_W-1:0];
                new_occ       = occ_cnt_q - retire_cnt_w;
                new_acked_seq = rx_ack_seq;
                tail_ptr_q    <= new_tail_ptr;
                acked_seq_q   <= new_acked_seq;
                retry_cnt_q   <= 4'd0;
                retrain_esc_q <= 1'b0;
            end

            // Step 2: Insert newly transmitted data flit at head
            if (do_push) begin
                buf_mem[head_ptr_q] <= push_flit;
                head_ptr_q          <= head_ptr_q + PTR_W'(1);
                next_seq_q          <= next_seq_q + 8'd1;
                new_occ             = new_occ + (PTR_W+1)'(1);
            end

            occ_cnt_q <= new_occ;

            // Step 3: Manage Go-Back-N replay state machine
            if (replay_mode_q) begin
                if (new_occ == {(PTR_W+1){1'b0}}) begin
                    replay_mode_q <= 1'b0;
                    replay_ptr_q  <= new_tail_ptr;
                end else if (replay_valid && replay_ready) begin
                    tx_retries_q <= tx_retries_q + 32'd1;
                    if ((cur_rptr_w + PTR_W'(1)) == head_ptr_q) begin
                        replay_mode_q <= 1'b0;
                        replay_ptr_q  <= cur_rptr_w + PTR_W'(1);
                    end else begin
                        replay_ptr_q  <= cur_rptr_w + PTR_W'(1);
                    end
                end else begin
                    replay_ptr_q <= cur_rptr_w;
                end
            end else if (trigger_replay_w) begin
                // Determine starting replay pointer (after any same-cycle retire)
                logic [PTR_W-1:0] start_ptr;
                start_ptr = new_tail_ptr;
                if (nak_hits_inflight_w && !ack_advances_w) begin
                    logic [UCIE_SEQ_W-1:0] offset_seq;
                    offset_seq = rx_nak_seq - new_acked_seq;
                    if ({1'b0, offset_seq} < (9)'(new_occ)) begin
                        start_ptr = new_tail_ptr + offset_seq[PTR_W-1:0];
                    end
                end
                if (new_occ != {(PTR_W+1){1'b0}}) begin
                    replay_mode_q   <= 1'b1;
                    replay_ptr_q    <= start_ptr;
                    replay_events_q <= replay_events_q + 32'd1;
                    if (retry_cnt_q >= 4'(UCIE_MAX_RETRIES - 1)) begin
                        retrain_esc_q <= 1'b1;
                    end else begin
                        retry_cnt_q <= retry_cnt_q + 4'd1;
                    end
                end
            end
        end
    end

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset && !link_reset) begin
            assert (occ_cnt_q <= (PTR_W+1)'(RETRY_ENTRIES))
                else $error("VX_ucie_replay_buf: occupancy overflow");
            assert (head_ptr_q == (tail_ptr_q + occ_cnt_q[PTR_W-1:0]))
                else $error("VX_ucie_replay_buf: pointer/occupancy mismatch");
            assert (UCIE_SEQ_W'(next_seq_q - acked_seq_q) == UCIE_SEQ_W'(occ_cnt_q))
                else $error("VX_ucie_replay_buf: sequence span mismatch");
        end
    end
`endif

endmodule
