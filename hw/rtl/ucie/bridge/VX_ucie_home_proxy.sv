// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_home_proxy #(
    parameter int MESH_X      = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_X,
    parameter int MESH_Y      = VX_p2_coh_bridge_pkg::P2_DEFAULT_MESH_Y,
    parameter int NUM_SLICES  = VX_p2_coh_bridge_pkg::P2_DEFAULT_SLICES,
    parameter int TX_Q_DEPTH  = 8,
    parameter int TRK_ENTRIES = 16
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              dual_die_en,
    input  logic                              local_die_id,
    input  logic                              ucie_link_up,
    // Outbound local -> remote die coherence channels
    input  VX_l2_moesi_pkg::l2_coh_req_t      tx_req_in,
    output logic                              tx_req_ready,
    input  VX_l2_moesi_pkg::l2_coh_snp_t      tx_snp_in,
    output logic                              tx_snp_ready,
    input  VX_l2_moesi_pkg::l2_coh_rsp_t      tx_rsp_in,
    output logic                              tx_rsp_ready,
    // Inbound remote die -> local coherence channels
    output VX_l2_moesi_pkg::l2_coh_req_t      rx_req_out,
    input  logic                              rx_req_ready,
    output VX_l2_moesi_pkg::l2_coh_snp_t      rx_snp_out,
    input  logic                              rx_snp_ready,
    output VX_l2_moesi_pkg::l2_coh_rsp_t      rx_rsp_out,
    input  logic                              rx_rsp_ready,
    // UCIe FDI TX/RX link ports
    output VX_ucie_pkg::ucie_fdi_flit_t       fdi_tx_out,
    input  logic                              fdi_tx_ready,
    input  VX_ucie_pkg::ucie_fdi_flit_t       fdi_rx_in,
    output logic                              fdi_rx_ready,
    // Telemetry
    output logic [31:0]                       remote_fwd_reqs_out,
    output logic [31:0]                       d2d_coh_hops_out
);
    import VX_noc_pkg::*;
    import VX_l2_moesi_pkg::*;
    import VX_ucie_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    `STATIC_ASSERT(`IS_POW2(TX_Q_DEPTH) && (TX_Q_DEPTH >= 4), ("TX_Q_DEPTH must be pow2 >= 4"))
    `STATIC_ASSERT(`IS_POW2(TRK_ENTRIES) && (TRK_ENTRIES >= 4), ("TRK_ENTRIES must be pow2 >= 4"))

    // -------------------------------------------------------------------------
    // Lossless Coherence <-> UCIe FDI Slot Codec
    // -------------------------------------------------------------------------
    // Requests and responses without 512-bit cache payloads fit in a single
    // FDI slot with all auxiliary metadata packed into payload[147:0].
    // Data-carrying requests (PUTM, PUTO, ATOMIC, TENSOR_RED) and data-bearing
    // responses serialize a header slot followed by a UCIE_SLOT_COH_DAT slot
    // (coh_op=0 for REQ data, coh_op=1 for RSP data) so all 512 data bits and
    // metadata fields cross UCIe losslessly across independent TX/RX FIFOs.

    localparam int REQ_W = $bits(l2_coh_req_t);
    localparam int SNP_W = $bits(l2_coh_snp_t);
    localparam int RSP_W = $bits(l2_coh_rsp_t);

    // Per-channel TX FIFOs
    logic         tx_req_fifo_empty_w, tx_req_fifo_full_w, tx_req_fifo_pop_w;
    l2_coh_req_t  tx_req_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_tx_req_sz;
    logic         nc_tx_req_ae, nc_tx_req_af;

    assign tx_req_ready = !tx_req_fifo_full_w;

    VX_fifo_queue #(
        .DATAW   (REQ_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_tx_req_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (tx_req_in.valid && tx_req_ready),
        .pop       (tx_req_fifo_pop_w),
        .data_in   (tx_req_in),
        .data_out  (tx_req_fifo_dout_w),
        .empty     (tx_req_fifo_empty_w),
        .alm_empty (nc_tx_req_ae),
        .full      (tx_req_fifo_full_w),
        .alm_full  (nc_tx_req_af),
        .size      (nc_tx_req_sz)
    );
    `UNUSED_VAR (nc_tx_req_ae)
    `UNUSED_VAR (nc_tx_req_af)
    `UNUSED_VAR (nc_tx_req_sz)

    logic         tx_snp_fifo_empty_w, tx_snp_fifo_full_w, tx_snp_fifo_pop_w;
    l2_coh_snp_t  tx_snp_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_tx_snp_sz;
    logic         nc_tx_snp_ae, nc_tx_snp_af;

    assign tx_snp_ready = !tx_snp_fifo_full_w;

    VX_fifo_queue #(
        .DATAW   (SNP_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_tx_snp_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (tx_snp_in.valid && tx_snp_ready),
        .pop       (tx_snp_fifo_pop_w),
        .data_in   (tx_snp_in),
        .data_out  (tx_snp_fifo_dout_w),
        .empty     (tx_snp_fifo_empty_w),
        .alm_empty (nc_tx_snp_ae),
        .full      (tx_snp_fifo_full_w),
        .alm_full  (nc_tx_snp_af),
        .size      (nc_tx_snp_sz)
    );
    `UNUSED_VAR (nc_tx_snp_ae)
    `UNUSED_VAR (nc_tx_snp_af)
    `UNUSED_VAR (nc_tx_snp_sz)

    logic         tx_rsp_fifo_empty_w, tx_rsp_fifo_full_w, tx_rsp_fifo_pop_w;
    l2_coh_rsp_t  tx_rsp_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_tx_rsp_sz;
    logic         nc_tx_rsp_ae, nc_tx_rsp_af;

    assign tx_rsp_ready = !tx_rsp_fifo_full_w;

    VX_fifo_queue #(
        .DATAW   (RSP_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_tx_rsp_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (tx_rsp_in.valid && tx_rsp_ready),
        .pop       (tx_rsp_fifo_pop_w),
        .data_in   (tx_rsp_in),
        .data_out  (tx_rsp_fifo_dout_w),
        .empty     (tx_rsp_fifo_empty_w),
        .alm_empty (nc_tx_rsp_ae),
        .full      (tx_rsp_fifo_full_w),
        .alm_full  (nc_tx_rsp_af),
        .size      (nc_tx_rsp_sz)
    );
    `UNUSED_VAR (nc_tx_rsp_ae)
    `UNUSED_VAR (nc_tx_rsp_af)
    `UNUSED_VAR (nc_tx_rsp_sz)
    `UNUSED_VAR (tx_req_fifo_dout_w.valid)
    `UNUSED_VAR (tx_snp_fifo_dout_w.valid)
    `UNUSED_VAR (tx_rsp_fifo_dout_w.valid)

    // Cross-die transaction tracker (records outbound requests awaiting remote response)
    typedef struct packed {
        logic                    valid;
        logic [L2_TXN_ID_W-1:0]  txn_id;
        logic [L2_NODE_ID_W-1:0] orig_src_node;
        logic [L2_PA_W-1:0]      addr;
    } d2d_trk_entry_t;

    d2d_trk_entry_t trk_table_q [TRK_ENTRIES];

    // TX FDI serialization FSM (RSP > SNP > REQ priority prevents response deadlock)
    typedef enum logic [1:0] {
        TX_IDLE     = 2'd0,
        TX_REQ_DATA = 2'd1,
        TX_RSP_DATA = 2'd2
    } tx_proxy_st_e;

    tx_proxy_st_e                 tx_st_q;
    logic [L2_SECTOR_BITS-1:0]    tx_pend_data_q;
    logic [L2_TXN_ID_W-1:0]       tx_pend_txn_q;
    logic [L2_PA_W-1:0]           tx_pend_addr_q;
    logic                         tx_pend_poison_q;
    logic                         tx_pend_dst_die_q;

    function automatic logic req_needs_dat_beat(input coh_req_op_e op);
        return (op == COH_REQ_PUTM) || (op == COH_REQ_PUTO) ||
               (op == COH_REQ_ATOMIC) || (op == COH_REQ_TENSOR_RED);
    endfunction

    function automatic logic rsp_needs_dat_beat(input coh_rsp_op_e op);
        return (op == COH_RSP_DATA_S) || (op == COH_RSP_DATA_E) ||
               (op == COH_RSP_DATA_O) || (op == COH_RSP_DATA_M) ||
               (op == COH_RSP_SNP_HIT_M) || (op == COH_RSP_SNP_HIT_O) ||
               (op == COH_RSP_SNP_HIT_S);
    endfunction

    always_comb begin
        fdi_tx_out       = '0;
        tx_req_fifo_pop_w = 1'b0;
        tx_snp_fifo_pop_w = 1'b0;
        tx_rsp_fifo_pop_w = 1'b0;

        if (ucie_link_up && dual_die_en) begin
            case (tx_st_q)
                TX_REQ_DATA: begin
                    fdi_tx_out.valid     = 1'b1;
                    fdi_tx_out.slot_type = UCIE_SLOT_COH_DAT;
                    fdi_tx_out.vc_id     = 2'd3;
                    fdi_tx_out.src_die   = local_die_id;
                    fdi_tx_out.dst_die   = tx_pend_dst_die_q;
                    fdi_tx_out.txn_id    = tx_pend_txn_q;
                    fdi_tx_out.addr      = tx_pend_addr_q;
                    fdi_tx_out.coh_op    = 5'd0; // 0 = REQ data beat
                    fdi_tx_out.poison    = tx_pend_poison_q;
                    fdi_tx_out.payload   = tx_pend_data_q;
                end

                TX_RSP_DATA: begin
                    fdi_tx_out.valid     = 1'b1;
                    fdi_tx_out.slot_type = UCIE_SLOT_COH_DAT;
                    fdi_tx_out.vc_id     = 2'd3;
                    fdi_tx_out.src_die   = local_die_id;
                    fdi_tx_out.dst_die   = tx_pend_dst_die_q;
                    fdi_tx_out.txn_id    = tx_pend_txn_q;
                    fdi_tx_out.addr      = tx_pend_addr_q;
                    fdi_tx_out.coh_op    = 5'd1; // 1 = RSP data beat
                    fdi_tx_out.poison    = tx_pend_poison_q;
                    fdi_tx_out.payload   = tx_pend_data_q;
                end

                default: begin
                    if (!tx_rsp_fifo_empty_w) begin
                        logic has_dat;
                        has_dat              = rsp_needs_dat_beat(tx_rsp_fifo_dout_w.rsp_op);
                        fdi_tx_out.valid     = 1'b1;
                        fdi_tx_out.slot_type = UCIE_SLOT_COH_RSP;
                        fdi_tx_out.vc_id     = 2'd2;
                        fdi_tx_out.src_die   = local_die_id;
                        fdi_tx_out.dst_die   = !local_die_id;
                        fdi_tx_out.txn_id    = tx_rsp_fifo_dout_w.txn_id;
                        fdi_tx_out.addr      = tx_rsp_fifo_dout_w.addr;
                        fdi_tx_out.coh_op    = {1'b0, tx_rsp_fifo_dout_w.rsp_op};
                        fdi_tx_out.poison    = tx_rsp_fifo_dout_w.poison;
                        fdi_tx_out.payload[4:0]   = tx_rsp_fifo_dout_w.src_node;
                        fdi_tx_out.payload[9:5]   = tx_rsp_fifo_dout_w.dst_node;
                        fdi_tx_out.payload[12:10] = tx_rsp_fifo_dout_w.grant_state;
                        fdi_tx_out.payload[14:13] = tx_rsp_fifo_dout_w.sector_mask;
                        fdi_tx_out.payload[15]    = tx_rsp_fifo_dout_w.dirty;
                        fdi_tx_out.payload[16]    = tx_rsp_fifo_dout_w.ecc_ce;
                        fdi_tx_out.payload[17]    = tx_rsp_fifo_dout_w.ecc_ue;
                        fdi_tx_out.payload[18]    = has_dat;
                        tx_rsp_fifo_pop_w         = fdi_tx_ready;
                    end else if (!tx_snp_fifo_empty_w) begin
                        fdi_tx_out.valid     = 1'b1;
                        fdi_tx_out.slot_type = UCIE_SLOT_COH_SNP;
                        fdi_tx_out.vc_id     = 2'd1;
                        fdi_tx_out.src_die   = local_die_id;
                        fdi_tx_out.dst_die   = !local_die_id;
                        fdi_tx_out.txn_id    = tx_snp_fifo_dout_w.txn_id;
                        fdi_tx_out.addr      = tx_snp_fifo_dout_w.addr;
                        fdi_tx_out.coh_op    = {1'b0, tx_snp_fifo_dout_w.snp_op};
                        fdi_tx_out.poison    = 1'b0;
                        fdi_tx_out.payload[4:0]   = tx_snp_fifo_dout_w.tgt_node;
                        fdi_tx_out.payload[20:5]  = tx_snp_fifo_dout_w.tgt_mask;
                        fdi_tx_out.payload[21]    = tx_snp_fifo_dout_w.need_data;
                        tx_snp_fifo_pop_w         = fdi_tx_ready;
                    end else if (!tx_req_fifo_empty_w) begin
                        logic has_dat;
                        has_dat              = req_needs_dat_beat(tx_req_fifo_dout_w.op);
                        fdi_tx_out.valid     = 1'b1;
                        fdi_tx_out.slot_type = UCIE_SLOT_COH_REQ;
                        fdi_tx_out.vc_id     = 2'd0;
                        fdi_tx_out.src_die   = tx_req_fifo_dout_w.src_die;
                        fdi_tx_out.dst_die   = !local_die_id;
                        fdi_tx_out.txn_id    = tx_req_fifo_dout_w.txn_id;
                        fdi_tx_out.addr      = tx_req_fifo_dout_w.addr;
                        fdi_tx_out.coh_op    = tx_req_fifo_dout_w.op;
                        fdi_tx_out.poison    = tx_req_fifo_dout_w.poison;
                        fdi_tx_out.payload[63:0]    = has_dat ? 64'd0 : tx_req_fifo_dout_w.wdata[63:0];
                        fdi_tx_out.payload[127:64]  = tx_req_fifo_dout_w.cmp_data;
                        fdi_tx_out.payload[132:128] = tx_req_fifo_dout_w.src_node;
                        fdi_tx_out.payload[134:133] = tx_req_fifo_dout_w.sector_mask;
                        fdi_tx_out.payload[138:135] = tx_req_fifo_dout_w.amo_op;
                        fdi_tx_out.payload[141:139] = tx_req_fifo_dout_w.dtype;
                        fdi_tx_out.payload[144:142] = tx_req_fifo_dout_w.mig_part_id;
                        fdi_tx_out.payload[146:145] = tx_req_fifo_dout_w.qos;
                        fdi_tx_out.payload[147]     = has_dat;
                        tx_req_fifo_pop_w           = fdi_tx_ready;
                    end
                end
            endcase
        end
    end

    // Per-channel RX FIFOs
    logic        rx_req_fifo_push_w, rx_req_fifo_empty_w, rx_req_fifo_full_w;
    l2_coh_req_t rx_req_fifo_din_w, rx_req_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_rx_req_sz;
    logic        nc_rx_req_ae, nc_rx_req_af;

    VX_fifo_queue #(
        .DATAW   (REQ_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_rx_req_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (rx_req_fifo_push_w),
        .pop       (!rx_req_fifo_empty_w && rx_req_ready),
        .data_in   (rx_req_fifo_din_w),
        .data_out  (rx_req_fifo_dout_w),
        .empty     (rx_req_fifo_empty_w),
        .alm_empty (nc_rx_req_ae),
        .full      (rx_req_fifo_full_w),
        .alm_full  (nc_rx_req_af),
        .size      (nc_rx_req_sz)
    );
    `UNUSED_VAR (nc_rx_req_ae)
    `UNUSED_VAR (nc_rx_req_af)
    `UNUSED_VAR (nc_rx_req_sz)

    always_comb begin
        rx_req_out       = rx_req_fifo_dout_w;
        rx_req_out.valid = !rx_req_fifo_empty_w;
    end

    logic        rx_snp_fifo_push_w, rx_snp_fifo_empty_w, rx_snp_fifo_full_w;
    l2_coh_snp_t rx_snp_fifo_din_w, rx_snp_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_rx_snp_sz;
    logic        nc_rx_snp_ae, nc_rx_snp_af;

    VX_fifo_queue #(
        .DATAW   (SNP_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_rx_snp_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (rx_snp_fifo_push_w),
        .pop       (!rx_snp_fifo_empty_w && rx_snp_ready),
        .data_in   (rx_snp_fifo_din_w),
        .data_out  (rx_snp_fifo_dout_w),
        .empty     (rx_snp_fifo_empty_w),
        .alm_empty (nc_rx_snp_ae),
        .full      (rx_snp_fifo_full_w),
        .alm_full  (nc_rx_snp_af),
        .size      (nc_rx_snp_sz)
    );
    `UNUSED_VAR (nc_rx_snp_ae)
    `UNUSED_VAR (nc_rx_snp_af)
    `UNUSED_VAR (nc_rx_snp_sz)

    always_comb begin
        rx_snp_out       = rx_snp_fifo_dout_w;
        rx_snp_out.valid = !rx_snp_fifo_empty_w;
    end

    logic        rx_rsp_fifo_push_w, rx_rsp_fifo_empty_w, rx_rsp_fifo_full_w;
    l2_coh_rsp_t rx_rsp_fifo_din_w, rx_rsp_fifo_dout_w;
    logic [$clog2(TX_Q_DEPTH):0] nc_rx_rsp_sz;
    logic        nc_rx_rsp_ae, nc_rx_rsp_af;

    VX_fifo_queue #(
        .DATAW   (RSP_W),
        .DEPTH   (TX_Q_DEPTH),
        .OUT_REG (0)
    ) u_rx_rsp_fifo (
        .clk       (clk),
        .reset     (reset),
        .push      (rx_rsp_fifo_push_w),
        .pop       (!rx_rsp_fifo_empty_w && rx_rsp_ready),
        .data_in   (rx_rsp_fifo_din_w),
        .data_out  (rx_rsp_fifo_dout_w),
        .empty     (rx_rsp_fifo_empty_w),
        .alm_empty (nc_rx_rsp_ae),
        .full      (rx_rsp_fifo_full_w),
        .alm_full  (nc_rx_rsp_af),
        .size      (nc_rx_rsp_sz)
    );
    `UNUSED_VAR (nc_rx_rsp_ae)
    `UNUSED_VAR (nc_rx_rsp_af)
    `UNUSED_VAR (nc_rx_rsp_sz)

    always_comb begin
        rx_rsp_out       = rx_rsp_fifo_dout_w;
        rx_rsp_out.valid = !rx_rsp_fifo_empty_w;
    end

    // RX header holding registers for 2-slot data-bearing messages
    l2_coh_req_t rx_req_pend_q;
    logic        rx_req_pend_valid_q;
    l2_coh_rsp_t rx_rsp_pend_q;
    logic        rx_rsp_pend_valid_q;

    // Determine RX readiness based on incoming slot_type
    always_comb begin
        fdi_rx_ready       = 1'b1;
        rx_req_fifo_push_w = 1'b0;
        rx_snp_fifo_push_w = 1'b0;
        rx_rsp_fifo_push_w = 1'b0;
        rx_req_fifo_din_w  = '0;
        rx_snp_fifo_din_w  = '0;
        rx_rsp_fifo_din_w  = '0;

        if (fdi_rx_in.valid) begin
            case (fdi_rx_in.slot_type)
                UCIE_SLOT_COH_REQ: begin
                    if (fdi_rx_in.payload[147]) begin
                        fdi_rx_ready = !rx_req_pend_valid_q;
                    end else begin
                        fdi_rx_ready       = !rx_req_fifo_full_w;
                        rx_req_fifo_push_w = !rx_req_fifo_full_w;
                        rx_req_fifo_din_w.valid       = 1'b1;
                        rx_req_fifo_din_w.txn_id      = fdi_rx_in.txn_id;
                        rx_req_fifo_din_w.src_node    = fdi_rx_in.payload[132:128];
                        rx_req_fifo_din_w.src_die     = fdi_rx_in.src_die;
                        rx_req_fifo_din_w.op          = coh_req_op_e'(fdi_rx_in.coh_op);
                        rx_req_fifo_din_w.amo_op      = l2_amo_op_e'(fdi_rx_in.payload[138:135]);
                        rx_req_fifo_din_w.dtype       = l2_dtype_e'(fdi_rx_in.payload[141:139]);
                        rx_req_fifo_din_w.addr        = fdi_rx_in.addr;
                        rx_req_fifo_din_w.sector_mask = fdi_rx_in.payload[134:133];
                        rx_req_fifo_din_w.wdata       = {448'd0, fdi_rx_in.payload[63:0]};
                        rx_req_fifo_din_w.cmp_data    = fdi_rx_in.payload[127:64];
                        rx_req_fifo_din_w.mig_part_id = fdi_rx_in.payload[144:142];
                        rx_req_fifo_din_w.qos         = fdi_rx_in.payload[146:145];
                        rx_req_fifo_din_w.poison      = fdi_rx_in.poison;
                    end
                end

                UCIE_SLOT_COH_SNP: begin
                    fdi_rx_ready       = !rx_snp_fifo_full_w;
                    rx_snp_fifo_push_w = !rx_snp_fifo_full_w;
                    rx_snp_fifo_din_w.valid     = 1'b1;
                    rx_snp_fifo_din_w.txn_id    = fdi_rx_in.txn_id;
                    rx_snp_fifo_din_w.tgt_node  = fdi_rx_in.payload[4:0];
                    rx_snp_fifo_din_w.tgt_mask  = fdi_rx_in.payload[20:5];
                    rx_snp_fifo_din_w.snp_op    = coh_snp_op_e'(fdi_rx_in.coh_op[3:0]);
                    rx_snp_fifo_din_w.addr      = fdi_rx_in.addr;
                    rx_snp_fifo_din_w.need_data = fdi_rx_in.payload[21];
                end

                UCIE_SLOT_COH_RSP: begin
                    if (fdi_rx_in.payload[18]) begin
                        fdi_rx_ready = !rx_rsp_pend_valid_q;
                    end else begin
                        fdi_rx_ready       = !rx_rsp_fifo_full_w;
                        rx_rsp_fifo_push_w = !rx_rsp_fifo_full_w;
                        rx_rsp_fifo_din_w.valid       = 1'b1;
                        rx_rsp_fifo_din_w.txn_id      = fdi_rx_in.txn_id;
                        rx_rsp_fifo_din_w.src_node    = fdi_rx_in.payload[4:0];
                        rx_rsp_fifo_din_w.dst_node    = fdi_rx_in.payload[9:5];
                        rx_rsp_fifo_din_w.rsp_op      = coh_rsp_op_e'(fdi_rx_in.coh_op[3:0]);
                        rx_rsp_fifo_din_w.grant_state = moesi_stable_e'(fdi_rx_in.payload[12:10]);
                        rx_rsp_fifo_din_w.addr        = fdi_rx_in.addr;
                        rx_rsp_fifo_din_w.data        = '0;
                        rx_rsp_fifo_din_w.sector_mask = fdi_rx_in.payload[14:13];
                        rx_rsp_fifo_din_w.dirty       = fdi_rx_in.payload[15];
                        rx_rsp_fifo_din_w.ecc_ce      = fdi_rx_in.payload[16];
                        rx_rsp_fifo_din_w.ecc_ue      = fdi_rx_in.payload[17];
                        rx_rsp_fifo_din_w.poison      = fdi_rx_in.poison;
                    end
                end

                UCIE_SLOT_COH_DAT: begin
                    if (fdi_rx_in.coh_op == 5'd0) begin
                        fdi_rx_ready                  = !rx_req_fifo_full_w;
                        rx_req_fifo_push_w            = rx_req_pend_valid_q && !rx_req_fifo_full_w;
                        rx_req_fifo_din_w             = rx_req_pend_q;
                        rx_req_fifo_din_w.wdata       = fdi_rx_in.payload;
                        rx_req_fifo_din_w.poison      = rx_req_pend_q.poison || fdi_rx_in.poison;
                    end else begin
                        fdi_rx_ready                  = !rx_rsp_fifo_full_w;
                        rx_rsp_fifo_push_w            = rx_rsp_pend_valid_q && !rx_rsp_fifo_full_w;
                        rx_rsp_fifo_din_w             = rx_rsp_pend_q;
                        rx_rsp_fifo_din_w.data        = fdi_rx_in.payload;
                        rx_rsp_fifo_din_w.poison      = rx_rsp_pend_q.poison || fdi_rx_in.poison;
                    end
                end

                default: begin
                    fdi_rx_ready = 1'b1;
                end
            endcase
        end
    end

    logic [31:0] fwd_reqs_cnt_q;
    logic [31:0] d2d_hops_cnt_q;

    `UNUSED_PARAM (MESH_X)
    `UNUSED_PARAM (MESH_Y)
    `UNUSED_PARAM (NUM_SLICES)
    `UNUSED_VAR (fdi_rx_in.vc_id)
    `UNUSED_VAR (fdi_rx_in.dst_die)

    always_ff @(posedge clk) begin
        if (reset) begin
            tx_st_q             <= TX_IDLE;
            tx_pend_data_q      <= '0;
            tx_pend_txn_q       <= '0;
            tx_pend_addr_q      <= '0;
            tx_pend_poison_q    <= 1'b0;
            tx_pend_dst_die_q   <= 1'b0;
            rx_req_pend_q       <= '0;
            rx_req_pend_valid_q <= 1'b0;
            rx_rsp_pend_q       <= '0;
            rx_rsp_pend_valid_q <= 1'b0;
            fwd_reqs_cnt_q      <= 32'd0;
            d2d_hops_cnt_q      <= 32'd0;
            for (int t = 0; t < TRK_ENTRIES; ++t) begin
                trk_table_q[t] <= '0;
            end
        end else begin
            logic [31:0] hops_inc;
            hops_inc = 32'd0;

            // TX serialization state transitions & tracker allocation
            if (fdi_tx_out.valid && fdi_tx_ready) begin
                hops_inc = hops_inc + 32'd1;
                case (tx_st_q)
                    TX_REQ_DATA,
                    TX_RSP_DATA: begin
                        tx_st_q <= TX_IDLE;
                    end
                    default: begin
                        if (tx_rsp_fifo_pop_w) begin
                            if (rsp_needs_dat_beat(tx_rsp_fifo_dout_w.rsp_op)) begin
                                tx_st_q           <= TX_RSP_DATA;
                                tx_pend_data_q    <= tx_rsp_fifo_dout_w.data;
                                tx_pend_txn_q     <= tx_rsp_fifo_dout_w.txn_id;
                                tx_pend_addr_q    <= tx_rsp_fifo_dout_w.addr;
                                tx_pend_poison_q  <= tx_rsp_fifo_dout_w.poison;
                                tx_pend_dst_die_q <= !local_die_id;
                            end
                        end else if (tx_req_fifo_pop_w) begin
                            fwd_reqs_cnt_q <= fwd_reqs_cnt_q + 32'd1;
                            // Track outbound request src_node for cross-die response routing
                            trk_table_q[tx_req_fifo_dout_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].valid         <= 1'b1;
                            trk_table_q[tx_req_fifo_dout_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].txn_id        <= tx_req_fifo_dout_w.txn_id;
                            trk_table_q[tx_req_fifo_dout_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].orig_src_node <= tx_req_fifo_dout_w.src_node;
                            trk_table_q[tx_req_fifo_dout_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].addr          <= tx_req_fifo_dout_w.addr;
                            if (req_needs_dat_beat(tx_req_fifo_dout_w.op)) begin
                                tx_st_q           <= TX_REQ_DATA;
                                tx_pend_data_q    <= tx_req_fifo_dout_w.wdata;
                                tx_pend_txn_q     <= tx_req_fifo_dout_w.txn_id;
                                tx_pend_addr_q    <= tx_req_fifo_dout_w.addr;
                                tx_pend_poison_q  <= tx_req_fifo_dout_w.poison;
                                tx_pend_dst_die_q <= !local_die_id;
                            end
                        end
                    end
                endcase
            end

            // RX 2-beat header capture and retirement
            if (fdi_rx_in.valid && fdi_rx_ready) begin
                hops_inc = hops_inc + 32'd1;
                if ((fdi_rx_in.slot_type == UCIE_SLOT_COH_REQ) && fdi_rx_in.payload[147]) begin
                    rx_req_pend_valid_q       <= 1'b1;
                    rx_req_pend_q.valid       <= 1'b1;
                    rx_req_pend_q.txn_id      <= fdi_rx_in.txn_id;
                    rx_req_pend_q.src_node    <= fdi_rx_in.payload[132:128];
                    rx_req_pend_q.src_die     <= fdi_rx_in.src_die;
                    rx_req_pend_q.op          <= coh_req_op_e'(fdi_rx_in.coh_op);
                    rx_req_pend_q.amo_op      <= l2_amo_op_e'(fdi_rx_in.payload[138:135]);
                    rx_req_pend_q.dtype       <= l2_dtype_e'(fdi_rx_in.payload[141:139]);
                    rx_req_pend_q.addr        <= fdi_rx_in.addr;
                    rx_req_pend_q.sector_mask <= fdi_rx_in.payload[134:133];
                    rx_req_pend_q.wdata       <= '0;
                    rx_req_pend_q.cmp_data    <= fdi_rx_in.payload[127:64];
                    rx_req_pend_q.mig_part_id <= fdi_rx_in.payload[144:142];
                    rx_req_pend_q.qos         <= fdi_rx_in.payload[146:145];
                    rx_req_pend_q.poison      <= fdi_rx_in.poison;
                end else if ((fdi_rx_in.slot_type == UCIE_SLOT_COH_RSP) && fdi_rx_in.payload[18]) begin
                    rx_rsp_pend_valid_q       <= 1'b1;
                    rx_rsp_pend_q.valid       <= 1'b1;
                    rx_rsp_pend_q.txn_id      <= fdi_rx_in.txn_id;
                    rx_rsp_pend_q.src_node    <= fdi_rx_in.payload[4:0];
                    rx_rsp_pend_q.dst_node    <= fdi_rx_in.payload[9:5];
                    rx_rsp_pend_q.rsp_op      <= coh_rsp_op_e'(fdi_rx_in.coh_op[3:0]);
                    rx_rsp_pend_q.grant_state <= moesi_stable_e'(fdi_rx_in.payload[12:10]);
                    rx_rsp_pend_q.addr        <= fdi_rx_in.addr;
                    rx_rsp_pend_q.data        <= '0;
                    rx_rsp_pend_q.sector_mask <= fdi_rx_in.payload[14:13];
                    rx_rsp_pend_q.dirty       <= fdi_rx_in.payload[15];
                    rx_rsp_pend_q.ecc_ce      <= fdi_rx_in.payload[16];
                    rx_rsp_pend_q.ecc_ue      <= fdi_rx_in.payload[17];
                    rx_rsp_pend_q.poison      <= fdi_rx_in.poison;
                end else if (fdi_rx_in.slot_type == UCIE_SLOT_COH_DAT) begin
                    if (fdi_rx_in.coh_op == 5'd0) begin
                        rx_req_pend_valid_q <= 1'b0;
                    end else begin
                        rx_rsp_pend_valid_q <= 1'b0;
                    end
                end

                // Clear tracker entry when matching response returns from remote die
                if (rx_rsp_fifo_push_w) begin
                    if (trk_table_q[rx_rsp_fifo_din_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].valid &&
                        (trk_table_q[rx_rsp_fifo_din_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].txn_id == rx_rsp_fifo_din_w.txn_id)) begin
                        trk_table_q[rx_rsp_fifo_din_w.txn_id[$clog2(TRK_ENTRIES)-1:0]].valid <= 1'b0;
                    end
                end
            end

            if (hops_inc != 32'd0) begin
                d2d_hops_cnt_q <= d2d_hops_cnt_q + hops_inc;
            end
        end
    end

    assign remote_fwd_reqs_out = fwd_reqs_cnt_q;
    assign d2d_coh_hops_out    = d2d_hops_cnt_q;

    `UNUSED_VAR (trk_table_q[0].orig_src_node)
    `UNUSED_VAR (trk_table_q[0].addr)

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset) begin
            assert (!((tx_st_q != TX_IDLE) && !fdi_tx_out.valid && ucie_link_up && dual_die_en))
                else $error("VX_ucie_home_proxy: pending data beat must drive fdi_tx_out.valid");
            assert (!(rx_req_pend_valid_q && (fdi_rx_in.valid && fdi_rx_ready && (fdi_rx_in.slot_type == UCIE_SLOT_COH_REQ))))
                else $error("VX_ucie_home_proxy: overlapping 2-beat REQ header");
            assert (!(rx_rsp_pend_valid_q && (fdi_rx_in.valid && fdi_rx_ready && (fdi_rx_in.slot_type == UCIE_SLOT_COH_RSP))))
                else $error("VX_ucie_home_proxy: overlapping 2-beat RSP header");
        end
    end
`endif

endmodule
