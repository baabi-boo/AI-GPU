// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Full 5x5 non-blocking wormhole crossbar with unicast + multicast fanout muxing,
// header VC/mcast_mask/ECC recomputation, valid-masked zero-gating, one-hot grant
// verification, and per-port / per-VN throughput counters.
module VX_noc_xbar #(
    parameter int MESH_X    = VX_noc_pkg::NOC_ARCH_MESH_X,
    parameter int NUM_PORTS = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int NUM_VCS   = VX_noc_pkg::NOC_NUM_VCS
) (
    input  logic                                                  clk,
    input  logic                                                  reset,

    // All input buffer head flits
    input  VX_noc_pkg::noc_flit_t [NUM_PORTS-1:0][NUM_VCS-1:0]    in_head_flit,

    // Unicast switch allocator selects per output port
    input  logic [NUM_PORTS-1:0]                                  swa_valid,
    input  logic [NUM_PORTS-1:0][NUM_PORTS-1:0]                   swa_in_port_oh,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                     swa_in_vc_oh,
    input  VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0]                   swa_out_vc,

    // Multicast fork engine selects per output port (mutually exclusive with swa_valid)
    input  logic [NUM_PORTS-1:0]                                  mcast_valid,
    input  logic [NUM_PORTS-1:0][NUM_PORTS-1:0]                   mcast_in_port_oh,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                     mcast_in_vc_oh,
    input  VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0]                   mcast_out_vc,
    input  logic [NUM_PORTS-1:0][VX_noc_pkg::NOC_MAX_NODES-1:0]   mcast_child_mask,

    // Driven crossbar outputs (valid-masked) and diagnostic counters
    output VX_noc_pkg::noc_flit_t [NUM_PORTS-1:0]                 xbar_flit,
    output logic [NUM_PORTS-1:0]                                  xbar_flit_valid,
    output VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0]                   xbar_flit_vc,
    output logic [NUM_PORTS-1:0]                                  xbar_select_err,
    output logic [NUM_PORTS-1:0][31:0]                            xbar_port_flits_out,
    output logic [NUM_VCS-1:0][31:0]                              xbar_vc_flits_out
);
    import VX_noc_pkg::*;

    localparam int VC_W = (NUM_VCS > 1) ? $clog2(NUM_VCS) : 1;

    `STATIC_ASSERT(NUM_PORTS == NOC_NUM_PORTS, ("NUM_PORTS must equal NOC_NUM_PORTS"))
    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must equal NOC_NUM_VCS"))

    logic [NUM_PORTS-1:0][31:0] port_flit_cnt_r;
    logic [NUM_VCS-1:0][31:0]   vc_flit_cnt_r;
    logic [NUM_PORTS-1:0]       sel_err_r;
    logic [NUM_PORTS-1:0]       comb_sel_err;

    always_comb begin
        for (int op = 0; op < NUM_PORTS; ++op) begin
            logic                     eff_valid;
            logic [NUM_PORTS-1:0]     eff_ip_oh;
            logic [NUM_VCS-1:0]       eff_iv_oh;
            noc_vn_e                  eff_ovc;
            logic                     eff_is_mcast;
            logic                     both_active;
            logic                     bad_onehot;
            noc_flit_t                sel_flit;
            noc_flit_t                out_flit;

            both_active = swa_valid[op] && mcast_valid[op];
            if (swa_valid[op]) begin
                eff_valid    = 1'b1;
                eff_ip_oh    = swa_in_port_oh[op];
                eff_iv_oh    = swa_in_vc_oh[op];
                eff_ovc      = swa_out_vc[op];
                eff_is_mcast = 1'b0;
            end else if (mcast_valid[op]) begin
                eff_valid    = 1'b1;
                eff_ip_oh    = mcast_in_port_oh[op];
                eff_iv_oh    = mcast_in_vc_oh[op];
                eff_ovc      = mcast_out_vc[op];
                eff_is_mcast = 1'b1;
            end else begin
                eff_valid    = 1'b0;
                eff_ip_oh    = '0;
                eff_iv_oh    = '0;
                eff_ovc      = VN_REQ;
                eff_is_mcast = 1'b0;
            end

            bad_onehot      = eff_valid && (($countones(eff_ip_oh) != 1) || ($countones(eff_iv_oh) != 1));
            comb_sel_err[op] = both_active || bad_onehot;

            // One-hot AND-OR crossbar mux across all (input_port, input_vc) slots
            sel_flit = '0;
            for (int ip = 0; ip < NUM_PORTS; ++ip) begin
                for (int iv = 0; iv < NUM_VCS; ++iv) begin
                    if (eff_valid && eff_ip_oh[ip] && eff_iv_oh[iv]) begin
                        sel_flit = sel_flit | in_head_flit[ip][iv];
                    end
                end
            end

            // Update outgoing VC, multicast child mask, escape route mode, and header ECC
            if (eff_valid && !comb_sel_err[op]) begin
                out_flit        = sel_flit;
                out_flit.valid  = 1'b1;
                out_flit.hdr.vn = eff_ovc;
                if (eff_is_mcast) begin
                    out_flit.hdr.mcast_mask = mcast_child_mask[op];
                    out_flit.hdr.mcast_en   = ($countones(mcast_child_mask[op]) > 1);
                    out_flit.hdr.route_mode = ($countones(mcast_child_mask[op]) > 1) ? ROUTE_MCAST_XY : ROUTE_XY;
                    if ($countones(mcast_child_mask[op]) == 1) begin
                        for (int nid = 0; nid < NOC_MAX_NODES; ++nid) begin
                            if (mcast_child_mask[op][nid]) begin
                                out_flit.hdr.dst = noc_node_id_to_coord(NOC_NODE_ID_W'(nid), MESH_X);
                            end
                        end
                    end
                end
                if (eff_ovc == VN_ESC) begin
                    out_flit.hdr.route_mode = ROUTE_YX_ESC;
                end
                out_flit.hdr.hdr_ecc = noc_hdr_ecc_calc(out_flit.hdr);
            end else begin
                out_flit = '0;
            end

            xbar_flit[op]       = out_flit;
            xbar_flit_valid[op] = eff_valid && !comb_sel_err[op];
            xbar_flit_vc[op]    = eff_ovc;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            port_flit_cnt_r <= '0;
            vc_flit_cnt_r   <= '0;
            sel_err_r       <= '0;
        end else begin
            for (int op = 0; op < NUM_PORTS; ++op) begin
                if (comb_sel_err[op]) begin
                    sel_err_r[op] <= 1'b1;
                end
                if (xbar_flit_valid[op]) begin
                    port_flit_cnt_r[op] <= port_flit_cnt_r[op] + 32'd1;
                end
            end

            for (int v = 0; v < NUM_VCS; ++v) begin
                logic [3:0] vc_inc;
                vc_inc = 4'd0;
                for (int op = 0; op < NUM_PORTS; ++op) begin
                    if (xbar_flit_valid[op] && (VC_W'(int'(xbar_flit_vc[op])) == VC_W'(v))) begin
                        vc_inc = vc_inc + 4'd1;
                    end
                end
                vc_flit_cnt_r[v] <= vc_flit_cnt_r[v] + {28'd0, vc_inc};
            end
        end
    end

    assign xbar_select_err     = sel_err_r;
    assign xbar_port_flits_out = port_flit_cnt_r;
    assign xbar_vc_flits_out   = vc_flit_cnt_r;

`ifdef SIMULATION
    for (genvar gop = 0; gop < NUM_PORTS; ++gop) begin : g_xbar_chk
        `RUNTIME_ASSERT(!comb_sel_err[gop],
                        ("VX_noc_xbar: invalid or colliding crossbar select on out_port %0d", gop))
    end
`endif

endmodule
