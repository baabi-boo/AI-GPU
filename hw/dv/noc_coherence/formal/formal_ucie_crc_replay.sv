// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_formal_crc_replay
    import VX_ucie_pkg::*;
#(
    parameter int NUM_VCS     = UCIE_CREDIT_VCS,
    parameter int CREDIT_INIT = 4,
    parameter int CNT_W       = UCIE_CREDIT_CNT_W,
    parameter bit CHECK_CRC   = 1'b1,
    parameter bit CHECK_CTRL  = 1'b1,
    parameter int CRC_CASE = -1
) (
    input  logic                                clk,
    input  logic                                reset,
    // Symbolic inputs for CRC-16 / CRC-32C end-to-end check
    input  ucie_flit_256b_hdr_t                 sym_flit_hdr,
    input  logic [UCIE_SLOT_BITS-1:0]           sym_slot0_data,
    input  ucie_fec_mode_e                      sym_fec_mode,
    input  logic [1:0]                          sym_err_mode, // 0=clean, 1=hdr 1b, 2=payload 1b, 3=trailer 1b
    input  logic [6:0]                          sym_hdr_bit_idx,
    input  logic [8:0]                          sym_pay_bit_idx,
    input  logic [4:0]                          sym_trl_bit_idx,
    // Symbolic inputs for VX_ucie_credit_mgr
    input  logic                                sym_cred_link_up,
    input  logic                                sym_cred_reset,
    input  logic                                sym_tx_consume_en,
    input  logic [1:0]                          sym_tx_consume_vc,
    input  logic                                sym_rx_ret_valid,
    input  logic [NUM_VCS-1:0][3:0]             sym_rx_ret_credits,
    input  logic                                sym_rx_rel_en,
    input  logic [1:0]                          sym_rx_rel_vc,
    input  logic                                sym_tx_hdr_ret_ack,
    input  logic                                sym_tx_stall_sample,
    // Symbolic inputs for VX_ucie_ack_nak_ctrl
    input  logic                                sym_an_link_up,
    input  logic                                sym_an_link_reset,
    input  logic                                sym_an_rx_valid,
    input  ucie_flit_256b_t                     sym_an_rx_flit,
    input  logic                                sym_an_hdr_crc_err,
    input  logic                                sym_an_pay_crc_err,
    input  logic                                sym_an_accept_ready,
    input  logic                                sym_an_ctrl_ready,
    input  logic                                sym_an_piggy_consumed,
    input  logic                                sym_an_tx_inflight,
    output logic                                formal_ok_out
);

    // -------------------------------------------------------------------------
    // 1. CRC-16 Header + CRC-32C Payload Generator & Symbolic Fault Checker
    // -------------------------------------------------------------------------
    logic [1:0] crc_mode;
    assign crc_mode = (CRC_CASE < 0) ? sym_err_mode : 2'(CRC_CASE);
    ucie_flit_256b_t flit_src;
    always_comb begin
        flit_src                     = '0;
        flit_src.valid               = 1'b1;
        flit_src.hdr                 = sym_flit_hdr;
        flit_src.hdr.slot_valid_mask = sym_flit_hdr.slot_valid_mask | 4'b0001;
        flit_src.slots[0]            = sym_slot0_data;
    end

    logic                    gen_out_valid;
    ucie_flit_256b_t         gen_flit_out;
    logic [UCIE_CRC16_W-1:0] gen_crc16_out;
    logic [UCIE_CRC32_W-1:0] gen_crc32_out;

    VX_ucie_crc_gen #(
        .PIPE_STAGE (1'b0)
    ) u_crc_gen (
        .clk              (clk),
        .reset            (reset),
        .in_valid         (1'b1),
        .in_ready         (),
        .flit_in          (flit_src),
        .fec_mode         (sym_fec_mode),
        .crc_err_inj_en   (1'b0),
        .crc_err_inj_hdr  (1'b0),
        .crc_err_inj_mask (32'd0),
        .out_valid        (gen_out_valid),
        .out_ready        (1'b1),
        .flit_out         (gen_flit_out),
        .crc16_out        (gen_crc16_out),
        .crc32_out        (gen_crc32_out),
        .crc_gen_cnt      (),
        .err_inj_cnt      ()
    );

    // Apply 0-bit clean or arbitrary 1-bit flip in header, payload slot[0], or trailer CRC32
    ucie_flit_256b_t flit_corrupted;
    logic [5:0]      hdr_field_bit;
    assign hdr_field_bit = 6'(sym_hdr_bit_idx - 7'd16);

    always_comb begin
        flit_corrupted = gen_flit_out;
        case (crc_mode)
            2'd0: begin
                flit_corrupted = gen_flit_out;
            end
            2'd1: begin
                if (sym_hdr_bit_idx < 7'd16) begin
                    flit_corrupted.hdr.hdr_crc16 = gen_flit_out.hdr.hdr_crc16 ^ (16'd1 << sym_hdr_bit_idx[3:0]);
                end else if (hdr_field_bit < 6'd16) begin
                    flit_corrupted.hdr.credit_return = gen_flit_out.hdr.credit_return ^ (16'd1 << hdr_field_bit[3:0]);
                end else if (hdr_field_bit < 6'd28) begin
                    flit_corrupted.hdr.slot_types = gen_flit_out.hdr.slot_types ^ (12'd1 << (hdr_field_bit - 6'd16));
                end else if (hdr_field_bit < 6'd32) begin
                    flit_corrupted.hdr.slot_valid_mask = gen_flit_out.hdr.slot_valid_mask ^ (4'd1 << (hdr_field_bit - 6'd28));
                end else if (hdr_field_bit == 6'd32) begin
                    flit_corrupted.hdr.nak_valid = ~gen_flit_out.hdr.nak_valid;
                end else if (hdr_field_bit == 6'd33) begin
                    flit_corrupted.hdr.ack_valid = ~gen_flit_out.hdr.ack_valid;
                end else if (hdr_field_bit < 6'd42) begin
                    flit_corrupted.hdr.ack_seq = gen_flit_out.hdr.ack_seq ^ (8'd1 << (hdr_field_bit - 6'd34));
                end else if (hdr_field_bit < 6'd50) begin
                    flit_corrupted.hdr.seq_num = gen_flit_out.hdr.seq_num ^ (8'd1 << (hdr_field_bit - 6'd42));
                end else begin
                    flit_corrupted.hdr.proto = ucie_proto_e'(3'(gen_flit_out.hdr.proto) ^ (3'd1 << (hdr_field_bit - 6'd50)));
                end
            end
            2'd2: begin
                flit_corrupted.slots[0] = gen_flit_out.slots[0] ^ (512'd1 << sym_pay_bit_idx);
            end
            default: begin
                flit_corrupted.trailer_crc32 = gen_flit_out.trailer_crc32 ^ (32'd1 << sym_trl_bit_idx);
            end
        endcase
    end

    logic                    chk_valid, chk_hdr_err, chk_pay_err, chk_any_err;
    logic [UCIE_CRC16_W-1:0] chk_hdr_syn;
    logic [UCIE_CRC32_W-1:0] chk_crc32_calc;

    VX_ucie_crc_chk #(
        .PIPE_STAGE (1'b0)
    ) u_crc_chk (
        .clk               (clk),
        .reset             (reset),
        .in_valid          (gen_out_valid),
        .in_ready          (),
        .flit_in           (flit_corrupted),
        .fec_mode          (sym_fec_mode),
        .out_valid         (chk_valid),
        .out_ready         (1'b1),
        .flit_out          (),
        .hdr_crc_err       (chk_hdr_err),
        .payload_crc_err   (chk_pay_err),
        .crc_err_any       (chk_any_err),
        .last_hdr_syndrome (chk_hdr_syn),
        .last_crc32_calc   (chk_crc32_calc),
        .crc_pass_cnt      (),
        .crc_err_cnt       ()
    );

    // -------------------------------------------------------------------------
    // 2. UCIe 4-VC Credit Manager DUT + TX/RX Pending Return Shadow Model
    // -------------------------------------------------------------------------
    logic                          clean_tx_consume_en;
    logic [NUM_VCS-1:0]            tx_vc_has_credit;
    logic [NUM_VCS-1:0][CNT_W-1:0] tx_credits_avail;
    logic [NUM_VCS-1:0][3:0]       tx_hdr_ret_vec;
    logic                          credit_ret_urgent;
    logic [31:0]                   cred_stalls_out;
    logic [31:0]                   cred_consumed_out;
    logic [31:0]                   cred_returned_out;

    assign clean_tx_consume_en = sym_tx_consume_en && (tx_credits_avail[sym_tx_consume_vc] != '0);

    // Protocol-safe credit returns and RX release bounds
    logic                      clean_rx_ret_valid;
    logic [NUM_VCS-1:0][3:0]   clean_rx_ret_credits;
    logic                      clean_rx_rel_en;
    logic [NUM_VCS-1:0][CNT_W-1:0] ref_tx_cred_q;
    logic [NUM_VCS-1:0][CNT_W-1:0] ref_rx_pend_q;

    always_comb begin
        clean_rx_ret_valid   = sym_rx_ret_valid;
        clean_rx_ret_credits = '0;
        for (int v = 0; v < NUM_VCS; ++v) begin
            logic [CNT_W:0] max_ret;
            logic [CNT_W:0] dec_here;
            dec_here = (clean_tx_consume_en && (sym_tx_consume_vc == 2'(v))) ? (CNT_W+1)'(1) : '0;
            max_ret  = (CNT_W+1)'(CREDIT_INIT) - {1'b0, tx_credits_avail[v]} + dec_here;
            if ({1'b0, sym_rx_ret_credits[v]} <= max_ret) begin
                clean_rx_ret_credits[v] = sym_rx_ret_credits[v];
            end else begin
                clean_rx_ret_credits[v] = max_ret[3:0];
            end
        end
        clean_rx_rel_en = sym_rx_rel_en && (ref_rx_pend_q[sym_rx_rel_vc] < CNT_W'(CREDIT_INIT));
    end

    VX_ucie_credit_mgr #(
        .NUM_VCS     (NUM_VCS),
        .CREDIT_INIT (CREDIT_INIT),
        .CNT_W       (CNT_W)
    ) u_credit_mgr (
        .clk                  (clk),
        .reset                (reset),
        .link_up              (sym_cred_link_up),
        .credit_reset         (sym_cred_reset),
        .tx_consume_en        (clean_tx_consume_en),
        .tx_consume_vc        (sym_tx_consume_vc),
        .tx_vc_has_credit     (tx_vc_has_credit),
        .tx_credits_avail     (tx_credits_avail),
        .rx_ret_valid         (clean_rx_ret_valid),
        .rx_ret_credits       (clean_rx_ret_credits),
        .rx_release_en        (clean_rx_rel_en),
        .rx_release_vc        (sym_rx_rel_vc),
        .tx_hdr_ret_ack       (sym_tx_hdr_ret_ack),
        .tx_hdr_ret_vec       (tx_hdr_ret_vec),
        .credit_ret_urgent    (credit_ret_urgent),
        .tx_stall_sample      (sym_tx_stall_sample),
        .credit_stalls_out    (cred_stalls_out),
        .credits_consumed_out (cred_consumed_out),
        .credits_returned_out (cred_returned_out)
    );

    logic [31:0] ref_cons_cnt_q;
    logic [31:0] ref_ret_cnt_q;

    always_ff @(posedge clk) begin
        if (reset || sym_cred_reset) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                ref_tx_cred_q[v] <= CNT_W'(CREDIT_INIT);
                ref_rx_pend_q[v] <= {CNT_W{1'b0}};
            end
            ref_cons_cnt_q <= 32'd0;
            ref_ret_cnt_q  <= 32'd0;
        end else begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                logic             dec_h;
                logic [CNT_W-1:0] inc_h;
                logic             rel_h;
                logic [CNT_W-1:0] ack_h;
                dec_h = clean_tx_consume_en && (sym_tx_consume_vc == 2'(v));
                inc_h = clean_rx_ret_valid ? {1'b0, clean_rx_ret_credits[v]} : {CNT_W{1'b0}};
                ref_tx_cred_q[v] <= ref_tx_cred_q[v] + inc_h - {{(CNT_W-1){1'b0}}, dec_h};

                rel_h = clean_rx_rel_en && (sym_rx_rel_vc == 2'(v));
                ack_h = sym_tx_hdr_ret_ack ? {1'b0, tx_hdr_ret_vec[v]} : {CNT_W{1'b0}};
                ref_rx_pend_q[v] <= ref_rx_pend_q[v] + {{(CNT_W-1){1'b0}}, rel_h} - ack_h;
            end
            if (clean_tx_consume_en) begin
                ref_cons_cnt_q <= ref_cons_cnt_q + 32'd1;
            end
            if (clean_rx_rel_en) begin
                ref_ret_cnt_q <= ref_ret_cnt_q + 32'd1;
            end
        end
    end

    // -------------------------------------------------------------------------
    // 3. UCIe ACK/NAK Controller DUT + Modulo-256 Sequence Shadow Model
    // -------------------------------------------------------------------------
    localparam int REPLAY_TO_CYC = 8;

    logic                            an_rx_ready;
    logic                            an_accept_valid;
    ucie_flit_256b_t                 an_accept_flit;
    logic                            an_peer_ack_valid;
    logic [UCIE_SEQ_W-1:0]           an_peer_ack_seq;
    logic                            an_peer_nak_valid;
    logic [UCIE_SEQ_W-1:0]           an_peer_nak_seq;
    logic                            an_peer_cred_valid;
    logic [UCIE_CREDIT_VCS-1:0][3:0] an_peer_cred_vec;
    logic [UCIE_SEQ_W-1:0]           an_local_ack_seq;
    logic                            an_piggy_ack_valid;
    logic                            an_ctrl_flit_valid;
    logic                            an_ctrl_flit_is_nak;
    logic [UCIE_SEQ_W-1:0]           an_ctrl_flit_seq;
    logic                            an_replay_to_pulse;
    logic [UCIE_SEQ_W-1:0]           an_rx_exp_seq;
    logic                            an_crc_latched;
    logic [31:0]                     an_rx_crc_errs;
    logic [31:0]                     an_ack_cnt;
    logic [31:0]                     an_nak_cnt;
    logic [31:0]                     an_nak_recv;

    VX_ucie_ack_nak_ctrl #(
        .REPLAY_TIMEOUT_CYCLES (REPLAY_TO_CYC),
        .ACK_COALESCE_CYCLES   (2)
    ) u_ack_nak (
        .clk                  (clk),
        .reset                (reset),
        .link_up              (sym_an_link_up),
        .link_reset           (sym_an_link_reset),
        .rx_chk_valid         (sym_an_rx_valid),
        .rx_chk_ready         (an_rx_ready),
        .rx_chk_flit          (sym_an_rx_flit),
        .rx_hdr_crc_err       (sym_an_hdr_crc_err),
        .rx_payload_crc_err   (sym_an_pay_crc_err),
        .rx_accept_valid      (an_accept_valid),
        .rx_accept_ready      (sym_an_accept_ready),
        .rx_accept_flit       (an_accept_flit),
        .peer_ack_valid       (an_peer_ack_valid),
        .peer_ack_seq         (an_peer_ack_seq),
        .peer_nak_valid       (an_peer_nak_valid),
        .peer_nak_seq         (an_peer_nak_seq),
        .peer_cred_ret_valid  (an_peer_cred_valid),
        .peer_cred_ret_vec    (an_peer_cred_vec),
        .local_ack_seq        (an_local_ack_seq),
        .piggy_ack_valid      (an_piggy_ack_valid),
        .piggy_ack_consumed   (sym_an_piggy_consumed),
        .ctrl_flit_valid      (an_ctrl_flit_valid),
        .ctrl_flit_ready      (sym_an_ctrl_ready),
        .ctrl_flit_is_nak     (an_ctrl_flit_is_nak),
        .ctrl_flit_seq        (an_ctrl_flit_seq),
        .tx_inflight_nonempty (sym_an_tx_inflight),
        .replay_timeout_pulse (an_replay_to_pulse),
        .rx_exp_seq_out       (an_rx_exp_seq),
        .crc_err_latched_out  (an_crc_latched),
        .rx_crc_errors_out    (an_rx_crc_errs),
        .ack_count_out        (an_ack_cnt),
        .nak_count_out        (an_nak_cnt),
        .nak_recv_out         (an_nak_recv)
    );

    logic [UCIE_SEQ_W-1:0] prev_exp_seq_q;
    logic                  prev_seq_advanced_q;
    logic                  prev_wrap_255_to_0_q;
    logic                  prev_dup_rejected_q;
    logic                  prev_crc_nak_q;
    logic [31:0]           prev_crc_errs_q;
    logic [31:0]           prev_ack_cnt_q;
    logic [31:0]           prev_nak_cnt_q;

    always_ff @(posedge clk) begin
        if (reset || sym_an_link_reset) begin
            prev_exp_seq_q       <= 8'd0;
            prev_seq_advanced_q  <= 1'b0;
            prev_wrap_255_to_0_q <= 1'b0;
            prev_dup_rejected_q  <= 1'b0;
            prev_crc_nak_q       <= 1'b0;
            prev_crc_errs_q      <= 32'd0;
            prev_ack_cnt_q       <= 32'd0;
            prev_nak_cnt_q       <= 32'd0;
        end else begin
            logic rx_cons;
            logic has_dat;
            logic no_err;
            rx_cons = sym_an_rx_valid && an_rx_ready;
            has_dat = |sym_an_rx_flit.hdr.slot_valid_mask;
            no_err  = !sym_an_hdr_crc_err && !sym_an_pay_crc_err;

            prev_exp_seq_q       <= an_rx_exp_seq;
            prev_seq_advanced_q  <= rx_cons && no_err && has_dat && (sym_an_rx_flit.hdr.seq_num == an_rx_exp_seq);
            prev_wrap_255_to_0_q <= rx_cons && no_err && has_dat && (an_rx_exp_seq == 8'd255) &&
                                    (sym_an_rx_flit.hdr.seq_num == 8'd255);
            prev_dup_rejected_q  <= rx_cons && no_err && has_dat && (sym_an_rx_flit.hdr.seq_num != an_rx_exp_seq);
            prev_crc_nak_q       <= rx_cons && !no_err;
            prev_crc_errs_q      <= an_rx_crc_errs;
            prev_ack_cnt_q       <= an_ack_cnt;
            prev_nak_cnt_q       <= an_nak_cnt;
        end
    end

    assign formal_ok_out =
        (!CHECK_CRC || (chk_valid && ((crc_mode == 2'd0) ? !chk_any_err : chk_any_err))) &&
        (!CHECK_CTRL || !(an_accept_valid && (sym_an_hdr_crc_err || sym_an_pay_crc_err)));

    // -------------------------------------------------------------------------
    // Formal proofs and reachability covers
    // -------------------------------------------------------------------------
`ifdef FORMAL
    if (CHECK_CRC) begin : g_crc_formal
        always_comb begin
            assume (int'(sym_hdr_bit_idx) < (16 + 53));
            assume (sym_fec_mode inside {UCIE_FEC_NONE, UCIE_FEC_LITE, UCIE_FEC_FULL});
            // --- 1. CRC-16 & CRC-32C End-to-End Correctness ---
            assert (gen_out_valid);
            assert (chk_valid);
            assert (gen_flit_out.hdr.hdr_crc16 == gen_crc16_out);
            assert (gen_flit_out.trailer_crc32 == gen_crc32_out);

            if (crc_mode == 2'd0) begin
                assert (!chk_hdr_err);
                assert (!chk_pay_err);
                assert (!chk_any_err);
            end else if (crc_mode == 2'd1) begin
                assert (chk_hdr_err);
                assert (chk_any_err);
            end else if (crc_mode == 2'd2) begin
                assert (chk_pay_err);
                assert (chk_any_err);
            end else begin
                assert (chk_pay_err);
                assert (chk_any_err);
            end

            if (CRC_CASE < 0 || CRC_CASE == 0) cover ((crc_mode == 2'd0) && !chk_any_err && (sym_slot0_data != '0));
            if (CRC_CASE < 0 || CRC_CASE == 1) cover ((crc_mode == 2'd1) && chk_hdr_err && (sym_hdr_bit_idx >= 7'd16));
            if (CRC_CASE < 0 || CRC_CASE == 2) cover ((crc_mode == 2'd2) && chk_pay_err && (sym_pay_bit_idx >= 9'd256));
            if (CRC_CASE < 0 || CRC_CASE == 3) cover ((crc_mode == 2'd3) && chk_pay_err);
        end
    end

    if (CHECK_CTRL) begin : g_ctrl_formal
        logic [1:0] f_cyc_q = 2'd0;

        always_comb assume (reset == (f_cyc_q < 2'd2));

        always @(posedge clk) begin
            if (f_cyc_q < 2'd2) f_cyc_q <= f_cyc_q + 2'd1;

            if (!reset && (f_cyc_q >= 2'd2)) begin
                // --- 2. Credit Conservation Across All 4 VCs ---
                assert (cred_consumed_out == ref_cons_cnt_q);
                assert (cred_returned_out == ref_ret_cnt_q);
                for (int v = 0; v < NUM_VCS; ++v) begin
                    assert (int'(tx_credits_avail[v]) <= CREDIT_INIT);
                    assert (tx_credits_avail[v] == ref_tx_cred_q[v]);
                    assert (tx_vc_has_credit[v] == (sym_cred_link_up && (tx_credits_avail[v] != '0)));
                    assert (tx_hdr_ret_vec[v] <= 4'd15);
                    assert (int'(tx_hdr_ret_vec[v]) <= CREDIT_INIT);
                    assert (int'(ref_rx_pend_q[v]) <= CREDIT_INIT);
                    assert (tx_hdr_ret_vec[v] == ref_rx_pend_q[v][3:0]);
                end

                // --- 3. ACK/NAK Modulo-256 Progression & Duplicate/CRC Rejection ---
                assert (!(an_accept_valid && (sym_an_hdr_crc_err || sym_an_pay_crc_err)));
                assert (an_local_ack_seq == an_rx_exp_seq);
                assert (an_ctrl_flit_seq == an_rx_exp_seq);
                assert (an_rx_crc_errs >= prev_crc_errs_q);
                assert (an_ack_cnt >= prev_ack_cnt_q);
                assert (an_nak_cnt >= prev_nak_cnt_q);
                // Never forward peer ACK/NAK/credit feedback if header CRC failed
                if (sym_an_hdr_crc_err) begin
                    assert (!an_peer_ack_valid);
                    assert (!an_peer_nak_valid);
                    assert (!an_peer_cred_valid);
                end
                // A retry carries the same additive credit delta as the
                // original wire image. Do not apply it on failed delivery.
                if (sym_an_rx_valid && !sym_an_hdr_crc_err) begin
                    if (|sym_an_rx_flit.hdr.slot_valid_mask) begin
                        assert (an_peer_cred_valid == (an_accept_valid && sym_an_accept_ready));
                    end else begin
                        assert (an_peer_cred_valid);
                    end
                end else begin
                    assert (!an_peer_cred_valid);
                end
                if (an_accept_valid) begin
                    assert (|an_accept_flit.hdr.slot_valid_mask);
                    assert (an_accept_flit.hdr.seq_num == an_rx_exp_seq);
                end
                if (prev_seq_advanced_q) begin
                    assert (an_rx_exp_seq == (prev_exp_seq_q + 8'd1));
                end else begin
                    assert (an_rx_exp_seq == prev_exp_seq_q);
                end
                if (prev_wrap_255_to_0_q) begin
                    assert (an_rx_exp_seq == 8'd0);
                end
                if (prev_dup_rejected_q || prev_crc_nak_q) begin
                    assert (an_rx_exp_seq == prev_exp_seq_q);
                end
                if (prev_crc_nak_q) begin
                    assert (an_crc_latched);
                    assert (an_rx_crc_errs == (prev_crc_errs_q + 32'd1));
                end

                // Modulo-256 sequence ack-window algebraic wraparound proof (e.g. ack_seq=254, head=2 => 255,0,1 inside window)
                if (sym_an_rx_flit.hdr.ack_seq == 8'd254) begin
                    assert (ucie_seq_in_ack_window(8'd254, 8'd255, 8'd2));
                    assert (ucie_seq_in_ack_window(8'd254, 8'd0, 8'd2));
                    assert (ucie_seq_in_ack_window(8'd254, 8'd1, 8'd2));
                    assert (!ucie_seq_in_ack_window(8'd254, 8'd2, 8'd2));
                    assert (!ucie_seq_in_ack_window(8'd254, 8'd253, 8'd2));
                end

                cover (an_ctrl_flit_valid && an_ctrl_flit_is_nak && an_crc_latched);
                cover (an_accept_valid && (an_rx_exp_seq == 8'd2));
                cover ((sym_an_rx_flit.hdr.ack_seq == 8'd254) && ucie_seq_in_ack_window(8'd254, 8'd0, 8'd2));
                cover (prev_dup_rejected_q && an_ctrl_flit_valid && an_ctrl_flit_is_nak);
                cover (tx_credits_avail[0] == '0);
                cover ((tx_credits_avail[0] == CNT_W'(CREDIT_INIT)) && (cred_consumed_out > 32'd0));
                cover (credit_ret_urgent);
            end
        end
    end
`endif

endmodule
