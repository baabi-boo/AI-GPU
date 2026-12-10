// SPDX-License-Identifier: Apache-2.0
module tb_de_guarded_read_epoch_tags;
    logic clk=0,reset;
    wire allow_fault_drain=1'b0;
    logic [1:0] read_valid,read_reply_ready,guard_ready,guard_reply_valid,guard_reply_corrected,guard_reply_error;
    logic [1:0][1:0] guard_reply_op;
    logic [1:0][7:0] read_addr;
    logic [1:0][2:0] read_tag,guard_reply_tag;
    logic [1:0][15:0] guard_reply_data;
    wire [1:0] read_ready,read_reply_valid,read_reply_corrected,read_reply_error,guard_valid,guard_reply_ready,exhausted;
    wire [1:0][7:0] guard_addr;
    wire [1:0][2:0] guard_tag,read_reply_tag,tags_available;
    wire [1:0][15:0] read_reply_data;
    wire all_drained,protocol_fault;

    VX_de_guarded_read_epoch_tags #(.ADDR_BITS(8),.TAG_BITS(3),.DATA_BITS(16)) dut (.*);
    int checks=0;
    task automatic tick;
        #2;clk=1;#2;clk=0;#2;
    endtask
    task automatic check(input logic ok,input string label);
        checks++;
        if(ok!==1'b1) $fatal(1,"%s rx=%b guard=%b fault=%b",label,read_reply_valid,guard_valid,protocol_fault);
    endtask
    task automatic clear;
        reset=1;
        {read_valid,read_reply_ready,guard_ready,guard_reply_valid,guard_reply_corrected,guard_reply_error,
         guard_reply_op,read_addr,read_tag,guard_reply_tag,guard_reply_data}='0;
        tick();reset=0;#1;
        check(read_ready==2'b11 && all_drained && !protocol_fault && exhausted==0 && tags_available=={3'd4,3'd4},"fresh synchronized reset");
    endtask
    task automatic offer_same_tag(input logic [1:0] lanes,input logic [7:0] adr);
        read_tag={3'd6,3'd6};
        read_addr={adr+8'd1,adr};
        read_valid=lanes;#1;
        check((read_ready & lanes)==lanes && (guard_valid & lanes)==0,"local offer was not an exact initial take");
        tick();read_valid=0;
        check(guard_valid==lanes && (read_ready & lanes)==0 && !all_drained,"guard offer not registered");
    endtask
    task automatic lower_offer(input logic [1:0] lanes);
        guard_ready=lanes;tick();guard_ready=0;
        check((guard_valid & lanes)==0 && (read_reply_valid & lanes)==0,"unpaid response surfaced");
    endtask
    task automatic reply(input logic [1:0] lanes,input logic [2:0] a,input logic [2:0] b,
                         input logic [1:0] corrections,input logic [1:0] errors,
                         input logic malformed_error=0);
        guard_reply_tag={b,a};
        guard_reply_data={(errors[1] && !malformed_error) ? 16'd0 : 16'ha901,
                          (errors[0] && !malformed_error) ? 16'd0 : 16'hf013};
        guard_reply_corrected=corrections;guard_reply_error=errors;
        guard_reply_valid=lanes;#1;
        check(guard_reply_ready==2'b11,"lower accepted an owning or diagnostic head");
        tick();guard_reply_valid=0;#1;
    endtask
    task automatic retire(input logic [1:0] lanes);
        read_reply_ready=lanes;tick();read_reply_ready=0;
        check((read_reply_valid & lanes)==0,"duplicate translated receipt");
    endtask
    initial begin
        // Distinct counted tags on both lanes even when local reader tags match.
        clear();
        for (int i=0;i<4;i++) begin
            offer_same_tag(2'b11,8'(i)*8'd4);
            check(guard_tag=={3'(i+4),3'(i)},"lower namespace aliased or reused");
            check(tags_available=={3'(3-i),3'(3-i)},"tag budget not debited at exact input admission");
            repeat(3) begin
                read_addr^=16'hffff;read_tag^=6'h3f;tick();
                check(guard_addr=={8'(i)*8'd4+8'd1,8'(i)*8'd4} && guard_tag=={3'(i+4),3'(i)},
                      "held issued offer was retargeted");
            end
            lower_offer(2'b11);
            reply(2'b10,0,3'(i+4),2'b10,0);
            check(read_reply_valid==2'b10 && read_reply_tag[1]==6 && read_reply_data[1]==16'ha901 &&
                  read_reply_corrected==2'b10 && !protocol_fault,"lane 1 did not independently settle");
            retire(2'b10);
            reply(2'b01,3'(i),0,0,2'b01);
            check(read_reply_valid==2'b01 && read_reply_tag[0]==6 && read_reply_data[0]==0 &&
                  read_reply_error==2'b01 && !protocol_fault,"typed error leaked incoming data");
            retire(2'b01);
            check(all_drained,"read debts did not retire");
        end
        read_valid=2'b11;tick();
        check(exhausted==2'b11 && tags_available==0 && read_ready==0 && guard_valid==0 && !protocol_fault,"exhausted tags silently wrapped");

        // Precisely the old lane-0 tag is stale in a live new lower scope.
        clear();
        offer_same_tag(2'b01,8'h11);
        lower_offer(2'b01);
        reply(2'b01,0,0,0,0);retire(2'b01);
        offer_same_tag(2'b11,8'h24);
        check(guard_tag=={3'd4,3'd1},"fresh dual namespace was not booked");
        lower_offer(2'b11);
        reply(2'b01,0,0,0,0);
        check(protocol_fault && read_reply_valid==0 && read_ready==0,"old exact response tag spent new debt");
        reply(2'b10,0,4,0,0);
        check(read_reply_valid==2'b10 && read_reply_data[1]==16'ha901,"diagnostic blocked an old genuine peer");
        reply(2'b01,1,0,2'b01,0);
        check(read_reply_valid==2'b11 && read_reply_data[0]==16'hf013,"correct new tag did not drain original debt");
        guard_reply_data='0;tick();
        check(read_reply_valid==2'b11 && read_reply_data[0]==16'hf013 && protocol_fault,
              "held translated result moved after alternate head");
        retire(2'b11);
        check(all_drained && read_ready==0 && protocol_fault,"faulted empty transport admitted another request");

        // A matching numeric tag before any accepted lower request is still orphaned.
        clear();
        offer_same_tag(2'b01,8'h37);
        reply(2'b01,0,0,0,0);
        check(protocol_fault && guard_valid==2'b01 && read_reply_valid==0,
              "an early matching reply stole a held request or fabricated a result");
        lower_offer(2'b01);
        reply(2'b01,0,0,0,0);
        check(read_reply_valid==2'b01 && read_reply_data[0]==16'hf013,"authentic response did not drain afterward");
        retire(2'b01);
        check(all_drained && exhausted==0 && protocol_fault,"early-head diagnostic disappeared");
        // The authentic current tag alone does not own a malformed error shape.
        clear();
        offer_same_tag(2'b01,8'h18);
        lower_offer(2'b01);
        reply(2'b01,0,0,0,2'b01,1);
        check(protocol_fault && read_reply_valid==0 && !all_drained,
              "malformed same-tag error spent the real lower debt");
        reply(2'b01,0,0,0,0);
        check(read_reply_valid==2'b01 && read_reply_data[0]==16'hf013 && read_reply_error==0,
              "real later lower receipt no longer owns the booked debt");
        retire(2'b01);
        check(all_drained && protocol_fault && read_ready==0,"malformed error allowed clean rearm");
        $display("P225_GUARDED_READ_EPOCH_TAGS_PASS checks=%0d cases=4",checks);
        $finish;
    end
endmodule
