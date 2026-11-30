// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_rdi_adapter (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              link_reset,
    input  logic                              link_up,
    input  logic                              tx_train_idle_en,
    input  logic                              scramble_en,
    input  logic                              lfsr_sync,
    // Link-layer 256B flit TX -> RDI 512b sub-flit serializer
    input  logic                              tx_flit_valid,
    output logic                              tx_flit_ready,
    input  VX_ucie_pkg::ucie_flit_256b_t      tx_flit_in,
    // RDI 512b sub-flit deserializer -> Link-layer 256B flit RX
    output logic                              rx_flit_valid,
    input  logic                              rx_flit_ready,
    output VX_ucie_pkg::ucie_flit_256b_t      rx_flit_out,
    // PHY-facing RDI ports
    output VX_ucie_pkg::ucie_rdi_flit_t       rdi_tx_out,
    input  logic                              rdi_tx_ready,
    input  VX_ucie_pkg::ucie_rdi_flit_t       rdi_rx_in,
    output logic                              rdi_rx_ready,
    // Diagnostics
    output logic [31:0]                       rdi_tx_subflits_out,
    output logic [31:0]                       rdi_rx_subflits_out
);
    import VX_ucie_pkg::*;

    // TX state: idle or streaming chunks 0..3 of latched 256B flit
    logic            tx_busy_q;
    ucie_flit_256b_t tx_hold_q;
    logic [1:0]      tx_chunk_q;
    logic            tx_is_ctrl_only_q;

    // RX reassembly buffer for 4 x 512b chunks -> 1 x 256B flit
    ucie_flit_256b_t rx_assy_q;
    logic [1:0]      rx_exp_chunk_q;
    logic            rx_out_valid_q;
    ucie_flit_256b_t rx_out_hold_q;

    logic [31:0]     tx_sub_cnt_q;
    logic [31:0]     rx_sub_cnt_q;

    // Scrambler instance for 512b RDI data chunks
    logic [UCIE_SUBFLIT_BITS-1:0] tx_scr_data_w;
    logic [UCIE_SUBFLIT_BITS-1:0] rx_dscr_data_w;
    logic                         tx_scr_valid_w;
    logic                         tx_scr_bypass_w;
    logic [UCIE_SUBFLIT_BITS-1:0] tx_raw_chunk_w;
    logic                         rx_scr_valid_w;
    logic                         rx_scr_bypass_w;
    logic [22:0]                  nc_tx_lfsr_w;
    logic [22:0]                  nc_rx_lfsr_w;

    // Select raw TX chunk
    logic rx_ctrl_only_w;
    always_comb begin
        tx_raw_chunk_w  = tx_hold_q.slots[tx_chunk_q];
        tx_scr_valid_w  = tx_busy_q && !tx_is_ctrl_only_q;
        tx_scr_bypass_w = tx_is_ctrl_only_q || tx_train_idle_en;
        rx_ctrl_only_w  = rdi_rx_in.sop && rdi_rx_in.eop && (rdi_rx_in.is_ack || rdi_rx_in.is_nak);
        rx_scr_valid_w  = rdi_rx_in.valid && rdi_rx_ready && !rdi_rx_in.is_idle && !rx_ctrl_only_w;
        rx_scr_bypass_w = rdi_rx_in.is_idle || rx_ctrl_only_w;
    end

    VX_ucie_scrambler #(
        .DATA_W (UCIE_SUBFLIT_BITS)
    ) u_scrambler (
        .clk           (clk),
        .reset         (reset),
        .scramble_en   (scramble_en),
        .lfsr_sync     (lfsr_sync),
        .tx_valid      (tx_scr_valid_w),
        .tx_ready      (rdi_tx_ready),
        .tx_bypass     (tx_scr_bypass_w),
        .tx_data_in    (tx_raw_chunk_w),
        .tx_data_out   (tx_scr_data_w),
        .rx_valid      (rx_scr_valid_w),
        .rx_ready      (rdi_rx_ready),
        .rx_bypass     (rx_scr_bypass_w),
        .rx_data_in    (rdi_rx_in.data_chunk),
        .rx_data_out   (rx_dscr_data_w),
        .tx_lfsr_state (nc_tx_lfsr_w),
        .rx_lfsr_state (nc_rx_lfsr_w)
    );
    `UNUSED_VAR (nc_tx_lfsr_w)
    `UNUSED_VAR (nc_rx_lfsr_w)

    assign tx_flit_ready = !tx_busy_q && link_up;

    // Drive RDI TX output
    always_comb begin
        rdi_tx_out = '0;
        if (tx_busy_q) begin
            rdi_tx_out.valid      = 1'b1;
            rdi_tx_out.is_idle    = 1'b0;
            rdi_tx_out.is_ack     = tx_hold_q.hdr.ack_valid;
            rdi_tx_out.is_nak     = tx_hold_q.hdr.nak_valid;
            rdi_tx_out.seq_num    = tx_hold_q.hdr.seq_num;
            rdi_tx_out.ack_seq    = tx_hold_q.hdr.ack_seq;
            rdi_tx_out.credit_ret = tx_hold_q.hdr.credit_return;
            rdi_tx_out.data_chunk = tx_scr_data_w;
            rdi_tx_out.chunk_idx  = tx_is_ctrl_only_q ? 2'd0 : tx_chunk_q;
            rdi_tx_out.sop        = tx_is_ctrl_only_q || (tx_chunk_q == 2'd0);
            rdi_tx_out.eop        = tx_is_ctrl_only_q || (tx_chunk_q == 2'd3);
            rdi_tx_out.crc16      = tx_hold_q.hdr.hdr_crc16;
            rdi_tx_out.crc32      = tx_hold_q.trailer_crc32;
        end else if (tx_train_idle_en) begin
            rdi_tx_out.valid      = 1'b1;
            rdi_tx_out.is_idle    = 1'b1;
            rdi_tx_out.sop        = 1'b1;
            rdi_tx_out.eop        = 1'b1;
            rdi_tx_out.data_chunk = {16{32'h0B0B_BCBC}};
        end
    end

    // RDI RX readiness: ready unless output holding register is full and stalled
    assign rdi_rx_ready  = !rx_out_valid_q || rx_flit_ready;
    assign rx_flit_valid = rx_out_valid_q;
    assign rx_flit_out   = rx_out_hold_q;
    `UNUSED_VAR (tx_hold_q.valid)

    always_ff @(posedge clk) begin
        if (reset) begin
            tx_busy_q         <= 1'b0;
            tx_hold_q         <= '0;
            tx_chunk_q        <= 2'd0;
            tx_is_ctrl_only_q <= 1'b0;
            rx_assy_q         <= '0;
            rx_exp_chunk_q    <= 2'd0;
            rx_out_valid_q    <= 1'b0;
            rx_out_hold_q     <= '0;
            tx_sub_cnt_q      <= 32'd0;
            rx_sub_cnt_q      <= 32'd0;
        end else if (link_reset) begin
            tx_busy_q         <= 1'b0;
            tx_hold_q         <= '0;
            tx_chunk_q        <= 2'd0;
            tx_is_ctrl_only_q <= 1'b0;
            rx_assy_q         <= '0;
            rx_exp_chunk_q    <= 2'd0;
            rx_out_valid_q    <= 1'b0;
            rx_out_hold_q     <= '0;
        end else begin
            // TX serialization
            if (!tx_busy_q) begin
                if (tx_flit_valid && tx_flit_ready && tx_flit_in.valid) begin
                    tx_busy_q         <= 1'b1;
                    tx_hold_q         <= tx_flit_in;
                    tx_chunk_q        <= 2'd0;
                    tx_is_ctrl_only_q <= (tx_flit_in.hdr.slot_valid_mask == 4'b0000);
                end
            end else if (rdi_tx_ready) begin
                tx_sub_cnt_q <= tx_sub_cnt_q + 32'd1;
                if (tx_is_ctrl_only_q || (tx_chunk_q == 2'd3)) begin
                    tx_busy_q  <= 1'b0;
                    tx_chunk_q <= 2'd0;
                end else begin
                    tx_chunk_q <= tx_chunk_q + 2'd1;
                end
            end

            // RX holding register drain
            if (rx_out_valid_q && rx_flit_ready) begin
                rx_out_valid_q <= 1'b0;
            end

            // RX deserialization
            if (rdi_rx_in.valid && rdi_rx_ready && !rdi_rx_in.is_idle) begin
                rx_sub_cnt_q <= rx_sub_cnt_q + 32'd1;
                if (rdi_rx_in.sop && rdi_rx_in.eop && (rdi_rx_in.is_ack || rdi_rx_in.is_nak)) begin
                    // 1-cycle standalone ACK/NAK control flit
                    ucie_flit_256b_t ctrl_flit;
                    ctrl_flit                   = '0;
                    ctrl_flit.valid             = 1'b1;
                    ctrl_flit.hdr.proto         = UCIE_PROTO_MGMT;
                    ctrl_flit.hdr.seq_num       = rdi_rx_in.seq_num;
                    ctrl_flit.hdr.ack_seq       = rdi_rx_in.ack_seq;
                    ctrl_flit.hdr.ack_valid     = rdi_rx_in.is_ack;
                    ctrl_flit.hdr.nak_valid     = rdi_rx_in.is_nak;
                    ctrl_flit.hdr.credit_return = rdi_rx_in.credit_ret;
                    ctrl_flit.hdr.hdr_crc16     = rdi_rx_in.crc16;
                    ctrl_flit.trailer_crc32     = rdi_rx_in.crc32;
                    rx_out_hold_q               <= ctrl_flit;
                    rx_out_valid_q              <= 1'b1;
                    rx_exp_chunk_q              <= 2'd0;
                end else begin
                    logic [1:0] cur_idx;
                    cur_idx = rdi_rx_in.sop ? 2'd0 : rdi_rx_in.chunk_idx;

                    if (rdi_rx_in.sop) begin
                        rx_assy_q          <= '0;
                        rx_assy_q.valid    <= 1'b1;
                        rx_assy_q.slots[0] <= rx_dscr_data_w;
                        rx_exp_chunk_q     <= 2'd1;
                    end else if (cur_idx == rx_exp_chunk_q) begin
                        rx_assy_q.slots[cur_idx] <= rx_dscr_data_w;
                        if (rdi_rx_in.eop || (cur_idx == 2'd3)) begin
                            ucie_flit_256b_t done_flit;
                            logic [18:0]     hdr_meta;
                            done_flit       = rx_assy_q;
                            done_flit.valid = 1'b1;
                            done_flit.slots[cur_idx] = rx_dscr_data_w;
                            // Recover exact header metadata carried in slots[3][254:236]
                            hdr_meta = done_flit.slots[3][254:236];
                            done_flit.hdr.proto           = ucie_proto_e'(hdr_meta[18:16]);
                            done_flit.hdr.slot_valid_mask = hdr_meta[15:12];
                            done_flit.hdr.slot_types      = hdr_meta[11:0];
                            done_flit.hdr.seq_num         = rdi_rx_in.seq_num;
                            done_flit.hdr.ack_seq         = rdi_rx_in.ack_seq;
                            done_flit.hdr.ack_valid       = rdi_rx_in.is_ack;
                            done_flit.hdr.nak_valid       = rdi_rx_in.is_nak;
                            done_flit.hdr.credit_return   = rdi_rx_in.credit_ret;
                            done_flit.hdr.hdr_crc16       = rdi_rx_in.crc16;
                            done_flit.trailer_crc32       = rdi_rx_in.crc32;
                            rx_out_hold_q  <= done_flit;
                            rx_out_valid_q <= 1'b1;
                            rx_exp_chunk_q <= 2'd0;
                        end else begin
                            rx_exp_chunk_q <= rx_exp_chunk_q + 2'd1;
                        end
                    end else begin
                        // Out-of-sync chunk recovery: wait for next SOP
                        rx_exp_chunk_q <= 2'd0;
                    end
                end
            end
        end
    end

    assign rdi_tx_subflits_out = tx_sub_cnt_q;
    assign rdi_rx_subflits_out = rx_sub_cnt_q;

endmodule
