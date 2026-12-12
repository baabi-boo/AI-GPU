// SPDX-License-Identifier: Apache-2.0
// Real two-slot guarded feeder and raw codec; the lower guard responds from
// a small abstract image. This is not a PHY/channel or hardware test.
module tb_de_cold_codec_record #(parameter bit EXERCISE_REUSE=1'b0, parameter bit MOUNT_STOCK=1'b0);
    localparam logic [47:0] BASE=48'h27f;
    localparam logic [24:0] LOW='h9, HIGH='ha;
    localparam logic [31:0] CHECKSUM=32'hbcad3da1;
    logic clk=0, reset, cmd_valid, cmd_crc_present, source_terminal_allow, codec_terminal_allow, rsp_ready;
    logic [1:0] cmd_codec;
    logic [31:0] cmd_epoch, cmd_bytes;
    logic [7:0] cmd_tag;
    logic inject_source_error, inject_orphan, inject_stale;
    logic [255:0] used_tags;
    wire [1:0][7:0] visible_guard_tag = inject_stale ? {guard_rsp_tag[1],8'h00} : guard_rsp_tag;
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
    wire [1:0] guard_rsp_corrected;
    wire [1:0] guard_req_ready;
    wire [1:0] model_rsp_ready = guard_rsp_ready & {1'b1,!inject_stale};
    logic [1:0][1:0] guard_rsp_op;
    logic [1:0][7:0] guard_rsp_tag;
    logic [1:0][511:0] guard_rsp_data;
    logic [511:0] lower_word, upper_word;
    logic [511:0] fixture_words[6];
    wire unused_fixture = &{1'b0,fixture_words[0],fixture_words[1],fixture_words[2],
                                  fixture_words[3],fixture_words[4],fixture_words[5]};
    wire [1:0][31:0] actual_phy_reads;
    wire memory_transport_fault;
    wire [47:0] cmd_address = MOUNT_STOCK && cmd_codec < 3
                         ? BASE + (48'(cmd_codec) << 8) : BASE;
    logic [1023:0] expected;
    logic [7:0] stream[64];
    integer checks=0, low_takes, high_takes, lower_owed_pays;

    wire [55:0] unused_source_feed_audit;
    VX_de_cold_codec_record #(.REUSE_TAGGED_GUARD(EXERCISE_REUSE)) dut (
        .source_feed_audit(unused_source_feed_audit),
        .clk,.reset,.cmd_valid,.cmd_ready,.cmd_epoch,.cmd_tag,.cmd_codec,.cmd_crc_present,.cmd_base(cmd_address),.cmd_bytes,
        .cmd_expected_crc32(CHECKSUM),.cmd_window_base(32'h240),.cmd_window_end(MOUNT_STOCK ? 32'h540 : 32'h2c0),
        .source_terminal_allow,.codec_terminal_allow,.rsp_valid,.rsp_ready,.rsp_epoch,.rsp_tag,
        .rsp_codec,.rsp_status,.rsp_source_paid,.rsp_source_status,.rsp_source_bytes,
        .rsp_source_prefix_corrected,.rsp_codec_paid,.rsp_codec_status,.rsp_gzip_embedded_error,.rsp_raw_decoder_paid(rsp_decoder_paid),
        .rsp_raw_decoder_status(rsp_decoder_status),.rsp_decoded_bytes(rsp_decoded),.rsp_decoded_crc32,.rsp_record,.guard_req_valid,
        .guard_req_ready,.guard_req_op,.guard_req_beat,.guard_req_tag,.guard_req_data,.guard_req_strobe,
        .guard_rsp_valid(guard_rsp_valid | {1'b0,inject_orphan}),.guard_rsp_ready,
        .guard_rsp_op,.guard_rsp_tag(visible_guard_tag),.guard_rsp_data,
        .guard_rsp_corrected,.guard_rsp_error,.guard_protocol_fault,
        .source_protocol_fault,.protocol_fault
    );

    always @(posedge clk) begin
        if (reset) begin
            low_takes <= 0; high_takes <= 0; lower_owed_pays <= 0; used_tags <= '0;
        end else begin
            lower_owed_pays <= lower_owed_pays + $countones(guard_rsp_valid & model_rsp_ready);
            for(int lane=0;lane<2;++lane) begin
                if (guard_req_valid[lane] && guard_req_ready[lane]) begin
                    if (guard_req_op[lane]!=0 || guard_req_data[lane]!='0 || guard_req_strobe[lane]!='0 ||
                        !(guard_req_beat[lane]==LOW || guard_req_beat[lane]==HIGH ||
                          (MOUNT_STOCK && ((guard_req_beat[lane]==LOW+25'd4 || guard_req_beat[lane]==HIGH+25'd4) ||
                                          (guard_req_beat[lane]==LOW+25'd8 || guard_req_beat[lane]==HIGH+25'd8)))))
                        $fatal(1,"unexpected lower guard operation on lane %0d",lane);
                    if(EXERCISE_REUSE) begin
                        if(used_tags[guard_req_tag[lane]] || guard_req_tag[lane][7]!=(lane==1))
                            $fatal(1,"lower tag was reused or sent in the wrong namespace");
                        used_tags[guard_req_tag[lane]]<=1'b1;
                    end
                    if (guard_req_beat[lane]==LOW || guard_req_beat[lane]==LOW+25'd4 || guard_req_beat[lane]==LOW+25'd8)
                        low_takes<=low_takes+1;
                    else
                        high_takes<=high_takes+1;
                end
            end
        end
    end

    if (MOUNT_STOCK) begin : g_stock
        wire [1:0] req_op[2],rsp_op[2];
        wire [24:0] req_beat[2];
        wire [7:0] req_tag[2],stock_rsp_tag[2];
        wire [511:0] req_data[2],rsp_data[2];
        wire [63:0] req_strobe[2];
        wire [1:0] phy_cmd_valid,phy_cpl_ready,phy_fault,refresh_fault;
        logic [1:0] phy_cpl_valid;
        wire [2:0] phy_cmd_op[2],phy_cmd_bank[2];
        wire [14:0] phy_cmd_row[2];
        wire [5:0] phy_cmd_col[2],phy_cmd_token[2];
        wire [575:0] phy_cmd_wcode[2];
        logic [5:0] phy_cpl_token[2];
        logic [575:0] phy_cpl_rcode[2];
        wire stock_fault;
        assign memory_transport_fault = stock_fault || (|(phy_fault | refresh_fault));
        for(genvar i=0;i<2;++i) begin : g_lane
            assign req_op[i]=guard_req_op[i];
            assign req_beat[i]=guard_req_beat[i];
            assign req_tag[i]=guard_req_tag[i];
            assign req_data[i]=guard_req_data[i];
            assign req_strobe[i]=guard_req_strobe[i];
            assign guard_rsp_op[i]=rsp_op[i];
            assign guard_rsp_tag[i]=stock_rsp_tag[i];
            assign guard_rsp_data[i]=rsp_data[i];
            logic [31:0] physical_reads;
            assign actual_phy_reads[i]=physical_reads;
            wire [24:0] beat = {phy_cmd_row[i],phy_cmd_bank[i],phy_cmd_col[i],1'(i)};
            always @(posedge clk) begin
                if(reset) begin
                    phy_cpl_valid[i]<=0;phy_cpl_token[i]<='0;phy_cpl_rcode[i]<='0;physical_reads<=0;
                end else begin
                    if(phy_cpl_valid[i] && phy_cpl_ready[i]) phy_cpl_valid[i]<=0;
                    if(phy_cmd_valid[i] && !phy_cpl_valid[i]) begin
                        if(inject_source_error || phy_cmd_op[i]==3'd3 || phy_cmd_wcode[i]!='0)
                            $fatal(1,"read-only fixture unexpectedly wrote");
                        if(phy_cmd_op[i]==3'd2) begin
                            phy_cpl_valid[i]<=1;phy_cpl_token[i]<=phy_cmd_token[i];
                            case(beat)
                                LOW: phy_cpl_rcode[i]<=encode_beat(fixture_words[0]);
                                HIGH: phy_cpl_rcode[i]<=encode_beat(fixture_words[1]);
                                LOW+25'd4: phy_cpl_rcode[i]<=encode_beat(fixture_words[2]);
                                HIGH+25'd4: phy_cpl_rcode[i]<=encode_beat(fixture_words[3]);
                                LOW+25'd8: phy_cpl_rcode[i]<=encode_beat(fixture_words[4]);
                                HIGH+25'd8: phy_cpl_rcode[i]<=encode_beat(fixture_words[5]);
                                default: $fatal(1,"unexpected actual PHY beat %0d",beat);
                            endcase
                            physical_reads<=physical_reads+1;
                        end
                    end
                end
            end
        end
        VX_hbm3e_guarded_top #(.CLIENTS(2),.CLIENT_TAG_BITS(8)) u_stock (
           .clk,.reset,.req_valid(guard_req_valid),.req_ready(guard_req_ready),.req_op,.req_beat,.req_tag,.req_data,.req_strobe,
           .rsp_valid(guard_rsp_valid),.rsp_ready(model_rsp_ready),.rsp_op,.rsp_tag(stock_rsp_tag),.rsp_data,
           .rsp_corrected(guard_rsp_corrected),.rsp_error(guard_rsp_error),
           .phy_cmd_valid,.phy_cmd_ready(~phy_cpl_valid),.phy_cmd_op,.phy_cmd_bank,.phy_cmd_row,.phy_cmd_col,.phy_cmd_token,.phy_cmd_wcode,
           .phy_cpl_valid,.phy_cpl_ready,.phy_cpl_token,.phy_cpl_rcode,.phy_cpl_error(2'b00),
           .refresh_overdue(refresh_fault),.phy_protocol_fault(phy_fault),.guard_protocol_fault(stock_fault)
        );
    end else begin : g_abstract
        assign guard_req_ready=~guard_rsp_valid;
        assign actual_phy_reads='0;
        assign guard_rsp_corrected='0;
        assign memory_transport_fault=1'b0;
        always @(posedge clk) begin
            if(reset)
                {guard_rsp_valid,guard_rsp_error,guard_rsp_op,guard_rsp_tag,guard_rsp_data}<='0;
            else for(int lane=0;lane<2;++lane) begin
                if(guard_rsp_valid[lane] && model_rsp_ready[lane]) guard_rsp_valid[lane]<=0;
                if(guard_req_valid[lane] && guard_req_ready[lane]) begin
                    guard_rsp_valid[lane]<=1;
                    guard_rsp_op[lane]<=guard_req_op[lane];
                    guard_rsp_tag[lane]<=guard_req_tag[lane];
                    guard_rsp_error[lane]<=inject_source_error && guard_req_beat[lane]==HIGH;
                    guard_rsp_data[lane]<=guard_req_beat[lane]==LOW ? lower_word :
                                          inject_source_error ? '0 : upper_word;
                end
            end
        end
    end

    function automatic logic [575:0] encode_beat(input logic [511:0] word);
        logic [575:0] bits_out;
        bits_out='0;
        for(int lane=0;lane<8;++lane) begin
            int j;
            j=0;
            for(int pos=1;pos<=71;++pos) begin
                if((pos & (pos-1))!=0) begin
                    bits_out[72*lane+pos-1]=word[64*lane+j];
                    j++;
                end
            end
            for(int k=0;k<7;++k) begin
                logic parity;
                parity=0;
                for(int pos=1;pos<=71;++pos)
                    if((pos & (1<<k))!=0) parity^=bits_out[72*lane+pos-1];
                bits_out[72*lane+(1<<k)-1]=parity;
            end
            bits_out[72*lane+71]=^bits_out[72*lane+:71];
        end
        return bits_out;
    endfunction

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

    task automatic admit_reused(input logic [1:0] codec,input logic [31:0] epoch,
                                  input logic [31:0] encoded_bytes);
        cmd_codec=codec;cmd_crc_present=codec!=0;cmd_epoch=epoch;cmd_tag=8'he3;
        cmd_bytes=encoded_bytes;
        prepare(codec,0);
        #1;
        check(cmd_ready && !rsp_valid,"previous parent receipt did not release next descriptor");
        cmd_valid=1;tick();cmd_valid=0;
    endtask

    task automatic expect_reused(input logic [1:0] codec,input logic [31:0] epoch,
                                   input logic [2:0] status);
        int budget;
        budget=0;
        while(!rsp_valid && budget<3000) begin tick();budget++; end
        check(rsp_valid && rsp_tag==8'he3 && rsp_epoch==epoch && rsp_codec==codec && rsp_status==status,
              "reused typed response has wrong accepted scope");
        if(status==0)
            check(rsp_record==expected && rsp_source_paid && rsp_codec_paid && !protocol_fault,
                  "reused healthy result did not pay both genuine producers");
        else if(status==1)
            check(rsp_record=='0 && !rsp_source_paid && !rsp_codec_paid && !protocol_fault,
                  "oversized tag reservation reached a producer");
        else
            check(rsp_record=='0 && protocol_fault,"foreign old tag authorized record bytes");
        cmd_valid=1;cmd_epoch=epoch+42;cmd_codec=codec^2'b01;cmd_tag=8'h22;
        repeat(7) begin tick();check(!cmd_ready && rsp_valid && rsp_epoch==epoch && rsp_codec==codec
                                      && rsp_status==status,"held receipt did not preserve scope"); end
        rsp_ready=1;tick();rsp_ready=0;cmd_valid=0;
        check(!rsp_valid && rsp_record=='0,"parent response did not actually retire");
    endtask

    task automatic reuse_cases;
        int budget, count;
        reset=1;cmd_valid=0;rsp_ready=0;source_terminal_allow=1;codec_terminal_allow=1;
        tick();reset=0;tick();
        admit_reused(0,32'd40,32'd35);expect_reused(0,32'd40,0);
        check(used_tags[0],"old example never booked lane-zero tag");
        count=$countones(used_tags);
        admit_reused(1,32'd41,32'd1024);expect_reused(1,32'd41,1);
        check($countones(used_tags)==count,"reservation rejection spent lower tags");
        admit_reused(1,32'd42,32'd17);expect_reused(1,32'd42,0);
        admit_reused(2,32'd43,32'd22);expect_reused(2,32'd43,0);
        check($countones(used_tags)==lower_owed_pays && low_takes>=3 && high_takes>=3,
              "authentic old lower guards were not completely drained");
        admit_reused(0,32'd44,32'd35);
        budget=0;
        while(!guard_rsp_valid[0] && budget<3000) begin tick();budget++; end
        check(guard_rsp_valid[0] && guard_rsp_tag[0]!=0 && !protocol_fault,
              "new real lower debt not live before replaying old tag");
        inject_stale=1;#1;
        check(guard_rsp_ready[0] && protocol_fault,"stale head was not diagnosed on its own edge");
        tick();inject_stale=0;#1;
        check(guard_rsp_valid[0] && protocol_fault && !rsp_valid && !dut.routed_rsp_valid[0],
              "old tag stole a newer response or produced a translated reply");
        tick();
        check(dut.routed_rsp_valid[0] && !rsp_valid,
              "the later authentic lower take did not create exactly the scoped reader reply");
        expect_reused(0,32'd44,4);
        check(!cmd_ready && protocol_fault && $countones(used_tags)==lower_owed_pays,
              "faulted transport did not drain or reopened the next descriptor");
        if(MOUNT_STOCK) begin
            check(!memory_transport_fault && actual_phy_reads[0]!=0 && actual_phy_reads[1]!=0 &&
                  actual_phy_reads[0]+actual_phy_reads[1]==32'(lower_owed_pays),
                  "actual stock memory did not pay every scoped read over both channels");
            $display("P225_STOCK_TAGGED_RECORD_REUSE_PASS checks=%0d cases=5 phy_reads=%0d",checks,
                     actual_phy_reads[0]+actual_phy_reads[1]);
        end else $display("P225_TAGGED_RECORD_REUSE_PASS checks=%0d cases=5",checks);
    endtask

    initial begin
        inject_orphan=0;inject_stale=0;
        reset=1;cmd_valid=0;cmd_codec=0;cmd_crc_present=0;cmd_epoch=0;cmd_tag=0;cmd_bytes=0;
        rsp_ready=0;source_terminal_allow=0;codec_terminal_allow=0;inject_source_error=0;
        for(int i=0;i<120;++i) expected[i*8+:8]=8'h41+8'(i%4);
        for(int i=0;i<8;++i) expected[(120+i)*8+:8]=8'h61+8'(i);
        if(MOUNT_STOCK) begin
            for(int i=0;i<3;++i) begin
                prepare(2'(i),0);
                fixture_words[2*i]=lower_word; fixture_words[2*i+1]=upper_word;
            end
        end
        if(EXERCISE_REUSE) begin
            reuse_cases();
        end else begin
            run_case(0,0,0,1,8'ha1,0);
            run_case(1,0,0,0,8'ha2,0);
            run_case(2,0,0,1,8'ha3,0);
            run_case(2,1,0,1,8'ha4,3);
            run_case(1,0,1,1,8'ha5,2);
            run_terminal_orphan(0);
            run_terminal_orphan(1);
            $display("P224_DYNAMIC_GUARDED_CODECS_PASS checks=%0d cases=7",checks);
        end
        $finish;
    end
endmodule
