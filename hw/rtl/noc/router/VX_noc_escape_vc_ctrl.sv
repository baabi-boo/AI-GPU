// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

// Escape VC controller: monitors head-of-line wait ages across all input ports/VCs,
// promotes starved unicast packets onto VN_ESC when escape_en is asserted (rate-limited
// to avoid escape-VC flooding), tracks per-port starvation alerts, enforces escape-VC
// occupancy bounds, and logs watchdog trips for router telemetry.
module VX_noc_escape_vc_ctrl #(
    parameter int NUM_PORTS      = VX_noc_pkg::NOC_NUM_PORTS,
    parameter int NUM_VCS        = VX_noc_pkg::NOC_NUM_VCS,
    parameter int ESC_COOLDOWN   = 4
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    escape_en,
    input  logic [11:0]                             starvation_limit,

    // Per-port, per-VC status and wait ages
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]       vc_valid,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]       vc_busy,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]       vc_in_escape,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0]       vc_is_mcast,
    input  logic [NUM_PORTS-1:0][NUM_VCS-1:0][11:0] vc_wait_age,

    // Downstream escape VC credit visibility per output port
    input  logic [NUM_PORTS-1:0]                    esc_credit_avail,
    input  logic [NUM_PORTS-1:0]                    esc_vc_reserved,

    // Promotion strobes, starvation alerts, and telemetry
    output logic [NUM_PORTS-1:0][NUM_VCS-1:0]       esc_promote_en,
    output logic [NUM_PORTS-1:0]                    port_starvation_alert,
    output logic                                    starvation_alert,
    output logic [11:0]                             max_wait_age_out,
    output logic [2:0]                              oldest_port_out,
    output logic [2:0]                              oldest_vc_out,
    output logic [31:0]                             watchdog_trips_out,
    output logic [31:0]                             esc_promotions_out,
    output logic [31:0]                             esc_active_cycles_out
);
    import VX_noc_pkg::*;

    localparam int PORT_W = (NUM_PORTS > 1) ? $clog2(NUM_PORTS) : 1;
    localparam int VC_W   = (NUM_VCS > 1) ? $clog2(NUM_VCS) : 1;

    `STATIC_ASSERT(NUM_PORTS >= 1, ("NUM_PORTS must be >= 1"))
    `STATIC_ASSERT(NUM_VCS >= 1, ("NUM_VCS must be >= 1"))
    `STATIC_ASSERT(ESC_COOLDOWN >= 1, ("ESC_COOLDOWN must be >= 1"))

    logic [NUM_PORTS-1:0][NUM_VCS-1:0] promo_r;
    logic [NUM_PORTS-1:0]              port_alert_r;
    logic                              alert_r;
    logic [11:0]                       max_age_r;
    logic [2:0]                        oldest_port_r;
    logic [2:0]                        oldest_vc_r;
    logic [3:0]                        cooldown_r;
    logic [31:0]                       trip_cnt_r;
    logic [31:0]                       promo_cnt_r;
    logic [31:0]                       esc_act_cnt_r;

    logic [11:0]                       eff_limit;
    logic [11:0]                       warn_limit;
    logic [NUM_PORTS-1:0][NUM_VCS-1:0] next_promo;
    logic [NUM_PORTS-1:0]              next_port_alert;
    logic                              next_alert;
    logic [11:0]                       cur_max_age;
    logic [2:0]                        cur_oldest_port;
    logic [2:0]                        cur_oldest_vc;
    logic                              any_esc_active;
    logic                              any_esc_cred_free;
    logic                              new_trip_pulse;
    logic [31:0]                       cycle_promos;

    // Candidate oldest starved non-escape unicast VC for bounded promotion
    logic                              cand_found;
    logic [PORT_W-1:0]                 cand_port;
    logic [VC_W-1:0]                   cand_vc;
    logic [11:0]                       cand_age;

    always_comb begin
        eff_limit         = (starvation_limit != 12'd0) ? starvation_limit : 12'd256;
        warn_limit        = (eff_limit > 12'd4) ? (eff_limit - (eff_limit >> 2)) : eff_limit;
        any_esc_cred_free = |esc_credit_avail;

        next_promo      = '0;
        next_port_alert = '0;
        next_alert      = 1'b0;
        cur_max_age     = 12'd0;
        cur_oldest_port = 3'd0;
        cur_oldest_vc   = 3'd0;
        any_esc_active  = 1'b0;
        cycle_promos    = 32'd0;

        cand_found      = 1'b0;
        cand_port       = '0;
        cand_vc         = '0;
        cand_age        = 12'd0;

        for (int p = 0; p < NUM_PORTS; ++p) begin
            for (int v = 0; v < NUM_VCS; ++v) begin
                if (vc_valid[p][v] && vc_busy[p][v]) begin
                    if (vc_in_escape[p][v]) begin
                        any_esc_active = 1'b1;
                    end

                    if (vc_wait_age[p][v] > cur_max_age) begin
                        cur_max_age     = vc_wait_age[p][v];
                        cur_oldest_port = 3'(p);
                        cur_oldest_vc   = 3'(v);
                    end

                    if (vc_wait_age[p][v] >= warn_limit) begin
                        next_port_alert[p] = 1'b1;
                    end

                    if (vc_wait_age[p][v] >= eff_limit) begin
                        next_alert = 1'b1;
                        if (escape_en && !vc_in_escape[p][v] && !vc_is_mcast[p][v]) begin
                            if (!cand_found || (vc_wait_age[p][v] > cand_age)) begin
                                cand_found = 1'b1;
                                cand_port  = PORT_W'(p);
                                cand_vc    = VC_W'(v);
                                cand_age   = vc_wait_age[p][v];
                            end
                        end
                    end
                end
            end
        end

        // Rate-limit escape promotion to 1 VC per ESC_COOLDOWN cycles while escape
        // credits are available and not all escape VCs are saturated.
        if (cand_found && (cooldown_r == 4'd0) && any_esc_cred_free && !(&esc_vc_reserved)) begin
            next_promo[cand_port][cand_vc] = 1'b1;
            cycle_promos                   = 32'd1;
        end

        new_trip_pulse = next_alert && !alert_r;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            promo_r       <= '0;
            port_alert_r  <= '0;
            alert_r       <= 1'b0;
            max_age_r     <= 12'd0;
            oldest_port_r <= 3'd0;
            oldest_vc_r   <= 3'd0;
            cooldown_r    <= 4'd0;
            trip_cnt_r    <= 32'd0;
            promo_cnt_r   <= 32'd0;
            esc_act_cnt_r <= 32'd0;
        end else begin
            promo_r       <= next_promo;
            port_alert_r  <= next_port_alert;
            alert_r       <= next_alert;
            max_age_r     <= cur_max_age;
            oldest_port_r <= cur_oldest_port;
            oldest_vc_r   <= cur_oldest_vc;
            promo_cnt_r   <= promo_cnt_r + cycle_promos;

            if (cycle_promos != 32'd0) begin
                cooldown_r <= 4'(ESC_COOLDOWN);
            end else if (cooldown_r != 4'd0) begin
                cooldown_r <= cooldown_r - 4'd1;
            end

            if (new_trip_pulse) begin
                trip_cnt_r <= trip_cnt_r + 32'd1;
            end
            if (any_esc_active) begin
                esc_act_cnt_r <= esc_act_cnt_r + 32'd1;
            end
        end
    end

    assign esc_promote_en        = promo_r;
    assign port_starvation_alert = port_alert_r;
    assign starvation_alert      = alert_r;
    assign max_wait_age_out      = max_age_r;
    assign oldest_port_out       = oldest_port_r;
    assign oldest_vc_out         = oldest_vc_r;
    assign watchdog_trips_out    = trip_cnt_r;
    assign esc_promotions_out    = promo_cnt_r;
    assign esc_active_cycles_out = esc_act_cnt_r;

endmodule
