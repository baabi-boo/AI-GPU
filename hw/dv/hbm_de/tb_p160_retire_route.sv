// SPDX-License-Identifier: Apache-2.0
module tb_p160_retire_route
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
;
    logic clk;
    initial begin clk=0; forever #2 clk=~clk; end
    logic reset, independent_fault, import_paid_ok, import_published, write_retired;
    logic [31:0] import_paid_epoch, import_published_epoch;
    logic [TMEM_TAG_W-1:0] import_paid_tag;
    wire result_store_route, result_load_route, route_protocol_fault;
    wire [31:0] bound_import_epoch;
    wire [TMEM_TAG_W-1:0] bound_import_tag;
    logic [1:0] owner_st_valid, owner_ack_ready, owner_ld_valid, owner_ld_rsp_ready;
    wire [1:0] owner_st_ready, owner_ack_valid, owner_ld_ready, owner_ld_rsp_valid;
    tile_store_t owner_st[2], st;
    tile_store_ack_t owner_ack[2], ack;
    tile_full_commit_t owner_commit[2], commit;
    tile_commit_origin_t commit_origin;
    tile_commit_origin_t import_commit_origin;
    tile_load_t owner_ld[2], ld;
    tile_load_rsp_t owner_ld_rsp[2], ld_rsp;
    wire st_valid, ack_ready, ld_valid, ld_rsp_ready;
    logic st_ready, ack_valid, ld_ready, ld_rsp_valid;
    int unsigned checks=0;
    wire terminal_take=1'b0;
    wire [31:0] terminal_epoch=32'b0;
    wire terminal_ready;
    wire unused_terminal_ready=&{1'b0,terminal_ready};
    VX_dxa_v2_tmem_kpair_retire_route dut (.*);

    task automatic require(bit ok,string why);
        ++checks;
        if (!ok) $fatal(1,"%s",why);
    endtask
    task automatic step;
        @(posedge clk); @(negedge clk);
    endtask
    task automatic clear;
        reset=1; independent_fault=0; import_paid_ok=0; import_published=0; write_retired=0;
        import_paid_tag=8'hd7; import_paid_epoch=32'h251; import_published_epoch=32'h251;
        owner_st_valid=0; owner_ack_ready=0; owner_st='{default:'0}; ack='0; commit='0;
        commit_origin='0;
        st_ready=0; ack_valid=0; owner_ld_valid=0; owner_ld_rsp_ready=0; owner_ld='{default:'0};
        ld_rsp='0; ld_rsp_valid=0; ld_ready=0;
        step();
        require({st_valid,ack_ready,ld_valid,ld_rsp_ready,result_store_route,result_load_route,
                 route_protocol_fault,bound_import_tag,bound_import_epoch,import_commit_origin}=='0,"reset isolate");
        reset=0;
        step();
    endtask
    task automatic see_store(input int unsigned route);
        logic [1:0] mask;
        #1;
        mask=2'b01 << route;
        require(st_valid && st==owner_st[route],"selected exact store descriptor");
        require(owner_st_ready==(st_ready?mask:2'b00),"store READY leaks route");
        require(ack_ready==owner_ack_ready[route],"real ACK pay owner");
        require(owner_ack_valid==(ack_valid?mask:2'b00),"ACK VALID crosses route");
        for(int i=0;i<2;++i) begin
            require(owner_commit[i]==(i==route?commit:'0),"commit evidence crosses route");
            require(owner_ack[i]==((i==route&&ack_valid)?ack:'0),"ACK fields cross route");
        end
    endtask
    task automatic see_load(input int unsigned route);
        logic [1:0] mask;
        #1;
        mask=2'b01 << route;
        require(ld_valid && ld==owner_ld[route],"selected exact load descriptor");
        require(owner_ld_ready==(ld_ready?mask:2'b00),"load READY leaks route");
        require(ld_rsp_ready==owner_ld_rsp_ready[route],"real LD response pay owner");
        require(owner_ld_rsp_valid==(ld_rsp_valid?mask:2'b00),"LD response VALID crosses route");
        for(int i=0;i<2;++i)
            require(owner_ld_rsp[i]==((i==route&&ld_rsp_valid)?ld_rsp:'0),"LD contents cross route");
    endtask

    initial begin
        clear();
        owner_st[0].tag=8'hd7; owner_st[0].row_base=TMEM_ROW_W'(3);
        owner_st[0].data[0]=64'h3132_3334_aabb_ccdd; owner_st[0].byte_en='1; owner_st[0].last=1;
        owner_st[1].tag=8'h97; owner_st[1].row_base=TMEM_ROW_W'(4);
        owner_st[1].data[0]=64'h0108_aade_ff88_1100; owner_st[1].last=1;
        owner_st_valid=2'b11;
        see_store(0); step();
        st_ready=1;
        see_store(0); step();
        owner_st_valid=2'b10;
        ack_valid=1; ack.tag=8'hd7; ack.warp_id=2; ack.status=TMEM_STATUS_OK; owner_ack_ready=2'b01;
        commit.valid=1; commit.addr[0]=TMEM_BANK_ADDR_W'(24); commit.data[0]=64'h3132_3334_aabb_ccdd;
        commit_origin.valid=1; commit_origin.token[0]={5'd2, 8'hd7};
        #1;
        require(owner_ack_valid==2'b01 && ack_ready && owner_commit[0]==commit && owner_commit[1]=='0
                && import_commit_origin === commit_origin, "original lower ACK and origin isolated");
        step();
        ack_valid=0; commit='0; commit_origin='0;
        owner_st[0].tag=8'h57; owner_st[0].row_base=TMEM_ROW_W'(6);
        owner_st_valid=2'b11;
        see_store(0); step();
        owner_st_valid=2'b10;
        ack_valid=1; ack.tag=8'h57;
        commit.valid=2; commit.addr[1]=TMEM_BANK_ADDR_W'(48); commit.data[1]=64'he55;
        commit_origin.valid=2; commit_origin.token[1]={5'd2, 8'h57};
        #1;
        require(owner_ack_valid==2'b01 && ack_ready && owner_commit[0]==commit && owner_commit[1]=='0
                && import_commit_origin === commit_origin, "original upper ACK and origin isolated");
        step();
        commit_origin='0;
        commit='0; // Keep an old raw ACK head while testing the quiet-edge grant predicate.
        import_paid_ok=1; step(); import_paid_ok=0; import_published=1;
        step();
        require(!result_store_route && !st_valid && !result_load_route && !route_protocol_fault,
                "raw ACK prevented phase change");
        ack_valid=0; st_ready=0;
        step();
        require(result_store_route && !result_load_route && bound_import_tag==8'hd7 &&
                bound_import_epoch==32'h251,"exact paid import grants only store route");
        see_store(1); step();
        st_ready=1;
        see_store(1); step();
        owner_st_valid=0;
        ack_valid=1; ack.tag=8'h97; owner_ack_ready=2'b10;
        commit.valid=4; commit.addr[2]=TMEM_BANK_ADDR_W'(32); commit.data[2]=64'hb00;
        commit_origin.valid=4; commit_origin.token[2]={5'd2, 8'h97};
        #1;
        require(owner_ack_valid==2'b10 && ack_ready && owner_commit[0]=='0 && owner_commit[1]==commit
                && import_commit_origin === '0, "result owner raw commit is not import provenance");
        step();
        ack_valid=0; commit='0; commit_origin='0;
        owner_ld[0].tag=8'hb2; owner_ld[0].row=TMEM_ROW_W'(3);
        owner_ld[1].tag=8'h32; owner_ld[1].row=TMEM_ROW_W'(4);
        owner_ld_valid=2'b11; ld_ready=1;
        see_load(0); step();
        owner_ld[0].tag=8'hf2; owner_ld[0].row=TMEM_ROW_W'(6);
        see_load(0); step();
        owner_ld_valid=2'b10; ld_rsp_valid=1; ld_rsp.tag=8'hf2;
        ld_rsp.warp_id=2; ld_rsp.status=TMEM_STATUS_OK; ld_rsp.lane_mask=8'hff;
        ld_rsp.last=1; owner_ld_rsp_ready=2'b00;
        write_retired=1;
        step();
        require(!result_load_route && !ld_valid && owner_ld_rsp_valid==2'b01 && !ld_rsp_ready,
                "unpaid old load head prevents readback handover");
        owner_ld_rsp_ready=2'b01; step();
        ld_rsp_valid=0; ld_ready=0; step();
        require(result_load_route && result_store_route,"paid result store and quiet LD grant output route");
        see_load(1); step();
        // Late external failure does not retract this held route or command.
        independent_fault=1; import_published=0;
        see_load(1); step();
        require(route_protocol_fault && result_load_route && result_store_route,"late fault preserves earned phases");
        ld_ready=1; see_load(1); step();
        owner_ld_valid=0; ld_rsp_valid=1; ld_rsp.tag=8'h32; owner_ld_rsp_ready=2'b10;
        #1;
        require(ld_rsp_ready && owner_ld_rsp_valid==2'b10 && owner_ld_rsp[1]==ld_rsp &&
                owner_ld_rsp[0]=='0,"real owed output read response drains after fault");
        step();
        ld_rsp_valid=0;

        clear();
        import_published=1; step();
        require(route_protocol_fault && !result_store_route && !result_load_route,
                "unearned publication rejected");
        import_published=0; step();
        require(route_protocol_fault,"fault sticky despite withdrawn unearned publication");
        clear();
        import_paid_ok=1; step(); import_paid_ok=0;
        import_published_epoch=32'h252; import_published=1; step();
        require(route_protocol_fault && !result_store_route,"old epoch cannot grant result store");
        clear();
        write_retired=1; step();
        require(route_protocol_fault && !result_load_route,"unowned write receipt cannot grant result load");
        $display("PASS p160_retire_route checks=%0d",checks);
        $finish;
    end
endmodule
