// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_dir_perf_mon #(
    parameter int SLICE_ID = 0
) (
    input  logic                                   clk,
    input  logic                                   reset,
    // Event strobes from coherence slice submodules
    input  logic                                   evt_req_valid,
    input  VX_l2_moesi_pkg::coh_req_op_e           evt_req_op,
    input  logic                                   evt_l2_hit,
    input  logic                                   evt_l2_miss,
    input  logic                                   evt_snoop_sent,
    input  logic                                   evt_snoop_hit,
    input  logic                                   evt_wb_commit,
    input  logic                                   evt_mshr_stall,
    input  logic                                   evt_ecc_ce,
    input  logic                                   evt_ecc_ue,
    input  logic                                   evt_sf_hit,
    input  logic                                   evt_sf_filtered,
    input  logic                                   evt_sf_eviction,
    input  logic                                   evt_race_resolved,
    input  logic                                   evt_poison_seen,
    // External snapshot counters from L2 datapath & directory blocks
    input  logic [31:0]                            slc_atomic_ops_in,
    input  logic [31:0]                            slc_wb_count_in,
    input  VX_l2_moesi_pkg::l2_ecc_status_t        slc_ecc_status_in,
    // Aggregated telemetry outputs
    output VX_l2_moesi_pkg::l2_perf_cnt_t          perf_cnt_out,
    output logic [31:0]                            sf_hit_cnt_out,
    output logic [31:0]                            sf_filtered_cnt_out,
    output logic [31:0]                            sf_eviction_cnt_out,
    output logic [31:0]                            race_resolved_cnt_out,
    output logic [31:0]                            poison_cnt_out
);

    import VX_l2_moesi_pkg::*;

    `UNUSED_PARAM (SLICE_ID)

    l2_perf_cnt_t perf_r;
    logic [31:0]  sf_hit_cnt_r;
    logic [31:0]  sf_filtered_cnt_r;
    logic [31:0]  sf_eviction_cnt_r;
    logic [31:0]  race_resolved_cnt_r;
    logic [31:0]  poison_cnt_r;
    logic [31:0]  dir_ecc_ce_r;
    logic [31:0]  dir_ecc_ue_r;
    logic [31:0]  dir_wb_cnt_r;

    always_ff @(posedge clk) begin
        if (reset) begin
            perf_r              <= '0;
            sf_hit_cnt_r        <= 32'd0;
            sf_filtered_cnt_r   <= 32'd0;
            sf_eviction_cnt_r   <= 32'd0;
            race_resolved_cnt_r <= 32'd0;
            poison_cnt_r        <= 32'd0;
            dir_ecc_ce_r        <= 32'd0;
            dir_ecc_ue_r        <= 32'd0;
            dir_wb_cnt_r        <= 32'd0;
        end else begin
            if (evt_req_valid) begin
                perf_r.req_count <= perf_r.req_count + 32'd1;
                if (evt_req_op == COH_REQ_ATOMIC) begin
                    perf_r.atomic_ops <= perf_r.atomic_ops + 32'd1;
                end else if (evt_req_op == COH_REQ_TENSOR_RED) begin
                    perf_r.tensor_red_ops <= perf_r.tensor_red_ops + 32'd1;
                end
            end
            if (evt_l2_hit) begin
                perf_r.hit_count <= perf_r.hit_count + 32'd1;
            end
            if (evt_l2_miss) begin
                perf_r.miss_count <= perf_r.miss_count + 32'd1;
            end
            if (evt_snoop_sent) begin
                perf_r.snoop_sent <= perf_r.snoop_sent + 32'd1;
            end
            if (evt_snoop_hit) begin
                perf_r.snoop_hits <= perf_r.snoop_hits + 32'd1;
            end
            if (evt_wb_commit) begin
                dir_wb_cnt_r <= dir_wb_cnt_r + 32'd1;
            end
            if (evt_mshr_stall) begin
                perf_r.mshr_stalls <= perf_r.mshr_stalls + 32'd1;
            end
            if (evt_ecc_ce) begin
                dir_ecc_ce_r <= dir_ecc_ce_r + 32'd1;
            end
            if (evt_ecc_ue) begin
                dir_ecc_ue_r <= dir_ecc_ue_r + 32'd1;
            end
            if (evt_sf_hit) begin
                sf_hit_cnt_r <= sf_hit_cnt_r + 32'd1;
            end
            if (evt_sf_filtered) begin
                sf_filtered_cnt_r <= sf_filtered_cnt_r + 32'd1;
            end
            if (evt_sf_eviction) begin
                sf_eviction_cnt_r <= sf_eviction_cnt_r + 32'd1;
            end
            if (evt_race_resolved) begin
                race_resolved_cnt_r <= race_resolved_cnt_r + 32'd1;
            end
            if (evt_poison_seen) begin
                poison_cnt_r <= poison_cnt_r + 32'd1;
            end
        end
    end

    // Combine local directory counts with L2 datapath ECC/WB/atomic counters
    always_comb begin
        perf_cnt_out              = perf_r;
        perf_cnt_out.atomic_ops   = (slc_atomic_ops_in > perf_r.atomic_ops) ? slc_atomic_ops_in : perf_r.atomic_ops;
        perf_cnt_out.wb_count     = dir_wb_cnt_r + slc_wb_count_in;
        perf_cnt_out.ecc_ce_count = dir_ecc_ce_r + slc_ecc_status_in.ce_total;
        perf_cnt_out.ecc_ue_count = dir_ecc_ue_r + slc_ecc_status_in.ue_total;
    end

    assign sf_hit_cnt_out        = sf_hit_cnt_r;
    assign sf_filtered_cnt_out   = sf_filtered_cnt_r;
    assign sf_eviction_cnt_out   = sf_eviction_cnt_r;
    assign race_resolved_cnt_out = race_resolved_cnt_r;
    assign poison_cnt_out        = poison_cnt_r;

    `UNUSED_VAR (slc_ecc_status_in.ce_detected)
    `UNUSED_VAR (slc_ecc_status_in.ue_detected)
    `UNUSED_VAR (slc_ecc_status_in.last_syndrome)
    `UNUSED_VAR (slc_ecc_status_in.last_set)
    `UNUSED_VAR (slc_ecc_status_in.last_way)
    `UNUSED_VAR (slc_ecc_status_in.scrub_cycles)

endmodule
