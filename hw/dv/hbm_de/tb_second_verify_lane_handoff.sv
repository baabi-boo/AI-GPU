// SPDX-License-Identifier: Apache-2.0

module tb_second_verify_lane_handoff;
    logic clk,reset,independent_fault,first_terminal_closed,cfg_take;
    logic [1:0] cfg_status,old_req_op,old_rsp_op,report_cfg_status;
    logic [7:0] cfg_tag,old_req_tag,old_rsp_tag,report_desc,report_export_tag,report_verify_tag;
    logic [7:0] host_desc,host_export_tag,host_verify_tag,native_xor;
    logic [31:0] cfg_epoch,report_epoch,host_epoch;
    logic [63:0] cfg_base,cfg_end,old_req_strobe,report_dst,host_dst;
    logic old_req_valid,old_req_ready,lane_rsp_valid,old_rsp_ready,old_rsp_error,old_rsp_corrected;
    logic [24:0] old_req_beat;
    logic [511:0] old_req_data,old_rsp_data;
    logic report_valid,report_ready,report_cfg_paid,report_read_paid,report_error,report_corrected,host_valid,host_ready;
    logic [2:0] report_status,report_read_status;
    logic [6:0] report_bytes;
    logic second_selected,protocol_fault;
    logic [127:0] retired_tag_classes;
    int checks=0;
    VX_dxa_v2_second_verify_lane_handoff dut (.*);

    task automatic ck(input logic okay,input string why);
        if (okay!==1'b1) $fatal(1,"handoff %0d: %s",checks,why);
        checks++;
    endtask
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic fresh;
        clk=0;reset=1;independent_fault=0;first_terminal_closed=0;cfg_take=0;
        cfg_status=0;cfg_tag=8'h9e;cfg_epoch=32'h1a;cfg_base=64'h300;cfg_end=64'h340;
        old_req_valid=0;old_req_ready=1;old_req_op=0;old_req_beat=12;old_req_tag=8'h10;old_req_data=0;old_req_strobe=0;
        lane_rsp_valid=0;old_rsp_ready=1;old_rsp_op=0;old_rsp_tag=8'h10;old_rsp_data={16{32'h1234}};
        old_rsp_error=0;old_rsp_corrected=0;report_valid=0;report_ready=1;report_epoch=32'h1a;
        report_desc=8'h22;report_export_tag=8'h6b;report_verify_tag=8'h74;report_dst=64'h300;report_status=0;
        report_read_status=0;report_bytes=64;report_cfg_paid=1;report_read_paid=1;report_error=0;report_corrected=0;
        report_cfg_status=0;host_valid=0;host_ready=1;host_epoch=32'h1a;host_desc=8'h22;
        host_export_tag=8'h6b;host_verify_tag=8'h74;host_dst=64'h300;
        tick();reset=0;#1;ck(!second_selected&&!protocol_fault&&native_xor==0,"cold route never selected");
    endtask
    task automatic install;
        cfg_take=1;tick();cfg_take=0;#1;
        ck(!second_selected&&!protocol_fault,"actual first scoped install is necessary, never sufficient");
    endtask
    task automatic req;
        old_req_valid=1;old_req_ready=0;tick(); ck(!second_selected&&!protocol_fault,"held old request remains owned");
        old_req_ready=1;tick();old_req_valid=0;#1;
        ck(!second_selected&&!protocol_fault,"native request is not a terminal");
    endtask
    task automatic ret;
        lane_rsp_valid=1;tick();lane_rsp_valid=0;#1;
        ck(!second_selected&&!protocol_fault,"matching current native return does not prove revoke");
    endtask
    task automatic close_read;
        cfg_status=1;cfg_tag=8'h9f;cfg_take=1;tick();cfg_take=0;#1;
        ck(!second_selected&&!protocol_fault,"exact retired read CFG is not a host receipt");
    endtask
    task automatic report;
        report_valid=1;report_ready=0;tick();ck(!second_selected&&!protocol_fault,"held first report");
        report_ready=1;tick();report_valid=0;#1;
        ck(!second_selected&&!protocol_fault,"paid first report waits for the original host");
    endtask
    task automatic host;
        host_valid=1;host_ready=0;tick();ck(!second_selected&&!protocol_fault,"held host packet is unsatisfied");
        host_ready=1;tick();host_valid=0;#1;
        ck(!second_selected&&!protocol_fault,"host payment alone cannot select new client");
    endtask
    task automatic through_host;
        fresh();install();req();ret();close_read();report();host();
    endtask
    task automatic quiet2;
        first_terminal_closed=1;tick();ck(!second_selected&&!protocol_fault,"first idle sample");
        tick();ck(second_selected&&!protocol_fault,"two consecutive settled samples transfer ownership");
    endtask
    initial begin
        through_host();repeat (3) begin tick();ck(!second_selected,"terminal still open");end quiet2();
        ck(native_xor==8'h11 && retired_tag_classes[7'h10] && retired_tag_classes[7'h1e]
            && retired_tag_classes[7'h1f] && retired_tag_classes[7'h6b] && retired_tag_classes[7'h74],
            "real first native token, CFG receipts, and public tags retained");
        lane_rsp_valid=1;tick();lane_rsp_valid=0;ck(second_selected&&!protocol_fault,"new physical reply is not old traffic");
        old_req_valid=1;#1;ck(second_selected&&protocol_fault,"same-edge late old request vetoes fresh work without rerouting");
        tick();old_req_valid=0;tick();ck(second_selected&&protocol_fault,"accepted second route never rolls back");

        fresh();cfg_tag=8'hxx;cfg_take=1;tick();cfg_take=0;ck(protocol_fault&&!second_selected,"unknown install tag");
        fresh();install();old_req_beat=13;old_req_valid=1;tick();ck(protocol_fault&&!second_selected,"swapped first/second slot");
        fresh();install();req();old_rsp_tag=8'h90;lane_rsp_valid=1;tick();
        ck(protocol_fault&&!second_selected,"same low7 foreign physical return is not an exact old payment");
        fresh();install();req();ret();cfg_status=1;cfg_tag=8'h1f;cfg_take=1;tick();
        ck(protocol_fault&&!second_selected,"same low7 wrong FULL revoke tag cannot certify the old window");
        fresh();install();req();ret();cfg_status=1;cfg_tag=8'h9f;cfg_epoch=32'h2b;cfg_take=1;tick();
        ck(protocol_fault&&!second_selected,"wrong-epoch CFG revoke cannot certify first ownership");
        fresh();install();req();ret();report_valid=1;tick();ck(protocol_fault&&!second_selected,"no typed substitute for unpaid native revoke");
        fresh();install();req();ret();close_read();report();host_desc^=1;host_valid=1;tick();
        ck(protocol_fault&&!second_selected,"mismatched original host identity");
        through_host();first_terminal_closed=1;tick();old_req_valid=1'bx;tick();old_req_valid=0;tick();
        ck(protocol_fault&&!second_selected,"indeterminate old traffic cannot be forgotten between idle samples");
        through_host();first_terminal_closed=1;tick();independent_fault=1;tick();independent_fault=0;tick();
        ck(protocol_fault&&!second_selected,"same-edge external fault prevents the handoff");
        fresh();install();req();old_rsp_error=1;old_rsp_data=0;lane_rsp_valid=1;tick();lane_rsp_valid=0;first_terminal_closed=1;
        repeat (3) tick();ck(!second_selected&&!protocol_fault,"authentic first media error declines without protocol promotion");
        fresh();install();req();ret();close_read();report_status=1;report_bytes=0;report_valid=1;tick();
        report_valid=0;first_terminal_closed=1;repeat (3) tick();
        ck(!second_selected&&!protocol_fault,"authenticated first mismatch never hands over");
        $display("P242_SECOND_VERIFY_HANDOFF_PASS checks=%0d",checks);$finish;
    end
endmodule
