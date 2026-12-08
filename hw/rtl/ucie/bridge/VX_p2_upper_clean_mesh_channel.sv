// SPDX-License-Identifier: Apache-2.0
`include "VX_define.vh"
//
// Two real P2 NIU/router endpoints and the existing post-hash adapter.
// The optional host side permits only clean upper GETS in a mounted
// single-die cache. No alternate transport, snoop servant or proxy is made.
module VX_p2_upper_clean_mesh_channel import VX_l2_moesi_pkg::*, VX_noc_pkg::*; (
    input  wire clk,
    input  wire reset,
    input  wire media_open,
    input  wire [1:0] slice_parked,
    input  wire noc_qos_cfg_t qos_cfg,
    input  wire l2_coh_req_t [1:0] core_req,
    output wire [1:0] core_req_ready,
    output wire l2_coh_rsp_t [1:0] core_rsp,
    input  wire [1:0] core_rsp_ready,

    output wire l2_coh_req_t [1:0] slice_req,
    input  wire [1:0] slice_req_ready,
    input  wire l2_coh_rsp_t [1:0] slice_rsp,
    output wire [1:0] slice_rsp_ready,

    output wire [1:0] core_busy,
    output wire [1:0] core_protocol_fault,
    output wire configuration_ok,
    output wire mesh_deadlock,
    output wire mesh_ecc_ue,
    output wire noc_perf_cnt_t mesh_perf,
    output wire [31:0] accepted_local_hits,
    output wire [31:0] forwarded_remote,
    output logic unsupported_traffic
);
    wire l2_coh_req_t [1:0] guarded_req, tx_req, rx_req;
    wire l2_coh_rsp_t [1:0] guarded_rsp, tx_rsp, rx_rsp;
    wire l2_coh_snp_t [1:0] tx_snp, rx_snp, unexpected_snoop;
    wire l2_coh_rsp_t [1:0] unexpected_snoop_rsp;
    wire [1:0] guarded_req_ready, guarded_rsp_ready;
    wire [1:0] tx_req_ready, rx_req_ready, tx_rsp_ready, rx_rsp_ready, tx_snp_ready, rx_snp_ready;
    wire [1:0] unused_core_snp_rsp_ready, unused_l2_snp_ready;
    wire l2_coh_req_t unexpected_remote_req;
    wire l2_coh_snp_t unexpected_remote_snp;
    wire l2_coh_rsp_t unexpected_remote_rsp;
    wire unused_remote_req_ready, unused_remote_snp_ready, unused_remote_rsp_ready;
    `UNUSED_VAR (unused_core_snp_rsp_ready)
    `UNUSED_VAR (unused_l2_snp_ready)
    `UNUSED_VAR (unused_remote_req_ready)
    `UNUSED_VAR (unused_remote_snp_ready)
    `UNUSED_VAR (unused_remote_rsp_ready)
    // Off-profile payloads are never consumed. Only their real offers
    // contribute to the protocol diagnostic below.
    `UNUSED_VAR (unexpected_remote_req)
    `UNUSED_VAR (unexpected_remote_snp)
    `UNUSED_VAR (unexpected_remote_rsp)

    VX_p2_upper_clean_core_guard u_admission (
        .clk, .reset, .media_open, .slice_parked, .configuration_ok,
        .core_req_in(core_req), .core_req_ready,
        .soc_req_out(guarded_req), .soc_req_ready(guarded_req_ready),
        .soc_rsp_in(guarded_rsp), .soc_rsp_ready(guarded_rsp_ready),
        .core_rsp_out(core_rsp), .core_rsp_ready, .core_busy, .core_protocol_fault
    );

    VX_noc_mesh_top #(.MESH_X(2), .MESH_Y(1), .NUM_VCS(NOC_NUM_VCS), .VC_DEPTH(8)) u_mesh (
        .clk, .reset, .die_id(1'b0), .dual_die_en(1'b0), .qos_cfg,
        .niu_req_in(tx_req), .niu_req_ready(tx_req_ready),
        .niu_req_out(rx_req), .niu_req_out_ready(rx_req_ready),
        .niu_snp_in(tx_snp), .niu_snp_ready(tx_snp_ready),
        .niu_snp_out(rx_snp), .niu_snp_out_ready(rx_snp_ready),
        .niu_rsp_in(tx_rsp), .niu_rsp_ready(tx_rsp_ready),
        .niu_rsp_out(rx_rsp), .niu_rsp_out_ready(rx_rsp_ready),
        .ecc_inj_en(1'b0), .ecc_inj_mask('0),
        .deadlock_alert(mesh_deadlock), .ecc_ue_alert(mesh_ecc_ue), .perf_cnt_out(mesh_perf)
    );

    VX_p2_noc_l2_ucie_adapter #(.MESH_X(2), .MESH_Y(1), .NUM_SLICES(2)) u_route (
        .clk, .reset, .dual_die_en(1'b0), .local_die_id(1'b0),
        .core_req_in(guarded_req), .core_req_ready(guarded_req_ready),
        .core_snp_out(unexpected_snoop), .core_snp_ready('0),
        .core_snp_rsp_in('0), .core_snp_rsp_ready(unused_core_snp_rsp_ready),
        .core_rsp_out(guarded_rsp), .core_rsp_ready(guarded_rsp_ready),
        .niu_req_in(tx_req), .niu_req_ready(tx_req_ready),
        .niu_req_out(rx_req), .niu_req_out_ready(rx_req_ready),
        .niu_snp_in(tx_snp), .niu_snp_ready(tx_snp_ready),
        .niu_snp_out(rx_snp), .niu_snp_out_ready(rx_snp_ready),
        .niu_rsp_in(tx_rsp), .niu_rsp_ready(tx_rsp_ready),
        .niu_rsp_out(rx_rsp), .niu_rsp_out_ready(rx_rsp_ready),
        .l2_req_in(slice_req), .l2_req_ready(slice_req_ready),
        .l2_snp_rsp_in(unexpected_snoop_rsp), .l2_snp_rsp_ready('0),
        .l2_snp_out('0), .l2_snp_out_ready(unused_l2_snp_ready),
        .l2_rsp_out(slice_rsp), .l2_rsp_out_ready(slice_rsp_ready),
        .ucie_tx_req_out(unexpected_remote_req), .ucie_tx_req_ready(1'b0),
        .ucie_tx_snp_out(unexpected_remote_snp), .ucie_tx_snp_ready(1'b0),
        .ucie_tx_rsp_out(unexpected_remote_rsp), .ucie_tx_rsp_ready(1'b0),
        .ucie_rx_req_in('0), .ucie_rx_req_ready(unused_remote_req_ready),
        .ucie_rx_snp_in('0), .ucie_rx_snp_ready(unused_remote_snp_ready),
        .ucie_rx_rsp_in('0), .ucie_rx_rsp_ready(unused_remote_rsp_ready),
        .local_slice_hits_out(accepted_local_hits), .remote_die_fwds_out(forwarded_remote)
    );

    // A future alternate scope needs a real consumer for these channels.
    // No unsupported offer here is acknowledged or translated to success.
    always_ff @(posedge clk) begin
        if (reset)
            unsupported_traffic <= 1'b0;
        else if (unexpected_snoop[0].valid || unexpected_snoop[1].valid
               || unexpected_snoop_rsp[0].valid || unexpected_snoop_rsp[1].valid
               || unexpected_remote_req.valid || unexpected_remote_snp.valid
               || unexpected_remote_rsp.valid)
            unsupported_traffic <= 1'b1;
    end

`ifdef ASSERTIONS
    for (genvar s = 0; s < 2; s++) begin : g_home
        wire request_paid = slice_req[s].valid && slice_req_ready[s];
        assert property (@(posedge clk) disable iff (reset)
            request_paid |-> slice_req[s].op == COH_REQ_GETS && !slice_req[s].src_die
              && slice_req[s].addr[6:0] == 7'h40 && slice_req[s].sector_mask == 2'b10
              && 1'(l2_hash_slice_id(slice_req[s].addr, 1'b0)) == 1'(s));
        assert property (@(posedge clk) disable iff (reset)
            slice_rsp[s].valid && slice_rsp_ready[s] |-> slice_rsp[s].src_node == L2_NODE_ID_W'(s)
              && slice_rsp[s].addr[6:0] == 7'h40 && slice_rsp[s].sector_mask == 2'b10);
    end
`endif
endmodule
