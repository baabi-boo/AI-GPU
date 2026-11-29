// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Congestion-Aware Adaptive Minimal & Escape Routing Advisor:
// - Evaluates per-port credit levels, VC busy matrices, and coordinate hop
//   deltas (src_coord, dst_coord) for every node in the 2D mesh.
// - Computes legal minimal XY / adaptive candidate directions while strictly
//   enforcing noc_xy_turn_legal() to avoid deadlock turns in normal VCs.
// - Scores candidate output directions by downstream credit headroom, VC busy
//   occupancy, and local congestion pressure.
// - Automatically forces VN_ESC + ROUTE_YX_ESC escape promotion whenever
//   starvation/deadlock pressure crosses configured thresholds.
module VX_noc_adaptive_advisor #(
    parameter int MESH_X            = VX_noc_pkg::NOC_ARCH_MESH_X,
    parameter int MESH_Y            = VX_noc_pkg::NOC_ARCH_MESH_Y,
    parameter int NUM_VCS           = VX_noc_pkg::NOC_NUM_VCS,
    parameter int NUM_PORTS         = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int VC_DEPTH          = VX_noc_pkg::NOC_CREDIT_DEPTH,
    parameter int CREDIT_W          = VX_noc_pkg::NOC_CREDIT_CNT_W,
    parameter int NUM_NODES         = (MESH_X * MESH_Y)
) (
    input  logic                                                          clk,
    input  logic                                                          reset,
    input  VX_noc_pkg::noc_qos_cfg_t                                      qos_cfg,

    // Advisory request inputs (source/current coordinate, destination, input port, VN)
    input  logic                                                          req_valid,
    input  VX_noc_pkg::noc_coord_t                                        cur_coord,
    input  VX_noc_pkg::noc_coord_t                                        dst_coord,
    input  VX_noc_pkg::noc_port_e                                         in_port,
    input  VX_noc_pkg::noc_vn_e                                           in_vn,
    input  logic [7:0]                                                    pkt_wait_age,

    // Mesh-wide or router-local credit & VC busy pressure matrices
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]               port_credits_in,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                             vc_busy_in,
    input  logic [NUM_PORTS-1:0]                                          port_starving_in,
    input  logic [NUM_NODES-1:0]                                          mesh_hotspot_in,
    input  logic                                                          deadlock_alert_in,
    input  logic                                                          adaptive_en,
    input  logic [7:0]                                                    adaptive_hyst_margin,

    // Advisory routing & escape promotion outputs
    output logic                                                          hint_valid,
    output VX_noc_pkg::noc_port_e                                         adaptive_port_hint,
    output VX_noc_pkg::noc_port_e                                         lookahead_port_hint_out,
    output VX_noc_pkg::noc_vn_e                                           recommended_vc_out,
    output VX_noc_pkg::noc_route_mode_e                                   recommended_mode_out,
    output logic                                                          escape_promote_out,
    output logic                                                          xy_turn_legal_out,
    output logic [NUM_PORTS-1:0]                                          legal_port_mask_out,
    output logic [NUM_PORTS-1:0][7:0]                                     port_pressure_out,
    output logic [NUM_VCS-1:0][7:0]                                       vn_pressure_out,
    output logic [NUM_PORTS-1:0][31:0]                                    port_select_cnt_out,
    output logic [3:0]                                                    min_hops_rem_out,
    output logic [2:0]                                                    minimal_path_cnt_out,
    output logic [2:0]                                                    esc_reason_code_out,
    output logic [31:0]                                                   adaptive_decisions_out,
    output logic [31:0]                                                   adaptive_diversions_out,
    output logic [31:0]                                                   escape_promotions_out,
    output logic [31:0]                                                   turn_blocks_out,
    output logic [5:0][31:0]                                              esc_reason_hist_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(MESH_X >= 1 && MESH_X <= 4, ("MESH_X must be in 1..4"))
    `STATIC_ASSERT(MESH_Y >= 1 && MESH_Y <= 4, ("MESH_Y must be in 1..4"))
    `STATIC_ASSERT(NUM_NODES >= 1 && NUM_NODES <= NOC_MAX_NODES, ("NUM_NODES out of range"))
    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must match NOC_NUM_VCS"))
    `STATIC_ASSERT(NUM_PORTS == NOC_NUM_PORTS, ("NUM_PORTS must match NOC_NUM_PORTS"))

    localparam logic [2:0] ESC_RSN_NONE      = 3'd0;
    localparam logic [2:0] ESC_RSN_DEADLOCK  = 3'd1;
    localparam logic [2:0] ESC_RSN_AGE_LIMIT = 3'd2;
    localparam logic [2:0] ESC_RSN_STARVE    = 3'd3;
    localparam logic [2:0] ESC_RSN_TURN_BLK  = 3'd4;
    localparam logic [2:0] ESC_RSN_IN_ESC    = 3'd5;

    // -------------------------------------------------------------------------
    // Per-Port Pressure Evaluation & Coordinate Bounds Checks
    // -------------------------------------------------------------------------
    logic [NUM_PORTS-1:0][7:0] comb_pressure;
    logic [NUM_VCS-1:0][7:0]   comb_vn_pressure;
    logic [NUM_PORTS-1:0]      port_in_bounds;
    logic [NUM_PORTS-1:0]      port_is_minimal;
    logic [NUM_PORTS-1:0]      port_turn_ok;
    logic [NUM_PORTS-1:0]      port_has_esc_cred;
    logic [NUM_PORTS-1:0]      port_has_vn_cred;
    logic [NUM_PORTS-1:0]      comb_legal_mask;
    logic [2:0]                comb_min_paths;

    logic [NOC_COORD_W-1:0]    dx_abs;
    logic [NOC_COORD_W-1:0]    dy_abs;
    logic                      need_x;
    logic                      need_y;
    noc_port_e                 x_min_port;
    noc_port_e                 y_min_port;
    noc_port_e                 xy_det_port;
    noc_port_e                 yx_esc_port;

    logic                      esc_pressure_trip;
    logic                      use_escape_path;
    noc_port_e                 chosen_port;
    noc_port_e                 chosen_lookahead;
    noc_vn_e                   chosen_vc;
    noc_route_mode_e           chosen_mode;
    logic                      chosen_turn_legal;
    logic                      turn_blocked_evt;
    logic                      adaptive_divert_evt;
    logic [2:0]                comb_esc_reason;
    logic                      x_legal_ok;
    logic                      y_legal_ok;
    logic [7:0]                px;
    logic [7:0]                py;
    logic [7:0]                damp_margin;
    noc_port_e                 single_p;
    noc_coord_t                next_hop_coord;

    logic [7:0]                eff_age_thresh;
    logic [7:0]                eff_esc_thresh;

    // Registered outputs & counters
    logic                      hint_valid_r;
    noc_port_e                 port_hint_r;
    noc_port_e                 la_port_hint_r;
    noc_vn_e                   rec_vc_r;
    noc_route_mode_e           rec_mode_r;
    logic                      esc_promo_r;
    logic                      turn_legal_r;
    logic [NUM_PORTS-1:0]      legal_mask_r;
    logic [NUM_PORTS-1:0][7:0] pressure_r;
    logic [NUM_VCS-1:0][7:0]   vn_pressure_r;
    logic [NUM_PORTS-1:0][31:0] port_sel_cnt_r;
    logic [3:0]                min_hops_r;
    logic [2:0]                min_paths_r;
    logic [2:0]                esc_reason_r;
    logic [31:0]               decisions_cnt_r;
    logic [31:0]               diversions_cnt_r;
    logic [31:0]               esc_promo_cnt_r;
    logic [31:0]               turn_blocks_cnt_r;
    logic [5:0][31:0]          esc_reason_hist_r;
    logic [1:0]                hyst_bias_r;

    // Helper: check if port step stays inside [0..MESH_X-1] x [0..MESH_Y-1]
    function automatic logic is_port_within_mesh(
        input noc_coord_t c,
        input noc_port_e  p
    );
        case (p)
            PORT_NORTH: return (c.y > 4'd0);
            PORT_SOUTH: return (int'(c.y) < (MESH_Y - 1));
            PORT_WEST:  return (c.x > 4'd0);
            PORT_EAST:  return (int'(c.x) < (MESH_X - 1));
            default:    return 1'b1;
        endcase
    endfunction

    // Helper: check if neighbor reached via port p is flagged as a mesh hotspot
    function automatic logic is_neighbor_hotspot(
        input noc_coord_t               c,
        input noc_port_e                p,
        input logic [NUM_NODES-1:0]     hot_vec
    );
        noc_coord_t               nbr_c;
        logic [NOC_NODE_ID_W-1:0] nbr_id;
        if (!is_port_within_mesh(c, p) || (p == PORT_LOCAL)) begin
            return 1'b0;
        end
        nbr_c  = noc_xy_next_coord(c, p);
        nbr_id = noc_coord_to_node_id(nbr_c, MESH_X);
        if (int'(nbr_id) < NUM_NODES) begin
            return hot_vec[int'(nbr_id)];
        end else begin
            return 1'b0;
        end
    endfunction

    // Helper: compute pressure metric (0=free, 255=heavily congested) for port/VN
    function automatic logic [7:0] calc_port_pressure(
        input logic [NUM_VCS-1:0][CREDIT_W-1:0] creds,
        input logic [NUM_VCS-1:0]               busy_vec,
        input noc_vn_e                          vn_sel,
        input logic                             starving,
        input logic                             nbr_hot
    );
        logic [7:0] busy_cnt;
        logic [7:0] cred_deficit;
        logic [7:0] vn_cred_pen;
        logic [9:0] raw_score;
        int         vn_i;

        busy_cnt = 8'd0;
        for (int v = 0; v < NUM_VCS; ++v) begin
            if (busy_vec[v]) begin
                busy_cnt = busy_cnt + 8'd16;
            end
        end

        vn_i = (int'(vn_sel) < NUM_VCS) ? int'(vn_sel) : 0;
        if (int'(creds[vn_i]) >= VC_DEPTH) begin
            cred_deficit = 8'd0;
        end else begin
            cred_deficit = 8'((VC_DEPTH - int'(creds[vn_i])) * 6);
        end

        vn_cred_pen = (creds[vn_i] == '0) ? 8'd64 : ((creds[vn_i] <= CREDIT_W'(2)) ? 8'd24 : 8'd0);
        raw_score   = {2'b00, busy_cnt} + {2'b00, cred_deficit} + {2'b00, vn_cred_pen} +
                      (starving ? 10'd64 : 10'd0) + (nbr_hot ? 10'd32 : 10'd0);
        return (raw_score > 10'd255) ? 8'd255 : raw_score[7:0];
    endfunction

    always_comb begin
        eff_age_thresh = (qos_cfg.age_boost_thresh != 8'd0) ? qos_cfg.age_boost_thresh : 8'd24;
        eff_esc_thresh = (qos_cfg.starvation_limit != 12'd0)
                         ? ((qos_cfg.starvation_limit > 12'd255) ? 8'd255 : qos_cfg.starvation_limit[7:0])
                         : 8'd48;

        // Coordinate hop delta computation
        need_x     = (dst_coord.x != cur_coord.x);
        need_y     = (dst_coord.y != cur_coord.y);
        dx_abs     = (dst_coord.x >= cur_coord.x) ? (dst_coord.x - cur_coord.x) : (cur_coord.x - dst_coord.x);
        dy_abs     = (dst_coord.y >= cur_coord.y) ? (dst_coord.y - cur_coord.y) : (cur_coord.y - dst_coord.y);
        x_min_port = (dst_coord.x > cur_coord.x) ? PORT_EAST : PORT_WEST;
        y_min_port = (dst_coord.y > cur_coord.y) ? PORT_SOUTH : PORT_NORTH;

        xy_det_port = noc_xy_next_port(cur_coord, dst_coord, ROUTE_XY);
        yx_esc_port = noc_xy_next_port(cur_coord, dst_coord, ROUTE_YX_ESC);

        // Per-VN global pressure aggregation across all egress ports
        for (int v = 0; v < NUM_VCS; ++v) begin
            logic [9:0] vn_sum;
            vn_sum = 10'd0;
            for (int p = 0; p < NUM_PORTS; ++p) begin
                if (vc_busy_in[p][v]) begin
                    vn_sum = vn_sum + 10'd24;
                end
                if (int'(port_credits_in[p][v]) < VC_DEPTH) begin
                    vn_sum = vn_sum + 10'((VC_DEPTH - int'(port_credits_in[p][v])) * 2);
                end
            end
            comb_vn_pressure[v] = (vn_sum > 10'd255) ? 8'd255 : vn_sum[7:0];
        end

        // Per-port eligibility and pressure scoring
        comb_min_paths = 3'd0;
        for (int p = 0; p < NUM_PORTS; ++p) begin
            noc_port_e pe;
            logic      nbr_hot;
            pe = noc_port_e'(p);

            port_in_bounds[p]    = is_port_within_mesh(cur_coord, pe);
            port_has_esc_cred[p] = (port_credits_in[p][int'(VN_ESC)] != '0);
            port_has_vn_cred[p]  = (int'(in_vn) < NUM_VCS)
                                   ? (port_credits_in[p][int'(in_vn)] != '0)
                                   : (port_credits_in[p][0] != '0);

            port_is_minimal[p] = ((!need_x && !need_y) && (pe == PORT_LOCAL)) ||
                                 (need_x && (pe == x_min_port)) ||
                                 (need_y && (pe == y_min_port));

            if ((in_port == PORT_LOCAL) || (pe == PORT_LOCAL)) begin
                port_turn_ok[p] = 1'b1;
            end else if (in_port == pe) begin
                port_turn_ok[p] = 1'b0;
            end else begin
                port_turn_ok[p] = noc_xy_turn_legal(in_port, pe);
            end

            comb_legal_mask[p] = port_in_bounds[p] && port_is_minimal[p] && port_turn_ok[p];
            if (comb_legal_mask[p]) begin
                comb_min_paths = comb_min_paths + 3'd1;
            end
            nbr_hot = is_neighbor_hotspot(cur_coord, pe, mesh_hotspot_in);
            comb_pressure[p] = calc_port_pressure(
                port_credits_in[p], vc_busy_in[p], in_vn, port_starving_in[p], nbr_hot);
        end

        // Determine whether escape promotion onto VN_ESC is required and record reason
        esc_pressure_trip = deadlock_alert_in ||
                            (in_vn == VN_ESC) ||
                            (pkt_wait_age >= eff_esc_thresh) ||
                            ((pkt_wait_age >= eff_age_thresh) &&
                             (|port_starving_in || (comb_pressure[int'(xy_det_port)] >= 8'd200)));

        use_escape_path = esc_pressure_trip && (!need_x && !need_y ? 1'b0 : 1'b1);

        if (!use_escape_path) begin
            comb_esc_reason = ESC_RSN_NONE;
        end else if (deadlock_alert_in) begin
            comb_esc_reason = ESC_RSN_DEADLOCK;
        end else if (in_vn == VN_ESC) begin
            comb_esc_reason = ESC_RSN_IN_ESC;
        end else if (pkt_wait_age >= eff_esc_thresh) begin
            comb_esc_reason = ESC_RSN_AGE_LIMIT;
        end else begin
            comb_esc_reason = ESC_RSN_STARVE;
        end

        // Default selection: deterministic minimal XY
        chosen_port         = port_in_bounds[int'(xy_det_port)] ? xy_det_port : PORT_LOCAL;
        chosen_vc           = (int'(in_vn) < NUM_VCS) ? in_vn : VN_REQ;
        chosen_mode         = ROUTE_XY;
        chosen_turn_legal   = 1'b1;
        turn_blocked_evt    = 1'b0;
        adaptive_divert_evt = 1'b0;
        x_legal_ok          = 1'b0;
        y_legal_ok          = 1'b0;
        px                  = 8'd0;
        py                  = 8'd0;
        if (adaptive_hyst_margin != 8'd0) begin
            damp_margin = adaptive_hyst_margin;
        end else begin
            damp_margin = (hyst_bias_r == 2'd0) ? 8'd16 : 8'd8;
        end
        single_p            = PORT_LOCAL;

        if (!need_x && !need_y) begin
            chosen_port       = PORT_LOCAL;
            chosen_mode       = ROUTE_XY;
            chosen_turn_legal = 1'b1;
        end else if (use_escape_path) begin
            chosen_port       = port_in_bounds[int'(yx_esc_port)] ? yx_esc_port : xy_det_port;
            chosen_vc         = VN_ESC;
            chosen_mode       = ROUTE_YX_ESC;
            chosen_turn_legal = 1'b1;
        end else if (adaptive_en && need_x && need_y) begin
            x_legal_ok = port_in_bounds[int'(x_min_port)] &&
                         port_turn_ok[int'(x_min_port)] &&
                         port_has_vn_cred[int'(x_min_port)];
            y_legal_ok = port_in_bounds[int'(y_min_port)] &&
                         port_turn_ok[int'(y_min_port)] &&
                         port_has_vn_cred[int'(y_min_port)];

            px = comb_pressure[int'(x_min_port)];
            py = comb_pressure[int'(y_min_port)];

            if (x_legal_ok && y_legal_ok) begin
                if ((py + damp_margin) < px) begin
                    chosen_port         = y_min_port;
                    adaptive_divert_evt = (chosen_port != xy_det_port);
                end else begin
                    chosen_port = x_min_port;
                end
            end else if (y_legal_ok && !x_legal_ok) begin
                chosen_port         = y_min_port;
                adaptive_divert_evt = 1'b1;
            end else if (x_legal_ok) begin
                chosen_port = x_min_port;
            end else begin
                if (port_in_bounds[int'(x_min_port)] && port_turn_ok[int'(x_min_port)]) begin
                    chosen_port = x_min_port;
                end else if (port_in_bounds[int'(y_min_port)] && port_turn_ok[int'(y_min_port)]) begin
                    chosen_port         = y_min_port;
                    adaptive_divert_evt = 1'b1;
                end else begin
                    turn_blocked_evt = 1'b1;
                    comb_esc_reason  = ESC_RSN_TURN_BLK;
                    if (port_has_esc_cred[int'(yx_esc_port)]) begin
                        chosen_port = yx_esc_port;
                        chosen_vc   = VN_ESC;
                        chosen_mode = ROUTE_YX_ESC;
                    end
                end
            end
            chosen_turn_legal = noc_xy_turn_legal(in_port, chosen_port) || (chosen_vc == VN_ESC);
        end else begin
            single_p = need_x ? x_min_port : y_min_port;
            if (port_in_bounds[int'(single_p)] && port_turn_ok[int'(single_p)]) begin
                chosen_port       = single_p;
                chosen_turn_legal = 1'b1;
            end else begin
                turn_blocked_evt  = 1'b1;
                comb_esc_reason   = ESC_RSN_TURN_BLK;
                chosen_port       = port_in_bounds[int'(yx_esc_port)] ? yx_esc_port : single_p;
                chosen_vc         = VN_ESC;
                chosen_mode       = ROUTE_YX_ESC;
                chosen_turn_legal = 1'b0;
            end
        end

        next_hop_coord   = noc_xy_next_coord(cur_coord, chosen_port);
        chosen_lookahead = (chosen_port == PORT_LOCAL)
                           ? PORT_LOCAL
                           : noc_xy_next_port(next_hop_coord, dst_coord, chosen_mode);
    end

    // Registered advisory pipeline and telemetry counters
    always_ff @(posedge clk) begin
        if (reset) begin
            hint_valid_r      <= 1'b0;
            port_hint_r       <= PORT_LOCAL;
            la_port_hint_r    <= PORT_LOCAL;
            rec_vc_r          <= VN_REQ;
            rec_mode_r        <= ROUTE_XY;
            esc_promo_r       <= 1'b0;
            turn_legal_r      <= 1'b1;
            legal_mask_r      <= '0;
            pressure_r        <= '0;
            vn_pressure_r     <= '0;
            port_sel_cnt_r    <= '0;
            min_hops_r        <= 4'd0;
            min_paths_r       <= 3'd0;
            esc_reason_r      <= ESC_RSN_NONE;
            decisions_cnt_r   <= 32'd0;
            diversions_cnt_r  <= 32'd0;
            esc_promo_cnt_r   <= 32'd0;
            turn_blocks_cnt_r <= 32'd0;
            esc_reason_hist_r <= '0;
            hyst_bias_r       <= 2'd0;
        end else begin
            hint_valid_r   <= req_valid;
            port_hint_r    <= chosen_port;
            la_port_hint_r <= chosen_lookahead;
            rec_vc_r       <= chosen_vc;
            rec_mode_r     <= chosen_mode;
            esc_promo_r    <= req_valid && (chosen_vc == VN_ESC);
            turn_legal_r   <= chosen_turn_legal;
            legal_mask_r   <= comb_legal_mask;
            pressure_r     <= comb_pressure;
            vn_pressure_r  <= comb_vn_pressure;
            min_hops_r     <= 4'(dx_abs + dy_abs);
            min_paths_r    <= comb_min_paths;
            esc_reason_r   <= comb_esc_reason;

            if (req_valid) begin
                decisions_cnt_r                <= decisions_cnt_r + 32'd1;
                port_sel_cnt_r[chosen_port]    <= port_sel_cnt_r[chosen_port] + 32'd1;
                if (int'(comb_esc_reason) < 6) begin
                    esc_reason_hist_r[comb_esc_reason] <= esc_reason_hist_r[comb_esc_reason] + 32'd1;
                end
                if (adaptive_divert_evt) begin
                    diversions_cnt_r <= diversions_cnt_r + 32'd1;
                    hyst_bias_r      <= 2'd2;
                end else if (hyst_bias_r != 2'd0) begin
                    hyst_bias_r <= hyst_bias_r - 2'd1;
                end
                if (chosen_vc == VN_ESC) begin
                    esc_promo_cnt_r <= esc_promo_cnt_r + 32'd1;
                end
                if (turn_blocked_evt) begin
                    turn_blocks_cnt_r <= turn_blocks_cnt_r + 32'd1;
                end
            end
        end
    end

    assign hint_valid              = hint_valid_r;
    assign adaptive_port_hint      = port_hint_r;
    assign lookahead_port_hint_out = la_port_hint_r;
    assign recommended_vc_out      = rec_vc_r;
    assign recommended_mode_out    = rec_mode_r;
    assign escape_promote_out      = esc_promo_r;
    assign xy_turn_legal_out       = turn_legal_r;
    assign legal_port_mask_out     = legal_mask_r;
    assign port_pressure_out       = pressure_r;
    assign vn_pressure_out         = vn_pressure_r;
    assign port_select_cnt_out     = port_sel_cnt_r;
    assign min_hops_rem_out        = min_hops_r;
    assign minimal_path_cnt_out    = min_paths_r;
    assign esc_reason_code_out     = esc_reason_r;
    assign adaptive_decisions_out  = decisions_cnt_r;
    assign adaptive_diversions_out = diversions_cnt_r;
    assign escape_promotions_out   = esc_promo_cnt_r;
    assign turn_blocks_out         = turn_blocks_cnt_r;
    assign esc_reason_hist_out     = esc_reason_hist_r;

    `UNUSED_VAR (qos_cfg)

`ifdef SIMULATION
    `RUNTIME_ASSERT(
        !hint_valid_r || (recommended_mode_out == ROUTE_YX_ESC) ||
        (port_hint_r == PORT_LOCAL) || (in_port == PORT_LOCAL) ||
        noc_xy_turn_legal(in_port, port_hint_r) || !turn_legal_r,
        ("VX_noc_adaptive_advisor: illegal XY turn recommended outside escape VC")
    )
`endif

endmodule
