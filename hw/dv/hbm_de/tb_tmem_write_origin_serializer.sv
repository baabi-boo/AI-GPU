// SPDX-License-Identifier: Apache-2.0
module tb_tmem_write_origin_serializer;
    import VX_tmem_pkg::*;
    localparam integer L=3, N=TMEM_NUM_BANKS;
    logic clk=0,reset;
    logic [L-1:0] req_valid,req_ready,req_half_sel;
    logic [L-1:0][TMEM_BANK_ID_W-1:0] req_bank_id,grant_bank_id;
    logic [L-1:0][TMEM_BANK_ADDR_W-1:0] req_word_addr,grant_word_addr;
    logic [L-1:0][63:0] req_wr_data,grant_wr_data;
    logic [L-1:0][7:0] req_wr_be,grant_wr_be;
    logic [N-1:0] bank_ready_mask;
    logic [L-1:0] grant_valid,grant_half_sel,grant_lane_idx_valid,grant_owner_valid;
    logic [5:0] conflict_ways_out;
    logic conflict_detected_out,serializer_busy_out,request_owner_valid;
    logic [31:0] conflict_cycles_count;
    logic [7:0] request_owner_token;
    logic [L-1:0][7:0] grant_owner_token;
    int checks=0;

    VX_tmem_bank_conflict #(.LANES(L),.IS_WRITE(1)) stock(
        .clk,.reset,.req_valid,.req_ready,.req_bank_id,.req_word_addr,.req_wr_data,.req_wr_be,.req_half_sel,
        .bank_ready_mask,.grant_valid,.grant_bank_id,.grant_word_addr,.grant_wr_data,.grant_wr_be,
        .grant_half_sel,.grant_lane_idx_valid,.conflict_ways_out,.conflict_detected_out,.serializer_busy_out,
        .conflict_cycles_count);
    VX_tmem_write_origin_serializer #(.LANES(L)) dut(
        .clk,.reset,.serializer_busy(serializer_busy_out),.request_valid(req_valid),.request_ready(req_ready),
        .request_owner_valid,.request_owner_token,.grant_valid,.grant_owner_valid,.grant_owner_token);
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic need(input logic ok,input string why);
        checks++;
        if(ok!==1'b1) $fatal(1,"%s",why);
    endtask

`ifdef P232_SERIALIZER_FOUR_STATE
    // Seed the companion with an actually accepted old stock writer, then
    // replace its data with a fresh deferred lane on the very next edge.
    task automatic previous_writer;
        reset=1;req_valid=0;bank_ready_mask='1;request_owner_valid=1;
        req_bank_id={5'd6,5'd4,5'd4};req_word_addr={10'd82,10'd52,10'd51};
        req_wr_data={64'hfcaf,64'h91c0,64'h70ab};
        tick();reset=0;req_valid=3'b001;request_owner_token=8'h22;#1;
        need(grant_valid===3'b001 && grant_owner_valid===3'b001 &&
             grant_owner_token[0]===8'h22,"older stock writer must actually pay on a good edge");
        tick();
        need(serializer_busy_out===1'b0,"older grant did not leave a known fresh runtime");
    endtask
    task automatic release_ambiguous;
        reset=0;req_valid=0;bank_ready_mask[6]=1;#1;
        need(serializer_busy_out===1'b1 && grant_valid[2]===1'b1 &&
             grant_wr_data[2]===64'hf00dfade && grant_word_addr[2]===10'd99,
             "stock did not really defer and grant the new known data");
        need(grant_owner_valid[2]===1'b0 && grant_owner_token[2]===8'd0,
             "ambiguous fresh deferred write inherited an older stock writer");
        tick();
    endtask
`endif

    initial begin
        reset=1;req_valid=0;req_half_sel=0;bank_ready_mask='1;
        req_bank_id={5'd6,5'd4,5'd4};req_word_addr={10'd82,10'd52,10'd51};
        req_wr_data={64'hcafe,64'h91c0,64'h70ab};req_wr_be='1;
        request_owner_valid=1;request_owner_token=8'h22;
        tick();reset=0;req_valid=3'b011;#1;
        need(req_ready==3'b111 && grant_valid==3'b001 && grant_lane_idx_valid==grant_valid
            && conflict_detected_out && conflict_ways_out==2,"stock grants first and actual deferred lane remains");
        need(grant_bank_id==req_bank_id && grant_word_addr==req_word_addr && grant_wr_data==req_wr_data
            && grant_wr_be==req_wr_be && grant_half_sel==req_half_sel,"fresh physical lane snapshot");
        need(grant_owner_valid==3'b001 && grant_owner_token=={8'd0,8'd0,8'h22},"new grant uses same-edge owner");
        tick();
        req_valid=3'b100;request_owner_valid=0;request_owner_token=8'ha3;
        req_word_addr[1]=10'd201;req_wr_data[1]=64'hdead;bank_ready_mask[4]=0;#1;
        need(serializer_busy_out && req_ready==0 && grant_valid==0 && grant_owner_valid==0 && grant_owner_token==0,
            "no paid bank, no origin while old lane is stalled");
        tick();
        bank_ready_mask[4]=1;#1;
        need(req_ready==0 && grant_valid==3'b010 && grant_wr_data[1]==64'h91c0 &&
            grant_word_addr[1]==52 && grant_bank_id[1]==4 && grant_wr_be[1]==8'hff,
            "real late physical grant uses its stored old lane");
        need(grant_owner_valid==3'b010 && grant_owner_token=={8'd0,8'h22,8'd0} && conflict_cycles_count>0,
            "deferred writes cannot use a backpressured new wavefront's owner");
        tick();
        need(!serializer_busy_out && req_ready==3'b111 && grant_valid==3'b100 && grant_owner_valid==0 &&
            grant_owner_token==0,"next admitted non-stock wavefront cannot inherit the old lease tag");
        tick();
        request_owner_valid=1;request_owner_token=8'ha3;req_valid=3'b100;#1;
        need(grant_valid==3'b100 && grant_owner_valid==3'b100 && grant_owner_token=={8'ha3,8'd0,8'd0},
            "fresh second stock identity is distinct");
`ifdef P232_SERIALIZER_FOUR_STATE
        previous_writer();
        bank_ready_mask[6]=0;req_valid=3'b10x;request_owner_token=8'ha3;
        req_wr_data[2]=64'hf00dfade;req_word_addr[2]=10'd99;
        tick();
        release_ambiguous();

        previous_writer();
        bank_ready_mask[6]=0;req_valid=3'b100;request_owner_token=8'ha3;
        req_wr_data[2]=64'hf00dfade;req_word_addr[2]=10'd99;reset=1'bx;
        tick();
        release_ambiguous();

        previous_writer();
        bank_ready_mask[6]=0;req_valid=3'b100;request_owner_token=8'ha3;
        req_wr_data[2]=64'hf00dfade;req_word_addr[2]=10'd99;
        force stock.has_deferred=1'bx;
        tick();
        release stock.has_deferred;
        release_ambiguous();
        $display("P232_WRITE_ORIGIN_SERIALIZER_FOUR_STATE_PASS checks=%0d",checks);
`else
        $display("P232_WRITE_ORIGIN_SERIALIZER_PASS checks=%0d",checks);
`endif
        $finish;
    end
endmodule
