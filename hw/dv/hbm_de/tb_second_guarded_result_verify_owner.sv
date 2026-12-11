// SPDX-License-Identifier: Apache-2.0

module tb_second_guarded_result_verify_owner;
    logic clk,reset,independent_fault,lease_live,row_take,write_take,cmd_valid,cmd_ready;
    logic [31:0] lease_epoch,lease_prepare_id,row_epoch,row_prepare_id,write_epoch,write_prepare_id;
    logic [31:0] cmd_epoch,cmd_prepare_id,rsp_epoch,rsp_prepare_id;
    logic [7:0] row_desc,row_tag,write_desc,write_tag,cmd_desc,cmd_write_tag,cmd_read_tag;
    logic [7:0] cfg_tag,cfg_rsp_tag,read_tag,read_rsp_tag,rsp_desc,rsp_write_tag,rsp_read_tag;
    logic [1:0] row_status,write_status,cfg_rsp_status,read_op,read_rsp_op,rsp_status;
    logic row_ld_paid,write_paid,cfg_valid,cfg_ready,cfg_enable,cfg_allow_read,cfg_allow_write;
    logic cfg_rsp_valid,cfg_rsp_ready,read_valid,read_ready,read_rsp_valid,read_rsp_ready;
    logic [31:0] cfg_base,cfg_end;
    logic [24:0] read_beat;
    logic [63:0] write_destination,rsp_destination;
    logic [127:0] retired_tag_classes;
    logic [511:0] row_payload,read_rsp_payload,rsp_verified_payload;
    logic [2:0] write_window_status,read_rsp_status,rsp_read_status;
    logic read_rsp_error,read_rsp_corrected,rsp_valid,rsp_ready,rsp_install_paid,rsp_read_paid,rsp_revoke_paid;
    logic rsp_read_corrected,protocol_fault;
    logic [6:0] rsp_verified_bytes;
    localparam logic [511:0] DATA={8{64'haeb311d5cc098712}};
    int checks=0;
    VX_dxa_v2_second_guarded_result_verify_owner dut (.*);

    task automatic ck(input logic condition,input string reason);
        if(condition!==1'b1) $fatal(1,"%0d: %s",checks,reason);
        checks++;
    endtask
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic fresh;
        clk=0;reset=1;independent_fault=0;lease_live=1;lease_epoch=91;lease_prepare_id=81;
        row_take=0;row_epoch=91;row_prepare_id=81;row_desc='h24;row_tag='h52;row_status=0;row_ld_paid=1;row_payload=DATA;
        write_take=0;write_epoch=91;write_prepare_id=81;write_desc='h24;write_tag='h62;write_destination='h340;
        write_status=0;write_paid=1;write_window_status=0;retired_tag_classes='0;retired_tag_classes[7'h1b]=1;
        cmd_valid=0;cmd_epoch=91;cmd_prepare_id=81;cmd_desc='h24;cmd_write_tag='h62;cmd_read_tag='h55;
        cfg_ready=0;cfg_rsp_valid=0;cfg_rsp_tag='h15;cfg_rsp_status=0;
        read_ready=0;read_rsp_valid=0;read_rsp_op=0;read_rsp_tag='h55;read_rsp_payload=DATA;
        read_rsp_status=0;read_rsp_error=0;read_rsp_corrected=0;rsp_ready=0;
        tick();reset=0;#1;
        ck(!cmd_ready&&!cfg_valid&&!read_valid&&!rsp_valid&&!protocol_fault,"cold reset cannot authorize readback");
    endtask
    task automatic book;
        row_take=1;tick();row_take=0;row_payload=~DATA;#1;
        ck(!cmd_ready&&!cfg_valid,"an actual second row alone is not a paid HBM write");
        write_take=1;tick();write_take=0;#1;
    endtask
    task automatic install;
        cmd_valid=1;#1;ck(cmd_ready&&!cfg_valid,"qualified distinct second verify command");
        tick();cmd_valid=0;#1;
        ck(cfg_valid&&cfg_enable&&cfg_allow_read&&!cfg_allow_write&&cfg_base==32'h340
            &&cfg_end==32'h380&&cfg_tag==8'h15,"fixed read-only second window");
        cfg_ready=1;tick();cfg_ready=0;
        cfg_rsp_valid=1;#1;ck(cfg_rsp_ready&&!read_valid,"accepted install needs actual matching ACK");
        tick();cfg_rsp_valid=0;#1;
    endtask
    task automatic take_read;
        ck(read_valid&&read_op==0&&read_beat==13&&read_tag=='h55&&!rsp_valid,
            "one actual second-address READ");
        read_ready=1;tick();read_ready=0;#1;
        ck(!read_valid&&!rsp_valid,"accepted read is not a paid result");
    endtask
    task automatic pay_read;
        read_rsp_valid=1;#1;ck(read_rsp_ready&&!rsp_valid,"matching typed HBM response accepted");
        tick();read_rsp_valid=0;#1;
    endtask
    task automatic revoke;
        ck(cfg_valid&&!cfg_enable&&!cfg_allow_read&&!cfg_allow_write&&cfg_base===0&&cfg_end===0
            &&cfg_tag=='h75&&!rsp_valid,"exact revoke needed before publishing any readback");
        cfg_ready=1;tick();cfg_ready=0;cfg_rsp_tag='h75;cfg_rsp_status=1;cfg_rsp_valid=1;#1;
        ck(cfg_rsp_ready&&!rsp_valid,"native revoke paid on isolated identity");
        tick();cfg_rsp_valid=0;#1;
        ck(rsp_valid&&rsp_install_paid&&rsp_revoke_paid&&rsp_epoch==91&&rsp_prepare_id==81
            &&rsp_desc=='h24&&rsp_write_tag=='h62&&rsp_read_tag=='h55&&rsp_destination=='h340,
            "revoke plus exact public receipt identity");
    endtask
    initial begin
        fresh();book();install();take_read();pay_read();revoke();
        repeat (4) begin
            ck(rsp_read_paid&&rsp_status==0&&rsp_verified_payload===DATA&&rsp_verified_bytes==64
                &&!rsp_read_corrected&&!protocol_fault,"actual bytes held after independent scope revoked");
            tick();
        end
        rsp_ready=1;tick();ck(!rsp_valid&&!cmd_ready&&!read_valid,"one verification lifetime");

        fresh();book();install();take_read();read_rsp_payload^=512'd1;pay_read();revoke();
        ck(rsp_read_paid&&rsp_status==2&&rsp_verified_payload==='0&&rsp_verified_bytes==0&&!protocol_fault,
            "mismatch pays lower close without certifying returned bytes");

        fresh();book();install();take_read();read_rsp_status=5;read_rsp_error=1;read_rsp_payload='0;pay_read();revoke();
        ck(rsp_read_paid&&rsp_status==1&&rsp_read_status==5&&rsp_verified_bytes==0&&!protocol_fault,
            "typed media error is an owned read and mandatory revoke");

        fresh();book();install();take_read();read_rsp_status=6;read_rsp_error=1;read_rsp_payload='0;pay_read();revoke();
        ck(rsp_read_paid&&rsp_status==3&&rsp_read_status==6&&rsp_verified_bytes==0&&protocol_fault,
            "stock status 6 is a protocol terminal, not media; the read grant still pays its revoke");

        fresh();row_take=1;tick();row_take=0;write_status=1;write_window_status=5;write_take=1;tick();write_take=0;
        cmd_valid=1;tick();ck(!cmd_ready&&!cfg_valid&&!read_valid&&!rsp_valid&&!protocol_fault,
            "a genuine paid upstream media error parks quietly and cannot acquire a read grant");

        fresh();row_take=1;tick();row_take=0;write_status=1;write_window_status=6;write_take=1;tick();write_take=0;
        cmd_valid=1;tick();ck(!cmd_ready&&!cfg_valid&&!read_valid&&!rsp_valid&&protocol_fault,
            "a claimed upstream media result with native status 6 is inconsistent");

        fresh();book();install();take_read();lease_live=0;pay_read();revoke();
        ck(rsp_read_paid&&rsp_status==3&&rsp_verified_bytes==0&&protocol_fault,
            "scope loss must drain actual read and installed grant without certification");

        fresh();book();install();lease_live=0;#1;
        ck(!read_valid,"fresh READ suppressed under loss after actual install");
        tick();revoke();ck(!rsp_read_paid&&rsp_status==3,"already installed permission still revoked");

        fresh();book();cmd_read_tag='h9b;cmd_valid=1;#1;
        ck(!cmd_ready&&!cfg_valid,"old read tag class cannot reach even CFG");tick();ck(protocol_fault,"bad alias recorded");

        fresh();book();install();take_read();read_rsp_tag='h56;read_rsp_valid=1;#1;
        ck(!read_rsp_ready&&!rsp_valid,"foreign response never pays");
        tick();read_rsp_tag='h55;#1;ck(!read_rsp_ready,"retagged held head still foreign");
        read_rsp_valid=0;tick();pay_read();revoke();
        ck(rsp_status==3&&rsp_verified_bytes==0&&protocol_fault,"real later reply drains failed verification");

        fresh();row_take=1;tick();row_take=0;write_take=1;write_paid=0;tick();write_take=0;
        ck(!cmd_ready&&!cfg_valid&&protocol_fault,"unpaid HBM write cannot establish verify authority");
        $display("P242_SECOND_GUARDED_RESULT_VERIFY_PASS checks=%0d",checks);
        $finish;
    end
endmodule
