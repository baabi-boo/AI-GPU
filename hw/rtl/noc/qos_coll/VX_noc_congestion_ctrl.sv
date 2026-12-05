// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Sliding-Window Explicit Congestion Notification (ECN) & Injection-Throttle Controller:
// - Measures sliding-window mesh injection vs ejection imbalance, stalled VC
//   occupancy, and per-virtual-network (VN_REQ..VN_ESC) pressure.
// - Applies dual hysteresis high/low watermarks to compute 2-bit per-VN ECN
//   severity levels (0=CLEAR, 1=ELEVATED, 2=SEVERE, 3=CRITICAL) and mesh-wide
//   maximum ECN level (`ecn_level_out`).
// - Dynamically paces per-node injection duty-cycle throttle masks to stabilize
//   mesh occupancy and prevent tree-saturation collapse.
module VX_noc_congestion_ctrl #(
    parameter int NUM_NODES = VX_noc_pkg::NOC_ARCH_NUM_NODES,
    parameter int NUM_VCS   = VX_noc_pkg::NOC_NUM_VCS,
    parameter int NUM_PORTS = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int WIN_LEN   = 16
) (
    input  logic                                                  clk,
    input  logic                                                  reset,
    input  logic                                                  ecn_ctrl_en,

    // Programmable hysteresis high/low watermarks (expressed in 0..255 pressure scale)
    input  logic [7:0]                                            wm_elevated_hi,
    input  logic [7:0]                                            wm_elevated_lo,
    input  logic [7:0]                                            wm_severe_hi,
    input  logic [7:0]                                            wm_severe_lo,
    input  logic [7:0]                                            wm_crit_hi,
    input  logic [7:0]                                            wm_crit_lo,

    // Per-node injection/ejection events and VC busy / credit stall flags
    input  logic [NUM_NODES-1:0]                                  node_inj_evt,
    input  logic [NUM_NODES-1:0]                                  node_ej_evt,
    input  logic [NUM_NODES-1:0][NUM_VCS-1:0]                     node_vc_busy,
    input  logic [NUM_NODES-1:0][NUM_PORTS-1:0][NUM_VCS-1:0]      vc_busy_matrix,
    input  logic [NUM_NODES-1:0]                                  node_starving_in,
    input  logic                                                  deadlock_alert_in,

    // ECN severity, injection pacing throttle, and congestion telemetry
    output logic [1:0]                                            ecn_level_out,
    output logic [NUM_VCS-1:0][1:0]                               vn_ecn_level_out,
    output logic [NUM_VCS-1:0][7:0]                               vn_pressure_out,
    output logic [NUM_VCS-1:0][7:0]                               vn_peak_pressure_out,
    output logic [NUM_NODES-1:0][7:0]                             node_pressure_out,
    output logic [NUM_NODES-1:0]                                  dyn_inj_throttle_out,
    output logic [7:0]                                            pacing_duty_cycle_out,
    output logic signed [11:0]                                    net_imbalance_out,
    output logic signed [11:0]                                    peak_imbalance_out,
    output logic [31:0]                                           ecn_mark_events_out,
    output logic [31:0]                                           ecn_escalations_out,
    output logic [31:0]                                           throttle_cycles_out,
    output logic [3:0][31:0]                                      ecn_state_cycles_out,
    output logic signed [7:0]                                     pressure_slope_out,
    output logic [NUM_VCS-1:0][31:0]                              vn_severe_epochs_out,
    output logic [31:0]                                           ecn_oscillations_out,
    output logic [NUM_NODES-1:0][7:0]                             node_peak_pressure_out
);
    import VX_noc_pkg::*;

    `STATIC_ASSERT(NUM_NODES >= 1 && NUM_NODES <= NOC_MAX_NODES, ("NUM_NODES out of range"))
    `STATIC_ASSERT(NUM_VCS == NOC_NUM_VCS, ("NUM_VCS must match NOC_NUM_VCS"))
    `STATIC_ASSERT(WIN_LEN >= 4 && WIN_LEN <= 32, ("WIN_LEN must be in 4..32"))

    localparam logic [1:0] ECN_CLEAR    = 2'd0;
    localparam logic [1:0] ECN_ELEVATED = 2'd1;
    localparam logic [1:0] ECN_SEVERE   = 2'd2;
    localparam logic [1:0] ECN_CRITICAL = 2'd3;

    // -------------------------------------------------------------------------
    // Effective Hysteresis Watermarks
    // -------------------------------------------------------------------------
    logic [7:0] eff_elev_hi, eff_elev_lo;
    logic [7:0] eff_sev_hi,  eff_sev_lo;
    logic [7:0] eff_crit_hi, eff_crit_lo;

    // Sliding window ring buffers for mesh injections & ejections
    logic [WIN_LEN-1:0][4:0]  inj_win_r;
    logic [WIN_LEN-1:0][4:0]  ej_win_r;
    logic [4:0]               win_ptr_r;
    logic [9:0]               win_inj_sum_r;
    logic [9:0]               win_ej_sum_r;

    // Per-VN & per-node pressure, hysteresis ECN state, and AIMD duty cycle
    logic [NUM_VCS-1:0][1:0]  vn_ecn_r;
    logic [NUM_VCS-1:0][7:0]  vn_press_r;
    logic [NUM_VCS-1:0][7:0]  vn_peak_press_r;
    logic [NUM_VCS-1:0][31:0] vn_sev_epochs_r;
    logic [NUM_NODES-1:0][7:0] node_press_r;
    logic [NUM_NODES-1:0][7:0] node_peak_press_r;
    logic [NUM_NODES-1:0][31:0] node_throttle_cnt_r;
    logic [1:0]               mesh_ecn_r;
    logic [1:0]               prev_mesh_ecn_r;
    logic [7:0]               duty_cycle_r;
    logic [3:0]               pacing_phase_r;
    logic [3:0]               aimd_cooldown_r;
    logic [NUM_NODES-1:0]     dyn_throttle_r;
    logic signed [11:0]       imbalance_r;
    logic signed [11:0]       peak_imbalance_r;
    logic [7:0]               prev_avg_press_r;
    logic signed [7:0]        press_slope_r;
    logic [31:0]              ecn_mark_cnt_r;
    logic [31:0]              ecn_esc_cnt_r;
    logic [31:0]              ecn_osc_cnt_r;
    logic [31:0]              throttle_cnt_r;
    logic [3:0][31:0]         ecn_cycles_r;

    // Combinational window delta & per-VN pressure computation
    logic [4:0]               cur_inj_cnt;
    logic [4:0]               cur_ej_cnt;
    logic [9:0]               nxt_inj_sum;
    logic [9:0]               nxt_ej_sum;
    logic signed [11:0]       comb_imbalance;
    logic [NUM_VCS-1:0][7:0]  comb_vn_press;
    logic [NUM_VCS-1:0][1:0]  comb_vn_ecn;
    logic [NUM_NODES-1:0][7:0] comb_node_press;
    logic [1:0]               comb_mesh_ecn;
    logic [7:0]               comb_duty;
    logic [7:0]               comb_avg_press;
    logic signed [7:0]        comb_press_slope;

    // Helper: hysteresis state transition for a single VN
    function automatic logic [1:0] update_ecn_hyst(
        input logic [1:0] cur_st,
        input logic [7:0] pressure,
        input logic       dl_alert,
        input logic [7:0] el_hi, input logic [7:0] el_lo,
        input logic [7:0] sv_hi, input logic [7:0] sv_lo,
        input logic [7:0] cr_hi, input logic [7:0] cr_lo
    );
        if (dl_alert || (pressure >= cr_hi)) begin
            return ECN_CRITICAL;
        end
        case (cur_st)
            ECN_CLEAR: begin
                if (pressure >= sv_hi)      return ECN_SEVERE;
                else if (pressure >= el_hi) return ECN_ELEVATED;
                else                        return ECN_CLEAR;
            end
            ECN_ELEVATED: begin
                if (pressure >= sv_hi)      return ECN_SEVERE;
                else if (pressure < el_lo)  return ECN_CLEAR;
                else                        return ECN_ELEVATED;
            end
            ECN_SEVERE: begin
                if (pressure < el_lo)       return ECN_CLEAR;
                else if (pressure < sv_lo)  return ECN_ELEVATED;
                else                        return ECN_SEVERE;
            end
            ECN_CRITICAL: begin
                if (pressure < el_lo)       return ECN_CLEAR;
                else if (pressure < sv_lo)  return ECN_ELEVATED;
                else if (pressure < cr_lo)  return ECN_SEVERE;
                else                        return ECN_CRITICAL;
            end
            default: return ECN_CLEAR;
        endcase
    endfunction

    always_comb begin
        logic [10:0] vn_press_accum;
        eff_elev_hi = (wm_elevated_hi != 8'd0) ? wm_elevated_hi : 8'd64;
        eff_elev_lo = (wm_elevated_lo != 8'd0) ? wm_elevated_lo : 8'd40;
        eff_sev_hi  = (wm_severe_hi   != 8'd0) ? wm_severe_hi   : 8'd128;
        eff_sev_lo  = (wm_severe_lo   != 8'd0) ? wm_severe_lo   : 8'd96;
        eff_crit_hi = (wm_crit_hi     != 8'd0) ? wm_crit_hi     : 8'd192;
        eff_crit_lo = (wm_crit_lo     != 8'd0) ? wm_crit_lo     : 8'd152;

        cur_inj_cnt = 5'd0;
        cur_ej_cnt  = 5'd0;
        for (int n = 0; n < NUM_NODES; ++n) begin
            logic [8:0] np_sum;
            if (node_inj_evt[n]) begin
                cur_inj_cnt = cur_inj_cnt + 5'd1;
            end
            if (node_ej_evt[n]) begin
                cur_ej_cnt = cur_ej_cnt + 5'd1;
            end
            np_sum = 9'd0;
            for (int p = 0; p < NUM_PORTS; ++p) begin
                for (int v = 0; v < NUM_VCS; ++v) begin
                    if (vc_busy_matrix[n][p][v]) begin
                        np_sum = np_sum + 9'd10;
                    end
                end
            end
            if (node_starving_in[n]) begin
                np_sum = np_sum + 9'd64;
            end
            comb_node_press[n] = (np_sum > 9'd255) ? 8'd255 : np_sum[7:0];
        end

        nxt_inj_sum    = win_inj_sum_r - {5'd0, inj_win_r[win_ptr_r]} + {5'd0, cur_inj_cnt};
        nxt_ej_sum     = win_ej_sum_r  - {5'd0, ej_win_r[win_ptr_r]}  + {5'd0, cur_ej_cnt};
        comb_imbalance = $signed({2'b00, nxt_inj_sum}) - $signed({2'b00, nxt_ej_sum});

        comb_mesh_ecn  = ECN_CLEAR;
        vn_press_accum = 11'd0;
        for (int v = 0; v < NUM_VCS; ++v) begin
            logic [9:0] busy_slots;
            logic [9:0] imb_pen;
            logic [9:0] starv_pen;
            logic [9:0] total_p;

            busy_slots = 10'd0;
            for (int n = 0; n < NUM_NODES; ++n) begin
                if (node_vc_busy[n][v]) begin
                    busy_slots = busy_slots + 10'd8;
                end
                for (int p = 0; p < NUM_PORTS; ++p) begin
                    if (vc_busy_matrix[n][p][v]) begin
                        busy_slots = busy_slots + 10'd4;
                    end
                end
            end

            imb_pen = (comb_imbalance > 12'sd0)
                      ? ((comb_imbalance > 12'sd64) ? 10'd128 : {2'b00, comb_imbalance[7:0]} << 1)
                      : 10'd0;
            starv_pen = (|node_starving_in) ? 10'd48 : 10'd0;
            total_p   = busy_slots + imb_pen + starv_pen;

            comb_vn_press[v] = (total_p > 10'd255) ? 8'd255 : total_p[7:0];
            vn_press_accum   = vn_press_accum + {3'd0, comb_vn_press[v]};
            comb_vn_ecn[v]   = ecn_ctrl_en
                               ? update_ecn_hyst(vn_ecn_r[v], comb_vn_press[v], deadlock_alert_in,
                                                 eff_elev_hi, eff_elev_lo,
                                                 eff_sev_hi,  eff_sev_lo,
                                                 eff_crit_hi, eff_crit_lo)
                               : ECN_CLEAR;

            if (comb_vn_ecn[v] > comb_mesh_ecn) begin
                comb_mesh_ecn = comb_vn_ecn[v];
            end
        end

        comb_avg_press = 8'(vn_press_accum / 11'(NUM_VCS));
        begin
            logic signed [8:0] delta_p;
            delta_p = $signed({1'b0, comb_avg_press}) - $signed({1'b0, prev_avg_press_r});
            if (delta_p > 9'sd127) begin
                comb_press_slope = 8'sd127;
            end else if (delta_p < -9'sd128) begin
                comb_press_slope = -8'sd128;
            end else begin
                comb_press_slope = delta_p[7:0];
            end
        end

        // AIMD-style target duty cycle in 16ths (16 = 100%, 4 = 25% minimum floor)
        if (!ecn_ctrl_en) begin
            comb_duty = 8'd16;
        end else if (comb_mesh_ecn == ECN_CRITICAL) begin
            comb_duty = 8'd4;
        end else if (comb_mesh_ecn == ECN_SEVERE) begin
            comb_duty = (duty_cycle_r > 8'd8) ? (duty_cycle_r >> 1) : 8'd6;
        end else if (comb_mesh_ecn == ECN_ELEVATED) begin
            if (comb_press_slope > 8'sd8) begin
                comb_duty = (duty_cycle_r > 8'd8) ? (duty_cycle_r - 8'd3) : 8'd8;
            end else begin
                comb_duty = (duty_cycle_r > 8'd10) ? (duty_cycle_r - 8'd2) : 8'd10;
            end
        end else begin
            comb_duty = (duty_cycle_r < 8'd16) ? (duty_cycle_r + 8'd1) : 8'd16;
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            for (int w = 0; w < WIN_LEN; ++w) begin
                inj_win_r[w] <= 5'd0;
                ej_win_r[w]  <= 5'd0;
            end
            for (int b = 0; b < 4; ++b) begin
                ecn_cycles_r[b] <= 32'd0;
            end
            win_ptr_r           <= 5'd0;
            win_inj_sum_r       <= 10'd0;
            win_ej_sum_r        <= 10'd0;
            vn_ecn_r            <= '0;
            vn_press_r          <= '0;
            vn_peak_press_r     <= '0;
            vn_sev_epochs_r     <= '0;
            node_press_r        <= '0;
            node_peak_press_r   <= '0;
            node_throttle_cnt_r <= '0;
            mesh_ecn_r          <= ECN_CLEAR;
            prev_mesh_ecn_r     <= ECN_CLEAR;
            duty_cycle_r        <= 8'd16;
            pacing_phase_r      <= 4'd0;
            aimd_cooldown_r     <= 4'd0;
            dyn_throttle_r      <= '0;
            imbalance_r         <= 12'sd0;
            peak_imbalance_r    <= 12'sd0;
            prev_avg_press_r    <= 8'd0;
            press_slope_r       <= 8'sd0;
            ecn_mark_cnt_r      <= 32'd0;
            ecn_esc_cnt_r       <= 32'd0;
            ecn_osc_cnt_r       <= 32'd0;
            throttle_cnt_r      <= 32'd0;
        end else begin
            inj_win_r[win_ptr_r] <= cur_inj_cnt;
            ej_win_r[win_ptr_r]  <= cur_ej_cnt;
            win_ptr_r            <= (int'(win_ptr_r) == (WIN_LEN - 1)) ? 5'd0 : (win_ptr_r + 5'd1);
            win_inj_sum_r        <= nxt_inj_sum;
            win_ej_sum_r         <= nxt_ej_sum;
            imbalance_r          <= comb_imbalance;
            prev_avg_press_r     <= comb_avg_press;
            press_slope_r        <= comb_press_slope;

            if (comb_imbalance > peak_imbalance_r) begin
                peak_imbalance_r <= comb_imbalance;
            end

            vn_press_r      <= comb_vn_press;
            vn_ecn_r        <= comb_vn_ecn;
            node_press_r    <= comb_node_press;
            prev_mesh_ecn_r <= mesh_ecn_r;
            mesh_ecn_r      <= comb_mesh_ecn;
            pacing_phase_r  <= pacing_phase_r + 4'd1;

            for (int v = 0; v < NUM_VCS; ++v) begin
                if (comb_vn_press[v] > vn_peak_press_r[v]) begin
                    vn_peak_press_r[v] <= comb_vn_press[v];
                end
                if (ecn_ctrl_en && (comb_vn_ecn[v] >= ECN_SEVERE)) begin
                    vn_sev_epochs_r[v] <= vn_sev_epochs_r[v] + 32'd1;
                end
            end

            for (int n = 0; n < NUM_NODES; ++n) begin
                if (comb_node_press[n] > node_peak_press_r[n]) begin
                    node_peak_press_r[n] <= comb_node_press[n];
                end
            end

            if (aimd_cooldown_r == 4'd0) begin
                duty_cycle_r    <= comb_duty;
                aimd_cooldown_r <= 4'd3;
            end else begin
                aimd_cooldown_r <= aimd_cooldown_r - 4'd1;
            end

            ecn_cycles_r[comb_mesh_ecn] <= ecn_cycles_r[comb_mesh_ecn] + 32'd1;
            if (ecn_ctrl_en && (comb_mesh_ecn != ECN_CLEAR)) begin
                ecn_mark_cnt_r <= ecn_mark_cnt_r + 32'd1;
                if (comb_mesh_ecn > mesh_ecn_r) begin
                    ecn_esc_cnt_r <= ecn_esc_cnt_r + 32'd1;
                end
            end
            if (ecn_ctrl_en && (comb_mesh_ecn != mesh_ecn_r) && (comb_mesh_ecn == prev_mesh_ecn_r)) begin
                ecn_osc_cnt_r <= ecn_osc_cnt_r + 32'd1;
            end

            for (int n = 0; n < NUM_NODES; ++n) begin
                logic [3:0] node_phase;
                logic       throttle_bit;
                logic [7:0] node_eff_duty;
                node_phase = pacing_phase_r + 4'(n * 3);
                node_eff_duty = (comb_node_press[n] >= eff_sev_hi && (duty_cycle_r > 8'd2))
                                ? (duty_cycle_r - 8'd2)
                                : duty_cycle_r;
                if (!ecn_ctrl_en) begin
                    throttle_bit = 1'b0;
                end else if (node_starving_in[n] && (comb_mesh_ecn != ECN_CRITICAL)) begin
                    throttle_bit = 1'b0;
                end else begin
                    throttle_bit = ({4'd0, node_phase} >= node_eff_duty);
                end
                dyn_throttle_r[n] <= throttle_bit;
                if (throttle_bit) begin
                    node_throttle_cnt_r[n] <= node_throttle_cnt_r[n] + 32'd1;
                end
            end

            if (|dyn_throttle_r) begin
                throttle_cnt_r <= throttle_cnt_r + 32'd1;
            end
        end
    end

    assign ecn_level_out          = mesh_ecn_r;
    assign vn_ecn_level_out       = vn_ecn_r;
    assign vn_pressure_out        = vn_press_r;
    assign vn_peak_pressure_out   = vn_peak_press_r;
    assign node_pressure_out      = node_press_r;
    assign node_peak_pressure_out = node_peak_press_r;
    assign dyn_inj_throttle_out   = dyn_throttle_r;
    assign pacing_duty_cycle_out  = duty_cycle_r;
    assign net_imbalance_out      = imbalance_r;
    assign peak_imbalance_out     = peak_imbalance_r;
    assign ecn_mark_events_out    = ecn_mark_cnt_r;
    assign ecn_escalations_out    = ecn_esc_cnt_r;
    assign ecn_oscillations_out   = ecn_osc_cnt_r;
    assign throttle_cycles_out    = throttle_cnt_r;
    assign ecn_state_cycles_out   = ecn_cycles_r;
    assign pressure_slope_out     = press_slope_r;
    assign vn_severe_epochs_out   = vn_sev_epochs_r;

    `UNUSED_VAR (node_throttle_cnt_r)

endmodule
