// SPDX-License-Identifier: Apache-2.0
module tb_tmem_full_write_origin_crossbar;
    import VX_tmem_pkg::*;
    localparam integer N=TMEM_NUM_BANKS, L=3;
    logic clk=0,reset;
    logic [L-1:0] lane_wr_valid,lane_wr_accepted,lane_wr_rejected,stock_owner;
    logic [L-1:0][TMEM_BANK_ID_W-1:0] lane_wr_bank_id;
    logic [L-1:0][TMEM_BANK_ADDR_W-1:0] lane_wr_word_addr;
    logic [L-1:0][63:0] lane_wr_data;
    logic [L-1:0][7:0] lane_wr_be, token;
    logic [N-1:0] bank_wr_ready,bank_wr_valid,bank_be_merged_mask,commit_valid,owner_valid,owner_conflict;
    logic [N-1:0][TMEM_BANK_ADDR_W-1:0] bank_wr_addr;
    logic [N-1:0][63:0] bank_wr_data;
    logic [N-1:0][7:0] bank_wr_be,owner_token;
    logic [31:0] total_bank_writes_issued,total_merged_writes;
    int checks=0;

    VX_tmem_wr_xbar #(.LANES(L)) xbar(
        .clk,.reset,.lane_wr_valid,.lane_wr_bank_id,.lane_wr_word_addr,.lane_wr_data,.lane_wr_be,
        .bank_wr_ready,.bank_wr_valid,.bank_wr_addr,.bank_wr_data,.bank_wr_be,
        .lane_wr_accepted,.lane_wr_rejected,.bank_be_merged_mask,.total_bank_writes_issued,.total_merged_writes);
    for(genvar b=0;b<N;++b) begin:g_bank
        // The same acceptance/full-mask boundary as the stock telemetry,
        // without pretending this focused fixture instantiates SRAM or ECC.
        assign commit_valid[b]=!reset && bank_wr_valid[b] && bank_wr_ready[b] && (&bank_wr_be[b]);
    end
    VX_tmem_full_write_origin_reduce #(.BANKS(N),.LANES(L)) dut(
        .reset,.commit_valid,.lane_accepted(lane_wr_accepted),.lane_bank(lane_wr_bank_id),
        .lane_byte_enable(lane_wr_be),.lane_stock_owner(stock_owner),.lane_owner_token(token),
        .owner_valid,.owner_token,.owner_conflict);

    task automatic need(input logic pass,input string why);
        checks++;
        if(pass!==1'b1) $fatal(1,"%s",why);
    endtask
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    initial begin
        reset=1;lane_wr_valid=0;bank_wr_ready='1;
        lane_wr_bank_id={5'd2,5'd2,5'd2};lane_wr_word_addr={10'd37,10'd37,10'd37};
        lane_wr_data={64'hfeed_0123_eeee_9999,64'hcafe_00ff_0000_0000,64'h0000_0000_55aa_6040};
        lane_wr_be={8'd0,8'hf0,8'h0f};token={8'h91,8'h2c,8'h2c};stock_owner=3'b011;
        tick();reset=0;lane_wr_valid=3'b111;#1;
        need(lane_wr_accepted==3'b111 && lane_wr_rejected==0 && bank_be_merged_mask==32'h4,"real merge including zero-mask acceptance");
        need(bank_wr_addr[2]==37 && bank_wr_data[2]==64'hcafe_00ff_55aa_6040 && bank_wr_be[2]==8'hff,"real merged bytes and address");
        need(owner_valid==32'h4 && owner_token[2]==8'h2c && owner_conflict==0,"same-tag contributing writers certify actual bank commit");
        need(bank_wr_addr[31:3]=='0 && bank_wr_addr[1:0]=='0 && bank_wr_data[31:3]=='0 && bank_wr_data[1:0]=='0
            && owner_token[31:3]=='0 && owner_token[1:0]=='0,"unselected banks have no write data or proof");
        tick();
        need(total_bank_writes_issued==1 && total_merged_writes==1,"stock xbar real acceptance counted once");
        token[1]=8'ha1;#1;
        need(owner_valid==0 && owner_conflict==32'h4 && commit_valid==32'h4,
            "mixed accepted identity must not certify, but real merge still writes");
        token[1]=8'h2c; lane_wr_be[2]=8'hff;#1;
        need(lane_wr_accepted==3'b011 && lane_wr_rejected==3'b100 && owner_valid==32'h4 &&
            owner_token[2]==8'h2c,"rejected competing full writer cannot enter actual origin");
        bank_wr_ready[2]=0;#1;
        need(lane_wr_accepted==0 && commit_valid==0 && owner_valid==0 && owner_conflict==0,"stalled offer is not a real commit");
        bank_wr_ready[2]=1;lane_wr_valid=3'b001;#1;
        need(lane_wr_accepted==3'b001 && bank_wr_be[2]==8'h0f && commit_valid==0 && owner_valid==0,
            "partial write is outside full-write authority");
        $display("P232_FULL_WRITE_ORIGIN_XBAR_PASS checks=%0d",checks);
        $finish;
    end
endmodule
