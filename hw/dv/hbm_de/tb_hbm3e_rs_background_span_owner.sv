// SPDX-License-Identifier: Apache-2.0

// Pin tests use controlled stage responses, not PHY or stock pipeline simulation.
module tb_hbm3e_rs_background_span_owner;
    logic clk;
    logic reset;
    logic media_open;
    logic fabric_protocol_fault;
    logic arm_valid;
    logic arm_ready;
    logic [31:0] arm_epoch;
    logic [31:0] arm_period_cycles;
    logic [7:0] arm_rounds;
    logic disable_valid;
    logic disable_ready;
    logic [31:0] disable_epoch;
    logic active;
    logic stopping;
    logic parked;
    logic protocol_fault;
    logic span_run_valid;
    logic span_run_ready;
    logic [7:0] span_run_tag;
    logic [32:0] span_run_start_addr;
    logic [32:0] span_run_end_addr;
    logic [26:0] span_run_max_attempts;
    logic [31:0] span_run_max_lane_cycles;
    logic [15:0] span_run_gap_cycles;
    logic span_rsp_valid;
    logic span_rsp_ready;
    logic [7:0] span_rsp_tag;
    logic [2:0] span_rsp_status;
    logic [32:0] span_rsp_start_addr;
    logic [32:0] span_rsp_end_addr;
    logic [32:0] span_rsp_plan_end_addr;
    logic [3:0] span_rsp_target_mask;
    logic [3:0] span_rsp_launch_mask;
    logic [3:0] span_rsp_receipt_mask;
    logic [26:0] span_rsp_total_attempted;
    logic [26:0] span_rsp_total_clean;
    logic [26:0] span_rsp_total_repaired;
    logic round_valid;
    logic round_ready;
    logic [31:0] round_epoch;
    logic [7:0] round_index;

    VX_hbm3e_rs_background_span_owner #(
        .WINDOW_BASE(33'h080004040), .WINDOW_END(33'h080004100),
        .MAX_LANE_CYCLES(32'd1200), .LANE_GAP_CYCLES(16'd2)
    ) dut (
        .clk (clk),
        .reset (reset),
        .media_open (media_open),
        .fabric_protocol_fault (fabric_protocol_fault),
        .arm_valid (arm_valid),
        .arm_ready (arm_ready),
        .arm_epoch (arm_epoch),
        .arm_period_cycles (arm_period_cycles),
        .arm_rounds (arm_rounds),
        .disable_valid (disable_valid),
        .disable_ready (disable_ready),
        .disable_epoch (disable_epoch),
        .active (active),
        .stopping (stopping),
        .parked (parked),
        .protocol_fault (protocol_fault),
        .span_run_valid (span_run_valid),
        .span_run_ready (span_run_ready),
        .span_run_tag (span_run_tag),
        .span_run_start_addr (span_run_start_addr),
        .span_run_end_addr (span_run_end_addr),
        .span_run_max_attempts (span_run_max_attempts),
        .span_run_max_lane_cycles (span_run_max_lane_cycles),
        .span_run_gap_cycles (span_run_gap_cycles),
        .span_rsp_valid (span_rsp_valid),
        .span_rsp_ready (span_rsp_ready),
        .span_rsp_tag (span_rsp_tag),
        .span_rsp_status (span_rsp_status),
        .span_rsp_start_addr (span_rsp_start_addr),
        .span_rsp_end_addr (span_rsp_end_addr),
        .span_rsp_plan_end_addr (span_rsp_plan_end_addr),
        .span_rsp_target_mask (span_rsp_target_mask),
        .span_rsp_launch_mask (span_rsp_launch_mask),
        .span_rsp_receipt_mask (span_rsp_receipt_mask),
        .span_rsp_total_attempted (span_rsp_total_attempted),
        .span_rsp_total_clean (span_rsp_total_clean),
        .span_rsp_total_repaired (span_rsp_total_repaired),
        .round_valid (round_valid),
        .round_ready (round_ready),
        .round_epoch (round_epoch),
        .round_index (round_index)
    );

    task automatic clear_inputs();
        media_open = '0;
        arm_valid = '0;
        arm_epoch = '0;
        arm_period_cycles = '0;
        arm_rounds = '0;
        disable_valid = '0;
        disable_epoch = '0;
        span_run_ready = '0;
        span_rsp_valid = '0;
        span_rsp_tag = '0;
        span_rsp_status = '0;
        span_rsp_start_addr = '0;
        span_rsp_end_addr = '0;
        span_rsp_plan_end_addr = '0;
        span_rsp_target_mask = '0;
        span_rsp_launch_mask = '0;
        span_rsp_receipt_mask = '0;
        span_rsp_total_attempted = '0;
        span_rsp_total_clean = '0;
        span_rsp_total_repaired = '0;
        round_ready = '0;
    endtask

    localparam logic [32:0] FIRST = 33'h080004040;
    localparam logic [32:0] LIMIT = 33'h080004100;
    localparam logic [3:0] LANES = 4'b1110;
    int checks, cycles;
    logic manual_fault, clocked_fault_request, clocked_fault_q;
    assign fabric_protocol_fault = manual_fault || clocked_fault_q;
    always_ff @(posedge clk) begin
        if (reset) clocked_fault_q <= 1'b0;
        else if (clocked_fault_request) clocked_fault_q <= 1'b1;
    end
    logic [7:0] tag_first, tag_second;
    task automatic want(input logic okay, input string label);
        ++checks;
        if (okay !== 1'b1) $fatal(1,"cadence cycle %0d: %s",cycles,label);
    endtask
    task automatic tick();
        #1; clk=1; #1; clk=0; #1; ++cycles;
    endtask
    task automatic init();
        reset=1;
        clear_inputs();
        manual_fault=0;
        clocked_fault_request=0;
        tick(); tick(); reset=0; media_open=1; #1;
    endtask
    task automatic arm(input logic [31:0] epoch, period, input logic [7:0] rounds);
        arm_epoch=epoch;
        arm_period_cycles=period;
        arm_rounds=rounds;
        arm_valid=1;
        #1;
        want(arm_ready && !span_run_valid, "ARM accepts only before new cadence");
        tick();
        arm_valid=0;
        #1;
        want(active && !stopping,"owned arm starts healthy active cadence");
    endtask
    task automatic run_take(input int period, stalls, output logic [7:0] tag);
        for (int i=0;i<period;++i) begin
            want(!span_run_valid, "no premature periodic RUN");
            tick();
        end
        want(span_run_valid, "period completed without software RUN");
        tag=span_run_tag;
        repeat (stalls) begin
            want(span_run_valid && span_run_tag==tag && span_run_start_addr==FIRST
                 && span_run_end_addr==LIMIT && span_run_max_attempts==27'd3
                 && span_run_max_lane_cycles==32'd1200 && span_run_gap_cycles==16'd2,
                 "immutable owned RUN and exact fixed bounds");
            tick();
        end
        span_run_ready=1; #1;
        want(span_run_valid && span_run_tag==tag, "real old RUN pays");
        tick();
        span_run_ready=0;
        #1;
    endtask
    task automatic offer_rsp(input logic [7:0] tag, input logic [2:0] status);
        span_rsp_valid=1;
        span_rsp_tag=tag;
        span_rsp_status=status;
        span_rsp_start_addr=FIRST;
        span_rsp_end_addr=LIMIT;
        span_rsp_plan_end_addr=LIMIT;
        span_rsp_target_mask=LANES;
        span_rsp_launch_mask=LANES;
        span_rsp_receipt_mask=LANES;
        span_rsp_total_attempted=27'd3;
        span_rsp_total_clean=status==0 ? 27'd2 : 27'd1;
        span_rsp_total_repaired=27'd1;
        #1;
    endtask
    task automatic pay_rsp(input logic [31:0] epoch, input logic [7:0] index, input int hold_cycles);
        repeat (hold_cycles) begin
            want(round_valid && round_epoch==epoch && round_index==index
                 && !span_rsp_ready && !span_run_valid, "result held; no uncredited interval");
            tick();
        end
        round_ready=1; #1;
        want(round_valid && span_rsp_ready && !span_run_valid, "actual outward and lower report share one pay");
        tick();
        round_ready=0;
        span_rsp_valid=0;
        #1;
    endtask
    task automatic quiet(input int clocks);
        repeat (clocks) begin
            want(!span_run_valid && !round_valid, "no extra patrol after bounded stop");
            tick();
        end
    endtask
    initial begin
        clk=0; checks=0; cycles=0;
        // Timer resumes from real public pay, not the earlier stock offer.
        init(); arm(1,3,2); run_take(3,2,tag_first);
        offer_rsp(tag_first,0); pay_rsp(1,1,8); run_take(3,0,tag_second);
        want(tag_second!=tag_first, "new round has independent stock tag");
        offer_rsp(tag_second,0); pay_rsp(1,2,2); quiet(9);
        // Valid disable wins the actual timer maturity edge.
        init(); arm(1,1,3);
        disable_valid=1; disable_epoch=1; #1;
        want(disable_ready && !span_run_valid, "same-edge valid disable precedes fresh launch");
        tick(); disable_valid=0; #1; quiet(8);
        // Disable during a visible stalled original RUN cannot withdraw it.
        init(); arm(1,1,3); tick();
        want(span_run_valid, "original offer outgoing after interval");
        tag_first=span_run_tag;
        disable_valid=1; disable_epoch=1; #1;
        want(disable_ready && span_run_valid && stopping, "disable can pay while owning an older RUN");
        tick(); disable_valid=0; #1;
        repeat (4) begin
            want(span_run_valid && span_run_tag==tag_first, "older stalled RUN unaffected by disable");
            tick();
        end
        span_run_ready=1; tick(); span_run_ready=0;
        offer_rsp(tag_first,0); pay_rsp(1,1,3); quiet(8);
        // Typed matching media failure pays once and needs explicit higher epoch.
        init(); arm(9,2,3); run_take(2,0,tag_first);
        offer_rsp(tag_first,5); pay_rsp(9,1,3); quiet(9);
        arm(10,2,1); run_take(2,0,tag_second);
        want(tag_second!=tag_first, "new legal epoch does not reuse old stock tag");
        offer_rsp(tag_second,0); pay_rsp(10,1,2); quiet(6);
        // An actual late fabric fault cannot retract an already offered report.
        init(); arm(1,2,3); run_take(2,0,tag_first);
        offer_rsp(tag_first,0);
        want(round_valid && !span_rsp_ready, "exact report is presented before late fault");
        tick(); manual_fault=1; #1;
        pay_rsp(1,1,3); quiet(9);
        want(protocol_fault && parked, "later transport fault parks without automatic rearm");
        // A different stock tag cannot spend the already paid RUN debt.
        init(); arm(1,2,3); run_take(2,0,tag_first);
        offer_rsp(tag_first^8'h80,0); round_ready=1; #1;
        repeat (9) begin
            want(!span_rsp_ready && !round_valid && !span_run_valid, "foreign tag not a qualified payable head");
            tick();
        end
        want(protocol_fault && parked, "foreign head is a reset-only protocol fault");
        // Declaring the format is distinct from committed media_open.
        init(); media_open=0; arm_valid=1;arm_epoch=1;arm_period_cycles=1;arm_rounds=1;#1;
        repeat (5) begin
            want(!arm_ready && !span_run_valid && !round_valid,"closed format denies scheduler admission");
            tick();
        end
        // A stock-like registered fault is sampled on precisely the
        // interval maturity edge. No RUN was previously exposed.
        init(); arm(2,1,3);
        span_run_ready=1;
        clocked_fault_request=1;
        #1;
        want(!span_run_valid && !protocol_fault, "maturity edge starts clean before registered sampling");
        tick();
        want(protocol_fault && !span_run_valid, "newly visible fault fences the first unexposed RUN");
        quiet(5);
        // A later registered fault cannot erase a prior genuinely sampled
        // stalled RUN, nor prevent payment of the matching owned result.
        init(); arm(2,1,3); tick();
        want(span_run_valid && !span_run_ready, "actual offered RUN is waiting for stock");
        tag_first=span_run_tag;
        tick();
        clocked_fault_request=1;
        #1;
        tick();
        want(protocol_fault && span_run_valid && span_run_tag==tag_first,
             "previous sampled stalled head remains owned through fault");
        span_run_ready=1; #1;
        want(span_run_valid && span_run_tag==tag_first, "actual old RUN pays despite late fault");
        tick(); span_run_ready=0;
        offer_rsp(tag_first,0); pay_rsp(2,1,3); quiet(5);
        $display("PASS p150_rs_background_span_owner_boundary scenarios=9 checks=%0d cycles=%0d",checks,cycles);
        $finish;
    end
endmodule
