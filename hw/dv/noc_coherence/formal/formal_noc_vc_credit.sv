// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_formal_vc_credit
    import VX_noc_pkg::*;
#(
    parameter int NUM_PORTS = NOC_NUM_PORTS,
    parameter int NUM_VCS   = NOC_NUM_VCS,
    parameter int VC_DEPTH  = 4,
    parameter int CREDIT_W  = 3,
    parameter int AGE_REQS  = 8
) (
    input  logic                                            clk,
    input  logic                                            reset,
    // Symbolic inputs for VX_noc_credit_ctrl (guarded clean + unguarded fault-check)
    input  logic [NUM_PORTS-1:0]                            sym_tx_valid,
    input  noc_vn_e [NUM_PORTS-1:0]                         sym_tx_vc,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]               sym_credit_ret,
    input  logic                                            sym_raw_tx_valid,
    input  noc_vn_e                                         sym_raw_tx_vc,
    input  logic                                            sym_raw_ret,
    // Symbolic inputs for VX_noc_age_matrix
    input  logic [11:0]                                     sym_age_thresh,
    input  logic [7:0]                                      sym_hog_limit,
    input  logic                                            sym_strict_oldest,
    input  logic [AGE_REQS-1:0]                             sym_age_reqs,
    input  logic [AGE_REQS-1:0]                             sym_age_boost,
    input  logic [AGE_REQS-1:0][1:0]                        sym_age_weight,
    input  logic                                            sym_age_grant_ack,
    // Symbolic inputs for VX_noc_sw_alloc
    input  noc_qos_cfg_t                                    sym_qos_cfg,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]               sym_vc_need_swa,
    input  noc_port_e [NUM_PORTS-1:0][NUM_VCS-1:0]          sym_assigned_out_port,
    input  noc_vn_e [NUM_PORTS-1:0][NUM_VCS-1:0]            sym_assigned_out_vc,
    input  noc_qos_e [NUM_PORTS-1:0][NUM_VCS-1:0]           sym_effective_qos,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][11:0]         sym_vc_wait_age,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]               sym_vc_in_escape,
    input  logic [NUM_PORTS-1:0]                            sym_out_stalled,
    output logic                                            formal_ok_out
);

    localparam int AGE_IDX_W = (AGE_REQS > 1) ? $clog2(AGE_REQS) : 1;

    // -------------------------------------------------------------------------
    // 1. Clean Flow-Controlled Credit Controller DUT (Protocol-Compliant Driver)
    // -------------------------------------------------------------------------
    logic [NUM_PORTS-1:0]                            clean_tx_valid;
    noc_vn_e [NUM_PORTS-1:0]                         clean_tx_vc;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               clean_credit_ret;

    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0] cred_avail;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0] cred_min_wm;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0] cred_inflight;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               cred_empty;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               cred_low;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               cred_full;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               cred_fault;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               cred_uf_fault;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               cred_of_fault;
    logic [NUM_PORTS-1:0][31:0]                      cred_tx_used;
    logic [NUM_PORTS-1:0][31:0]                      cred_rx_ret;
    logic [NUM_PORTS-1:0][15:0]                      cred_empty_streak;
    logic                                            cred_all_idle;
    logic [31:0]                                     cred_stall_cycles;

    // Gate protocol-compliant traffic so only legal credit sends & returns occur
    always_comb begin
        clean_tx_valid   = '0;
        clean_tx_vc      = sym_tx_vc;
        clean_credit_ret = '0;
        for (int p = 0; p < NUM_PORTS; ++p) begin
            logic [2:0] vc_i;
            vc_i = (int'(sym_tx_vc[p]) < NUM_VCS) ? 3'(sym_tx_vc[p]) : 3'd0;
            clean_tx_vc[p] = noc_vn_e'(vc_i);
            if (sym_tx_valid[p] && !cred_empty[p][vc_i]) begin
                clean_tx_valid[p] = 1'b1;
            end
            for (int v = 0; v < NUM_VCS; ++v) begin
                logic sending_here;
                sending_here = clean_tx_valid[p] && (int'(clean_tx_vc[p]) == v);
                if (sym_credit_ret[p][v] && (!cred_full[p][v] || sending_here)) begin
                    clean_credit_ret[p][v] = 1'b1;
                end
            end
        end
    end

    VX_noc_credit_ctrl #(
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS),
        .VC_DEPTH  (VC_DEPTH),
        .CREDIT_W  (CREDIT_W)
    ) u_credit_clean (
        .clk                     (clk),
        .reset                   (reset),
        .flit_tx_valid           (clean_tx_valid),
        .flit_tx_vc              (clean_tx_vc),
        .out_credit_ret          (clean_credit_ret),
        .downstream_credits      (cred_avail),
        .min_credit_watermark    (cred_min_wm),
        .inflight_flits_est      (cred_inflight),
        .credit_empty            (cred_empty),
        .credit_low              (cred_low),
        .credit_full             (cred_full),
        .credit_fault            (cred_fault),
        .credit_underflow_fault  (cred_uf_fault),
        .credit_overflow_fault   (cred_of_fault),
        .port_tx_credits_used    (cred_tx_used),
        .port_rx_credits_ret     (cred_rx_ret),
        .port_empty_streak       (cred_empty_streak),
        .all_credits_idle        (cred_all_idle),
        .credit_stall_cycles_out (cred_stall_cycles)
    );

    // Shadow credit model for exact conservation proof
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0] ref_cred_q;
    logic [NUM_PORTS-1:0][31:0]                      ref_tx_cnt_q;
    logic [NUM_PORTS-1:0][31:0]                      ref_rx_cnt_q;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               prev_sim_send_ret_q;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0] prev_cred_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int p = 0; p < NUM_PORTS; ++p) begin
                for (int v = 0; v < NUM_VCS; ++v) begin
                    ref_cred_q[p][v]          <= CREDIT_W'(VC_DEPTH);
                    prev_sim_send_ret_q[p][v] <= 1'b0;
                    prev_cred_q[p][v]         <= CREDIT_W'(VC_DEPTH);
                end
                ref_tx_cnt_q[p] <= 32'd0;
                ref_rx_cnt_q[p] <= 32'd0;
            end
        end else begin
            for (int p = 0; p < NUM_PORTS; ++p) begin
                logic [3:0] tx_p;
                logic [3:0] rx_p;
                tx_p = 4'd0;
                rx_p = 4'd0;
                for (int v = 0; v < NUM_VCS; ++v) begin
                    logic s_hit;
                    logic r_hit;
                    s_hit = clean_tx_valid[p] && (int'(clean_tx_vc[p]) == v);
                    r_hit = clean_credit_ret[p][v];
                    prev_sim_send_ret_q[p][v] <= (s_hit && r_hit);
                    prev_cred_q[p][v]         <= cred_avail[p][v];
                    if (s_hit) begin
                        tx_p = tx_p + 4'd1;
                    end
                    if (r_hit) begin
                        rx_p = rx_p + 4'd1;
                    end
                    if (s_hit && !r_hit) begin
                        ref_cred_q[p][v] <= ref_cred_q[p][v] - CREDIT_W'(1);
                    end else if (!s_hit && r_hit) begin
                        ref_cred_q[p][v] <= ref_cred_q[p][v] + CREDIT_W'(1);
                    end
                end
                ref_tx_cnt_q[p] <= ref_tx_cnt_q[p] + {28'd0, tx_p};
                ref_rx_cnt_q[p] <= ref_rx_cnt_q[p] + {28'd0, rx_p};
            end
        end
    end

    // -------------------------------------------------------------------------
    // 2. Unguarded Credit Controller Instance (Proves Underflow/Overflow Guard)
    // -------------------------------------------------------------------------
    logic [NUM_PORTS-1:0]                            raw_tx_valid_vec;
    noc_vn_e [NUM_PORTS-1:0]                         raw_tx_vc_vec;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               raw_ret_vec;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0] raw_cred_avail;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               raw_uf_fault;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               raw_of_fault;

    always_comb begin
        raw_tx_valid_vec    = '0;
        raw_tx_vc_vec       = '{default: VN_REQ};
        raw_ret_vec         = '0;
        raw_tx_valid_vec[0] = sym_raw_tx_valid;
        raw_tx_vc_vec[0]    = sym_raw_tx_vc;
        raw_ret_vec[0][0]   = sym_raw_ret;
    end

    VX_noc_credit_ctrl #(
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS),
        .VC_DEPTH  (VC_DEPTH),
        .CREDIT_W  (CREDIT_W)
    ) u_credit_raw (
        .clk                     (clk),
        .reset                   (reset),
        .flit_tx_valid           (raw_tx_valid_vec),
        .flit_tx_vc              (raw_tx_vc_vec),
        .out_credit_ret          (raw_ret_vec),
        .downstream_credits      (raw_cred_avail),
        .min_credit_watermark    (),
        .inflight_flits_est      (),
        .credit_empty            (),
        .credit_low              (),
        .credit_full             (),
        .credit_fault            (),
        .credit_underflow_fault  (raw_uf_fault),
        .credit_overflow_fault   (raw_of_fault),
        .port_tx_credits_used    (),
        .port_rx_credits_ret     (),
        .port_empty_streak       (),
        .all_credits_idle        (),
        .credit_stall_cycles_out ()
    );

    logic                    prev_raw_uf_attempt_q;
    logic                    prev_raw_of_attempt_q;
    logic [CREDIT_W-1:0]     prev_raw_cred00_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_raw_uf_attempt_q <= 1'b0;
            prev_raw_of_attempt_q <= 1'b0;
            prev_raw_cred00_q     <= CREDIT_W'(VC_DEPTH);
        end else begin
            prev_raw_cred00_q     <= raw_cred_avail[0][0];
            prev_raw_uf_attempt_q <= sym_raw_tx_valid && (sym_raw_tx_vc == VN_REQ) &&
                                     !sym_raw_ret && (raw_cred_avail[0][0] == '0);
            prev_raw_of_attempt_q <= sym_raw_ret && !(sym_raw_tx_valid && (sym_raw_tx_vc == VN_REQ)) &&
                                     (raw_cred_avail[0][0] == CREDIT_W'(VC_DEPTH));
        end
    end

    // -------------------------------------------------------------------------
    // 3. Age-Matrix Oldest-First Arbiter DUT
    // -------------------------------------------------------------------------
    logic                       age_grant_valid;
    logic [AGE_REQS-1:0]        age_grant_oh;
    logic [AGE_IDX_W-1:0]       age_grant_idx;
    logic                       age_grant_esc;
    logic [AGE_REQS-1:0]        age_starving_mask;
    logic [11:0]                age_max_wait;
    logic [3:0][31:0]           age_hist;
    logic [31:0]                age_grants_tot;
    logic [31:0]                age_esc_tot;
    logic [31:0]                age_max_streak;
    logic [11:0]                age_fair_spread;
    logic [31:0]                age_hog_preempts;
    logic [AGE_REQS-1:0][15:0]  age_per_req_grants;

    VX_noc_age_matrix #(
        .NUM_REQS (AGE_REQS),
        .IDX_W    (AGE_IDX_W)
    ) u_age_matrix (
        .clk                   (clk),
        .reset                 (reset),
        .age_escalate_thresh   (sym_age_thresh),
        .hog_damp_limit        (sym_hog_limit),
        .strict_oldest_mode    (sym_strict_oldest),
        .reqs                  (sym_age_reqs),
        .req_boost             (sym_age_boost),
        .req_weight            (sym_age_weight),
        .grant_ack             (sym_age_grant_ack),
        .grant_valid           (age_grant_valid),
        .age_grant_out         (age_grant_oh),
        .grant_idx_out         (age_grant_idx),
        .grant_escalated_out   (age_grant_esc),
        .starving_mask_out     (age_starving_mask),
        .max_wait_age_out      (age_max_wait),
        .wait_hist_buckets_out (age_hist),
        .grants_total_out      (age_grants_tot),
        .escalations_total_out (age_esc_tot),
        .max_starve_streak_out (age_max_streak),
        .fairness_spread_out   (age_fair_spread),
        .hog_preemptions_out   (age_hog_preempts),
        .per_req_grants_out    (age_per_req_grants)
    );

    logic [31:0] prev_age_grants_q;
    logic [31:0] prev_age_esc_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_age_grants_q <= 32'd0;
            prev_age_esc_q    <= 32'd0;
        end else begin
            prev_age_grants_q <= age_grants_tot;
            prev_age_esc_q    <= age_esc_tot;
        end
    end

    // -------------------------------------------------------------------------
    // 4. Switch Allocator DUT (Coupled with Clean Credit Controller Availability)
    // -------------------------------------------------------------------------
    noc_port_e [NUM_PORTS-1:0][NUM_VCS-1:0] bounded_out_port;
    noc_vn_e [NUM_PORTS-1:0][NUM_VCS-1:0]   bounded_out_vc;

    always_comb begin
        for (int p = 0; p < NUM_PORTS; ++p) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                bounded_out_port[p][v] = (int'(sym_assigned_out_port[p][v]) < NUM_PORTS)
                                         ? sym_assigned_out_port[p][v] : PORT_LOCAL;
                bounded_out_vc[p][v]   = (int'(sym_assigned_out_vc[p][v]) < NUM_VCS)
                                         ? sym_assigned_out_vc[p][v] : VN_REQ;
            end
        end
    end

    logic [NUM_PORTS-1:0][NUM_VCS-1:0] sw_grant_vc;
    logic [NUM_PORTS-1:0]              xbar_out_valid;
    logic [NUM_PORTS-1:0][NUM_PORTS-1:0] xbar_in_port_oh;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0] xbar_in_vc_oh;
    noc_vn_e [NUM_PORTS-1:0]           xbar_out_vc;
    logic [NUM_PORTS-1:0]              swa_out_port_busy;
    logic [NUM_PORTS-1:0][31:0]        port_swa_grants;
    logic [31:0]                       swa_conflicts;
    logic [31:0]                       swa_grants;
    logic [3:0][31:0]                  swa_qos_grants;
    logic [31:0]                       swa_promo_grants;
    logic [31:0]                       swa_def_reloads;

    VX_noc_sw_alloc #(
        .NUM_PORTS (NUM_PORTS),
        .NUM_VCS   (NUM_VCS),
        .CREDIT_W  (CREDIT_W)
    ) u_sw_alloc (
        .clk                     (clk),
        .reset                   (reset),
        .qos_cfg                 (sym_qos_cfg),
        .vc_need_swa             (sym_vc_need_swa),
        .assigned_out_port       (bounded_out_port),
        .assigned_out_vc         (bounded_out_vc),
        .effective_qos           (sym_effective_qos),
        .vc_wait_age             (sym_vc_wait_age),
        .vc_in_escape            (sym_vc_in_escape),
        .downstream_credits      (cred_avail),
        .out_port_stalled        (sym_out_stalled),
        .sw_grant_vc             (sw_grant_vc),
        .xbar_out_valid          (xbar_out_valid),
        .xbar_in_port_oh         (xbar_in_port_oh),
        .xbar_in_vc_oh           (xbar_in_vc_oh),
        .xbar_out_vc             (xbar_out_vc),
        .swa_out_port_busy       (swa_out_port_busy),
        .port_swa_grants_out     (port_swa_grants),
        .swa_conflicts_out       (swa_conflicts),
        .swa_grants_out          (swa_grants),
        .swa_qos_grants_out      (swa_qos_grants),
        .swa_promoted_grants_out (swa_promo_grants),
        .swa_deficit_reloads_out (swa_def_reloads)
    );

    assign formal_ok_out = !(|cred_fault) &&
                           (!age_grant_valid || ($countones(age_grant_oh) == 1));

    // -------------------------------------------------------------------------
    // Formal Assertions & Reachability Covers
    // -------------------------------------------------------------------------
`ifdef FORMAL
    reg [7:0] f_cyc_q;
    initial f_cyc_q = 8'd0;

    always_comb begin
        assume (reset == (f_cyc_q < 8'd2));
    end

    always @(posedge clk) begin
        f_cyc_q <= f_cyc_q + 8'd1;

        if (!reset && (f_cyc_q >= 8'd2)) begin
            // --- 1. Credit Conservation & Bounds ---
            for (int p = 0; p < NUM_PORTS; ++p) begin
                assert (cred_tx_used[p] == ref_tx_cnt_q[p]);
                assert (cred_rx_ret[p] == ref_rx_cnt_q[p]);
                for (int v = 0; v < NUM_VCS; ++v) begin
                    assert (int'(cred_avail[p][v]) <= VC_DEPTH);
                    assert (cred_avail[p][v] == ref_cred_q[p][v]);
                    assert ((cred_avail[p][v] + cred_inflight[p][v]) == CREDIT_W'(VC_DEPTH));
                    assert (cred_empty[p][v] == (cred_avail[p][v] == '0));
                    assert (cred_full[p][v] == (cred_avail[p][v] == CREDIT_W'(VC_DEPTH)));
                    assert (!(cred_empty[p][v] && cred_full[p][v]));
                    assert (!cred_fault[p][v]);
                    assert (!cred_uf_fault[p][v]);
                    assert (!cred_of_fault[p][v]);
                    assert (cred_min_wm[p][v] <= cred_avail[p][v]);
                    // Simultaneous send + return leaves credit count strictly invariant
                    if (prev_sim_send_ret_q[p][v]) begin
                        assert (cred_avail[p][v] == prev_cred_q[p][v]);
                    end
                end
            end

            // Raw unguarded instance: never underflows below 0 or overflows above VC_DEPTH
            for (int p = 0; p < NUM_PORTS; ++p) begin
                for (int v = 0; v < NUM_VCS; ++v) begin
                    assert (int'(raw_cred_avail[p][v]) <= VC_DEPTH);
                end
            end
            if (prev_raw_uf_attempt_q) begin
                assert (raw_uf_fault[0][0]);
                assert (raw_cred_avail[0][0] == '0);
            end
            if (prev_raw_of_attempt_q) begin
                assert (raw_of_fault[0][0]);
                assert (raw_cred_avail[0][0] == CREDIT_W'(VC_DEPTH));
            end

            // --- 2. Age-Matrix Mutual Exclusion & Active-Requestor Invariant ---
            assert (age_grant_valid == (|sym_age_reqs));
            if (age_grant_valid) begin
                assert ($countones(age_grant_oh) == 1);
                assert ((age_grant_oh & ~sym_age_reqs) == '0);
                assert (age_grant_oh[age_grant_idx]);
                assert (sym_age_reqs[age_grant_idx]);
            end else begin
                assert (age_grant_oh == '0);
            end
            assert (age_grants_tot >= prev_age_grants_q);
            assert (age_esc_tot >= prev_age_esc_q);
            assert ((age_starving_mask & ~sym_age_reqs) == '0);
            if (|(age_starving_mask) || |(sym_age_reqs & sym_age_boost)) begin
                assert (age_grant_esc);
                assert (age_starving_mask[age_grant_idx] || (sym_age_reqs[age_grant_idx] && sym_age_boost[age_grant_idx]));
            end

            // --- 3. Switch Allocator Bijective One-Hot & Eligibility Invariants ---
            for (int op = 0; op < NUM_PORTS; ++op) begin
                assert (swa_out_port_busy[op] == xbar_out_valid[op]);
                if (xbar_out_valid[op]) begin
                    assert (!sym_out_stalled[op]);
                    assert ($countones(xbar_in_port_oh[op]) == 1);
                    assert ($countones(xbar_in_vc_oh[op]) == 1);
                    // Only grant active requesting input (ip, iv) targeting this output port with >0 credits
                    for (int ip = 0; ip < NUM_PORTS; ++ip) begin
                        if (xbar_in_port_oh[op][ip]) begin
                            assert ($countones(sw_grant_vc[ip]) == 1);
                            for (int iv = 0; iv < NUM_VCS; ++iv) begin
                                if (xbar_in_vc_oh[op][iv]) begin
                                    assert (sw_grant_vc[ip][iv]);
                                    assert (sym_vc_need_swa[ip][iv]);
                                    assert (int'(bounded_out_port[ip][iv]) == op);
                                    assert (xbar_out_vc[op] == bounded_out_vc[ip][iv]);
                                    assert (cred_avail[op][int'(bounded_out_vc[ip][iv])] != '0);
                                end
                            end
                        end
                    end
                end else begin
                    assert (xbar_in_port_oh[op] == '0);
                    assert (xbar_in_vc_oh[op] == '0);
                end
            end

            for (int ip = 0; ip < NUM_PORTS; ++ip) begin
                assert ($countones(sw_grant_vc[ip]) <= 1);
                for (int iv = 0; iv < NUM_VCS; ++iv) begin
                    if (sw_grant_vc[ip][iv]) begin
                        assert (sym_vc_need_swa[ip][iv]);
                        assert (!sym_out_stalled[int'(bounded_out_port[ip][iv])]);
                        assert (xbar_out_valid[int'(bounded_out_port[ip][iv])]);
                        assert (xbar_in_port_oh[int'(bounded_out_port[ip][iv])][ip]);
                        assert (xbar_in_vc_oh[int'(bounded_out_port[ip][iv])][iv]);
                    end
                end
            end

            // --- 4. Reachability Covers (>= 8 required) ---
            cover (cred_empty[0][0]);
            cover (cred_full[0][0] && (cred_tx_used[0] > 32'd0));
            cover (prev_sim_send_ret_q[0][0] && (cred_avail[0][0] > '0) && (cred_avail[0][0] < CREDIT_W'(VC_DEPTH)));
            cover (raw_uf_fault[0][0]);
            cover (raw_of_fault[0][0]);
            cover (age_grant_valid && age_grant_esc && (age_esc_tot >= 32'd1));
            cover (age_grant_valid && (age_grant_idx == AGE_IDX_W'(AGE_REQS - 1)));
            cover (xbar_out_valid[0] && xbar_out_valid[1] && sw_grant_vc[0][0]);
            cover (xbar_out_valid[4] && (swa_conflicts > 32'd0));
        end
    end
`endif

endmodule
