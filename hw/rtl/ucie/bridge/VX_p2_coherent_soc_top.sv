// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_p2_coherent_soc_top #(
    parameter int MESH_X        = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_X,
    parameter int MESH_Y        = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_Y,
    parameter int NUM_SLICES    = VX_p2_coh_bridge_pkg::P2_DEFAULT_SLICES,
    parameter int NUM_SETS      = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS      = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int NUM_BANKS     = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int MSHR_DEPTH    = VX_l2_moesi_pkg::L2_SIM_MSHR_DEPTH,
    parameter int WB_DEPTH      = VX_l2_moesi_pkg::L2_SIM_WB_DEPTH,
    parameter int SF_SETS       = VX_l2_moesi_pkg::L2_SIM_SF_SETS,
    parameter int SF_WAYS       = VX_l2_moesi_pkg::L2_SIM_SF_WAYS,
    parameter int RETRY_ENTRIES = VX_ucie_pkg::UCIE_SIM_RETRY_ENTRIES
) (
    input  logic                                                      clk,
    input  logic                                                      reset,
    input  logic                                                      die_id,
    input  logic                                                      dual_die_en,
    input  logic                                                      ucie_enable,
    input  logic                                                      ucie_retrain_req,
    input  VX_noc_pkg::noc_qos_cfg_t                                  qos_cfg,
    input  VX_l2_moesi_pkg::l2_repl_policy_e                          repl_policy,
    input  logic                                                      scrub_en,
    // Compute-cluster / core L1 agent ports per NoC node
    input  VX_l2_moesi_pkg::l2_coh_req_t [MESH_X*MESH_Y-1:0]          core_req_in,
    output logic [MESH_X*MESH_Y-1:0]                                  core_req_ready,
    output VX_l2_moesi_pkg::l2_coh_snp_t [MESH_X*MESH_Y-1:0]          core_snp_out,
    input  logic [MESH_X*MESH_Y-1:0]                                  core_snp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t [MESH_X*MESH_Y-1:0]          core_snp_rsp_in,
    output logic [MESH_X*MESH_Y-1:0]                                  core_snp_rsp_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t [MESH_X*MESH_Y-1:0]          core_rsp_out,
    input  logic [MESH_X*MESH_Y-1:0]                                  core_rsp_ready,
    // Backing memory (HBM3E) interface per slice
    output VX_p2_coh_bridge_pkg::p2_backing_mem_req_t [NUM_SLICES-1:0] mem_req_out,
    input  logic [NUM_SLICES-1:0]                                      mem_req_ready,
    input  VX_p2_coh_bridge_pkg::p2_backing_mem_rsp_t [NUM_SLICES-1:0] mem_rsp_in,
    output logic [NUM_SLICES-1:0]                                      mem_rsp_ready,
    // External UCIe 2.0 RDI & sideband ports (for dual-die cross-connect)
    output VX_ucie_pkg::ucie_rdi_flit_t                               ucie_rdi_tx_out,
    input  logic                                                      ucie_rdi_tx_ready,
    input  VX_ucie_pkg::ucie_rdi_flit_t                               ucie_rdi_rx_in,
    output logic                                                      ucie_rdi_rx_ready,
    output VX_ucie_pkg::ucie_sb_pkt_t                                 ucie_sb_tx_out,
    input  VX_ucie_pkg::ucie_sb_pkt_t                                 ucie_sb_rx_in,
    // Fault injection & unified system status/telemetry
    input  logic                                                      noc_ecc_inj_en,
    input  logic [7:0]                                                noc_ecc_inj_mask,
    input  logic                                                      l2_ecc_inj_en,
    input  logic [71:0]                                               l2_ecc_inj_mask,
    input  logic                                                      ucie_crc_inj_en,
    output logic                                                      noc_deadlock_alert,
    output logic                                                      noc_ecc_ue_alert,
    output VX_l2_moesi_pkg::l2_ecc_status_t                           l2_ecc_status_out,
    output VX_ucie_pkg::ucie_link_status_t                            ucie_status_out,
    output VX_p2_coh_bridge_pkg::p2_system_telemetry_t                telemetry_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
    import VX_ucie_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int NUM_NODES = MESH_X * MESH_Y;

    // NoC NIU wires
    l2_coh_req_t [NUM_NODES-1:0] niu_req_in_w;
    logic [NUM_NODES-1:0]        niu_req_ready_w;
    l2_coh_req_t [NUM_NODES-1:0] niu_req_out_w;
    logic [NUM_NODES-1:0]        niu_req_out_ready_w;

    l2_coh_snp_t [NUM_NODES-1:0] niu_snp_in_w;
    logic [NUM_NODES-1:0]        niu_snp_ready_w;
    l2_coh_snp_t [NUM_NODES-1:0] niu_snp_out_w;
    logic [NUM_NODES-1:0]        niu_snp_out_ready_w;

    l2_coh_rsp_t [NUM_NODES-1:0] niu_rsp_in_w;
    logic [NUM_NODES-1:0]        niu_rsp_ready_w;
    l2_coh_rsp_t [NUM_NODES-1:0] niu_rsp_out_w;
    logic [NUM_NODES-1:0]        niu_rsp_out_ready_w;

    // L2 cluster slice wires
    l2_coh_req_t [NUM_SLICES-1:0] l2_req_in_w;
    logic [NUM_SLICES-1:0]        l2_req_ready_w;
    l2_coh_rsp_t [NUM_SLICES-1:0] l2_snp_rsp_in_w;
    logic [NUM_SLICES-1:0]        l2_snp_rsp_ready_w;
    l2_coh_snp_t [NUM_SLICES-1:0] l2_snp_out_w;
    logic [NUM_SLICES-1:0]        l2_snp_out_ready_w;
    l2_coh_rsp_t [NUM_SLICES-1:0] l2_rsp_out_w;
    logic [NUM_SLICES-1:0]        l2_rsp_out_ready_w;

    // Home proxy <-> Adapter coherence wires
    l2_coh_req_t                  proxy_tx_req_w;
    logic                         proxy_tx_req_ready_w;
    l2_coh_snp_t                  proxy_tx_snp_w;
    logic                         proxy_tx_snp_ready_w;
    l2_coh_rsp_t                  proxy_tx_rsp_w;
    logic                         proxy_tx_rsp_ready_w;

    l2_coh_req_t                  proxy_rx_req_w;
    logic                         proxy_rx_req_ready_w;
    l2_coh_snp_t                  proxy_rx_snp_w;
    logic                         proxy_rx_snp_ready_w;
    l2_coh_rsp_t                  proxy_rx_rsp_w;
    logic                         proxy_rx_rsp_ready_w;

    // Home proxy <-> UCIe D2D FDI wires
    ucie_fdi_flit_t               fdi_tx_w;
    logic                         fdi_tx_ready_w;
    ucie_fdi_flit_t               fdi_rx_w;
    logic                         fdi_rx_ready_w;

    // Subsystem telemetry
    noc_perf_cnt_t                noc_perf_w;
    l2_perf_cnt_t                 l2_perf_w;
    ucie_perf_cnt_t               ucie_perf_w;
    ucie_link_status_t            ucie_status_w;

    logic [31:0]                  d2d_coh_hops_w;
    logic [31:0]                  local_slice_hits_w;
    logic [31:0]                  remote_die_fwds_w;
    logic [31:0]                  nc_proxy_fwd_w;

    // 1. Coherent 2D Mesh NoC Fabric
    VX_noc_mesh_top #(
        .MESH_X   (MESH_X),
        .MESH_Y   (MESH_Y),
        .NUM_VCS  (NOC_NUM_VCS),
        .VC_DEPTH (8)
    ) u_noc_mesh (
        .clk               (clk),
        .reset             (reset),
        .die_id            (die_id),
        .dual_die_en       (dual_die_en),
        .qos_cfg           (qos_cfg),
        .niu_req_in        (niu_req_in_w),
        .niu_req_ready     (niu_req_ready_w),
        .niu_req_out       (niu_req_out_w),
        .niu_req_out_ready (niu_req_out_ready_w),
        .niu_snp_in        (niu_snp_in_w),
        .niu_snp_ready     (niu_snp_ready_w),
        .niu_snp_out       (niu_snp_out_w),
        .niu_snp_out_ready (niu_snp_out_ready_w),
        .niu_rsp_in        (niu_rsp_in_w),
        .niu_rsp_ready     (niu_rsp_ready_w),
        .niu_rsp_out       (niu_rsp_out_w),
        .niu_rsp_out_ready (niu_rsp_out_ready_w),
        .ecc_inj_en        (noc_ecc_inj_en),
        .ecc_inj_mask      (noc_ecc_inj_mask),
        .deadlock_alert    (noc_deadlock_alert),
        .ecc_ue_alert      (noc_ecc_ue_alert),
        .perf_cnt_out      (noc_perf_w)
    );

    // 2. Distributed L2/SLC MOESI Coherence Cluster
    VX_l2_moesi_cluster_top #(
        .NUM_SLICES (NUM_SLICES),
        .NUM_SETS   (NUM_SETS),
        .NUM_WAYS   (NUM_WAYS),
        .NUM_BANKS  (NUM_BANKS),
        .MSHR_DEPTH (MSHR_DEPTH),
        .WB_DEPTH   (WB_DEPTH),
        .SF_SETS    (SF_SETS),
        .SF_WAYS    (SF_WAYS)
    ) u_l2_cluster (
        .clk            (clk),
        .reset          (reset),
        .dual_die_en    (dual_die_en),
        .local_die_id   (die_id),
        .repl_policy    (repl_policy),
        .scrub_en       (scrub_en),
        .req_in         (l2_req_in_w),
        .req_ready      (l2_req_ready_w),
        .snp_rsp_in     (l2_snp_rsp_in_w),
        .snp_rsp_ready  (l2_snp_rsp_ready_w),
        .snp_out        (l2_snp_out_w),
        .snp_out_ready  (l2_snp_out_ready_w),
        .rsp_out        (l2_rsp_out_w),
        .rsp_out_ready  (l2_rsp_out_ready_w),
        .mem_req_out    (mem_req_out),
        .mem_req_ready  (mem_req_ready),
        .mem_rsp_in     (mem_rsp_in),
        .mem_rsp_ready  (mem_rsp_ready),
        .ecc_inj_en     (l2_ecc_inj_en),
        .ecc_inj_mask   (l2_ecc_inj_mask),
        .ecc_status_out (l2_ecc_status_out),
        .perf_cnt_out   (l2_perf_w)
    );

    // 3. Pillar 2 NoC <-> L2 <-> UCIe Adapter
    VX_p2_noc_l2_ucie_adapter #(
        .MESH_X     (MESH_X),
        .MESH_Y     (MESH_Y),
        .NUM_SLICES (NUM_SLICES)
    ) u_p2_adapter (
        .clk                  (clk),
        .reset                (reset),
        .dual_die_en          (dual_die_en),
        .local_die_id         (die_id),
        .core_req_in          (core_req_in),
        .core_req_ready       (core_req_ready),
        .core_snp_out         (core_snp_out),
        .core_snp_ready       (core_snp_ready),
        .core_snp_rsp_in      (core_snp_rsp_in),
        .core_snp_rsp_ready   (core_snp_rsp_ready),
        .core_rsp_out         (core_rsp_out),
        .core_rsp_ready       (core_rsp_ready),
        .niu_req_in           (niu_req_in_w),
        .niu_req_ready        (niu_req_ready_w),
        .niu_req_out          (niu_req_out_w),
        .niu_req_out_ready    (niu_req_out_ready_w),
        .niu_snp_in           (niu_snp_in_w),
        .niu_snp_ready        (niu_snp_ready_w),
        .niu_snp_out          (niu_snp_out_w),
        .niu_snp_out_ready    (niu_snp_out_ready_w),
        .niu_rsp_in           (niu_rsp_in_w),
        .niu_rsp_ready        (niu_rsp_ready_w),
        .niu_rsp_out          (niu_rsp_out_w),
        .niu_rsp_out_ready    (niu_rsp_out_ready_w),
        .l2_req_in            (l2_req_in_w),
        .l2_req_ready         (l2_req_ready_w),
        .l2_snp_rsp_in        (l2_snp_rsp_in_w),
        .l2_snp_rsp_ready     (l2_snp_rsp_ready_w),
        .l2_snp_out           (l2_snp_out_w),
        .l2_snp_out_ready     (l2_snp_out_ready_w),
        .l2_rsp_out           (l2_rsp_out_w),
        .l2_rsp_out_ready     (l2_rsp_out_ready_w),
        .ucie_tx_req_out      (proxy_tx_req_w),
        .ucie_tx_req_ready    (proxy_tx_req_ready_w),
        .ucie_tx_snp_out      (proxy_tx_snp_w),
        .ucie_tx_snp_ready    (proxy_tx_snp_ready_w),
        .ucie_tx_rsp_out      (proxy_tx_rsp_w),
        .ucie_tx_rsp_ready    (proxy_tx_rsp_ready_w),
        .ucie_rx_req_in       (proxy_rx_req_w),
        .ucie_rx_req_ready    (proxy_rx_req_ready_w),
        .ucie_rx_snp_in       (proxy_rx_snp_w),
        .ucie_rx_snp_ready    (proxy_rx_snp_ready_w),
        .ucie_rx_rsp_in       (proxy_rx_rsp_w),
        .ucie_rx_rsp_ready    (proxy_rx_rsp_ready_w),
        .local_slice_hits_out (local_slice_hits_w),
        .remote_die_fwds_out  (remote_die_fwds_w)
    );

    // 4. Cross-Die Home-Node Proxy
    VX_ucie_home_proxy #(
        .MESH_X     (MESH_X),
        .MESH_Y     (MESH_Y),
        .NUM_SLICES (NUM_SLICES)
    ) u_home_proxy (
        .clk                 (clk),
        .reset               (reset),
        .dual_die_en         (dual_die_en),
        .local_die_id        (die_id),
        .ucie_link_up        (ucie_status_w.link_up),
        .tx_req_in           (proxy_tx_req_w),
        .tx_req_ready        (proxy_tx_req_ready_w),
        .tx_snp_in           (proxy_tx_snp_w),
        .tx_snp_ready        (proxy_tx_snp_ready_w),
        .tx_rsp_in           (proxy_tx_rsp_w),
        .tx_rsp_ready        (proxy_tx_rsp_ready_w),
        .rx_req_out          (proxy_rx_req_w),
        .rx_req_ready        (proxy_rx_req_ready_w),
        .rx_snp_out          (proxy_rx_snp_w),
        .rx_snp_ready        (proxy_rx_snp_ready_w),
        .rx_rsp_out          (proxy_rx_rsp_w),
        .rx_rsp_ready        (proxy_rx_rsp_ready_w),
        .fdi_tx_out          (fdi_tx_w),
        .fdi_tx_ready        (fdi_tx_ready_w),
        .fdi_rx_in           (fdi_rx_w),
        .fdi_rx_ready        (fdi_rx_ready_w),
        .remote_fwd_reqs_out (nc_proxy_fwd_w),
        .d2d_coh_hops_out    (d2d_coh_hops_w)
    );
    `UNUSED_VAR (nc_proxy_fwd_w)

    // 5. UCIe 2.0 D2D Coherent Link
    VX_ucie_d2d_top #(
        .RETRY_ENTRIES (RETRY_ENTRIES),
        .CREDIT_INIT   (UCIE_CREDIT_INIT)
    ) u_ucie_d2d (
        .clk             (clk),
        .reset           (reset),
        .die_id          (die_id),
        .link_enable     (ucie_enable),
        .retrain_req     (ucie_retrain_req),
        .pm_l1_req       (1'b0),
        .pm_l2_req       (1'b0),
        .fec_mode        (UCIE_FEC_LITE),
        .fdi_tx_in       (fdi_tx_w),
        .fdi_tx_ready    (fdi_tx_ready_w),
        .fdi_rx_out      (fdi_rx_w),
        .fdi_rx_ready    (fdi_rx_ready_w),
        .rdi_tx_out      (ucie_rdi_tx_out),
        .rdi_tx_ready    (ucie_rdi_tx_ready),
        .rdi_rx_in       (ucie_rdi_rx_in),
        .rdi_rx_ready    (ucie_rdi_rx_ready),
        .sb_tx_out       (ucie_sb_tx_out),
        .sb_rx_in        (ucie_sb_rx_in),
        .crc_err_inj_en  (ucie_crc_inj_en),
        .link_status_out (ucie_status_w),
        .perf_cnt_out    (ucie_perf_w)
    );

    assign ucie_status_out = ucie_status_w;

    `STATIC_ASSERT((MESH_X >= 1) && (MESH_Y >= 1), ("MESH dimensions must be >= 1"))
    `STATIC_ASSERT(NUM_SLICES == (MESH_X * MESH_Y), ("NUM_SLICES must match mesh node count"))
    `STATIC_ASSERT(`IS_POW2(RETRY_ENTRIES), ("RETRY_ENTRIES must be power of 2"))

    always_comb begin
        telemetry_out.noc               = noc_perf_w;
        telemetry_out.l2                = l2_perf_w;
        telemetry_out.ucie              = ucie_perf_w;
        telemetry_out.d2d_coherent_hops = d2d_coh_hops_w;
        telemetry_out.local_slice_hits  = local_slice_hits_w;
        telemetry_out.remote_die_fwds   = remote_die_fwds_w;
    end

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            assert (!noc_deadlock_alert)
                else $error("VX_p2_coherent_soc_top: NoC deadlock alert asserted");
        end
    end
`endif

endmodule
