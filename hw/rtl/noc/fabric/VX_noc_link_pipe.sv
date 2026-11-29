// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_link_pipe #(
    parameter int PIPE_STAGES = 1,
    parameter int NUM_VCS     = VX_noc_pkg::NOC_NUM_VCS,
    parameter int DIR_CODE    = 0
) (
    input  logic                              clk,
    input  logic                              reset,
    // Upstream router egress port + credit return from downstream
    input  VX_noc_pkg::noc_flit_t             flit_in,
    output logic [NUM_VCS-1:0]                credit_ret_out,
    // Downstream router ingress port + credit return from downstream
    output VX_noc_pkg::noc_flit_t             flit_out,
    input  logic [NUM_VCS-1:0]                credit_ret_in,
    // Link integrity & utilization telemetry
    output logic                              link_active_out,
    output logic                              hdr_ecc_err_out,
    output logic [31:0]                       link_flit_cnt_out,
    output logic [31:0]                       link_err_cnt_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must equal NOC_NUM_VCS (5)"))
    `STATIC_ASSERT(PIPE_STAGES >= 0 && PIPE_STAGES <= 4, ("PIPE_STAGES must be in 0..4"))

    `UNUSED_PARAM (DIR_CODE)

    // -------------------------------------------------------------------------
    // Header ECC & Link-Transit Integrity Check
    // -------------------------------------------------------------------------
    logic [NOC_HDR_ECC_W-1:0] exp_hdr_ecc;
    logic [NOC_HDR_ECC_W-1:0] hdr_syn;
    logic                     hdr_syn_nz;
    logic                     hdr_syn_odd;
    logic                     hdr_ue_det;
    logic                     hdr_ce_det;
    noc_flit_t                monitored_flit_in;

    always_comb begin
        exp_hdr_ecc = noc_hdr_ecc_calc(flit_in.hdr);
        hdr_syn     = flit_in.hdr.hdr_ecc ^ exp_hdr_ecc;
        hdr_syn_nz  = |hdr_syn;
        hdr_syn_odd = ^hdr_syn;
        hdr_ce_det  = flit_in.valid && hdr_syn_nz && hdr_syn_odd;
        hdr_ue_det  = flit_in.valid && hdr_syn_nz && !hdr_syn_odd;

        monitored_flit_in            = flit_in;
        monitored_flit_in.hdr.poison = flit_in.hdr.poison || hdr_ue_det;
    end

    // -------------------------------------------------------------------------
    // Symmetric Registered Flit & Credit Retiming Pipeline
    // -------------------------------------------------------------------------
    noc_flit_t                  pipe_flit;
    logic [NUM_VCS-1:0]         pipe_credit;

    if (PIPE_STAGES == 0) begin : g_bypass
        assign pipe_flit   = monitored_flit_in;
        assign pipe_credit = credit_ret_in;
    end else begin : g_pipe
        noc_flit_t [PIPE_STAGES-1:0]          flit_stage_q;
        logic [PIPE_STAGES-1:0][NUM_VCS-1:0]  cred_stage_q;

        always_ff @(posedge clk) begin
            if (reset) begin
                for (int s = 0; s < PIPE_STAGES; ++s) begin
                    flit_stage_q[s] <= '0;
                    cred_stage_q[s] <= '0;
                end
            end else begin
                flit_stage_q[0] <= monitored_flit_in;
                cred_stage_q[0] <= credit_ret_in;
                for (int s = 1; s < PIPE_STAGES; ++s) begin
                    flit_stage_q[s] <= flit_stage_q[s-1];
                    cred_stage_q[s] <= cred_stage_q[s-1];
                end
            end
        end

        assign pipe_flit   = flit_stage_q[PIPE_STAGES-1];
        assign pipe_credit = cred_stage_q[PIPE_STAGES-1];
    end

    assign flit_out       = pipe_flit;
    assign credit_ret_out = pipe_credit;

    // -------------------------------------------------------------------------
    // Link Utilization & Transit Error Counters
    // -------------------------------------------------------------------------
    logic [31:0] flit_cnt_q;
    logic [31:0] err_cnt_q;
    logic        hdr_err_sticky_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            flit_cnt_q       <= 32'd0;
            err_cnt_q        <= 32'd0;
            hdr_err_sticky_q <= 1'b0;
        end else begin
            if (flit_in.valid) begin
                flit_cnt_q <= flit_cnt_q + 32'd1;
            end
            if (hdr_ce_det || hdr_ue_det) begin
                err_cnt_q        <= err_cnt_q + 32'd1;
                hdr_err_sticky_q <= 1'b1;
            end
        end
    end

    assign link_active_out   = pipe_flit.valid || flit_in.valid;
    assign hdr_ecc_err_out   = hdr_err_sticky_q;
    assign link_flit_cnt_out = flit_cnt_q;
    assign link_err_cnt_out  = err_cnt_q;

endmodule
