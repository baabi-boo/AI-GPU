// SPDX-License-Identifier: Apache-2.0

module tb_second_result_write_authority;
    logic clk, reset, independent_fault, first_close_take, first_host_paid;
    logic first_close_qualified;
    logic [31:0] first_host_epoch, first_close_epoch;
    logic [63:0] first_closed_base, first_closed_end;
    logic [6:0] first_verified_bytes;
    logic [7:0] first_install_tag, first_revoke_tag;
    logic cfg_window_idle, lease_live, row_take;
    logic [31:0] lease_epoch, lease_prepare_id, row_epoch, row_prepare_id;
    logic [7:0] row_desc,row_tag;
    logic [1:0] row_status;
    logic row_ld_paid,row_ecc_ce,row_ecc_ue;
    logic [2:0] row_ld_status;
    logic [511:0] row_bytes;
    logic auth_valid,auth_ready;
    logic [31:0] auth_epoch,auth_prepare_id;
    logic [7:0] auth_desc,auth_tag;
    logic cfg_terminal_allow,cfg_valid,cfg_ready,cfg_enable,cfg_allow_read,cfg_allow_write;
    logic [31:0] cfg_window_base,cfg_window_end;
    logic [7:0] cfg_tag,cfg_rsp_tag;
    logic cfg_rsp_valid,cfg_rsp_ready;
    logic [1:0] cfg_rsp_status;
    logic auth_rsp_valid,auth_rsp_ready,auth_rsp_cfg_paid,dest_grant_live,protocol_fault;
    logic [31:0] auth_rsp_epoch,auth_rsp_prepare_id,dest_grant_epoch;
    logic [7:0] auth_rsp_desc,auth_rsp_tag;
    logic [1:0] auth_rsp_status,auth_rsp_cfg_status;
    logic [63:0] dest_grant_base,dest_grant_end;
    int checks=0;

    VX_dxa_v2_second_result_write_authority dut (.lease_retire_take(1'b0), .*);

    task automatic ck(input logic ok,input string explanation);
        if(ok!==1'b1) $fatal(1,"%0d: %s",checks,explanation);
        checks++;
    endtask
    task automatic edge_tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic fresh;
        clk=0; reset=1; independent_fault=0;
        first_close_take=0; first_host_paid=1;first_host_epoch=90;first_close_epoch=90;
        first_closed_base='h300;first_closed_end='h340;first_verified_bytes=64;
        first_install_tag='h9d; first_revoke_tag='ha0; cfg_window_idle=0;
        lease_live=1;lease_epoch=91;lease_prepare_id=54;row_take=0;
        row_epoch=91;row_prepare_id=54;row_desc='h24;row_tag='h52;
        row_status=0;row_ld_paid=1;row_ecc_ce=0;row_ecc_ue=0;row_ld_status=0;
        row_bytes={8{64'h88342211aabbddee}};auth_valid=0;auth_epoch=91;auth_prepare_id=54;
        auth_desc='h24;auth_tag='hb5;cfg_terminal_allow=0;cfg_ready=0;
        cfg_rsp_valid=0;cfg_rsp_tag='hb5;cfg_rsp_status=0;auth_rsp_ready=0;
        edge_tick();reset=0;#1;
        ck(!auth_ready&&!cfg_valid&&!auth_rsp_valid&&!dest_grant_live&&!protocol_fault,"reset must never create authority");
    endtask
    task automatic take_first;
        first_close_take=1;edge_tick();first_close_take=0;#1;
        ck(!auth_ready&&!cfg_valid&&!dest_grant_live,"first closure is not row evidence");
    endtask
    task automatic take_row;
        row_take=1;edge_tick();row_take=0;#1;
        ck(!auth_ready&&!cfg_valid&&!dest_grant_live,"row is not an installed guard");
    endtask
    task automatic queue_auth;
        auth_valid=1;cfg_window_idle=1;#1;
        ck(!auth_ready&&!cfg_valid,"one idle sample alone cannot book new guard");
        edge_tick();
        ck(auth_ready&&!cfg_valid,"prior and live idle qualify the exact command");
        edge_tick();auth_valid=0;#1;
        ck(cfg_valid&&cfg_enable&&!cfg_allow_read&&cfg_allow_write&&cfg_window_base==32'h340
            &&cfg_window_end==32'h380&&cfg_tag==8'hb5,"actual bounded second write-only CFG offer");
    endtask
    task automatic take_cfg;
        cfg_ready=1;edge_tick();cfg_ready=0;cfg_window_idle=0;#1;
        ck(!cfg_valid&&!auth_rsp_valid&&!dest_grant_live,"configuration debt not yet paid");
    endtask
    task automatic send_ack;
        cfg_rsp_valid=1;#1;
        ck(!cfg_rsp_ready&&!dest_grant_live,"terminal gate before independent pay");
        edge_tick();
        cfg_terminal_allow=1;#1;
        ck(cfg_rsp_ready&&!dest_grant_live,"slot installed at lower request is not public gain");
        edge_tick();cfg_rsp_valid=0;#1;
        ck(auth_rsp_valid&&auth_rsp_epoch==91&&auth_rsp_prepare_id==54
            &&auth_rsp_desc==8'h24&&auth_rsp_tag==8'hb5&&auth_rsp_cfg_paid,"typed ACK retains every identity");
    endtask

    initial begin
        fresh();first_close_take=1;independent_fault=1;#1;
        ck(!first_close_qualified,"pending first fault vetoes selector witness even with the healthy tuple");
        edge_tick();ck(!first_close_qualified&&protocol_fault&&!cfg_valid,"first scope fault remains isolated");
        fresh();first_close_take=1;#1;
        ck(first_close_qualified,"exact first closure without current faults qualifies only the handover");
        first_close_take=0;take_first();take_row();queue_auth();take_cfg();send_ack();
        repeat (4) begin
            ck(!dest_grant_live&&auth_rsp_valid&&auth_rsp_status==0&&auth_rsp_cfg_status==0,
                "public backpressure holds receipt without granting a write");
            edge_tick();
        end
        auth_rsp_ready=1;edge_tick();
        ck(dest_grant_live&&dest_grant_epoch==91&&dest_grant_base==64'h340&&dest_grant_end==64'h380,
            "only second fixed window opens");
        ck(!auth_rsp_valid&&!auth_ready&&!cfg_valid,"single-use enable");
        lease_live=0;#1;ck(!dest_grant_live,"lost scope masks installed logical grant");

        fresh();first_closed_base='h340;take_first();ck(protocol_fault,"old grant must be original primary");
        fresh();take_row();ck(protocol_fault,"unqualified out-of-order row faults closed");
        fresh();take_first();row_ld_paid=0;take_row();ck(protocol_fault,"row result cannot replace a paid actual LD");
        fresh();take_first();row_bytes[91]=1'bx;take_row();ck(protocol_fault,"unknown result data cannot authorize CFG");
        fresh();take_first();row_status=1;row_bytes='0;take_row();ck(!protocol_fault&&!cfg_valid,"typed read failure is not protocol corruption");

        fresh();take_first();take_row();auth_tag='h1d;auth_valid=1;cfg_window_idle=1;edge_tick();
        ck(protocol_fault&&!auth_ready&&!cfg_valid,"older install high-bit alias cannot offer");
        fresh();take_first();take_row();auth_tag='h20;auth_valid=1;cfg_window_idle=1;edge_tick();
        ck(protocol_fault&&!auth_ready&&!cfg_valid,"older revoke high-bit alias cannot offer");
        fresh();take_first();take_row();auth_tag='hd2;auth_valid=1;cfg_window_idle=1;edge_tick();
        ck(protocol_fault&&!auth_ready&&!cfg_valid,"new result LD tag cannot alias CFG class");
        fresh();take_first();take_row();auth_prepare_id=55;auth_valid=1;cfg_window_idle=1;edge_tick();
        ck(protocol_fault&&!auth_ready&&!cfg_valid,"wrong second prepare cookie cannot offer");

        fresh();take_first();take_row();queue_auth();take_cfg();
        cfg_terminal_allow=1;cfg_rsp_tag='ha0;cfg_rsp_valid=1;#1;
        ck(!cfg_rsp_ready&&!auth_rsp_valid&&!dest_grant_live,"old ACK cannot pay exact new debt");
        edge_tick();ck(protocol_fault&&!dest_grant_live,"foreign ACK taints authorization");

        fresh();take_first();take_row();queue_auth();
        edge_tick(); independent_fault=1;#1;
        ck(cfg_valid&&cfg_tag==8'hb5&&cfg_window_base==32'h340,"already exposed valid stable after fault");
        take_cfg();send_ack();
        ck(auth_rsp_valid&&auth_rsp_status==3&&!dest_grant_live,"owned ACK drains but cannot grant");
        auth_rsp_ready=1;edge_tick();ck(!dest_grant_live&&!auth_rsp_valid,"fault terminal exact once");
        $display("P240_SECOND_RESULT_WRITE_AUTHORITY_PASS checks=%0d",checks);
        $finish;
    end
endmodule
