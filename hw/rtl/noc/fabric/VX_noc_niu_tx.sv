// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_niu_tx #(
    parameter int MESH_X   = 2,
    parameter int MESH_Y   = 2,
    parameter int NODE_ID  = 0,
    parameter int NUM_VCS  = VX_noc_pkg::NOC_NUM_VCS,
    parameter int VC_DEPTH = 8
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    die_id,
    input  logic                                    dual_die_en,
    input  VX_noc_pkg::noc_qos_cfg_t                qos_cfg,
    // Coherence agent injection interfaces
    input  VX_l2_moesi_pkg::l2_coh_req_t            niu_req_in,
    output logic                                    niu_req_ready,
    input  VX_l2_moesi_pkg::l2_coh_snp_t            niu_snp_in,
    output logic                                    niu_snp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t            niu_rsp_in,
    output logic                                    niu_rsp_ready,
    // Downstream router LOCAL port interface & VC credits
    output VX_noc_pkg::noc_flit_t                   local_out_flit,
    input  logic [NUM_VCS-1:0]                      local_out_credit_ret,
    // ECC fault injection & telemetry
    input  logic                                    ecc_inj_en,
    input  logic [7:0]                              ecc_inj_mask,
    output logic [31:0]                             flits_injected_out,
    output logic [31:0]                             credit_stalls_out,
    output logic [NUM_VCS-1:0]                      vc_credit_empty_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;

    localparam int Q_DEPTH   = 4;
    localparam int FLIT_W    = $bits(noc_flit_t);
    localparam int CRED_W    = `CLOG2(VC_DEPTH + 1);

    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must equal NOC_NUM_VCS (5)"))
    `STATIC_ASSERT(VC_DEPTH >= 2 && VC_DEPTH <= NOC_CREDIT_DEPTH, ("VC_DEPTH out of range"))
    `STATIC_ASSERT(NODE_ID >= 0 && NODE_ID < (MESH_X * MESH_Y), ("NODE_ID out of range"))

    // -------------------------------------------------------------------------
    // Coherence Protocol Bridge (TX side converts structs -> VN flits)
    // -------------------------------------------------------------------------
    noc_flit_t br_req_flit;
    logic      br_req_flit_ready;
    noc_flit_t br_snp_flit;
    logic      br_snp_flit_ready;
    noc_flit_t br_rsp_flit;
    logic      br_rsp_flit_ready;
    noc_flit_t br_dat_flit;
    logic      br_dat_flit_ready;

    VX_noc_coh_bridge #(
        .MESH_X  (MESH_X),
        .MESH_Y  (MESH_Y),
        .NODE_ID (NODE_ID)
    ) u_coh_bridge_tx (
        .clk               (clk),
        .reset             (reset),
        .die_id            (die_id),
        .dual_die_en       (dual_die_en),
        .tx_req_in         (niu_req_in),
        .tx_req_ready      (niu_req_ready),
        .tx_snp_in         (niu_snp_in),
        .tx_snp_ready      (niu_snp_ready),
        .tx_rsp_in         (niu_rsp_in),
        .tx_rsp_ready      (niu_rsp_ready),
        .tx_req_flit_out   (br_req_flit),
        .tx_req_flit_ready (br_req_flit_ready),
        .tx_snp_flit_out   (br_snp_flit),
        .tx_snp_flit_ready (br_snp_flit_ready),
        .tx_rsp_flit_out   (br_rsp_flit),
        .tx_rsp_flit_ready (br_rsp_flit_ready),
        .tx_dat_flit_out   (br_dat_flit),
        .tx_dat_flit_ready (br_dat_flit_ready),
        .rx_req_flit_in    ('0),
        `UNUSED_PIN (rx_req_flit_ready),
        .rx_snp_flit_in    ('0),
        `UNUSED_PIN (rx_snp_flit_ready),
        .rx_rsp_flit_in    ('0),
        `UNUSED_PIN (rx_rsp_flit_ready),
        .rx_dat_flit_in    ('0),
        `UNUSED_PIN (rx_dat_flit_ready),
        `UNUSED_PIN (rx_req_out),
        .rx_req_out_ready  (1'b0),
        `UNUSED_PIN (rx_snp_out),
        .rx_snp_out_ready  (1'b0),
        `UNUSED_PIN (rx_rsp_out),
        .rx_rsp_out_ready  (1'b0),
        `UNUSED_PIN (tx_pkt_cnt_out),
        `UNUSED_PIN (rx_pkt_cnt_out),
        `UNUSED_PIN (proto_err_out)
    );

    // -------------------------------------------------------------------------
    // Per-VN Ingress Queues (VN_REQ=0, VN_SNP=1, VN_RSP=2, VN_DAT=3)
    // -------------------------------------------------------------------------
    localparam int NUM_INGRESS_VNS = 4;

    logic [NUM_INGRESS_VNS-1:0]               q_push;
    logic [NUM_INGRESS_VNS-1:0]               q_pop;
    logic [NUM_INGRESS_VNS-1:0]               q_empty;
    logic [NUM_INGRESS_VNS-1:0]               q_full;
    noc_flit_t [NUM_INGRESS_VNS-1:0]          q_din;
    noc_flit_t [NUM_INGRESS_VNS-1:0]          q_dout;
    logic [NUM_INGRESS_VNS-1:0][FLIT_W-1:0]   q_din_bits;
    logic [NUM_INGRESS_VNS-1:0][FLIT_W-1:0]   q_dout_bits;

    assign q_din[0] = br_req_flit;
    assign q_din[1] = br_snp_flit;
    assign q_din[2] = br_rsp_flit;
    assign q_din[3] = br_dat_flit;

    assign br_req_flit_ready = !q_full[0];
    assign br_snp_flit_ready = !q_full[1];
    assign br_rsp_flit_ready = !q_full[2];
    assign br_dat_flit_ready = !q_full[3];

    for (genvar g_vn = 0; g_vn < NUM_INGRESS_VNS; ++g_vn) begin : g_ingress_q
        assign q_din_bits[g_vn] = q_din[g_vn];
        assign q_push[g_vn]     = q_din[g_vn].valid && !q_full[g_vn];
        assign q_dout[g_vn]     = noc_flit_t'(q_dout_bits[g_vn]);

        VX_fifo_queue #(
            .DATAW   (FLIT_W),
            .DEPTH   (Q_DEPTH),
            .OUT_REG (0)
        ) u_vn_fifo (
            .clk      (clk),
            .reset    (reset),
            .push     (q_push[g_vn]),
            .pop      (q_pop[g_vn]),
            .data_in  (q_din_bits[g_vn]),
            .data_out (q_dout_bits[g_vn]),
            .empty    (q_empty[g_vn]),
            `UNUSED_PIN (alm_empty),
            .full     (q_full[g_vn]),
            `UNUSED_PIN (alm_full),
            `UNUSED_PIN (size)
        );
    end

    // -------------------------------------------------------------------------
    // Downstream Router LOCAL-Port VC Credit Counters & Age Tracking
    // -------------------------------------------------------------------------
    logic [NUM_VCS-1:0][CRED_W-1:0]  vc_credits_q;
    logic [NUM_VCS-1:0]              vc_has_credit;
    logic [NUM_INGRESS_VNS-1:0][7:0] vn_age_q;
    logic [NUM_INGRESS_VNS-1:0]      vn_aged_urgent;

    // Wormhole packet lock: once a multi-flit HEAD beat is injected from VN k,
    // lock arbitration on VN k until its TAIL beat is injected.
    logic                            wormhole_lock_q;
    logic [1:0]                      wormhole_vn_q;

    // -------------------------------------------------------------------------
    // Protocol-Deadlock-Free QoS Arbitration across VN_RSP / VN_DAT / VN_SNP / VN_REQ
    // -------------------------------------------------------------------------
    logic [NUM_INGRESS_VNS-1:0] vn_eligible;
    logic                       rsp_dat_rr_q;
    logic                       grant_valid;
    logic [1:0]                 grant_vn;
    noc_flit_t                  grant_flit_raw;
    logic [3:0]                 rsp_dat_weight_sum;
    logic                       prefer_rsp_on_tie;

    always_comb begin
        for (int v = 0; v < NUM_VCS; ++v) begin
            vc_has_credit[v]       = (vc_credits_q[v] != {CRED_W{1'b0}});
            vc_credit_empty_out[v] = !vc_has_credit[v];
        end

        for (int v = 0; v < NUM_INGRESS_VNS; ++v) begin
            vn_eligible[v]    = !q_empty[v] && vc_has_credit[v];
            vn_aged_urgent[v] = vn_eligible[v] && (qos_cfg.age_boost_thresh != 8'd0) &&
                                (vn_age_q[v] >= qos_cfg.age_boost_thresh);
        end

        rsp_dat_weight_sum = qos_cfg.weight[2] + qos_cfg.weight[3];
        prefer_rsp_on_tie  = qos_cfg.strict_critical_en ||
                             (qos_cfg.weight[2] >= qos_cfg.weight[3]) ||
                             (rsp_dat_weight_sum == 4'd0);

        grant_valid = 1'b0;
        grant_vn    = 2'd0;

        if (wormhole_lock_q) begin
            if (vn_eligible[wormhole_vn_q]) begin
                grant_valid = 1'b1;
                grant_vn    = wormhole_vn_q;
            end
        end else begin
            if (vn_aged_urgent[2] || vn_aged_urgent[3] ||
                vn_aged_urgent[1] || vn_aged_urgent[0]) begin
                if (vn_aged_urgent[2] && vn_aged_urgent[3]) begin
                    grant_valid = 1'b1;
                    grant_vn    = (rsp_dat_rr_q && !qos_cfg.strict_critical_en) ? 2'd3 : 2'd2;
                end else if (vn_aged_urgent[2]) begin
                    grant_valid = 1'b1;
                    grant_vn    = 2'd2;
                end else if (vn_aged_urgent[3]) begin
                    grant_valid = 1'b1;
                    grant_vn    = 2'd3;
                end else if (vn_aged_urgent[1]) begin
                    grant_valid = 1'b1;
                    grant_vn    = 2'd1;
                end else begin
                    grant_valid = 1'b1;
                    grant_vn    = 2'd0;
                end
            end else if (vn_eligible[2] && vn_eligible[3]) begin
                grant_valid = 1'b1;
                grant_vn    = (rsp_dat_rr_q || !prefer_rsp_on_tie) ? 2'd3 : 2'd2;
            end else if (vn_eligible[2]) begin
                grant_valid = 1'b1;
                grant_vn    = 2'd2;
            end else if (vn_eligible[3]) begin
                grant_valid = 1'b1;
                grant_vn    = 2'd3;
            end else if (vn_eligible[1]) begin
                grant_valid = 1'b1;
                grant_vn    = 2'd1;
            end else if (vn_eligible[0]) begin
                grant_valid = 1'b1;
                grant_vn    = 2'd0;
            end
        end

        for (int v = 0; v < NUM_INGRESS_VNS; ++v) begin
            q_pop[v] = grant_valid && (grant_vn == 2'(v));
        end

        if (grant_valid) begin
            grant_flit_raw       = q_dout[grant_vn];
            grant_flit_raw.valid = 1'b1;
        end else begin
            grant_flit_raw = '0;
        end
    end

    // -------------------------------------------------------------------------
    // SECDED ECC Encoder on Injected Flit (Header + Payload + Fault Injection)
    // -------------------------------------------------------------------------
    noc_flit_t ecc_flit_out;

    VX_noc_flit_ecc_enc #(
        .PIPE_STAGES (0)
    ) u_flit_ecc_enc (
        .clk              (clk),
        .reset            (reset),
        .flit_in          (grant_flit_raw),
        .ecc_inj_en       (ecc_inj_en),
        .ecc_inj_mask     (ecc_inj_mask),
        .flit_out         (ecc_flit_out),
        `UNUSED_PIN (lane_parity_out),
        `UNUSED_PIN (hdr_ecc_out),
        `UNUSED_PIN (inj_active_out),
        `UNUSED_PIN (inj_double_out),
        `UNUSED_PIN (enc_flit_cnt_out),
        `UNUSED_PIN (enc_inj_cnt_out)
    );

    noc_flit_t   local_out_flit_q;
    logic [31:0] flits_injected_q;
    logic [31:0] credit_stalls_q;
    logic        any_vn_stalled_on_credit;

    always_comb begin
        any_vn_stalled_on_credit = 1'b0;
        for (int v = 0; v < NUM_INGRESS_VNS; ++v) begin
            if (!q_empty[v] && !vc_has_credit[v]) begin
                any_vn_stalled_on_credit = 1'b1;
            end
        end
    end

    logic [19:0] unused_qos_tail;
    assign unused_qos_tail = {qos_cfg.starvation_limit, qos_cfg.weight[1], qos_cfg.weight[0]};
    `UNUSED_VAR (unused_qos_tail)

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                vc_credits_q[v] <= CRED_W'(VC_DEPTH);
            end
            for (int v = 0; v < NUM_INGRESS_VNS; ++v) begin
                vn_age_q[v] <= 8'd0;
            end
            wormhole_lock_q  <= 1'b0;
            wormhole_vn_q    <= 2'd0;
            rsp_dat_rr_q     <= 1'b0;
            local_out_flit_q <= '0;
            flits_injected_q <= 32'd0;
            credit_stalls_q  <= 32'd0;
        end else begin
            // Update per-VC credits (+1 on return, -1 on injection)
            for (int v = 0; v < NUM_VCS; ++v) begin
                logic consume_v;
                logic return_v;
                consume_v = grant_valid && (3'(grant_vn) == 3'(v));
                return_v  = local_out_credit_ret[v];
                if (consume_v && !return_v) begin
                    vc_credits_q[v] <= vc_credits_q[v] - CRED_W'(1);
                end else if (!consume_v && return_v) begin
                    vc_credits_q[v] <= vc_credits_q[v] + CRED_W'(1);
                end
            end

            // Age counters for starvation avoidance
            for (int v = 0; v < NUM_INGRESS_VNS; ++v) begin
                if (q_empty[v] || (grant_valid && (grant_vn == 2'(v)))) begin
                    vn_age_q[v] <= 8'd0;
                end else if (vn_age_q[v] != 8'hFF) begin
                    vn_age_q[v] <= vn_age_q[v] + 8'd1;
                end
            end

            // Multi-flit wormhole atomicity tracking
            if (grant_valid) begin
                if (grant_flit_raw.hdr.flit_type == FLIT_HEAD) begin
                    wormhole_lock_q <= 1'b1;
                    wormhole_vn_q   <= grant_vn;
                end else if (noc_flit_is_tail(grant_flit_raw.hdr.flit_type)) begin
                    wormhole_lock_q <= 1'b0;
                end

                if ((grant_vn == 2'(VN_RSP)) || (grant_vn == 2'(VN_DAT))) begin
                    rsp_dat_rr_q <= !rsp_dat_rr_q;
                end

                flits_injected_q <= flits_injected_q + 32'd1;
            end

            if (any_vn_stalled_on_credit) begin
                credit_stalls_q <= credit_stalls_q + 32'd1;
            end

            local_out_flit_q <= ecc_flit_out;
        end
    end

    assign local_out_flit     = local_out_flit_q;
    assign flits_injected_out = flits_injected_q;
    assign credit_stalls_out  = credit_stalls_q;

endmodule
