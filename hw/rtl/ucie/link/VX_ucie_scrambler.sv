// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_scrambler #(
    parameter int DATA_W           = VX_ucie_pkg::UCIE_SUBFLIT_BITS,
    parameter logic [22:0] LFSR_SEED = 23'h5A_A55A
) (
    input  logic                clk,
    input  logic                reset,
    input  logic                scramble_en,
    input  logic                lfsr_sync,
    // TX scrambling channel
    input  logic                tx_valid,
    input  logic                tx_ready,
    input  logic                tx_bypass,
    input  logic [DATA_W-1:0]   tx_data_in,
    output logic [DATA_W-1:0]   tx_data_out,
    // RX descrambling channel
    input  logic                rx_valid,
    input  logic                rx_ready,
    input  logic                rx_bypass,
    input  logic [DATA_W-1:0]   rx_data_in,
    output logic [DATA_W-1:0]   rx_data_out,
    // Status
    output logic [22:0]         tx_lfsr_state,
    output logic [22:0]         rx_lfsr_state
);
    `STATIC_ASSERT((DATA_W % 8) == 0, ("DATA_W must be byte-aligned"))

    // 23-bit UCIe/PCIe-class PRBS polynomial: x^23 + x^21 + x^16 + x^8 + x^5 + x^2 + 1
    function automatic void step_lfsr_512b(
        input  logic [22:0]       lfsr_in,
        output logic [DATA_W-1:0] prbs_mask,
        output logic [22:0]       lfsr_next
    );
        logic [22:0] st;
        logic        fb;
        st = lfsr_in;
        for (int b = 0; b < DATA_W; ++b) begin
            prbs_mask[b] = st[22];
            fb           = st[22];
            st           = {st[21:0], 1'b0};
            if (fb) begin
                st = st ^ 23'b010_0001_0000_0001_0010_0101;
            end
        end
        lfsr_next = (st == 23'd0) ? LFSR_SEED : st;
    endfunction

    logic [22:0]       tx_lfsr_q;
    logic [22:0]       rx_lfsr_q;
    logic [DATA_W-1:0] tx_prbs_w;
    logic [22:0]       tx_lfsr_next_w;
    logic [DATA_W-1:0] rx_prbs_w;
    logic [22:0]       rx_lfsr_next_w;

    always_comb begin
        step_lfsr_512b(tx_lfsr_q, tx_prbs_w, tx_lfsr_next_w);
        step_lfsr_512b(rx_lfsr_q, rx_prbs_w, rx_lfsr_next_w);

        if (scramble_en && tx_valid && !tx_bypass) begin
            tx_data_out = tx_data_in ^ tx_prbs_w;
        end else begin
            tx_data_out = tx_data_in;
        end

        if (scramble_en && rx_valid && !rx_bypass) begin
            rx_data_out = rx_data_in ^ rx_prbs_w;
        end else begin
            rx_data_out = rx_data_in;
        end
    end

    always_ff @(posedge clk) begin
        if (reset || lfsr_sync) begin
            tx_lfsr_q <= LFSR_SEED;
            rx_lfsr_q <= LFSR_SEED;
        end else begin
            if (scramble_en && tx_valid && tx_ready && !tx_bypass) begin
                tx_lfsr_q <= tx_lfsr_next_w;
            end
            if (scramble_en && rx_valid && rx_ready && !rx_bypass) begin
                rx_lfsr_q <= rx_lfsr_next_w;
            end
        end
    end

    assign tx_lfsr_state = tx_lfsr_q;
    assign rx_lfsr_state = rx_lfsr_q;

endmodule
