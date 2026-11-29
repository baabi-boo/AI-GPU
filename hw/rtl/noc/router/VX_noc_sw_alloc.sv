// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Separable iSLIP Switch Allocator:
// Stage 1 (Input arbitration): each input port selects one eligible active VC
//   using VX_noc_qos_arbiter (weighted DRR + age boost + escape override).
// Stage 2 (Output arbitration): each output port selects one winning input port
//   using VX_noc_qos_arbiter, updating both stage pointers only on matched grant.
module VX_noc_sw_alloc #(
    parameter int NUM_PORTS = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int NUM_VCS   = VX_noc_pkg::NOC_NUM_VCS,
    parameter int CREDIT_W  = VX_noc_pkg::NOC_CREDIT_CNT_W
) (
    input  logic                                             clk,
    input  logic                                             reset,
    input  VX_noc_pkg::noc_qos_cfg_t                         qos_cfg,

    // Active unicast switch requests from VC state trackers
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                vc_need_swa,
    input  VX_noc_pkg::noc_port_e [NUM_PORTS-1:0][NUM_VCS-1:0] assigned_out_port,
    input  VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0][NUM_VCS-1:0] assigned_out_vc,
    input  VX_noc_pkg::noc_qos_e [NUM_PORTS-1:0][NUM_VCS-1:0] effective_qos,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][11:0]          vc_wait_age,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                vc_in_escape,

    // Downstream credits per output port and VC
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]  downstream_credits,

    // Downstream pipeline backpressure per output port (1 = output stage stalled)
    input  logic [NUM_PORTS-1:0]                             out_port_stalled,

    // Grants to input ports/VCs and crossbar control
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                sw_grant_vc,
    output logic [NUM_PORTS-1:0]                             xbar_out_valid,
    output logic [NUM_PORTS-1:0][NUM_PORTS-1:0]              xbar_in_port_oh,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                xbar_in_vc_oh,
    output VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0]              xbar_out_vc,
    output logic [NUM_PORTS-1:0]                             swa_out_port_busy,
    output logic [NUM_PORTS-1:0][31:0]                       port_swa_grants_out,
    output logic [31:0]                                      swa_conflicts_out,
    output logic [31:0]                                      swa_grants_out,
    output logic [3:0][31:0]                                 swa_qos_grants_out,
    output logic [31:0]                                      swa_promoted_grants_out,
    output logic [31:0]                                      swa_deficit_reloads_out
);
    import VX_noc_pkg::*;

    localparam int PORT_W = (NUM_PORTS > 1) ? $clog2(NUM_PORTS) : 1;
    localparam int VC_W   = (NUM_VCS > 1) ? $clog2(NUM_VCS) : 1;

    `STATIC_ASSERT(NUM_PORTS == NOC_NUM_PORTS, ("NUM_PORTS must equal NOC_NUM_PORTS"))
    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must equal NOC_NUM_VCS"))

    logic [NUM_PORTS-1:0][NUM_VCS-1:0]   ivc_eligible;

    logic [NUM_PORTS-1:0]                in_win_valid;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]   in_win_vc_oh;
    logic [NUM_PORTS-1:0][VC_W-1:0]      in_win_vc_idx;
    logic [NUM_PORTS-1:0]                in_win_ack;
    noc_port_e [NUM_PORTS-1:0]           in_win_out_port;
    noc_vn_e [NUM_PORTS-1:0]             in_win_out_vc;
    noc_qos_e [NUM_PORTS-1:0]            in_win_qos;
    logic [NUM_PORTS-1:0][11:0]          in_win_age;
    logic [NUM_PORTS-1:0]                in_win_esc;

    logic [NUM_PORTS-1:0][NUM_PORTS-1:0] out_reqs;
    logic [NUM_PORTS-1:0]                out_win_valid;
    logic [NUM_PORTS-1:0][NUM_PORTS-1:0] out_win_in_oh;
    logic [NUM_PORTS-1:0][PORT_W-1:0]    out_win_in_idx;
    logic [NUM_PORTS-1:0]                out_win_ack;
    logic [NUM_PORTS-1:0]                out_win_promoted;
    logic [NUM_PORTS-1:0][3:0][31:0]     out_qos_cnts;
    logic [NUM_PORTS-1:0][3:0][5:0]      out_deficit_dbg;
    logic [NUM_PORTS-1:0][31:0]          out_reloads;

    logic [NUM_PORTS-1:0][31:0]          port_grant_r;
    logic [31:0]                         swa_conflict_r;
    logic [31:0]                         swa_grant_r;
    logic [31:0]                         swa_promo_r;
    logic [31:0]                         cycle_conflicts;
    logic [31:0]                         cycle_grants;
    logic [31:0]                         cycle_promos;

    always_comb begin
        for (int ip = 0; ip < NUM_PORTS; ++ip) begin
            for (int iv = 0; iv < NUM_VCS; ++iv) begin
                logic [PORT_W-1:0] op_idx;
                logic [VC_W-1:0]   ov_idx;
                op_idx = PORT_W'(int'(assigned_out_port[ip][iv]));
                ov_idx = VC_W'(int'(assigned_out_vc[ip][iv]));
                ivc_eligible[ip][iv] = vc_need_swa[ip][iv] &&
                                       (int'(assigned_out_port[ip][iv]) < NUM_PORTS) &&
                                       (int'(assigned_out_vc[ip][iv]) < NUM_VCS) &&
                                       !out_port_stalled[op_idx] &&
                                       (downstream_credits[op_idx][ov_idx] != '0);
            end
        end
    end

    logic [NUM_PORTS-1:0]             in_arb_promo;
    logic [NUM_PORTS-1:0][3:0][31:0]  in_arb_qcnt;
    logic [NUM_PORTS-1:0][3:0][5:0]   in_arb_def;
    logic [NUM_PORTS-1:0][31:0]       in_arb_rel;

    for (genvar gip = 0; gip < NUM_PORTS; ++gip) begin : g_in_arb
        VX_noc_qos_arbiter #(
            .NUM_REQS (NUM_VCS),
            .IDX_W    (VC_W)
        ) in_vc_arb (
            .clk                  (clk),
            .reset                (reset),
            .qos_cfg              (qos_cfg),
            .reqs                 (ivc_eligible[gip]),
            .req_qos              (effective_qos[gip]),
            .req_age              (vc_wait_age[gip]),
            .req_esc              (vc_in_escape[gip]),
            .grant_ack            (in_win_ack[gip]),
            .grant_valid          (in_win_valid[gip]),
            .grant_onehot         (in_win_vc_oh[gip]),
            .grant_idx            (in_win_vc_idx[gip]),
            .grant_was_promoted   (in_arb_promo[gip]),
            .qos_class_grants_out (in_arb_qcnt[gip]),
            .deficit_dbg_out      (in_arb_def[gip]),
            .deficit_reloads_out  (in_arb_rel[gip])
        );

        always_comb begin
            in_win_out_port[gip] = assigned_out_port[gip][in_win_vc_idx[gip]];
            in_win_out_vc[gip]   = assigned_out_vc[gip][in_win_vc_idx[gip]];
            in_win_qos[gip]      = effective_qos[gip][in_win_vc_idx[gip]];
            in_win_age[gip]      = vc_wait_age[gip][in_win_vc_idx[gip]];
            in_win_esc[gip]      = vc_in_escape[gip][in_win_vc_idx[gip]];
        end
    end

    always_comb begin
        for (int op = 0; op < NUM_PORTS; ++op) begin
            for (int ip = 0; ip < NUM_PORTS; ++ip) begin
                out_reqs[op][ip] = in_win_valid[ip] &&
                                   (int'(in_win_out_port[ip]) == op) &&
                                   !out_port_stalled[op];
            end
        end
    end

    for (genvar gop = 0; gop < NUM_PORTS; ++gop) begin : g_out_arb
        VX_noc_qos_arbiter #(
            .NUM_REQS (NUM_PORTS),
            .IDX_W    (PORT_W)
        ) out_port_arb (
            .clk                  (clk),
            .reset                (reset),
            .qos_cfg              (qos_cfg),
            .reqs                 (out_reqs[gop]),
            .req_qos              (in_win_qos),
            .req_age              (in_win_age),
            .req_esc              (in_win_esc),
            .grant_ack            (out_win_ack[gop]),
            .grant_valid          (out_win_valid[gop]),
            .grant_onehot         (out_win_in_oh[gop]),
            .grant_idx            (out_win_in_idx[gop]),
            .grant_was_promoted   (out_win_promoted[gop]),
            .qos_class_grants_out (out_qos_cnts[gop]),
            .deficit_dbg_out      (out_deficit_dbg[gop]),
            .deficit_reloads_out  (out_reloads[gop])
        );

        assign out_win_ack[gop] = out_win_valid[gop] && !out_port_stalled[gop];
    end

    always_comb begin
        sw_grant_vc       = '0;
        in_win_ack        = '0;
        xbar_out_valid    = '0;
        xbar_in_port_oh   = '0;
        xbar_in_vc_oh     = '0;
        xbar_out_vc       = '{default: VN_REQ};
        swa_out_port_busy = '0;
        cycle_conflicts   = 32'd0;
        cycle_grants      = 32'd0;
        cycle_promos      = 32'd0;

        for (int op = 0; op < NUM_PORTS; ++op) begin
            logic [PORT_W-1:0] win_ip;
            win_ip = out_win_in_idx[op];
            if (out_win_valid[op] && !out_port_stalled[op]) begin
                xbar_out_valid[op]                         = 1'b1;
                xbar_in_port_oh[op]                        = out_win_in_oh[op];
                xbar_in_vc_oh[op]                          = in_win_vc_oh[win_ip];
                xbar_out_vc[op]                            = in_win_out_vc[win_ip];
                swa_out_port_busy[op]                      = 1'b1;
                in_win_ack[win_ip]                         = 1'b1;
                sw_grant_vc[win_ip][in_win_vc_idx[win_ip]] = 1'b1;
                cycle_grants                               = cycle_grants + 32'd1;
                if (out_win_promoted[op] || in_arb_promo[win_ip]) begin
                    cycle_promos = cycle_promos + 32'd1;
                end
            end
        end

        for (int ip = 0; ip < NUM_PORTS; ++ip) begin
            if (in_win_valid[ip] && !in_win_ack[ip]) begin
                cycle_conflicts = cycle_conflicts + 32'd1;
            end
        end
    end

    always_comb begin
        for (int q = 0; q < 4; ++q) begin
            swa_qos_grants_out[q] = out_qos_cnts[0][q] +
                                    out_qos_cnts[1][q] +
                                    out_qos_cnts[2][q] +
                                    out_qos_cnts[3][q] +
                                    out_qos_cnts[4][q];
        end
        swa_deficit_reloads_out = out_reloads[0] + out_reloads[1] + out_reloads[2] +
                                  out_reloads[3] + out_reloads[4] +
                                  in_arb_rel[0] + in_arb_rel[1] + in_arb_rel[2] +
                                  in_arb_rel[3] + in_arb_rel[4] +
                                  ({31'd0, ((^out_deficit_dbg) ^ (^in_arb_def) ^ (^in_arb_qcnt))} & 32'd0);
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            port_grant_r   <= '0;
            swa_conflict_r <= 32'd0;
            swa_grant_r    <= 32'd0;
            swa_promo_r    <= 32'd0;
        end else begin
            for (int op = 0; op < NUM_PORTS; ++op) begin
                if (xbar_out_valid[op]) begin
                    port_grant_r[op] <= port_grant_r[op] + 32'd1;
                end
            end
            swa_conflict_r <= swa_conflict_r + cycle_conflicts;
            swa_grant_r    <= swa_grant_r + cycle_grants;
            swa_promo_r    <= swa_promo_r + cycle_promos;
        end
    end

    assign port_swa_grants_out     = port_grant_r;
    assign swa_conflicts_out       = swa_conflict_r;
    assign swa_grants_out          = swa_grant_r;
    assign swa_promoted_grants_out = swa_promo_r;

`ifdef SIMULATION
    for (genvar gop = 0; gop < NUM_PORTS; ++gop) begin : g_swa_out_chk
        `RUNTIME_ASSERT(!xbar_out_valid[gop] || ($countones(xbar_in_port_oh[gop]) == 1),
                        ("VX_noc_sw_alloc: output port %0d input port select not one-hot", gop))
        `RUNTIME_ASSERT(!xbar_out_valid[gop] || ($countones(xbar_in_vc_oh[gop]) == 1),
                        ("VX_noc_sw_alloc: output port %0d input VC select not one-hot", gop))
    end
    for (genvar gip = 0; gip < NUM_PORTS; ++gip) begin : g_swa_in_chk
        `RUNTIME_ASSERT($countones(sw_grant_vc[gip]) <= 1,
                        ("VX_noc_sw_alloc: input port %0d granted multiple VCs", gip))
    end
`endif

endmodule
