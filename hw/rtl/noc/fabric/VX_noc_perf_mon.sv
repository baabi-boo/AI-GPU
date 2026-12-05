// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_perf_mon #(
    parameter int MESH_X    = 2,
    parameter int MESH_Y    = 2,
    parameter int NUM_LINKS = (MESH_X * (MESH_Y > 1 ? (MESH_Y - 1) : 0) * 2) +
                              ((MESH_X > 1 ? (MESH_X - 1) : 0) * MESH_Y * 2)
) (
    input  logic                                            clk,
    input  logic                                            reset,
    // Per-router telemetry structs
    input  VX_noc_pkg::noc_perf_cnt_t [MESH_X*MESH_Y-1:0]   router_perf_in,
    // Per-node NIU TX/RX telemetry
    input  logic [MESH_X*MESH_Y-1:0][31:0]                  niu_injected_in,
    input  logic [MESH_X*MESH_Y-1:0][31:0]                  niu_ejected_in,
    input  logic [MESH_X*MESH_Y-1:0][31:0]                  niu_credit_stalls_in,
    input  logic [MESH_X*MESH_Y-1:0][31:0]                  niu_ecc_ce_in,
    input  logic [MESH_X*MESH_Y-1:0][31:0]                  niu_ecc_ue_in,
    // Inter-router link utilization & header error counts
    input  logic [(`MAX(NUM_LINKS,1))-1:0]                  link_active_in,
    input  logic [(`MAX(NUM_LINKS,1))-1:0][31:0]            link_flit_cnt_in,
    input  logic [(`MAX(NUM_LINKS,1))-1:0][31:0]            link_err_cnt_in,
    // Watchdog telemetry
    input  logic [31:0]                                     watchdog_trips_in,
    input  logic [15:0]                                     max_stall_cycles_in,
    // Aggregated system NoC performance counters & utilization metrics
    output VX_noc_pkg::noc_perf_cnt_t                       perf_cnt_out,
    output logic [31:0]                                     active_link_cycles_out,
    output logic [31:0]                                     total_link_flits_out,
    output logic [31:0]                                     link_hdr_errs_out,
    output logic [15:0]                                     peak_stall_cycles_out
);
    import VX_noc_pkg::*;

    localparam int NUM_NODES = MESH_X * MESH_Y;
    localparam int EFF_LINKS = `MAX(NUM_LINKS, 1);

    `STATIC_ASSERT(NUM_NODES >= 1 && NUM_NODES <= NOC_MAX_NODES, ("NUM_NODES out of range"))

    // -------------------------------------------------------------------------
    // Combinational Reduction Across Routers, NIUs, and Links
    // -------------------------------------------------------------------------
    noc_perf_cnt_t comb_perf;
    logic [31:0]   comb_link_flits;
    logic [31:0]   comb_link_errs;
    logic          any_link_active;

    always_comb begin
        comb_perf       = '0;
        comb_link_flits = 32'd0;
        comb_link_errs  = 32'd0;
        any_link_active = 1'b0;

        for (int n = 0; n < NUM_NODES; ++n) begin
            comb_perf.flits_injected     = comb_perf.flits_injected + niu_injected_in[n];
            comb_perf.flits_ejected      = comb_perf.flits_ejected + niu_ejected_in[n];
            comb_perf.flits_routed       = comb_perf.flits_routed + router_perf_in[n].flits_routed;
            comb_perf.credit_stalls      = comb_perf.credit_stalls +
                                           router_perf_in[n].credit_stalls +
                                           niu_credit_stalls_in[n];
            comb_perf.vc_alloc_conflicts = comb_perf.vc_alloc_conflicts +
                                           router_perf_in[n].vc_alloc_conflicts;
            comb_perf.sw_alloc_conflicts = comb_perf.sw_alloc_conflicts +
                                           router_perf_in[n].sw_alloc_conflicts;
            comb_perf.mcast_forks        = comb_perf.mcast_forks +
                                           router_perf_in[n].mcast_forks;
            comb_perf.ecc_ce_count       = comb_perf.ecc_ce_count +
                                           router_perf_in[n].ecc_ce_count +
                                           niu_ecc_ce_in[n];
            comb_perf.ecc_ue_count       = comb_perf.ecc_ue_count +
                                           router_perf_in[n].ecc_ue_count +
                                           niu_ecc_ue_in[n];
        end

        if (NUM_LINKS > 0) begin
            for (int l = 0; l < EFF_LINKS; ++l) begin
                if (link_active_in[l]) begin
                    any_link_active = 1'b1;
                end
                comb_link_flits = comb_link_flits + link_flit_cnt_in[l];
                comb_link_errs  = comb_link_errs + link_err_cnt_in[l];
            end
        end

        comb_perf.watchdog_trips = watchdog_trips_in;
    end

    // -------------------------------------------------------------------------
    // Registered Telemetry Outputs & Peak Utilization Watermarks
    // -------------------------------------------------------------------------
    noc_perf_cnt_t perf_cnt_q;
    logic [31:0]   active_link_cyc_q;
    logic [31:0]   total_link_flits_q;
    logic [31:0]   link_hdr_errs_q;
    logic [15:0]   peak_stall_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            perf_cnt_q         <= '0;
            active_link_cyc_q  <= 32'd0;
            total_link_flits_q <= 32'd0;
            link_hdr_errs_q    <= 32'd0;
            peak_stall_q       <= 16'd0;
        end else begin
            perf_cnt_q         <= comb_perf;
            total_link_flits_q <= comb_link_flits;
            link_hdr_errs_q    <= comb_link_errs;
            if (any_link_active) begin
                active_link_cyc_q <= active_link_cyc_q + 32'd1;
            end
            if (max_stall_cycles_in > peak_stall_q) begin
                peak_stall_q <= max_stall_cycles_in;
            end
        end
    end

    assign perf_cnt_out           = perf_cnt_q;
    assign active_link_cycles_out = active_link_cyc_q;
    assign total_link_flits_out   = total_link_flits_q;
    assign link_hdr_errs_out      = link_hdr_errs_q;
    assign peak_stall_cycles_out  = peak_stall_q;

endmodule
