// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module tb_tmem_kpair_lease_stock;
    import VX_tmem_pkg::*;
    logic clk=0, reset=1, independent_fault=0;
    logic prepare_valid=0, prepare_rsp_ready=0;
    logic [31:0] prepare_id=32'h1e2a0bea;
    wire prepare_ready, prepare_rsp_valid, allocation_live, lease_protocol_fault;
    wire [31:0] prepare_rsp_id;
    wire [1:0] prepare_rsp_status, prepare_rsp_stock_seen;
    wire tmem_status_e prepare_rsp_alloc_status, prepare_rsp_query_status;

    logic allow=0, peer_mode=0, peer_valid=0, hide_query=0;
    wire stock_alloc_valid, stock_alloc_ready, stock_query_valid;
    wire [2:0] stock_alloc_op;
    wire tmem_alloc_req_t stock_alloc_req;
    tmem_alloc_rsp_t stock_alloc_rsp, raw_rsp;
    tmem_region_entry_t stock_query_entry, raw_entry;
    wire raw_valid, raw_ready, raw_query_valid;
    tmem_alloc_req_t raw_req;
    wire [2:0] raw_op;

    assign raw_valid = peer_mode ? peer_valid : (allow && stock_alloc_valid);
    assign raw_op = peer_mode ? 3'd0 : stock_alloc_op;
    assign raw_req = peer_mode ? '{
        is_dealloc:1'b0, region_id:TMEM_REGION_ID_W'(2), col_offset:'0,
        num_columns:10'd64, num_rows:8'd32, swizzle:TMEM_SWIZZLE_NONE,
        double_buf_en:1'b0, owner_warp:5'd3
    } : stock_alloc_req;
    assign stock_alloc_ready = !peer_mode && allow && raw_ready;
    assign stock_alloc_rsp = peer_mode ? '0 : raw_rsp;
    assign stock_query_valid = !peer_mode && raw_query_valid && !hide_query;
    assign stock_query_entry = raw_entry;

    VX_tmem_allocator u_stock (
        .clk, .reset, .req_valid(raw_valid), .req_ready(raw_ready), .req_op(raw_op),
        .auto_place_en(1'b0), .buddy_align_en(1'b0), .strict_owner_chk(1'b1),
        .alloc_req(raw_req), .alloc_rsp(raw_rsp), .query_valid(raw_query_valid),
        .query_entry_out(raw_entry), `UNUSED_PIN(region_table_out), `UNUSED_PIN(granule_bitmap_out),
        `UNUSED_PIN(occupied_granules_out), `UNUSED_PIN(peak_granules_out),
        `UNUSED_PIN(active_regions_out), `UNUSED_PIN(alloc_ok_count_out),
        `UNUSED_PIN(alloc_err_count_out), `UNUSED_PIN(dealloc_count_out)
    );
    wire retire_valid=1'b0,retire_drained=1'b0,retire_rsp_ready=1'b0;
    wire [31:0] retire_id=32'b0;
    wire retire_ready,retire_rsp_valid;
    wire [31:0] retire_rsp_id;
    wire [1:0] retire_rsp_status,retire_rsp_stock_seen;
    wire unused_release = &{1'b0,retire_ready,retire_rsp_valid,retire_rsp_id,retire_rsp_status,retire_rsp_stock_seen};
    VX_dxa_v2_tmem_kpair_lease dut (.*);

    int checks=0, cases=0, stock_takes=0, query_takes=0;
    task automatic check(input bit ok,input string message);
        checks++;
        if(!ok) $fatal(1,"%s",message);
    endtask
    task automatic tick;
        #1;
        if(!reset && raw_valid && raw_ready && !peer_mode) begin
            stock_takes++;
            if(raw_op==2) query_takes++;
        end
        clk=1; #1; clk=0; #1;
    endtask
    task automatic clean;
        cases++;
        reset=1; independent_fault=0; prepare_valid=0; prepare_rsp_ready=0;
        prepare_id=32'h1e2a0bea;
        peer_mode=0; peer_valid=0; hide_query=0; allow=0;
        stock_takes=0; query_takes=0;
        tick(); reset=0; tick();
        check(!allocation_live && !prepare_rsp_valid && !lease_protocol_fault,
              "a reset alone installed a lease");
    endtask
    task automatic book;
        prepare_valid=1; #1;
        check(prepare_ready && !stock_alloc_valid,"prepare did not own a new registered allocation");
        tick();
        prepare_valid=0;
        repeat(3) begin
            check(stock_alloc_valid && stock_alloc_op==0 && stock_alloc_req.region_id==1
                  && !allocation_live && !raw_rsp.valid,"ALLOC offer was withdrawn or invented");
            tick();
        end
        allow=1; tick(); allow=0;
        check(raw_rsp.valid && !raw_query_valid && !prepare_rsp_valid && !allocation_live,
              "did not observe the unbackpressured registered ALLOC receipt");
    endtask
    task automatic start_query;
        check(raw_rsp.status==TMEM_STATUS_OK,"expected genuine stock ALLOC success");
        tick();
        repeat(3) begin
            check(stock_alloc_valid && stock_alloc_op==2 && stock_alloc_req.num_rows==32
                  && !prepare_rsp_valid && !allocation_live,"accepted a lease without owned QUERY");
            tick();
        end
        allow=1; tick(); allow=0;
        check(raw_rsp.valid && raw_query_valid && raw_entry.allocated && raw_entry.owner_warp==2
              && raw_entry.granule_mask==3 && !prepare_rsp_valid && !allocation_live,
              "did not observe true exact QUERY entry");
        tick();
    endtask
    task automatic healthy_receipt;
        check(prepare_rsp_valid && prepare_rsp_id==32'h1e2a0bea && !allocation_live &&
              prepare_rsp_status==0 && prepare_rsp_stock_seen==2'b11 &&
              prepare_rsp_alloc_status==TMEM_STATUS_OK && prepare_rsp_query_status==TMEM_STATUS_OK,
              "healthy setup receipt lost typed ownership or became an early lease");
    endtask
    task automatic pay;
        prepare_rsp_ready=1; tick(); prepare_rsp_ready=0;
    endtask

    initial begin
        clean(); book(); start_query();
        repeat(4) begin healthy_receipt(); tick(); end
        check(stock_takes==2 && query_takes==1 && !lease_protocol_fault,"wrong paid stock operation count");
        pay();
        check(allocation_live && !prepare_rsp_valid && !prepare_ready,"pay did not install sole lease");
        prepare_valid=1;
        repeat(3) begin
            tick(); check(allocation_live && !prepare_ready && !stock_alloc_valid &&
                         stock_takes==2,"second prepare disturbed earned lease");
        end
        independent_fault=1; tick();
        check(lease_protocol_fault && allocation_live && !stock_alloc_valid,
              "a late diagnostic reclaimed or reused the earned lease");

        clean(); book(); hide_query=1; start_query();
        check(prepare_rsp_valid && prepare_rsp_status==3 && prepare_rsp_stock_seen==2'b01 &&
              lease_protocol_fault,"hidden real QUERY was credited without the owned evidence");
        pay(); check(!allocation_live && !prepare_ready,"hidden QUERY minted a lease");

        clean(); peer_mode=1; peer_valid=1; tick(); peer_valid=0;
        check(raw_rsp.valid && raw_rsp.status==TMEM_STATUS_OK && raw_rsp.region_id==2,
              "peer test did not genuinely occupy the target columns");
        tick(); peer_mode=0;
        book();
        check(raw_rsp.status==TMEM_STATUS_OVERLAP,"actual stock rejection was not overlap");
        tick();
        check(prepare_rsp_valid && prepare_rsp_status==1 && prepare_rsp_stock_seen==2'b01 &&
              prepare_rsp_alloc_status==TMEM_STATUS_OVERLAP && query_takes==0 &&
              !lease_protocol_fault,"owned alloc denial fabricated a query or fault");
        pay(); check(!allocation_live && stock_takes==1,"denied prepare minted a lease or retried");

        clean(); book(); start_query(); healthy_receipt();
        independent_fault=1;
        repeat(2) begin tick(); healthy_receipt(); end
        pay(); check(lease_protocol_fault && !allocation_live && !prepare_rsp_valid,
                     "a late fault rewrote the held receipt or minted a lease");

        clean(); prepare_valid=1; tick(); prepare_valid=0;
        independent_fault=1; allow=1; tick();
        check(prepare_rsp_valid && prepare_rsp_status==3 && prepare_rsp_stock_seen==0 &&
              lease_protocol_fault && stock_takes==0,"pre-offer fault escaped to real stock");
        pay(); check(!allocation_live,"pre-offer fault minted a lease");

        clean(); prepare_valid=1; tick(); prepare_valid=0; tick();
        independent_fault=1; tick();
        check(stock_alloc_valid && stock_alloc_op==0 && stock_takes==0,
              "late fault withdrew a sampled lower offer");
        allow=1; tick(); allow=0;
        check(raw_rsp.valid && raw_rsp.status==TMEM_STATUS_OK,
              "sampled lower offer did not retire on the real stock allocator");
        tick();
        check(prepare_rsp_valid && prepare_rsp_status==3 && prepare_rsp_stock_seen==2'b01 &&
              query_takes==0 && stock_takes==1,"late lower drain was erased or issued a new QUERY");
        pay(); check(!allocation_live,"faulted accepted ALLOC minted a lease");

        clean(); prepare_id=0; prepare_valid=1; tick();
        check(lease_protocol_fault && !prepare_rsp_valid && !stock_alloc_valid &&
              !allocation_live && stock_takes==0,"zero setup identity escaped to stock");

        $display("P216_TMEM_KPAIR_LEASE_STOCK_PASS cases=%0d checks=%0d",cases,checks);
        $finish;
    end
endmodule
