// SPDX-License-Identifier: Apache-2.0
module tb_p162_write_authority_witness;
    logic clk=0, reset=1, independent_fault=0;
    logic p161_auth_fire, p161_auth_report_fire, p161_grant_live;
    logic [31:0] p161_auth_epoch, p161_auth_report_epoch;
    logic [63:0] p161_auth_base, p161_auth_end;
    logic [7:0] p161_auth_report_tag;
    logic [1:0] p161_auth_report_status, p161_auth_report_cfg_status;
    logic p161_auth_report_cfg_paid;
    wire witnessed_grant_live, protocol_fault;
    wire [31:0] witnessed_grant_epoch;
    wire [63:0] witnessed_grant_base, witnessed_grant_end;
    int unsigned checks=0;

    VX_dxa_v2_p161_write_authority_witness dut (.*);

    task automatic tick();
        #2; clk=1; #2; clk=0; #1;
    endtask
    task automatic ck(input logic good,input string details);
        checks++;
        if (good !== 1'b1) $fatal(1, "%s", details);
    endtask
    task automatic zero_scope();
        ck(!witnessed_grant_live && (witnessed_grant_epoch === '0) && (witnessed_grant_base === '0)
            && (witnessed_grant_end === '0),"absent witness leaked identity");
    endtask
    task automatic reset_trial();
        reset=1;
        independent_fault=0;
        p161_auth_fire=0; p161_auth_report_fire=0; p161_grant_live=0;
        p161_auth_epoch=32'h6c93a413; p161_auth_report_epoch=p161_auth_epoch;
        p161_auth_base=64'h300; p161_auth_end=64'h340;
        p161_auth_report_tag=8'h9d;
        p161_auth_report_status=0; p161_auth_report_cfg_paid=1; p161_auth_report_cfg_status=0;
        tick(); tick(); reset=0; #1;
        zero_scope(); ck(!protocol_fault,"fresh sticky fault");
    endtask
    task automatic launch(input logic [63:0] base,input logic [63:0] ending);
        p161_auth_base=base; p161_auth_end=ending; p161_auth_fire=1;
        tick(); p161_auth_fire=0; #1;
    endtask
    task automatic report();
        p161_auth_report_fire=1;
        tick(); p161_auth_report_fire=0; #1;
    endtask
    task automatic confirm_live(input logic [63:0] first,input logic [63:0] ending);
        p161_grant_live=1; #1;
        ck(witnessed_grant_live && !protocol_fault && witnessed_grant_epoch==32'h6c93a413
           && witnessed_grant_base==first && witnessed_grant_end==ending,
           "paid and live witness did not keep original exact aperture");
        tick();
    endtask

    initial begin
        reset_trial();
        launch(64'h300,64'h340);
        p161_auth_base='1; p161_auth_end='0;
        repeat (3) begin zero_scope(); ck(!protocol_fault,"held response is not a fire"); tick(); end
        report();
        zero_scope(); ck(!protocol_fault,"accepted auth before real live not a fault");
        confirm_live(64'h300,64'h340);
        p161_grant_live=0; #1;
        zero_scope(); ck(protocol_fault,"live grant loss not diagnosed");
        tick(); p161_grant_live=1; #1; zero_scope(); ck(protocol_fault,"lost scope cannot be replayed");

        reset_trial(); launch(64'h7fffffc0,64'h80000000); report();
        confirm_live(64'h7fffffc0,64'h80000000);
        independent_fault=1; #1; zero_scope(); ck(protocol_fault,"new external fault still exposed grant");
        tick(); independent_fault=0; #1; zero_scope(); ck(protocol_fault,"fault loss not sticky");

        reset_trial(); launch(64'h130000300,64'h130000340); report();
        zero_scope(); ck(protocol_fault,"equal low address over aperture approved");

        reset_trial(); launch(64'hffffffffffffffc0,64'h0); report();
        zero_scope(); ck(protocol_fault,"full-width carry wrapped");

        reset_trial(); launch(64'h301,64'h341);
        p161_auth_report_status=1; p161_auth_report_cfg_paid=0; report();
        zero_scope(); ck(!protocol_fault,"typed local denial was incorrectly counted as protocol");
        p161_grant_live=1; #1; zero_scope(); ck(protocol_fault,"denial followed by premature raw live");

        reset_trial(); launch(64'h300,64'h340);
        p161_auth_report_tag=8'h9e; report();
        zero_scope(); ck(protocol_fault,"foreign report tag qualified");
        p161_auth_report_tag=8'h9d; report(); zero_scope(); ck(protocol_fault,"wrong head was not sticky");

        reset_trial(); launch(64'h300,64'h340);
        p161_auth_report_cfg_paid=0; report();
        zero_scope(); ck(protocol_fault,"unpaid claimed OK configured report qualified");

        reset_trial(); p161_grant_live=1; #1;
        zero_scope(); ck(protocol_fault,"raw live before any booked report qualified");
        tick();
        $display("PASS p162_write_authority_witness checks=%0d scenarios=8",checks);
        $finish;
    end
endmodule
