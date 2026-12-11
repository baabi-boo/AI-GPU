// SPDX-License-Identifier: Apache-2.0
module tb_tmem_tagged_stock_commit;
    import VX_tmem_pkg::*;
    logic clk=0,reset,alloc_valid,st_req_valid,st_ack_ready,tmem_ld_valid,ld_rsp_ready;
    logic [TMEM_TAG_W-1:0] st_req_tag,ld_tag;
    logic [TMEM_ROW_W-1:0] st_req_row_base,ld_row;
    logic [TMEM_COL_W-1:0] ld_col;
    logic [7:0][63:0] st_req_data;
    wire alloc_ready,st_req_ready,st_ack_valid,tmem_ld_ready,ld_rsp_valid;
    wire [TMEM_TAG_W-1:0] st_ack_tag,ld_rsp_tag;
    wire [4:0] st_ack_warp_id,ld_rsp_warp_id;
    tmem_alloc_rsp_t alloc_rsp;
    tmem_status_e st_ack_status,ld_rsp_status;
    wire [7:0][63:0] ld_rsp_data;
    wire [7:0] ld_rsp_lane_mask;
    wire ld_rsp_last,ld_rsp_ecc_ce,ld_rsp_ecc_ue,deadlock_fault_out,bounds_fault_out;
    wire [TMEM_NUM_BANKS-1:0] full_write_commit_valid,full_write_origin_valid,full_write_origin_conflict;
    wire [TMEM_NUM_BANKS-1:0][TMEM_BANK_ADDR_W-1:0] full_write_commit_addr;
    wire [TMEM_NUM_BANKS-1:0][63:0] full_write_commit_data;
    wire [TMEM_NUM_BANKS-1:0][TMEM_TAG_W+4:0] full_write_origin_token;
    int cycles=0,checks=0,bank_writes=0;
    logic watch_store;
    logic [7:0] writes;
    localparam logic [TMEM_ROW_W-1:0] ROW=TMEM_ROW_W'(3);
    localparam logic [TMEM_BANK_ADDR_W-1:0] WORD=TMEM_BANK_ADDR_W'(24);
    p233_stock_tmem_fixture dut(.*);

    task automatic ck(input logic pass,input string failure);
        ++checks;
        if(pass!==1'b1) $fatal(1,"P233 cycle %0d: %s",cycles,failure);
    endtask
    task automatic tick;
        #1;
        if(!reset) begin
            ck(cycles<300&&!deadlock_fault_out&&!bounds_fault_out,"unexpected stock condition");
            ck(full_write_origin_valid===full_write_commit_valid && full_write_origin_conflict==='0,
               "unowned or conflicting bank write");
            for(int b=0;b<TMEM_NUM_BANKS;++b) begin
                if(full_write_commit_valid[b]) begin
                    ck(watch_store&&b<8&&full_write_commit_addr[b]==WORD,"out-of-scope bank or word");
                    ck(!writes[3'(b)]&&full_write_commit_data[b]==st_req_data[3'(b)]
                       &&full_write_origin_token[b]=={5'd2,st_req_tag},"orphan or stale commit token");
                    writes[3'(b)]=1;
                    ++bank_writes;
                end else ck(full_write_origin_token[b]==0,"ghost owner outside commit edge");
            end
        end
        clk=1;#1;clk=0;#1;++cycles;
    endtask
    task automatic run_store(input logic [7:0] tag);
        writes=0;watch_store=1;st_req_tag=tag;st_req_valid=1;#1;
        while(!st_req_ready) tick();
        tick();st_req_valid=0;#1;
        while(!st_ack_valid) tick();
        ck(st_ack_tag==tag&&st_ack_warp_id==2&&st_ack_status==TMEM_STATUS_OK,"wrong native ST acknowledgment");
        tick();watch_store=0;
        ck(writes==8'hff,"missing full-bank write");
    endtask
    initial begin
        reset=1;alloc_valid=0;st_req_valid=0;st_ack_ready=1;tmem_ld_valid=0;ld_rsp_ready=1;
        st_req_tag=0;st_req_row_base=ROW;ld_row=ROW;ld_tag=8'hb5;ld_col=0;
        writes=0;watch_store=0;
        for(int j=0;j<8;++j) st_req_data[j]=64'hb2100f227efab519^64'(j);
        tick();reset=0;alloc_valid=1;#1;
        while(!alloc_ready) tick();
        tick();alloc_valid=0;#1;
        while(!alloc_rsp.valid) tick();
        ck(alloc_rsp.status==TMEM_STATUS_OK&&alloc_rsp.region_id==1
           &&alloc_rsp.col_offset==0&&alloc_rsp.num_columns==64&&alloc_rsp.buf_b_col_offset==0,"allocation did not pay");
        tick();
        run_store(8'h22);
        run_store(8'ha3);
        tmem_ld_valid=1;#1;
        while(!tmem_ld_ready) tick();
        tick();tmem_ld_valid=0;#1;
        while(!ld_rsp_valid) tick();
        ck(ld_rsp_status==TMEM_STATUS_OK&&ld_rsp_tag==ld_tag&&ld_rsp_warp_id==2&&ld_rsp_last
           && !ld_rsp_ecc_ce&&!ld_rsp_ecc_ue&&ld_rsp_lane_mask=='1&&ld_rsp_data==st_req_data,
           "stock SRAM readback differs");
        tick();
        ck(bank_writes==16,"duplicate or missing native writes");
        $display("P233_STOCK_TAGGED_COMMIT_PASS checks=%0d stocks=2 bank_writes=%0d",checks,bank_writes);
        $finish;
    end
endmodule
