// SPDX-License-Identifier: Apache-2.0
module tb_de_verified_raw_record;
    logic clk=0, reset;
    logic cmd_valid, cmd_snappy, byte_valid, rsp_ready;
    logic [31:0] cmd_epoch, cmd_expected_crc32;
    logic [7:0] cmd_tag, cmd_bytes, byte_data;
    wire cmd_ready, byte_ready, rsp_valid, rsp_snappy, rsp_decoder_paid;
    wire [31:0] rsp_epoch, rsp_crc32;
    wire [7:0] rsp_tag, rsp_consumed, rsp_decoded;
    wire [2:0] rsp_status, rsp_decoder_status;
    wire [1023:0] rsp_record;
    logic [7:0] stream[32];
    logic [1023:0] expected;
    integer checks=0;

    localparam logic [31:0] CHECKSUM = 32'hbcad3da1;
    VX_de_verified_raw_record dut (.*);

    task automatic tick;
        #2; clk=1;
        #2; clk=0;
        #2;
    endtask

    task automatic check(input logic okay,input string what);
        checks++;
        if (okay !== 1'b1) $fatal(1,"%s status=%0d de=%0d read=%0d decoded=%0d crc=%h",
                                  what,rsp_status,rsp_decoder_status,rsp_consumed,rsp_decoded,rsp_crc32);
    endtask

    task automatic load_lz4;
        stream='{default:0};
        // Four literals, 116 copied bytes at distance four, eight literals.
        stream[0]=8'h4f; stream[1]=8'h41; stream[2]=8'h42; stream[3]=8'h43;
        stream[4]=8'h44; stream[5]=8'h04; stream[6]=8'h00; stream[7]=8'h61;
        stream[8]=8'h80;
        for(int i=0;i<8;++i) stream[9+i]=8'h61+8'(i);
    endtask

    task automatic load_snappy;
        stream='{default:0};
        // Varint 128, four literals, copies of 64 and 52 at distance four, eight literals.
        stream[0]=8'h80; stream[1]=8'h01; stream[2]=8'h0c;
        stream[3]=8'h41; stream[4]=8'h42; stream[5]=8'h43; stream[6]=8'h44;
        stream[7]=8'hfe; stream[8]=8'h04; stream[9]=8'h00;
        stream[10]=8'hce; stream[11]=8'h04; stream[12]=8'h00; stream[13]=8'h1c;
        for(int i=0;i<8;++i) stream[14+i]=8'h61+8'(i);
    endtask

    task automatic run_job(input logic snappy,input int count,input logic [7:0] tag,
                           input logic [2:0] want_status);
        logic [1120:0] held;
        int waits;
        check(cmd_ready && !rsp_valid && rsp_record=='0,"previous command leaked payload");
        cmd_valid=1;
        cmd_snappy=snappy;
        cmd_bytes=8'(count);
        cmd_tag=tag;
        cmd_epoch={24'h2345a8,tag};
        cmd_expected_crc32=CHECKSUM;
        tick();
        cmd_valid=0;
        for(int n=0;n<count;++n) begin
            byte_data=stream[n];
            byte_valid=1;
            #1;
            waits=0;
            while(!byte_ready && waits<2000) begin
                check(!rsp_valid && rsp_record=='0,"showed unqualified partial record");
                tick();
                waits++;
            end
            check(byte_ready,"stock decoder did not take byte");
            tick();
        end
        byte_valid=0;
        waits=0;
        while(!rsp_valid && waits<2000) begin
            check(rsp_record=='0,"leaked tentative output after input drained");
            tick();
            waits++;
        end
        check(rsp_valid && rsp_status==want_status && rsp_epoch=={24'h2345a8,tag}
              && rsp_tag==tag && rsp_snappy==snappy,"wrong held original report");
        if(want_status==0) begin
            check(rsp_decoder_paid && rsp_decoder_status==0 && rsp_consumed==8'(count)
                  && rsp_decoded==128 && rsp_crc32==CHECKSUM && rsp_record==expected,
                  "valid decoded record or exact stock receipt changed");
        end else begin
            check(rsp_record=='0,"failed block exposed a record");
            if(want_status==1) begin
                check(!rsp_decoder_paid && rsp_decoded==0 && rsp_consumed==0,
                      "invalid descriptor opened stock decoder");
            end else if(want_status==2) begin
                check(rsp_decoder_paid && rsp_decoder_status!=0 && rsp_consumed==8'(count),
                      "truncated descriptor did not retain actual decoder error");
            end else if(want_status==4) begin
                check(rsp_decoder_paid && rsp_decoder_status==0 && rsp_decoded==128 && rsp_crc32!=CHECKSUM,
                      "CRC-only failure not distinguished from malformed raw syntax");
            end
        end
        held={rsp_valid,rsp_epoch,rsp_tag,rsp_snappy,rsp_status,rsp_decoder_status,
              rsp_decoder_paid,rsp_consumed,rsp_decoded,rsp_crc32,rsp_record};
        repeat(5) begin
            tick();
            check(held=={rsp_valid,rsp_epoch,rsp_tag,rsp_snappy,rsp_status,rsp_decoder_status,
              rsp_decoder_paid,rsp_consumed,rsp_decoded,rsp_crc32,rsp_record},
              "held typed response changed");
        end
        rsp_ready=1;
        tick();
        rsp_ready=0;
        check(!rsp_valid && cmd_ready && rsp_record=='0,"payment did not retire and clear private record");
    endtask

    initial begin
        reset=1; cmd_valid=0; cmd_snappy=0; byte_valid=0; rsp_ready=0;
        cmd_epoch=0; cmd_expected_crc32=0; cmd_tag=0; cmd_bytes=0; byte_data=0;
        for(int i=0;i<120;++i) expected[i*8+:8]=8'h41+8'(i%4);
        for(int i=0;i<8;++i) expected[(120+i)*8+:8]=8'h61+8'(i);
        tick();
        reset=0;
        tick();
        load_lz4();
        run_job(0,17,8'hc1,0);
        load_snappy();
        run_job(1,22,8'hc2,0);
        load_lz4();
        stream[16]^=8'h01;
        run_job(0,17,8'hc3,4);
        load_snappy();
        run_job(1,21,8'hc4,2);
        run_job(0,0,8'hc5,1);
        $display("P223_VERIFIED_RAW_RECORD_PASS checks=%0d cases=5",checks);
        $finish;
    end
endmodule
