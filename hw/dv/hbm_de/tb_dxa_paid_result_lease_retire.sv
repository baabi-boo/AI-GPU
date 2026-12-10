// SPDX-License-Identifier: Apache-2.0
module tb_dxa_paid_result_lease_retire;
    logic clk=0, reset, independent_fault, backend_quiet, setup_take, import_take, compute_take, result_take;
    logic [31:0] setup_id, import_epoch, compute_epoch, result_epoch, lower_rsp_id;
    logic [1:0] setup_status, setup_stock_seen, lower_rsp_status, lower_rsp_stock_seen;
    logic [7:0] compute_desc, result_desc;
    logic lower_ready, lower_rsp_valid, rsp_ready;
    wire setup_scope_open, lower_valid, lower_drained, lower_rsp_ready, rsp_valid, protocol_fault;
    wire [31:0] lower_id, lower_epoch, rsp_id, rsp_epoch;
    wire [7:0] rsp_desc;
    wire [1:0] rsp_status, rsp_stock_seen;
    localparam logic [31:0] ID=32'hfce7, EPOCH=32'hb19100;
    localparam logic [7:0] DESC=8'h6e;
    VX_dxa_v2_paid_result_lease_retire dut (.*);
    int checks=0;
    task automatic tick;
        #2;clk=1;#2;clk=0;#2;
    endtask
    task automatic check(input logic ok,input string what);
        checks++;
        if(ok!==1'b1) $fatal(1,"%s rv=%b low=%b fault=%b",what,rsp_valid,lower_valid,protocol_fault);
    endtask
    task automatic clear;
        reset=1;
        {independent_fault,backend_quiet,setup_take,import_take,compute_take,result_take,
         lower_ready,lower_rsp_valid,rsp_ready,setup_id,import_epoch,compute_epoch,result_epoch,
         lower_rsp_id,setup_status,setup_stock_seen,lower_rsp_status,lower_rsp_stock_seen,compute_desc,result_desc}='0;
        tick();reset=0;tick();
    endtask
    task automatic qualify;
        setup_take=1;setup_id=ID;setup_status=0;setup_stock_seen=3;tick();setup_take=0;
        import_take=1;import_epoch=EPOCH;tick();import_take=0;
        compute_take=1;compute_epoch=EPOCH;compute_desc=DESC;tick();compute_take=0;#1;
        check(!setup_scope_open && !protocol_fault && !lower_valid && !rsp_valid,"prepare/import/compute minted premature release");
    endtask
    task automatic accept_result(input logic [7:0] desc);
        result_take=1;result_epoch=EPOCH;result_desc=desc;tick();result_take=0;#1;
    endtask
    task automatic actual_close(input logic want_fault);
        lower_ready=1;tick();lower_ready=0;
        check(!lower_valid && !rsp_valid,"lower offer duplicated after a true acceptance");
        lower_rsp_valid=1;lower_rsp_id=ID;lower_rsp_status=0;lower_rsp_stock_seen=3;#1;
        check(lower_rsp_ready,"authentic lower receipt not accepted");
        tick();lower_rsp_valid=0;
        check(rsp_valid && rsp_id==ID && rsp_epoch==EPOCH && rsp_desc==DESC && rsp_stock_seen==3 &&
              rsp_status==(want_fault?3:0),"public completion lost original scope or status");
        repeat(4) begin
            tick();
            check(rsp_valid && rsp_id==ID && rsp_epoch==EPOCH && rsp_desc==DESC && rsp_stock_seen==3 &&
                  rsp_status==(want_fault?3:0),"typed public report not held");
        end
        rsp_ready=1;tick();rsp_ready=0;
        check(!rsp_valid && !lower_valid && !lower_rsp_ready,"second modeled closure opened");
    endtask

    initial begin
        clear();qualify();
        backend_quiet=1;result_epoch=EPOCH;result_desc=DESC;lower_ready=1;
        repeat(4) begin tick();check(!lower_valid && !rsp_valid,"nonpaid result bus opened close"); end
        backend_quiet=0;lower_ready=0;accept_result(DESC);
        repeat(4) begin tick();check(!lower_valid && !rsp_valid,"nonquiet backend opened close"); end
        backend_quiet=1;#1;
        check(lower_valid && lower_drained && lower_id==ID && lower_epoch==EPOCH,"exact paid job failed to expose release");
        actual_close(0);

        clear();qualify();backend_quiet=1;accept_result(DESC^8'h01);
        repeat(4) begin tick();check(protocol_fault && !lower_valid && !rsp_valid,"wrong result descriptor released allocation"); end

        clear();qualify();backend_quiet=1;accept_result(DESC);tick();
        check(lower_valid && lower_id==ID && lower_epoch==EPOCH,"matching result release was not held first");
        independent_fault=1;backend_quiet=0;
        repeat(4) begin tick();check(lower_valid && lower_drained && lower_id==ID && lower_epoch==EPOCH && protocol_fault,
                                     "late diagnostic withdrew old release offer"); end
        independent_fault=0;actual_close(1);
        check(protocol_fault,"accepted older obligation erased a late diagnostic");

        clear();setup_take=1;setup_id=ID;setup_status=2;setup_stock_seen=3;
        tick();setup_take=0;backend_quiet=1;tick();
        check(!protocol_fault && !lower_valid && !rsp_valid,"ordinary setup denial created a lease or a false fault");
        $display("P227_PAID_RESULT_RETIRE_OWNER_PASS checks=%0d cases=4",checks);
        $finish;
    end
endmodule
