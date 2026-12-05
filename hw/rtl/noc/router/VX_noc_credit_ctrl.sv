// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Per-output-port, per-VC credit flow controller:
// - Initializes downstream credit counters to VC_DEPTH (default 16)
// - Decrements on crossbar flit dispatch, increments on upstream out_credit_ret
// - Handles simultaneous send + return in the same cycle without losing credits
// - Tracks per-port/per-VC minimum credit watermarks, total sent/returned counts,
//   peak in-flight occupancy, consecutive zero-credit backpressure streaks,
//   and credit conservation underflow/overflow fault flags.
module VX_noc_credit_ctrl #(
    parameter int NUM_PORTS = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int NUM_VCS   = VX_noc_pkg::NOC_NUM_VCS,
    parameter int VC_DEPTH  = VX_noc_pkg::NOC_CREDIT_DEPTH,
    parameter int CREDIT_W  = VX_noc_pkg::NOC_CREDIT_CNT_W
) (
    input  logic                                             clk,
    input  logic                                             reset,

    // Flit consume strobes (when crossbar dispatches a flit onto out_port/out_vc)
    input  logic [NUM_PORTS-1:0]                             flit_tx_valid,
    input  VX_noc_pkg::noc_vn_e [NUM_PORTS-1:0]              flit_tx_vc,

    // Upstream credit returns per output port and VC
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]                out_credit_ret,

    // Available downstream credits, watermarks, stall indicators, and fault diagnostics
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]  downstream_credits,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]  min_credit_watermark,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0]  inflight_flits_est,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                credit_empty,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                credit_low,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                credit_full,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                credit_fault,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                credit_underflow_fault,
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]                credit_overflow_fault,
    output logic [NUM_PORTS-1:0][31:0]                       port_tx_credits_used,
    output logic [NUM_PORTS-1:0][31:0]                       port_rx_credits_ret,
    output logic [NUM_PORTS-1:0][15:0]                       port_empty_streak,
    output logic                                             all_credits_idle,
    output logic [31:0]                                      credit_stall_cycles_out
);
    import VX_noc_pkg::*;

    localparam int LOW_THRESH = (VC_DEPTH > 4) ? (VC_DEPTH / 4) : 1;

    `STATIC_ASSERT(NUM_PORTS >= 1, ("NUM_PORTS must be >= 1"))
    `STATIC_ASSERT(NUM_VCS >= 1, ("NUM_VCS must be >= 1"))
    `STATIC_ASSERT(VC_DEPTH >= 2, ("VC_DEPTH must be >= 2"))
    `STATIC_ASSERT((1 << CREDIT_W) > VC_DEPTH, ("CREDIT_W too narrow for VC_DEPTH"))

    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0] credits_r;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0][CREDIT_W-1:0] min_credits_r;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               underflow_r;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0]               overflow_r;
    logic [NUM_PORTS-1:0][31:0]                      tx_used_r;
    logic [NUM_PORTS-1:0][31:0]                      rx_ret_r;
    logic [NUM_PORTS-1:0][15:0]                      empty_streak_r;
    logic [31:0]                                     stall_cnt_r;

    logic [NUM_PORTS-1:0][NUM_VCS-1:0] tx_consume;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0] bad_tx_vc;
    logic [NUM_PORTS-1:0]              port_any_empty;
    logic                              any_empty;
    logic                              all_full_comb;

    // Decode flit dispatch strobes into per-(port, VC) credit decrements and check status
    always_comb begin
        tx_consume    = '0;
        bad_tx_vc     = '0;
        all_full_comb = 1'b1;

        for (int op = 0; op < NUM_PORTS; ++op) begin
            port_any_empty[op] = 1'b0;

            if (flit_tx_valid[op]) begin
                if (int'(flit_tx_vc[op]) < NUM_VCS) begin
                    tx_consume[op][int'(flit_tx_vc[op])] = 1'b1;
                end else begin
                    bad_tx_vc[op][0] = 1'b1;
                end
            end

            for (int ov = 0; ov < NUM_VCS; ++ov) begin
                logic is_emp;
                logic is_ful;
                is_emp = (credits_r[op][ov] == '0);
                is_ful = (credits_r[op][ov] == CREDIT_W'(VC_DEPTH));

                credit_empty[op][ov]           = is_emp;
                credit_low[op][ov]             = (credits_r[op][ov] <= CREDIT_W'(LOW_THRESH));
                credit_full[op][ov]            = is_ful;
                inflight_flits_est[op][ov]     = CREDIT_W'(VC_DEPTH) - credits_r[op][ov];
                credit_underflow_fault[op][ov] = underflow_r[op][ov];
                credit_overflow_fault[op][ov]  = overflow_r[op][ov];
                credit_fault[op][ov]           = underflow_r[op][ov] || overflow_r[op][ov] || bad_tx_vc[op][ov];

                if (is_emp) begin
                    port_any_empty[op] = 1'b1;
                end
                if (!is_ful) begin
                    all_full_comb = 1'b0;
                end
            end
        end

        downstream_credits   = credits_r;
        min_credit_watermark = min_credits_r;
        port_tx_credits_used = tx_used_r;
        port_rx_credits_ret  = rx_ret_r;
        port_empty_streak    = empty_streak_r;
        any_empty            = |port_any_empty;
        all_credits_idle     = all_full_comb;
    end

    // Synchronous credit balance update with conservation fault detection
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int op = 0; op < NUM_PORTS; ++op) begin
                for (int ov = 0; ov < NUM_VCS; ++ov) begin
                    credits_r[op][ov]     <= CREDIT_W'(VC_DEPTH);
                    min_credits_r[op][ov] <= CREDIT_W'(VC_DEPTH);
                    underflow_r[op][ov]   <= 1'b0;
                    overflow_r[op][ov]    <= 1'b0;
                end
                tx_used_r[op]      <= 32'd0;
                rx_ret_r[op]       <= 32'd0;
                empty_streak_r[op] <= 16'd0;
            end
            stall_cnt_r <= 32'd0;
        end else begin
            for (int op = 0; op < NUM_PORTS; ++op) begin
                logic [3:0] port_tx_inc;
                logic [3:0] port_rx_inc;
                port_tx_inc = 4'd0;
                port_rx_inc = 4'd0;

                for (int ov = 0; ov < NUM_VCS; ++ov) begin
                    logic                decr;
                    logic                incr;
                    logic [CREDIT_W-1:0] nxt_cred;

                    decr     = tx_consume[op][ov];
                    incr     = out_credit_ret[op][ov];
                    nxt_cred = credits_r[op][ov];

                    if (decr) begin
                        port_tx_inc = port_tx_inc + 4'd1;
                    end
                    if (incr) begin
                        port_rx_inc = port_rx_inc + 4'd1;
                    end

                    if (bad_tx_vc[op][ov]) begin
                        underflow_r[op][ov] <= 1'b1;
                    end

                    if (decr && !incr) begin
                        if (credits_r[op][ov] != '0) begin
                            nxt_cred = credits_r[op][ov] - CREDIT_W'(1);
                        end else begin
                            underflow_r[op][ov] <= 1'b1;
                        end
                    end else if (!decr && incr) begin
                        if (credits_r[op][ov] < CREDIT_W'(VC_DEPTH)) begin
                            nxt_cred = credits_r[op][ov] + CREDIT_W'(1);
                        end else begin
                            overflow_r[op][ov] <= 1'b1;
                        end
                    end else if (decr && incr) begin
                        // Simultaneous send and credit return preserves net balance
                        if (credits_r[op][ov] == '0) begin
                            underflow_r[op][ov] <= 1'b1;
                            nxt_cred = credits_r[op][ov] + CREDIT_W'(1);
                        end
                    end

                    credits_r[op][ov] <= nxt_cred;
                    if (nxt_cred < min_credits_r[op][ov]) begin
                        min_credits_r[op][ov] <= nxt_cred;
                    end
                end

                tx_used_r[op] <= tx_used_r[op] + {28'd0, port_tx_inc};
                rx_ret_r[op]  <= rx_ret_r[op] + {28'd0, port_rx_inc};

                if (port_any_empty[op]) begin
                    if (empty_streak_r[op] != 16'hFFFF) begin
                        empty_streak_r[op] <= empty_streak_r[op] + 16'd1;
                    end
                end else begin
                    empty_streak_r[op] <= 16'd0;
                end
            end

            if (any_empty) begin
                stall_cnt_r <= stall_cnt_r + 32'd1;
            end
        end
    end

    assign credit_stall_cycles_out = stall_cnt_r;

`ifdef SIMULATION
    for (genvar gop = 0; gop < NUM_PORTS; ++gop) begin : g_cred_p
        for (genvar gov = 0; gov < NUM_VCS; ++gov) begin : g_cred_v
            `RUNTIME_ASSERT(!(tx_consume[gop][gov] && (credits_r[gop][gov] == '0)),
                            ("VX_noc_credit_ctrl: credit underflow on port %0d vc %0d", gop, gov))
            `RUNTIME_ASSERT(!(!tx_consume[gop][gov] && out_credit_ret[gop][gov] &&
                              (credits_r[gop][gov] >= CREDIT_W'(VC_DEPTH))),
                            ("VX_noc_credit_ctrl: credit overflow on port %0d vc %0d", gop, gov))
            `RUNTIME_ASSERT(!bad_tx_vc[gop][gov],
                            ("VX_noc_credit_ctrl: invalid tx_vc on port %0d", gop))
        end
    end
`endif

endmodule
