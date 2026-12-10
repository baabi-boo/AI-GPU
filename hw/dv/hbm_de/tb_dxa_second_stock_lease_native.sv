// SPDX-License-Identifier: Apache-2.0
// Actual stock lease and allocator; the two boot/job lifecycle events
// are focused stimuli, not a claim of a second mounted cold job.
module tb_dxa_second_stock_lease_native;
    import VX_tmem_pkg::*;
    logic clk=0, reset, prepare_valid, prepare_rsp_ready, rsp_ready, backend_quiet;
    logic import_take, compute_take, result_valid, result_ready;
    logic second_boot_paid;
    logic [31:0] prepare_id;
    localparam logic [31:0] FRESH_BOOT=32'h34aa;
    wire second_prepare_ready,second_prepare_valid,second_lease_confirmed,second_fault;
    wire [31:0] confirmed_prepare_id,confirmed_boot_id;
    logic [7:0] seen_desc;
    localparam logic [31:0] ID=32'h7a10, EPOCH=32'h34a9;
    localparam logic [7:0] DESC=8'h93;
    wire setup_scope_open, prepare_ready, stock_prepare_ready, prepare_rsp_valid;
    wire [31:0] prepare_rsp_id;
    wire [1:0] prepare_rsp_status, prepare_rsp_stock_seen;
    tmem_status_e prepare_rsp_alloc_status,prepare_rsp_query_status;
    wire alloc_live, lease_fault;
    wire stock_valid, stock_ready, stock_query_valid;
    wire [2:0] stock_op;
    tmem_alloc_req_t stock_req;
    tmem_alloc_rsp_t stock_rsp;
    tmem_region_entry_t stock_query;
    tmem_region_entry_t [TMEM_MAX_REGIONS-1:0] regions;
    wire [TMEM_NUM_ALLOC_UNITS-1:0] bitmap;
    wire [4:0] occupied, peak, active;
    wire [31:0] alloc_count, error_count, free_count;
    wire unused_allocator_perf= &{1'b0,peak,active,error_count};
    wire lower_valid, lower_ready, lower_drained, lower_rsp_valid, lower_rsp_ready;
    wire [31:0] lower_id, lower_epoch, lower_rsp_id;
    wire [1:0] lower_rsp_status, lower_rsp_stock_seen;
    wire rsp_valid, protocol_fault;
    wire [31:0] rsp_id,rsp_epoch;
    wire [7:0] rsp_desc;
    wire [1:0] rsp_status,rsp_stock_seen;
    int checks=0,query_takes;
    assign prepare_ready=setup_scope_open ? stock_prepare_ready : second_prepare_ready;
    // Observe the stock owner's own dependent diagnostic after the edge;
    // the stock owner itself already checks live bad setup admission.
    logic stock_fault_q;
    always_ff @(posedge clk)
        if (reset) stock_fault_q <= 1'b0;
        else stock_fault_q <= stock_fault_q || lease_fault;
    VX_dxa_v2_second_stock_lease_authority u_second (
        .clk,.reset,.independent_fault(protocol_fault || stock_fault_q),
        .first_close_paid(rsp_valid && rsp_ready && rsp_status==0 && rsp_stock_seen==3),.first_close_id(rsp_id),
        .second_boot_paid,.second_boot_id(FRESH_BOOT),.prepare_valid(prepare_valid && !setup_scope_open),.prepare_id,
        .prepare_ready(second_prepare_ready),.stock_prepare_valid(second_prepare_valid),
        .stock_prepare_ready,.stock_allocation_live(alloc_live),
        .stock_prepare_rsp_paid(prepare_rsp_valid && prepare_rsp_ready && !setup_scope_open),
        .stock_prepare_rsp_id(prepare_rsp_id),.stock_prepare_rsp_status(prepare_rsp_status),
        .stock_prepare_rsp_seen(prepare_rsp_stock_seen),
        .second_lease_confirmed,.confirmed_prepare_id,.confirmed_boot_id,.protocol_fault(second_fault)
    );

    VX_dxa_v2_paid_result_lease_retire observer (
        .clk,.reset,.independent_fault(1'b0),.backend_quiet,.setup_scope_open,
        .setup_take(prepare_rsp_valid && prepare_rsp_ready && setup_scope_open),.setup_id(prepare_rsp_id),
        .setup_status(prepare_rsp_status),.setup_stock_seen(prepare_rsp_stock_seen),
        .import_take,.import_epoch(EPOCH),.compute_take,.compute_epoch(EPOCH),.compute_desc(DESC),
        .result_take(result_valid && result_ready),.result_epoch(EPOCH),.result_desc(seen_desc),
        .lower_valid,.lower_ready,.lower_id,.lower_epoch,.lower_drained,
        .lower_rsp_valid,.lower_rsp_ready,.lower_rsp_id,.lower_rsp_status,.lower_rsp_stock_seen,
        .rsp_valid,.rsp_ready,.rsp_id,.rsp_epoch,.rsp_desc,.rsp_status,.rsp_stock_seen,.protocol_fault
    );
    VX_dxa_v2_tmem_kpair_lease #(.ENABLE_RELEASE(1'b1)) stock_lease (
        .clk,.reset,.independent_fault(1'b0),.prepare_valid((prepare_valid && setup_scope_open) || second_prepare_valid),
        .prepare_ready(stock_prepare_ready),.prepare_id,.prepare_rsp_valid,.prepare_rsp_ready,
        .prepare_rsp_id,.prepare_rsp_status,.prepare_rsp_stock_seen,.prepare_rsp_alloc_status,.prepare_rsp_query_status,
        .allocation_live(alloc_live),.lease_protocol_fault(lease_fault),.stock_alloc_valid(stock_valid),
        .stock_alloc_ready(stock_ready),.stock_alloc_op(stock_op),.stock_alloc_req(stock_req),
        .stock_alloc_rsp(stock_rsp),.stock_query_valid,.stock_query_entry(stock_query),
        .retire_valid(lower_valid),.retire_ready(lower_ready),.retire_id(lower_id),.retire_drained(lower_drained),
        .retire_rsp_valid(lower_rsp_valid),.retire_rsp_ready(lower_rsp_ready),.retire_rsp_id(lower_rsp_id),
        .retire_rsp_status(lower_rsp_status),.retire_rsp_stock_seen(lower_rsp_stock_seen)
    );
    VX_tmem_allocator allocator (
        .clk,.reset,.req_valid(stock_valid),.req_ready(stock_ready),.req_op(stock_op),
        .auto_place_en(1'b0),.buddy_align_en(1'b0),.strict_owner_chk(1'b1),.alloc_req(stock_req),.alloc_rsp(stock_rsp),
        .query_valid(stock_query_valid),.query_entry_out(stock_query),.region_table_out(regions),.granule_bitmap_out(bitmap),
        .occupied_granules_out(occupied),.peak_granules_out(peak),.active_regions_out(active),
        .alloc_ok_count_out(alloc_count),.alloc_err_count_out(error_count),.dealloc_count_out(free_count)
    );
    always @(posedge clk)
        if(reset) query_takes<=0;
        else if(stock_valid && stock_ready && stock_op==2) query_takes<=query_takes+1;

    task automatic tick;
        #2;clk=1;#2;clk=0;#2;
    endtask
    task automatic check(input logic ok,input string label);
        checks++;
        if(ok!==1'b1) $fatal(1,"%s free=%0d query=%0d fault=%b",label,free_count,query_takes,protocol_fault);
    endtask
    task automatic start;
        int budget;
        reset=1;
        {prepare_valid,prepare_rsp_ready,rsp_ready,backend_quiet,import_take,compute_take,result_valid,result_ready,prepare_id,seen_desc,second_boot_paid}='0;
        tick();reset=0;tick();prepare_valid=1;prepare_id=ID;#1;
        check(prepare_ready,"prepare disabled in fresh job");
        tick();prepare_valid=0;budget=0;
        while(!prepare_rsp_valid && budget<30) begin tick();budget++; end
        check(prepare_rsp_valid && prepare_rsp_stock_seen==3 && prepare_rsp_alloc_status==TMEM_STATUS_OK &&
              prepare_rsp_query_status==TMEM_STATUS_OK && alloc_count==1 && regions[1].allocated,
              "actual allocator did not prepare");
        prepare_rsp_ready=1;tick();prepare_rsp_ready=0;#1;
        check(alloc_live && !setup_scope_open && !lease_fault,"real setup payment did not bind scope");
        import_take=1;tick();import_take=0;
        compute_take=1;tick();compute_take=0;#1;
    endtask
    initial begin
        int budget;
        start();
        result_valid=1;result_ready=1;seen_desc=DESC;backend_quiet=1;
        tick();result_valid=0;result_ready=0;
        budget=0;
        while(!rsp_valid && budget<30) begin tick();budget++; end
        check(rsp_valid && rsp_id==ID && rsp_epoch==EPOCH && rsp_desc==DESC
            && rsp_status==0 && rsp_stock_seen==3 && free_count==1 && query_takes==2
            && !lower_valid && lower_epoch==0 && !alloc_live && regions=='0 && bitmap==0 && occupied==0 && !lease_fault && !protocol_fault,
            "exact old result retire needs real paid free and empty query");
        prepare_valid=1;prepare_id=ID+1;
        repeat(5) begin
            tick();
            check(!prepare_ready && !second_prepare_valid && !second_lease_confirmed
                && alloc_count==1,"held old retire opened second allocation");
        end
        rsp_ready=1; tick(); rsp_ready=0;
        repeat(5) begin
            tick();
            check(!prepare_ready && !second_prepare_valid && !second_lease_confirmed
                && alloc_count==1,"paid old retire without paid boot opened allocation");
        end
        second_boot_paid=1; #1;
        check(!prepare_ready && !second_prepare_valid,"second boot payment not yet registered");
        tick();second_boot_paid=0;prepare_id=ID;#1;
        check(!prepare_ready && !second_prepare_valid && !alloc_live,"old cookie reopened allocation");
        prepare_id=ID+1;#1;
        check(prepare_ready && second_prepare_valid && !alloc_live,"fresh exact stock setup not admitted");
        tick();prepare_valid=0;
        budget=0;
        while(!prepare_rsp_valid && budget<30) begin tick();budget++; end
        repeat(7) begin
            check(prepare_rsp_valid && prepare_rsp_id==ID+1 && prepare_rsp_status==0
                && prepare_rsp_stock_seen==3 && prepare_rsp_alloc_status==TMEM_STATUS_OK
                && prepare_rsp_query_status==TMEM_STATUS_OK && alloc_count==2 && query_takes==3
                && free_count==1 && !alloc_live && !second_lease_confirmed,
                "held real second setup proof paid early or lost the stock evidence");
            tick();
        end
        prepare_rsp_ready=1;tick();prepare_rsp_ready=0;
        check(alloc_live && !prepare_rsp_valid && !second_lease_confirmed,"new stock proof did not pay");
        tick();
        check(second_lease_confirmed && confirmed_prepare_id==ID+1 && confirmed_boot_id==FRESH_BOOT
            && alloc_live && regions[1].allocated && bitmap==3 && occupied==2
            && alloc_count==2 && query_takes==3 && free_count==1 && !protocol_fault && !lease_fault && !second_fault,
            "fresh stock allocation disagrees with real allocator and boot scope");
        prepare_valid=1;prepare_id=ID+2;tick();
        check(!prepare_ready && !second_prepare_valid && alloc_count==2 && second_lease_confirmed,
              "second scope granted a third allocation");
        $display("P231_SECOND_STOCK_LEASE_NATIVE_PASS checks=%0d allocated=2 paid_frees=1 paid_queries=3",checks);
        $finish;
    end
endmodule
