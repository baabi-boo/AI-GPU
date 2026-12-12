// SPDX-License-Identifier: Apache-2.0
module tb_second_cold_import_route;
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
    logic clk, reset, first_terminal_closed, second_lease_confirmed, independent_fault;
    logic first_load_valid, stock_load_rsp_valid;
    wire second_route_live, protocol_fault;
    logic [1:0] owner_st_valid, owner_ack_ready;
    wire [1:0] owner_st_ready, owner_ack_valid;
    tile_store_t owner_store [2];
    tile_store_ack_t owner_ack [2];
    tile_full_commit_t owner_commit [2];
    tile_commit_origin_t owner_origin [2];
    wire stock_st_valid, stock_ack_ready;
    logic stock_st_ready, stock_ack_valid;
    tile_store_t stock_store;
    tile_store_ack_t stock_ack;
    tile_full_commit_t stock_commit;
    tile_commit_origin_t stock_origin;
    logic [1:0][1:0] owner_guard_req_valid, owner_guard_rsp_ready;
    wire [1:0][1:0] owner_guard_req_ready, owner_guard_rsp_valid;
    logic [1:0][1:0][1:0] owner_guard_req_op;
    logic [1:0][1:0][24:0] owner_guard_req_beat;
    logic [1:0][1:0][7:0] owner_guard_req_tag;
    logic [1:0][1:0][511:0] owner_guard_req_data;
    logic [1:0][1:0][63:0] owner_guard_req_strobe;
    wire [1:0][1:0][1:0] owner_guard_rsp_op;
    wire [1:0][1:0][7:0] owner_guard_rsp_tag;
    wire [1:0][1:0][511:0] owner_guard_rsp_data;
    wire [1:0][1:0] owner_guard_rsp_corrected, owner_guard_rsp_error;
    wire [1:0] guard_req_valid, guard_rsp_ready;
    logic [1:0] guard_req_ready, guard_rsp_valid;
    wire [1:0][1:0] guard_req_op;
    wire [1:0][24:0] guard_req_beat;
    wire [1:0][7:0] guard_req_tag;
    wire [1:0][511:0] guard_req_data;
    wire [1:0][63:0] guard_req_strobe;
    logic [1:0][1:0] guard_rsp_op;
    logic [1:0][7:0] guard_rsp_tag;
    logic [1:0][511:0] guard_rsp_data;
    logic [1:0] guard_rsp_corrected, guard_rsp_error;
    int checks;
    VX_dxa_v2_second_cold_import_route dut (.second_lease_retire_take(1'b0), .*);

    task automatic step;
        #1; clk=1; #1; clk=0; #1;
    endtask

    task automatic ck(input logic matched, input string why);
        checks++;
        if (matched !== 1'b1) $fatal(1, "%s", why);
    endtask

    task automatic fresh;
        clk=0; reset=1; first_terminal_closed=0; second_lease_confirmed=0; independent_fault=0;
        first_load_valid=0; stock_load_rsp_valid=0;
        owner_st_valid=0; owner_ack_ready=2'b01; owner_store='{default:'0};
        stock_st_ready=0; stock_ack_valid=0; stock_ack='0; stock_commit='0; stock_origin='0;
        owner_guard_req_valid=0; owner_guard_rsp_ready=0; owner_guard_req_op=0; owner_guard_req_beat=0;
        owner_guard_req_tag=0; owner_guard_req_data=0; owner_guard_req_strobe=0;
        guard_req_ready=0; guard_rsp_valid=0; guard_rsp_op=0; guard_rsp_tag=0; guard_rsp_data=0;
        guard_rsp_corrected=0; guard_rsp_error=0;
        step();
        ck({second_route_live, protocol_fault, stock_st_valid, guard_req_valid, owner_ack_valid} === '0,
           "reset must isolate both owners");
        reset=0;
    endtask

    initial begin
        checks=0;
        fresh();
        owner_store[0].tag=8'h31; owner_st_valid=2'b01;
        owner_guard_req_valid[0]=2'b01;
        owner_guard_req_tag[0][0]=8'hd0;
        owner_guard_req_beat[0][0]=25'd9;
        owner_guard_req_strobe[0][0]='1;
        owner_guard_req_data[0][0]=512'h1234;
        owner_guard_req_op[0][0]=2'd1;
        guard_req_ready=2'b11;
        #1;
        ck(stock_st_valid && stock_store==owner_store[0] && guard_req_valid==2'b01
           && guard_req_tag[0]==8'hd0 && guard_req_beat[0]==25'd9 && guard_req_op[0]==2'd1
           && guard_req_data[0]==512'h1234 && guard_req_strobe[0]=='1, "first owner keeps exact commands");
        ck(owner_guard_req_ready[1]==0 && !owner_st_ready[1], "early secondary READY isolation");
        first_terminal_closed=1; second_lease_confirmed=1;
        step();
        ck(!second_route_live, "held first ST precludes route switch");
        stock_st_ready=1; step();
        owner_st_valid=0; owner_guard_req_valid=0;
        stock_ack_valid=1; stock_ack.tag=8'h31;
        stock_commit.valid[0]=1; stock_origin.valid[0]=1; stock_origin.token[0]=13'h431;
        guard_rsp_valid=2'b10; guard_rsp_tag[1]=8'hd1; guard_rsp_op[1]=2'd2;
        guard_rsp_corrected=2'b10; guard_rsp_data[1]=512'h5678;
        first_load_valid=1;
        step();
        ck(!second_route_live && owner_ack_valid==2'b01 && stock_ack_ready
           && owner_origin[0]==stock_origin && owner_commit[0]==stock_commit && owner_commit[1]=='0
           && owner_guard_rsp_valid[0]==2'b10 && owner_guard_rsp_valid[1]==0, "owed first responses stay attached");
        ck(owner_ack[0].tag==8'h31 && owner_guard_rsp_tag[0][1]==8'hd1
           && owner_guard_rsp_op[0][1]==2'd2 && owner_guard_rsp_corrected[0][1]
           && owner_guard_rsp_data[0][1]==512'h5678 && owner_guard_rsp_error[0]==0,
           "first response identity/data untouched");
        ck({owner_guard_rsp_op[1],owner_guard_rsp_tag[1],owner_guard_rsp_data[1],
            owner_guard_rsp_corrected[1]} === '0, "non-owning guard response payload masked");
        stock_ack_valid=0; stock_commit='0; stock_origin='0; guard_rsp_valid=0;
        first_load_valid=0; stock_load_rsp_valid=1; step();
        ck(!second_route_live, "old stock LD response precludes handover");
        stock_load_rsp_valid=0; step();
        ck(!second_route_live, "single quiet cycle does not yet grant");
        step();
        ck(second_route_live && !protocol_fault && owner_guard_req_ready[0]==0, "retired route hands over once");
        owner_st_valid=2'b10; owner_store[1].tag=8'h22;
        owner_guard_req_valid[1]=2'b10; owner_guard_req_tag[1][1]=8'hc1;
        #1;
        ck(stock_st_valid && stock_store==owner_store[1] && guard_req_valid==2'b10
           && guard_req_tag[1]==8'hc1 && !owner_st_ready[0] && guard_req_op[1]==0
           && guard_req_beat[1]==0 && guard_req_data[1]==0 && guard_req_strobe[1]==0,
           "second owner gets native ports");
        step();
        owner_st_valid=0; owner_guard_req_valid=0; owner_ack_ready=2'b10; owner_guard_rsp_ready[1]=2'b10;
        stock_ack_valid=1; stock_ack.tag=8'h22; stock_commit.valid[2]=1; stock_origin.valid[2]=1;
        stock_origin.token[2]=13'h422; guard_rsp_valid=2'b10; guard_rsp_error=2'b10;
        second_lease_confirmed=0; step();
        ck(second_route_live && protocol_fault && owner_ack_valid==2'b10 && stock_ack_ready
           && owner_commit[0]=='0 && owner_origin[0]=='0 && owner_origin[1]==stock_origin
           && owner_guard_rsp_valid[0]==0 && owner_guard_rsp_error[1][1] && guard_rsp_ready==2'b10,
           "late lease fault does not reassign owed responses");

        fresh();
        owner_st_valid=2'b10; step();
        owner_st_valid=0; first_terminal_closed=1; second_lease_confirmed=1; step(); step();
        ck(!second_route_live && protocol_fault && !stock_st_valid,
           "early second offer cannot age into a route grant");
        $display("P235_SECOND_IMPORT_ROUTE_PASS checks=%0d", checks);
        $finish;
    end
endmodule
