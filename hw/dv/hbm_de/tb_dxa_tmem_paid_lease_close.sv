// SPDX-License-Identifier: Apache-2.0
module tb_dxa_tmem_paid_lease_close #(
    parameter bit REGISTER_RETIRE_REQUEST_DIAGNOSTIC = 1'b0
);
    import VX_tmem_pkg::*;
    logic clk=0, reset, independent_fault, prepare_valid, prepare_rsp_ready;
    logic retire_valid, retire_drained, retire_rsp_ready, allow_stock, hide_empty_query;
    logic [31:0] prepare_id, retire_id;
    wire prepare_ready, prepare_rsp_valid, allocation_live, lease_protocol_fault;
    wire retire_ready, retire_rsp_valid;
    wire [31:0] prepare_rsp_id, retire_rsp_id;
    wire [1:0] prepare_rsp_status, prepare_rsp_stock_seen, retire_rsp_status, retire_rsp_stock_seen;
    tmem_status_e prepare_rsp_alloc_status,prepare_rsp_query_status;
    wire stock_alloc_valid, stock_alloc_ready, stock_query_valid, allocator_ready, allocator_query_valid;
    wire [2:0] stock_alloc_op;
    tmem_alloc_req_t stock_alloc_req;
    tmem_alloc_rsp_t stock_alloc_rsp;
    tmem_region_entry_t stock_query_entry;
    tmem_region_entry_t [TMEM_MAX_REGIONS-1:0] stock_regions;
    wire [TMEM_NUM_ALLOC_UNITS-1:0] stock_bitmap;
    wire [4:0] occupied, peak, active;
    wire [31:0] alloc_count, error_count, free_count;
    wire unused_peak = &{1'b0,peak};

    VX_dxa_v2_tmem_kpair_lease #(
        .ENABLE_RELEASE(1'b1),
        .REGISTER_RETIRE_REQUEST_DIAGNOSTIC(REGISTER_RETIRE_REQUEST_DIAGNOSTIC)
    ) dut (.*);
    assign stock_alloc_ready=allocator_ready && allow_stock;
    assign stock_query_valid=allocator_query_valid && !hide_empty_query;
    VX_tmem_allocator allocator(
        .clk,.reset,.req_valid(stock_alloc_valid && allow_stock),.req_ready(allocator_ready),
        .req_op(stock_alloc_op),.auto_place_en(1'b0),.buddy_align_en(1'b0),.strict_owner_chk(1'b1),
        .alloc_req(stock_alloc_req),.alloc_rsp(stock_alloc_rsp),
        .query_valid(allocator_query_valid),.query_entry_out(stock_query_entry),
        .region_table_out(stock_regions),.granule_bitmap_out(stock_bitmap),
        .occupied_granules_out(occupied),.peak_granules_out(peak),.active_regions_out(active),
        .alloc_ok_count_out(alloc_count),.alloc_err_count_out(error_count),.dealloc_count_out(free_count)
    );

    int checks=0, actual_queries, actual_frees;
    always @(posedge clk) begin
        if(reset) begin actual_queries<=0;actual_frees<=0;end
        else if(stock_alloc_valid && stock_alloc_ready) begin
            if(stock_alloc_op==2) actual_queries<=actual_queries+1;
            if(stock_alloc_op==1) begin
                if(!stock_alloc_req.is_dealloc || stock_alloc_req.region_id!=1 || stock_alloc_req.owner_warp!=2)
                    $fatal(1,"deallocation did not use the booked stock region");
                actual_frees<=actual_frees+1;
            end
        end
    end
    task automatic tick;
        #2;clk=1;#2;clk=0;#2;
    endtask
    task automatic check(input logic ok,input string text);
        checks++;
        if(ok!==1'b1) $fatal(1,"%s fault=%b bitmap=%h queries=%0d free=%0d",text,lease_protocol_fault,
                            stock_bitmap,actual_queries,free_count);
    endtask
    task automatic prepare_one(input logic [31:0] id);
        int count;
        prepare_id=id;prepare_valid=1;#1;
        check(prepare_ready && !allocation_live,"new setup not admitted from clean absence");
        tick();prepare_valid=0;count=0;
        while(!prepare_rsp_valid && count<40) begin tick();count++; end
        check(prepare_rsp_valid && prepare_rsp_id==id && prepare_rsp_status==0 && prepare_rsp_stock_seen==2'b11 &&
              prepare_rsp_alloc_status==TMEM_STATUS_OK && prepare_rsp_query_status==TMEM_STATUS_OK &&
              stock_regions[1].allocated && stock_bitmap==3 && occupied==2 && active==1 && !allocation_live,
              "physical lease incorrectly made live before confirmed setup payment");
        repeat(4) begin tick();check(prepare_rsp_valid && !allocation_live,"held setup authorization changed"); end
        prepare_rsp_ready=1;tick();prepare_rsp_ready=0;
        check(allocation_live && !prepare_rsp_valid && !lease_protocol_fault,"stock allocation did not become usable");
    endtask

    // Drive only the actual stock lease's independent fault input. The
    // allocator replies below are untouched and are sampled after real takes.
    task automatic retire_at_fault(input int phase);
        logic [31:0] id;
        logic [1:0] mask;
        id=32'h1000 + 32'(phase);
        mask=(phase==0) ? 2'b00 : ((phase==1) ? 2'b01 : 2'b11);
        reset=1; independent_fault=0; allow_stock=1; hide_empty_query=0;
        retire_valid=0; retire_drained=0; retire_rsp_ready=0;
        prepare_valid=0; prepare_rsp_ready=0;prepare_id=0;
        tick(); reset=0; tick();
        prepare_one(id);
        retire_id=id; retire_drained=1; retire_valid=1; #1;
        check(retire_ready && allocation_live && free_count==0 && actual_queries==1,
              "fault control did not enter from an authentic owned lease");
        tick(); retire_valid=0; retire_drained=0;
        check(!allocation_live && !retire_rsp_valid && actual_frees==0,
              "lower booking was incorrectly reported as a physical empty lease");
        if(phase>0) begin
            #1;
            check(stock_alloc_valid && stock_alloc_ready && stock_alloc_op==1,
                  "expected exact native DEALLOC acceptance");
            tick();
            check(actual_frees==1 && free_count==1 && stock_alloc_rsp.valid &&
                  stock_alloc_rsp.status==TMEM_STATUS_OK && !stock_query_valid &&
                  stock_regions=='0 && stock_bitmap==0 && occupied==0 && active==0,
                  "allocator DEALLOC did not return genuine zero physical state");
        end
        if(phase>1) begin
            tick(); #1;
            check(stock_alloc_valid && stock_alloc_ready && stock_alloc_op==2 && !retire_rsp_valid,
                  "empty QUERY must have a separate actual acceptance");
            tick();
            check(actual_queries==2 && stock_alloc_rsp.valid &&
                  stock_alloc_rsp.status==TMEM_STATUS_NOT_ALLOCED && stock_query_valid &&
                  stock_query_entry=='0 && stock_regions=='0 && stock_bitmap==0 && occupied==0 && active==0,
                  "actual registered empty QUERY reply missing or modified");
        end
        independent_fault=1; #1;
        check(lease_protocol_fault && !prepare_ready, "lower fault did not occur before typed response");
        tick(); independent_fault=0;
        check(retire_rsp_valid && retire_rsp_id==id && retire_rsp_status==2'd3 &&
              retire_rsp_stock_seen==mask && lease_protocol_fault && !allocation_live && !prepare_ready &&
              actual_queries==(phase==2 ? 2 : 1) && actual_frees==(phase==0 ? 0 : 1),
              "lower typed failure confused unissued work, free-only and fresh empty QUERY");
        check((phase==0 && stock_bitmap==3 && active==1 && occupied==2 &&
               stock_regions[1].allocated) ||
              (phase!=0 && stock_regions=='0 && stock_bitmap==0 && active==0 && occupied==0),
              "physical state was inferred from the fault or typed close");
        prepare_valid=1; prepare_id=id+1;
        repeat(3) begin tick();
            check(retire_rsp_valid && retire_rsp_id==id && retire_rsp_status==2'd3 &&
                  retire_rsp_stock_seen==mask && !prepare_ready && !stock_alloc_valid,
                  "held lower protocol terminal moved or reopened native work");
        end
        retire_rsp_ready=1; #1;
        check(retire_rsp_valid && retire_rsp_id==id, "exact lower debt cannot be paid");
        tick(); retire_rsp_ready=0;
        repeat(2) begin tick();
            check(!retire_rsp_valid && lease_protocol_fault && !prepare_ready &&
                  !allocation_live && !stock_alloc_valid &&
                  actual_queries==(phase==2 ? 2 : 1) && actual_frees==(phase==0 ? 0 : 1),
                  "paid diagnostic opened reuse or issued another stock operation");
        end
        prepare_valid=0;
    endtask

    initial begin
        reset=1;independent_fault=0;prepare_valid=0;prepare_rsp_ready=0;prepare_id=0;
        retire_valid=0;retire_id=0;retire_drained=0;retire_rsp_ready=0;allow_stock=1;hide_empty_query=0;
        tick();reset=0;tick();
        prepare_one(32'h0123);
        check(alloc_count==1 && actual_queries==1 && error_count==0,"first allocation counters");

        retire_id=32'h0123;retire_valid=1;
        repeat(4) begin
            tick();
            check(!retire_ready && allocation_live && actual_frees==0 && free_count==0 && !lease_protocol_fault,
                  "premature close crossed unsatisfied drain");
        end
        retire_drained=1;allow_stock=0;#1;
        check(retire_ready,"exact old ID could not accept the drained close");
        tick();retire_valid=0;retire_drained=0;
        repeat(4) begin tick();
            check(!allocation_live && stock_alloc_valid && stock_alloc_op==1 &&
                  stock_alloc_req.is_dealloc && stock_alloc_req.region_id==1 && actual_frees==0,
                  "held stock free was lost or a younger request opened"); end
        allow_stock=1;tick();
        repeat(4) tick();
        check(retire_rsp_valid && retire_rsp_id==32'h0123 && retire_rsp_status==0 &&
              retire_rsp_stock_seen==2'b11 && free_count==1 && actual_frees==1 && actual_queries==2 &&
              stock_regions=='0 && stock_bitmap==0 && occupied==0 && active==0 && !lease_protocol_fault,
              "close did not wait for actual DEALLOC then empty QUERY");
        prepare_id=32'h0456;prepare_valid=1;
        repeat(4) begin tick();
            check(!prepare_ready && retire_rsp_valid && retire_rsp_id==32'h0123 && stock_bitmap==0,
                  "held closure lost old identity or permitted a second allocation"); end
        retire_rsp_ready=1;tick();retire_rsp_ready=0;prepare_valid=0;
        check(prepare_ready && !retire_rsp_valid && !allocation_live,"paid close did not reopen only the ready surface");
        prepare_id=32'h0123;#1;
        check(!prepare_ready && !lease_protocol_fault,"clean close allowed the prior ID to be reused");
        prepare_one(32'h0456);
        check(alloc_count==2 && actual_queries==3 && free_count==1 && error_count==0,
              "second independent actual allocation was not observed");

        retire_id=32'h0123;retire_valid=1;retire_drained=1;
        repeat(3) begin tick();
            check(!retire_ready && lease_protocol_fault && allocation_live && stock_bitmap==3 &&
                  actual_frees==1 && free_count==1,"stale first ID freed the new generation"); end
        reset=1;retire_valid=0;retire_drained=0;tick();reset=0;tick();
        prepare_one(32'h789);
        retire_valid=1;retire_id=32'h789;retire_drained=1;hide_empty_query=1;#1;
        check(retire_ready,"diagnostic setup did not admit its exact independent close");
        tick();retire_valid=0;retire_drained=0;
        repeat(7) tick();
        check(retire_rsp_valid && retire_rsp_id==32'h789 && retire_rsp_status==3 &&
              retire_rsp_stock_seen==2'b01 && free_count==1 && actual_queries==2 && stock_bitmap==0 &&
              lease_protocol_fault,"hidden empty QUERY credited a clean close");
        retire_rsp_ready=1;tick();retire_rsp_ready=0;hide_empty_query=0;
        prepare_id=32'h790;#1;
        check(!prepare_ready && !allocation_live && lease_protocol_fault,"uncertified close opened another allocation");
        $display("P226_PAID_TMEM_LEASE_CLOSE_PASS checks=%0d cases=4",checks);
        for(int phase=0;phase<3;phase++) retire_at_fault(phase);
        $display("P245_ACTUAL_STOCK_LOWER_FAULT_DRAIN_PASS checks=%0d masks=00,01,11",checks-45);
        begin : selected_retire_diagnostic
            int start_checks;
            start_checks=checks;
        reset=1; retire_valid=0; retire_drained=0; prepare_valid=0; retire_rsp_ready=0;
        independent_fault=0; tick(); reset=0; tick();
        prepare_one(32'h2400);
        retire_valid=1; retire_drained=1; retire_id=32'h23ff; #1;
        check(!retire_ready && allocation_live && !retire_rsp_valid &&
              stock_bitmap==3 && !stock_alloc_valid && free_count==0,
              "malformed input crossed immediate lower admission in a diagnostic profile");
        check(lease_protocol_fault==!REGISTER_RETIRE_REQUEST_DIAGNOSTIC,
              "retirement diagnostic did not obey its selected presentation edge");
        tick(); retire_valid=0; retire_drained=0; #1;
        check(lease_protocol_fault && allocation_live && !retire_rsp_valid &&
              stock_bitmap==3 && !stock_alloc_valid && free_count==0,
              "retirement input fault was not latched or changed physical ownership");
        retire_valid=1;retire_drained=1;retire_id=32'h2400; #1;
        check(!retire_ready && lease_protocol_fault && allocation_live,
              "a subsequent correct cookie bypassed the sticky diagnostic");
        tick();
        check(free_count==0 && actual_frees==0 && actual_queries==1 && stock_bitmap==3,
              "rejected requests drove an actual additional stock transaction");
        $display("P245_STOCK_REQUEST_DIAGNOSTIC_PASS registered=%0d checks=%0d",
                 REGISTER_RETIRE_REQUEST_DIAGNOSTIC,checks-start_checks);
        end
        $finish;
    end
endmodule
