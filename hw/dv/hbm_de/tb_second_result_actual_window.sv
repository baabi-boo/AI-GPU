// SPDX-License-Identifier: Apache-2.0

module tb_second_result_actual_window;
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


    logic local_valid, local_ready, local_rsp_valid, local_rsp_ready;
    logic [1:0] local_op, local_rsp_op;
    logic [24:0] local_beat, lower_beat;
    logic [7:0] local_tag, local_rsp_tag, lower_tag;
    logic [511:0] local_rsp_data, lower_data;
    logic [63:0] lower_strobe;
    logic lower_valid, lower_rsp_ready, lower_fault, local_corrected, local_error;
    logic [1:0] lower_op;
    logic [2:0] local_status;

    VX_dxa_v2_second_result_write_authority dut (.lease_retire_take(1'b0), .*);
    VX_hbm3e_guarded_window_port u_window (
        .clk,.reset,.cfg_valid,.cfg_ready,.cfg_enable,.cfg_allow_read,.cfg_allow_write,
        .cfg_window_base,.cfg_window_end,.cfg_tag,.cfg_rsp_valid,.cfg_rsp_ready,.cfg_rsp_tag,.cfg_rsp_status,
        .client_req_valid(local_valid),.client_req_ready(local_ready),.client_req_op(local_op),
        .client_req_beat(local_beat),.client_req_tag(local_tag),.client_req_data({16{32'h91ae534c}}),
        .client_req_strobe(local_op==2'd0 ? 64'h0 : 64'hffffffffffffffff),.client_rsp_valid(local_rsp_valid),.client_rsp_ready(local_rsp_ready),
        .client_rsp_op(local_rsp_op),.client_rsp_tag(local_rsp_tag),.client_rsp_data(local_rsp_data),
        .client_rsp_corrected(local_corrected),.client_rsp_error(local_error),.client_rsp_status(local_status),
        .guard_req_valid(lower_valid),.guard_req_ready(1'b0),.guard_req_op(lower_op),.guard_req_beat(lower_beat),
        .guard_req_tag(lower_tag),.guard_req_data(lower_data),.guard_req_strobe(lower_strobe),
        .guard_rsp_valid(1'b0),.guard_rsp_ready(lower_rsp_ready),.guard_rsp_op(2'b0),.guard_rsp_tag(8'b0),
        .guard_rsp_data(512'b0),.guard_rsp_corrected(1'b0),.guard_rsp_error(1'b0),.protocol_fault(lower_fault)
    );

    task automatic ck(input logic ok,input string explanation);
        if(ok!==1'b1) $fatal(1,"%0d: %s",checks,explanation);
        checks++;
    endtask

    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask

    task automatic reject_locally(input logic [24:0] beat,input logic [1:0] op,
                                  input logic [2:0] status,input logic [7:0] tag);
        local_beat=beat;local_op=op;local_tag=tag;local_valid=1;#1;
        ck(local_ready&&!lower_valid,"independent actual client offer");
        tick();local_valid=0;#1;
        ck(local_rsp_valid&&local_status===status&&local_rsp_tag===tag&&local_rsp_op===op
           &&local_error&&!local_corrected&&local_rsp_data==='0&&!lower_valid&&lower_rsp_ready,
           "actual stock window denies wrong beat or direction without forwarding");
        local_rsp_ready=1;tick();local_rsp_ready=0;
        ck(!local_rsp_valid&&!lower_valid&&dest_grant_live&&!lower_fault,"denial pays without damaging legitimate grant");
    endtask

    initial begin
        clk=0;reset=1;independent_fault=0;first_close_take=0;first_host_paid=1;
        first_host_epoch=90;first_close_epoch=90;first_closed_base='h300;first_closed_end='h340;
        first_verified_bytes=64;first_install_tag='h9d;first_revoke_tag='ha0;cfg_window_idle=1;
        lease_live=1;lease_epoch=91;lease_prepare_id=54;row_take=0;row_epoch=91;row_prepare_id=54;
        row_desc='h24;row_tag='h52;row_status=0;row_ld_paid=1;row_ecc_ce=0;row_ecc_ue=0;row_ld_status=0;row_bytes='1;
        auth_valid=0;auth_epoch=91;auth_prepare_id=54;auth_desc='h24;auth_tag='hb5;
        cfg_terminal_allow=0;auth_rsp_ready=0;local_valid=0;local_rsp_ready=0;local_op=0;local_beat=0;local_tag=0;
        tick();reset=0;#1;
        ck(!auth_ready&&!lower_valid&&!dest_grant_live,"fresh real stock window is closed");
        begin : reject_locally_before_grant
            local_beat=25'd13;local_op=2'd1;local_tag='he1;local_valid=1;tick();
            local_valid=0;local_rsp_ready=1;
            ck(local_rsp_valid&&local_status==1&&!lower_valid&&lower_rsp_ready,"actual stock reports NO_WINDOW");
            tick();local_rsp_ready=0;
        end
        first_close_take=1;#1;
        ck(first_close_qualified,"actual window handover is backed by exact first typed witness");
        tick();first_close_take=0;
        row_take=1;tick();row_take=0;auth_valid=1;#1;
        ck(!auth_ready&&!cfg_valid,"must wait for proved quiet scope");
        tick();ck(auth_ready,"bound distinct cookie and descriptor");
        tick();auth_valid=0;#1;
        ck(cfg_valid&&cfg_ready&&cfg_window_base=='h340&&cfg_window_end=='h380,
            "actual window receives fixed configuration");
        tick();
        repeat(4) begin
            ck(cfg_rsp_valid&&!cfg_rsp_ready&&cfg_rsp_tag=='hb5&&cfg_rsp_status==0&&!dest_grant_live&&!lower_valid,
                "the real window holds installed ACK without lower write or public grant");
            tick();
        end
        cfg_terminal_allow=1;tick();
        repeat(4) begin
            ck(auth_rsp_valid&&auth_rsp_cfg_paid&&auth_rsp_cfg_status==0&&!lower_valid&&!dest_grant_live,
                "separate durable authorization report still needs public payment");
            tick();
        end
        auth_rsp_ready=1;tick();auth_rsp_ready=0;
        ck(dest_grant_live&&dest_grant_epoch==91&&dest_grant_base=='h340&&dest_grant_end=='h380
            &&!auth_ready&&!protocol_fault&&!lower_fault,"actual stock installation plus exact public payment");
        reject_locally(25'd12,2'd1,3'd2,8'he2); // beat 12 is first result 0x300
        reject_locally(25'd13,2'd0,3'd3,8'he3); // beat 13 cannot be read through a W-only grant
        reject_locally(25'd14,2'd1,3'd2,8'he4); // end is exclusive
        ck(!auth_rsp_valid&&!lower_valid&&lower_rsp_ready&&!protocol_fault&&
           {lower_op,lower_beat,lower_tag,lower_data,lower_strobe}==='0,
           "no actual guarded HBM data operation was launched");
        $display("P240_ACTUAL_SECOND_RESULT_WINDOW_PASS checks=%0d",checks);
        $finish;
    end
endmodule
