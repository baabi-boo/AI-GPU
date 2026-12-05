// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Dimension-order route computation unit: computes XY unicast, YX escape-VC,
// and multicast XY tree routes with turn legality verification, mesh perimeter
// clamping, lookahead hop calculation, and virtual-network channel isolation.
module VX_noc_route_comp #(
    parameter int MESH_X    = VX_noc_pkg::NOC_ARCH_MESH_X,
    parameter int MESH_Y    = VX_noc_pkg::NOC_ARCH_MESH_Y,
    parameter int ROUTER_X  = 0,
    parameter int ROUTER_Y  = 0,
    parameter int NUM_VCS   = VX_noc_pkg::NOC_NUM_VCS,
    parameter int NUM_PORTS = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int PORT_ID   = 0
) (
    input  logic                                               clk,
    input  logic                                               reset,
    input  logic                                               escape_en,

    // Per-VC head flits and route request strobes
    input  logic [NUM_VCS-1:0]                                 vc_valid,
    input  logic [NUM_VCS-1:0]                                 vc_need_route,
    input  VX_noc_pkg::noc_flit_t [NUM_VCS-1:0]                head_flit,
    input  logic [NUM_VCS-1:0]                                 esc_promote_en,

    // Computed route metadata per input VC
    output VX_noc_pkg::noc_route_info_t [NUM_VCS-1:0]          route_info,
    output logic [NUM_VCS-1:0]                                 route_valid,
    output logic [NUM_VCS-1:0]                                 turn_illegal_err,
    output logic [NUM_VCS-1:0]                                 turn_legal_ok,
    output logic [NUM_VCS-1:0][VX_noc_pkg::NOC_COORD_W:0]      manhattan_dist,
    output VX_noc_pkg::noc_port_e [NUM_VCS-1:0]                lookahead_next_port,
    output logic [NUM_VCS-1:0][VX_noc_pkg::NOC_MAX_NODES-1:0]  mcast_child_mask_dbg,
    output logic [31:0]                                        routes_computed_out,
    output logic [31:0]                                        esc_routes_computed_out,
    output logic [31:0]                                        mcast_routes_computed_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(MESH_X >= 1, ("MESH_X must be >= 1"))
    `STATIC_ASSERT(MESH_Y >= 1, ("MESH_Y must be >= 1"))
    `STATIC_ASSERT(ROUTER_X >= 0 && ROUTER_X < MESH_X, ("ROUTER_X out of bounds"))
    `STATIC_ASSERT(ROUTER_Y >= 0 && ROUTER_Y < MESH_Y, ("ROUTER_Y out of bounds"))
    `STATIC_ASSERT(NUM_VCS >= 1, ("NUM_VCS must be >= 1"))
    `STATIC_ASSERT(NUM_PORTS == NOC_NUM_PORTS, ("NUM_PORTS must equal NOC_NUM_PORTS"))

    localparam noc_coord_t CUR_COORD = '{
        x: NOC_COORD_W'(ROUTER_X),
        y: NOC_COORD_W'(ROUTER_Y)
    };
    localparam noc_port_e IN_PORT_E = noc_port_e'(PORT_ID);

    logic [NUM_VCS-1:0] turn_err_r;
    logic [NUM_VCS-1:0] comb_turn_legal;
    logic [NUM_VCS-1:0] comb_is_mcast;
    logic [NUM_VCS-1:0] comb_is_esc;
    logic [31:0]        routes_cnt_r;
    logic [31:0]        esc_routes_cnt_r;
    logic [31:0]        mcast_routes_cnt_r;

    // Helper: check XY or YX turn legality from input port to output port
    function automatic logic check_turn_legal(
        input noc_port_e       in_p,
        input noc_port_e       out_p,
        input noc_route_mode_e mode
    );
        logic in_x;
        logic out_y;
        if ((in_p == PORT_LOCAL) || (out_p == PORT_LOCAL)) begin
            return 1'b1;
        end else if (in_p == out_p) begin
            // 180-degree U-turn on same physical link is prohibited in dimension-order mesh
            return 1'b0;
        end else if (mode == ROUTE_YX_ESC) begin
            in_x  = (in_p == PORT_EAST) || (in_p == PORT_WEST);
            out_y = (out_p == PORT_NORTH) || (out_p == PORT_SOUTH);
            return !(in_x && out_y);
        end else begin
            return noc_xy_turn_legal(in_p, out_p);
        end
    endfunction

    // Helper: clamp out-of-bounds mesh perimeter hops safely back to LOCAL
    function automatic noc_port_e clamp_perimeter_port(
        input noc_port_e p
    );
        if ((p == PORT_NORTH) && (ROUTER_Y == 0)) begin
            return PORT_LOCAL;
        end else if ((p == PORT_SOUTH) && (ROUTER_Y == (MESH_Y - 1))) begin
            return PORT_LOCAL;
        end else if ((p == PORT_WEST) && (ROUTER_X == 0)) begin
            return PORT_LOCAL;
        end else if ((p == PORT_EAST) && (ROUTER_X == (MESH_X - 1))) begin
            return PORT_LOCAL;
        end else begin
            return p;
        end
    endfunction

    always_comb begin
        for (int v = 0; v < NUM_VCS; ++v) begin
            noc_vn_e                  in_vn;
            noc_route_mode_e          in_rmode;
            noc_coord_t               in_dst;
            logic                     in_mcast_en;
            logic [NOC_MAX_NODES-1:0] in_mcast_mask;

            noc_route_mode_e          eff_mode;
            noc_port_e                raw_port;
            noc_port_e                next_port;
            noc_vn_e                  next_vc;
            logic [NUM_PORTS-1:0]     raw_pmask;
            logic [NUM_PORTS-1:0]     pmask;
            logic                     is_mcast;
            logic                     use_esc;
            logic                     legal_turn;
            logic                     hdr_is_valid_vn;
            noc_coord_t               hop_coord;
            noc_port_e                la_port;
            logic [NOC_MAX_NODES-1:0] child_mask;
            logic [NOC_COORD_W-1:0]   dx;
            logic [NOC_COORD_W-1:0]   dy;

            in_vn           = head_flit[v].hdr.vn;
            in_rmode        = head_flit[v].hdr.route_mode;
            in_dst          = head_flit[v].hdr.dst;
            in_mcast_en     = head_flit[v].hdr.mcast_en;
            in_mcast_mask   = head_flit[v].hdr.mcast_mask;

            hdr_is_valid_vn = (int'(in_vn) < NUM_VCS);
            use_esc         = escape_en && ((in_vn == VN_ESC) || esc_promote_en[v] || (in_rmode == ROUTE_YX_ESC));
            raw_port        = PORT_LOCAL;
            raw_pmask       = '0;
            pmask           = '0;
            is_mcast        = 1'b0;

            if (use_esc) begin
                // Packets arriving along X (WEST/EAST) cannot perform Y-first turns onto N/S
                // when YX-legal checking applies; finish X first via deterministic XY (X->Y is legal).
                eff_mode = ((IN_PORT_E == PORT_WEST) || (IN_PORT_E == PORT_EAST)) ? ROUTE_XY : ROUTE_YX_ESC;
            end else if (in_mcast_en && (in_rmode == ROUTE_MCAST_XY)) begin
                eff_mode = ROUTE_MCAST_XY;
            end else begin
                eff_mode = ROUTE_XY;
            end

            if (eff_mode == ROUTE_MCAST_XY) begin
                raw_pmask = noc_mcast_port_mask(CUR_COORD, in_mcast_mask, MESH_X, MESH_Y);
                pmask     = raw_pmask;
                if ((ROUTER_Y == 0) && pmask[PORT_NORTH]) begin
                    pmask[PORT_NORTH] = 1'b0;
                    pmask[PORT_LOCAL] = 1'b1;
                end
                if ((ROUTER_Y == (MESH_Y - 1)) && pmask[PORT_SOUTH]) begin
                    pmask[PORT_SOUTH] = 1'b0;
                    pmask[PORT_LOCAL] = 1'b1;
                end
                if ((ROUTER_X == 0) && pmask[PORT_WEST]) begin
                    pmask[PORT_WEST]  = 1'b0;
                    pmask[PORT_LOCAL] = 1'b1;
                end
                if ((ROUTER_X == (MESH_X - 1)) && pmask[PORT_EAST]) begin
                    pmask[PORT_EAST]  = 1'b0;
                    pmask[PORT_LOCAL] = 1'b1;
                end

                is_mcast = ($countones(pmask) > 1);
                if (pmask[PORT_LOCAL]) begin
                    next_port = PORT_LOCAL;
                end else if (pmask[PORT_NORTH]) begin
                    next_port = PORT_NORTH;
                end else if (pmask[PORT_EAST]) begin
                    next_port = PORT_EAST;
                end else if (pmask[PORT_SOUTH]) begin
                    next_port = PORT_SOUTH;
                end else if (pmask[PORT_WEST]) begin
                    next_port = PORT_WEST;
                end else begin
                    raw_port         = noc_xy_next_port(CUR_COORD, in_dst, ROUTE_XY);
                    next_port        = clamp_perimeter_port(raw_port);
                    pmask            = '0;
                    pmask[next_port] = 1'b1;
                end
            end else begin
                raw_port         = noc_xy_next_port(CUR_COORD, in_dst, eff_mode);
                next_port        = clamp_perimeter_port(raw_port);
                pmask            = '0;
                pmask[next_port] = 1'b1;
                is_mcast         = 1'b0;
            end

            if (use_esc) begin
                next_vc = VN_ESC;
            end else if (hdr_is_valid_vn && (in_vn != VN_ESC)) begin
                next_vc = in_vn;
            end else begin
                next_vc = VN_REQ;
            end

            legal_turn = check_turn_legal(IN_PORT_E, next_port, eff_mode);
            hop_coord  = noc_xy_next_coord(CUR_COORD, next_port);
            la_port    = (next_port == PORT_LOCAL)
                         ? PORT_LOCAL
                         : noc_xy_next_port(hop_coord, in_dst, eff_mode);

            child_mask = is_mcast
                         ? noc_mcast_child_mask(CUR_COORD, in_mcast_mask, next_port, MESH_X, MESH_Y)
                         : '0;

            dx = (int'(in_dst.x) >= ROUTER_X) ? (in_dst.x - CUR_COORD.x) : (CUR_COORD.x - in_dst.x);
            dy = (int'(in_dst.y) >= ROUTER_Y) ? (in_dst.y - CUR_COORD.y) : (CUR_COORD.y - in_dst.y);

            route_info[v].out_port        = next_port;
            route_info[v].out_vc          = next_vc;
            route_info[v].turn_is_escape  = use_esc;
            route_info[v].is_local        = (next_port == PORT_LOCAL);
            route_info[v].mcast_port_mask = pmask;
            route_info[v].next_hop        = hop_coord;

            route_valid[v]          = vc_valid[v] && vc_need_route[v] && hdr_is_valid_vn;
            comb_turn_legal[v]      = legal_turn;
            comb_is_mcast[v]        = is_mcast;
            comb_is_esc[v]          = use_esc;
            turn_legal_ok[v]        = legal_turn;
            turn_illegal_err[v]     = turn_err_r[v];
            manhattan_dist[v]       = {1'b0, dx} + {1'b0, dy};
            lookahead_next_port[v]  = la_port;
            mcast_child_mask_dbg[v] = child_mask;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            turn_err_r         <= '0;
            routes_cnt_r       <= 32'd0;
            esc_routes_cnt_r   <= 32'd0;
            mcast_routes_cnt_r <= 32'd0;
        end else begin
            logic [31:0] routes_inc;
            logic [31:0] esc_inc;
            logic [31:0] mcast_inc;
            routes_inc = 32'd0;
            esc_inc    = 32'd0;
            mcast_inc  = 32'd0;
            for (int v = 0; v < NUM_VCS; ++v) begin
                if (route_valid[v] && noc_flit_is_head(head_flit[v].hdr.flit_type)) begin
                    routes_inc = routes_inc + 32'd1;
                    if (comb_is_esc[v]) begin
                        esc_inc = esc_inc + 32'd1;
                    end
                    if (comb_is_mcast[v]) begin
                        mcast_inc = mcast_inc + 32'd1;
                    end
                    if (!comb_turn_legal[v]) begin
                        turn_err_r[v] <= 1'b1;
                    end
                end
            end
            routes_cnt_r       <= routes_cnt_r + routes_inc;
            esc_routes_cnt_r   <= esc_routes_cnt_r + esc_inc;
            mcast_routes_cnt_r <= mcast_routes_cnt_r + mcast_inc;
        end
    end

    assign routes_computed_out       = routes_cnt_r;
    assign esc_routes_computed_out   = esc_routes_cnt_r;
    assign mcast_routes_computed_out = mcast_routes_cnt_r;

`ifdef SIMULATION
    for (genvar gv = 0; gv < NUM_VCS; ++gv) begin : g_route_chk
        `RUNTIME_ASSERT(
            !(route_valid[gv] && noc_flit_is_head(head_flit[gv].hdr.flit_type) && !comb_turn_legal[gv]),
            ("VX_noc_route_comp[port=%0d,vc=%0d]: illegal turn detected to port %0d",
             PORT_ID, gv, route_info[gv].out_port)
        )
    end
`endif

endmodule
