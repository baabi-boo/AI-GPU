// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Registered flit pipeline latch stage: provides clean reset clearing,
// credit/backpressure-aligned stall holding with skid/valid masking, and
// Hsiao(72,64) SECDED header + folded-payload syndrome verification.
module VX_noc_flit_latch #(
    parameter int NUM_PORTS = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int NUM_VCS   = VX_noc_pkg::NOC_NUM_VCS
) (
    input  logic                                   clk,
    input  logic                                   reset,

    // Incoming flits from crossbar and optional downstream stall
    input  VX_noc_pkg::noc_flit_t [NUM_PORTS-1:0]  in_flit,
    input  logic [NUM_PORTS-1:0]                   stall_in,

    // Registered flits to router egress ports
    output VX_noc_pkg::noc_flit_t [NUM_PORTS-1:0]  out_flit,
    output logic [NUM_PORTS-1:0]                   out_stalled,

    // Per-port/VC egress observability & ECC syndrome diagnostics
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]      egress_vc_fire,
    output logic [NUM_PORTS-1:0]                   hdr_ecc_err,
    output logic [NUM_PORTS-1:0]                   data_ecc_ce,
    output logic [NUM_PORTS-1:0]                   data_ecc_ue,
    output logic [NUM_PORTS-1:0][31:0]             port_egress_flits_out,
    output logic [NUM_PORTS-1:0][31:0]             port_stall_cycles_out,
    output logic [31:0]                            ecc_ce_count_out,
    output logic [31:0]                            ecc_ue_count_out
);
    import VX_noc_pkg::*;

    localparam int VC_W = (NUM_VCS > 1) ? $clog2(NUM_VCS) : 1;

    `STATIC_ASSERT(NUM_PORTS >= 1, ("NUM_PORTS must be >= 1"))
    `STATIC_ASSERT(NUM_VCS >= 1, ("NUM_VCS must be >= 1"))

    noc_flit_t [NUM_PORTS-1:0]        flit_r;
    logic [NUM_PORTS-1:0]             hdr_err_r;
    logic [NUM_PORTS-1:0]             data_ce_r;
    logic [NUM_PORTS-1:0]             data_ue_r;
    logic [NUM_PORTS-1:0][31:0]       port_flits_r;
    logic [NUM_PORTS-1:0][31:0]       port_stalls_r;
    logic [31:0]                      ce_cnt_r;
    logic [31:0]                      ue_cnt_r;

    logic [NUM_PORTS-1:0]             comb_hdr_err;
    logic [NUM_PORTS-1:0]             comb_data_ce;
    logic [NUM_PORTS-1:0]             comb_data_ue;
    logic [31:0]                      cycle_ce;
    logic [31:0]                      cycle_ue;

    // Check Hsiao SECDED syndrome on header and folded 64-bit payload chunks
    always_comb begin
        cycle_ce = 32'd0;
        cycle_ue = 32'd0;
        for (int p = 0; p < NUM_PORTS; ++p) begin
            logic [NOC_HDR_ECC_W-1:0]  hdr_syn;
            logic [63:0]               folded_data;
            logic [NOC_FLIT_ECC_W-1:0] data_syn;
            logic                      hdr_nz;
            logic                      data_nz;
            logic                      data_odd;

            hdr_syn = in_flit[p].hdr.hdr_ecc ^ noc_hdr_ecc_calc(in_flit[p].hdr);
            hdr_nz  = (hdr_syn != '0);

            folded_data = 64'd0;
            for (int w = 0; w < 8; ++w) begin
                folded_data = folded_data ^ in_flit[p].payload[w*64 +: 64];
            end
            data_syn = noc_secded8_syndrome(folded_data, in_flit[p].data_ecc);
            data_nz  = (data_syn != '0);
            data_odd = ^data_syn;

            comb_hdr_err[p] = 1'b0;
            comb_data_ce[p] = 1'b0;
            comb_data_ue[p] = 1'b0;

            if (in_flit[p].valid && !stall_in[p] && !in_flit[p].hdr.poison) begin
                comb_hdr_err[p] = hdr_nz;
                if ((in_flit[p].data_ecc != '0) && data_nz) begin
                    if (data_odd) begin
                        comb_data_ce[p] = 1'b1;
                        cycle_ce        = cycle_ce + 32'd1;
                    end else begin
                        comb_data_ue[p] = 1'b1;
                        cycle_ue        = cycle_ue + 32'd1;
                    end
                end
                if (hdr_nz) begin
                    cycle_ue = cycle_ue + 32'd1;
                end
            end
        end
    end

    // Decode registered egress (port, VC) fire bitmap
    always_comb begin
        egress_vc_fire = '0;
        for (int p = 0; p < NUM_PORTS; ++p) begin
            logic [VC_W-1:0] vc_idx;
            vc_idx = VC_W'(int'(flit_r[p].hdr.vn));
            if (flit_r[p].valid && (int'(flit_r[p].hdr.vn) < NUM_VCS)) begin
                egress_vc_fire[p][vc_idx] = 1'b1;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int p = 0; p < NUM_PORTS; ++p) begin
                flit_r[p]        <= '0;
                hdr_err_r[p]     <= 1'b0;
                data_ce_r[p]     <= 1'b0;
                data_ue_r[p]     <= 1'b0;
                port_flits_r[p]  <= 32'd0;
                port_stalls_r[p] <= 32'd0;
            end
            ce_cnt_r <= 32'd0;
            ue_cnt_r <= 32'd0;
        end else begin
            for (int p = 0; p < NUM_PORTS; ++p) begin
                if (stall_in[p]) begin
                    port_stalls_r[p] <= port_stalls_r[p] + 32'd1;
                end else begin
                    flit_r[p]    <= in_flit[p];
                    hdr_err_r[p] <= comb_hdr_err[p];
                    data_ce_r[p] <= comb_data_ce[p];
                    data_ue_r[p] <= comb_data_ue[p];
                    if (in_flit[p].valid) begin
                        port_flits_r[p] <= port_flits_r[p] + 32'd1;
                    end
                end
            end
            ce_cnt_r <= ce_cnt_r + cycle_ce;
            ue_cnt_r <= ue_cnt_r + cycle_ue;
        end
    end

    assign out_flit              = flit_r;
    assign out_stalled           = stall_in;
    assign hdr_ecc_err           = hdr_err_r;
    assign data_ecc_ce           = data_ce_r;
    assign data_ecc_ue           = data_ue_r;
    assign port_egress_flits_out = port_flits_r;
    assign port_stall_cycles_out = port_stalls_r;
    assign ecc_ce_count_out      = ce_cnt_r;
    assign ecc_ue_count_out      = ue_cnt_r;

endmodule
