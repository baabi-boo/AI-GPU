// SPDX-License-Identifier: Apache-2.0

module tb_second_guarded_result_write_owner;
    logic clk, reset, independent_fault, lease_live, row_take;
    logic [31:0] lease_epoch, lease_prepare_id, row_epoch, row_prepare_id;
    logic [7:0] row_desc,row_tag;
    logic [1:0] row_status;
    logic row_ld_paid,row_ecc_ce,row_ecc_ue;
    logic [2:0] row_ld_status;
    logic [511:0] row_bytes;
    logic grant_take,grant_cfg_paid,grant_live;
    logic [31:0] grant_epoch,grant_prepare_id,live_grant_epoch;
    logic [7:0] grant_desc,grant_tag;
    logic [1:0] grant_status,grant_cfg_status;
    logic [63:0] live_grant_base,live_grant_end;
    logic [127:0] excluded_data_tag_classes;
    logic cmd_valid,cmd_ready;
    logic [31:0] cmd_epoch,cmd_prepare_id;
    logic [7:0] cmd_desc,cmd_tag;
    logic req_valid,req_ready;
    logic [1:0] req_op;
    logic [24:0] req_beat;
    logic [7:0] req_tag;
    logic [511:0] req_data;
    logic [63:0] req_strobe;
    logic wnd_rsp_valid,wnd_rsp_ready;
    logic [1:0] wnd_rsp_op;
    logic [7:0] wnd_rsp_tag;
    logic [511:0] wnd_rsp_data;
    logic [2:0] wnd_rsp_status;
    logic wnd_rsp_error,wnd_rsp_corrected;
    logic rsp_valid,rsp_ready,rsp_write_paid,protocol_fault;
    logic [31:0] rsp_epoch,rsp_prepare_id;
    logic [7:0] rsp_desc,rsp_tag;
    logic [63:0] rsp_destination;
    logic [1:0] rsp_status;
    logic [2:0] rsp_write_status;
    localparam logic [511:0] EXPECTED={8{64'haa63791133df097c}};
    int checks=0;

    logic stock_mode, stock_cfg_valid, stock_guard_ready, stock_reply_valid, stock_reply_error;
    logic [511:0] stock_reply_data;
    logic [7:0] stock_reply_tag;
    wire stock_cfg_ready,stock_cfg_rsp_valid,stock_client_ready,stock_rsp_valid,stock_guard_valid;
    wire stock_corrected,stock_error,stock_port_fault,stock_reply_ready;
    wire [1:0] stock_cfg_status,stock_rsp_op,stock_guard_op;
    wire [2:0] stock_status;
    wire [24:0] stock_guard_beat;
    wire [7:0] stock_cfg_tag,stock_rsp_tag,stock_guard_tag;
    wire [511:0] stock_rsp_data,stock_guard_data;
    wire [63:0] stock_guard_strobe;

    VX_dxa_v2_second_guarded_result_write_owner dut (
        .independent_fault(independent_fault || (stock_mode && stock_port_fault)),
        .req_ready(stock_mode ? stock_client_ready : req_ready),
        .wnd_rsp_valid(stock_mode ? stock_rsp_valid : wnd_rsp_valid),
        .wnd_rsp_op(stock_mode ? stock_rsp_op : wnd_rsp_op),
        .wnd_rsp_tag(stock_mode ? stock_rsp_tag : wnd_rsp_tag),
        .wnd_rsp_data(stock_mode ? stock_rsp_data : wnd_rsp_data),
        .wnd_rsp_status(stock_mode ? stock_status : wnd_rsp_status),
        .wnd_rsp_error(stock_mode ? stock_error : wnd_rsp_error),
        .wnd_rsp_corrected(stock_mode ? stock_corrected : wnd_rsp_corrected), .*);
    VX_hbm3e_guarded_window_port #(.ADDR_BITS(25), .CLIENT_TAG_BITS(8)) stock (
        .clk,.reset,.cfg_valid(stock_cfg_valid),.cfg_ready(stock_cfg_ready),.cfg_enable(1'b1),
        .cfg_allow_read(1'b0),.cfg_allow_write(1'b1),.cfg_window_base(32'h340),.cfg_window_end(32'h380),
        .cfg_tag(8'hb5),.cfg_rsp_valid(stock_cfg_rsp_valid),.cfg_rsp_ready(1'b1),
        .cfg_rsp_tag(stock_cfg_tag),.cfg_rsp_status(stock_cfg_status),
        .client_req_valid(stock_mode && req_valid),.client_req_ready(stock_client_ready),.client_req_op(req_op),
        .client_req_beat(req_beat),.client_req_tag(req_tag),.client_req_data(req_data),.client_req_strobe(req_strobe),
        .client_rsp_valid(stock_rsp_valid),.client_rsp_ready(stock_mode && wnd_rsp_ready),
        .client_rsp_op(stock_rsp_op),.client_rsp_tag(stock_rsp_tag),.client_rsp_data(stock_rsp_data),
        .client_rsp_corrected(stock_corrected),.client_rsp_error(stock_error),.client_rsp_status(stock_status),
        .guard_req_valid(stock_guard_valid),.guard_req_ready(stock_guard_ready),.guard_req_op(stock_guard_op),
        .guard_req_beat(stock_guard_beat),.guard_req_tag(stock_guard_tag),.guard_req_data(stock_guard_data),
        .guard_req_strobe(stock_guard_strobe),.guard_rsp_valid(stock_reply_valid),.guard_rsp_ready(stock_reply_ready),
        .guard_rsp_tag(stock_reply_tag),.guard_rsp_op(2'd1),.guard_rsp_data(stock_reply_data),
        .guard_rsp_corrected(1'b0),.guard_rsp_error(stock_reply_error),.protocol_fault(stock_port_fault));

    task automatic ck(input logic value,input string why);
        if(value!==1'b1) $fatal(1,"%0d: %s",checks,why);
        checks++;
    endtask
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic fresh;
        stock_mode=0;stock_cfg_valid=0;stock_guard_ready=0;stock_reply_valid=0;
        stock_reply_tag=0;stock_reply_data=0;stock_reply_error=0;
        clk=0;reset=1;independent_fault=0;lease_live=1;lease_epoch=91;lease_prepare_id=81;
        row_take=0;row_epoch=91;row_prepare_id=81;row_desc='h36;row_tag='h52;
        row_status=0;row_ld_paid=1;row_ecc_ce=0;row_ecc_ue=0;row_ld_status=0;row_bytes=EXPECTED;
        grant_take=0;grant_epoch=91;grant_prepare_id=81;grant_desc='h36;grant_tag='hb5;
        grant_status=0;grant_cfg_status=0;grant_cfg_paid=1;grant_live=0;live_grant_epoch=91;
        live_grant_base=64'h340;live_grant_end=64'h380;excluded_data_tag_classes='0;
        excluded_data_tag_classes[7'h1b]=1'b1;excluded_data_tag_classes[7'h07]=1'b1;
        cmd_valid=0;cmd_epoch=91;cmd_prepare_id=81;cmd_desc='h36;cmd_tag='h62;
        req_ready=0;wnd_rsp_valid=0;wnd_rsp_op=1;wnd_rsp_tag='h62;wnd_rsp_data='0;
        wnd_rsp_status=0;wnd_rsp_error=0;wnd_rsp_corrected=0;rsp_ready=0;
        tick();reset=0;#1;
        ck(!cmd_ready&&!req_valid&&!rsp_valid&&!protocol_fault,"old visible state cleared");
    endtask
    task automatic pay_row;
        row_take=1;tick();row_take=0;row_bytes=~EXPECTED;#1;
        ck(!cmd_ready&&!req_valid&&!rsp_valid,"paid row insufficient without second grant");
    endtask
    task automatic pay_grant;
        grant_take=1;tick();grant_take=0;#1;
        ck(!req_valid&&!cmd_ready,"paid grant packet still needs effective lower window");
    endtask
    task automatic take_cmd;
        cmd_valid=1;grant_live=1;#1;
        ck(cmd_ready&&!req_valid,"fresh matched command under the true second window");
        tick();cmd_valid=0;#1;
    endtask
    task automatic paid_req;
        ck(req_valid&&req_op==1&&req_beat==25'd13&&req_data===EXPECTED&&req_strobe==='1
           &&req_tag==8'h62,"exact fixed second write, no live input replacement");
        req_ready=1;tick();req_ready=0;#1;
        ck(!req_valid&&!rsp_valid,"accepted write is distinct from a paid window result");
    endtask
    task automatic match_rsp;
        wnd_rsp_valid=1;#1;
        ck(wnd_rsp_ready,"matching typed window response owns the accepted request");
        tick();wnd_rsp_valid=0;#1;
        ck(rsp_valid&&rsp_epoch==91&&rsp_prepare_id==81&&rsp_desc==8'h36&&rsp_tag==8'h62
            &&rsp_destination==64'h340&&rsp_write_paid,"exact result names only the second destination");
    endtask

    // The actual stock port makes status 5 for a matched guard media error
    // and status 6 for a malformed guard terminal; no fixture sets its enum.
    task automatic stock_case(input bit media_error,input bit malformed);
        logic [2:0] want;
        want=malformed ? 3'd6 : media_error ? 3'd5 : 3'd0;
        fresh();stock_mode=1;pay_row();stock_cfg_valid=1;#1;
        ck(stock_cfg_ready,"real config acceptance");tick();stock_cfg_valid=0;#1;
        ck(stock_cfg_rsp_valid&&stock_cfg_tag==8'hb5&&stock_cfg_status==0,"paid W-only stock install");
        tick();pay_grant();take_cmd();
        ck(req_valid&&stock_client_ready,"real window accepts booked write");tick();
        repeat (3) begin
            ck(stock_guard_valid&&stock_guard_op==1&&stock_guard_beat==13&&stock_guard_data===EXPECTED
                &&stock_guard_strobe==='1,"held native full-strobe pins from actual W-only port");tick();
        end
        stock_reply_tag=stock_guard_tag;stock_guard_ready=1;tick();stock_guard_ready=0;
        stock_reply_error=media_error;stock_reply_data=malformed ? 512'd1 : 512'd0;stock_reply_valid=1;#1;
        ck(stock_reply_ready&&!stock_guard_valid&&!stock_rsp_valid,"exact returned native tag, no overlap");tick();
        stock_reply_valid=0;#1;
        ck(stock_rsp_valid&&wnd_rsp_ready&&stock_rsp_op==1&&stock_rsp_tag==8'h62&&stock_status==want
            &&stock_error==(media_error||malformed)&&!stock_corrected&&stock_rsp_data=='0,"stock status and shape");
        tick();#1;
        repeat (3) begin
            ck(rsp_valid&&rsp_write_paid&&rsp_write_status==want&&protocol_fault==malformed
                &&rsp_status==(malformed ? 2 : media_error ? 1 : 0),"held typed stock paid report");tick();
        end
        rsp_ready=1;tick();#1;ck(!rsp_valid&&!req_valid&&!cmd_ready,"release once");
    endtask

    initial begin
        fresh();pay_row();pay_grant();take_cmd();
        repeat (4) begin
            ck(req_valid&&req_beat==13&&req_tag=='h62&&req_data===EXPECTED&&req_strobe==='1,
               "held request and payload immutable");
            tick();
        end
        paid_req();match_rsp();
        repeat (4) begin
            ck(rsp_valid&&rsp_status==0&&rsp_write_status==0&&rsp_write_paid&&!cmd_ready&&!req_valid&&!protocol_fault,
                "public held successful write proof");
            tick();
        end
        rsp_ready=1;tick();ck(!rsp_valid&&!req_valid&&!cmd_ready,"no retry or side effect after payment");

        fresh();pay_grant();ck(protocol_fault,"configuration before readback is not authority");
        fresh();row_ecc_ce=1;pay_row();ck(protocol_fault&&!req_valid,"corrected row cannot authorize clean write");
        fresh();pay_row();grant_epoch=90;pay_grant();ck(protocol_fault,"first-epoch configuration must not qualify");
        fresh();pay_row();pay_grant();cmd_valid=1;grant_live=1;cmd_tag=8'h9b;#1;
        ck(!cmd_ready,"first result data tag and its high-bit alias excluded");tick();ck(protocol_fault,"bad alias is sticky");
        fresh();pay_row();pay_grant();cmd_valid=1;grant_live=1;cmd_tag='hb5;#1;
        ck(!cmd_ready,"configuration tag cannot be reused for data");tick();
        fresh();pay_row();pay_grant();cmd_valid=1;grant_live=1;live_grant_base=64'h300;#1;
        ck(!cmd_ready&&!req_valid,"first destination grants no command readiness");tick();

        fresh();pay_row();pay_grant();take_cmd();grant_live=0;req_ready=1;#1;
        ck(!req_valid,"a fresh native offer cannot escape newly lost scope");
        tick();ck(rsp_valid&&rsp_status==2&&!rsp_write_paid&&protocol_fault,"accepted public command retires without fictitious write");

        fresh();pay_row();pay_grant();take_cmd();tick();
        grant_live=0;#1;
        ck(req_valid&&req_beat==13&&req_data===EXPECTED&&req_tag=='h62,"exposed earlier real transfer cannot retract");
        paid_req();wnd_rsp_error=1;wnd_rsp_status=3'd1;match_rsp();
        ck(rsp_status==2&&rsp_write_status==1&&protocol_fault,"late denial drains without authorizing success");

        fresh();pay_row();pay_grant();take_cmd();paid_req();wnd_rsp_error=1;wnd_rsp_status=3'd5;match_rsp();
        ck(rsp_status==1&&rsp_write_status==5&&!protocol_fault,"genuine media failure is a paid typed device outcome");

        fresh();pay_row();pay_grant();take_cmd();paid_req();wnd_rsp_valid=1;wnd_rsp_tag='h63;#1;
        ck(!wnd_rsp_ready,"foreign tag cannot retire the owed write");
        tick();wnd_rsp_tag='h62;#1;
        ck(!wnd_rsp_ready,"relabeling a refused held head does not acquire ownership");
        wnd_rsp_valid=0;tick();match_rsp();
        ck(rsp_status==2&&protocol_fault,"later clean matching response only drains protocol-failed work");
        fresh();pay_row();pay_grant();take_cmd();paid_req();wnd_rsp_error=1;wnd_rsp_status=3'd6;match_rsp();
        ck(rsp_status==2&&rsp_write_status==6&&protocol_fault,"raw window protocol 6 must not become a device failure");
        stock_case(0,0);stock_case(1,0);stock_case(0,1);
        $display("P241_SECOND_GUARDED_RESULT_WRITE_PASS checks=%0d",checks);
        $finish;
    end
endmodule
