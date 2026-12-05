// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_p2_noc_l2_ucie_adapter #(
    parameter int MESH_X     = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_X,
    parameter int MESH_Y     = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_Y,
    parameter int NUM_SLICES = VX_p2_coh_bridge_pkg::P2_DEFAULT_SLICES
) (
    input  logic                                                      clk,
    input  logic                                                      reset,
    input  logic                                                      dual_die_en,
    input  logic                                                      local_die_id,
    // External compute-cluster / L1 agent ports
    input  VX_l2_moesi_pkg::l2_coh_req_t [MESH_X*MESH_Y-1:0]          core_req_in,
    output logic [MESH_X*MESH_Y-1:0]                                  core_req_ready,
    output VX_l2_moesi_pkg::l2_coh_snp_t [MESH_X*MESH_Y-1:0]          core_snp_out,
    input  logic [MESH_X*MESH_Y-1:0]                                  core_snp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t [MESH_X*MESH_Y-1:0]          core_snp_rsp_in,
    output logic [MESH_X*MESH_Y-1:0]                                  core_snp_rsp_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t [MESH_X*MESH_Y-1:0]          core_rsp_out,
    input  logic [MESH_X*MESH_Y-1:0]                                  core_rsp_ready,
    // VX_noc_mesh_top NIU ports
    output VX_l2_moesi_pkg::l2_coh_req_t [MESH_X*MESH_Y-1:0]          niu_req_in,
    input  logic [MESH_X*MESH_Y-1:0]                                  niu_req_ready,
    input  VX_l2_moesi_pkg::l2_coh_req_t [MESH_X*MESH_Y-1:0]          niu_req_out,
    output logic [MESH_X*MESH_Y-1:0]                                  niu_req_out_ready,
    output VX_l2_moesi_pkg::l2_coh_snp_t [MESH_X*MESH_Y-1:0]          niu_snp_in,
    input  logic [MESH_X*MESH_Y-1:0]                                  niu_snp_ready,
    input  VX_l2_moesi_pkg::l2_coh_snp_t [MESH_X*MESH_Y-1:0]          niu_snp_out,
    output logic [MESH_X*MESH_Y-1:0]                                  niu_snp_out_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t [MESH_X*MESH_Y-1:0]          niu_rsp_in,
    input  logic [MESH_X*MESH_Y-1:0]                                  niu_rsp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t [MESH_X*MESH_Y-1:0]          niu_rsp_out,
    output logic [MESH_X*MESH_Y-1:0]                                  niu_rsp_out_ready,
    // VX_l2_moesi_cluster_top slice ports
    output VX_l2_moesi_pkg::l2_coh_req_t [NUM_SLICES-1:0]             l2_req_in,
    input  logic [NUM_SLICES-1:0]                                     l2_req_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t [NUM_SLICES-1:0]             l2_snp_rsp_in,
    input  logic [NUM_SLICES-1:0]                                     l2_snp_rsp_ready,
    input  VX_l2_moesi_pkg::l2_coh_snp_t [NUM_SLICES-1:0]             l2_snp_out,
    output logic [NUM_SLICES-1:0]                                     l2_snp_out_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t [NUM_SLICES-1:0]             l2_rsp_out,
    output logic [NUM_SLICES-1:0]                                     l2_rsp_out_ready,
    // UCIe Home Proxy ports
    output VX_l2_moesi_pkg::l2_coh_req_t                              ucie_tx_req_out,
    input  logic                                                      ucie_tx_req_ready,
    output VX_l2_moesi_pkg::l2_coh_snp_t                              ucie_tx_snp_out,
    input  logic                                                      ucie_tx_snp_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t                              ucie_tx_rsp_out,
    input  logic                                                      ucie_tx_rsp_ready,
    input  VX_l2_moesi_pkg::l2_coh_req_t                              ucie_rx_req_in,
    output logic                                                      ucie_rx_req_ready,
    input  VX_l2_moesi_pkg::l2_coh_snp_t                              ucie_rx_snp_in,
    output logic                                                      ucie_rx_snp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t                              ucie_rx_rsp_in,
    output logic                                                      ucie_rx_rsp_ready,
    // Telemetry
    output logic [31:0]                                               local_slice_hits_out,
    output logic [31:0]                                               remote_die_fwds_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
    import VX_ucie_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int NUM_NODES = MESH_X * MESH_Y;
    localparam int SLICE_W   = $clog2(NUM_SLICES);

    `STATIC_ASSERT(NUM_NODES == NUM_SLICES, ("Adapter expects 1 L2 slice per mesh node (NUM_NODES == NUM_SLICES)"))

    // -------------------------------------------------------------------------
    // 1. REQ Channel: core_req_in + ucie_rx_req_in -> Interleave -> niu_req_in / ucie_tx_req_out
    //    NoC Ejection: niu_req_out -> l2_req_in
    // -------------------------------------------------------------------------
    logic [NUM_NODES-1:0] core_req_is_rem_w;
    logic [NUM_NODES-1:0] core_req_rem_gnt_w;
    logic [NUM_NODES-1:0] core_req_rem_req_w;
    logic [$clog2(NUM_NODES)-1:0] rem_req_arb_idx_w;
    logic                         rem_req_arb_valid_w;

    // Interleave classification for each core_req_in port + gateway check for ucie_rx_req_in
    l2_coh_req_t [NUM_NODES-1:0] core_req_local_w;
    logic [NUM_NODES-1:0]        core_req_local_ready_w;
    logic [NUM_NODES-1:0]        core_req_remote_ready_w;

    genvar n;
    generate
        for (n = 0; n < NUM_NODES; ++n) begin : g_req_interleave
            logic                     loc_val_w, rem_val_w;
            logic [SLICE_W-1:0]       loc_slc_w, rem_slc_w, prb_slc_w;
            noc_coord_t               loc_coord_w;
            logic                     rem_hdie_w, prb_rem_w, prb_hdie_w;
            logic [5:0]               hbm_pc_w;
            logic [31:0]              loc_cnt_w, rem_cnt_w;
            l2_coh_req_t              loc_req_w, rem_req_w;

            VX_ucie_d2d_interleave #(
                .MESH_X     (MESH_X),
                .MESH_Y     (MESH_Y),
                .NUM_SLICES (NUM_SLICES)
            ) u_req_ilv (
                .clk               (clk),
                .reset             (reset),
                .dual_die_en       (dual_die_en),
                .local_die_id      (local_die_id),
                .req_in            (core_req_in[n]),
                .req_ready         (core_req_ready[n]),
                .local_req_valid   (loc_val_w),
                .local_req_ready   (core_req_local_ready_w[n]),
                .local_req_out     (loc_req_w),
                .local_slice_id    (loc_slc_w),
                .local_slice_coord (loc_coord_w),
                .remote_req_valid  (rem_val_w),
                .remote_req_ready  (core_req_remote_ready_w[n]),
                .remote_req_out    (rem_req_w),
                .remote_home_die   (rem_hdie_w),
                .remote_slice_id   (rem_slc_w),
                .hbm_pc_out        (hbm_pc_w),
                .probe_addr        (core_req_in[n].addr),
                .probe_is_remote   (prb_rem_w),
                .probe_home_die    (prb_hdie_w),
                .probe_slice_id    (prb_slc_w),
                .local_routed_cnt  (loc_cnt_w),
                .remote_routed_cnt (rem_cnt_w)
            );
            `UNUSED_VAR (loc_slc_w)
            `UNUSED_VAR (loc_coord_w)
            `UNUSED_VAR (rem_hdie_w)
            `UNUSED_VAR (rem_slc_w)
            `UNUSED_VAR (hbm_pc_w)
            `UNUSED_VAR (prb_rem_w)
            `UNUSED_VAR (prb_hdie_w)
            `UNUSED_VAR (prb_slc_w)
            `UNUSED_VAR (loc_cnt_w)
            `UNUSED_VAR (rem_cnt_w)
            `UNUSED_VAR (rem_req_w)
            `UNUSED_VAR (loc_req_w.valid)
            `UNUSED_VAR (loc_req_w.src_node)
            `UNUSED_VAR (loc_req_w.src_die)

            assign core_req_local_w[n].valid       = loc_val_w;
            assign core_req_local_w[n].txn_id      = loc_req_w.txn_id;
            assign core_req_local_w[n].src_node    = dual_die_en ? {1'b0, local_die_id, 3'(n)} : L2_NODE_ID_W'(n);
            assign core_req_local_w[n].src_die     = local_die_id;
            assign core_req_local_w[n].op          = loc_req_w.op;
            assign core_req_local_w[n].amo_op      = loc_req_w.amo_op;
            assign core_req_local_w[n].dtype       = loc_req_w.dtype;
            assign core_req_local_w[n].addr        = loc_req_w.addr;
            assign core_req_local_w[n].sector_mask = loc_req_w.sector_mask;
            assign core_req_local_w[n].wdata       = loc_req_w.wdata;
            assign core_req_local_w[n].cmp_data    = loc_req_w.cmp_data;
            assign core_req_local_w[n].mig_part_id = loc_req_w.mig_part_id;
            assign core_req_local_w[n].qos         = loc_req_w.qos;
            assign core_req_local_w[n].poison      = loc_req_w.poison;

            assign core_req_is_rem_w[n]  = rem_val_w;
            assign core_req_rem_req_w[n] = rem_val_w;
        end
    endgenerate

    // Inject ucie_rx_req_in onto NoC port 0 (with priority over local core 0)
    // and route core_req_local_w[n] onto niu_req_in[n]
    assign ucie_rx_req_ready = niu_req_ready[0];

    always_comb begin
        for (int i = 0; i < NUM_NODES; ++i) begin
            niu_req_in[i]             = core_req_local_w[i];
            core_req_local_ready_w[i] = !core_req_is_rem_w[i] && niu_req_ready[i];
        end
        if (ucie_rx_req_in.valid) begin
            niu_req_in[0]             = ucie_rx_req_in;
            core_req_local_ready_w[0] = 1'b0;
        end
    end

    // Arbitrate remote-die requests across local cores -> ucie_tx_req_out
    VX_rr_arbiter #(
        .NUM_REQS (NUM_NODES)
    ) u_rem_req_arb (
        .clk          (clk),
        .reset        (reset),
        .requests     (core_req_rem_req_w),
        .grant_index  (rem_req_arb_idx_w),
        .grant_onehot (core_req_rem_gnt_w),
        .grant_valid  (rem_req_arb_valid_w),
        .grant_ready  (ucie_tx_req_ready)
    );

    always_comb begin
        ucie_tx_req_out = '0;
        for (int i = 0; i < NUM_NODES; ++i) begin
            core_req_remote_ready_w[i] = core_req_rem_gnt_w[i] && ucie_tx_req_ready;
        end
        if (rem_req_arb_valid_w) begin
            ucie_tx_req_out          = core_req_in[rem_req_arb_idx_w];
            ucie_tx_req_out.src_node = {1'b0, local_die_id, 3'(rem_req_arb_idx_w)};
            ucie_tx_req_out.src_die  = local_die_id;
        end
    end
    `UNUSED_VAR (core_req_is_rem_w)

    // NoC REQ ejection directly feeds L2 slice REQ input
    always_comb begin
        for (int s = 0; s < NUM_SLICES; ++s) begin
            l2_req_in[s]         = niu_req_out[s];
            niu_req_out_ready[s] = l2_req_ready[s];
        end
    end

    // -------------------------------------------------------------------------
    // 2. SNP Channel: l2_snp_out -> Local NoC vs Remote UCIe TX
    //                 ucie_rx_snp_in -> Local NoC
    //                 niu_snp_out -> core_snp_out
    // -------------------------------------------------------------------------
    // Route L2 slice snoops to local NoC agents, remote UCIe TX, or both when
    // sharers span both dies (mask[7:0] = Die 0 nodes, mask[15:8] = Die 1 nodes).
    logic [NUM_SLICES-1:0]         snp_needs_rem_w;
    logic [NUM_SLICES-1:0]         snp_needs_loc_w;
    logic [NUM_SLICES-1:0]         loc_snp_sent_q;
    logic [NUM_SLICES-1:0]         rem_snp_sent_q;
    logic [NUM_SLICES-1:0]         snp_rem_req_w;
    logic [NUM_SLICES-1:0]         snp_rem_gnt_w;
    logic [$clog2(NUM_SLICES)-1:0] snp_rem_idx_w;
    logic                          snp_rem_valid_w;

    always_comb begin
        for (int s = 0; s < NUM_SLICES; ++s) begin
            logic [7:0] rem_mask;
            logic [7:0] loc_mask;
            logic       tgt_is_rem_node;
            logic       tgt_is_loc_node;
            if (local_die_id == 1'b0) begin
                loc_mask = l2_snp_out[s].tgt_mask[7:0];
                rem_mask = l2_snp_out[s].tgt_mask[15:8];
                tgt_is_rem_node = (l2_snp_out[s].tgt_node >= L2_NODE_ID_W'(8));
                tgt_is_loc_node = (l2_snp_out[s].tgt_node <  L2_NODE_ID_W'(8));
            end else begin
                loc_mask = l2_snp_out[s].tgt_mask[15:8];
                rem_mask = l2_snp_out[s].tgt_mask[7:0];
                tgt_is_rem_node = (l2_snp_out[s].tgt_node <  L2_NODE_ID_W'(8));
                tgt_is_loc_node = (l2_snp_out[s].tgt_node >= L2_NODE_ID_W'(8));
            end
            snp_needs_rem_w[s] = l2_snp_out[s].valid && dual_die_en &&
                                 ((l2_snp_out[s].tgt_mask != 16'd0) ? (|rem_mask) : tgt_is_rem_node);
            snp_needs_loc_w[s] = l2_snp_out[s].valid &&
                                 (!dual_die_en || ((l2_snp_out[s].tgt_mask != 16'd0) ? (|loc_mask) : tgt_is_loc_node));
            snp_rem_req_w[s]   = snp_needs_rem_w[s] && !rem_snp_sent_q[s];
        end
    end

    VX_rr_arbiter #(
        .NUM_REQS (NUM_SLICES)
    ) u_rem_snp_arb (
        .clk          (clk),
        .reset        (reset),
        .requests     (snp_rem_req_w),
        .grant_index  (snp_rem_idx_w),
        .grant_onehot (snp_rem_gnt_w),
        .grant_valid  (snp_rem_valid_w),
        .grant_ready  (ucie_tx_snp_ready)
    );

    always_comb begin
        ucie_tx_snp_out = '0;
        if (snp_rem_valid_w) begin
            ucie_tx_snp_out = l2_snp_out[snp_rem_idx_w];
        end
    end

    // Inject local snoops from l2_snp_out and remote snoops from ucie_rx_snp_in into niu_snp_in.
    // Normalize die-local node indices (mask[7:0] on Die 0, mask[15:8] on Die 1) before
    // submitting to the local 2D mesh NIU so VX_noc_coh_bridge routes to local node [0..NUM_NODES-1].
    l2_coh_snp_t ucie_rx_snp_norm_w;
    always_comb begin
        ucie_rx_snp_norm_w = ucie_rx_snp_in;
        if (ucie_rx_snp_in.valid) begin
            ucie_rx_snp_norm_w.tgt_node = {2'd0, ucie_rx_snp_in.tgt_node[2:0]};
            if (local_die_id == 1'b0) begin
                ucie_rx_snp_norm_w.tgt_mask = {8'd0, ucie_rx_snp_in.tgt_mask[7:0]};
            end else begin
                ucie_rx_snp_norm_w.tgt_mask = {8'd0, ucie_rx_snp_in.tgt_mask[15:8]};
            end
        end
    end

    logic [NUM_SLICES-1:0] loc_snp_fire_w;
    logic [NUM_SLICES-1:0] rem_snp_fire_w;
    logic [NUM_SLICES-1:0] loc_snp_req_w;

    always_comb begin
        for (int i = 0; i < NUM_NODES; ++i) begin
            logic loc_done;
            logic rem_done;

            loc_snp_req_w[i]  = snp_needs_loc_w[i] && !loc_snp_sent_q[i];
            loc_snp_fire_w[i] = loc_snp_req_w[i] && niu_snp_ready[i];
            rem_snp_fire_w[i] = snp_rem_req_w[i] && snp_rem_gnt_w[i] && ucie_tx_snp_ready;

            loc_done = !snp_needs_loc_w[i] || loc_snp_sent_q[i] || loc_snp_fire_w[i];
            rem_done = !snp_needs_rem_w[i] || rem_snp_sent_q[i] || rem_snp_fire_w[i];

            niu_snp_in[i]       = l2_snp_out[i];
            if (dual_die_en) begin
                niu_snp_in[i].tgt_node = {2'd0, l2_snp_out[i].tgt_node[2:0]};
                niu_snp_in[i].tgt_mask = (local_die_id == 1'b0) ? {8'd0, l2_snp_out[i].tgt_mask[7:0]}
                                                                : {8'd0, l2_snp_out[i].tgt_mask[15:8]};
            end
            niu_snp_in[i].valid = loc_snp_req_w[i];
            l2_snp_out_ready[i] = l2_snp_out[i].valid && loc_done && rem_done;
        end

        ucie_rx_snp_ready = 1'b0;
        if (ucie_rx_snp_in.valid) begin
            if (!loc_snp_req_w[0]) begin
                niu_snp_in[0]     = ucie_rx_snp_norm_w;
                ucie_rx_snp_ready = niu_snp_ready[0];
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            loc_snp_sent_q <= '0;
            rem_snp_sent_q <= '0;
        end else begin
            for (int s = 0; s < NUM_SLICES; ++s) begin
                if (!l2_snp_out[s].valid || l2_snp_out_ready[s]) begin
                    loc_snp_sent_q[s] <= 1'b0;
                    rem_snp_sent_q[s] <= 1'b0;
                end else begin
                    loc_snp_sent_q[s] <= loc_snp_sent_q[s] || loc_snp_fire_w[s];
                    rem_snp_sent_q[s] <= rem_snp_sent_q[s] || rem_snp_fire_w[s];
                end
            end
        end
    end

    // NoC SNP ejection directly feeds core_snp_out
    always_comb begin
        for (int i = 0; i < NUM_NODES; ++i) begin
            core_snp_out[i]      = niu_snp_out[i];
            niu_snp_out_ready[i] = core_snp_ready[i];
        end
    end

    // -------------------------------------------------------------------------
    // 3. RSP Channel:
    //    - core_snp_rsp_in[i] -> home slice on local die (l2_snp_rsp_in or niu_rsp_in) or remote die (ucie_tx_rsp_out)
    //    - l2_rsp_out[s]      -> local node (niu_rsp_in) or remote die (ucie_tx_rsp_out)
    //    - ucie_rx_rsp_in     -> if home is remote vs local: route to l2_snp_rsp_in or niu_rsp_in
    //    - niu_rsp_out[i]     -> core_rsp_out[i] (for core responses) or l2_snp_rsp_in[i] (for snoop responses)
    // -------------------------------------------------------------------------
    // Helper to detect snoop responses vs grant/data/ack responses
    function automatic logic is_snoop_rsp(input coh_rsp_op_e op);
        return (op == COH_RSP_SNP_HIT_M) || (op == COH_RSP_SNP_HIT_O) ||
               (op == COH_RSP_SNP_HIT_S) || (op == COH_RSP_SNP_MISS);
    endfunction

    // Gather all candidates needing ucie_tx_rsp_out:
    //   sources 0..NUM_SLICES-1: l2_rsp_out[s] targeting remote die
    //   sources NUM_SLICES..2*NUM_SLICES-1: core_snp_rsp_in[i] targeting remote die (home_die != local_die_id)
    localparam int RSP_REM_SRCS = 2 * NUM_SLICES;
    logic [RSP_REM_SRCS-1:0]       rsp_rem_reqs_w;
    logic [RSP_REM_SRCS-1:0]       rsp_rem_gnt_w;
    logic [$clog2(RSP_REM_SRCS)-1:0] rsp_rem_idx_w;
    logic                          rsp_rem_valid_w;

    logic [NUM_SLICES-1:0]         l2_rsp_is_rem_w;
    logic [NUM_NODES-1:0]          core_srsp_is_rem_w;

    always_comb begin
        for (int s = 0; s < NUM_SLICES; ++s) begin
            logic dst_die_w;
            dst_die_w              = l2_rsp_out[s].dst_node[3];
            l2_rsp_is_rem_w[s]     = l2_rsp_out[s].valid && dual_die_en && (dst_die_w != local_die_id);
            rsp_rem_reqs_w[s]      = l2_rsp_is_rem_w[s];
        end
        for (int i = 0; i < NUM_NODES; ++i) begin
            logic home_die_w;
            home_die_w                = ucie_dual_die_home(core_snp_rsp_in[i].addr, dual_die_en);
            core_srsp_is_rem_w[i]     = core_snp_rsp_in[i].valid && dual_die_en && (home_die_w != local_die_id);
            rsp_rem_reqs_w[NUM_SLICES + i] = core_srsp_is_rem_w[i];
        end
    end

    VX_rr_arbiter #(
        .NUM_REQS (RSP_REM_SRCS)
    ) u_rem_rsp_arb (
        .clk          (clk),
        .reset        (reset),
        .requests     (rsp_rem_reqs_w),
        .grant_index  (rsp_rem_idx_w),
        .grant_onehot (rsp_rem_gnt_w),
        .grant_valid  (rsp_rem_valid_w),
        .grant_ready  (ucie_tx_rsp_ready)
    );

    always_comb begin
        ucie_tx_rsp_out = '0;
        if (rsp_rem_valid_w) begin
            if (rsp_rem_idx_w < $clog2(RSP_REM_SRCS)'(NUM_SLICES)) begin
                ucie_tx_rsp_out = l2_rsp_out[rsp_rem_idx_w[$clog2(NUM_SLICES)-1:0]];
            end else begin
                ucie_tx_rsp_out = core_snp_rsp_in[rsp_rem_idx_w[$clog2(NUM_SLICES)-1:0]];
            end
        end
    end

    // Local NIU RSP injection:
    // Each node i can inject:
    //   1) l2_rsp_out[i] (if !l2_rsp_is_rem_w[i]), OR
    //   2) core_snp_rsp_in[i] (if !core_srsp_is_rem_w[i] and l2_rsp_out[i] is not using niu_rsp_in[i]), OR
    //   3) ucie_rx_rsp_in (at node 0 when neither l2_rsp_out[0] nor core_snp_rsp_in[0] occupies niu_rsp_in[0],
    //      or directly to l2_snp_rsp_in if it's a snoop response!)
    logic ucie_rx_is_srsp_w;
    logic [SLICE_W-1:0] ucie_rx_srsp_slice_w;
    assign ucie_rx_is_srsp_w    = ucie_rx_rsp_in.valid && is_snoop_rsp(ucie_rx_rsp_in.rsp_op);
    assign ucie_rx_srsp_slice_w = l2_hash_slice_id(ucie_rx_rsp_in.addr, dual_die_en)[SLICE_W-1:0];

    always_comb begin
        for (int i = 0; i < NUM_NODES; ++i) begin
            logic [SLICE_W-1:0] srsp_slice_w;
            srsp_slice_w          = l2_hash_slice_id(core_snp_rsp_in[i].addr, dual_die_en)[SLICE_W-1:0];
            niu_rsp_in[i]         = '0;
            l2_rsp_out_ready[i]   = 1'b0;
            core_snp_rsp_ready[i] = 1'b0;

            if (l2_rsp_is_rem_w[i]) begin
                l2_rsp_out_ready[i] = rsp_rem_gnt_w[i] && ucie_tx_rsp_ready;
            end else if (l2_rsp_out[i].valid) begin
                niu_rsp_in[i]       = l2_rsp_out[i];
                if (dual_die_en) begin
                    niu_rsp_in[i].dst_node = {2'd0, l2_rsp_out[i].dst_node[2:0]};
                end
                l2_rsp_out_ready[i] = niu_rsp_ready[i];
            end else begin
                l2_rsp_out_ready[i] = niu_rsp_ready[i];
            end

            if (core_srsp_is_rem_w[i]) begin
                core_snp_rsp_ready[i] = rsp_rem_gnt_w[NUM_SLICES + i] && ucie_tx_rsp_ready;
            end else if (core_snp_rsp_in[i].valid && !(l2_rsp_out[i].valid && !l2_rsp_is_rem_w[i])) begin
                niu_rsp_in[i]           = core_snp_rsp_in[i];
                niu_rsp_in[i].dst_node  = L2_NODE_ID_W'(srsp_slice_w);
                core_snp_rsp_ready[i]   = niu_rsp_ready[i];
            end else if (!core_snp_rsp_in[i].valid) begin
                core_snp_rsp_ready[i] = niu_rsp_ready[i];
            end
        end

        ucie_rx_rsp_ready = 1'b0;
        if (ucie_rx_rsp_in.valid) begin
            if (ucie_rx_is_srsp_w) begin
                // Snoop response returning from remote die -> delivered via l2_snp_rsp_in below
                ucie_rx_rsp_ready = l2_snp_rsp_ready[ucie_rx_srsp_slice_w];
            end else if (!(l2_rsp_out[0].valid && !l2_rsp_is_rem_w[0]) &&
                         !(core_snp_rsp_in[0].valid && !core_srsp_is_rem_w[0])) begin
                niu_rsp_in[0]          = ucie_rx_rsp_in;
                niu_rsp_in[0].dst_node = {2'd0, ucie_rx_rsp_in.dst_node[2:0]};
                ucie_rx_rsp_ready      = niu_rsp_ready[0];
            end
        end
    end

    // NoC RSP ejection: route snoop responses to l2_snp_rsp_in[s], else to core_rsp_out[i]
    always_comb begin
        for (int i = 0; i < NUM_NODES; ++i) begin
            l2_snp_rsp_in[i]     = '0;
            core_rsp_out[i]      = '0;
            niu_rsp_out_ready[i] = 1'b0;

            if (ucie_rx_is_srsp_w && (ucie_rx_srsp_slice_w == SLICE_W'(i))) begin
                l2_snp_rsp_in[i] = ucie_rx_rsp_in;
                // Keep niu_rsp_out_ready[i] low only if niu_rsp_out[i] also wants l2_snp_rsp_in[i]
                if (niu_rsp_out[i].valid && !is_snoop_rsp(niu_rsp_out[i].rsp_op)) begin
                    core_rsp_out[i]      = niu_rsp_out[i];
                    niu_rsp_out_ready[i] = core_rsp_ready[i];
                end
            end else if (niu_rsp_out[i].valid && is_snoop_rsp(niu_rsp_out[i].rsp_op)) begin
                l2_snp_rsp_in[i]     = niu_rsp_out[i];
                niu_rsp_out_ready[i] = l2_snp_rsp_ready[i];
            end else begin
                core_rsp_out[i]      = niu_rsp_out[i];
                niu_rsp_out_ready[i] = core_rsp_ready[i];
            end
        end
    end

    // Telemetry counters
    logic [31:0] local_hits_q;
    logic [31:0] remote_fwds_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            local_hits_q  <= 32'd0;
            remote_fwds_q <= 32'd0;
        end else begin
            logic [31:0] local_hits_inc;
            local_hits_inc = 32'd0;
            for (int i = 0; i < NUM_NODES; ++i) begin
                if (core_req_in[i].valid && core_req_ready[i] && !core_req_is_rem_w[i]) begin
                    local_hits_inc = local_hits_inc + 32'd1;
                end
            end
            if (local_hits_inc != 32'd0) begin
                local_hits_q <= local_hits_q + local_hits_inc;
            end
            if (ucie_tx_req_out.valid && ucie_tx_req_ready) begin
                remote_fwds_q <= remote_fwds_q + 32'd1;
            end
        end
    end

    assign local_slice_hits_out = local_hits_q;
    assign remote_die_fwds_out  = remote_fwds_q;

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            for (int i = 0; i < NUM_NODES; ++i) begin
                assert (!(core_req_local_ready_w[i] && core_req_remote_ready_w[i]))
                    else $error("VX_p2_noc_l2_ucie_adapter: simultaneous local and remote ready on node %0d", i);
            end
        end
    end
`endif

endmodule
