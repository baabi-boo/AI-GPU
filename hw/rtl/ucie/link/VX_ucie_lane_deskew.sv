// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_lane_deskew #(
    parameter int NUM_GROUPS    = 4,
    parameter int ELASTIC_DEPTH = 8
) (
    input  logic                              clk,
    input  logic                              reset,
    input  logic                              link_enable,
    input  logic                              retrain_reset,
    // Incoming sub-flit from PHY/pin boundary
    input  VX_ucie_pkg::ucie_rdi_flit_t       phy_rx_in,
    output logic                              phy_rx_ready,
    // Deskewed sub-flit to RDI adapter
    output VX_ucie_pkg::ucie_rdi_flit_t       deskew_rx_out,
    input  logic                              deskew_rx_ready,
    // Alignment status
    output logic                              deskew_locked,
    output logic [NUM_GROUPS-1:0]             lane_group_aligned,
    output logic [3:0]                        measured_skew_cycles,
    output logic                              elastic_overflow,
    output logic                              elastic_underflow
);
    import VX_ucie_pkg::*;

    `STATIC_ASSERT(NUM_GROUPS == 4, ("UCIe lane deskew expects 4 x 128b lane groups"))
    `STATIC_ASSERT(`IS_POW2(ELASTIC_DEPTH) && (ELASTIC_DEPTH >= 4), ("ELASTIC_DEPTH must be pow2 >= 4"))

    localparam int PTR_W      = $clog2(ELASTIC_DEPTH);
    localparam int GROUP_BITS = UCIE_SUBFLIT_BITS / NUM_GROUPS; // 128b

    // Per-lane-group elastic buffer storing 128b slice + metadata
    localparam int ENTRY_W = GROUP_BITS + 1 + 1 + 1 + 1 + 1 + 2 +
                             UCIE_SEQ_W + UCIE_SEQ_W + (UCIE_CREDIT_VCS*4) +
                             UCIE_CRC16_W + UCIE_CRC32_W;

    logic [ENTRY_W-1:0] fifo_mem   [NUM_GROUPS][ELASTIC_DEPTH];
    logic [PTR_W-1:0]   wr_ptr_q   [NUM_GROUPS];
    logic [PTR_W-1:0]   rd_ptr_q   [NUM_GROUPS];
    logic [PTR_W:0]     occ_cnt_q  [NUM_GROUPS];
    logic [NUM_GROUPS-1:0] grp_aligned_q;
    logic               locked_q;
    logic               overflow_q;
    logic               underflow_q;
    logic [3:0]         skew_est_q;

    logic [NUM_GROUPS-1:0] grp_full_w;
    logic [NUM_GROUPS-1:0] grp_empty_w;
    logic                  all_nonempty_w;
    logic                  any_full_w;
    logic                  push_w;
    logic                  pop_w;

    genvar g;
    generate
        for (g = 0; g < NUM_GROUPS; ++g) begin : g_grp_flags
            assign grp_full_w[g]  = (occ_cnt_q[g] == (PTR_W+1)'(ELASTIC_DEPTH));
            assign grp_empty_w[g] = (occ_cnt_q[g] == {(PTR_W+1){1'b0}});
        end
    endgenerate

    assign all_nonempty_w = ~(|grp_empty_w);
    assign any_full_w     = |grp_full_w;

    assign phy_rx_ready = link_enable && !any_full_w;
    assign push_w       = phy_rx_in.valid && phy_rx_ready;
    assign pop_w        = all_nonempty_w && deskew_rx_ready;

    // Pack and unpack helper fields across group 0 (carries shared header metadata)
    logic [ENTRY_W-1:0] wr_word_w [NUM_GROUPS];
    logic [ENTRY_W-1:0] rd_word_w [NUM_GROUPS];

    always_comb begin
        for (int idx = 0; idx < NUM_GROUPS; ++idx) begin
            wr_word_w[idx] = {
                phy_rx_in.is_idle,
                phy_rx_in.is_ack,
                phy_rx_in.is_nak,
                phy_rx_in.sop,
                phy_rx_in.eop,
                phy_rx_in.chunk_idx,
                phy_rx_in.seq_num,
                phy_rx_in.ack_seq,
                phy_rx_in.credit_ret,
                phy_rx_in.crc16,
                phy_rx_in.crc32,
                phy_rx_in.data_chunk[idx*GROUP_BITS +: GROUP_BITS]
            };
            rd_word_w[idx] = fifo_mem[idx][rd_ptr_q[idx]];
        end
    end

    // Reconstruct aligned RDI sub-flit from group heads
    always_comb begin
        logic [GROUP_BITS-1:0] gdata [NUM_GROUPS];
        logic                  idle_0, ack_0, nak_0, sop_0, eop_0;
        logic [1:0]            cidx_0;
        logic [UCIE_SEQ_W-1:0] seq_0, acks_0;
        logic [UCIE_CREDIT_VCS-1:0][3:0] cred_0;
        logic [UCIE_CRC16_W-1:0] c16_0;
        logic [UCIE_CRC32_W-1:0] c32_0;

        deskew_rx_out = '0;
        idle_0        = 1'b0;
        ack_0         = 1'b0;
        nak_0         = 1'b0;
        sop_0         = 1'b0;
        eop_0         = 1'b0;
        cidx_0        = 2'd0;
        seq_0         = '0;
        acks_0        = '0;
        cred_0        = '0;
        c16_0         = '0;
        c32_0         = '0;
        for (int idx = 0; idx < NUM_GROUPS; ++idx) begin
            gdata[idx] = '0;
        end

        if (all_nonempty_w) begin
            {idle_0, ack_0, nak_0, sop_0, eop_0, cidx_0, seq_0, acks_0, cred_0, c16_0, c32_0, gdata[0]} = rd_word_w[0];
            for (int idx = 1; idx < NUM_GROUPS; ++idx) begin
                gdata[idx] = rd_word_w[idx][GROUP_BITS-1:0];
            end

            deskew_rx_out.valid      = 1'b1;
            deskew_rx_out.is_idle    = idle_0;
            deskew_rx_out.is_ack     = ack_0;
            deskew_rx_out.is_nak     = nak_0;
            deskew_rx_out.sop        = sop_0;
            deskew_rx_out.eop        = eop_0;
            deskew_rx_out.chunk_idx  = cidx_0;
            deskew_rx_out.seq_num    = seq_0;
            deskew_rx_out.ack_seq    = acks_0;
            deskew_rx_out.credit_ret = cred_0;
            deskew_rx_out.crc16      = c16_0;
            deskew_rx_out.crc32      = c32_0;
            deskew_rx_out.data_chunk = {gdata[3], gdata[2], gdata[1], gdata[0]};
        end
    end

    always_ff @(posedge clk) begin
        if (reset || retrain_reset) begin
            for (int idx = 0; idx < NUM_GROUPS; ++idx) begin
                wr_ptr_q[idx]      <= '0;
                rd_ptr_q[idx]      <= '0;
                occ_cnt_q[idx]     <= '0;
                grp_aligned_q[idx] <= 1'b0;
                for (int e = 0; e < ELASTIC_DEPTH; ++e) begin
                    fifo_mem[idx][e] <= '0;
                end
            end
            locked_q    <= 1'b1;
            overflow_q  <= 1'b0;
            underflow_q <= 1'b0;
            skew_est_q  <= 4'd0;
        end else begin
            for (int idx = 0; idx < NUM_GROUPS; ++idx) begin
                if (push_w) begin
                    fifo_mem[idx][wr_ptr_q[idx]] <= wr_word_w[idx];
                    wr_ptr_q[idx]                <= wr_ptr_q[idx] + PTR_W'(1);
                    grp_aligned_q[idx]           <= 1'b1;
                end
                if (pop_w) begin
                    rd_ptr_q[idx] <= rd_ptr_q[idx] + PTR_W'(1);
                end
                case ({push_w, pop_w})
                    2'b10:   occ_cnt_q[idx] <= occ_cnt_q[idx] + (PTR_W+1)'(1);
                    2'b01:   occ_cnt_q[idx] <= occ_cnt_q[idx] - (PTR_W+1)'(1);
                    default: occ_cnt_q[idx] <= occ_cnt_q[idx];
                endcase
            end

            if (phy_rx_in.valid && any_full_w) begin
                overflow_q <= 1'b1;
            end
            if (deskew_rx_ready && !all_nonempty_w && (|occ_cnt_q[0])) begin
                underflow_q <= 1'b1;
            end
            locked_q   <= link_enable;
            skew_est_q <= 4'(occ_cnt_q[0]);
        end
    end

    assign deskew_locked        = locked_q;
    assign lane_group_aligned   = grp_aligned_q;
    assign measured_skew_cycles = skew_est_q;
    assign elastic_overflow     = overflow_q;
    assign elastic_underflow    = underflow_q;

endmodule
