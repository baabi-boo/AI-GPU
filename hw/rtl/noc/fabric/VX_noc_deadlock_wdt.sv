// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_noc_deadlock_wdt #(
    parameter int MESH_X            = 2,
    parameter int MESH_Y            = 2,
    parameter int NUM_VCS           = VX_noc_pkg::NOC_NUM_VCS,
    parameter int NUM_PORTS         = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int ESCAPE_THRESHOLD  = 32,
    parameter int DEADLOCK_LIMIT    = 256
) (
    input  logic                                                  clk,
    input  logic                                                  reset,
    input  VX_noc_pkg::noc_qos_cfg_t                              qos_cfg,
    // Per-node router status & traffic progress vectors
    input  logic [MESH_X*MESH_Y-1:0][NUM_PORTS-1:0][NUM_VCS-1:0]  vc_busy_in,
    input  logic [MESH_X*MESH_Y-1:0]                              starvation_alert_in,
    input  logic [MESH_X*MESH_Y-1:0]                              node_progress_in,
    // Escape VC activation & deadlock alarm outputs
    output logic [MESH_X*MESH_Y-1:0]                              escape_en_out,
    output logic                                                  deadlock_alert,
    output logic [VX_noc_pkg::NOC_NODE_ID_W-1:0]                  fault_node_id_out,
    output logic [VX_noc_pkg::NOC_PORT_ID_W-1:0]                  fault_port_id_out,
    output logic [VX_noc_pkg::NOC_VC_ID_W-1:0]                    fault_vc_id_out,
    output logic [15:0]                                           max_stall_cycles_out,
    output logic [31:0]                                           watchdog_trips_out
);
    import VX_noc_pkg::*;

    localparam int NUM_NODES = MESH_X * MESH_Y;

    `STATIC_ASSERT(NUM_NODES >= 1 && NUM_NODES <= NOC_MAX_NODES, ("NUM_NODES out of range"))
    `STATIC_ASSERT(ESCAPE_THRESHOLD >= 4, ("ESCAPE_THRESHOLD too small"))
    `STATIC_ASSERT(DEADLOCK_LIMIT > ESCAPE_THRESHOLD, ("DEADLOCK_LIMIT must exceed ESCAPE_THRESHOLD"))

    // -------------------------------------------------------------------------
    // Effective Thresholds from qos_cfg.starvation_limit (or default limits)
    // -------------------------------------------------------------------------
    logic [15:0] eff_deadlock_limit;
    logic [15:0] eff_escape_thresh;

    always_comb begin
        if (qos_cfg.starvation_limit != 12'd0) begin
            eff_deadlock_limit = {4'd0, qos_cfg.starvation_limit};
            eff_escape_thresh  = ({4'd0, qos_cfg.starvation_limit} >> 2);
            if (eff_escape_thresh < 16'd4) begin
                eff_escape_thresh = 16'd4;
            end
        end else begin
            eff_deadlock_limit = 16'(DEADLOCK_LIMIT);
            eff_escape_thresh  = 16'(ESCAPE_THRESHOLD);
        end
    end

    logic [24:0] unused_qos_fields;
    assign unused_qos_fields = {qos_cfg.weight, qos_cfg.age_boost_thresh, qos_cfg.strict_critical_en};
    `UNUSED_VAR (unused_qos_fields)

    // -------------------------------------------------------------------------
    // Per-Node / Per-Port / Per-VC Stall Counters & Progress Watchers
    // -------------------------------------------------------------------------
    logic [NUM_NODES-1:0]                                node_any_vc_busy;
    logic [NUM_NODES-1:0][15:0]                          node_stall_cnt_q;
    logic [NUM_NODES-1:0]                                node_escape_req;
    logic [NUM_NODES-1:0]                                node_deadlock_hit;
    logic [NUM_NODES-1:0][NUM_PORTS-1:0][NUM_VCS-1:0]    vc_busy_prev_q;
    logic [NUM_NODES-1:0]                                vc_pattern_static;

    // Identify first busy (port, vc) per node for diagnostic reporting
    logic [NUM_NODES-1:0][NOC_PORT_ID_W-1:0]             node_first_busy_port;
    logic [NUM_NODES-1:0][NOC_VC_ID_W-1:0]               node_first_busy_vc;

    always_comb begin
        for (int n = 0; n < NUM_NODES; ++n) begin
            node_any_vc_busy[n]     = |vc_busy_in[n];
            vc_pattern_static[n]    = node_any_vc_busy[n] && (vc_busy_in[n] == vc_busy_prev_q[n]);
            node_first_busy_port[n] = '0;
            node_first_busy_vc[n]   = '0;

            for (int p = NUM_PORTS - 1; p >= 0; --p) begin
                for (int v = NUM_VCS - 1; v >= 0; --v) begin
                    if (vc_busy_in[n][p][v]) begin
                        node_first_busy_port[n] = NOC_PORT_ID_W'(p);
                        node_first_busy_vc[n]   = NOC_VC_ID_W'(v);
                    end
                end
            end

            node_escape_req[n] = starvation_alert_in[n] ||
                                 (node_any_vc_busy[n] && (node_stall_cnt_q[n] >= eff_escape_thresh));
            node_deadlock_hit[n] = node_any_vc_busy[n] &&
                                   (node_stall_cnt_q[n] >= eff_deadlock_limit);
        end
    end

    // Aggregate mesh-wide maximum stall watermark & offending node/port/VC
    logic [15:0]              comb_max_stall;
    logic [NOC_NODE_ID_W-1:0] comb_fault_node;
    logic [NOC_PORT_ID_W-1:0] comb_fault_port;
    logic [NOC_VC_ID_W-1:0]   comb_fault_vc;
    logic                     comb_any_deadlock;

    always_comb begin
        comb_max_stall    = 16'd0;
        comb_fault_node   = '0;
        comb_fault_port   = '0;
        comb_fault_vc     = '0;
        comb_any_deadlock = |node_deadlock_hit;

        for (int n = 0; n < NUM_NODES; ++n) begin
            if (node_stall_cnt_q[n] > comb_max_stall) begin
                comb_max_stall  = node_stall_cnt_q[n];
                comb_fault_node = NOC_NODE_ID_W'(n);
                comb_fault_port = node_first_busy_port[n];
                comb_fault_vc   = node_first_busy_vc[n];
            end
        end
    end

    // -------------------------------------------------------------------------
    // Watchdog Sequential State, Escape Propagation & Trip Counter
    // -------------------------------------------------------------------------
    logic [NUM_NODES-1:0]     escape_en_q;
    logic                     deadlock_alert_q;
    logic [NOC_NODE_ID_W-1:0] fault_node_q;
    logic [NOC_PORT_ID_W-1:0] fault_port_q;
    logic [NOC_VC_ID_W-1:0]   fault_vc_q;
    logic [15:0]              max_stall_q;
    logic [31:0]              watchdog_trips_q;
    logic                     deadlock_prev_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int n = 0; n < NUM_NODES; ++n) begin
                node_stall_cnt_q[n] <= 16'd0;
                vc_busy_prev_q[n]   <= '0;
            end
            escape_en_q      <= '0;
            deadlock_alert_q <= 1'b0;
            fault_node_q     <= '0;
            fault_port_q     <= '0;
            fault_vc_q       <= '0;
            max_stall_q      <= 16'd0;
            watchdog_trips_q <= 32'd0;
            deadlock_prev_q  <= 1'b0;
        end else begin
            for (int n = 0; n < NUM_NODES; ++n) begin
                vc_busy_prev_q[n] <= vc_busy_in[n];

                if (!node_any_vc_busy[n] || node_progress_in[n]) begin
                    node_stall_cnt_q[n] <= 16'd0;
                end else if (vc_pattern_static[n] || starvation_alert_in[n]) begin
                    if (node_stall_cnt_q[n] != 16'hFFFF) begin
                        node_stall_cnt_q[n] <= node_stall_cnt_q[n] + 16'd1;
                    end
                end
            end

            // Broadcast escape_en across any node experiencing stall OR its
            // immediate congested neighborhood so escape paths clear cleanly.
            for (int n = 0; n < NUM_NODES; ++n) begin
                escape_en_q[n] <= node_escape_req[n] || (|node_deadlock_hit);
            end

            deadlock_alert_q <= comb_any_deadlock;
            deadlock_prev_q  <= comb_any_deadlock;

            if (comb_any_deadlock && !deadlock_prev_q) begin
                watchdog_trips_q <= watchdog_trips_q + 32'd1;
                fault_node_q     <= comb_fault_node;
                fault_port_q     <= comb_fault_port;
                fault_vc_q       <= comb_fault_vc;
            end

            if (comb_max_stall > max_stall_q) begin
                max_stall_q <= comb_max_stall;
            end
        end
    end

    assign escape_en_out        = escape_en_q;
    assign deadlock_alert       = deadlock_alert_q;
    assign fault_node_id_out    = fault_node_q;
    assign fault_port_id_out    = fault_port_q;
    assign fault_vc_id_out      = fault_vc_q;
    assign max_stall_cycles_out = max_stall_q;
    assign watchdog_trips_out   = watchdog_trips_q;

endmodule
