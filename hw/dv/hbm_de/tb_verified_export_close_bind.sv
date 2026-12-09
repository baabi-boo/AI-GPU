// SPDX-License-Identifier: Apache-2.0
module tb_verified_export_close_bind;
    logic clk=0, reset=1, independent_fault=0, write_grant_live=1, source_booked=1;
    logic [31:0] write_grant_epoch=32'h15e09031, source_epoch=32'h15e09031;
    logic [63:0] write_grant_base=64'h300, write_grant_end=64'h340;
    logic [63:0] source_base=64'h240, source_end=64'h300;
    logic export_valid=0, export_ready=0;
    logic [31:0] export_epoch=32'h15e09031;
    logic [7:0] export_desc=8'h72, export_tag=8'h9b;
    logic [63:0] export_dst=64'h300;
    logic export_rsp_valid=0, export_rsp_ready=0;
    logic [31:0] export_rsp_epoch=32'h15e09031;
    logic [7:0] export_rsp_desc=8'h72, export_rsp_tag=8'h9b;
    logic [63:0] export_rsp_dst=64'h300;
    logic [2:0] export_rsp_status=0, export_rsp_write_status=0;
    logic [6:0] export_rsp_verified_bytes=64;
    logic export_rsp_write_paid=1, export_rsp_write_error=0, export_rsp_write_corrected=0;
    logic verify_valid=0, verify_ready=0;
    logic [31:0] verify_epoch=32'h15e09031;
    logic [7:0] verify_desc=8'h72, verify_export_tag=8'h9b, verify_tag=8'h52;
    logic [63:0] verify_dst=64'h300;
    logic verify_rsp_valid=0, verify_rsp_ready=0;
    logic [31:0] verify_rsp_epoch=32'h15e09031;
    logic [7:0] verify_rsp_desc=8'h72, verify_rsp_export_tag=8'h9b, verify_rsp_tag=8'h52;
    logic [63:0] verify_rsp_dst=64'h300;
    logic [2:0] verify_rsp_status=0, verify_rsp_read_status=0;
    logic [6:0] verify_rsp_verified_bytes=64;
    logic verify_rsp_cfg_paid=1, verify_rsp_read_paid=1;
    logic [1:0] verify_rsp_cfg_status=0;
    logic verify_rsp_read_error=0, verify_rsp_read_corrected=0, verify_protocol_fault=0;
    wire close_valid, identity_fault;
    logic close_ready=0;
    wire [31:0] close_epoch;
    wire [63:0] close_source_base, close_source_end, close_dest_base, close_dest_end;
    VX_dxa_v2_verified_export_close_bind dut (.*);

    int checks=0, cases=0;
    task automatic check(input bit ok,input string msg);
        checks++;
        if(!ok) $fatal(1,"%s",msg);
    endtask
    task automatic tick;
        #1; clk=1; #1; clk=0; #1;
    endtask
    task automatic clean;
        cases++;
        reset=1; independent_fault=0; verify_protocol_fault=0; close_ready=0; write_grant_live=1;
        source_end=64'h300; verify_rsp_tag=8'h52; verify_rsp_status=0; verify_rsp_verified_bytes=64;
        verify_rsp_read_status=0; verify_rsp_read_error=0;
        {export_valid,export_ready,export_rsp_valid,export_rsp_ready,
         verify_valid,verify_ready,verify_rsp_valid,verify_rsp_ready}='0;
        tick();reset=0;tick();
        check(!close_valid&&!identity_fault,"reset did not clear the binding");
    endtask
    task automatic earned_verify;
        export_valid=1;export_ready=1;tick();export_valid=0;export_ready=0;
        export_rsp_valid=1;export_rsp_ready=1;tick();export_rsp_valid=0;export_rsp_ready=0;
        verify_valid=1;verify_ready=1;tick();verify_valid=0;verify_ready=0;
        check(!close_valid&&!identity_fault,"scope before verification is not a write-close authority");
    endtask
    task automatic expose;
        verify_rsp_valid=1;
        repeat(4) begin
            tick();
            check(!close_valid&&!identity_fault,"held reviewed report cannot authorize before original payment");
        end
    endtask
    task automatic pay;
        verify_rsp_ready=1;tick();verify_rsp_valid=0;verify_rsp_ready=0;
    endtask
    task automatic close_tuple;
        check(close_valid && close_epoch==32'h15e09031 && close_source_base==64'h240 &&
              close_source_end==64'h300 && close_dest_base==64'h300 && close_dest_end==64'h340,
              "9-block original identity changed on the typed close");
    endtask
    initial begin
        clean();earned_verify();expose();pay();
        repeat(4) begin close_tuple();tick();end
        check(!identity_fault,"sound close incorrectly faulted");
        close_ready=1;tick();check(!close_valid&&!identity_fault,"close acceptance duplicated");
        write_grant_live=0;tick();check(!identity_fault,"post-hand-off old grant retired with false fault");

        clean();earned_verify();expose();pay();close_tuple();
        independent_fault=1;tick();
        check(identity_fault,"a late independent fault was not recorded");
        repeat(3) begin close_tuple();tick();end

        clean();earned_verify();verify_rsp_tag=8'h53;pay();
        // With VALID explicitly supplied below, a different tag cannot bind.
        verify_rsp_valid=1;pay();
        check(identity_fault&&!close_valid,"wrong echoed verify tag authorized close");

        clean();earned_verify();
        verify_rsp_valid=1;verify_rsp_status=2;verify_rsp_verified_bytes=0;
        verify_rsp_read_status=5;verify_rsp_read_error=1;pay();
        check(!close_valid&&!identity_fault,"legitimate paid read-media report granted or became identity fault");

        clean();earned_verify();expose();verify_protocol_fault=1;pay();
        check(!close_valid&&identity_fault,"held historical MATCH ignored current verify protocol fault");

        clean();source_end=64'h301;export_valid=1;export_ready=1;tick();
        check(!close_valid&&identity_fault,"overlapping original source and write lease escaped");

        $display("P212_VERIFIED_EXPORT_CLOSE_BIND_PASS checks=%0d cases=%0d",checks,cases);
        $finish;
    end
endmodule
