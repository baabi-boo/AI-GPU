// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_coh_bridge #(
    parameter int MESH_X  = 2,
    parameter int MESH_Y  = 2,
    parameter int NODE_ID = 0
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              die_id,
    input  logic                              dual_die_en,
    // TX side: Coherence channels -> NoC flits
    input  VX_l2_moesi_pkg::l2_coh_req_t      tx_req_in,
    output logic                              tx_req_ready,
    input  VX_l2_moesi_pkg::l2_coh_snp_t      tx_snp_in,
    output logic                              tx_snp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t      tx_rsp_in,
    output logic                              tx_rsp_ready,
    output VX_noc_pkg::noc_flit_t             tx_req_flit_out,
    input  logic                              tx_req_flit_ready,
    output VX_noc_pkg::noc_flit_t             tx_snp_flit_out,
    input  logic                              tx_snp_flit_ready,
    output VX_noc_pkg::noc_flit_t             tx_rsp_flit_out,
    input  logic                              tx_rsp_flit_ready,
    output VX_noc_pkg::noc_flit_t             tx_dat_flit_out,
    input  logic                              tx_dat_flit_ready,
    // RX side: NoC flits -> Coherence channels
    input  VX_noc_pkg::noc_flit_t             rx_req_flit_in,
    output logic                              rx_req_flit_ready,
    input  VX_noc_pkg::noc_flit_t             rx_snp_flit_in,
    output logic                              rx_snp_flit_ready,
    input  VX_noc_pkg::noc_flit_t             rx_rsp_flit_in,
    output logic                              rx_rsp_flit_ready,
    input  VX_noc_pkg::noc_flit_t             rx_dat_flit_in,
    output logic                              rx_dat_flit_ready,
    output VX_l2_moesi_pkg::l2_coh_req_t      rx_req_out,
    input  logic                              rx_req_out_ready,
    output VX_l2_moesi_pkg::l2_coh_snp_t      rx_snp_out,
    input  logic                              rx_snp_out_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t      rx_rsp_out,
    input  logic                              rx_rsp_out_ready,
    // Diagnostics
    output logic [31:0]                       tx_pkt_cnt_out,
    output logic [31:0]                       rx_pkt_cnt_out,
    output logic                              proto_err_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int NUM_NODES = MESH_X * MESH_Y;

    `STATIC_ASSERT(MESH_X >= 1 && MESH_X <= 4, ("MESH_X must be in 1..4"))
    `STATIC_ASSERT(MESH_Y >= 1 && MESH_Y <= 4, ("MESH_Y must be in 1..4"))
    `STATIC_ASSERT(NUM_NODES <= NOC_MAX_NODES, ("MESH_X*MESH_Y exceeds NOC_MAX_NODES"))
    `STATIC_ASSERT(NODE_ID >= 0 && NODE_ID < NUM_NODES, ("NODE_ID out of range"))

    // -------------------------------------------------------------------------
    // Helpers: Node Coordinate Mapping & Response Data-Carrying Classification
    // -------------------------------------------------------------------------
    function automatic noc_coord_t node_to_coord(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic [NOC_NODE_ID_W-1:0] masked_id;
        masked_id = nid % NOC_NODE_ID_W'(NUM_NODES);
        return noc_node_id_to_coord(masked_id, MESH_X);
    endfunction

    function automatic logic rsp_has_data(
        input coh_rsp_op_e op
    );
        return (op == COH_RSP_DATA_S)    ||
               (op == COH_RSP_DATA_E)    ||
               (op == COH_RSP_DATA_O)    ||
               (op == COH_RSP_DATA_M)    ||
               (op == COH_RSP_SNP_HIT_M) ||
               (op == COH_RSP_SNP_HIT_O);
    endfunction

    function automatic logic req_has_wdata(
        input coh_req_op_e op
    );
        return (op == COH_REQ_PUTS)       ||
               (op == COH_REQ_PUTE)       ||
               (op == COH_REQ_PUTO)       ||
               (op == COH_REQ_PUTM)       ||
               (op == COH_REQ_ATOMIC)     ||
               (op == COH_REQ_TENSOR_RED);
    endfunction

    function automatic logic [L2_NODE_ID_W-1:0] slice_to_node(
        input logic [L2_SLICE_ID_W-1:0] slice_id
    );
        logic [L2_NODE_ID_W-1:0] ext_slice;
        ext_slice = {{(L2_NODE_ID_W-L2_SLICE_ID_W){1'b0}}, slice_id};
        return ext_slice % L2_NODE_ID_W'(NUM_NODES);
    endfunction

    // -------------------------------------------------------------------------
    // TX Channel 1: Coherence Request (l2_coh_req_t) -> VN_REQ (2-flit or 1-flit)
    // -------------------------------------------------------------------------
    // Flit 0 (HEAD / HEAD_TAIL) Payload [511:0] layout:
    //   [47:0]     = addr (48b)
    //   [52:48]    = src_node (5b)
    //   [53]       = src_die (1b)
    //   [58:54]    = op (5b)
    //   [62:59]    = amo_op (4b)
    //   [65:63]    = dtype (3b)
    //   [67:66]    = sector_mask (2b)
    //   [70:68]    = mig_part_id (3b)
    //   [72:71]    = qos (2b)
    //   [73]       = poison (1b)
    //   [81:74]    = txn_id (8b)
    //   [145:82]   = cmp_data (64b)
    //   [146]      = has_wdata (1b)
    //   [511:147]  = reserved zero (or upper metadata)
    // Flit 1 (TAIL, emitted when req_has_wdata(op)) Payload [511:0] layout:
    //   [511:0]    = wdata (512b)
    logic                     tx_req_state_tail_q;
    l2_coh_req_t              tx_req_hold_q;
    logic                     tx_req_needs_2flits;
    logic [L2_SLICE_ID_W-1:0] tx_req_home_slice;
    logic [L2_NODE_ID_W-1:0]  tx_req_dst_node;
    noc_coord_t               tx_req_src_coord;
    noc_coord_t               tx_req_dst_coord;
    noc_flit_t                tx_req_head_flit;
    noc_flit_t                tx_req_tail_flit;
    logic [L2_SLICE_ID_W-1:0] tx_req_hold_slice;
    noc_coord_t               tx_req_hold_src;
    noc_coord_t               tx_req_hold_dst;
    logic [63:0]              unused_tx_req_hold_cmp;
    logic [13:0]              unused_tx_req_hold_meta;

    assign unused_tx_req_hold_cmp  = tx_req_hold_q.cmp_data;
    assign unused_tx_req_hold_meta = {tx_req_hold_q.valid, tx_req_hold_q.src_die,
                                      tx_req_hold_q.amo_op, tx_req_hold_q.dtype,
                                      tx_req_hold_q.sector_mask, tx_req_hold_q.mig_part_id};
    `UNUSED_VAR (unused_tx_req_hold_cmp)
    `UNUSED_VAR (unused_tx_req_hold_meta)

    always_comb begin
        tx_req_needs_2flits = req_has_wdata(tx_req_in.op);
        tx_req_home_slice   = l2_hash_slice_id(tx_req_in.addr, dual_die_en);
        tx_req_dst_node     = slice_to_node(tx_req_home_slice);
        tx_req_src_coord    = node_to_coord(tx_req_in.src_node);
        tx_req_dst_coord    = node_to_coord(tx_req_dst_node);

        tx_req_head_flit               = '0;
        tx_req_head_flit.valid         = tx_req_in.valid && !tx_req_state_tail_q;
        tx_req_head_flit.hdr.flit_type = tx_req_needs_2flits ? FLIT_HEAD : FLIT_HEAD_TAIL;
        tx_req_head_flit.hdr.vn        = VN_REQ;
        tx_req_head_flit.hdr.qos       = noc_qos_e'(tx_req_in.qos);
        tx_req_head_flit.hdr.route_mode= ROUTE_XY;
        tx_req_head_flit.hdr.die_id    = die_id;
        tx_req_head_flit.hdr.src       = tx_req_src_coord;
        tx_req_head_flit.hdr.dst       = tx_req_dst_coord;
        tx_req_head_flit.hdr.pkt_id    = tx_req_in.txn_id;
        tx_req_head_flit.hdr.seq_num   = 4'd0;
        tx_req_head_flit.hdr.mcast_en  = 1'b0;
        tx_req_head_flit.hdr.mcast_mask= '0;
        tx_req_head_flit.hdr.coh_op    = tx_req_in.op;
        tx_req_head_flit.hdr.poison    = tx_req_in.poison;
        tx_req_head_flit.hdr.hdr_ecc   = noc_hdr_ecc_calc(tx_req_head_flit.hdr);

        tx_req_head_flit.payload[47:0]    = tx_req_in.addr;
        tx_req_head_flit.payload[52:48]   = tx_req_in.src_node;
        tx_req_head_flit.payload[53]      = tx_req_in.src_die;
        tx_req_head_flit.payload[58:54]   = tx_req_in.op;
        tx_req_head_flit.payload[62:59]   = tx_req_in.amo_op;
        tx_req_head_flit.payload[65:63]   = tx_req_in.dtype;
        tx_req_head_flit.payload[67:66]   = tx_req_in.sector_mask;
        tx_req_head_flit.payload[70:68]   = tx_req_in.mig_part_id;
        tx_req_head_flit.payload[72:71]   = tx_req_in.qos;
        tx_req_head_flit.payload[73]      = tx_req_in.poison;
        tx_req_head_flit.payload[81:74]   = tx_req_in.txn_id;
        tx_req_head_flit.payload[145:82]  = tx_req_in.cmp_data;
        tx_req_head_flit.payload[146]     = tx_req_needs_2flits;
        tx_req_head_flit.data_ecc         = noc_secded8_parity(tx_req_head_flit.payload[63:0]);

        tx_req_hold_slice = l2_hash_slice_id(tx_req_hold_q.addr, dual_die_en);
        tx_req_hold_src   = node_to_coord(tx_req_hold_q.src_node);
        tx_req_hold_dst   = node_to_coord(slice_to_node(tx_req_hold_slice));

        tx_req_tail_flit               = '0;
        tx_req_tail_flit.valid         = tx_req_state_tail_q;
        tx_req_tail_flit.hdr.flit_type = FLIT_TAIL;
        tx_req_tail_flit.hdr.vn        = VN_REQ;
        tx_req_tail_flit.hdr.qos       = noc_qos_e'(tx_req_hold_q.qos);
        tx_req_tail_flit.hdr.route_mode= ROUTE_XY;
        tx_req_tail_flit.hdr.die_id    = die_id;
        tx_req_tail_flit.hdr.src       = tx_req_hold_src;
        tx_req_tail_flit.hdr.dst       = tx_req_hold_dst;
        tx_req_tail_flit.hdr.pkt_id    = tx_req_hold_q.txn_id;
        tx_req_tail_flit.hdr.seq_num   = 4'd1;
        tx_req_tail_flit.hdr.mcast_en  = 1'b0;
        tx_req_tail_flit.hdr.mcast_mask= '0;
        tx_req_tail_flit.hdr.coh_op    = tx_req_hold_q.op;
        tx_req_tail_flit.hdr.poison    = tx_req_hold_q.poison;
        tx_req_tail_flit.hdr.hdr_ecc   = noc_hdr_ecc_calc(tx_req_tail_flit.hdr);
        tx_req_tail_flit.payload       = tx_req_hold_q.wdata;
        tx_req_tail_flit.data_ecc      = noc_secded8_parity(tx_req_tail_flit.payload[63:0]);

        tx_req_flit_out = tx_req_state_tail_q ? tx_req_tail_flit : tx_req_head_flit;
        // Consume tx_req_in only on the head beat when accepted
        tx_req_ready    = !tx_req_state_tail_q && tx_req_flit_ready;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            tx_req_state_tail_q <= 1'b0;
            tx_req_hold_q       <= '0;
        end else begin
            if (!tx_req_state_tail_q) begin
                if (tx_req_in.valid && tx_req_flit_ready && tx_req_needs_2flits) begin
                    tx_req_state_tail_q <= 1'b1;
                    tx_req_hold_q       <= tx_req_in;
                end
            end else begin
                if (tx_req_flit_ready) begin
                    tx_req_state_tail_q <= 1'b0;
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // TX Channel 2: Coherence Snoop (l2_coh_snp_t) -> VN_SNP (single HEAD_TAIL flit)
    // -------------------------------------------------------------------------
    // Payload [511:0] layout:
    //   [47:0]   = addr (48b)
    //   [52:48]  = tgt_node (5b)
    //   [68:53]  = tgt_mask (16b)
    //   [72:69]  = snp_op (4b)
    //   [73]     = need_data (1b)
    //   [81:74]  = txn_id (8b)
    //   [86:82]  = src_node (5b)
    logic       tx_snp_is_mcast;
    noc_coord_t tx_snp_src_coord;
    noc_coord_t tx_snp_dst_coord;

    always_comb begin
        tx_snp_is_mcast  = (|tx_snp_in.tgt_mask) &&
                           ((tx_snp_in.tgt_mask & (tx_snp_in.tgt_mask - 16'd1)) != 16'd0);
        tx_snp_src_coord = noc_node_id_to_coord(NOC_NODE_ID_W'(NODE_ID), MESH_X);
        tx_snp_dst_coord = node_to_coord(tx_snp_in.tgt_node);

        tx_snp_flit_out                = '0;
        tx_snp_flit_out.valid          = tx_snp_in.valid;
        tx_snp_flit_out.hdr.flit_type  = FLIT_HEAD_TAIL;
        tx_snp_flit_out.hdr.vn         = VN_SNP;
        tx_snp_flit_out.hdr.qos        = QOS_HIGH;
        tx_snp_flit_out.hdr.route_mode = tx_snp_is_mcast ? ROUTE_MCAST_XY : ROUTE_XY;
        tx_snp_flit_out.hdr.die_id     = die_id;
        tx_snp_flit_out.hdr.src        = tx_snp_src_coord;
        tx_snp_flit_out.hdr.dst        = tx_snp_dst_coord;
        tx_snp_flit_out.hdr.pkt_id     = tx_snp_in.txn_id;
        tx_snp_flit_out.hdr.seq_num    = 4'd0;
        tx_snp_flit_out.hdr.mcast_en   = tx_snp_is_mcast;
        tx_snp_flit_out.hdr.mcast_mask = tx_snp_in.tgt_mask;
        tx_snp_flit_out.hdr.coh_op     = {1'b0, tx_snp_in.snp_op};
        tx_snp_flit_out.hdr.poison     = 1'b0;
        tx_snp_flit_out.hdr.hdr_ecc    = noc_hdr_ecc_calc(tx_snp_flit_out.hdr);

        tx_snp_flit_out.payload[47:0]  = tx_snp_in.addr;
        tx_snp_flit_out.payload[52:48] = tx_snp_in.tgt_node;
        tx_snp_flit_out.payload[68:53] = tx_snp_in.tgt_mask;
        tx_snp_flit_out.payload[72:69] = tx_snp_in.snp_op;
        tx_snp_flit_out.payload[73]    = tx_snp_in.need_data;
        tx_snp_flit_out.payload[81:74] = tx_snp_in.txn_id;
        tx_snp_flit_out.payload[86:82] = L2_NODE_ID_W'(NODE_ID);
        tx_snp_flit_out.data_ecc       = noc_secded8_parity(tx_snp_flit_out.payload[63:0]);

        tx_snp_ready = tx_snp_flit_ready;
    end

    // -------------------------------------------------------------------------
    // TX Channel 3: Coherence Response (l2_coh_rsp_t) -> VN_RSP (1-flit) or VN_DAT (2-flit)
    // -------------------------------------------------------------------------
    // Flit 0 (HEAD for VN_DAT, HEAD_TAIL for VN_RSP) Payload [511:0] layout:
    //   [47:0]   = addr (48b)
    //   [52:48]  = src_node (5b)
    //   [57:53]  = dst_node (5b)
    //   [61:58]  = rsp_op (4b)
    //   [64:62]  = grant_state (3b)
    //   [66:65]  = sector_mask (2b)
    //   [67]     = dirty (1b)
    //   [68]     = ecc_ce (1b)
    //   [69]     = ecc_ue (1b)
    //   [70]     = poison (1b)
    //   [78:71]  = txn_id (8b)
    // Flit 1 (TAIL on VN_DAT): payload[511:0] = data[511:0]
    logic        tx_rsp_is_dat;
    logic        tx_dat_state_tail_q;
    l2_coh_rsp_t tx_dat_hold_q;
    noc_coord_t  tx_rsp_src_coord;
    noc_coord_t  tx_rsp_dst_coord;
    noc_flit_t   tx_rsp_single_flit;
    noc_flit_t   tx_dat_head_flit;
    noc_flit_t   tx_dat_tail_flit;
    noc_coord_t  tx_dat_hold_src;
    noc_coord_t  tx_dat_hold_dst;
    logic [56:0] unused_tx_dat_hold_meta;

    assign unused_tx_dat_hold_meta = {tx_dat_hold_q.valid, tx_dat_hold_q.grant_state,
                                      tx_dat_hold_q.addr, tx_dat_hold_q.sector_mask,
                                      tx_dat_hold_q.dirty, tx_dat_hold_q.ecc_ce,
                                      tx_dat_hold_q.ecc_ue};
    `UNUSED_VAR (unused_tx_dat_hold_meta)

    always_comb begin
        tx_rsp_is_dat    = rsp_has_data(tx_rsp_in.rsp_op);
        tx_rsp_src_coord = node_to_coord(tx_rsp_in.src_node);
        tx_rsp_dst_coord = node_to_coord(tx_rsp_in.dst_node);

        // VN_RSP data-less ack/nack/wb_ack/snp_miss packet
        tx_rsp_single_flit                = '0;
        tx_rsp_single_flit.valid          = tx_rsp_in.valid && !tx_rsp_is_dat;
        tx_rsp_single_flit.hdr.flit_type  = FLIT_HEAD_TAIL;
        tx_rsp_single_flit.hdr.vn         = VN_RSP;
        tx_rsp_single_flit.hdr.qos        = QOS_CRITICAL;
        tx_rsp_single_flit.hdr.route_mode = ROUTE_XY;
        tx_rsp_single_flit.hdr.die_id     = die_id;
        tx_rsp_single_flit.hdr.src        = tx_rsp_src_coord;
        tx_rsp_single_flit.hdr.dst        = tx_rsp_dst_coord;
        tx_rsp_single_flit.hdr.pkt_id     = tx_rsp_in.txn_id;
        tx_rsp_single_flit.hdr.seq_num    = 4'd0;
        tx_rsp_single_flit.hdr.coh_op     = {1'b0, tx_rsp_in.rsp_op};
        tx_rsp_single_flit.hdr.poison     = tx_rsp_in.poison || tx_rsp_in.ecc_ue;
        tx_rsp_single_flit.hdr.hdr_ecc    = noc_hdr_ecc_calc(tx_rsp_single_flit.hdr);

        tx_rsp_single_flit.payload[47:0]  = tx_rsp_in.addr;
        tx_rsp_single_flit.payload[52:48] = tx_rsp_in.src_node;
        tx_rsp_single_flit.payload[57:53] = tx_rsp_in.dst_node;
        tx_rsp_single_flit.payload[61:58] = tx_rsp_in.rsp_op;
        tx_rsp_single_flit.payload[64:62] = tx_rsp_in.grant_state;
        tx_rsp_single_flit.payload[66:65] = tx_rsp_in.sector_mask;
        tx_rsp_single_flit.payload[67]    = tx_rsp_in.dirty;
        tx_rsp_single_flit.payload[68]    = tx_rsp_in.ecc_ce;
        tx_rsp_single_flit.payload[69]    = tx_rsp_in.ecc_ue;
        tx_rsp_single_flit.payload[70]    = tx_rsp_in.poison;
        tx_rsp_single_flit.payload[78:71] = tx_rsp_in.txn_id;
        tx_rsp_single_flit.data_ecc       = noc_secded8_parity(tx_rsp_single_flit.payload[63:0]);

        // VN_DAT 2-flit data-bearing response packet
        tx_dat_head_flit                = '0;
        tx_dat_head_flit.valid          = tx_rsp_in.valid && tx_rsp_is_dat && !tx_dat_state_tail_q;
        tx_dat_head_flit.hdr.flit_type  = FLIT_HEAD;
        tx_dat_head_flit.hdr.vn         = VN_DAT;
        tx_dat_head_flit.hdr.qos        = QOS_CRITICAL;
        tx_dat_head_flit.hdr.route_mode = ROUTE_XY;
        tx_dat_head_flit.hdr.die_id     = die_id;
        tx_dat_head_flit.hdr.src        = tx_rsp_src_coord;
        tx_dat_head_flit.hdr.dst        = tx_rsp_dst_coord;
        tx_dat_head_flit.hdr.pkt_id     = tx_rsp_in.txn_id;
        tx_dat_head_flit.hdr.seq_num    = 4'd0;
        tx_dat_head_flit.hdr.coh_op     = {1'b0, tx_rsp_in.rsp_op};
        tx_dat_head_flit.hdr.poison     = tx_rsp_in.poison || tx_rsp_in.ecc_ue;
        tx_dat_head_flit.hdr.hdr_ecc    = noc_hdr_ecc_calc(tx_dat_head_flit.hdr);
        tx_dat_head_flit.payload[47:0]  = tx_rsp_in.addr;
        tx_dat_head_flit.payload[52:48] = tx_rsp_in.src_node;
        tx_dat_head_flit.payload[57:53] = tx_rsp_in.dst_node;
        tx_dat_head_flit.payload[61:58] = tx_rsp_in.rsp_op;
        tx_dat_head_flit.payload[64:62] = tx_rsp_in.grant_state;
        tx_dat_head_flit.payload[66:65] = tx_rsp_in.sector_mask;
        tx_dat_head_flit.payload[67]    = tx_rsp_in.dirty;
        tx_dat_head_flit.payload[68]    = tx_rsp_in.ecc_ce;
        tx_dat_head_flit.payload[69]    = tx_rsp_in.ecc_ue;
        tx_dat_head_flit.payload[70]    = tx_rsp_in.poison;
        tx_dat_head_flit.payload[78:71] = tx_rsp_in.txn_id;
        tx_dat_head_flit.data_ecc       = noc_secded8_parity(tx_dat_head_flit.payload[63:0]);

        tx_dat_hold_src = node_to_coord(tx_dat_hold_q.src_node);
        tx_dat_hold_dst = node_to_coord(tx_dat_hold_q.dst_node);

        tx_dat_tail_flit                = '0;
        tx_dat_tail_flit.valid          = tx_dat_state_tail_q;
        tx_dat_tail_flit.hdr.flit_type  = FLIT_TAIL;
        tx_dat_tail_flit.hdr.vn         = VN_DAT;
        tx_dat_tail_flit.hdr.qos        = QOS_CRITICAL;
        tx_dat_tail_flit.hdr.route_mode = ROUTE_XY;
        tx_dat_tail_flit.hdr.die_id     = die_id;
        tx_dat_tail_flit.hdr.src        = tx_dat_hold_src;
        tx_dat_tail_flit.hdr.dst        = tx_dat_hold_dst;
        tx_dat_tail_flit.hdr.pkt_id     = tx_dat_hold_q.txn_id;
        tx_dat_tail_flit.hdr.seq_num    = 4'd1;
        tx_dat_tail_flit.hdr.coh_op     = {1'b0, tx_dat_hold_q.rsp_op};
        tx_dat_tail_flit.hdr.poison     = tx_dat_hold_q.poison || tx_dat_hold_q.ecc_ue;
        tx_dat_tail_flit.hdr.hdr_ecc    = noc_hdr_ecc_calc(tx_dat_tail_flit.hdr);
        tx_dat_tail_flit.payload        = tx_dat_hold_q.data;
        tx_dat_tail_flit.data_ecc       = noc_secded8_parity(tx_dat_tail_flit.payload[63:0]);

        tx_rsp_flit_out = tx_rsp_single_flit;
        tx_dat_flit_out = tx_dat_state_tail_q ? tx_dat_tail_flit : tx_dat_head_flit;

        if (tx_dat_state_tail_q) begin
            tx_rsp_ready = 1'b0;
        end else if (tx_rsp_in.valid && tx_rsp_is_dat) begin
            tx_rsp_ready = tx_dat_flit_ready;
        end else begin
            tx_rsp_ready = tx_rsp_flit_ready;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            tx_dat_state_tail_q <= 1'b0;
            tx_dat_hold_q       <= '0;
        end else begin
            if (!tx_dat_state_tail_q) begin
                if (tx_rsp_in.valid && tx_rsp_is_dat && tx_dat_flit_ready) begin
                    tx_dat_state_tail_q <= 1'b1;
                    tx_dat_hold_q       <= tx_rsp_in;
                end
            end else begin
                if (tx_dat_flit_ready) begin
                    tx_dat_state_tail_q <= 1'b0;
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // RX Channel 1: VN_REQ Flits -> Reassembled l2_coh_req_t
    // -------------------------------------------------------------------------
    logic        rx_req_has_head_q;
    l2_coh_req_t rx_req_asm_q;
    logic        rx_req_head_single;
    logic        rx_req_head_multi;
    logic        rx_req_tail_beat;
    l2_coh_req_t rx_req_unpacked_head;
    logic        rx_req_proto_err;

    always_comb begin
        rx_req_unpacked_head             = '0;
        rx_req_unpacked_head.valid       = 1'b1;
        rx_req_unpacked_head.addr        = rx_req_flit_in.payload[47:0];
        rx_req_unpacked_head.src_node    = rx_req_flit_in.payload[52:48];
        rx_req_unpacked_head.src_die     = rx_req_flit_in.payload[53];
        rx_req_unpacked_head.op          = coh_req_op_e'(rx_req_flit_in.payload[58:54]);
        rx_req_unpacked_head.amo_op      = l2_amo_op_e'(rx_req_flit_in.payload[62:59]);
        rx_req_unpacked_head.dtype       = l2_dtype_e'(rx_req_flit_in.payload[65:63]);
        rx_req_unpacked_head.sector_mask = rx_req_flit_in.payload[67:66];
        rx_req_unpacked_head.mig_part_id = rx_req_flit_in.payload[70:68];
        rx_req_unpacked_head.qos         = rx_req_flit_in.payload[72:71];
        rx_req_unpacked_head.poison      = rx_req_flit_in.payload[73] || rx_req_flit_in.hdr.poison;
        rx_req_unpacked_head.txn_id      = rx_req_flit_in.payload[81:74];
        rx_req_unpacked_head.cmp_data    = rx_req_flit_in.payload[145:82];
        rx_req_unpacked_head.wdata       = 512'd0;

        rx_req_head_single = rx_req_flit_in.valid && !rx_req_has_head_q &&
                             (rx_req_flit_in.hdr.flit_type == FLIT_HEAD_TAIL);
        rx_req_head_multi  = rx_req_flit_in.valid && !rx_req_has_head_q &&
                             (rx_req_flit_in.hdr.flit_type == FLIT_HEAD);
        rx_req_tail_beat   = rx_req_flit_in.valid && rx_req_has_head_q &&
                             noc_flit_is_tail(rx_req_flit_in.hdr.flit_type);

        rx_req_proto_err = rx_req_flit_in.valid &&
                           ((!rx_req_has_head_q && !noc_flit_is_head(rx_req_flit_in.hdr.flit_type)) ||
                            (rx_req_has_head_q && noc_flit_is_head(rx_req_flit_in.hdr.flit_type)));

        if (rx_req_head_single) begin
            rx_req_out        = rx_req_unpacked_head;
            rx_req_flit_ready = rx_req_out_ready;
        end else if (rx_req_tail_beat) begin
            rx_req_out        = rx_req_asm_q;
            rx_req_out.valid  = 1'b1;
            rx_req_out.wdata  = rx_req_flit_in.payload;
            rx_req_out.poison = rx_req_asm_q.poison || rx_req_flit_in.hdr.poison;
            rx_req_flit_ready = rx_req_out_ready;
        end else if (rx_req_head_multi) begin
            rx_req_out        = '0;
            rx_req_flit_ready = 1'b1;
        end else begin
            rx_req_out        = '0;
            rx_req_flit_ready = 1'b1;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            rx_req_has_head_q <= 1'b0;
            rx_req_asm_q      <= '0;
        end else begin
            if (!rx_req_has_head_q) begin
                if (rx_req_head_multi) begin
                    rx_req_has_head_q <= 1'b1;
                    rx_req_asm_q      <= rx_req_unpacked_head;
                end
            end else begin
                if (rx_req_tail_beat && rx_req_out_ready) begin
                    rx_req_has_head_q <= 1'b0;
                end else if (rx_req_proto_err) begin
                    rx_req_has_head_q <= 1'b0;
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // RX Channel 2: VN_SNP Flit -> l2_coh_snp_t
    // -------------------------------------------------------------------------
    always_comb begin
        rx_snp_out           = '0;
        rx_snp_out.valid     = rx_snp_flit_in.valid;
        rx_snp_out.addr      = rx_snp_flit_in.payload[47:0];
        rx_snp_out.tgt_node  = rx_snp_flit_in.payload[52:48];
        rx_snp_out.tgt_mask  = rx_snp_flit_in.payload[68:53];
        rx_snp_out.snp_op    = coh_snp_op_e'(rx_snp_flit_in.payload[72:69]);
        rx_snp_out.need_data = rx_snp_flit_in.payload[73];
        rx_snp_out.txn_id    = rx_snp_flit_in.payload[81:74];
        rx_snp_flit_ready    = rx_snp_out_ready;
    end

    // -------------------------------------------------------------------------
    // RX Channel 3: VN_RSP (1-flit) & VN_DAT (2-flit) -> Arbitrated l2_coh_rsp_t
    // -------------------------------------------------------------------------
    logic        rx_dat_has_head_q;
    l2_coh_rsp_t rx_dat_asm_q;
    logic        rx_dat_tail_beat;
    logic        rx_dat_head_single;
    logic        rx_dat_head_multi;
    l2_coh_rsp_t rx_dat_unpacked_head;
    l2_coh_rsp_t rx_dat_complete;
    l2_coh_rsp_t rx_rsp_unpacked;
    logic        rx_dat_complete_valid;
    logic        rx_rsp_single_valid;
    logic        rx_rsp_rr_prio_dat_q;
    logic        rx_pick_dat;
    logic        rx_dat_proto_err;

    always_comb begin
        // Unpack VN_RSP single-flit response
        rx_rsp_unpacked             = '0;
        rx_rsp_unpacked.valid       = rx_rsp_flit_in.valid;
        rx_rsp_unpacked.addr        = rx_rsp_flit_in.payload[47:0];
        rx_rsp_unpacked.src_node    = rx_rsp_flit_in.payload[52:48];
        rx_rsp_unpacked.dst_node    = rx_rsp_flit_in.payload[57:53];
        rx_rsp_unpacked.rsp_op      = coh_rsp_op_e'(rx_rsp_flit_in.payload[61:58]);
        rx_rsp_unpacked.grant_state = moesi_stable_e'(rx_rsp_flit_in.payload[64:62]);
        rx_rsp_unpacked.sector_mask = rx_rsp_flit_in.payload[66:65];
        rx_rsp_unpacked.dirty       = rx_rsp_flit_in.payload[67];
        rx_rsp_unpacked.ecc_ce      = rx_rsp_flit_in.payload[68];
        rx_rsp_unpacked.ecc_ue      = rx_rsp_flit_in.payload[69] || rx_rsp_flit_in.hdr.poison;
        rx_rsp_unpacked.poison      = rx_rsp_flit_in.payload[70] || rx_rsp_flit_in.hdr.poison;
        rx_rsp_unpacked.txn_id      = rx_rsp_flit_in.payload[78:71];
        rx_rsp_unpacked.data        = 512'd0;

        // Unpack VN_DAT head / tail flits
        rx_dat_unpacked_head             = '0;
        rx_dat_unpacked_head.valid       = 1'b1;
        rx_dat_unpacked_head.addr        = rx_dat_flit_in.payload[47:0];
        rx_dat_unpacked_head.src_node    = rx_dat_flit_in.payload[52:48];
        rx_dat_unpacked_head.dst_node    = rx_dat_flit_in.payload[57:53];
        rx_dat_unpacked_head.rsp_op      = coh_rsp_op_e'(rx_dat_flit_in.payload[61:58]);
        rx_dat_unpacked_head.grant_state = moesi_stable_e'(rx_dat_flit_in.payload[64:62]);
        rx_dat_unpacked_head.sector_mask = rx_dat_flit_in.payload[66:65];
        rx_dat_unpacked_head.dirty       = rx_dat_flit_in.payload[67];
        rx_dat_unpacked_head.ecc_ce      = rx_dat_flit_in.payload[68];
        rx_dat_unpacked_head.ecc_ue      = rx_dat_flit_in.payload[69] || rx_dat_flit_in.hdr.poison;
        rx_dat_unpacked_head.poison      = rx_dat_flit_in.payload[70] || rx_dat_flit_in.hdr.poison;
        rx_dat_unpacked_head.txn_id      = rx_dat_flit_in.payload[78:71];
        rx_dat_unpacked_head.data        = 512'd0;

        rx_dat_head_single = rx_dat_flit_in.valid && !rx_dat_has_head_q &&
                             (rx_dat_flit_in.hdr.flit_type == FLIT_HEAD_TAIL);
        rx_dat_head_multi  = rx_dat_flit_in.valid && !rx_dat_has_head_q &&
                             (rx_dat_flit_in.hdr.flit_type == FLIT_HEAD);
        rx_dat_tail_beat   = rx_dat_flit_in.valid && rx_dat_has_head_q &&
                             noc_flit_is_tail(rx_dat_flit_in.hdr.flit_type);

        rx_dat_proto_err = rx_dat_flit_in.valid &&
                           ((!rx_dat_has_head_q && !noc_flit_is_head(rx_dat_flit_in.hdr.flit_type)) ||
                            (rx_dat_has_head_q && noc_flit_is_head(rx_dat_flit_in.hdr.flit_type)));

        rx_dat_complete_valid = rx_dat_head_single || rx_dat_tail_beat;
        if (rx_dat_head_single) begin
            rx_dat_complete = rx_dat_unpacked_head;
        end else begin
            rx_dat_complete        = rx_dat_asm_q;
            rx_dat_complete.valid  = rx_dat_tail_beat;
            rx_dat_complete.data   = rx_dat_flit_in.payload;
            rx_dat_complete.ecc_ue = rx_dat_asm_q.ecc_ue || rx_dat_flit_in.hdr.poison;
            rx_dat_complete.poison = rx_dat_asm_q.poison || rx_dat_flit_in.hdr.poison;
        end

        rx_rsp_single_valid = rx_rsp_flit_in.valid;

        if (rx_dat_complete_valid && rx_rsp_single_valid) begin
            rx_pick_dat = rx_rsp_rr_prio_dat_q;
        end else begin
            rx_pick_dat = rx_dat_complete_valid;
        end

        if (rx_pick_dat) begin
            rx_rsp_out = rx_dat_complete;
        end else if (rx_rsp_single_valid) begin
            rx_rsp_out = rx_rsp_unpacked;
        end else begin
            rx_rsp_out = '0;
        end

        rx_rsp_flit_ready = (!rx_pick_dat) && rx_rsp_out_ready;
        if (rx_dat_head_multi) begin
            rx_dat_flit_ready = 1'b1;
        end else if (rx_dat_complete_valid) begin
            rx_dat_flit_ready = rx_pick_dat && rx_rsp_out_ready;
        end else begin
            rx_dat_flit_ready = 1'b1;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            rx_dat_has_head_q    <= 1'b0;
            rx_dat_asm_q         <= '0;
            rx_rsp_rr_prio_dat_q <= 1'b1;
        end else begin
            if (!rx_dat_has_head_q) begin
                if (rx_dat_head_multi) begin
                    rx_dat_has_head_q <= 1'b1;
                    rx_dat_asm_q      <= rx_dat_unpacked_head;
                end
            end else begin
                if (rx_dat_tail_beat && rx_pick_dat && rx_rsp_out_ready) begin
                    rx_dat_has_head_q <= 1'b0;
                end else if (rx_dat_proto_err) begin
                    rx_dat_has_head_q <= 1'b0;
                end
            end

            if (rx_dat_complete_valid && rx_rsp_single_valid && rx_rsp_out_ready) begin
                rx_rsp_rr_prio_dat_q <= !rx_rsp_rr_prio_dat_q;
            end
        end
    end

    // -------------------------------------------------------------------------
    // Packet Counters & Protocol Framing Error Sticky Flag
    // -------------------------------------------------------------------------
    logic [31:0] tx_pkt_cnt_q;
    logic [31:0] rx_pkt_cnt_q;
    logic        proto_err_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            tx_pkt_cnt_q <= 32'd0;
            rx_pkt_cnt_q <= 32'd0;
            proto_err_q  <= 1'b0;
        end else begin
            if (tx_req_in.valid && tx_req_ready) begin
                tx_pkt_cnt_q <= tx_pkt_cnt_q + 32'd1;
            end else if (tx_snp_in.valid && tx_snp_ready) begin
                tx_pkt_cnt_q <= tx_pkt_cnt_q + 32'd1;
            end else if (tx_rsp_in.valid && tx_rsp_ready) begin
                tx_pkt_cnt_q <= tx_pkt_cnt_q + 32'd1;
            end

            if ((rx_req_out.valid && rx_req_out_ready) ||
                (rx_snp_out.valid && rx_snp_out_ready) ||
                (rx_rsp_out.valid && rx_rsp_out_ready)) begin
                rx_pkt_cnt_q <= rx_pkt_cnt_q + 32'd1;
            end

            if (rx_req_proto_err || rx_dat_proto_err) begin
                proto_err_q <= 1'b1;
            end
        end
    end

    assign tx_pkt_cnt_out = tx_pkt_cnt_q;
    assign rx_pkt_cnt_out = rx_pkt_cnt_q;
    assign proto_err_out  = proto_err_q;

    logic [7:0]  unused_rx_req_decc;
    logic [7:0]  unused_rx_snp_decc;
    logic [7:0]  unused_rx_rsp_decc;
    logic [7:0]  unused_rx_dat_decc;
    logic [68:0] unused_rx_snp_hdr;
    assign unused_rx_req_decc = rx_req_flit_in.data_ecc;
    assign unused_rx_snp_decc = rx_snp_flit_in.data_ecc;
    assign unused_rx_rsp_decc = rx_rsp_flit_in.data_ecc;
    assign unused_rx_dat_decc = rx_dat_flit_in.data_ecc;
    assign unused_rx_snp_hdr  = rx_snp_flit_in.hdr;
    `UNUSED_VAR (unused_rx_req_decc)
    `UNUSED_VAR (unused_rx_snp_decc)
    `UNUSED_VAR (unused_rx_rsp_decc)
    `UNUSED_VAR (unused_rx_dat_decc)
    `UNUSED_VAR (unused_rx_snp_hdr)

endmodule
