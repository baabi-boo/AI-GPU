// SPDX-License-Identifier: Apache-2.0
module tb_tmem_retire_route_paid_four_state
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
;
    logic clk=0, reset=1, import_paid_ok=0, import_published=0;
    logic [31:0] import_paid_epoch=32'h251;
    logic [TMEM_TAG_W-1:0] import_paid_tag=8'hd7;
    tile_store_t owner_st[2];
    tile_load_t owner_ld[2];
    wire result_store_route,result_load_route,route_protocol_fault;
    wire [TMEM_TAG_W-1:0] bound_import_tag;
    wire [31:0] bound_import_epoch;
    wire unused_terminal_ready;
    VX_dxa_v2_tmem_kpair_retire_route dut (
        .commit_origin('0), .import_commit_origin(),
        .terminal_take(1'b0),.terminal_epoch(32'b0),.terminal_ready(unused_terminal_ready),
        .clk,.reset,.independent_fault(1'b0),.import_paid_ok,.import_paid_tag,.import_paid_epoch,
        .import_published,.import_published_epoch(32'h251),.write_retired(1'b0),
        .result_store_route,.result_load_route,.bound_import_tag,.bound_import_epoch,.route_protocol_fault,
        .owner_st_valid(2'b0),.owner_st_ready(),.owner_st,.owner_ack_valid(),
        .owner_ack_ready(2'b0),.owner_ack(),.owner_commit(),
        .st_valid(),.st_ready(1'b0),.st(),.ack_valid(1'b0),.ack_ready(),.ack('0),.commit('0),
        .owner_ld_valid(2'b0),.owner_ld_ready(),.owner_ld,.owner_ld_rsp_valid(),
        .owner_ld_rsp_ready(2'b0),.owner_ld_rsp(),.ld_valid(),.ld_ready(1'b0),.ld(),
        .ld_rsp_valid(1'b0),.ld_rsp_ready(),.ld_rsp('0)
    );
    int checks=0;
    task automatic step;
        #1;clk=1;#1;clk=0;#1;
    endtask
    task automatic verify(input bit ok,input string why);
        checks++;
        if (!ok) $fatal(1,"%s",why);
    endtask
    task automatic clear;
        reset=1; import_paid_ok=0; import_published=0;
        import_paid_epoch=32'h251; import_paid_tag=8'hd7;
        step(); reset=0; step();
        verify({result_store_route,result_load_route,route_protocol_fault,
                bound_import_epoch,bound_import_tag}==='0,"reset did not clear exact route");
    endtask
    task automatic bad_receipt(input logic ok,input logic[31:0] epoch,input logic[TMEM_TAG_W-1:0] tag);
        clear();
        import_paid_ok=ok; import_paid_epoch=epoch; import_paid_tag=tag;
        step();
        verify(route_protocol_fault===1'b1 && bound_import_epoch==='0 && bound_import_tag==='0,
               "unknown paid identity was accepted");
        import_paid_ok=0; step();
        import_paid_epoch=32'h251; import_paid_tag=8'hd7; import_paid_ok=1; step();
        import_paid_ok=0; import_published=1; step();
        verify(route_protocol_fault===1'b1 && !result_store_route && !result_load_route,
               "corrected identity requalified a parked route");
    endtask
    initial begin
        owner_st='{default:'0}; owner_ld='{default:'0};
        bad_receipt(1'b1,32'h2x1,8'hd7); bad_receipt(1'b1,32'h2z1,8'hd7);
        bad_receipt(1'b1,32'h251,8'hdx); bad_receipt(1'b1,32'h251,8'hdz);
        bad_receipt(1'bx,32'h251,8'hd7); bad_receipt(1'bz,32'h251,8'hd7);
        clear();
        // Unknown fields with no original paid head must not be sampled.
        import_paid_epoch='x; import_paid_tag='z; step();
        verify(route_protocol_fault===1'b0 && bound_import_epoch==='0,
               "unknown idle identity spuriously faulted the route");
        import_paid_epoch=32'h251; import_paid_tag=0; import_paid_ok=1; step();
        verify(bound_import_epoch===32'h251 && bound_import_tag==='0 && !route_protocol_fault,
               "valid zero tag was rejected");
        import_paid_ok=0; import_published=1; step();
        verify(result_store_route===1'b1 && !result_load_route && !route_protocol_fault,
               "exact known paid epoch did not grant the result store");
        $display("TMEM_RETIRE_ROUTE_PAID_FOUR_STATE_PASS checks=%0d unknown_receipts=6",checks);
        $finish;
    end
endmodule
