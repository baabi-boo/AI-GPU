// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_ucie_credit_mgr #(
    parameter int NUM_VCS     = VX_ucie_pkg::UCIE_CREDIT_VCS,
    parameter int CREDIT_INIT = VX_ucie_pkg::UCIE_CREDIT_INIT,
    parameter int CNT_W       = VX_ucie_pkg::UCIE_CREDIT_CNT_W
) (
    input  logic                                clk,
    input  logic                                reset,
    input  logic                                link_up,
    input  logic                                credit_reset,
    // TX credit consumption (when FDI adapter accepts an outgoing slot)
    input  logic                                tx_consume_en,
    input  logic [$clog2(NUM_VCS)-1:0]          tx_consume_vc,
    output logic [NUM_VCS-1:0]                  tx_vc_has_credit,
    output logic [NUM_VCS-1:0][CNT_W-1:0]       tx_credits_avail,
    // RX credit return reception from remote peer's flit header
    input  logic                                rx_ret_valid,
    input  logic [NUM_VCS-1:0][3:0]             rx_ret_credits,
    // Local RX buffer release -> pending credits to return to remote peer
    input  logic                                rx_release_en,
    input  logic [$clog2(NUM_VCS)-1:0]          rx_release_vc,
    // Credit return vector drained onto outgoing TX flit header
    input  logic                                tx_hdr_ret_ack,
    output logic [NUM_VCS-1:0][3:0]             tx_hdr_ret_vec,
    output logic                                credit_ret_urgent,
    // Telemetry
    input  logic                                tx_stall_sample,
    output logic [31:0]                         credit_stalls_out,
    output logic [31:0]                         credits_consumed_out,
    output logic [31:0]                         credits_returned_out
);
    `STATIC_ASSERT(NUM_VCS == 4, ("UCIe credit manager requires 4 virtual channels"))
    `STATIC_ASSERT(CREDIT_INIT > 0 && CREDIT_INIT <= 31, ("CREDIT_INIT out of range"))

    localparam int VC_W = $clog2(NUM_VCS);

    logic [NUM_VCS-1:0][CNT_W-1:0] tx_cred_q;
    logic [NUM_VCS-1:0][CNT_W-1:0] rx_pend_ret_q;
    logic [NUM_VCS-1:0][3:0]       hdr_ret_grant_w;
    logic [NUM_VCS-1:0][31:0]      vc_consumed_q;
    logic [NUM_VCS-1:0][31:0]      vc_returned_q;
    logic [NUM_VCS-1:0][31:0]      vc_stalls_q;
    logic [NUM_VCS-1:0]            vc_overflow_err_q;
    logic [NUM_VCS-1:0]            vc_underflow_err_q;
    logic [31:0]                   stalls_q;
    logic [31:0]                   consumed_q;
    logic [31:0]                   returned_q;

    // Determine how many pending credits per VC can be encoded in the 4-bit header field
    always_comb begin
        credit_ret_urgent = 1'b0;
        for (int v = 0; v < NUM_VCS; ++v) begin
            if (rx_pend_ret_q[v] >= CNT_W'(15)) begin
                hdr_ret_grant_w[v] = 4'd15;
            end else begin
                hdr_ret_grant_w[v] = rx_pend_ret_q[v][3:0];
            end
            if (rx_pend_ret_q[v] >= CNT_W'(CREDIT_INIT >> 1)) begin
                credit_ret_urgent = 1'b1;
            end
        end
    end

    assign tx_hdr_ret_vec   = hdr_ret_grant_w;
    assign tx_credits_avail = tx_cred_q;

    genvar g_vc;
    generate
        for (g_vc = 0; g_vc < NUM_VCS; ++g_vc) begin : g_vc_avail
            assign tx_vc_has_credit[g_vc] = link_up && (tx_cred_q[g_vc] != {CNT_W{1'b0}});
        end
    endgenerate

    always_ff @(posedge clk) begin
        if (reset || credit_reset) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                tx_cred_q[v]          <= CNT_W'(CREDIT_INIT);
                rx_pend_ret_q[v]      <= {CNT_W{1'b0}};
                vc_consumed_q[v]      <= 32'd0;
                vc_returned_q[v]      <= 32'd0;
                vc_stalls_q[v]        <= 32'd0;
                vc_overflow_err_q[v]  <= 1'b0;
                vc_underflow_err_q[v] <= 1'b0;
            end
            stalls_q   <= 32'd0;
            consumed_q <= 32'd0;
            returned_q <= 32'd0;
        end else begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                logic                    dec_en;
                logic [CNT_W-1:0]        inc_val;
                logic [CNT_W:0]          tx_sum;
                logic                    rel_en;
                logic [CNT_W-1:0]        sent_val;
                logic [CNT_W:0]          rx_sum;

                dec_en   = tx_consume_en && (tx_consume_vc == VC_W'(v)) && (tx_cred_q[v] != {CNT_W{1'b0}});
                inc_val  = rx_ret_valid ? {1'b0, rx_ret_credits[v]} : {CNT_W{1'b0}};
                tx_sum   = {1'b0, tx_cred_q[v]} + {1'b0, inc_val} - {{CNT_W{1'b0}}, dec_en};

                if (tx_consume_en && (tx_consume_vc == VC_W'(v)) && (tx_cred_q[v] == {CNT_W{1'b0}})) begin
                    vc_underflow_err_q[v] <= 1'b1;
                end

                if (tx_sum > (CNT_W+1)'(CREDIT_INIT)) begin
                    tx_cred_q[v]         <= CNT_W'(CREDIT_INIT);
                    vc_overflow_err_q[v] <= 1'b1;
                end else begin
                    tx_cred_q[v] <= tx_sum[CNT_W-1:0];
                end

                rel_en   = rx_release_en && (rx_release_vc == VC_W'(v));
                sent_val = tx_hdr_ret_ack ? {1'b0, hdr_ret_grant_w[v]} : {CNT_W{1'b0}};
                rx_sum   = {1'b0, rx_pend_ret_q[v]} + {{CNT_W{1'b0}}, rel_en} - {1'b0, sent_val};

                if (rx_sum > (CNT_W+1)'(CREDIT_INIT)) begin
                    rx_pend_ret_q[v] <= CNT_W'(CREDIT_INIT);
                end else begin
                    rx_pend_ret_q[v] <= rx_sum[CNT_W-1:0];
                end

                if (dec_en) begin
                    vc_consumed_q[v] <= vc_consumed_q[v] + 32'd1;
                end
                if (rel_en) begin
                    vc_returned_q[v] <= vc_returned_q[v] + 32'd1;
                end
                if (tx_stall_sample && link_up && (tx_consume_vc == VC_W'(v))) begin
                    vc_stalls_q[v] <= vc_stalls_q[v] + 32'd1;
                end
            end

            if (tx_stall_sample && link_up) begin
                stalls_q <= stalls_q + 32'd1;
            end
            if (tx_consume_en) begin
                consumed_q <= consumed_q + 32'd1;
            end
            if (rx_release_en) begin
                returned_q <= returned_q + 32'd1;
            end
        end
    end

    assign credit_stalls_out    = stalls_q;
    assign credits_consumed_out = consumed_q;
    assign credits_returned_out = returned_q;

    `UNUSED_VAR (vc_consumed_q)
    `UNUSED_VAR (vc_returned_q)
    `UNUSED_VAR (vc_stalls_q)
    `UNUSED_VAR (vc_overflow_err_q)
    `UNUSED_VAR (vc_underflow_err_q)

`ifdef ASSERTIONS
    always_ff @(posedge clk) begin
        if (!reset && !credit_reset) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                assert (tx_cred_q[v] <= CNT_W'(CREDIT_INIT))
                    else $error("VX_ucie_credit_mgr: TX credit overflow on VC %0d", v);
                assert (rx_pend_ret_q[v] <= CNT_W'(CREDIT_INIT))
                    else $error("VX_ucie_credit_mgr: RX pending credit overflow on VC %0d", v);
            end
        end
    end
`endif

endmodule
