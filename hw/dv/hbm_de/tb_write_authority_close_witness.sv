// SPDX-License-Identifier: Apache-2.0
module tb_write_authority_close_witness;
    logic clk=0,reset=1,independent_fault=0;
    logic p161_auth_fire=0,p161_auth_report_fire=0,p161_grant_live=0;
    logic [31:0] p161_auth_epoch=32'h15e09031,p161_auth_report_epoch=32'h15e09031;
    logic [63:0] p161_auth_base=64'h300,p161_auth_end=64'h340;
    logic [7:0] p161_auth_report_tag=8'h9d;
    logic [1:0] p161_auth_report_status=0,p161_auth_report_cfg_status=0;
    logic p161_auth_report_cfg_paid=1;
    wire witnessed_grant_live,protocol_fault,write_close_seen;
    wire [31:0] witnessed_grant_epoch;
    wire [63:0] witnessed_grant_base,witnessed_grant_end;
    logic actual_close_cfg_pay=0;
    logic [31:0] actual_close_epoch=32'h15e09031;
    logic [63:0] actual_close_base=64'h300,actual_close_end=64'h340;

    VX_dxa_v2_p161_write_authority_witness_core #(.ALLOW_VERIFIED_CLOSE(1'b1)) dut (.*);

    int checks=0,cases=0;
    task automatic verify(input bit ok,input string msg);
        checks++;
        if(!ok) $fatal(1,"%s",msg);
    endtask
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic reset_witness;
        cases++;
        reset=1;independent_fault=0;actual_close_cfg_pay=0;actual_close_end=64'h340;
        p161_auth_fire=0;p161_auth_report_fire=0;p161_grant_live=0;
        tick();reset=0;tick();
        verify(!protocol_fault&&!write_close_seen&&!witnessed_grant_live,"witness reset was not quiet");
    endtask
    task automatic earn_writable;
        p161_auth_fire=1;tick();p161_auth_fire=0;
        p161_auth_report_fire=1;tick();p161_auth_report_fire=0;
        p161_grant_live=1;tick();
        verify(witnessed_grant_live&&!protocol_fault&&witnessed_grant_epoch==32'h15e09031&&
               witnessed_grant_base==64'h300&&witnessed_grant_end==64'h340,
               "genuine original live write authority not witnessed");
    endtask
    task automatic close_exact;
        actual_close_cfg_pay=1;tick();
        actual_close_cfg_pay=0;p161_grant_live=0;#1;
    endtask
    initial begin
        reset_witness();earn_writable();close_exact();
        verify(write_close_seen&&!protocol_fault&&!witnessed_grant_live,
               "actual matching paid close falsely classified as dropped authority");
        tick();verify(write_close_seen&&!protocol_fault,"matched close evidence did not persist");
        p161_grant_live=1;tick();
        verify(!witnessed_grant_live&&protocol_fault,"unexpected reopened grant was not quarantined");

        reset_witness();earn_writable();
        p161_grant_live=0;tick();
        verify(!write_close_seen&&protocol_fault,"unexplained old grant drop escaped diagnosis");
        close_exact();
        verify(write_close_seen&&protocol_fault,"later exact paid close must not erase an earlier fault");

        reset_witness();earn_writable();actual_close_end=64'h341;close_exact();
        verify(!write_close_seen&&protocol_fault,"wrong original bound on paid close was accepted");

        reset_witness();close_exact();
        verify(!write_close_seen&&protocol_fault,"close event without any witnessed grant was treated as owned");

        reset_witness();earn_writable();independent_fault=1;p161_grant_live=0;tick();close_exact();
        verify(write_close_seen&&protocol_fault&&!witnessed_grant_live,
               "late honest close did not coexist with the earlier independent fault");
        $display("P212_WRITE_AUTHORITY_WITNESS_PASS checks=%0d cases=%0d",checks,cases);
        $finish;
    end
endmodule
