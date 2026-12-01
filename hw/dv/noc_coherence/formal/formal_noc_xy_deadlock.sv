// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_formal_xy_deadlock
    import VX_noc_pkg::*;
#(
    parameter int MESH_X    = 4,
    parameter int MESH_Y    = 4,
    parameter int ROUTER_X  = 1,
    parameter int ROUTER_Y  = 1,
    parameter int NUM_VCS   = NOC_NUM_VCS,
    parameter int NUM_PORTS = NOC_NUM_PORTS,
    parameter int VC_DEPTH  = 4,
    parameter int CREDIT_W  = 3
) (
    input  logic                                            clk,
    input  logic                                            reset,
    // Symbolic inputs for route computation units
    input  logic                                            sym_escape_en,
    input  logic [NUM_VCS-1:0]                              sym_vc_valid,
    input  logic [NUM_VCS-1:0]                              sym_vc_need_route,
    input  logic [NUM_VCS-1:0]                              sym_esc_promote_in,
    input  noc_flit_hdr_t [NUM_VCS-1:0]                     sym_hdr_local,
    input  noc_flit_hdr_t                                   sym_hdr_west,
    input  noc_flit_hdr_t                                   sym_hdr_north_legal,
    input  noc_flit_hdr_t                                   sym_hdr_north_raw,
    input  noc_flit_hdr_t                                   sym_hdr_corner,
    // Symbolic inputs for escape VC controller
    input  logic [11:0]                                     sym_starve_limit,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]               sym_esc_vc_valid,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]               sym_esc_vc_busy,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]               sym_esc_vc_in_esc,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]               sym_esc_vc_mcast,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][11:0]         sym_esc_vc_age,
    input  logic [NUM_PORTS-1:0]                            sym_esc_cred_avail,
    input  logic [NUM_PORTS-1:0]                            sym_esc_vc_reserved,
    // Symbolic inputs for adaptive advisor
    input  noc_qos_cfg_t                                    sym_qos_cfg,
    input  logic                                            sym_adv_req_valid,
    input  noc_coord_t                                      sym_adv_cur,
    input  noc_coord_t                                      sym_adv_dst,
    input  noc_port_e                                       sym_adv_in_port,
    input  noc_vn_e                                         sym_adv_in_vn,
    input  logic [7:0]                                      sym_adv_wait_age,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0] sym_adv_credits,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]               sym_adv_vc_busy,
    input  logic [NUM_PORTS-1:0]                            sym_adv_starving,
    input  logic [MESH_X*MESH_Y-1:0]                        sym_adv_hotspot,
    input  logic                                            sym_adv_deadlock_alert,
    input  logic                                            sym_adv_adaptive_en,
    input  logic [7:0]                                      sym_adv_hyst_margin,
    output logic                                            formal_ok_out
);

    localparam int NUM_NODES = MESH_X * MESH_Y;
    localparam noc_coord_t CENTER_COORD = '{x: NOC_COORD_W'(ROUTER_X), y: NOC_COORD_W'(ROUTER_Y)};
    localparam noc_coord_t CORNER_COORD = '{x: 4'd0, y: 4'd0};

    // -------------------------------------------------------------------------
    // Independent Reference Geometry & Turn-Restriction Functions
    // -------------------------------------------------------------------------
    function automatic logic [4:0] ref_manhattan(
        input noc_coord_t a,
        input noc_coord_t b
    );
        logic [3:0] dx;
        logic [3:0] dy;
        dx = (a.x >= b.x) ? (a.x - b.x) : (b.x - a.x);
        dy = (a.y >= b.y) ? (a.y - b.y) : (b.y - a.y);
        return {1'b0, dx} + {1'b0, dy};
    endfunction

    function automatic logic ref_xy_turn_legal(
        input noc_port_e in_p,
        input noc_port_e out_p
    );
        logic in_y;
        logic out_x;
        if ((in_p == PORT_LOCAL) || (out_p == PORT_LOCAL)) begin
            return 1'b1;
        end
        if (in_p == out_p) begin
            return 1'b0;
        end
        in_y  = (in_p == PORT_NORTH) || (in_p == PORT_SOUTH);
        out_x = (out_p == PORT_EAST) || (out_p == PORT_WEST);
        return !(in_y && out_x);
    endfunction

    function automatic logic ref_yx_turn_legal(
        input noc_port_e in_p,
        input noc_port_e out_p
    );
        logic in_x;
        logic out_y;
        if ((in_p == PORT_LOCAL) || (out_p == PORT_LOCAL)) begin
            return 1'b1;
        end
        if (in_p == out_p) begin
            return 1'b0;
        end
        in_x  = (in_p == PORT_EAST) || (in_p == PORT_WEST);
        out_y = (out_p == PORT_NORTH) || (out_p == PORT_SOUTH);
        return !(in_x && out_y);
    endfunction

    function automatic noc_coord_t ref_step_coord(
        input noc_coord_t c,
        input noc_port_e  p
    );
        noc_coord_t r;
        r = c;
        case (p)
            PORT_NORTH: r.y = c.y - 4'd1;
            PORT_SOUTH: r.y = c.y + 4'd1;
            PORT_EAST:  r.x = c.x + 4'd1;
            PORT_WEST:  r.x = c.x - 4'd1;
            default:    r   = c;
        endcase
        return r;
    endfunction

    function automatic logic ref_coord_in_mesh(
        input noc_coord_t c
    );
        return (int'(c.x) < MESH_X) && (int'(c.y) < MESH_Y);
    endfunction

    function automatic noc_flit_t make_flit(
        input noc_flit_hdr_t h
    );
        noc_flit_t f;
        f         = '0;
        f.valid   = 1'b1;
        f.hdr     = h;
        return f;
    endfunction

    // -------------------------------------------------------------------------
    // 1. Route Computation DUTs: LOCAL, WEST, NORTH (interior) + CORNER (0,0)
    // -------------------------------------------------------------------------
    noc_flit_t [NUM_VCS-1:0]                rc_local_flits;
    noc_route_info_t [NUM_VCS-1:0]          rc_local_info;
    logic [NUM_VCS-1:0]                     rc_local_valid;
    logic [NUM_VCS-1:0]                     rc_local_terr;
    logic [NUM_VCS-1:0]                     rc_local_tok;
    logic [NUM_VCS-1:0][NOC_COORD_W:0]      rc_local_mdist;
    noc_port_e [NUM_VCS-1:0]                rc_local_la;
    logic [NUM_VCS-1:0][NOC_MAX_NODES-1:0]  rc_local_cmask;

    always_comb begin
        for (int v = 0; v < NUM_VCS; ++v) begin
            rc_local_flits[v] = make_flit(sym_hdr_local[v]);
        end
    end

    VX_noc_route_comp #(
        .MESH_X    (MESH_X),
        .MESH_Y    (MESH_Y),
        .ROUTER_X  (ROUTER_X),
        .ROUTER_Y  (ROUTER_Y),
        .NUM_VCS   (NUM_VCS),
        .NUM_PORTS (NUM_PORTS),
        .PORT_ID   (int'(PORT_LOCAL))
    ) u_rc_local (
        .clk                       (clk),
        .reset                     (reset),
        .escape_en                 (sym_escape_en),
        .vc_valid                  (sym_vc_valid),
        .vc_need_route             (sym_vc_need_route),
        .head_flit                 (rc_local_flits),
        .esc_promote_en            (sym_esc_promote_in),
        .route_info                (rc_local_info),
        .route_valid               (rc_local_valid),
        .turn_illegal_err          (rc_local_terr),
        .turn_legal_ok             (rc_local_tok),
        .manhattan_dist            (rc_local_mdist),
        .lookahead_next_port       (rc_local_la),
        .mcast_child_mask_dbg      (rc_local_cmask),
        .routes_computed_out       (),
        .esc_routes_computed_out   (),
        .mcast_routes_computed_out ()
    );

    noc_flit_t [NUM_VCS-1:0]                rc_west_flits;
    noc_route_info_t [NUM_VCS-1:0]          rc_west_info;
    logic [NUM_VCS-1:0]                     rc_west_valid;
    logic [NUM_VCS-1:0]                     rc_west_terr;
    logic [NUM_VCS-1:0]                     rc_west_tok;
    logic [NUM_VCS-1:0][NOC_COORD_W:0]      rc_west_mdist;

    always_comb begin
        rc_west_flits    = '0;
        rc_west_flits[0] = make_flit(sym_hdr_west);
        rc_west_flits[4] = make_flit(sym_hdr_west);
    end

    VX_noc_route_comp #(
        .MESH_X    (MESH_X),
        .MESH_Y    (MESH_Y),
        .ROUTER_X  (ROUTER_X),
        .ROUTER_Y  (ROUTER_Y),
        .NUM_VCS   (NUM_VCS),
        .NUM_PORTS (NUM_PORTS),
        .PORT_ID   (int'(PORT_WEST))
    ) u_rc_west (
        .clk                       (clk),
        .reset                     (reset),
        .escape_en                 (sym_escape_en),
        .vc_valid                  (sym_vc_valid),
        .vc_need_route             (sym_vc_need_route),
        .head_flit                 (rc_west_flits),
        .esc_promote_en            (sym_esc_promote_in),
        .route_info                (rc_west_info),
        .route_valid               (rc_west_valid),
        .turn_illegal_err          (rc_west_terr),
        .turn_legal_ok             (rc_west_tok),
        .manhattan_dist            (rc_west_mdist),
        .lookahead_next_port       (),
        .mcast_child_mask_dbg      (),
        .routes_computed_out       (),
        .esc_routes_computed_out   (),
        .mcast_routes_computed_out ()
    );

    noc_flit_t [NUM_VCS-1:0]                rc_north_flits;
    noc_route_info_t [NUM_VCS-1:0]          rc_north_info;
    logic [NUM_VCS-1:0]                     rc_north_valid;
    logic [NUM_VCS-1:0]                     rc_north_terr;
    logic [NUM_VCS-1:0]                     rc_north_tok;
    logic [NUM_VCS-1:0][NOC_COORD_W:0]      rc_north_mdist;

    always_comb begin
        rc_north_flits    = '0;
        rc_north_flits[0] = make_flit(sym_hdr_north_legal);
        rc_north_flits[1] = make_flit(sym_hdr_north_raw);
    end

    VX_noc_route_comp #(
        .MESH_X    (MESH_X),
        .MESH_Y    (MESH_Y),
        .ROUTER_X  (ROUTER_X),
        .ROUTER_Y  (ROUTER_Y),
        .NUM_VCS   (NUM_VCS),
        .NUM_PORTS (NUM_PORTS),
        .PORT_ID   (int'(PORT_NORTH))
    ) u_rc_north (
        .clk                       (clk),
        .reset                     (reset),
        .escape_en                 (sym_escape_en),
        .vc_valid                  (sym_vc_valid),
        .vc_need_route             (sym_vc_need_route),
        .head_flit                 (rc_north_flits),
        .esc_promote_en            (sym_esc_promote_in),
        .route_info                (rc_north_info),
        .route_valid               (rc_north_valid),
        .turn_illegal_err          (rc_north_terr),
        .turn_legal_ok             (rc_north_tok),
        .manhattan_dist            (rc_north_mdist),
        .lookahead_next_port       (),
        .mcast_child_mask_dbg      (),
        .routes_computed_out       (),
        .esc_routes_computed_out   (),
        .mcast_routes_computed_out ()
    );

    noc_flit_t [NUM_VCS-1:0]                rc_corner_flits;
    noc_route_info_t [NUM_VCS-1:0]          rc_corner_info;
    logic [NUM_VCS-1:0]                     rc_corner_tok;

    always_comb begin
        rc_corner_flits    = '0;
        rc_corner_flits[0] = make_flit(sym_hdr_corner);
    end

    VX_noc_route_comp #(
        .MESH_X    (MESH_X),
        .MESH_Y    (MESH_Y),
        .ROUTER_X  (0),
        .ROUTER_Y  (0),
        .NUM_VCS   (NUM_VCS),
        .NUM_PORTS (NUM_PORTS),
        .PORT_ID   (int'(PORT_LOCAL))
    ) u_rc_corner (
        .clk                       (clk),
        .reset                     (reset),
        .escape_en                 (sym_escape_en),
        .vc_valid                  (sym_vc_valid),
        .vc_need_route             (sym_vc_need_route),
        .head_flit                 (rc_corner_flits),
        .esc_promote_en            (sym_esc_promote_in),
        .route_info                (rc_corner_info),
        .route_valid               (),
        .turn_illegal_err          (),
        .turn_legal_ok             (rc_corner_tok),
        .manhattan_dist            (),
        .lookahead_next_port       (),
        .mcast_child_mask_dbg      (),
        .routes_computed_out       (),
        .esc_routes_computed_out   (),
        .mcast_routes_computed_out ()
    );

    // -------------------------------------------------------------------------
    // 2. Escape VC Controller DUT
    // -------------------------------------------------------------------------
    localparam int ESC_COOLDOWN = 2;

    logic [NUM_PORTS-1:0][NUM_VCS-1:0] esc_promote_out;
    logic [NUM_PORTS-1:0]              esc_port_alert;
    logic                              esc_starve_alert;
    logic [11:0]                       esc_max_age;
    logic [2:0]                        esc_oldest_port;
    logic [2:0]                        esc_oldest_vc;
    logic [31:0]                       esc_wdt_trips;
    logic [31:0]                       esc_promo_cnt;
    logic [31:0]                       esc_act_cycles;

    VX_noc_escape_vc_ctrl #(
        .NUM_PORTS    (NUM_PORTS),
        .NUM_VCS      (NUM_VCS),
        .ESC_COOLDOWN (ESC_COOLDOWN)
    ) u_esc_ctrl (
        .clk                   (clk),
        .reset                 (reset),
        .escape_en             (sym_escape_en),
        .starvation_limit      (sym_starve_limit),
        .vc_valid              (sym_esc_vc_valid),
        .vc_busy               (sym_esc_vc_busy),
        .vc_in_escape          (sym_esc_vc_in_esc),
        .vc_is_mcast           (sym_esc_vc_mcast),
        .vc_wait_age           (sym_esc_vc_age),
        .esc_credit_avail      (sym_esc_cred_avail),
        .esc_vc_reserved       (sym_esc_vc_reserved),
        .esc_promote_en        (esc_promote_out),
        .port_starvation_alert (esc_port_alert),
        .starvation_alert      (esc_starve_alert),
        .max_wait_age_out      (esc_max_age),
        .oldest_port_out       (esc_oldest_port),
        .oldest_vc_out         (esc_oldest_vc),
        .watchdog_trips_out    (esc_wdt_trips),
        .esc_promotions_out    (esc_promo_cnt),
        .esc_active_cycles_out (esc_act_cycles)
    );

    // -------------------------------------------------------------------------
    // 3. Congestion-Aware Adaptive Minimal & Escape Routing Advisor DUT
    // -------------------------------------------------------------------------
    logic                      adv_hint_valid;
    noc_port_e                 adv_port_hint;
    noc_port_e                 adv_la_hint;
    noc_vn_e                   adv_rec_vc;
    noc_route_mode_e           adv_rec_mode;
    logic                      adv_esc_promo;
    logic                      adv_turn_legal;
    logic [NUM_PORTS-1:0]      adv_legal_mask;
    logic [NUM_PORTS-1:0][7:0] adv_port_pressure;
    logic [NUM_VCS-1:0][7:0]   adv_vn_pressure;
    logic [NUM_PORTS-1:0][31:0] adv_port_sel_cnt;
    logic [3:0]                adv_min_hops;
    logic [2:0]                adv_min_paths;
    logic [2:0]                adv_esc_reason;
    logic [31:0]               adv_decisions;
    logic [31:0]               adv_diversions;
    logic [31:0]               adv_esc_promos;
    logic [31:0]               adv_turn_blocks;
    logic [5:0][31:0]          adv_esc_hist;

    VX_noc_adaptive_advisor #(
        .MESH_X    (MESH_X),
        .MESH_Y    (MESH_Y),
        .NUM_VCS   (NUM_VCS),
        .NUM_PORTS (NUM_PORTS),
        .VC_DEPTH  (VC_DEPTH),
        .CREDIT_W  (CREDIT_W),
        .NUM_NODES (NUM_NODES)
    ) u_advisor (
        .clk                     (clk),
        .reset                   (reset),
        .qos_cfg                 (sym_qos_cfg),
        .req_valid               (sym_adv_req_valid),
        .cur_coord               (sym_adv_cur),
        .dst_coord               (sym_adv_dst),
        .in_port                 (sym_adv_in_port),
        .in_vn                   (sym_adv_in_vn),
        .pkt_wait_age            (sym_adv_wait_age),
        .port_credits_in         (sym_adv_credits),
        .vc_busy_in              (sym_adv_vc_busy),
        .port_starving_in        (sym_adv_starving),
        .mesh_hotspot_in         (sym_adv_hotspot),
        .deadlock_alert_in       (sym_adv_deadlock_alert),
        .adaptive_en             (sym_adv_adaptive_en),
        .adaptive_hyst_margin    (sym_adv_hyst_margin),
        .hint_valid              (adv_hint_valid),
        .adaptive_port_hint      (adv_port_hint),
        .lookahead_port_hint_out (adv_la_hint),
        .recommended_vc_out      (adv_rec_vc),
        .recommended_mode_out    (adv_rec_mode),
        .escape_promote_out      (adv_esc_promo),
        .xy_turn_legal_out       (adv_turn_legal),
        .legal_port_mask_out     (adv_legal_mask),
        .port_pressure_out       (adv_port_pressure),
        .vn_pressure_out         (adv_vn_pressure),
        .port_select_cnt_out     (adv_port_sel_cnt),
        .min_hops_rem_out        (adv_min_hops),
        .minimal_path_cnt_out    (adv_min_paths),
        .esc_reason_code_out     (adv_esc_reason),
        .adaptive_decisions_out  (adv_decisions),
        .adaptive_diversions_out (adv_diversions),
        .escape_promotions_out   (adv_esc_promos),
        .turn_blocks_out         (adv_turn_blocks),
        .esc_reason_hist_out     (adv_esc_hist)
    );

    // -------------------------------------------------------------------------
    // Shadow State Tracking Registered Outputs (for 1-cycle registered checks)
    // -------------------------------------------------------------------------
    logic            prev_rc_north_ill_q;
    logic [3:0]      prev_esc_cool_q;
    logic            prev_esc_en_q;
    logic [11:0]     prev_starve_limit_q;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0] prev_esc_elig_q;
    logic            prev_adv_valid_q;
    noc_coord_t      prev_adv_cur_q;
    noc_coord_t      prev_adv_dst_q;
    noc_port_e       prev_adv_in_port_q;
    noc_vn_e         prev_adv_in_vn_q;
    logic            prev_adv_dlock_q;
    logic [31:0]     prev_esc_promo_cnt_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            prev_rc_north_ill_q  <= 1'b0;
            prev_esc_cool_q      <= 4'd0;
            prev_esc_en_q        <= 1'b0;
            prev_starve_limit_q  <= 12'd0;
            prev_esc_elig_q      <= '0;
            prev_adv_valid_q     <= 1'b0;
            prev_adv_cur_q       <= '0;
            prev_adv_dst_q       <= '0;
            prev_adv_in_port_q   <= PORT_LOCAL;
            prev_adv_in_vn_q     <= VN_REQ;
            prev_adv_dlock_q     <= 1'b0;
            prev_esc_promo_cnt_q <= 32'd0;
        end else begin
            prev_rc_north_ill_q <= rc_north_valid[1] &&
                                   noc_flit_is_head(rc_north_flits[1].hdr.flit_type) &&
                                   !rc_north_tok[1];
            prev_esc_en_q        <= sym_escape_en;
            prev_starve_limit_q  <= (sym_starve_limit != 12'd0) ? sym_starve_limit : 12'd256;
            for (int p = 0; p < NUM_PORTS; ++p) begin
                for (int v = 0; v < NUM_VCS; ++v) begin
                    prev_esc_elig_q[p][v] <= sym_esc_vc_valid[p][v] && sym_esc_vc_busy[p][v] &&
                                             !sym_esc_vc_in_esc[p][v] && !sym_esc_vc_mcast[p][v];
                end
            end
            if (|esc_promote_out) begin
                prev_esc_cool_q <= 4'(ESC_COOLDOWN);
            end else if (prev_esc_cool_q != 4'd0) begin
                prev_esc_cool_q <= prev_esc_cool_q - 4'd1;
            end
            prev_adv_valid_q     <= sym_adv_req_valid;
            prev_adv_cur_q       <= sym_adv_cur;
            prev_adv_dst_q       <= sym_adv_dst;
            prev_adv_in_port_q   <= sym_adv_in_port;
            prev_adv_in_vn_q     <= sym_adv_in_vn;
            prev_adv_dlock_q     <= sym_adv_deadlock_alert;
            prev_esc_promo_cnt_q <= esc_promo_cnt;
        end
    end

    assign formal_ok_out = (&rc_local_tok) && (&rc_west_tok) && rc_north_tok[0] &&
                           (&rc_corner_tok) && (!adv_hint_valid || adv_turn_legal);

    // -------------------------------------------------------------------------
    // Formal Assumptions, Assertions & Reachability Covers
    // -------------------------------------------------------------------------
`ifdef FORMAL
    reg [7:0] f_cyc_q;
    initial f_cyc_q = 8'd0;

    always_comb begin
        assume (reset == (f_cyc_q < 8'd2));

        // Valid coordinates inside 4x4 mesh and valid VN/Port encodings
        for (int v = 0; v < NUM_VCS; ++v) begin
            assume (ref_coord_in_mesh(sym_hdr_local[v].dst));
            assume (int'(sym_hdr_local[v].vn) < NUM_VCS);
        end
        assume (sym_hdr_local[0].route_mode == ROUTE_XY);
        assume (!sym_hdr_local[0].mcast_en);
        assume (sym_hdr_local[0].vn != VN_ESC);
        assume (!sym_esc_promote_in[0]);

        assume (sym_hdr_local[2].route_mode == ROUTE_MCAST_XY);
        assume (sym_hdr_local[2].mcast_en);
        assume (sym_hdr_local[2].vn != VN_ESC);
        assume (!sym_esc_promote_in[2]);

        assume (sym_hdr_local[4].vn == VN_ESC);
        assume (sym_hdr_local[4].route_mode == ROUTE_YX_ESC);
        assume (!sym_hdr_local[4].mcast_en);

        // Unicast arriving from West along X has not yet overshot dst.x
        assume (ref_coord_in_mesh(sym_hdr_west.dst));
        assume (int'(sym_hdr_west.dst.x) >= ROUTER_X);
        assume (int'(sym_hdr_west.vn) < NUM_VCS);
        assume (sym_hdr_west.route_mode == ROUTE_XY);
        assume (!sym_hdr_west.mcast_en);

        // Legal XY packet arriving from North has completed X routing (dst.x == ROUTER_X)
        assume (ref_coord_in_mesh(sym_hdr_north_legal.dst));
        assume (int'(sym_hdr_north_legal.dst.x) == ROUTER_X);
        assume (int'(sym_hdr_north_legal.dst.y) >= ROUTER_Y);
        assume (int'(sym_hdr_north_legal.vn) < NUM_VCS);
        assume (sym_hdr_north_legal.route_mode == ROUTE_XY);
        assume (!sym_hdr_north_legal.mcast_en);
        assume (sym_hdr_north_legal.vn != VN_ESC);
        assume (!sym_esc_promote_in[0]);

        // Raw North channel tests turn-error detection on arbitrary dst
        assume (ref_coord_in_mesh(sym_hdr_north_raw.dst));
        assume (int'(sym_hdr_north_raw.vn) < NUM_VCS);
        assume (sym_hdr_north_raw.route_mode == ROUTE_XY);
        assume (!sym_hdr_north_raw.mcast_en);
        assume (sym_hdr_north_raw.vn != VN_ESC);
        assume (!sym_esc_promote_in[1]);

        // Corner router (0,0)
        assume (ref_coord_in_mesh(sym_hdr_corner.dst));
        assume (int'(sym_hdr_corner.vn) < NUM_VCS);
        assume (sym_hdr_corner.route_mode == ROUTE_XY);
        assume (!sym_hdr_corner.mcast_en);

        // Adaptive advisor valid mesh coordinates & port/VN encodings
        assume (ref_coord_in_mesh(sym_adv_cur));
        assume (ref_coord_in_mesh(sym_adv_dst));
        assume (int'(sym_adv_in_port) < NUM_PORTS);
        assume (int'(sym_adv_in_vn) < NUM_VCS);
        // If arriving at advisor from Y in normal VN, upstream XY guarantees dst.x == cur.x
        if (((sym_adv_in_port == PORT_NORTH) || (sym_adv_in_port == PORT_SOUTH)) &&
            (sym_adv_in_vn != VN_ESC) && !sym_adv_deadlock_alert) begin
            assume (sym_adv_dst.x == sym_adv_cur.x);
        end
        if (sym_adv_in_port == PORT_NORTH) begin
            assume (sym_adv_dst.y >= sym_adv_cur.y);
        end else if (sym_adv_in_port == PORT_SOUTH) begin
            assume (sym_adv_dst.y <= sym_adv_cur.y);
        end else if (sym_adv_in_port == PORT_WEST) begin
            assume (sym_adv_dst.x >= sym_adv_cur.x);
        end else if (sym_adv_in_port == PORT_EAST) begin
            assume (sym_adv_dst.x <= sym_adv_cur.x);
        end
    end

    always @(posedge clk) begin
        f_cyc_q <= f_cyc_q + 8'd1;

        if (!reset && (f_cyc_q >= 8'd2)) begin
            // --- 1. Port Range, No Ingress Loopback, XY Turn Legality & Convergence ---
            assert (int'(rc_local_info[0].out_port) < NUM_PORTS);
            assert (rc_local_tok[0]);
            assert (ref_xy_turn_legal(PORT_LOCAL, rc_local_info[0].out_port));
            assert (rc_local_info[0].is_local == (sym_hdr_local[0].dst == CENTER_COORD));
            if (sym_hdr_local[0].dst != CENTER_COORD) begin
                assert (rc_local_info[0].out_port != PORT_LOCAL);
                assert (ref_manhattan(rc_local_info[0].next_hop, sym_hdr_local[0].dst) <
                        ref_manhattan(CENTER_COORD, sym_hdr_local[0].dst));
                assert (rc_local_info[0].next_hop == ref_step_coord(CENTER_COORD, rc_local_info[0].out_port));
            end

            // West ingress (X -> X/Y/LOCAL)
            assert (int'(rc_west_info[0].out_port) < NUM_PORTS);
            assert (rc_west_info[0].out_port != PORT_WEST);
            if (!rc_west_info[0].turn_is_escape) begin
                assert (rc_west_tok[0]);
                assert (ref_xy_turn_legal(PORT_WEST, rc_west_info[0].out_port));
            end else begin
                assert (rc_west_info[0].out_vc == VN_ESC);
                if (sym_hdr_west.dst.y == CENTER_COORD.y) begin
                    assert (ref_yx_turn_legal(PORT_WEST, rc_west_info[0].out_port));
                    assert (ref_xy_turn_legal(PORT_WEST, rc_west_info[0].out_port));
                end
            end
            if (sym_hdr_west.dst != CENTER_COORD) begin
                assert (rc_west_info[0].out_port != PORT_LOCAL);
                assert (ref_manhattan(rc_west_info[0].next_hop, sym_hdr_west.dst) <
                        ref_manhattan(CENTER_COORD, sym_hdr_west.dst));
            end

            // North ingress (legal XY: never emits Y->X turn, never loops back to PORT_NORTH)
            assert (int'(rc_north_info[0].out_port) < NUM_PORTS);
            assert (rc_north_tok[0]);
            assert (ref_xy_turn_legal(PORT_NORTH, rc_north_info[0].out_port));
            assert (rc_north_info[0].out_port != PORT_NORTH);
            assert ((rc_north_info[0].out_port == PORT_SOUTH) || (rc_north_info[0].out_port == PORT_LOCAL));
            if (sym_hdr_north_legal.dst != CENTER_COORD) begin
                assert (ref_manhattan(rc_north_info[0].next_hop, sym_hdr_north_legal.dst) <
                        ref_manhattan(CENTER_COORD, sym_hdr_north_legal.dst));
            end

            // North ingress raw channel: illegal Y->X turn is caught and latched
            if (sym_hdr_north_raw.dst.x != CENTER_COORD.x) begin
                assert (!rc_north_tok[1]);
                assert (!ref_xy_turn_legal(PORT_NORTH, rc_north_info[1].out_port));
            end
            if (prev_rc_north_ill_q) begin
                assert (rc_north_terr[1]);
            end

            // Escape VC from LOCAL obeys both XY and YX turn legality and converges
            if (sym_escape_en) begin
                assert (rc_local_info[4].turn_is_escape);
                assert (rc_local_info[4].out_vc == VN_ESC);
                assert (ref_xy_turn_legal(PORT_LOCAL, rc_local_info[4].out_port));
                assert (ref_yx_turn_legal(PORT_LOCAL, rc_local_info[4].out_port));
                if (sym_hdr_local[4].dst != CENTER_COORD) begin
                    assert (ref_manhattan(rc_local_info[4].next_hop, sym_hdr_local[4].dst) <
                            ref_manhattan(CENTER_COORD, sym_hdr_local[4].dst));
                end
            end

            // Corner (0,0) perimeter clamping
            assert (rc_corner_info[0].out_port != PORT_NORTH);
            assert (rc_corner_info[0].out_port != PORT_WEST);
            assert (int'(rc_corner_info[0].out_port) < NUM_PORTS);

            // --- 2. Multicast Child Masks: Disjoint Subsets of Input Mask ---
            begin
                logic [NOC_MAX_NODES-1:0] m_union;
                logic [NOC_MAX_NODES-1:0] m_port [NUM_PORTS];
                m_union = '0;
                for (int p = 0; p < NUM_PORTS; ++p) begin
                    m_port[p] = noc_mcast_child_mask(
                        CENTER_COORD, sym_hdr_local[2].mcast_mask, noc_port_e'(p), MESH_X, MESH_Y);
                    assert ((m_port[p] & ~sym_hdr_local[2].mcast_mask) == '0);
                    assert ((m_union & m_port[p]) == '0);
                    m_union = m_union | m_port[p];
                    if ($countones(rc_local_info[2].mcast_port_mask) > 1) begin
                        assert (rc_local_info[2].mcast_port_mask[p] == (|m_port[p]));
                    end
                end
                assert (m_union == sym_hdr_local[2].mcast_mask);
                if ($countones(rc_local_info[2].mcast_port_mask) > 1) begin
                    assert ((rc_local_cmask[2] & ~sym_hdr_local[2].mcast_mask) == '0);
                end
            end

            // --- 3. Escape VC Controller Mutual Exclusion & Rate-Limiting ---
            assert ($countones(esc_promote_out) <= 1);
            assert (esc_promo_cnt >= prev_esc_promo_cnt_q);
            if (|esc_promote_out) begin
                assert (prev_esc_en_q);
                assert (prev_esc_cool_q == 4'd0);
                for (int p = 0; p < NUM_PORTS; ++p) begin
                    for (int v = 0; v < NUM_VCS; ++v) begin
                        if (esc_promote_out[p][v]) begin
                            assert (prev_esc_elig_q[p][v]);
                            assert (esc_max_age >= prev_starve_limit_q);
                        end
                    end
                end
            end

            // --- 4. Adaptive Advisor Turn Legality, Convergence & Escape Promotion ---
            if (adv_hint_valid) begin
                assert (int'(adv_port_hint) < NUM_PORTS);
                assert (int'(adv_rec_vc) < NUM_VCS);
                if (prev_adv_cur_q != prev_adv_dst_q) begin
                    assert (adv_port_hint != PORT_LOCAL);
                    assert (ref_manhattan(ref_step_coord(prev_adv_cur_q, adv_port_hint), prev_adv_dst_q) <
                            ref_manhattan(prev_adv_cur_q, prev_adv_dst_q));
                    if (prev_adv_dlock_q) begin
                        assert (adv_esc_promo);
                        assert (adv_rec_vc == VN_ESC);
                        assert (adv_rec_mode == ROUTE_YX_ESC);
                    end
                end else begin
                    assert (adv_port_hint == PORT_LOCAL);
                end
                if ((adv_rec_mode != ROUTE_YX_ESC) && adv_turn_legal) begin
                    assert (ref_xy_turn_legal(prev_adv_in_port_q, adv_port_hint));
                end
            end

            // --- 5. Reachability Covers (>= 8 required) ---
            cover (rc_local_valid[0] && (rc_local_info[0].out_port == PORT_NORTH));
            cover (rc_local_valid[0] && (rc_local_info[0].out_port == PORT_EAST));
            cover (rc_local_valid[0] && (rc_local_info[0].out_port == PORT_SOUTH));
            cover (rc_local_valid[0] && (rc_local_info[0].out_port == PORT_WEST));
            cover (rc_local_valid[0] && (rc_local_info[0].out_port == PORT_LOCAL));
            cover (rc_west_valid[0] && (rc_west_info[0].out_port == PORT_SOUTH) && rc_west_tok[0]);
            cover (rc_north_valid[0] && (rc_north_info[0].out_port == PORT_SOUTH) && rc_north_tok[0]);
            cover (rc_north_valid[1] && !rc_north_tok[1] && rc_north_terr[1]);
            cover (|esc_promote_out);
            cover (adv_hint_valid && (adv_diversions > 32'd0));
            cover (adv_hint_valid && adv_esc_promo && (adv_rec_vc == VN_ESC));
            cover (rc_local_valid[2] && ($countones(rc_local_info[2].mcast_port_mask) >= 2) && (|rc_local_cmask[2]));
        end
    end
`endif

endmodule
