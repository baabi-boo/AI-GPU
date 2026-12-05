// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"
module VX_p2_coh_sva_wrap
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
    import VX_ucie_pkg::*;
    import VX_p2_coh_bridge_pkg::*;
#(
    parameter int MESH_X        = P2_DEFAULT_MESH_X,
    parameter int MESH_Y        = P2_DEFAULT_MESH_Y,
    parameter int NUM_SLICES    = P2_DEFAULT_SLICES,
    parameter int NUM_SETS      = L2_SIM_SETS,
    parameter int NUM_WAYS      = L2_SIM_WAYS,
    parameter int NUM_BANKS     = L2_SIM_BANKS,
    parameter int MSHR_DEPTH    = L2_SIM_MSHR_DEPTH,
    parameter int WB_DEPTH      = L2_SIM_WB_DEPTH,
    parameter int SF_SETS       = L2_SIM_SF_SETS,
    parameter int SF_WAYS       = L2_SIM_SF_WAYS,
    parameter int RETRY_ENTRIES = UCIE_SIM_RETRY_ENTRIES,
    parameter int MAX_STALL_CYC = 2048
) (
    input  logic                                                      clk,
    input  logic                                                      reset,
    input  logic                                                      die_id,
    input  logic                                                      dual_die_en,
    input  logic                                                      ucie_enable,
    input  logic                                                      ucie_retrain_req,
    input  noc_qos_cfg_t                                              qos_cfg,
    input  l2_repl_policy_e                                           repl_policy,
    input  logic                                                      scrub_en,
    // Compute-cluster / core L1 agent ports per NoC node
    input  l2_coh_req_t        [MESH_X*MESH_Y-1:0]                    core_req_in,
    output logic               [MESH_X*MESH_Y-1:0]                    core_req_ready,
    output l2_coh_snp_t        [MESH_X*MESH_Y-1:0]                    core_snp_out,
    input  logic               [MESH_X*MESH_Y-1:0]                    core_snp_ready,
    input  l2_coh_rsp_t        [MESH_X*MESH_Y-1:0]                    core_snp_rsp_in,
    output logic               [MESH_X*MESH_Y-1:0]                    core_snp_rsp_ready,
    output l2_coh_rsp_t        [MESH_X*MESH_Y-1:0]                    core_rsp_out,
    input  logic               [MESH_X*MESH_Y-1:0]                    core_rsp_ready,
    // Backing memory (HBM3E) interface per slice
    output p2_backing_mem_req_t [NUM_SLICES-1:0]                      mem_req_out,
    input  logic                [NUM_SLICES-1:0]                      mem_req_ready,
    input  p2_backing_mem_rsp_t [NUM_SLICES-1:0]                      mem_rsp_in,
    output logic                [NUM_SLICES-1:0]                      mem_rsp_ready,
    // External UCIe 2.0 RDI & sideband ports
    output ucie_rdi_flit_t                                            ucie_rdi_tx_out,
    input  logic                                                      ucie_rdi_tx_ready,
    input  ucie_rdi_flit_t                                            ucie_rdi_rx_in,
    output logic                                                      ucie_rdi_rx_ready,
    output ucie_sb_pkt_t                                              ucie_sb_tx_out,
    input  ucie_sb_pkt_t                                              ucie_sb_rx_in,
    // Fault injection & unified system status/telemetry
    input  logic                                                      noc_ecc_inj_en,
    input  logic [7:0]                                                noc_ecc_inj_mask,
    input  logic                                                      l2_ecc_inj_en,
    input  logic [71:0]                                               l2_ecc_inj_mask,
    input  logic                                                      ucie_crc_inj_en,
    output logic                                                      noc_deadlock_alert,
    output logic                                                      noc_ecc_ue_alert,
    output l2_ecc_status_t                                            l2_ecc_status_out,
    output ucie_link_status_t                                         ucie_status_out,
    output p2_system_telemetry_t                                      telemetry_out
);
    // -------------------------------------------------------------------------
    // Unified Pillar 2 SoC DUT
    // -------------------------------------------------------------------------
    VX_p2_coherent_soc_top #(
        .MESH_X        (MESH_X),
        .MESH_Y        (MESH_Y),
        .NUM_SLICES    (NUM_SLICES),
        .NUM_SETS      (NUM_SETS),
        .NUM_WAYS      (NUM_WAYS),
        .NUM_BANKS     (NUM_BANKS),
        .MSHR_DEPTH    (MSHR_DEPTH),
        .WB_DEPTH      (WB_DEPTH),
        .SF_SETS       (SF_SETS),
        .SF_WAYS       (SF_WAYS),
        .RETRY_ENTRIES (RETRY_ENTRIES)
    ) u_dut (
        .clk                (clk),
        .reset              (reset),
        .die_id             (die_id),
        .dual_die_en        (dual_die_en),
        .ucie_enable        (ucie_enable),
        .ucie_retrain_req   (ucie_retrain_req),
        .qos_cfg            (qos_cfg),
        .repl_policy        (repl_policy),
        .scrub_en           (scrub_en),
        .core_req_in        (core_req_in),
        .core_req_ready     (core_req_ready),
        .core_snp_out       (core_snp_out),
        .core_snp_ready     (core_snp_ready),
        .core_snp_rsp_in    (core_snp_rsp_in),
        .core_snp_rsp_ready (core_snp_rsp_ready),
        .core_rsp_out       (core_rsp_out),
        .core_rsp_ready     (core_rsp_ready),
        .mem_req_out        (mem_req_out),
        .mem_req_ready      (mem_req_ready),
        .mem_rsp_in         (mem_rsp_in),
        .mem_rsp_ready      (mem_rsp_ready),
        .ucie_rdi_tx_out    (ucie_rdi_tx_out),
        .ucie_rdi_tx_ready  (ucie_rdi_tx_ready),
        .ucie_rdi_rx_in     (ucie_rdi_rx_in),
        .ucie_rdi_rx_ready  (ucie_rdi_rx_ready),
        .ucie_sb_tx_out     (ucie_sb_tx_out),
        .ucie_sb_rx_in      (ucie_sb_rx_in),
        .noc_ecc_inj_en     (noc_ecc_inj_en),
        .noc_ecc_inj_mask   (noc_ecc_inj_mask),
        .l2_ecc_inj_en      (l2_ecc_inj_en),
        .l2_ecc_inj_mask    (l2_ecc_inj_mask),
        .ucie_crc_inj_en    (ucie_crc_inj_en),
        .noc_deadlock_alert (noc_deadlock_alert),
        .noc_ecc_ue_alert   (noc_ecc_ue_alert),
        .l2_ecc_status_out  (l2_ecc_status_out),
        .ucie_status_out    (ucie_status_out),
        .telemetry_out      (telemetry_out)
    );

    // -------------------------------------------------------------------------
    // Hierarchical Read-Only Observation Wires for NoC, MOESI & UCIe Monitors
    // -------------------------------------------------------------------------
    logic         [NUM_SLICES-1:0]  mon_dir_commit_valid;
    l2_dir_entry_t [NUM_SLICES-1:0] mon_dir_commit_entry;
    logic         [NUM_SLICES-1:0]  mon_sharer_inv_ok;

    for (genvar gs = 0; gs < NUM_SLICES; ++gs) begin : g_moesi_obs
        assign mon_dir_commit_valid[gs] = u_dut.u_l2_cluster.g_coh_slices[gs].u_coh_slice.dir_commit_valid;
        assign mon_dir_commit_entry[gs] = u_dut.u_l2_cluster.g_coh_slices[gs].u_coh_slice.dir_commit_entry;
        assign mon_sharer_inv_ok[gs]    = u_dut.u_l2_cluster.g_coh_slices[gs].u_coh_slice.trk_invariant_ok;
    end

    VX_noc_sva_monitors #(
        .MESH_X        (MESH_X),
        .MESH_Y        (MESH_Y),
        .NUM_VCS       (NOC_NUM_VCS),
        .VC_DEPTH      (8),
        .MAX_STALL_CYC (MAX_STALL_CYC)
    ) u_noc_sva (
        .clk               (clk),
        .reset             (reset),
        .niu_req_in        (u_dut.niu_req_in_w),
        .niu_req_ready     (u_dut.niu_req_ready_w),
        .niu_req_out       (u_dut.niu_req_out_w),
        .niu_req_out_ready (u_dut.niu_req_out_ready_w),
        .niu_snp_in        (u_dut.niu_snp_in_w),
        .niu_snp_ready     (u_dut.niu_snp_ready_w),
        .niu_snp_out       (u_dut.niu_snp_out_w),
        .niu_snp_out_ready (u_dut.niu_snp_out_ready_w),
        .niu_rsp_in        (u_dut.niu_rsp_in_w),
        .niu_rsp_ready     (u_dut.niu_rsp_ready_w),
        .niu_rsp_out       (u_dut.niu_rsp_out_w),
        .niu_rsp_out_ready (u_dut.niu_rsp_out_ready_w),
        .rtr_in_flit       (u_dut.u_noc_mesh.rtr_in_flit),
        .rtr_in_credit_ret (u_dut.u_noc_mesh.rtr_in_credit_ret),
        .rtr_out_flit      (u_dut.u_noc_mesh.rtr_out_flit),
        .rtr_out_credit_ret(u_dut.u_noc_mesh.rtr_out_credit_ret),
        .rtr_vc_busy       (u_dut.u_noc_mesh.rtr_vc_busy),
        .deadlock_alert    (noc_deadlock_alert),
        .ecc_ue_alert      (noc_ecc_ue_alert),
        .perf_cnt_out      (telemetry_out.noc)
    );

    VX_moesi_sva_monitors #(
        .NUM_SLICES    (NUM_SLICES),
        .MAX_STALL_CYC (MAX_STALL_CYC)
    ) u_moesi_sva (
        .clk              (clk),
        .reset            (reset),
        .req_in           (u_dut.l2_req_in_w),
        .req_ready        (u_dut.l2_req_ready_w),
        .snp_rsp_in       (u_dut.l2_snp_rsp_in_w),
        .snp_rsp_ready    (u_dut.l2_snp_rsp_ready_w),
        .snp_out          (u_dut.l2_snp_out_w),
        .snp_out_ready    (u_dut.l2_snp_out_ready_w),
        .rsp_out          (u_dut.l2_rsp_out_w),
        .rsp_out_ready    (u_dut.l2_rsp_out_ready_w),
        .mem_req_out      (mem_req_out),
        .mem_req_ready    (mem_req_ready),
        .mem_rsp_in       (mem_rsp_in),
        .mem_rsp_ready    (mem_rsp_ready),
        .dir_commit_valid (mon_dir_commit_valid),
        .dir_commit_entry (mon_dir_commit_entry),
        .sharer_inv_ok    (mon_sharer_inv_ok),
        .ecc_status_out   (l2_ecc_status_out),
        .perf_cnt_out     (telemetry_out.l2)
    );

    VX_ucie_sva_monitors #(
        .RETRY_ENTRIES (RETRY_ENTRIES),
        .MAX_STALL_CYC (MAX_STALL_CYC)
    ) u_ucie_sva (
        .clk             (clk),
        .reset           (reset),
        .link_enable     (ucie_enable),
        .fdi_tx_in       (u_dut.fdi_tx_w),
        .fdi_tx_ready    (u_dut.fdi_tx_ready_w),
        .fdi_rx_out      (u_dut.fdi_rx_w),
        .fdi_rx_ready    (u_dut.fdi_rx_ready_w),
        .rdi_tx_out      (ucie_rdi_tx_out),
        .rdi_tx_ready    (ucie_rdi_tx_ready),
        .rdi_rx_in       (ucie_rdi_rx_in),
        .rdi_rx_ready    (ucie_rdi_rx_ready),
        .sb_tx_out       (ucie_sb_tx_out),
        .sb_rx_in        (ucie_sb_rx_in),
        .link_status_out (ucie_status_out),
        .perf_cnt_out    (telemetry_out.ucie)
    );

    // -------------------------------------------------------------------------
    // SoC-Level Cross-Subsystem Telemetry & Alert Consistency Assertions
    // -------------------------------------------------------------------------
    logic                 soc_prev_valid_q;
    p2_system_telemetry_t soc_prev_telem_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            soc_prev_valid_q <= 1'b0;
            soc_prev_telem_q <= '0;
        end else begin
            soc_prev_valid_q <= 1'b1;
            soc_prev_telem_q <= telemetry_out;
        end
    end

    always_ff @(posedge clk) begin
        if (!reset && soc_prev_valid_q) begin
            assert (!$isunknown(telemetry_out))
                else $error("VX_p2_coh_sva_wrap: X/Z on telemetry_out");
            assert (telemetry_out.d2d_coherent_hops >= soc_prev_telem_q.d2d_coherent_hops)
                else $error("VX_p2_coh_sva_wrap: d2d_coherent_hops decreased");
            assert (telemetry_out.local_slice_hits >= soc_prev_telem_q.local_slice_hits)
                else $error("VX_p2_coh_sva_wrap: local_slice_hits decreased");
            assert (telemetry_out.remote_die_fwds >= soc_prev_telem_q.remote_die_fwds)
                else $error("VX_p2_coh_sva_wrap: remote_die_fwds decreased");
            if (!dual_die_en) begin
                assert (telemetry_out.remote_die_fwds == soc_prev_telem_q.remote_die_fwds)
                    else $error("VX_p2_coh_sva_wrap: remote_die_fwds incremented with dual_die_en=0");
            end
        end
    end

    `UNUSED_VAR (soc_prev_telem_q.noc)
    `UNUSED_VAR (soc_prev_telem_q.l2)
    `UNUSED_VAR (soc_prev_telem_q.ucie)

`ifdef ASSERTIONS
    property p_soc_no_deadlock;
        @(posedge clk) disable iff (reset)
        !noc_deadlock_alert;
    endproperty
    a_soc_no_deadlock: assert property (p_soc_no_deadlock)
        else $error("VX_p2_coh_sva_wrap: SVA noc_deadlock_alert asserted");
`endif

endmodule
