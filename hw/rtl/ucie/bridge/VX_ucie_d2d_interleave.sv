// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_d2d_interleave #(
    parameter int MESH_X     = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_X,
    parameter int MESH_Y     = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_Y,
    parameter int NUM_SLICES = VX_p2_coh_bridge_pkg::P2_DEFAULT_SLICES
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    dual_die_en,
    input  logic                                    local_die_id,
    // Incoming coherence requests from local agents/NoC
    input  VX_l2_moesi_pkg::l2_coh_req_t            req_in,
    output logic                                    req_ready,
    // Routed local vs remote-die request outputs
    output logic                                    local_req_valid,
    input  logic                                    local_req_ready,
    output VX_l2_moesi_pkg::l2_coh_req_t            local_req_out,
    output logic [$clog2(NUM_SLICES)-1:0]           local_slice_id,
    output VX_noc_pkg::noc_coord_t                  local_slice_coord,
    output logic                                    remote_req_valid,
    input  logic                                    remote_req_ready,
    output VX_l2_moesi_pkg::l2_coh_req_t            remote_req_out,
    output logic                                    remote_home_die,
    output logic [$clog2(NUM_SLICES)-1:0]           remote_slice_id,
    output logic [5:0]                              hbm_pc_out,
    // Address classification query port for responses/snoops
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     probe_addr,
    output logic                                    probe_is_remote,
    output logic                                    probe_home_die,
    output logic [$clog2(NUM_SLICES)-1:0]           probe_slice_id,
    // Telemetry
    output logic [31:0]                             local_routed_cnt,
    output logic [31:0]                             remote_routed_cnt
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
    import VX_ucie_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    `STATIC_ASSERT((NUM_SLICES >= 1) && (NUM_SLICES <= P2_MAX_SLICES), ("NUM_SLICES out of range"))
    `STATIC_ASSERT(`IS_POW2(NUM_SLICES), ("NUM_SLICES must be power of 2"))

    localparam int SLICE_W = $clog2(NUM_SLICES);

    logic                  req_home_die_w;
    logic [L2_SLICE_ID_W-1:0] req_raw_slice_w;
    logic [SLICE_W-1:0]    req_eff_slice_w;
    logic                  req_is_remote_w;
    logic [5:0]            req_hbm_pc_w;

    assign req_home_die_w  = ucie_dual_die_home(req_in.addr, dual_die_en);
    assign req_raw_slice_w = l2_hash_slice_id(req_in.addr, dual_die_en);
    assign req_eff_slice_w = req_raw_slice_w[SLICE_W-1:0];
    assign req_hbm_pc_w    = l2_hash_hbm_pc(req_in.addr, dual_die_en);

    // Do not bounce already-forwarded remote requests across D2D again
    assign req_is_remote_w = dual_die_en &&
                             (req_home_die_w != local_die_id) &&
                             (req_in.src_die == local_die_id) &&
                             (req_in.op != COH_REQ_D2D_FWD);

    assign local_req_valid   = req_in.valid && !req_is_remote_w;
    assign local_req_out     = req_in;
    assign local_slice_id    = req_eff_slice_w;
    assign local_slice_coord = p2_slice_to_coord({{(L2_SLICE_ID_W-SLICE_W){1'b0}}, req_eff_slice_w}, MESH_X);

    assign remote_req_valid  = req_in.valid && req_is_remote_w;
    assign remote_req_out    = req_in;
    assign remote_home_die   = req_home_die_w;
    assign remote_slice_id   = req_eff_slice_w;
    assign hbm_pc_out        = req_hbm_pc_w;

    assign req_ready         = req_is_remote_w ? remote_req_ready : local_req_ready;

    // Secondary address probe path
    logic [L2_SLICE_ID_W-1:0] probe_raw_slice_w;
    assign probe_home_die    = ucie_dual_die_home(probe_addr, dual_die_en);
    assign probe_is_remote   = dual_die_en && (probe_home_die != local_die_id);
    assign probe_raw_slice_w = l2_hash_slice_id(probe_addr, dual_die_en);
    assign probe_slice_id    = probe_raw_slice_w[SLICE_W-1:0];

    `UNUSED_PARAM (MESH_Y)
    `UNUSED_VAR (req_raw_slice_w)
    `UNUSED_VAR (probe_raw_slice_w)

    logic [31:0] local_cnt_q;
    logic [31:0] remote_cnt_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            local_cnt_q  <= 32'd0;
            remote_cnt_q <= 32'd0;
        end else if (req_in.valid && req_ready) begin
            if (req_is_remote_w) begin
                remote_cnt_q <= remote_cnt_q + 32'd1;
            end else begin
                local_cnt_q <= local_cnt_q + 32'd1;
            end
        end
    end

    assign local_routed_cnt  = local_cnt_q;
    assign remote_routed_cnt = remote_cnt_q;

endmodule
