// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Separable iSLIP Virtual Channel Allocator:
// Phase 1: Each free output VC arbitrates across eligible requesting input VCs
//          with QoS priority, age boost, and rotating iSLIP pointer.
// Phase 2: Each requesting input VC accepts one offered output VC grant.
// Enforces protocol-VN isolation and escape-VC reservation until tail release.
module VX_noc_vc_alloc #(
    parameter int NUM_PORTS = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int NUM_VCS   = VX_noc_pkg::NOC_NUM_VCS,
    parameter int CREDIT_W  = VX_noc_pkg::NOC_CREDIT_CNT_W
) (
    input  logic                                             clk,
    input  logic                                             reset,
    input  logic                                             escape_en,
    input  logic [7:0]                                       age_boost_thresh,
    input  logic [11:0]                                      starvation_limit,
    input  logic                                             strict_critical_en,

    // Per-input-VC allocation requests and routing target
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                vc_need_vca,
    input  VX_noc_pkg::noc_port_e [NUM_PORTS-1:0][NUM_VCS-1:0] req_out_port,
    input  VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0][NUM_VCS-1:0] req_out_vc,
    input  VX_noc_pkg::noc_qos_e [NUM_PORTS-1:0][NUM_VCS-1:0] req_qos,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][11:0]          req_age,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                req_in_escape,

    // Downstream credits per output port & VC
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]  downstream_credits,

    // Tail release strobes from input VC state trackers & active multicast reservations
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                vc_tail_release,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                mcast_vc_reserved,

    // Grants back to input VC state trackers
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                vc_alloc_grant,
    output VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0][NUM_VCS-1:0] vc_alloc_out_vc,

    // Reservation table status & conflict telemetry
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                out_vc_reserved,
    output logic [31:0]                                      vca_conflicts_out,
    output logic [31:0]                                      vca_grants_out
);
    import VX_noc_pkg::*;

    localparam int TOTAL_IVCS = NUM_PORTS * NUM_VCS;
    localparam int IVC_W      = (TOTAL_IVCS > 1) ? $clog2(TOTAL_IVCS) : 1;
    localparam int PORT_W     = (NUM_PORTS > 1) ? $clog2(NUM_PORTS) : 1;
    localparam int VC_W       = (NUM_VCS > 1) ? $clog2(NUM_VCS) : 1;

    `STATIC_ASSERT(NUM_PORTS == NOC_NUM_PORTS, ("NUM_PORTS must equal NOC_NUM_PORTS"))
    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must equal NOC_NUM_VCS"))

    // Output VC reservation table
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]             ovc_busy_r;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][IVC_W-1:0]  ovc_owner_r;

    // iSLIP pointers: per-output-VC round-robin pointer and per-input-VC pointer
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][IVC_W-1:0]  ovc_rr_r;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][VC_W-1:0]   ivc_rr_r;

    logic [31:0] conflict_cnt_r;
    logic [31:0] grant_cnt_r;

    // Precomputed flattened eligibility and Phase 1 / Phase 2 matrices
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][TOTAL_IVCS-1:0] req_matrix;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                 ovc_gnt_valid;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][IVC_W-1:0]      ovc_gnt_ivc;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]                 ivc_acc_valid;
    noc_vn_e [NUM_PORTS-1:0][NUM_VCS-1:0]              ivc_acc_ovc;

    logic [31:0] cycle_conflicts;
    logic [31:0] cycle_grants;

    // Phase 0: Build eligibility request matrix respecting protocol VN isolation
    always_comb begin
        req_matrix = '0;
        for (int ip = 0; ip < NUM_PORTS; ++ip) begin
            for (int iv = 0; iv < NUM_VCS; ++iv) begin
                logic [IVC_W-1:0]  ivc_idx;
                logic [PORT_W-1:0] op_idx;
                ivc_idx = IVC_W'(ip * NUM_VCS + iv);
                op_idx  = PORT_W'(int'(req_out_port[ip][iv]));
                for (int ov = 0; ov < NUM_VCS; ++ov) begin
                    logic vn_match;
                    logic ovc_free;
                    logic has_credit;

                    if (req_in_escape[ip][iv] && escape_en) begin
                        vn_match = (ov == int'(VN_ESC));
                    end else if (int'(req_out_vc[ip][iv]) == int'(VN_ESC)) begin
                        vn_match = escape_en ? (ov == int'(VN_ESC)) : (ov == iv);
                    end else begin
                        vn_match = (ov == int'(req_out_vc[ip][iv])) && (ov != int'(VN_ESC));
                    end

                    ovc_free   = !ovc_busy_r[op_idx][ov] && !mcast_vc_reserved[op_idx][ov];
                    has_credit = (downstream_credits[op_idx][ov] != '0);
                    if (vc_need_vca[ip][iv] && (int'(req_out_port[ip][iv]) < NUM_PORTS)) begin
                        req_matrix[op_idx][ov][ivc_idx] = vn_match && ovc_free && has_credit;
                    end
                end
            end
        end
    end

    // Phase 1: Each free output VC arbitrates among eligible requesting input VCs
    always_comb begin
        for (int op = 0; op < NUM_PORTS; ++op) begin
            for (int ov = 0; ov < NUM_VCS; ++ov) begin
                logic             found;
                logic [IVC_W-1:0] best_ivc;
                logic [2:0]       best_prio;

                found     = 1'b0;
                best_ivc  = '0;
                best_prio = 3'd0;

                for (int off = 0; off < TOTAL_IVCS; ++off) begin
                    logic [IVC_W-1:0]  cand;
                    logic [PORT_W-1:0] cp;
                    logic [VC_W-1:0]   cv;
                    logic [2:0]        cand_prio;
                    logic              cand_boost;

                    cand = ((int'(ovc_rr_r[op][ov]) + off) >= TOTAL_IVCS)
                           ? IVC_W'((int'(ovc_rr_r[op][ov]) + off) - TOTAL_IVCS)
                           : IVC_W'(int'(ovc_rr_r[op][ov]) + off);
                    cp   = PORT_W'(int'(cand) / NUM_VCS);
                    cv   = VC_W'(int'(cand) % NUM_VCS);

                    cand_boost = (age_boost_thresh != 8'd0) &&
                                 (req_age[cp][cv] >= {4'd0, age_boost_thresh});

                    if (req_in_escape[cp][cv] ||
                        ((starvation_limit != 12'd0) && (req_age[cp][cv] >= starvation_limit))) begin
                        cand_prio = 3'd7;
                    end else if (strict_critical_en && (req_qos[cp][cv] == QOS_CRITICAL)) begin
                        cand_prio = 3'd6;
                    end else if (cand_boost) begin
                        cand_prio = 3'({1'b0, req_qos[cp][cv]}) + 3'd1;
                    end else begin
                        cand_prio = 3'({1'b0, req_qos[cp][cv]});
                    end

                    if (req_matrix[op][ov][cand]) begin
                        if (!found || (cand_prio > best_prio)) begin
                            found     = 1'b1;
                            best_ivc  = cand;
                            best_prio = cand_prio;
                        end
                    end
                end

                ovc_gnt_valid[op][ov] = found;
                ovc_gnt_ivc[op][ov]   = best_ivc;
            end
        end
    end

    // Phase 2: Each requesting input VC accepts at most one offered output VC
    always_comb begin
        cycle_conflicts = 32'd0;
        cycle_grants    = 32'd0;
        for (int ip = 0; ip < NUM_PORTS; ++ip) begin
            for (int iv = 0; iv < NUM_VCS; ++iv) begin
                logic [IVC_W-1:0]  ivc_idx;
                logic [PORT_W-1:0] op_idx;
                logic              acc_found;
                noc_vn_e           acc_ovc;

                ivc_idx   = IVC_W'(ip * NUM_VCS + iv);
                op_idx    = PORT_W'(int'(req_out_port[ip][iv]));
                acc_found = 1'b0;
                acc_ovc   = VN_REQ;

                for (int off = 0; off < NUM_VCS; ++off) begin
                    logic [VC_W-1:0] ov;
                    ov = ((int'(ivc_rr_r[ip][iv]) + off) >= NUM_VCS)
                         ? VC_W'((int'(ivc_rr_r[ip][iv]) + off) - NUM_VCS)
                         : VC_W'(int'(ivc_rr_r[ip][iv]) + off);
                    if (vc_need_vca[ip][iv] && (int'(req_out_port[ip][iv]) < NUM_PORTS)) begin
                        if (!acc_found && ovc_gnt_valid[op_idx][ov] && (ovc_gnt_ivc[op_idx][ov] == ivc_idx)) begin
                            acc_found = 1'b1;
                            acc_ovc   = noc_vn_e'(ov);
                        end
                    end
                end

                if (vc_need_vca[ip][iv] && (int'(req_out_port[ip][iv]) < NUM_PORTS)) begin
                    if (!acc_found) begin
                        cycle_conflicts = cycle_conflicts + 32'd1;
                    end else begin
                        cycle_grants = cycle_grants + 32'd1;
                    end
                end

                ivc_acc_valid[ip][iv]   = acc_found;
                ivc_acc_ovc[ip][iv]     = acc_ovc;
                vc_alloc_grant[ip][iv]  = acc_found;
                vc_alloc_out_vc[ip][iv] = acc_ovc;
            end
        end

        out_vc_reserved = ovc_busy_r;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            ovc_busy_r     <= '0;
            ovc_owner_r    <= '0;
            ovc_rr_r       <= '0;
            ivc_rr_r       <= '0;
            conflict_cnt_r <= 32'd0;
            grant_cnt_r    <= 32'd0;
        end else begin
            // Release output VCs when the owning input VC retires its tail flit
            for (int op = 0; op < NUM_PORTS; ++op) begin
                for (int ov = 0; ov < NUM_VCS; ++ov) begin
                    if (ovc_busy_r[op][ov]) begin
                        logic [PORT_W-1:0] owner_ip;
                        logic [VC_W-1:0]   owner_iv;
                        owner_ip = PORT_W'(int'(ovc_owner_r[op][ov]) / NUM_VCS);
                        owner_iv = VC_W'(int'(ovc_owner_r[op][ov]) % NUM_VCS);
                        if (vc_tail_release[owner_ip][owner_iv]) begin
                            ovc_busy_r[op][ov] <= 1'b0;
                        end
                    end
                end
            end

            // Commit accepted grants and advance iSLIP pointers ONLY on acceptance
            for (int ip = 0; ip < NUM_PORTS; ++ip) begin
                for (int iv = 0; iv < NUM_VCS; ++iv) begin
                    if (ivc_acc_valid[ip][iv]) begin
                        logic [PORT_W-1:0] op_idx;
                        logic [VC_W-1:0]   ov_idx;
                        logic [IVC_W-1:0]  ivc_idx;

                        op_idx  = PORT_W'(int'(req_out_port[ip][iv]));
                        ov_idx  = VC_W'(int'(ivc_acc_ovc[ip][iv]));
                        ivc_idx = IVC_W'(ip * NUM_VCS + iv);

                        ovc_busy_r[op_idx][ov_idx]  <= 1'b1;
                        ovc_owner_r[op_idx][ov_idx] <= ivc_idx;
                        ovc_rr_r[op_idx][ov_idx]    <= ((int'(ivc_idx) + 1) >= TOTAL_IVCS)
                                                       ? '0
                                                       : IVC_W'(int'(ivc_idx) + 1);
                        ivc_rr_r[ip][iv]            <= ((int'(ov_idx) + 1) >= NUM_VCS)
                                                       ? '0
                                                       : VC_W'(int'(ov_idx) + 1);
                    end
                end
            end

            conflict_cnt_r <= conflict_cnt_r + cycle_conflicts;
            grant_cnt_r    <= grant_cnt_r + cycle_grants;
        end
    end

    assign vca_conflicts_out = conflict_cnt_r;
    assign vca_grants_out    = grant_cnt_r;

`ifdef SIMULATION
    for (genvar gop = 0; gop < NUM_PORTS; ++gop) begin : g_vca_port_chk
        for (genvar gov = 0; gov < NUM_VCS; ++gov) begin : g_vca_vc_chk
            `RUNTIME_ASSERT(
                !ovc_gnt_valid[gop][gov] || !ovc_busy_r[gop][gov],
                ("VX_noc_vc_alloc: granted an already-reserved output VC [%0d][%0d]", gop, gov)
            )
        end
    end
`endif

endmodule
