// SPDX-License-Identifier: Apache-2.0
`ifndef VX_NOC_PKG_SV
`define VX_NOC_PKG_SV

package VX_noc_pkg;

    // -------------------------------------------------------------------------
    // 2D Mesh NoC Architectural & Parameterization Constants
    // -------------------------------------------------------------------------
    localparam int NOC_ARCH_MESH_X     = 2;
    localparam int NOC_ARCH_MESH_Y     = 4;
    localparam int NOC_ARCH_NUM_NODES  = NOC_ARCH_MESH_X * NOC_ARCH_MESH_Y;

    localparam int NOC_DUAL_MESH_X     = 4;
    localparam int NOC_DUAL_MESH_Y     = 4;
    localparam int NOC_DUAL_NUM_NODES  = NOC_DUAL_MESH_X * NOC_DUAL_MESH_Y;

    localparam int NOC_COORD_W         = 4;
    localparam int NOC_NODE_ID_W       = 5;
    localparam int NOC_MAX_NODES       = 16;

    localparam int NOC_NUM_VNS         = 4;
    localparam int NOC_NUM_VCS         = 5;
    localparam int NOC_VC_ID_W         = 3;

    localparam int NOC_NUM_PORTS       = 5;
    localparam int NOC_PORT_ID_W       = 3;

    localparam int NOC_FLIT_BYTES      = 64;
    localparam int NOC_FLIT_DATA_W     = 512;
    localparam int NOC_FLIT_ECC_W      = 8;
    localparam int NOC_HDR_ECC_W       = 8;

    localparam int NOC_CREDIT_DEPTH    = 16;
    localparam int NOC_CREDIT_CNT_W    = 5;
    localparam int NOC_PIPELINE_STAGES = 2;

    localparam int NOC_PKT_ID_W        = 8;
    localparam int NOC_SEQ_W           = 4;
    localparam int NOC_COH_OP_W        = 5;

    // Hsiao(72,64) SECDED check matrix for 64-bit flit words and header protection
    localparam logic [7:0][63:0] NOC_HSIAO_P_MATRIX = '{
        64'h48ED_348D_221A_4420,
        64'hA4DA_AA4A_9115_2210,
        64'h92B6_5926_488C_9108,
        64'h7171_C711_C443_8884,
        64'h0F0F_C0F0_3C20_7842,
        64'hFF00_3FF0_03E0_07C1,
        64'hFF00_000F_FFE0_003F,
        64'hFF00_0000_001F_FFFF
    };

    // -------------------------------------------------------------------------
    // Virtual Network, Port, QoS, Flit Type, and Routing Enumerations
    // -------------------------------------------------------------------------
    typedef enum logic [NOC_VC_ID_W-1:0] {
        VN_REQ = 3'd0,
        VN_SNP = 3'd1,
        VN_RSP = 3'd2,
        VN_DAT = 3'd3,
        VN_ESC = 3'd4
    } noc_vn_e;

    typedef enum logic [NOC_PORT_ID_W-1:0] {
        PORT_NORTH = 3'd0,
        PORT_EAST  = 3'd1,
        PORT_SOUTH = 3'd2,
        PORT_WEST  = 3'd3,
        PORT_LOCAL = 3'd4
    } noc_port_e;

    typedef enum logic [1:0] {
        QOS_LOW      = 2'd0,
        QOS_NORMAL   = 2'd1,
        QOS_HIGH     = 2'd2,
        QOS_CRITICAL = 2'd3
    } noc_qos_e;

    typedef enum logic [1:0] {
        FLIT_HEAD      = 2'd0,
        FLIT_BODY      = 2'd1,
        FLIT_TAIL      = 2'd2,
        FLIT_HEAD_TAIL = 2'd3
    } noc_flit_type_e;

    typedef enum logic [1:0] {
        ROUTE_XY       = 2'd0,
        ROUTE_YX_ESC   = 2'd1,
        ROUTE_MCAST_XY = 2'd2
    } noc_route_mode_e;

    // -------------------------------------------------------------------------
    // Packed Flit, Routing, QoS, Watchdog, and Telemetry Structs
    // -------------------------------------------------------------------------
    typedef struct packed {
        logic [NOC_COORD_W-1:0] x;
        logic [NOC_COORD_W-1:0] y;
    } noc_coord_t;

    typedef struct packed {
        noc_flit_type_e           flit_type;
        noc_vn_e                  vn;
        noc_qos_e                 qos;
        noc_route_mode_e          route_mode;
        logic                     die_id;
        noc_coord_t               src;
        noc_coord_t               dst;
        logic [NOC_PKT_ID_W-1:0]  pkt_id;
        logic [NOC_SEQ_W-1:0]     seq_num;
        logic                     mcast_en;
        logic [NOC_MAX_NODES-1:0] mcast_mask;
        logic [NOC_COH_OP_W-1:0]  coh_op;
        logic                     poison;
        logic [NOC_HDR_ECC_W-1:0] hdr_ecc;
    } noc_flit_hdr_t;

    typedef struct packed {
        logic                       valid;
        noc_flit_hdr_t              hdr;
        logic [NOC_FLIT_DATA_W-1:0] payload;
        logic [NOC_FLIT_ECC_W-1:0]  data_ecc;
    } noc_flit_t;

    typedef struct packed {
        noc_port_e                out_port;
        noc_vn_e                  out_vc;
        logic                     turn_is_escape;
        logic                     is_local;
        logic [NOC_NUM_PORTS-1:0] mcast_port_mask;
        noc_coord_t               next_hop;
    } noc_route_info_t;

    typedef struct packed {
        logic [3:0][3:0] weight;
        logic [7:0]      age_boost_thresh;
        logic [11:0]     starvation_limit;
        logic            strict_critical_en;
    } noc_qos_cfg_t;

    typedef struct packed {
        logic [31:0] flits_injected;
        logic [31:0] flits_ejected;
        logic [31:0] flits_routed;
        logic [31:0] credit_stalls;
        logic [31:0] vc_alloc_conflicts;
        logic [31:0] sw_alloc_conflicts;
        logic [31:0] mcast_forks;
        logic [31:0] ecc_ce_count;
        logic [31:0] ecc_ue_count;
        logic [31:0] watchdog_trips;
    } noc_perf_cnt_t;

    // -------------------------------------------------------------------------
    // Coordinate, Routing, Multicast, and SECDED Helper Functions
    // -------------------------------------------------------------------------
    function automatic logic [NOC_NODE_ID_W-1:0] noc_coord_to_node_id(
        input noc_coord_t coord,
        input int         mesh_x
    );
        logic [31:0] linear_idx;
        logic        unused_zero;
        linear_idx  = ({28'd0, coord.y} * 32'(mesh_x)) + {28'd0, coord.x};
        unused_zero = &{1'b0, linear_idx[31:NOC_NODE_ID_W]};
        return unused_zero ? '0 : linear_idx[NOC_NODE_ID_W-1:0];
    endfunction

    function automatic noc_coord_t noc_node_id_to_coord(
        input logic [NOC_NODE_ID_W-1:0] node_id,
        input int                       mesh_x
    );
        noc_coord_t c;
        int unsigned id_u;
        int unsigned mx_u;
        id_u = int'(node_id);
        mx_u = (mesh_x > 0) ? mesh_x : 1;
        c.x  = NOC_COORD_W'(id_u % mx_u);
        c.y  = NOC_COORD_W'(id_u / mx_u);
        return c;
    endfunction

    function automatic noc_port_e noc_xy_next_port(
        input noc_coord_t      cur_coord,
        input noc_coord_t      dst_coord,
        input noc_route_mode_e route_mode
    );
        if (route_mode == ROUTE_YX_ESC) begin
            if (dst_coord.y > cur_coord.y) begin
                return PORT_SOUTH;
            end else if (dst_coord.y < cur_coord.y) begin
                return PORT_NORTH;
            end else if (dst_coord.x > cur_coord.x) begin
                return PORT_EAST;
            end else if (dst_coord.x < cur_coord.x) begin
                return PORT_WEST;
            end else begin
                return PORT_LOCAL;
            end
        end else begin
            if (dst_coord.x > cur_coord.x) begin
                return PORT_EAST;
            end else if (dst_coord.x < cur_coord.x) begin
                return PORT_WEST;
            end else if (dst_coord.y > cur_coord.y) begin
                return PORT_SOUTH;
            end else if (dst_coord.y < cur_coord.y) begin
                return PORT_NORTH;
            end else begin
                return PORT_LOCAL;
            end
        end
    endfunction

    function automatic noc_coord_t noc_xy_next_coord(
        input noc_coord_t cur_coord,
        input noc_port_e  port
    );
        noc_coord_t nxt;
        nxt = cur_coord;
        case (port)
            PORT_NORTH: nxt.y = cur_coord.y - 4'd1;
            PORT_SOUTH: nxt.y = cur_coord.y + 4'd1;
            PORT_EAST:  nxt.x = cur_coord.x + 4'd1;
            PORT_WEST:  nxt.x = cur_coord.x - 4'd1;
            default:    nxt   = cur_coord;
        endcase
        return nxt;
    endfunction

    function automatic logic noc_xy_turn_legal(
        input noc_port_e in_port,
        input noc_port_e out_port
    );
        logic in_is_y;
        logic out_is_x;
        // Packets arriving from North/South have stepped along Y, so turning
        // onto East/West would violate XY dimension-order routing.
        in_is_y  = (in_port == PORT_NORTH) || (in_port == PORT_SOUTH);
        out_is_x = (out_port == PORT_EAST) || (out_port == PORT_WEST);
        return !(in_is_y && out_is_x);
    endfunction

    function automatic logic [NOC_NUM_PORTS-1:0] noc_mcast_port_mask(
        input noc_coord_t               cur_coord,
        input logic [NOC_MAX_NODES-1:0] mcast_mask,
        input int                       mesh_x,
        input int                       mesh_y
    );
        logic [NOC_NUM_PORTS-1:0] pmask;
        noc_coord_t               tgt;
        pmask = '0;
        for (int idx = 0; idx < NOC_MAX_NODES; ++idx) begin
            if (mcast_mask[idx] && (idx < (mesh_x * mesh_y))) begin
                tgt = noc_node_id_to_coord(NOC_NODE_ID_W'(idx), mesh_x);
                if (tgt.x > cur_coord.x) begin
                    pmask[PORT_EAST] = 1'b1;
                end else if (tgt.x < cur_coord.x) begin
                    pmask[PORT_WEST] = 1'b1;
                end else if (tgt.y > cur_coord.y) begin
                    pmask[PORT_SOUTH] = 1'b1;
                end else if (tgt.y < cur_coord.y) begin
                    pmask[PORT_NORTH] = 1'b1;
                end else begin
                    pmask[PORT_LOCAL] = 1'b1;
                end
            end
        end
        return pmask;
    endfunction

    function automatic logic [NOC_MAX_NODES-1:0] noc_mcast_child_mask(
        input noc_coord_t               cur_coord,
        input logic [NOC_MAX_NODES-1:0] mcast_mask,
        input noc_port_e                out_port,
        input int                       mesh_x,
        input int                       mesh_y
    );
        logic [NOC_MAX_NODES-1:0] child_mask;
        noc_coord_t               tgt;
        child_mask = '0;
        for (int idx = 0; idx < NOC_MAX_NODES; ++idx) begin
            if (mcast_mask[idx] && (idx < (mesh_x * mesh_y))) begin
                tgt = noc_node_id_to_coord(NOC_NODE_ID_W'(idx), mesh_x);
                if (noc_xy_next_port(cur_coord, tgt, ROUTE_XY) == out_port) begin
                    child_mask[idx] = 1'b1;
                end
            end
        end
        return child_mask;
    endfunction

    function automatic logic [NOC_FLIT_ECC_W-1:0] noc_secded8_parity(
        input logic [63:0] data64
    );
        logic [NOC_FLIT_ECC_W-1:0] par;
        for (int p = 0; p < NOC_FLIT_ECC_W; ++p) begin
            par[p] = ^(data64 & NOC_HSIAO_P_MATRIX[p]);
        end
        return par;
    endfunction

    function automatic logic [NOC_FLIT_ECC_W-1:0] noc_secded8_syndrome(
        input logic [63:0]               data64,
        input logic [NOC_FLIT_ECC_W-1:0] stored_par
    );
        return stored_par ^ noc_secded8_parity(data64);
    endfunction

    function automatic logic [NOC_HDR_ECC_W-1:0] noc_hdr_ecc_calc(
        input noc_flit_hdr_t hdr
    );
        logic [63:0] folded;
        logic [68:0] raw_bits;
        logic        unused_zero;
        raw_bits    = hdr;
        unused_zero = &{1'b0, raw_bits[NOC_HDR_ECC_W-1:0]};
        folded      = {raw_bits[68:8], 3'b000};
        return unused_zero ? '0 : noc_secded8_parity(folded);
    endfunction

    function automatic logic noc_flit_is_head(
        input noc_flit_type_e ftype
    );
        return (ftype == FLIT_HEAD) || (ftype == FLIT_HEAD_TAIL);
    endfunction

    function automatic logic noc_flit_is_tail(
        input noc_flit_type_e ftype
    );
        return (ftype == FLIT_TAIL) || (ftype == FLIT_HEAD_TAIL);
    endfunction

    function automatic logic noc_arch_params_valid();
        return (NOC_ARCH_MESH_X == 2) &&
               (NOC_ARCH_MESH_Y == 4) &&
               (NOC_ARCH_NUM_NODES == 8) &&
               (NOC_DUAL_NUM_NODES == 16) &&
               (NOC_NUM_VNS == 4) &&
               (NOC_NUM_VCS == 5) &&
               (NOC_FLIT_BYTES == 64) &&
               (NOC_FLIT_DATA_W == 512) &&
               (NOC_CREDIT_DEPTH == 16) &&
               (NOC_CREDIT_CNT_W == 5) &&
               (NOC_PIPELINE_STAGES == 2);
    endfunction

endpackage

`endif // VX_NOC_PKG_SV
