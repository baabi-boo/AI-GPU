// SPDX-License-Identifier: Apache-2.0
// Actual optional stock lease owner and allocator. Upstream cold takes
// are test stimuli, not a mount of the product computation or PHY.
module tb_dxa_paid_result_lease_stock;
    import VX_tmem_pkg::*;
    logic clk=0, reset, prepare_valid, prepare_rsp_ready, rsp_ready, backend_quiet;
    logic import_take, compute_take, result_valid, result_ready;
    logic [31:0] prepare_id;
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
    assign prepare_ready=setup_scope_open && stock_prepare_ready;

    VX_dxa_v2_paid_result_lease_retire observer (
        .clk,.reset,.independent_fault(1'b0),.backend_quiet,.setup_scope_open,
        .setup_take(prepare_rsp_valid && prepare_rsp_ready),.setup_id(prepare_rsp_id),
        .setup_status(prepare_rsp_status),.setup_stock_seen(prepare_rsp_stock_seen),
        .import_take,.import_epoch(EPOCH),.compute_take,.compute_epoch(EPOCH),.compute_desc(DESC),
        .result_take(result_valid && result_ready),.result_epoch(EPOCH),.result_desc(seen_desc),
        .lower_valid,.lower_ready,.lower_id,.lower_epoch,.lower_drained,
        .lower_rsp_valid,.lower_rsp_ready,.lower_rsp_id,.lower_rsp_status,.lower_rsp_stock_seen,
        .rsp_valid,.rsp_ready,.rsp_id,.rsp_epoch,.rsp_desc,.rsp_status,.rsp_stock_seen,.protocol_fault
    );
    VX_dxa_v2_tmem_kpair_lease #(.ENABLE_RELEASE(1'b1)) stock_lease (
        .clk,.reset,.independent_fault(1'b0),.prepare_valid(prepare_valid && setup_scope_open),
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
        {prepare_valid,prepare_rsp_ready,rsp_ready,backend_quiet,import_take,compute_take,result_valid,result_ready,prepare_id,seen_desc}='0;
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
        start();
        result_valid=1;seen_desc=DESC;backend_quiet=1;
        repeat(9) begin tick();
            check(!lower_valid && lower_epoch==0 && !rsp_valid && free_count==0 && bitmap==3,
                  "held result offer released actual stock memory"); end
        backend_quiet=0;result_ready=1;tick();result_valid=0;result_ready=0;#1;
        repeat(3) begin tick();check(!lower_valid && alloc_live && free_count==0,"no drain but stock close started");end
        backend_quiet=1;repeat(9) tick();
        check(rsp_valid && rsp_id==ID && rsp_epoch==EPOCH && rsp_desc==DESC && rsp_status==0 &&
              rsp_stock_seen==3 && free_count==1 && query_takes==2 && !alloc_live &&
              regions=='0 && bitmap==0 && occupied==0 && !protocol_fault && !lease_fault,
              "typed close not backed by paid real stock or exact original result");
        prepare_valid=1;prepare_id=ID+1;
        repeat(4) begin tick();check(rsp_valid && !prepare_ready && alloc_count==1,"held final close reopened job"); end
        rsp_ready=1;tick();rsp_ready=0;
        check(!rsp_valid && !prepare_ready && alloc_count==1 && !lease_fault,"old one-shot job reopened after close");

        start();backend_quiet=1;result_ready=1;result_valid=1;seen_desc=DESC^8'h80;
        tick();result_valid=0;#1;
        repeat(8) begin tick();check(protocol_fault && !lower_valid && !rsp_valid && alloc_live && bitmap==3 &&
                                     free_count==0 && query_takes==1,"unrelated result changed actual stock allocation");end
        $display("P227_PAID_RESULT_STOCK_RETIRE_PASS checks=%0d cases=2",checks);
        $finish;
    end
endmodule
