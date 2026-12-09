// SPDX-License-Identifier: Apache-2.0
module tb_hbm3e_rs_patrol_aperture_select;
    localparam logic [32:0] LO=33'h0_ffff_fe00, EO=33'h0_ffff_ff00;
    localparam logic [32:0] LR=33'h0_ffff_ff40, ER=33'h1_0000_0000;
    logic clk,reset,scope_accept,scope_finish,finish_debt_left;
    logic [31:0] candidate_epoch,finish_epoch;
    logic [32:0] candidate_start,candidate_end;
    wire configuration_ok,candidate_ok,scope_live,protocol_fault;
    wire [31:0] scope_epoch;
    wire [32:0] scope_start,scope_end;
    wire [26:0] scope_beats;
    wire [3:0] scope_target_mask;
    wire [1:0] scope_aperture_mask;
    int unsigned checks,vectors;

    VX_hbm3e_rs_patrol_aperture_select #(
        .APERTURE_BASE({LR,LO}),.APERTURE_END({ER,EO}),.APERTURE_MAX_BEATS({27'd3,27'd2})
    ) dut (.*);

    logic [31:0] probe_epoch;
    logic [32:0] probe_start,probe_end;
    wire [4:0] probe_configuration,probe_candidate,probe_quiet;
    for(genvar k=0;k<5;++k) begin : g_policy
        localparam logic [1:0] ENABLE=(k==1)?2'b00:((k==3)?2'b01:2'b11);
        localparam logic [32:0] RBASE=(k==4)?33'h2481:33'h2480;
        localparam logic [32:0] LEND=(k==2)?33'h24c0:33'h2480;
        localparam logic [32:0] REND=(k==3)?33'd0:33'h2500;
        localparam logic [26:0] RCAP=(k==3)?27'd0:27'd2;
        wire live,fault;
        wire [31:0] epoch;
        wire [32:0] a,b;
        wire [26:0] n;
        wire [3:0] lanes;
        wire [1:0] pick;
        VX_hbm3e_rs_patrol_aperture_select #(
            .APERTURE_ENABLE(ENABLE),.APERTURE_BASE({RBASE,33'h2440}),
            .APERTURE_END({REND,LEND}),.APERTURE_MAX_BEATS({RCAP,27'd1})
        ) probe (
            .clk,.reset,.candidate_epoch(probe_epoch),.candidate_start(probe_start),.candidate_end(probe_end),
            .candidate_ok(probe_candidate[k]),.scope_accept(1'b0),.scope_finish(1'b0),.finish_epoch(32'd0),
            .finish_debt_left(1'b0),.scope_live(live),.scope_epoch(epoch),.scope_start(a),.scope_end(b),
            .scope_beats(n),.scope_target_mask(lanes),.protocol_fault(fault),
            .configuration_ok(probe_configuration[k]),.scope_aperture_mask(pick)
        );
        assign probe_quiet[k]=!live&&!fault&&epoch==0&&a==0&&b==0&&n==0&&lanes==0&&pick==0;
    end

    task automatic ck(input logic ok,input string why);
        ++checks;
        if(ok!==1'b1) $fatal(1,"%s (vector=%0d check=%0d)",why,vectors,checks);
    endtask
    task automatic tick;
        #1;clk=1;
        #1;clk=0;
        #1;
    endtask
    task automatic offer(input logic [31:0] e,input logic [32:0] a,b);
        candidate_epoch=e;candidate_start=a;candidate_end=b;
        #1;
    endtask
    task automatic idle(input logic [31:0] e);
        ck(!scope_live&&scope_epoch==e&&scope_start==0&&scope_end==0&&
           scope_beats==0&&scope_target_mask==0&&scope_aperture_mask==0,
           "inactive metadata is zero except retained epoch floor");
    endtask
    task automatic own(input logic [31:0] e,input logic [32:0] a,b,
                       input logic [26:0] n,input logic [3:0] mask,input logic [1:0] id);
        ck(scope_live&&scope_epoch==e&&scope_start==a&&scope_end==b&&
           scope_beats==n&&scope_target_mask==mask&&scope_aperture_mask==id,
           "exact retained authorization and lease geometry");
    endtask
    task automatic reset_all;
        clk=0;reset=1;scope_accept=0;scope_finish=0;finish_debt_left=0;finish_epoch=0;
        probe_epoch=1;probe_start=33'h2440;probe_end=33'h2480;
        offer(1,LO,LO+33'd64);
        tick();
        ck(!candidate_ok,"reset masks candidate");
        reset=0;
        #1;
        ck(configuration_ok&&candidate_ok&&!protocol_fault,"valid gap policy after reset");
        idle(0);
    endtask
    task automatic deny(input logic [31:0] e,input logic[32:0] a,b,input logic[31:0] floor);
        ++vectors;
        offer(e,a,b);
        ck(!candidate_ok,"unauthorized window or stale epoch");
        tick();
        ck(!protocol_fault,"unaccepted public rejection is not a fault");
        idle(floor);
    endtask
    task automatic take(input logic[31:0] e,input logic[32:0] a,b,input logic[26:0] n,
                        input logic[3:0] masks,input logic[1:0] owner);
        ++vectors;
        offer(e,a,b);
        ck(candidate_ok&&!scope_live,"unique legal row");
        tick();
        ck(!scope_live,"unstrobed legal offer owns nothing");
        scope_accept=1;
        tick();
        scope_accept=0;
        own(e,a,b,n,masks,owner);
    endtask
    task automatic finish(input logic[31:0] e);
        finish_epoch=e;scope_finish=1;finish_debt_left=0;
        #1;
        ck(!candidate_ok,"no same-edge successor through real finish");
        tick();
        scope_finish=0;
        idle(e);
    endtask

    initial begin
        reset_all();
        ++vectors;
        ck(probe_configuration==5'b01001&&probe_candidate==5'b01001&&probe_quiet==5'b11111,
           "adjacent accepted, no rows or overlap denied, disabled malformed row ignored");
        probe_start=33'h2480;probe_end=33'h2500;
        #1;
        ck(probe_candidate==5'b00001,"exact adjacent upper authorization and disabled row denial");
        probe_start=33'h2440;probe_end=33'h24c0;
        #1;
        ck(probe_candidate==0,"convex union cannot replace positive whole-row match");

        deny(0,LO,LO+33'd64,0);
        deny(1,LO+33'd1,LO+33'd64,0);
        deny(1,LO,LO+33'd63,0);
        deny(1,LO,LO,0);
        deny(1,LO+33'd64,LO,0);
        deny(1,LO-33'd64,LO,0);
        deny(1,LO,LO+33'd192,0);
        deny(1,EO,LR,0);
        deny(1,EO-33'd64,LR+33'd64,0);
        deny(1,ER-33'd64,ER+33'd64,0);

        take(17,EO-33'd128,EO,2,4'b1100,2'b01);
        offer(18,LR,ER);tick();
        ck(!candidate_ok&&!protocol_fault,"a younger row cannot grab held window");
        own(17,EO-33'd128,EO,2,4'b1100,2'b01);
        finish(17);
        deny(17,LR,ER,17);
        take(18,LR,ER,3,4'b1110,2'b10);
        offer(19,LO,LO+33'd64);tick();
        own(18,LR,ER,3,4'b1110,2'b10);
        finish(18);
        take(32'hffff_ffff,ER-33'd64,ER,1,4'b1000,2'b10);
        finish(32'hffff_ffff);
        deny(0,LO,LO+33'd64,32'hffff_ffff);

        reset_all();
        ++vectors;
        offer(19,EO-33'd64,LR+33'd64);
        scope_accept=1;tick();scope_accept=0;
        idle(0);
        ck(protocol_fault&&!candidate_ok,"impossible internal cross-row accept faults without ownership");

        reset_all();
        take(20,LR,ER,3,4'b1110,2'b10);
        offer(21,LO,LO+33'd64);
        scope_accept=1;tick();scope_accept=0;
        ck(protocol_fault,"impossible new acceptance while old valid is sticky");
        own(20,LR,ER,3,4'b1110,2'b10);
        finish(20);
        ck(protocol_fault&&!candidate_ok,"earned retirement doesn't clear policy fault");

        reset_all();
        take(21,LR,ER,3,4'b1110,2'b10);
        ++vectors;
        offer(22,EO-33'd64,LR+33'd64);
        scope_accept=1;tick();scope_accept=0;
        ck(protocol_fault&&!candidate_ok,"selector-local rejection with an old held row is sticky");
        own(21,LR,ER,3,4'b1110,2'b10);
        finish(21);
        ck(protocol_fault&&!candidate_ok,"selector-local fault does not consume earned finish");

        reset_all();
        take(22,LO,LO+33'd64,1,4'b0001,2'b01);
        finish_epoch=23;scope_finish=1;tick();scope_finish=0;
        ck(protocol_fault,"wrong epoch finish acknowledged no owner");
        own(22,LO,LO+33'd64,1,4'b0001,2'b01);
        finish(22);

        reset_all();
        take(23,LR,ER,3,4'b1110,2'b10);
        finish_epoch=23;finish_debt_left=1;scope_finish=1;
        tick();scope_finish=0;
        own(23,LR,ER,3,4'b1110,2'b10);
        ck(protocol_fault,"finish cannot erase real outstanding work");
        finish(23);

        reset_all();
        take(24,LO,LO+33'd64,1,4'b0001,2'b01);
        offer(25,LR,ER);scope_accept=1;scope_finish=1;finish_epoch=24;
        tick();scope_accept=0;scope_finish=0;
        idle(24);
        ck(protocol_fault&&!candidate_ok,"simultaneous illegal successor cannot erase earned old finish");
        reset_all();
        $display("PASS p155_patrol_aperture_select checks=%0d vectors=%0d",checks,vectors);
        $finish;
    end
endmodule
