// SPDX-License-Identifier: Apache-2.0
module tb_hbm3e_rs_patrol_pause_owner;
    logic clk, reset, scope_live, between_round_delay, disable_inhibit, fault_active, scope_exit;
    logic pause_valid, resume_valid;
    logic [31:0] scope_epoch, pause_epoch, resume_epoch;
    wire pause_ready, resume_ready, paused, pause_block, restart_full_period;
    wire [31:0] paused_epoch;
    int unsigned checks;

    VX_hbm3e_rs_patrol_pause_owner dut (.*);

    task automatic sample(input logic ok, input string what);
        ++checks;
        if (ok !== 1'b1) $fatal(1, "pause check %d: %s", checks, what);
    endtask

    task automatic tick;
        #1; clk=1;
        #1; clk=0;
        #1;
    endtask

    task automatic settle;
        #1;
    endtask

    task automatic clean;
        reset=1;scope_live=1;scope_epoch=32'hdead_beef;between_round_delay=1;
        disable_inhibit=0;fault_active=0;scope_exit=0;
        pause_valid=0;resume_valid=0;pause_epoch=scope_epoch;resume_epoch=scope_epoch;
        tick();
        sample(!pause_ready&&!resume_ready&&!pause_block&&!paused&&!restart_full_period, "reset is quiescent");
        reset=0;settle();
        sample(pause_ready&&!resume_ready&&!paused&&!pause_block&&paused_epoch==0, "idle offer has no pause");
    endtask

    task automatic take_pause;
        pause_valid=1;settle();
        sample(pause_ready&&!resume_ready&&pause_block&&!restart_full_period, "pause blocks the actual acceptance edge");
        tick();
        pause_valid=0;settle();
        sample(!pause_ready&&resume_ready&&pause_block&&paused&&paused_epoch==scope_epoch, "accepted pause retains exact epoch");
    endtask

    initial begin
        clk=0;
        clean();
        // Check eligibility without ever advancing the inherited period timer.
        for (int i=0; i<32; ++i) begin
            scope_live=1'(i>>4);
            between_round_delay=1'(i>>3);
            disable_inhibit=1'(i>>2);
            fault_active=1'(i>>1);
            scope_exit=1'(i);
            pause_valid=0;
            settle();
            sample(pause_ready==(i==24)&&!resume_ready&&!pause_block&&!restart_full_period&&!paused,
                   "only original live between-round eligibility can offer a pause take");
        end
        clean();
        pause_epoch=32'h5ead_beef;pause_valid=1;settle();
        sample(!pause_ready&&!pause_block,"reject an exact-width epoch mismatch before ownership");
        tick();
        sample(!paused&&paused_epoch==0,"bad pause did not book an epoch");
        pause_valid=0;pause_epoch=scope_epoch;
        take_pause();

        // Inhibit and transient metadata inconsistency cannot manufacture a resume.
        for (int i=0; i<32; ++i) begin
            scope_live=1'(i>>4);
            between_round_delay=1'(i>>3);
            disable_inhibit=1'(i>>2);
            fault_active=1'(i>>1);
            scope_exit=1'(i);
            resume_valid=0;
            settle();
            sample(resume_ready==(i==24)&&!pause_ready&&pause_block&&!restart_full_period,
                   "retained timer block cannot be lost to unrelated input combination");
        end
        scope_live=1;between_round_delay=1;disable_inhibit=0;fault_active=0;scope_exit=0;
        resume_epoch=32'hdead_beee;resume_valid=1;settle();
        sample(!resume_ready&&pause_block&&!restart_full_period,"wrong resume must keep original pause");
        tick();
        scope_epoch=32'hbead_beef;scope_exit=1;resume_epoch=scope_epoch;
        settle();
        sample(!resume_ready&&pause_block&&!restart_full_period,"different owner cannot clear or reload");
        tick();
        scope_epoch=32'hdead_beef;scope_exit=0;resume_epoch=scope_epoch;settle();
        sample(paused&&paused_epoch==scope_epoch&&resume_ready&&restart_full_period&&pause_block,
               "real exact resume emits only the full-period restart");
        tick();
        resume_valid=0;settle();
        sample(!paused&&paused_epoch==0&&!restart_full_period&&!pause_block&&pause_ready,"resume only emitted one restart");
        take_pause();
        disable_inhibit=1;resume_valid=1;settle();
        sample(!resume_ready&&!restart_full_period&&pause_block,"disable authority outranks simultaneous resume");
        tick();
        scope_exit=1;settle();
        sample(!resume_ready&&!restart_full_period,"genuine exact exit does not load a period");
        tick();
        scope_live=0;resume_valid=0;scope_exit=0;settle();
        sample(!pause_ready&&!resume_ready&&!pause_block&&!paused&&paused_epoch==0,"paid exit retired the exact pause marker");
        clean();
        scope_epoch=0;pause_epoch=0;pause_valid=1;settle();
        sample(!pause_ready&&!pause_block,"epoch zero cannot book");
        tick();
        sample(!paused,"zero epoch changed no state");
        $display("PASS p157_patrol_pause_owner checks=%0d",checks);
        $finish;
    end
endmodule
