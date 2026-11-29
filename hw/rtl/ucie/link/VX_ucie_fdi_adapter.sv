// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_fdi_adapter #(
    parameter int NUM_VCS     = VX_ucie_pkg::UCIE_CREDIT_VCS,
    parameter int CREDIT_INIT = VX_ucie_pkg::UCIE_CREDIT_INIT,
    parameter int TX_FIFO_DEP = 8,
    parameter int RX_FIFO_DEP = 8
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              link_up,
    input  logic                              credit_reset,
    input  VX_ucie_pkg::ucie_proto_e          active_proto,
    // Protocol-layer FDI TX/RX interface
    input  VX_ucie_pkg::ucie_fdi_flit_t       fdi_tx_in,
    output logic                              fdi_tx_ready,
    output VX_ucie_pkg::ucie_fdi_flit_t       fdi_rx_out,
    input  logic                              fdi_rx_ready,
    // Framed slot stream to VX_ucie_flit_framer
    output logic                              framer_slot_valid,
    input  logic                              framer_slot_ready,
    output VX_ucie_pkg::ucie_fdi_flit_t       framer_slot_out,
    output VX_ucie_pkg::ucie_proto_e          framer_proto_out,
    // Deframed slot stream from VX_ucie_flit_deframer
    input  logic                              deframer_slot_valid,
    output logic                              deframer_slot_ready,
    input  VX_ucie_pkg::ucie_fdi_flit_t       deframer_slot_in,
    // Credit return & ACK/NAK link-header interface
    input  logic                              rx_cred_ret_valid,
    input  logic [NUM_VCS-1:0][3:0]           rx_cred_ret_vec,
    input  logic                              tx_hdr_cred_ret_ack,
    output logic [NUM_VCS-1:0][3:0]           tx_hdr_cred_ret_vec,
    output logic                              credit_ret_urgent,
    // Telemetry
    output logic [NUM_VCS-1:0][VX_ucie_pkg::UCIE_CREDIT_CNT_W-1:0] tx_credits_avail,
    output logic [31:0]                       credit_stalls_out,
    output logic [31:0]                       fdi_tx_slots_out,
    output logic [31:0]                       fdi_rx_slots_out
);
    import VX_ucie_pkg::*;

    localparam int VC_W  = $clog2(NUM_VCS);
    localparam int FDI_W = $bits(ucie_fdi_flit_t);

    // TX elastic buffering per FDI slot
    logic                  tx_fifo_push_w;
    logic                  tx_fifo_pop_w;
    logic                  tx_fifo_empty_w;
    logic                  tx_fifo_full_w;
    ucie_fdi_flit_t        tx_fifo_dout_w;
    logic [$clog2(TX_FIFO_DEP):0] nc_tx_size_w;

    // RX elastic buffering per FDI slot
    logic                  rx_fifo_push_w;
    logic                  rx_fifo_pop_w;
    logic                  rx_fifo_empty_w;
    logic                  rx_fifo_full_w;
    ucie_fdi_flit_t        rx_fifo_dout_w;
    logic [$clog2(RX_FIFO_DEP):0] nc_rx_size_w;

    // Credit manager signals
    logic [NUM_VCS-1:0]    tx_vc_has_credit_w;
    logic                  tx_consume_en_w;
    logic [VC_W-1:0]       tx_consume_vc_w;
    logic                  rx_release_en_w;
    logic [VC_W-1:0]       rx_release_vc_w;
    logic                  tx_stall_sample_w;
    logic [31:0]           nc_consumed_w;
    logic [31:0]           nc_returned_w;

    // Map slot_type to VC if vc_id is unpopulated, else honor vc_id
    function automatic logic [VC_W-1:0] resolve_vc(
        input ucie_fdi_flit_t f
    );
        logic nc_meta;
        nc_meta = &{1'b0, f.valid, f.src_die, f.dst_die, f.txn_id, f.addr, f.coh_op, f.poison, f.payload};
        if (nc_meta) begin
            return VC_W'(0);
        end
        case (f.slot_type)
            UCIE_SLOT_COH_REQ: return VC_W'(0);
            UCIE_SLOT_COH_SNP: return VC_W'(1);
            UCIE_SLOT_COH_RSP: return VC_W'(2);
            UCIE_SLOT_COH_DAT: return VC_W'(3);
            default:           return f.vc_id[VC_W-1:0];
        endcase
    endfunction

    logic [VC_W-1:0] tx_head_vc_w;
    logic            tx_head_has_cred_w;
    logic            nc_tx_alm_empty_w;
    logic            nc_tx_alm_full_w;
    logic            nc_rx_alm_empty_w;
    logic            nc_rx_alm_full_w;

    assign fdi_tx_ready   = link_up && !tx_fifo_full_w;
    assign tx_fifo_push_w = fdi_tx_in.valid && fdi_tx_ready;

    VX_fifo_queue #(
        .DATAW   (FDI_W),
        .DEPTH   (TX_FIFO_DEP),
        .OUT_REG (0)
    ) u_tx_fdi_fifo (
        .clk       (clk),
        .reset     (reset || credit_reset),
        .push      (tx_fifo_push_w),
        .pop       (tx_fifo_pop_w),
        .data_in   (fdi_tx_in),
        .data_out  (tx_fifo_dout_w),
        .empty     (tx_fifo_empty_w),
        .alm_empty (nc_tx_alm_empty_w),
        .full      (tx_fifo_full_w),
        .alm_full  (nc_tx_alm_full_w),
        .size      (nc_tx_size_w)
    );
    `UNUSED_VAR (nc_tx_alm_empty_w)
    `UNUSED_VAR (nc_tx_alm_full_w)
    `UNUSED_VAR (nc_tx_size_w)

    assign tx_head_vc_w       = resolve_vc(tx_fifo_dout_w);
    assign tx_head_has_cred_w = tx_vc_has_credit_w[tx_head_vc_w];
    assign framer_slot_valid  = link_up && !tx_fifo_empty_w && tx_head_has_cred_w;
    assign framer_slot_out    = tx_fifo_dout_w;
    assign framer_proto_out   = (active_proto == UCIE_PROTO_NOP) ? UCIE_PROTO_CXL_CACHE : active_proto;
    assign tx_fifo_pop_w      = framer_slot_valid && framer_slot_ready;

    assign tx_consume_en_w    = tx_fifo_pop_w;
    assign tx_consume_vc_w    = tx_head_vc_w;
    assign tx_stall_sample_w  = !tx_fifo_empty_w && !tx_head_has_cred_w;

    // RX buffering and credit release when downstream accepts an RX FDI slot
    assign deframer_slot_ready = !rx_fifo_full_w;
    assign rx_fifo_push_w      = deframer_slot_valid && deframer_slot_ready && deframer_slot_in.valid;

    VX_fifo_queue #(
        .DATAW   (FDI_W),
        .DEPTH   (RX_FIFO_DEP),
        .OUT_REG (0)
    ) u_rx_fdi_fifo (
        .clk       (clk),
        .reset     (reset || credit_reset),
        .push      (rx_fifo_push_w),
        .pop       (rx_fifo_pop_w),
        .data_in   (deframer_slot_in),
        .data_out  (rx_fifo_dout_w),
        .empty     (rx_fifo_empty_w),
        .alm_empty (nc_rx_alm_empty_w),
        .full      (rx_fifo_full_w),
        .alm_full  (nc_rx_alm_full_w),
        .size      (nc_rx_size_w)
    );
    `UNUSED_VAR (nc_rx_alm_empty_w)
    `UNUSED_VAR (nc_rx_alm_full_w)
    `UNUSED_VAR (nc_rx_size_w)

    always_comb begin
        fdi_rx_out       = '0;
        fdi_rx_out       = rx_fifo_dout_w;
        fdi_rx_out.valid = !rx_fifo_empty_w;
    end

    assign rx_fifo_pop_w   = !rx_fifo_empty_w && fdi_rx_ready;
    assign rx_release_en_w = rx_fifo_pop_w;
    assign rx_release_vc_w = resolve_vc(rx_fifo_dout_w);

    VX_ucie_credit_mgr #(
        .NUM_VCS     (NUM_VCS),
        .CREDIT_INIT (CREDIT_INIT)
    ) u_credit_mgr (
        .clk                  (clk),
        .reset                (reset),
        .link_up              (link_up),
        .credit_reset         (credit_reset),
        .tx_consume_en        (tx_consume_en_w),
        .tx_consume_vc        (tx_consume_vc_w),
        .tx_vc_has_credit     (tx_vc_has_credit_w),
        .tx_credits_avail     (tx_credits_avail),
        .rx_ret_valid         (rx_cred_ret_valid),
        .rx_ret_credits       (rx_cred_ret_vec),
        .rx_release_en        (rx_release_en_w),
        .rx_release_vc        (rx_release_vc_w),
        .tx_hdr_ret_ack       (tx_hdr_cred_ret_ack),
        .tx_hdr_ret_vec       (tx_hdr_cred_ret_vec),
        .credit_ret_urgent    (credit_ret_urgent),
        .tx_stall_sample      (tx_stall_sample_w),
        .credit_stalls_out    (credit_stalls_out),
        .credits_consumed_out (nc_consumed_w),
        .credits_returned_out (nc_returned_w)
    );
    `UNUSED_VAR (nc_consumed_w)
    `UNUSED_VAR (nc_returned_w)

    logic [31:0] tx_slot_cnt_q;
    logic [31:0] rx_slot_cnt_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            tx_slot_cnt_q <= 32'd0;
            rx_slot_cnt_q <= 32'd0;
        end else begin
            if (tx_fifo_push_w) begin
                tx_slot_cnt_q <= tx_slot_cnt_q + 32'd1;
            end
            if (rx_fifo_pop_w) begin
                rx_slot_cnt_q <= rx_slot_cnt_q + 32'd1;
            end
        end
    end

    assign fdi_tx_slots_out = tx_slot_cnt_q;
    assign fdi_rx_slots_out = rx_slot_cnt_q;

endmodule
