// SPDX-License-Identifier: Apache-2.0

// Retains a pause only between real rounds of one already-owned patrol
// scope. The cadence, not this leaf, owns timing, RUN, report and lease
// retirement. All inputs belong to the same clock and coordinated reset.
module VX_hbm3e_rs_patrol_pause_owner (
    input  wire        clk,
    input  wire        reset,

    input  wire        scope_live,
    input  wire [31:0] scope_epoch,
    // Exact old DELAY following a paid report, with another round owed.
    // This phase excludes any already exposed RUN or unpaid report.
    input  wire        between_round_delay,
    input  wire        disable_inhibit,
    input  wire        fault_active,
    // Actual old-cadence lease release or entry to hard park. Use the
    // exiting scope's epoch, independent of pause_block and restart.
    input  wire        scope_exit,

    input  wire        pause_valid,
    output wire        pause_ready,
    input  wire [31:0] pause_epoch,
    input  wire        resume_valid,
    output wire        resume_ready,
    input  wire [31:0] resume_epoch,

    output wire        paused,
    output wire [31:0] paused_epoch,
    output wire        pause_block,
    output wire        restart_full_period
);
    logic paused_q;
    logic [31:0] saved_epoch_q;

    wire live = reset === 1'b0;
    wire eligible = live && (scope_live === 1'b1)
        && (between_round_delay === 1'b1)
        && (disable_inhibit === 1'b0) && (fault_active === 1'b0)
        && (scope_exit === 1'b0) && ((scope_epoch != '0) === 1'b1);
    // Logical equality must be known true. Unknown bits must not match,
    // including when both input packets carry the same unknown bits.
    wire owns_saved = ((scope_epoch == saved_epoch_q) === 1'b1);
    assign pause_ready = eligible && (paused_q === 1'b0)
        && ((pause_epoch == scope_epoch) === 1'b1);
    assign resume_ready = eligible && (paused_q === 1'b1) && owns_saved
        && ((resume_epoch == saved_epoch_q) === 1'b1);

    wire pause_take = pause_ready && (pause_valid === 1'b1);
    wire resume_take = resume_ready && (resume_valid === 1'b1);
    wire exit_take = paused && (scope_exit === 1'b1) && owns_saved;

    assign paused = live && (paused_q === 1'b1);
    assign paused_epoch = paused ? saved_epoch_q : '0;
    // Stop a maturing timer on the actual pause edge as well as during
    // the hold. The resume edge is still blocked; the cadence applies its
    // full-period reload before the ordinary countdown/issue branch.
    assign pause_block = live && ((paused_q !== 1'b0) || pause_take);
    assign restart_full_period = resume_take;

    always_ff @(posedge clk) begin
        if (reset) begin
            paused_q <= 1'b0;
            saved_epoch_q <= '0;
        end else if (live) begin
            if (exit_take || resume_take) begin
                paused_q <= 1'b0;
                saved_epoch_q <= '0;
            end else if (pause_take) begin
                paused_q <= 1'b1;
                saved_epoch_q <= scope_epoch;
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        pause_take |-> pause_block && !restart_full_period);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        pause_take |=> paused && paused_epoch == $past(scope_epoch));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        paused && !exit_take && !resume_take |=> paused && $stable(paused_epoch));
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        restart_full_period |-> resume_take && paused && pause_block && !exit_take);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        exit_take |-> pause_block && !restart_full_period);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        (exit_take || resume_take) |=> !paused && paused_epoch == '0);
`endif
endmodule
