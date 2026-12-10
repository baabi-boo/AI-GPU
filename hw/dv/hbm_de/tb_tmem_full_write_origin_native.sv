// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module tb_tmem_full_write_origin_native;
    import VX_tmem_pkg::*;
    localparam integer L=3,N=TMEM_NUM_BANKS;
    localparam integer B=4;
    logic clk=0,reset,allow_bank,stock_owner,rd_valid;
    logic [7:0] token;
    logic [L-1:0] req_valid,req_ready,grant_valid,lane_accepted,lane_rejected;
    logic [L-1:0][TMEM_BANK_ID_W-1:0] req_bank,grant_bank;
    logic [L-1:0][TMEM_BANK_ADDR_W-1:0] req_addr,grant_addr;
    logic [L-1:0][63:0] req_data,grant_data;
    logic [L-1:0][7:0] req_be,grant_be;
    logic busy,bank_ready,rd_paid,rd_ce,rd_ue;
    logic [TMEM_BANK_ADDR_W-1:0] rd_addr;
    logic [63:0] rd_data;
    logic [N-1:0] physical_ready,bank_valid,commit,owner,conflict;
    logic [N-1:0][TMEM_BANK_ADDR_W-1:0] bank_addr;
    logic [N-1:0][63:0] bank_data;
    logic [N-1:0][7:0] bank_be,owner_token;
    logic [31:0] writes;
    int checks=0;
    assign physical_ready=(allow_bank && bank_ready) ? (32'd1<<B) : '0;
    assign commit=(!reset && bank_valid[B] && physical_ready[B] && (&bank_be[B])) ? (32'd1<<B) : '0;
    VX_tmem_bank_conflict #(.LANES(L),.IS_WRITE(1)) serializer (
        .clk,.reset,.req_valid,.req_ready,.req_bank_id(req_bank),.req_word_addr(req_addr),
        .req_wr_data(req_data),.req_wr_be(req_be),.req_half_sel('0),.bank_ready_mask(physical_ready),
        .grant_valid,.grant_bank_id(grant_bank),.grant_word_addr(grant_addr),.grant_wr_data(grant_data),
        .grant_wr_be(grant_be),`UNUSED_PIN(grant_half_sel),`UNUSED_PIN(grant_lane_idx_valid),
        `UNUSED_PIN(conflict_ways_out),`UNUSED_PIN(conflict_detected_out),.serializer_busy_out(busy),
        `UNUSED_PIN(conflict_cycles_count)
    );
    VX_tmem_wr_xbar #(.LANES(L)) xbar (.clk,.reset,.lane_wr_valid(grant_valid),.lane_wr_bank_id(grant_bank),
        .lane_wr_word_addr(grant_addr),.lane_wr_data(grant_data),.lane_wr_be(grant_be),
        .bank_wr_ready(physical_ready),.bank_wr_valid(bank_valid),.bank_wr_addr(bank_addr),
        .bank_wr_data(bank_data),.bank_wr_be(bank_be),.lane_wr_accepted(lane_accepted),
        .lane_wr_rejected(lane_rejected),`UNUSED_PIN(bank_be_merged_mask),
        .total_bank_writes_issued(writes),`UNUSED_PIN(total_merged_writes)
    );
    VX_tmem_sram_bank #(.BANK_ID(B)) ram (
        .clk,.reset,.bank_pwr_on(1'b1),.rd_a_valid(rd_valid),.rd_a_addr(rd_addr),.rd_a_rsp_valid(rd_paid),
        .rd_a_rsp_data(rd_data),.rd_a_ecc_ce(rd_ce),.rd_a_ecc_ue(rd_ue),`UNUSED_PIN(rd_a_syndrome),
        .rd_b_valid(1'b0),.rd_b_addr('0),`UNUSED_PIN(rd_b_rsp_valid),`UNUSED_PIN(rd_b_rsp_data),
        `UNUSED_PIN(rd_b_ecc_ce),`UNUSED_PIN(rd_b_ecc_ue),`UNUSED_PIN(rd_b_syndrome),
        .wr_valid(bank_valid[B]),.wr_ready(bank_ready),.wr_addr(bank_addr[B]),.wr_data(bank_data[B]),
        .wr_be(bank_be[B]),.ecc_inj_en(1'b0),.ecc_inj_mask('0),.scrub_req_valid(1'b0),
        `UNUSED_PIN(scrub_req_ready),.scrub_req_addr('0),`UNUSED_PIN(scrub_rsp_valid),
        `UNUSED_PIN(scrub_rsp_ce),`UNUSED_PIN(scrub_rsp_ue),`UNUSED_PIN(scrub_rsp_syndrome),
        `UNUSED_PIN(scrub_wb_issued),`UNUSED_PIN(rmw_active),`UNUSED_PIN(rmw_addr),
        `UNUSED_PIN(rmw_merged_data),`UNUSED_PIN(rmw_commit_valid),`UNUSED_PIN(rmw_count_out)
    );
    VX_tmem_full_write_origin #(.BANKS(N),.LANES(L)) dut (
        .clk,.reset,.serializer_busy(busy),.request_valid(req_valid),.request_ready(req_ready),
        .request_owner_valid(stock_owner),.request_owner_token(token),.grant_valid,
        .crossbar_lane_accepted(lane_accepted),.grant_bank,.grant_byte_enable(grant_be),
        .full_write_commit_valid(commit),.commit_owner_valid(owner),
        .commit_owner_token(owner_token),.commit_owner_conflict(conflict)
    );
    task automatic need(input logic ok,input string why);
        checks++;
        if(ok!==1'b1) $fatal(1,"%s",why);
    endtask
    task automatic tick;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic read_word(input logic [9:0] a,input logic [63:0] expected);
        rd_addr=a;rd_valid=1;tick();rd_valid=0;
        for(int sample=0; sample<8 && !rd_paid; ++sample) tick();
        need(rd_paid && !rd_ce && !rd_ue && rd_data==expected,"bank readback must prove actual earlier physical data");
        tick();
    endtask
    initial begin
        reset=1;allow_bank=1;req_valid=0;rd_valid=0;rd_addr=0;
        req_bank={5'd4,5'd4,5'd4};req_addr={10'd70,10'd52,10'd51};
        req_data={64'heec0,64'h91c0,64'h70ab};req_be='1;
        stock_owner=1;token=8'h22;
        tick();reset=0;req_valid=3'b011;#1;
        need(commit==32'h10 && owner==32'h10 && conflict==0 && bank_valid==32'h10
            && lane_accepted==3'b001 && lane_rejected==0 && bank_addr[B]==51 && owner_token[B]==8'h22,
            "fresh native stock write owns physical word");
        need(bank_addr[31:5]=='0 && bank_addr[3:0]=='0 && bank_data[31:5]=='0 && bank_data[3:0]=='0 &&
            owner_token[31:5]=='0 && owner_token[3:0]=='0,"no spurious write or authority on inactive banks");
        tick();allow_bank=0;
        req_valid=3'b100;stock_owner=0;token=8'ha3;
        req_addr[1]=10'd201;req_data[1]=64'hdead;#1;
        need(req_ready==0 && busy && commit==0 && owner==0,"no valid witness while real bank grant blocked");
        tick();allow_bank=1;#1;
        need(busy && req_ready==0 && commit==32'h10 && owner==32'h10 && lane_accepted==3'b010
            && bank_addr[B]==52 && bank_data[B]==64'h91c0 && owner_token[B]==8'h22 && conflict==0,
            "buffered physical write keeps old data and old owner token");
        tick();
        need(commit==32'h10 && !busy && lane_accepted==3'b100 && bank_addr[B]==70
            && owner==0 && conflict==32'h10,"real non-stock bank write has no inherited stock authority");
        tick();req_valid=0;#1;
        need(commit==0 && writes==3 && owner==0 && conflict==0,"three real bank writes without fabricated authority");
        read_word(10'd51,64'h70ab);read_word(10'd52,64'h91c0);read_word(10'd70,64'heec0);
        $display("P232_FULL_WRITE_ORIGIN_NATIVE_PASS checks=%0d",checks);
        $finish;
    end
endmodule
