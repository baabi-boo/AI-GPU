// SPDX-License-Identifier: Apache-2.0
module tb_second_import_readback_owner;
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
    logic clk, reset, independent_fault, allocation_live, second_import_take, second_published;
    logic [31:0] import_epoch, confirmed_epoch, confirmed_prepare_id;
    logic [1:0] import_status, import_tmem_paid;
    logic [1:0][7:0] import_write_mask;
    logic [127:0] retired_read_tag_classes;
    logic cmd_valid, ld_ready, ld_rsp_valid, rsp_ready;
    wire cmd_ready, ld_valid, ld_rsp_ready, rsp_valid, protocol_fault;
    logic [31:0] cmd_epoch, cmd_prepare_id;
    logic [7:0] cmd_read_tag;
    tile_load_t ld;
    tile_load_rsp_t ld_rsp;
    wire [31:0] rsp_epoch, rsp_prepare_id;
    wire [7:0] rsp_tag;
    wire [1:0] rsp_status, rsp_paid, rsp_corrected;
    wire [1023:0] rsp_rows;
    int checks=0;
    localparam logic [511:0] LOWER = {8{64'h0123456789abcdef}};
    localparam logic [511:0] UPPER = {8{64'h9234785efead1213}};
    VX_dxa_v2_second_import_readback_owner dut (.*);

    task automatic step;
        #1; clk=1; #1; clk=0; #1;
    endtask
    task automatic ck(input logic ok,input string why);
        checks++;
        if (ok!==1'b1) $fatal(1,"%s",why);
    endtask
    task automatic fresh;
        clk=0; reset=1; independent_fault=0; allocation_live=1; second_import_take=0; second_published=0;
        import_epoch=32'h108; confirmed_epoch=32'h108; confirmed_prepare_id=32'h201;
        import_status=0; import_tmem_paid=3; import_write_mask='1; retired_read_tag_classes='0;
        retired_read_tag_classes[7'h72]=1; retired_read_tag_classes[7'h1b]=1;
        cmd_valid=0; ld_ready=0; ld_rsp_valid=0; rsp_ready=0; cmd_epoch=32'h108; cmd_prepare_id=32'h201;
        cmd_read_tag=8'h40; ld_rsp='0; step();
        ck({cmd_ready,ld_valid,rsp_valid,protocol_fault}==='0,"reset must isolate all traffic");
        reset=0;
    endtask
    task automatic receipt;
        second_import_take=1; step(); second_import_take=0; second_published=1;
    endtask
    task automatic command;
        cmd_valid=1; #1; ck(cmd_ready,"paid fresh import and live allocation authorize the command");
        step(); cmd_valid=0;
    endtask
    task automatic offer(input bit upper);
        #1;
        ck(ld_valid && ld.row==(upper ? TMEM_ROW_W'(6) : TMEM_ROW_W'(3))
           && ld.col==0 && ld.tag==(upper ? 8'hc0 : 8'h40),"exact held row request");
    endtask
    task automatic take_ld(input bit upper);
        offer(upper);
        ld_ready=1; step(); ld_ready=0;
        ck(!ld_valid && !rsp_valid,"accepted load records actual debt");
    endtask
    task automatic head(input bit upper, input bit corrected);
        ld_rsp_valid=1;ld_rsp.tag=upper ? 8'hc0 : 8'h40;
        ld_rsp.warp_id=2;ld_rsp.status=TMEM_STATUS_OK;ld_rsp.last=1;ld_rsp.lane_mask='1;
        ld_rsp.ecc_ce=corrected;ld_rsp.ecc_ue=0;ld_rsp.data=upper ? UPPER : LOWER;
    endtask
    task automatic pay;
        #1; ck(ld_rsp_ready,"exact old response accepted only from booked stock load");
        step(); ld_rsp_valid=0; #1;
    endtask

    initial begin
        fresh();
        second_published=1; cmd_valid=1; #1;
        ck(!cmd_ready && !ld_valid,"publication alone cannot authorize readback");
        cmd_valid=0; second_published=0; receipt(); command();
        offer(0); step(); offer(0); take_ld(0);
        head(0,1); pay();
        ck(!rsp_valid,"lower response alone cannot authorize disclosure");
        take_ld(1); head(1,0); pay();
        ck(rsp_valid && rsp_epoch==32'h108 && rsp_prepare_id==32'h201 && rsp_tag==8'h40
           && rsp_status==0 && rsp_paid==3 && rsp_corrected==1 && rsp_rows=={UPPER,LOWER},
           "fresh typed report contains both real row terminals");
        independent_fault=1; step();
        ck(rsp_valid && rsp_rows=={UPPER,LOWER} && rsp_status==0 && protocol_fault,
           "later independent fault cannot mutate held ticket");
        rsp_ready=1; step();
        ck(!rsp_valid && rsp_rows===0 && !cmd_ready,"paid report canonicalizes and cannot reenter");

        fresh(); receipt(); retired_read_tag_classes='0; cmd_read_tag=8'hf2; cmd_valid=1;
        #1; ck(!cmd_ready && !ld_valid,"alias of captured retired tag is rejected after live fields mutate");
        step(); ck(protocol_fault && !rsp_valid,"alias never creates a terminal");

        fresh(); receipt(); command(); take_ld(0);
        head(0,0); ld_rsp.tag=8'h99; #1;
        ck(!ld_rsp_ready,"foreign head cannot pay");
        step(); ld_rsp.tag=8'h40; #1;
        ck(!ld_rsp_ready && protocol_fault,"mutated head cannot age into valid return");
        ld_rsp_valid=0; step();
        head(0,0); pay();
        ck(rsp_valid && rsp_status==2 && rsp_paid==1 && rsp_rows===0 && !ld_valid,
           "real later LD can retire without disclosing a row after fault");

        fresh(); receipt(); command(); take_ld(0);
        head(0,0); ld_rsp.status=TMEM_STATUS_ECC_UE; ld_rsp.ecc_ue=1; pay();
        ck(rsp_valid && rsp_status==1 && rsp_paid==1 && rsp_rows===0 && !protocol_fault && !ld_valid,
           "typed ECC failure is distinct from an unexpected protocol head");

        fresh(); receipt(); command();
        allocation_live=0; #1;
        ck(!ld_valid, "fresh lower offer cannot escape lost allocation");
        step();
        ck(rsp_valid && rsp_status==2 && rsp_paid==0 && rsp_rows===0,"no load debt invented");

        fresh(); receipt(); command(); offer(0); step();
        allocation_live=0; offer(0); // already exposed stalled offer
        take_ld(0); head(0,0); pay();
        ck(rsp_valid && rsp_status==2 && rsp_paid==1 && rsp_rows===0 && !ld_valid,
           "already exposed debt can retire but never authorize data on fault");

        fresh(); receipt(); command(); take_ld(0); head(0,0); pay();
        allocation_live=0; #1;
        ck(!ld_valid, "fresh upper leg cannot escape after lower pay");
        step();
        ck(rsp_valid && rsp_status==2 && rsp_paid==1 && rsp_rows===0,"only actual lower debt is recorded");

        fresh(); import_status=1; import_tmem_paid=0; import_write_mask=0;
        second_import_take=1; step(); second_import_take=0;
        cmd_valid=1; step();
        ck(!protocol_fault && !cmd_ready && !ld_valid && !rsp_valid,
           "typed decode failure creates no readback debt");

        fresh(); import_write_mask=16'hfffe; receipt();
        ck(protocol_fault && !cmd_ready && !ld_valid,"incomplete write receipt cannot open a read");
        $display("P236_SECOND_IMPORT_READBACK_PASS checks=%0d",checks);
        $finish;
    end
endmodule
