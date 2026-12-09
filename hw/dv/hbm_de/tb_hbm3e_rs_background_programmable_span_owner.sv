// SPDX-License-Identifier: Apache-2.0
// Directed pin-level qualification of the real cadence + lease binding.
// The span terminal below is a synthetic handshake model, not a PHY result.
module tb_hbm3e_rs_background_programmable_span_owner;
    localparam logic [32:0] BASE=33'h0_0000_2440, ENDING=33'h0_0000_2500;

    logic clk,reset,media_open,fabric_protocol_fault;
    logic arm_valid,disable_valid;
    logic [31:0] arm_epoch,arm_period_cycles,disable_epoch;
    logic [32:0] arm_start_addr,arm_end_addr;
    logic [7:0] arm_rounds;
    wire arm_ready,disable_ready,active,stopping,parked,protocol_fault;

    wire span_run_valid;
    logic span_run_ready;
    wire [7:0] span_run_tag;
    wire [32:0] span_run_start_addr,span_run_end_addr;
    wire [26:0] span_run_max_attempts;
    wire [31:0] span_run_max_lane_cycles;
    wire [15:0] span_run_gap_cycles;

    logic span_rsp_valid,round_ready;
    wire span_rsp_ready,round_valid;
    logic [7:0] span_rsp_tag;
    logic [2:0] span_rsp_status;
    logic [32:0] span_rsp_start_addr,span_rsp_end_addr,span_rsp_plan_end_addr;
    logic [3:0] span_rsp_target_mask,span_rsp_launch_mask,span_rsp_receipt_mask;
    logic [26:0] span_rsp_total_attempted,span_rsp_total_clean,span_rsp_total_repaired;
    wire [31:0] round_epoch;
    wire [7:0] round_index;
    int unsigned checks,completed;

    VX_hbm3e_rs_background_programmable_span_owner #(
        .APERTURE_BASE(BASE), .APERTURE_END(ENDING),
        .LEASE_MAX_BEATS(27'd3), .MAX_LANE_CYCLES(32'd1200), .LANE_GAP_CYCLES(16'd2)
    ) dut (.*);

    task automatic ck(input logic test,input string error);
        ++checks;
        if (test!==1'b1) $fatal(1,"%s (check %0d)",error,checks);
    endtask
    task automatic tick;
        #1;clk=1;
        #1;clk=0;
        #1;
    endtask
    task automatic no_progress;
        ck(!span_run_valid&&!round_valid&&!span_rsp_ready,"no exposed run or result");
    endtask
    task automatic set_arm(input logic[31:0] epoch,input logic[32:0] a,b,input logic[7:0] rounds);
        arm_epoch=epoch;arm_start_addr=a;arm_end_addr=b;arm_rounds=rounds;
        arm_period_cycles=32'd3;
        #1;
    endtask
    task automatic arm;
        ck(arm_ready&&!active&&!parked&&!protocol_fault,"valid arm accepted while idle");
        arm_valid=1;
        tick();
        arm_valid=0;
        ck(active&&!arm_ready&&!stopping,"complete lease booked before interval");
        no_progress();
    endtask
    task automatic cadence;
        repeat(2) begin
            tick();
            no_progress();
        end
        tick();
        ck(span_run_valid && !round_valid,"new run appears only at full interval");
    endtask
    task automatic offered(input logic[32:0] a,b,input logic[26:0] count,input logic[7:0] token);
        ck(span_run_valid&&span_run_start_addr==a&&span_run_end_addr==b&&span_run_tag==token,
           "accepted owner retains original dynamic endpoints and tag");
        ck(span_run_max_attempts==count&&span_run_max_lane_cycles==1200&&span_run_gap_cycles==2,
           "lease geometry and unchanged stock pacing");
    endtask
    task automatic report(input logic[31:0] e,input logic[7:0] index,token,
                          input logic[32:0] a,b,input logic[26:0] count,input logic[3:0] mask);
        span_run_ready=1;
        tick();
        span_run_ready=0;
        ck(!span_run_valid&&!round_valid,"real RUN payment enters result wait");
        span_rsp_tag=token;span_rsp_start_addr=a;span_rsp_end_addr=b;span_rsp_plan_end_addr=b;
        span_rsp_target_mask=mask;span_rsp_launch_mask=mask;span_rsp_receipt_mask=mask;
        span_rsp_total_attempted=count;span_rsp_total_clean=count;span_rsp_total_repaired=0;
        span_rsp_valid=1;
        #1;
        repeat(5) begin
            ck(round_valid&&!span_rsp_ready&&round_epoch==e&&round_index==index&&!span_run_valid,
               "actual report retained without retiring lease while held");
            tick();
        end
        round_ready=1;
        #1;
        ck(span_rsp_ready&&round_valid&&!span_run_valid,"matching paid result only");
        tick();
        span_rsp_valid=0;round_ready=0;
        #1;
        ++completed;
        no_progress();
    endtask

    initial begin
        clk=0;reset=1;media_open=0;fabric_protocol_fault=0;
        arm_valid=0;disable_valid=0;disable_epoch=0;span_run_ready=0;
        span_rsp_valid=0;round_ready=0;span_rsp_status=0;span_rsp_tag=0;
        span_rsp_start_addr=0;span_rsp_end_addr=0;span_rsp_plan_end_addr=0;
        span_rsp_target_mask=0;span_rsp_launch_mask=0;span_rsp_receipt_mask=0;
        span_rsp_total_attempted=0;span_rsp_total_clean=0;span_rsp_total_repaired=0;
        set_arm(1,BASE,BASE+33'd64,1);
        tick();reset=0;
        #1;
        ck(!arm_ready,"closed mount");
        media_open=1;
        set_arm(7,BASE-33'd64,BASE+33'd64,1);
        arm_valid=1;
        tick();
        arm_valid=0;
        ck(!arm_ready&&!active&&!protocol_fault,"bad window not accepted or faulted");

        set_arm(8,BASE,BASE+33'd64,2);
        arm();
        disable_epoch=8;disable_valid=1;
        #1;
        ck(disable_ready,"own pre-offer cancel offered");
        tick();
        disable_valid=0;
        #1;
        ck(!active&&!span_run_valid&&!arm_ready&&!protocol_fault,"cancel retires lease without token; epoch remains spent");

        set_arm(9,BASE,BASE+33'd64,2);
        arm();
        cadence();
        offered(BASE,BASE+33'd64,1,1);
        tick();
        set_arm(10,BASE+33'd64,ENDING,2);
        disable_epoch=9;disable_valid=1;
        #1;
        ck(disable_ready&&stopping&&!arm_ready,"disable cannot cancel a held span offer");
        tick();
        disable_valid=0;
        offered(BASE,BASE+33'd64,1,1);
        report(9,1,1,BASE,BASE+33'd64,1,4'b0010);
        ck(!active&&arm_ready&&!protocol_fault,"paid old report retires canceled epoch");

        arm();
        cadence();
        offered(BASE+33'd64,ENDING,2,2);
        report(10,1,2,BASE+33'd64,ENDING,2,4'b1100);
        ck(active&&!arm_ready&&!protocol_fault,"first clean round of multiple rounds retains lease");
        set_arm(11,BASE,BASE+33'd64,1);
        cadence();
        offered(BASE+33'd64,ENDING,2,3);
        report(10,2,3,BASE+33'd64,ENDING,2,4'b1100);
        ck(completed==3&&!active&&!parked&&!protocol_fault&&arm_ready,"third real result pays and releases aperture");
        $display("PASS p153_programmable_cadence checks=%0d rounds=%0d",checks,completed);
        $finish;
    end
endmodule
