// SPDX-License-Identifier: Apache-2.0

module tb_second_result_readback_owner;
    import VX_tmem_pkg::*;
    import VX_tcu_v2_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
    bit clk=0;
    always #5 clk=~clk;
    logic reset, upstream_fault, allocation_live, store_paid_take, store_st_paid;
    logic [31:0] live_epoch,live_prepare_id,store_epoch,cmd_epoch,cmd_prepare_id,rsp_epoch,rsp_prepare_id;
    logic [TCU_V2_DESC_ID_W-1:0] store_desc_id,cmd_desc_id,rsp_desc_id;
    logic [1:0] store_status,rsp_status;
    tmem_status_e store_st_status,rsp_ld_status;
    logic [7:0] store_lane_evidence,cmd_read_tag,rsp_read_tag;
    logic [511:0] store_tile_data,rsp_payload;
    logic [127:0] excluded_tag_classes;
    logic cmd_valid,cmd_ready,ld_valid,ld_ready,ld_rsp_valid,ld_rsp_ready;
    tile_load_t ld;
    tile_load_rsp_t ld_rsp;
    logic rsp_valid,rsp_ready,rsp_ld_paid,rsp_ld_ce,rsp_ld_ue,protocol_fault;
    int checks=0;
    localparam logic [511:0] EXPECTED={8{64'hfedcba9801234567}};

    VX_dxa_v2_second_result_readback_owner dut (.*);

    task automatic check(input logic ok,input string label_text);
        if (ok!==1'b1) $fatal(1,"check %0d: %s",checks,label_text);
        checks++;
    endtask

    task automatic tick;
        @(posedge clk); #1;
    endtask

    task automatic setup;
        reset=1; upstream_fault=0; allocation_live=1;
        live_epoch=47; live_prepare_id=17;
        store_paid_take=0;store_epoch=47;store_desc_id='h77;store_status=0;store_st_paid=1;
        store_st_status=TMEM_STATUS_OK;store_lane_evidence='1;store_tile_data=EXPECTED;
        excluded_tag_classes='0;excluded_tag_classes[7'h19]=1;
        cmd_valid=0;cmd_epoch=47;cmd_prepare_id=17;cmd_desc_id='h77;cmd_read_tag='h92;
        ld_ready=0;ld_rsp_valid=0;ld_rsp='0;rsp_ready=0;
        tick(); reset=0; #1;
        check(!ld_valid&&!cmd_ready&&!rsp_valid&&!protocol_fault,"idle blocked and clean");
    endtask

    task automatic pay_store;
        store_paid_take=1;tick();store_paid_take=0;#1;
        check(!ld_valid&&!rsp_valid,"store receipt not load issue or paid report");
    endtask

    task automatic command;
        cmd_valid=1; #1; check(cmd_ready,"exact command accepted");
        tick();cmd_valid=0;#1;
    endtask

    task automatic take_load;
        check(ld_valid && ld.row==7'd4 && ld.col==0 && ld.tag==cmd_read_tag,"only scoped row 4");
        ld_ready=1; tick(); ld_ready=0; #1;
        check(!ld_valid&&!rsp_valid,"load debt not report");
    endtask

    task automatic put_head;
        ld_rsp_valid=1;ld_rsp.tag=cmd_read_tag;ld_rsp.warp_id=5'd2;
        ld_rsp.status=TMEM_STATUS_OK;ld_rsp.lane_mask='1;ld_rsp.last=1;
        ld_rsp.ecc_ce=0;ld_rsp.ecc_ue=0;ld_rsp.data=EXPECTED;
        #1;
    endtask

    task automatic pay_head;
        #1;check(ld_rsp_ready,"known exact debt may drain");
        tick();ld_rsp_valid=0;#1;
        check(rsp_valid&&rsp_ld_paid&&rsp_epoch==47&&rsp_prepare_id==17&&rsp_desc_id=='h77
              &&rsp_read_tag==cmd_read_tag,"retired read has exact owner");
    endtask

    initial begin
        setup(); pay_store(); command(); take_load(); put_head(); pay_head();
        repeat (6) begin
            check(rsp_valid&&rsp_payload===EXPECTED&&rsp_status==0&&rsp_ld_status===TMEM_STATUS_OK
                  &&!rsp_ld_ce&&!rsp_ld_ue&&!ld_valid&&!protocol_fault,"held successful stock bytes");
            tick();
        end
        rsp_ready=1;tick();check(!rsp_valid&&rsp_payload==='0&&!cmd_ready,"paid terminal cannot rearm");
        cmd_valid=1;tick();check(protocol_fault&&!ld_valid,"second command refused");

        setup(); store_st_paid=0; pay_store();
        check(!cmd_ready&&protocol_fault,"forged store success cannot authorize a read");
        setup(); store_status=1;store_lane_evidence=0;store_st_paid=0;pay_store();
        check(!cmd_ready&&!protocol_fault,"typed store failure issues no read");
        setup(); pay_store();cmd_read_tag='h99;cmd_valid=1;#1;
        check(!cmd_ready&&!ld_valid,"retired upper alias refused");
        tick();check(protocol_fault,"alias sticky fault");

        setup(); pay_store();cmd_read_tag='hx2;cmd_valid=1;#1;
        check(!cmd_ready,"unknown tag fails closed");tick();check(protocol_fault,"unknown sticky fault");
        setup(); pay_store();cmd_epoch=48;cmd_valid=1;#1;
        check(!cmd_ready,"wrong epoch refused");tick();check(protocol_fault,"wrong epoch sticky fault");
        setup(); pay_store();cmd_prepare_id=18;cmd_valid=1;#1;
        check(!cmd_ready,"wrong prepare cookie refused");tick();
        setup(); pay_store();cmd_desc_id='h76;cmd_valid=1;#1;
        check(!cmd_ready,"wrong descriptor refused");tick();

        setup(); pay_store(); command(); allocation_live=0; ld_ready=1; #1;
        check(!ld_valid,"unexposed request dies on scope loss");tick();
        check(rsp_valid&&!rsp_ld_paid&&rsp_status==3&&rsp_payload==='0&&protocol_fault,"fresh scope loss retires privately");

        setup(); pay_store(); command(); tick();allocation_live=0;ld_ready=1;#1;
        check(ld_valid&&ld.tag==cmd_read_tag,"exposed held debt survives scope loss");
        tick();ld_ready=0;put_head();pay_head();
        check(rsp_status==3&&rsp_payload==='0&&protocol_fault,"drained scope loss cannot promise data");

        setup(); pay_store(); command(); take_load(); put_head();ld_rsp.tag='h93;#1;
        check(!ld_rsp_ready,"wrong returned tag cannot pay");tick();
        ld_rsp.tag=cmd_read_tag;#1;check(!ld_rsp_ready,"rewritten refused offer cannot pay");
        ld_rsp_valid=0;tick();put_head();pay_head();
        check(rsp_status==3&&rsp_payload==='0&&protocol_fault,"later correct head only drains");

        setup(); pay_store(); command(); take_load(); put_head();ld_rsp.ecc_ce=1;pay_head();
        check(rsp_status==1&&rsp_payload==='0&&rsp_ld_ce&&!rsp_ld_ue&&!protocol_fault,"correction not mistaken for clean data");

        setup(); pay_store(); command(); take_load(); put_head();ld_rsp.status=TMEM_STATUS_ECC_UE;ld_rsp.ecc_ue=1;pay_head();
        check(rsp_status==1&&rsp_payload==='0&&rsp_ld_ue&&!protocol_fault,"UE drains as typed failure");

        setup(); pay_store(); command(); take_load(); put_head();ld_rsp.data^=512'd1;pay_head();
        check(rsp_status==2&&rsp_payload==='0&&!protocol_fault,"known mismatched result withheld");

        setup(); pay_store(); command(); take_load(); put_head();ld_rsp.data={EXPECTED[511:1],1'bx};pay_head();
        check(rsp_status==3&&rsp_payload==='0&&protocol_fault,"unknown result not releasable");
        setup(); pay_store(); command(); take_load(); put_head();
        ld_rsp.status=TMEM_STATUS_NOT_ALLOCED; ld_rsp.lane_mask='0; ld_rsp.data='0;pay_head();
        check(rsp_status==1&&rsp_payload==='0&&!protocol_fault,"authentic zero NOT_ALLOCED is a paid device failure");

        setup(); pay_store(); command(); take_load(); put_head();
        ld_rsp.status=TMEM_STATUS_NOT_ALLOCED; ld_rsp.lane_mask='0; #1;
        check(!ld_rsp_ready,"nonzero NOT_ALLOCED data is malformed");
        tick();check(protocol_fault&&!rsp_valid,"malformed head never retires as device failure");
        ld_rsp_valid=0;tick();put_head();
        ld_rsp.status=TMEM_STATUS_NOT_ALLOCED; ld_rsp.lane_mask='0; ld_rsp.data='0;pay_head();
        check(rsp_status==3&&rsp_payload==='0&&protocol_fault,"later zero terminal only drains faulted debt");

        setup(); pay_store(); command(); take_load(); put_head();
        ld_rsp.status=TMEM_STATUS_NOT_ALLOCED;ld_rsp.lane_mask='0;ld_rsp.data='x; #1;
        check(!ld_rsp_ready,"unknown NOT_ALLOCED data is malformed");tick();
        check(protocol_fault&&!rsp_valid,"X payload cannot retire malformed response");
        $display("P239_SECOND_RESULT_READBACK_BOUNDARY_PASS checks=%0d",checks);
        $finish;
    end
endmodule
