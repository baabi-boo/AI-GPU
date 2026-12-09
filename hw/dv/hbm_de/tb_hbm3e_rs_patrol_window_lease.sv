// SPDX-License-Identifier: Apache-2.0
module tb_hbm3e_rs_patrol_window_lease;
    localparam logic [32:0] LO=33'h0_ffff_0000, HI=33'h1_0000_0000;
    logic clk, reset, scope_accept, scope_finish, finish_debt_left;
    logic [31:0] candidate_epoch, finish_epoch;
    logic [32:0] candidate_start, candidate_end;
    wire candidate_ok, scope_live, protocol_fault;
    wire [31:0] scope_epoch;
    wire [32:0] scope_start, scope_end;
    wire [26:0] scope_beats;
    wire [3:0] scope_target_mask;
    int unsigned checks, vectors;

    VX_hbm3e_rs_patrol_window_lease #(
        .APERTURE_BASE(LO), .APERTURE_END(HI), .MAX_BEATS(27'd256)
    ) dut (.*);

    task automatic ck(input logic value, input string message);
        ++checks;
        if(value !== 1'b1) $fatal(1,"%s check=%0d vector=%0d",message,checks,vectors);
    endtask
    task automatic tick;
        #1; clk=1;
        #1; clk=0;
        #1;
    endtask
    task automatic candidate(input logic [31:0] e,input logic [32:0] a,b);
        candidate_epoch=e;candidate_start=a;candidate_end=b;
        #1;
    endtask
    task automatic reset_owner;
        clk=0;reset=1;scope_accept=0;scope_finish=0;finish_debt_left=0;finish_epoch=0;
        candidate(1,LO,LO+33'd64);
        tick();
        ck(!candidate_ok,"reset masks admission");
        reset=0;
        #1;
        ck(candidate_ok&&!scope_live&&!protocol_fault&&scope_epoch==0,"reset clears ownership and high-water mark");
    endtask
    task automatic idle_geometry(input logic [31:0] e);
        ck(!scope_live&&scope_epoch==e&&scope_start==0&&scope_end==0&&scope_beats==0&&scope_target_mask==0,
           "idle geometry and monotonic epoch");
    endtask
    task automatic held_geometry(input logic [31:0] e,input logic [32:0] a,b,
                                 input logic [26:0] beats,input logic [3:0] mask);
        ck(scope_live&&scope_epoch==e&&scope_start==a&&scope_end==b,"exact owned epoch and endpoints");
        ck(scope_beats==beats&&scope_target_mask==mask,"beat count and rotated target lanes");
    endtask
    function automatic logic [3:0] oracle(input int unsigned count,lane);
        logic [3:0] mask;
        mask=0;
        for(int unsigned j=0;j<count;++j) mask[(lane+j)%4]=1;
        return mask;
    endfunction
    task automatic legal(input logic [31:0] e,input logic [32:0] a,b,
                         input logic [26:0] count,input logic [3:0] mask);
        ++vectors;
        candidate(e,a,b);
        ck(candidate_ok&&!protocol_fault,"legal subwindow admission");
        tick();
        ck(candidate_ok&&!scope_live,"unstrobed candidate owns nothing");
        scope_accept=1;
        tick();
        scope_accept=0;
        held_geometry(e,a,b,count,mask);
        candidate(e+32'd1,LO+33'd128,LO+33'd512);
        ck(!candidate_ok,"old lease excludes new credit");
        tick();
        held_geometry(e,a,b,count,mask);
        finish_epoch=e;scope_finish=1;
        #1;
        ck(!candidate_ok,"matching finish has no same-edge turnover");
        tick();
        scope_finish=0;
        idle_geometry(e);
        candidate(e,a,b);
        ck(!candidate_ok&&!protocol_fault,"spent epoch denied without fault");
    endtask
    task automatic illegal(input logic [31:0] e,input logic [32:0] a,b);
        ++vectors;
        candidate(e,a,b);
        ck(!candidate_ok,"malformed candidate denied");
        tick();
        idle_geometry(0);
        ck(!protocol_fault,"no fault for mere denied candidate");
    endtask
    task automatic book(input logic [31:0] e);
        candidate(e,LO+33'd192,LO+33'd320);
        ck(candidate_ok,"test lease initially legal");
        scope_accept=1;
        tick();
        scope_accept=0;
        held_geometry(e,LO+33'd192,LO+33'd320,27'd2,4'b1001);
    endtask
    initial begin : run_matrix
        logic [31:0] epoch;
        logic [32:0] a;
        reset_owner();
        illegal(0,LO,LO+33'd64);
        illegal(1,LO-33'd64,LO);
        illegal(1,LO+33'd1,LO+33'd64);
        illegal(1,LO,LO+33'd63);
        illegal(1,LO,LO);
        illegal(1,LO+33'd64,LO);
        illegal(1,LO,LO+33'd16448);
        illegal(1,HI-33'd64,HI+33'd64);
        illegal(1,HI,HI+33'd64);
        illegal(1,33'd0,33'd64);
        epoch=1;
        for(int unsigned lane=0;lane<4;++lane)
            for(int unsigned len=1;len<=256;++len) begin
                a=LO+33'(64*lane);
                legal(epoch,a,a+33'(64*len),27'(len),oracle(len,lane));
                ++epoch;
            end
        legal(epoch,HI-33'd64,HI,1,4'b1000);
        legal(32'hffff_ffff,HI-33'd16384,HI,256,4'hf);
        candidate(32'd1,LO,LO+33'd64);
        ck(!candidate_ok,"maximum full-width epoch does not wrap");
        idle_geometry(32'hffff_ffff);

        ++vectors;
        reset_owner();
        candidate(1,LO,LO);
        scope_accept=1;
        tick();
        scope_accept=0;
        idle_geometry(0);
        ck(protocol_fault,"trusted malformed acceptance faults");
        candidate(2,LO,LO+33'd64);
        tick();
        ck(protocol_fault&&!candidate_ok,"registered fault sticks and closes admission");

        ++vectors;
        reset_owner();
        scope_finish=1;finish_epoch=1;
        tick();
        scope_finish=0;
        idle_geometry(0);
        ck(protocol_fault,"finish without a live lease faults");

        ++vectors;
        reset_owner();
        book(31);finish_epoch=32;scope_finish=1;
        tick();
        scope_finish=0;
        held_geometry(31,LO+33'd192,LO+33'd320,27'd2,4'b1001);
        ck(protocol_fault,"wrong epoch cannot spend the genuine old lease");
        finish_epoch=31;scope_finish=1;
        tick();
        scope_finish=0;
        idle_geometry(31);
        ck(protocol_fault,"earned cleanup does not clear protocol fault");

        ++vectors;
        reset_owner();
        book(42);finish_epoch=42;finish_debt_left=1;scope_finish=1;
        tick();
        scope_finish=0;
        held_geometry(42,LO+33'd192,LO+33'd320,27'd2,4'b1001);
        ck(protocol_fault,"finish with outstanding debt cannot retire");
        finish_debt_left=0;scope_finish=1;
        tick();
        scope_finish=0;
        idle_geometry(42);

        ++vectors;
        reset_owner();
        book(50);candidate(51,LO,LO+33'd64);
        finish_epoch=50;scope_finish=1;scope_accept=1;
        tick();
        scope_accept=0;scope_finish=0;
        idle_geometry(50);
        ck(protocol_fault&&!candidate_ok,"illegal successor cannot revoke earned old finish");

        ++vectors;
        reset_owner();
        candidate(61,LO,LO+33'd64);
        finish_epoch=61;scope_finish=1;scope_accept=1;
        tick();
        scope_finish=0;scope_accept=0;
        held_geometry(61,LO,LO+33'd64,27'd1,4'b0001);
        ck(protocol_fault&&!candidate_ok,"premature finish cannot erase a real new acceptance");
        reset_owner();
        $display("PASS p153_patrol_window_lease checks=%0d vectors=%0d",checks,vectors);
        $finish;
    end
endmodule
