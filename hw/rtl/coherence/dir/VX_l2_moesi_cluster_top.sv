// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_moesi_cluster_top #(
    parameter int NUM_SLICES = 4,
    parameter int NUM_SETS   = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS   = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int NUM_BANKS  = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int MSHR_DEPTH = VX_l2_moesi_pkg::L2_SIM_MSHR_DEPTH,
    parameter int WB_DEPTH   = VX_l2_moesi_pkg::L2_SIM_WB_DEPTH,
    parameter int SF_SETS    = VX_l2_moesi_pkg::L2_SIM_SF_SETS,
    parameter int SF_WAYS    = VX_l2_moesi_pkg::L2_SIM_SF_WAYS
) (
    input  logic                                                      clk,
    input  logic                                                      reset,
    input  logic                                                      dual_die_en,
    input  logic                                                      local_die_id,
    input  VX_l2_moesi_pkg::l2_repl_policy_e                          repl_policy,
    input  logic                                                      scrub_en,
    // Incoming coherence requests (from local NoC or UCIe D2D proxy)
    input  VX_l2_moesi_pkg::l2_coh_req_t [NUM_SLICES-1:0]             req_in,
    output logic [NUM_SLICES-1:0]                                     req_ready,
    // Incoming snoop responses / inv acks from requesters
    input  VX_l2_moesi_pkg::l2_coh_rsp_t [NUM_SLICES-1:0]             snp_rsp_in,
    output logic [NUM_SLICES-1:0]                                     snp_rsp_ready,
    // Outgoing snoops to NoC / UCIe D2D
    output VX_l2_moesi_pkg::l2_coh_snp_t [NUM_SLICES-1:0]             snp_out,
    input  logic [NUM_SLICES-1:0]                                     snp_out_ready,
    // Outgoing coherence responses to NoC / UCIe D2D
    output VX_l2_moesi_pkg::l2_coh_rsp_t [NUM_SLICES-1:0]             rsp_out,
    input  logic [NUM_SLICES-1:0]                                     rsp_out_ready,
    // Backing memory (HBM3E) fill & writeback port per slice
    output VX_p2_coh_bridge_pkg::p2_backing_mem_req_t [NUM_SLICES-1:0] mem_req_out,
    input  logic [NUM_SLICES-1:0]                                      mem_req_ready,
    input  VX_p2_coh_bridge_pkg::p2_backing_mem_rsp_t [NUM_SLICES-1:0] mem_rsp_in,
    output logic [NUM_SLICES-1:0]                                      mem_rsp_ready,
    // Fault injection & cluster telemetry
    input  logic                                                      ecc_inj_en,
    input  logic [71:0]                                               ecc_inj_mask,
    output VX_l2_moesi_pkg::l2_ecc_status_t                           ecc_status_out,
    output VX_l2_moesi_pkg::l2_perf_cnt_t                             perf_cnt_out
);

    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int SLICE_ID_W = (NUM_SLICES > 1) ? $clog2(NUM_SLICES) : 1;

    `STATIC_ASSERT(NUM_SLICES >= 1 && NUM_SLICES <= P2_MAX_SLICES, ("NUM_SLICES must be in [1, 8]"))

    // Per-slice hash router & cross-slice ingress arbitration
    logic [NUM_SLICES-1:0][NUM_SLICES-1:0] port_to_slice_valid_w;
    logic [NUM_SLICES-1:0][NUM_SLICES-1:0] port_to_slice_ready_w;
    l2_coh_req_t [NUM_SLICES-1:0]          hashed_req_w;
    logic [NUM_SLICES-1:0]                 port_remote_die_valid_w;
    logic [NUM_SLICES-1:0][SLICE_ID_W-1:0] port_routed_slice_w;
    logic [NUM_SLICES-1:0][5:0]            port_routed_hbm_pc_w;

    l2_coh_req_t [NUM_SLICES-1:0]          slice_req_in_w;
    logic [NUM_SLICES-1:0]                 slice_req_ready_w;

    l2_ecc_status_t [NUM_SLICES-1:0]       slice_ecc_status_w;
    l2_perf_cnt_t   [NUM_SLICES-1:0]       slice_perf_cnt_w;

    // Instantiate per-ingress VX_l2_slice_hash_router to map req_in[p].addr -> home slice
    for (genvar p = 0; p < NUM_SLICES; ++p) begin : g_hash_router
        logic [NUM_SLICES-1:0] router_slice_ready_w;
        logic                  remote_die_ready_w;

        // Remote-die requests delivered to this home cluster fall back to slice p
        assign remote_die_ready_w = port_to_slice_ready_w[p][p];

        for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_map_rdy
            assign router_slice_ready_w[s] = port_to_slice_ready_w[p][s];
        end

        VX_l2_slice_hash_router #(
            .NUM_SLICES (NUM_SLICES)
        ) u_slice_hash_router (
            .clk                  (clk),
            .reset                (reset),
            .dual_die_en          (dual_die_en),
            .local_die_id         (local_die_id),
            .req_in               (req_in[p]),
            .req_ready            (req_ready[p]),
            .slice_req_valid      (port_to_slice_valid_w[p]),
            .slice_req_ready      (router_slice_ready_w),
            .slice_req_out        (hashed_req_w[p]),
            .remote_die_req_valid (port_remote_die_valid_w[p]),
            .remote_die_req_ready (remote_die_ready_w),
            .routed_slice_id      (port_routed_slice_w[p]),
            .routed_hbm_pc        (port_routed_hbm_pc_w[p])
        );

        `UNUSED_VAR (port_routed_slice_w[p])
        `UNUSED_VAR (port_routed_hbm_pc_w[p])
    end

    // Per-slice round-robin arbiter across the NUM_SLICES ingress hash-router ports
    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_slice_arb
        logic [NUM_SLICES-1:0] req_cand_vec_w;
        logic [SLICE_ID_W-1:0] rr_ptr_r;
        logic                  grant_found_w;
        logic [SLICE_ID_W-1:0] grant_port_w;

        for (genvar p = 0; p < NUM_SLICES; ++p) begin : g_cand
            // Accept either direct slice match or local-fallthrough when address hashed to peer
            assign req_cand_vec_w[p] = port_to_slice_valid_w[p][s] ||
                                       ((p == s) && port_remote_die_valid_w[p]);
        end

        always_comb begin
            grant_found_w = 1'b0;
            grant_port_w  = '0;
            for (int off = 0; off < NUM_SLICES; ++off) begin
                logic [SLICE_ID_W-1:0] cand_p;
                cand_p = SLICE_ID_W'((int'(rr_ptr_r) + off) % NUM_SLICES);
                if (req_cand_vec_w[cand_p] && !grant_found_w) begin
                    grant_found_w = 1'b1;
                    grant_port_w  = cand_p;
                end
            end
        end

        always_ff @(posedge clk) begin
            if (reset) begin
                rr_ptr_r <= '0;
            end else if (grant_found_w && slice_req_ready_w[s]) begin
                rr_ptr_r <= SLICE_ID_W'((int'(grant_port_w) + 1) % NUM_SLICES);
            end
        end

        always_comb begin
            slice_req_in_w[s]       = hashed_req_w[grant_port_w];
            slice_req_in_w[s].valid = grant_found_w;
            for (int p = 0; p < NUM_SLICES; ++p) begin
                port_to_slice_ready_w[p][s] = grant_found_w &&
                                              (SLICE_ID_W'(p) == grant_port_w) &&
                                              slice_req_ready_w[s];
            end
        end
    end

    // Instantiate NUM_SLICES coherent L2/SLC slice controllers
    for (genvar s = 0; s < NUM_SLICES; ++s) begin : g_coh_slices
        VX_l2_coh_slice_top #(
            .SLICE_ID   (s),
            .NUM_SETS   (NUM_SETS),
            .NUM_WAYS   (NUM_WAYS),
            .NUM_BANKS  (NUM_BANKS),
            .MSHR_DEPTH (MSHR_DEPTH),
            .WB_DEPTH   (WB_DEPTH),
            .SF_SETS    (SF_SETS),
            .SF_WAYS    (SF_WAYS)
        ) u_coh_slice (
            .clk            (clk),
            .reset          (reset),
            .local_die_id   (local_die_id),
            .repl_policy    (repl_policy),
            .scrub_en       (scrub_en),
            .req_in         (slice_req_in_w[s]),
            .req_ready      (slice_req_ready_w[s]),
            .snp_rsp_in     (snp_rsp_in[s]),
            .snp_rsp_ready  (snp_rsp_ready[s]),
            .snp_out        (snp_out[s]),
            .snp_out_ready  (snp_out_ready[s]),
            .rsp_out        (rsp_out[s]),
            .rsp_out_ready  (rsp_out_ready[s]),
            .mem_req_out    (mem_req_out[s]),
            .mem_req_ready  (mem_req_ready[s]),
            .mem_rsp_in     (mem_rsp_in[s]),
            .mem_rsp_ready  (mem_rsp_ready[s]),
            .ecc_inj_en     (ecc_inj_en && (s == 0)),
            .ecc_inj_mask   (ecc_inj_mask),
            .ecc_status_out (slice_ecc_status_w[s]),
            .perf_cnt_out   (slice_perf_cnt_w[s])
        );
    end

    // Cluster-wide ECC status and performance counter aggregation
    always_comb begin
        ecc_status_out = '0;
        perf_cnt_out   = '0;

        for (int s = 0; s < NUM_SLICES; ++s) begin
            if (slice_ecc_status_w[s].ce_detected) begin
                ecc_status_out.ce_detected   = 1'b1;
                ecc_status_out.last_syndrome = slice_ecc_status_w[s].last_syndrome;
                ecc_status_out.last_set      = slice_ecc_status_w[s].last_set;
                ecc_status_out.last_way      = slice_ecc_status_w[s].last_way;
            end
            if (slice_ecc_status_w[s].ue_detected) begin
                ecc_status_out.ue_detected   = 1'b1;
                ecc_status_out.last_syndrome = slice_ecc_status_w[s].last_syndrome;
                ecc_status_out.last_set      = slice_ecc_status_w[s].last_set;
                ecc_status_out.last_way      = slice_ecc_status_w[s].last_way;
            end
            ecc_status_out.ce_total = ecc_status_out.ce_total + slice_ecc_status_w[s].ce_total;
            ecc_status_out.ue_total = ecc_status_out.ue_total + slice_ecc_status_w[s].ue_total;
            if (slice_ecc_status_w[s].scrub_cycles > ecc_status_out.scrub_cycles) begin
                ecc_status_out.scrub_cycles = slice_ecc_status_w[s].scrub_cycles;
            end

            perf_cnt_out.req_count      = perf_cnt_out.req_count      + slice_perf_cnt_w[s].req_count;
            perf_cnt_out.hit_count      = perf_cnt_out.hit_count      + slice_perf_cnt_w[s].hit_count;
            perf_cnt_out.miss_count     = perf_cnt_out.miss_count     + slice_perf_cnt_w[s].miss_count;
            perf_cnt_out.snoop_sent     = perf_cnt_out.snoop_sent     + slice_perf_cnt_w[s].snoop_sent;
            perf_cnt_out.snoop_hits     = perf_cnt_out.snoop_hits     + slice_perf_cnt_w[s].snoop_hits;
            perf_cnt_out.wb_count       = perf_cnt_out.wb_count       + slice_perf_cnt_w[s].wb_count;
            perf_cnt_out.atomic_ops     = perf_cnt_out.atomic_ops     + slice_perf_cnt_w[s].atomic_ops;
            perf_cnt_out.tensor_red_ops = perf_cnt_out.tensor_red_ops + slice_perf_cnt_w[s].tensor_red_ops;
            perf_cnt_out.mshr_stalls    = perf_cnt_out.mshr_stalls    + slice_perf_cnt_w[s].mshr_stalls;
            perf_cnt_out.ecc_ce_count   = perf_cnt_out.ecc_ce_count   + slice_perf_cnt_w[s].ecc_ce_count;
            perf_cnt_out.ecc_ue_count   = perf_cnt_out.ecc_ue_count   + slice_perf_cnt_w[s].ecc_ue_count;
        end
    end

endmodule
