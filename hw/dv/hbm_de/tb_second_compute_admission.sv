// SPDX-License-Identifier: Apache-2.0
module tb_second_compute_admission;
    logic clk, reset, independent_fault, second_lease_live, second_import_published, readback_take;
    logic [31:0] confirmed_epoch, confirmed_prepare_id, readback_epoch, readback_prepare_id;
    logic [7:0] readback_tag, cmd_desc_id;
    logic [1:0] readback_status, readback_stock_paid;
    logic [127:0] retired_read_tag_classes;
    logic cmd_valid, stock_load_route_ready, compute_ready;
    logic [31:0] cmd_epoch;
    wire cmd_ready, compute_valid, readback_qualified, protocol_fault;
    logic cancel_ready, abort_valid;
    logic [31:0] abort_epoch;
    logic [7:0] abort_desc_id;
    wire abort_ready, cancel_pending;
    wire cancel_valid;
    wire [31:0] compute_epoch, cancel_epoch;
    wire [7:0] cancel_desc_id;
    wire [7:0] compute_desc_id;
    int checks=0, takes=0;
    VX_dxa_v2_second_compute_admission dut (.*);

    always @(posedge clk)
        if (reset===1'b1) takes<=0;
        else if (compute_valid===1'b1 && compute_ready===1'b1) takes<=takes+1;

    task automatic ck(input logic ok,input string why);
        checks++;
        if (ok!==1'b1) $fatal(1,"%s",why);
    endtask
    task automatic step;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic fresh;
        clk=0;reset=1;independent_fault=0;second_lease_live=1;second_import_published=1;
        confirmed_epoch=32'h108;confirmed_prepare_id=32'h201;
        readback_take=0;readback_epoch=32'h108;readback_prepare_id=32'h201;
        readback_tag=8'h40;readback_status=0;readback_stock_paid=3;retired_read_tag_classes='0;
        retired_read_tag_classes[7'h72]=1;retired_read_tag_classes[7'h1b]=1;
        cancel_ready=0;abort_valid=0;abort_epoch=32'h108;abort_desc_id=8'h21;cmd_valid=0;stock_load_route_ready=0;compute_ready=0;cmd_epoch=32'h108;cmd_desc_id=8'h21;
        step();
        ck({cmd_ready,compute_valid,readback_qualified,protocol_fault}==='0,"reset isolates compute");
        reset=0;
    endtask
    task automatic book;
        readback_take=1;step();readback_take=0;
        #1;
    endtask
    task automatic bad_command(input int mode);
        fresh();book();
        ck(readback_qualified && !compute_valid,"actual clean receipt qualifies future load route");
        retired_read_tag_classes='0; // live changes cannot erase recorded classes
        cmd_valid=1;stock_load_route_ready=1;compute_ready=1;
        case(mode)
            0: cmd_desc_id=8'hf2;
            1: cmd_desc_id=8'h1b;
            2: cmd_desc_id=8'hc0;
            3: cmd_epoch=32'h107;
            4: cmd_desc_id='x;
            5: confirmed_prepare_id=32'h203;
            default: cmd_valid=1'bx;
        endcase
        #1;
        ck(!cmd_ready && !compute_valid,"wrong identity cannot spend compute readiness");
        step();
        ck(protocol_fault && takes==0 && !readback_qualified,"bad head leaves no authority");
    endtask
    initial begin
        fresh();
        cmd_valid=1;stock_load_route_ready=1;compute_ready=1;step();
        ck(!cmd_ready && !compute_valid && !protocol_fault,
            "lease and import publication cannot replace load readback receipt");
        cmd_valid=0;stock_load_route_ready=0;compute_ready=0;
        book();
        ck(readback_qualified && !compute_valid,"actual typed readback recorded");
        cmd_valid=1;compute_ready=1;#1;
        ck(!compute_valid && !cmd_ready,"old LD route not ready");
        stock_load_route_ready=1;compute_ready=0;reset=1'bx;#1;
        ck(!cmd_ready && !compute_valid,"unknown reset cannot spend");
        reset=0;#1;
        ck(cmd_ready && !compute_valid,"register exact descriptor independent of consumer ready");
        step();
        cmd_desc_id=8'h31;cmd_epoch=32'h120;#1;
        ck(!cmd_ready && !compute_valid && takes==0 && compute_epoch==32'h108 && compute_desc_id==8'h21,
            "queued identity survives live-pin mutation without any unready native offer");
        step(); compute_ready=1; step();
        ck(takes==1 && !cmd_ready && !compute_valid,"held descriptor cannot spend twice");
        cmd_valid=0;step();cmd_valid=1;step();
        ck(takes==1 && !compute_valid,"no reoffer into spent readback");

        fresh();book();stock_load_route_ready=1;cmd_valid=1;step();
        independent_fault=1;#1;
        ck(!compute_valid && !cmd_ready,"fresh OFFER cannot escape a newly lost scope");
        step();
        for (int j=0;j<4;++j) begin
            ck(takes==0 && protocol_fault && !compute_valid && cancel_valid
                && cancel_epoch==32'h108 && cancel_desc_id==8'h21,
                "accepted compute debt cancels locally, exact identity held");
            cancel_ready=1'bx; cmd_desc_id=8'h65; confirmed_epoch=32'h99;step();
        end
        cancel_ready=1;step();
        ck(!cancel_valid && !compute_valid && takes==0,"exact canceled descriptor retires once");

        fresh();book();stock_load_route_ready=1;cmd_valid=1;step();step();
        ck(!compute_valid&&compute_desc_id==8'h21,"delayed native permit creates no lower debt");
        independent_fault=1;compute_ready=1;#1;
        ck(!compute_valid&&!cmd_ready&&cancel_pending,"late permit cannot override a queue fault");
        step();ck(takes==0&&protocol_fault&&cancel_valid,"faulted queued intake yields typed local cancellation");

        fresh();book();stock_load_route_ready=1;cmd_valid=1;
        abort_valid=1; #1; ck(!abort_ready&&!cancel_pending,"early abort cannot forge a debt");step();
        abort_desc_id=8'h22; #1; ck(!abort_ready&&!cancel_pending,"wrong abort does not cancel another owner");
        abort_desc_id=8'h21; compute_ready=1; #1;
        ck(abort_ready&&cancel_pending&&!compute_valid,"matching abort wins over same-cycle native permit");
        step(); ck(cancel_valid&&!protocol_fault&&!compute_valid&&takes==0,"explicit abort is a nonfaulting typed cancel");
        cancel_ready=1;step(); ck(!cancel_valid&&!abort_ready,"abort paid exactly once");

        fresh();readback_status=1;readback_stock_paid=1;book();
        cmd_valid=1;stock_load_route_ready=1;compute_ready=1;step();
        ck(!protocol_fault && !readback_qualified && takes==0,"typed failed readback issues no work");
        fresh();readback_stock_paid=1;book();
        ck(protocol_fault && !readback_qualified,"partial success cannot qualify");
        fresh();readback_prepare_id=0;book();
        ck(protocol_fault && !readback_qualified,"incorrect lease cookie leaves no authority");
        fresh();readback_tag=8'hf2;book();
        ck(protocol_fault && !readback_qualified,"reused readback tag cannot qualify");
        for(int i=0;i<7;++i) bad_command(i);
        $display("P237_SECOND_COMPUTE_ADMISSION_PASS checks=%0d",checks);
        $finish;
    end
endmodule
