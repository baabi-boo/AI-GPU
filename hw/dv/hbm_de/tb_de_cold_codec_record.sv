// SPDX-License-Identifier: Apache-2.0
// Real two-slot guarded feeder and raw codec; the lower guard responds from
// a small abstract image. This is not a PHY/channel or hardware test.
module tb_de_cold_codec_record;
    localparam logic [47:0] BASE=48'h27f;
    localparam logic [24:0] LOW='h9, HIGH='ha;
    localparam logic [31:0] CHECKSUM=32'hbcad3da1;
    logic clk=0, reset, cmd_valid, cmd_crc_present, source_terminal_allow, codec_terminal_allow, rsp_ready;
    logic [1:0] cmd_codec;
    logic [31:0] cmd_epoch, cmd_bytes;
    logic [7:0] cmd_tag;
    logic inject_source_error, inject_orphan;
    wire cmd_ready, rsp_valid, rsp_source_paid, rsp_source_prefix_corrected;
    wire [1:0] rsp_codec;
    wire rsp_codec_paid, rsp_decoder_paid, source_protocol_fault, protocol_fault;
    wire [31:0] rsp_epoch, rsp_source_bytes, rsp_decoded_crc32;
    wire [7:0] rsp_tag, rsp_decoded;
    wire [2:0] rsp_status, rsp_codec_status, rsp_decoder_status, rsp_gzip_embedded_error;
    wire [1:0] rsp_source_status, guard_req_valid, guard_rsp_ready, guard_protocol_fault;
    wire [1023:0] rsp_record;
    wire [1:0][1:0] guard_req_op;
    wire [1:0][24:0] guard_req_beat;
    wire [1:0][7:0] guard_req_tag;
    wire [1:0][511:0] guard_req_data;
    wire [1:0][63:0] guard_req_strobe;
    logic [1:0] guard_rsp_valid, guard_rsp_error;
    wire [1:0] guard_req_ready = ~guard_rsp_valid;
    logic [1:0][1:0] guard_rsp_op;
    logic [1:0][7:0] guard_rsp_tag;
    logic [1:0][511:0] guard_rsp_data;
    logic [511:0] lower_word, upper_word;
    logic [1023:0] expected;
    logic [7:0] stream[64];
    integer checks=0, low_takes, high_takes, lower_owed_pays;

    VX_de_cold_codec_record dut (
        .clk,.reset,.cmd_valid,.cmd_ready,.cmd_epoch,.cmd_tag,.cmd_codec,.cmd_crc_present,.cmd_base(BASE),.cmd_bytes,
        .cmd_expected_crc32(CHECKSUM),.cmd_window_base(32'h240),.cmd_window_end(32'h2c0),
        .source_terminal_allow,.codec_terminal_allow,.rsp_valid,.rsp_ready,.rsp_epoch,.rsp_tag,
        .rsp_codec,.rsp_status,.rsp_source_paid,.rsp_source_status,.rsp_source_bytes,
        .rsp_source_prefix_corrected,.rsp_codec_paid,.rsp_codec_status,.rsp_gzip_embedded_error,.rsp_raw_decoder_paid(rsp_decoder_paid),
        .rsp_raw_decoder_status(rsp_decoder_status),.rsp_decoded_bytes(rsp_decoded),.rsp_decoded_crc32,.rsp_record,.guard_req_valid,
        .guard_req_ready,.guard_req_op,.guard_req_beat,.guard_req_tag,.guard_req_data,.guard_req_strobe,
        .guard_rsp_valid(guard_rsp_valid | {1'b0,inject_orphan}),.guard_rsp_ready,
        .guard_rsp_op,.guard_rsp_tag,.guard_rsp_data,
        .guard_rsp_corrected(2'b00),.guard_rsp_error,.guard_protocol_fault,
        .source_protocol_fault,.protocol_fault
    );

    always @(posedge clk) begin
        if (reset) begin
            {guard_rsp_valid,guard_rsp_error,guard_rsp_op,guard_rsp_tag,guard_rsp_data} <= '0;
            low_takes <= 0;
            high_takes <= 0;
            lower_owed_pays <= 0;
        end else begin
            lower_owed_pays <= lower_owed_pays + $countones(guard_rsp_valid & guard_rsp_ready);
            for(int lane=0;lane<2;++lane) begin
                if (guard_rsp_valid[lane] && guard_rsp_ready[lane]) guard_rsp_valid[lane]<=1'b0;
                if (guard_req_valid[lane] && guard_req_ready[lane]) begin
                    if (guard_req_op[lane]!=0 || guard_req_data[lane]!='0 || guard_req_strobe[lane]!='0 ||
                        !(guard_req_beat[lane]==LOW || guard_req_beat[lane]==HIGH))
                        $fatal(1,"unexpected lower guard operation on lane %0d",lane);
                    guard_rsp_valid[lane]<=1'b1;
                    guard_rsp_op[lane]<=guard_req_op[lane];
                    guard_rsp_tag[lane]<=guard_req_tag[lane];
                    guard_rsp_error[lane] <= inject_source_error && guard_req_beat[lane]==HIGH;
                    if (guard_req_beat[lane]==LOW) begin
                        guard_rsp_data[lane]<=lower_word;
                        low_takes<=low_takes+1;
                    end else begin
                        guard_rsp_data[lane]<=inject_source_error ? '0 : upper_word;
                        high_takes<=high_takes+1;
                    end
                end
            end
        end
    end

    task automatic tick;
        #2; clk=1;
        #2; clk=0;
        #2;
    endtask

    task automatic check(input logic okay,input string what);
        checks++;
        if(okay!==1'b1) $fatal(1,"%s status=%0d source=%0d bytes=%0d codec=%0d fault=%0b",
                          what,rsp_status,rsp_source_status,rsp_source_bytes,rsp_codec_status,protocol_fault);
    endtask

    task automatic prepare(input logic [1:0] codec, input logic corrupt);
        stream='{default:0};
        if (codec==0) begin
            stream[0]=8'h1f; stream[1]=8'h8b; stream[2]=8'h08; stream[3]=8'h00; stream[4]=8'h00;
            stream[5]=8'h00; stream[6]=8'h00; stream[7]=8'h00; stream[8]=8'h02; stream[9]=8'h03;
            stream[10]=8'h73; stream[11]=8'h74; stream[12]=8'h72; stream[13]=8'h76; stream[14]=8'h71;
            stream[15]=8'h1c; stream[16]=8'h00; stream[17]=8'h9c; stream[18]=8'h98; stream[19]=8'h94;
            stream[20]=8'h9c; stream[21]=8'h92; stream[22]=8'h9a; stream[23]=8'h96; stream[24]=8'h9e;
            stream[25]=8'h01; stream[26]=8'h00; stream[27]=8'ha1; stream[28]=8'h3d; stream[29]=8'had;
            stream[30]=8'hbc; stream[31]=8'h80; stream[32]=8'h00; stream[33]=8'h00; stream[34]=8'h00;
        end else if(codec==1) begin
            stream[0]=8'h4f; stream[1]=8'h41; stream[2]=8'h42; stream[3]=8'h43; stream[4]=8'h44;
            stream[5]=8'h04; stream[6]=8'h00; stream[7]=8'h61; stream[8]=8'h80;
            for(int i=0;i<8;++i) stream[9+i]=8'h61+8'(i);
            if(corrupt) stream[16]^=8'h01;
        end else begin
            stream[0]=8'h80; stream[1]=8'h01; stream[2]=8'h0c; stream[3]=8'h41; stream[4]=8'h42;
            stream[5]=8'h43; stream[6]=8'h44; stream[7]=8'hfe; stream[8]=8'h04; stream[9]=8'h00;
            stream[10]=8'hce; stream[11]=8'h04; stream[12]=8'h00; stream[13]=8'h1c;
            for(int i=0;i<8;++i) stream[14+i]=8'h61+8'(i);
            if(corrupt) stream[21]^=8'h01;
        end
        lower_word='0; upper_word='0;
        lower_word[63*8+:8]=stream[0];
        for(int i=1;i<64;++i) upper_word[(i-1)*8+:8]=stream[i];
    endtask

    task automatic run_case(input logic [1:0] codec,input logic corrupt,input logic source_error,
                            input logic hold_source,input logic [7:0] tag,input logic [2:0] want_status);
        int budget;
        reset=1; cmd_valid=0; rsp_ready=0;
        cmd_bytes=(codec==0) ? 32'd35 : (codec==2) ? 32'd22 : 32'd17;
        cmd_codec=codec;cmd_crc_present=(codec!=0); cmd_epoch={24'hfeac1a,tag};cmd_tag=tag;
        inject_source_error=source_error;
        source_terminal_allow=!hold_source; codec_terminal_allow=hold_source;
        prepare(codec,corrupt);
        tick();reset=0;tick();
        check(cmd_ready && !rsp_valid,"not ready for fresh checked frame");
        cmd_valid=1;tick();cmd_valid=0;
        cmd_codec=codec^2'd2;cmd_crc_present=!(codec!=0);
        repeat(500) begin
            tick();
            check(!rsp_valid && rsp_record=='0,"single child terminal bought a public result");
        end
        // Distinct logical feeder chunks are allowed to reread a shared word.
        // Require the two actual scoped words and payment of every lower take.
        check(low_takes==1 && high_takes>=1 && lower_owed_pays==low_takes+high_takes,
              $sformatf("did not sample both guard words: low=%0d high=%0d pays=%0d",
                        low_takes,high_takes,lower_owed_pays));
        source_terminal_allow=1;codec_terminal_allow=1;
        budget=0;
        while(!rsp_valid && budget<3000) begin
            check(rsp_record=='0,"raw record appeared before joint proof paid");
            tick();budget++;
        end
        check(rsp_valid && rsp_status==want_status && rsp_epoch=={24'hfeac1a,tag}
              && rsp_tag==tag && rsp_codec==codec,"mismatched joint source/codec report");
        check(rsp_source_paid && !rsp_source_prefix_corrected && guard_protocol_fault==0 &&
              !source_protocol_fault && !protocol_fault,"ordinary result corrupted transport identity");
        case(want_status)
            0: check(rsp_source_status==0 && rsp_source_bytes==cmd_bytes && rsp_codec_paid
                     && rsp_codec_status==0 && rsp_decoder_status==0 && rsp_gzip_embedded_error==0
                     && rsp_decoded==128 && ((codec==0 && !rsp_decoder_paid && rsp_decoded_crc32==0) ||
                         (codec!=0 && rsp_decoder_paid && rsp_decoded_crc32==CHECKSUM)) && rsp_record==expected,
                     "healthy raw case did not expose exact guarded payload");
            2: check(rsp_source_status==2 && rsp_source_bytes==1 && !rsp_codec_paid
                     && !rsp_decoder_paid && rsp_record=='0,"actual truncated source manufactured a codec terminal");
            3: check(rsp_source_status==0 && rsp_codec_paid && rsp_decoder_paid && rsp_codec_status==4
                     && rsp_decoder_status==0 && rsp_record=='0,"raw CRC failure lost its exact causal report");
            default: $fatal(1,"bad testcase");
        endcase
        repeat(7) begin tick(); check(rsp_valid && rsp_tag==tag,"held typed response lost"); end
        rsp_ready=1;tick();rsp_ready=0;
        check(!cmd_ready && !rsp_valid && rsp_record=='0,"one-shot joint response did not retire");
    endtask

    task automatic run_terminal_orphan(input logic [1:0] codec);
        int budget;
        reset=1;cmd_valid=0;rsp_ready=0;inject_source_error=0;inject_orphan=0;
        cmd_codec=codec;cmd_crc_present=(codec!=0);cmd_epoch=32'hfeac1aaf;cmd_tag=8'haf;
        cmd_bytes=codec==0 ? 32'd35 : 32'd17;
        source_terminal_allow=1;codec_terminal_allow=1;
        prepare(codec,0);
        tick();reset=0;tick();cmd_valid=1;tick();cmd_valid=0;
        budget=0;
        while(!dut.route_take && budget<3000) begin tick();budget++; end
        check(dut.route_take && !rsp_valid && guard_rsp_valid==0 && lower_owed_pays==low_takes+high_takes,
              "orphan fixture missed the producer terminal capture edge or lower debt remains");
        inject_orphan=1; #1;
        check(guard_rsp_ready[0],"old child did not accept the distinct orphan head");
        tick();inject_orphan=0; #1;
        check(rsp_valid && rsp_status==4 && rsp_codec==codec && rsp_epoch==32'hfeac1aaf
              && rsp_tag==8'haf && rsp_source_paid && rsp_codec_paid && rsp_record=='0,
              "orphan at terminal capture authorized fresh record bytes");
        check(guard_protocol_fault!=0 && protocol_fault,"selected child fault vanished after retirement");
        repeat(3) begin tick();check(rsp_valid && rsp_status==4 && rsp_record=='0 && protocol_fault,
                                     "held protocol failure or child diagnostics were lost"); end
        rsp_ready=1;tick();rsp_ready=0;
        check(protocol_fault && guard_protocol_fault!=0 && !rsp_valid && !cmd_ready,
              "retiring protocol receipt reopened scope or masked the child fault");
    endtask

    initial begin
        inject_orphan=0;
        reset=1;cmd_valid=0;cmd_codec=0;cmd_crc_present=0;cmd_epoch=0;cmd_tag=0;cmd_bytes=0;
        rsp_ready=0;source_terminal_allow=0;codec_terminal_allow=0;inject_source_error=0;
        for(int i=0;i<120;++i) expected[i*8+:8]=8'h41+8'(i%4);
        for(int i=0;i<8;++i) expected[(120+i)*8+:8]=8'h61+8'(i);
        run_case(0,0,0,1,8'ha1,0);
        run_case(1,0,0,0,8'ha2,0);
        run_case(2,0,0,1,8'ha3,0);
        run_case(2,1,0,1,8'ha4,3);
        run_case(1,0,1,1,8'ha5,2);
        run_terminal_orphan(0);
        run_terminal_orphan(1);
        $display("P224_DYNAMIC_GUARDED_CODECS_PASS checks=%0d cases=7",checks);
        $finish;
    end
endmodule
