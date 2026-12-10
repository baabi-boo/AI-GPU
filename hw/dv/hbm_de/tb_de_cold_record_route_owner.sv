// SPDX-License-Identifier: Apache-2.0
module tb_de_cold_record_route_owner;
    logic clk=0, reset, cmd_valid, cmd_crc_present, gzip_cmd_ready, raw_cmd_ready;
    logic [1:0] cmd_codec;
    logic gzip_result_valid, raw_result_valid, result_ready;
    wire cmd_ready, gzip_cmd_valid, raw_cmd_valid, raw_cmd_snappy;
    wire cmd_budget_ok=1'b1, rearm=1'b0;
    wire gzip_result_ready, raw_result_ready, result_valid, result_rejected;
    wire owner_gzip, owner_raw, protocol_fault;
    wire [1:0] result_codec;
    integer tests=0;

    VX_de_cold_record_route_owner dut (.*);

    task automatic tick;
        #2; clk=1;
        #2; clk=0;
        #2;
    endtask

    task automatic check(input logic allowed,input string purpose);
        tests++;
        if(allowed!==1'b1) $fatal(1,"%s",purpose);
    endtask

    task automatic init;
        reset=1; cmd_valid=0; cmd_crc_present=0; cmd_codec=0;
        gzip_cmd_ready=0; raw_cmd_ready=0;
        gzip_result_valid=0; raw_result_valid=0; result_ready=0;
        tick();reset=0;tick();
        check(!owner_gzip && !owner_raw && !result_valid && !protocol_fault,
              "reset inherited an earlier codec booking");
    endtask

    task automatic illegal(input logic [1:0] codec, input logic present);
        init();
        gzip_cmd_ready=1;raw_cmd_ready=1;
        cmd_codec=codec;cmd_crc_present=present;cmd_valid=1;
        #1;
        check(cmd_ready && !gzip_cmd_valid && !raw_cmd_valid,"bad descriptor opened producer");
        tick();cmd_valid=0;
        repeat(3) begin
            check(result_valid && result_rejected && result_codec==codec &&
                  !gzip_result_ready && !raw_result_ready,"local rejection lost held record");
            tick();
        end
        result_ready=1;tick();
        check(!result_valid && !cmd_ready && !protocol_fault,"local rejection was reused or became transport fault");
    endtask

    initial begin
        init();
        cmd_valid=1;cmd_codec=2;cmd_crc_present=1;
        gzip_cmd_ready=1;
        repeat(7) begin
            #1;
            check(!cmd_ready && raw_cmd_valid && raw_cmd_snappy && !gzip_cmd_valid,
                  "a ready gzip producer stole the stalled Snappy descriptor");
            tick();
        end
        raw_cmd_ready=1;
        #1;
        check(cmd_ready && raw_cmd_valid && !gzip_cmd_valid,"selected raw take was not visible");
        tick();
        cmd_valid=0;cmd_codec=0;cmd_crc_present=0;
        raw_result_valid=1;
        tick();
        check(owner_raw && !owner_gzip && result_valid && result_codec==2 && !raw_result_ready &&
              !result_rejected,"a held raw result changed owner");
        gzip_result_valid=1;
        tick();
        check(protocol_fault && result_valid && result_codec==2 && !gzip_result_ready,
              "foreign old head replaced the original held result");
        result_ready=1;
        #1;
        check(raw_result_ready && !gzip_result_ready,"wrong producer received actual result payment");
        tick();raw_result_valid=0;gzip_result_valid=0;
        check(!result_valid && !cmd_ready && protocol_fault,"faulted job reopened fresh work");

        init();
        cmd_valid=1;cmd_codec=0;cmd_crc_present=0;gzip_cmd_ready=1;
        tick();cmd_valid=0;cmd_codec=1;cmd_crc_present=1;gzip_result_valid=1;tick();
        check(owner_gzip && !owner_raw && result_valid && result_codec==0 && !result_rejected,
              "live LZ4 controls relabeled a held gzip receipt");
        result_ready=1;tick();gzip_result_valid=0;
        check(!result_valid && !cmd_ready && !protocol_fault,"gzip completion did not retire");

        illegal(3,1);
        illegal(1,0);
        illegal(0,1);
        $display("P224_COLD_CODEC_ROUTE_PASS checks=%0d cases=5",tests);
        $finish;
    end
endmodule
