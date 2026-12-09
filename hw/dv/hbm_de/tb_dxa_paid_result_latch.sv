// SPDX-License-Identifier: Apache-2.0
module tb_dxa_paid_result_latch;
    localparam logic [31:0] EPOCH = 32'ha501201c;
    localparam logic [7:0] DESC_ID = 8'hc1;
    localparam logic [7:0] ETAG = 8'h4c, VTAG = 8'ha7;
    localparam logic [63:0] DST = 64'h300;
    localparam logic [511:0] PAYLOAD = {8{64'h748e4a29e12b7d2a}};
    logic clk=0, reset, independent_fault;
    logic read_pay, read_clean_match, report_pay, report_clean_match, close_pay, close_revoked;
    logic [31:0] read_epoch, report_epoch, close_epoch;
    logic [7:0] read_desc, report_desc, read_export_tag, read_verify_tag;
    logic [7:0] report_export_tag, report_verify_tag;
    logic [63:0] read_dst, report_dst, close_dst;
    logic [511:0] read_payload;
    logic result_ready;
    wire result_valid, protocol_fault;
    wire [31:0] result_epoch;
    wire [7:0] result_desc, result_export_tag, result_verify_tag;
    wire [63:0] result_dst;
    wire [511:0] result_payload;
    integer checks=0;

    VX_dxa_v2_paid_result_latch dut (.*);

    task automatic tick;
        #2; clk=1;
        #2; clk=0;
        #2;
    endtask

    task automatic check(input logic condition, input string message);
        checks++;
        if (condition !== 1'b1)
            $fatal(1,"%s",message);
    endtask

    task automatic no_disclosure;
        check(!result_valid &&
              {result_epoch,result_desc,result_export_tag,result_verify_tag,result_dst,result_payload} == '0,
              "authority exposed before complete payment");
    endtask

    task automatic init;
        reset=1; independent_fault=0; result_ready=0;
        read_pay=0; report_pay=0; close_pay=0;
        read_clean_match=1; report_clean_match=1; close_revoked=1;
        read_epoch=EPOCH; report_epoch=EPOCH; close_epoch=EPOCH;
        read_desc=DESC_ID; report_desc=DESC_ID;
        read_export_tag=ETAG; report_export_tag=ETAG;
        read_verify_tag=VTAG; report_verify_tag=VTAG;
        read_dst=DST; report_dst=DST; close_dst=DST;
        read_payload=PAYLOAD;
        tick();
        reset=0;
        tick();
        no_disclosure();
        check(!protocol_fault,"reset retained fault state");
    endtask

    task automatic read_once;
        read_pay=1;
        tick();
        read_pay=0;
    endtask

    task automatic report_once;
        report_pay=1;
        tick();
        report_pay=0;
    endtask

    task automatic close_once;
        close_pay=1;
        tick();
        close_pay=0;
    endtask

    task automatic exact_output;
        check(result_valid && result_epoch==EPOCH && result_desc==DESC_ID &&
              result_export_tag==ETAG && result_verify_tag==VTAG && result_dst==DST &&
              result_payload==PAYLOAD,"released output not the original captured guard data");
    endtask

    initial begin
        init();
        result_ready=1;
        read_once();
        read_payload=~PAYLOAD;
        no_disclosure();
        report_once();
        no_disclosure();
        result_ready=0;
        close_once();
        exact_output();
        repeat (9) begin
            tick();
            exact_output();
        end
        independent_fault=1;
        tick();
        exact_output();
        check(protocol_fault,"late diagnostic must report separately");
        independent_fault=0;
        result_ready=1;
        tick();
        no_disclosure();
        tick();
        no_disclosure();

        init();
        read_once();
        close_once();
        no_disclosure();
        check(protocol_fault,"close before report must fault");

        init();
        read_once();
        report_verify_tag=VTAG+1;
        report_once();
        no_disclosure();
        check(protocol_fault,"foreign report must fault");

        init();
        read_once();
        report_once();
        close_epoch=EPOCH+1;
        close_once();
        no_disclosure();
        check(protocol_fault,"foreign close must fault");

        init();
        read_clean_match=0;
        read_once();
        report_clean_match=0;
        report_once();
        close_once();
        no_disclosure();
        check(!protocol_fault,"trusted failing verify is not a protocol violation");

        init();
        read_once();
        report_once();
        close_revoked=0;
        close_once();
        no_disclosure();
        check(protocol_fault,"nonrevoked close must not publish");

        init();
        read_once();
        independent_fault=1;
        tick();
        independent_fault=0;
        report_once();
        close_once();
        no_disclosure();
        check(protocol_fault,"preauthorization fault lost");

        init();
        read_once();
        report_once();
        reset=1;
        tick();
        reset=0;
        close_once();
        no_disclosure();
        check(protocol_fault,"reset reused pre-reset authority");

        init();
        report_clean_match=0;
        report_once();
        no_disclosure();
        check(!protocol_fault,"stock config rejection before READ must not invent a data egress fault");

        init();
        report_once();
        no_disclosure();
        check(protocol_fault,"premature clean verifier report accepted without READ");

        $display("P221_RESULT_EGRESS_LATCH_PASS checks=%0d cases=10",checks);
        $finish;
    end
endmodule
