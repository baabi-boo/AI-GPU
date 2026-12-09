// SPDX-License-Identifier: Apache-2.0
// Standalone adversarial LSU wire fixture; this is not a stock LMEM mount.
module tb_p185_cta_lmem64_snapshot_owner;
    logic clk = 1'b0;
    logic reset;
    logic start_valid;
    wire start_ready;
    logic [63:0] start_ticket;
    logic [31:0] start_epoch;
    logic [7:0] start_tag;
    wire lsu_req_valid;
    logic lsu_req_ready;
    wire [6:0] lsu_req_row;
    wire [7:0] lsu_req_tag;
    logic lsu_rsp_valid;
    wire lsu_rsp_ready;
    logic [7:0] lsu_rsp_tag;
    logic [3:0] lsu_rsp_mask;
    logic [255:0] lsu_rsp_data;
    wire result_valid;
    logic result_ready;
    wire result_success;
    wire [63:0] result_ticket;
    wire [31:0] result_epoch;
    wire [7:0] result_tag;
    wire [511:0] result_data;
    wire protocol_fault;

    VX_dxa_v2_cta_lmem64_snapshot_owner dut (
        .clk, .reset, .start_valid, .start_ready, .start_ticket, .start_epoch, .start_tag,
        .lsu_req_valid, .lsu_req_ready, .lsu_req_row, .lsu_req_tag,
        .lsu_rsp_valid, .lsu_rsp_ready, .lsu_rsp_tag, .lsu_rsp_mask, .lsu_rsp_data,
        .result_valid, .result_ready, .result_success, .result_ticket, .result_epoch,
        .result_tag, .result_data, .protocol_fault
    );

    localparam logic [63:0] TICKET = 64'h8912_3456_0000_0040;
    localparam logic [31:0] EPOCH = 32'hc705_64f2;
    localparam logic [7:0] TAG = 8'ha7;
    int unsigned cases = 0, checks = 0;
    int unsigned starts, requests, replies, results;
    int unsigned rows_total = 0, replies_total = 0, paid_total = 0;
    string case_name;

    task automatic check(input bit ok, input string description);
        checks++;
        if (!ok)
            $fatal(1, "P185 case %0d %s: %s", cases, case_name, description);
    endtask

    task automatic cycle();
        #1;
        if (!reset) begin
            if (start_valid && start_ready)
                starts++;
            if (lsu_req_valid && lsu_req_ready) begin
                requests++;
                rows_total++;
            end
            if (lsu_rsp_valid && lsu_rsp_ready) begin
                replies++;
                replies_total++;
            end
            if (result_valid && result_ready) begin
                results++;
                paid_total++;
            end
        end
        clk = 1'b1;
        #1;
        clk = 1'b0;
        #1;
    endtask

    function automatic logic [7:0] memory_byte(input int unsigned byte_address);
        return 8'((byte_address * 61) ^ (byte_address >> 1) ^ 32'hac);
    endfunction

    function automatic logic [255:0] bank_row(input int unsigned row);
        for (int unsigned j=0; j<32; ++j)
            bank_row[j*8+:8] = memory_byte(row*32+j);
    endfunction

    function automatic logic [511:0] expected_record();
        for (int unsigned j=0; j<64; ++j)
            expected_record[j*8+:8] = memory_byte(32'h03c+j);
    endfunction

    task automatic history(input int unsigned s, req, rsp, out_count);
        check(starts==s && requests==req && replies==rsp && results==out_count,
              $sformatf("actual fire counts %0d/%0d/%0d/%0d expected %0d/%0d/%0d/%0d",
                        starts,requests,replies,results,s,req,rsp,out_count));
    endtask

    task automatic begin_case(input string name);
        cases++;
        case_name = name;
        {starts,requests,replies,results} = '0;
        reset = 1;
        start_valid = 0;
        {start_ticket,start_epoch,start_tag} = {TICKET,EPOCH,TAG};
        lsu_req_ready = 0;
        lsu_rsp_valid = 0;
        {lsu_rsp_tag,lsu_rsp_mask,lsu_rsp_data} = '0;
        result_ready = 0;
        cycle();
        check(!start_ready && !lsu_req_valid && !lsu_rsp_ready && !result_valid && !protocol_fault,
              "coordinated reset closes all handshakes");
        reset = 0;
        #1;
        check(start_ready && !lsu_req_valid && !lsu_rsp_ready && !result_valid && !protocol_fault,
              "clean idle after reset");
    endtask

    task automatic start_job();
        start_valid = 1;
        cycle();
        history(1,0,0,0);
        start_valid = 0;
        // Only the genuinely accepted identity survives.
        {start_ticket,start_epoch,start_tag} = {64'hffff_ffff_ffff_ff80,32'h4321_8765,8'h71};
        #1;
        check(!start_ready && !lsu_rsp_ready && !result_valid && !protocol_fault,
              "booked job has offered row but no read debt yet");
    endtask

    task automatic row_offer(input logic [6:0] row, input logic [7:0] tag);
        check(lsu_req_valid && lsu_req_row==row && lsu_req_tag==tag && !result_valid,
              "retained exact row and independent sequence tag");
    endtask

    task automatic take_row(input logic [6:0] row, input logic [7:0] tag);
        row_offer(row,tag);
        check(!lsu_rsp_ready,"a row offer alone cannot pay response");
        lsu_req_ready = 1;
        cycle();
        lsu_req_ready = 0;
        #1;
        check(!lsu_req_valid && !result_valid,"offer became owned without producing data");
    endtask

    task automatic show_return(input logic [7:0] tag, input logic [3:0] mask,
                               input logic [255:0] data);
        lsu_rsp_tag = tag;
        lsu_rsp_mask = mask;
        lsu_rsp_data = data;
        lsu_rsp_valid = 1;
        #1;
    endtask

    task automatic pay_return(input int unsigned row, input logic [7:0] tag);
        show_return(tag,4'hf,bank_row(row));
        check(lsu_rsp_ready && !result_valid,"only the old matching row can pay");
        cycle();
        lsu_rsp_valid = 0;
        #1;
    endtask

    task automatic expect_result(input bit pass);
        check(result_valid && result_success==pass && result_ticket==TICKET
              && result_epoch==EPOCH && result_tag==TAG,
              "held exact terminal identity and status");
        check(result_data==(pass ? expected_record() : 512'b0)
              && !start_ready && !lsu_req_valid,
              "exact dense data on success, no prefix leak on failure");
    endtask

    task automatic pay_result(input bit pass);
        expect_result(pass);
        cycle();
        expect_result(pass);
        result_ready = 1;
        cycle();
        result_ready = 0;
        #1;
        check(!result_valid && !lsu_req_valid && !start_ready,"exact one-shot terminal paid");
    endtask

    initial begin
        begin_case("real three-row order, exact bytes, holds and late fault");
        start_job();
        for (int unsigned row=1; row<=3; ++row) begin
            row_offer(7'(row),8'(8'hd7+row));
            cycle();
            row_offer(7'(row),8'(8'hd7+row));
            cycle();
            history(1,row-1,row-1,0);
            take_row(7'(row),8'(8'hd7+row));
            // A matching shape with VALID low does not count as payment.
            {lsu_rsp_tag,lsu_rsp_mask,lsu_rsp_data} = {8'(8'hd7+row),4'hf,bank_row(row)};
            cycle();
            history(1,row,row-1,0);
            pay_return(row,8'(8'hd7+row));
        end
        expect_result(1);
        history(1,3,3,0);
        check(!protocol_fault,"proper row path is clean");
        show_return(8'hd8,4'hf,bank_row(1));
        check(!lsu_rsp_ready,"late duplicate is not accepted");
        cycle();
        lsu_rsp_valid = 0;
        #1;
        check(protocol_fault,"late duplicate is diagnosed independently");
        pay_result(1);
        start_valid = 1;
        cycle();
        history(1,3,3,1);

        begin_case("early exact response cannot become current after same-edge request take");
        start_job();
        lsu_req_ready = 1;
        show_return(8'hd8,4'hf,bank_row(1));
        check(lsu_req_valid && !lsu_rsp_ready,"always requires a prior owned request");
        cycle();
        lsu_req_ready = 0;
        history(1,1,0,0);
        check(!lsu_rsp_ready && !result_valid && protocol_fault,
              "continuously valid early exact head cannot requalify");
        lsu_rsp_data = bank_row(2);
        cycle();
        check(!lsu_rsp_ready && !result_valid,"changed held data does not clear refusal");
        lsu_rsp_valid = 0;
        cycle(); // The broken fixture drops the invalid head.
        pay_return(1,8'hd8);
        pay_result(0);
        history(1,1,1,1);

        begin_case("foreign head while row offer is stalled does not withdraw it");
        start_job();
        show_return(8'hee,4'hf,bank_row(2));
        cycle();
        check(protocol_fault && !lsu_rsp_ready,"foreign offer refused");
        row_offer(7'd1,8'hd8);
        lsu_rsp_valid = 0;
        cycle();
        history(1,0,0,0);
        take_row(7'd1,8'hd8);
        pay_return(1,8'hd8);
        pay_result(0);
        history(1,1,1,1);

        begin_case("incomplete matching mask after genuine prefix never leaks bytes");
        start_job();
        take_row(7'd1,8'hd8);
        pay_return(1,8'hd8);
        take_row(7'd2,8'hd9);
        show_return(8'hd9,4'h7,bank_row(2));
        check(!lsu_rsp_ready && !result_valid,"partial matching mask cannot pay");
        cycle();
        lsu_rsp_mask = 4'hf;
        #1;
        check(protocol_fault && !lsu_rsp_ready,"mask change without low cannot pay");
        cycle();
        history(1,2,1,0);
        lsu_rsp_valid = 0;
        cycle(); // Distinct new head; this is not source recovery logic.
        pay_return(2,8'hd9);
        pay_result(0);
        history(1,2,2,1);

        begin_case("permanently held malformed owned head does not fabricate timeout");
        start_job();
        take_row(7'd1,8'hd8);
        show_return(8'hd9,4'hf,bank_row(2));
        repeat (12) cycle();
        check(protocol_fault && !lsu_rsp_ready && !lsu_req_valid && !result_valid,
              "bad head leaves authentic original debt unresolved");
        history(1,1,0,0);

        begin_case("unowned echo vetoes a current fresh start with no fabricated receipt");
        start_valid = 1;
        show_return(8'hd8,4'hf,bank_row(1));
        check(!start_ready && !lsu_rsp_ready,"current unowned head closes admission");
        cycle();
        lsu_rsp_valid = 0;
        cycle();
        check(protocol_fault && !start_ready && !lsu_req_valid && !result_valid,
              "unowned head never becomes funded work");
        history(0,0,0,0);

        $display("P185_CTA_LMEM64_SNAPSHOT_OWNER_PASS checks=%0d cases=%0d rows=%0d replies=%0d results=%0d",
                 checks, cases, rows_total, replies_total, paid_total);
        $finish;
    end
endmodule
