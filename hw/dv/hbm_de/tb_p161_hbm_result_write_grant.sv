// SPDX-License-Identifier: Apache-2.0
module tb_p161_hbm_result_write_grant;
    logic clk;
    initial begin clk=0; forever #2 clk=~clk; end
    logic reset, source_launch, write_retired, independent_fault, auth_valid, cfg_terminal_allow;
    logic [31:0] source_launch_epoch, write_retired_epoch, auth_epoch;
    logic [63:0] source_window_base, source_window_end, auth_base, auth_end;
    logic [7:0] auth_tag;
    wire auth_ready, cfg_valid, cfg_enable, cfg_allow_read, cfg_allow_write, cfg_rsp_ready;
    wire [31:0] cfg_window_base, cfg_window_end;
    wire [7:0] cfg_tag;
    logic cfg_ready, cfg_rsp_valid;
    logic [7:0] cfg_rsp_tag;
    logic [1:0] cfg_rsp_status;
    wire auth_rsp_valid, auth_rsp_cfg_paid;
    logic auth_rsp_ready;
    wire [31:0] auth_rsp_epoch, dest_grant_epoch, booked_source_epoch;
    wire [7:0] auth_rsp_tag;
    wire [1:0] auth_rsp_status, auth_rsp_cfg_status;
    wire dest_grant_live, source_booked, grant_protocol_fault;
    wire [63:0] dest_grant_base, dest_grant_end, booked_source_base, booked_source_end;
    int unsigned checks=0, req_take, rsp_take, auth_take;
    VX_dxa_v2_hbm_result_write_grant dut (.*);

    always @(posedge clk) begin
        if (reset) begin req_take<=0; rsp_take<=0; auth_take<=0; end
        else begin
            if (cfg_valid && cfg_ready) req_take<=req_take+1;
            if (cfg_rsp_valid && cfg_rsp_ready) rsp_take<=rsp_take+1;
            if (auth_rsp_valid && auth_rsp_ready) auth_take<=auth_take+1;
        end
    end

    task automatic expect_true(bit cond,string msg);
        ++checks;
        if (!cond) $fatal(1,"%s",msg);
    endtask
    task automatic edge_next;
        @(posedge clk); @(negedge clk);
    endtask
    task automatic clear;
        reset=1; source_launch=0; source_launch_epoch=32'h92;
        source_window_base=64'h280; source_window_end=64'h340;
        write_retired=0; write_retired_epoch=32'h92; independent_fault=0;
        auth_valid=0; auth_epoch=32'h92; auth_tag=8'he2; auth_base=64'h340; auth_end=64'h380;
        cfg_terminal_allow=0; cfg_ready=0; cfg_rsp_valid=0; cfg_rsp_tag=8'he2; cfg_rsp_status=0;
        auth_rsp_ready=0;
        edge_next();
        expect_true({source_booked,dest_grant_live,auth_rsp_valid,grant_protocol_fault,
                     cfg_valid,cfg_rsp_ready,auth_ready,req_take,rsp_take,auth_take}=='0,"reset isolation");
        reset=0; edge_next();
    endtask
    task automatic book;
        source_launch=1; edge_next(); source_launch=0;
        // The original source bus can change after acceptance; the grant must
        // keep the true old reservation and exact epoch.
        source_window_base=64'h240; source_window_end=64'h400;
        source_launch_epoch=32'h0ff7;
        #1;
        expect_true(source_booked && booked_source_epoch==32'h92 &&
                    booked_source_base==64'h280 && booked_source_end==64'h340,
                    "original captured source reservation immutable");
        expect_true(!auth_ready && !cfg_valid && !dest_grant_live,"no retirement means no authority");
        edge_next();
        write_retired=1;
        write_retired_epoch=32'h93;
        #1;
        expect_true(!auth_ready,"wrong retired epoch does not open grant");
        edge_next();
        write_retired_epoch=32'h92;
    endtask
    task automatic submit(input logic [63:0] first,last);
        auth_base=first; auth_end=last; auth_valid=1;
        #1; expect_true(auth_ready,"exact received configuration request");
        edge_next(); auth_valid=0;
    endtask
    task automatic check_report(input logic [1:0] status,raw_status,input logic paid);
        #1;
        expect_true(auth_rsp_valid && auth_rsp_status==status && auth_rsp_tag==8'he2 &&
                    auth_rsp_epoch==32'h92 && auth_rsp_cfg_paid==paid &&
                    auth_rsp_cfg_status==raw_status,"typed grant result and original identity");
        expect_true(!dest_grant_live,"unaccepted public receipt grants no destination operation");
        edge_next();
    endtask
    task automatic no_cfg_for_bad(input logic [63:0] first,last);
        clear(); book(); submit(first,last);
        repeat(2) check_report(2'd1,2'd0,1'b0);
        auth_rsp_ready=1; edge_next(); auth_rsp_ready=0;
        expect_true(req_take==0 && rsp_take==0 && auth_take==1 && !dest_grant_live &&
                    !cfg_valid && !grant_protocol_fault,"bad local geometry not forwarded to real guard");
    endtask

    initial begin
        // Exact adjacency to the high end, including three separate holds.
        clear(); book(); submit(64'h340,64'h380);
        auth_base=0; auth_end=64'h40; auth_tag=0;
        repeat(3) begin
            #1;
            expect_true(cfg_valid && cfg_enable && cfg_allow_write && !cfg_allow_read &&
                        cfg_window_base==32'h340 && cfg_window_end==32'h380 && cfg_tag==8'he2 &&
                        req_take==0 && !dest_grant_live,"stable held exact permitted config");
            edge_next();
        end
        cfg_ready=1; edge_next(); cfg_ready=0;
        cfg_rsp_valid=1;
        repeat(3) begin
            #1;
            expect_true(!cfg_rsp_ready && !dest_grant_live && !auth_rsp_valid && req_take==1,
                        "real stock config receipt remains unpaid");
            edge_next();
        end
        cfg_terminal_allow=1; edge_next(); cfg_rsp_valid=0;
        repeat(3) check_report(2'd0,2'd0,1'b1);
        auth_rsp_ready=1; edge_next(); auth_rsp_ready=0;
        expect_true(dest_grant_live && dest_grant_epoch==32'h92 &&
                    dest_grant_base==64'h340 && dest_grant_end==64'h380 &&
                    req_take==1 && rsp_take==1 && auth_take==1 &&
                    !auth_ready && !cfg_valid && !auth_rsp_valid,"real grant paid exactly once");
        independent_fault=1; edge_next();
        expect_true(grant_protocol_fault && !dest_grant_live,"late scope fault closes permission");
        independent_fault=0; edge_next();
        expect_true(grant_protocol_fault && !dest_grant_live,"lost permission cannot silently return");

        no_cfg_for_bad(64'h2c0,64'h300); // inside original captured grant
        no_cfg_for_bad(64'h300,64'h380); // more than one aligned beat
        no_cfg_for_bad(64'h3e0,64'h420); // misaligned footprint
        no_cfg_for_bad(64'hffff_ffff_ffff_ffc0,64'd0); // widened carry, cannot wrap
        no_cfg_for_bad(64'h8000_0000,64'h8000_0040); // no mask-to-low address alias
        no_cfg_for_bad(64'h380,64'h340); // inverted half-open window

        // Exact adjacency on the low side; actual bad stock cfg result is a
        // different typed response from local geometry and never grants.
        clear(); book(); submit(64'h240,64'h280);
        #1;
        expect_true(cfg_valid && cfg_window_base==32'h240 && cfg_window_end==32'h280,
                    "exact low-side adjacency accepted");
        cfg_ready=1; edge_next(); cfg_ready=0;
        cfg_rsp_valid=1; cfg_rsp_status=2'd2; cfg_terminal_allow=1;
        edge_next(); cfg_rsp_valid=0;
        check_report(2'd2,2'd2,1'b1);
        auth_rsp_ready=1; edge_next();
        expect_true(req_take==1 && rsp_take==1 && auth_take==1 && !dest_grant_live,
                    "stock rejected grant cannot open write");

        clear(); book(); submit(64'h7fff_ffc0,64'h8000_0000);
        #1;
        expect_true(cfg_valid && cfg_window_base==32'h7fff_ffc0 && cfg_window_end==32'h8000_0000,
                    "exclusive aperture endpoint represents the last allowed beat");
        edge_next();
        independent_fault=1; // Already offered config must not be withdrawn.
        #1;
        expect_true(cfg_valid && cfg_window_end==32'h8000_0000 && !dest_grant_live,
                    "late fault did not retract original held config");
        cfg_ready=1; edge_next(); cfg_ready=0;
        cfg_rsp_valid=1; cfg_terminal_allow=1;
        edge_next(); cfg_rsp_valid=0;
        check_report(2'd3,2'd0,1'b1);
        auth_rsp_ready=1; edge_next();
        expect_true(grant_protocol_fault && !dest_grant_live && req_take==1 && rsp_take==1 && auth_take==1,
                    "genuine accepted late fault drains but cannot authorize");

        clear(); book(); submit(64'h340,64'h380);
        cfg_ready=1; edge_next(); cfg_ready=0;
        cfg_rsp_valid=1; cfg_rsp_tag=8'h45; cfg_terminal_allow=1;
        #1;
        expect_true(!cfg_rsp_ready,"foreign config head not paid");
        edge_next();
        cfg_rsp_tag=8'he2; edge_next();
        expect_true(grant_protocol_fault && !cfg_rsp_ready && !auth_rsp_valid && !dest_grant_live &&
                    req_take==1 && rsp_take==0 && auth_take==0,
                    "foreign head cannot be relabeled into qualified original pay");
        $display("PASS p161_hbm_result_write_grant checks=%0d",checks);
        $finish;
    end
endmodule
