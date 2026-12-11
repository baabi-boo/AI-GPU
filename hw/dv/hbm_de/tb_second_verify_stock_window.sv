// SPDX-License-Identifier: Apache-2.0

// Small native composition: real P242 verifier + production guarded window.
// Prior row/write receipts and the physical memory's return are fixtures;
// unlike the owner-only bench, the native CFG and read statuses come from
// the stock window. This does not replace the full five-client file run.
module tb_second_verify_stock_window;
    logic clk, reset, row_take, write_take, cmd_valid, rsp_ready;
    logic fabric_ready, fabric_valid, fabric_error, fabric_corrected;
    logic [7:0] fabric_tag;
    logic [511:0] fabric_data;
    wire cmd_ready, cfg_valid, cfg_ready, cfg_enable, cfg_allow_read, cfg_allow_write, cfg_rsp_valid, cfg_rsp_ready;
    wire [31:0] cfg_base, cfg_end, rsp_epoch, rsp_prepare_id;
    wire [7:0] cfg_tag,cfg_rsp_tag,read_tag,read_rsp_tag,rsp_desc,rsp_write_tag,rsp_read_tag;
    wire [1:0] cfg_rsp_status,read_op,read_rsp_op,rsp_status;
    wire read_valid,read_ready,read_rsp_valid,read_rsp_ready,read_rsp_error,read_rsp_corrected;
    wire [24:0] read_beat,guard_req_beat;
    wire [511:0] read_rsp_payload,rsp_verified_payload,guard_req_data;
    wire [2:0] read_rsp_status,rsp_read_status;
    wire rsp_valid,rsp_install_paid,rsp_read_paid,rsp_revoke_paid,rsp_read_corrected,owner_fault,window_fault;
    wire [6:0] rsp_verified_bytes;
    wire [63:0] rsp_destination,guard_req_strobe;
    wire guard_req_valid,guard_rsp_ready;
    wire [1:0] guard_req_op;
    wire [7:0] guard_req_tag;
    localparam logic [7:0] OLD_NATIVE=8'h00;
    localparam logic [7:0] SALT=OLD_NATIVE^8'h01;
    localparam logic [511:0] DATA={16{32'h875b291f}};
    wire [7:0] physical_req_tag=guard_req_tag^SALT;
    integer installs,revokes,natives,client_takes,checks;
    VX_dxa_v2_second_guarded_result_verify_owner u_verify (
        .clk,.reset,.independent_fault(window_fault),.lease_live(1'b1),.lease_epoch(32'd13),.lease_prepare_id(32'd81),
        .row_take,.row_epoch(32'd13),.row_prepare_id(32'd81),.row_desc(8'h19),.row_tag(8'h52),
        .row_status(2'b00),.row_ld_paid(1'b1),.row_payload(DATA),
        .write_take,.write_epoch(32'd13),.write_prepare_id(32'd81),.write_desc(8'h19),.write_tag(8'h62),
        .write_destination(64'h340),.write_status(2'b00),.write_paid(1'b1),.write_window_status(3'b000),
        .retired_tag_classes(128'd1),.cmd_valid,.cmd_ready,.cmd_epoch(32'd13),.cmd_prepare_id(32'd81),
        .cmd_desc(8'h19),.cmd_write_tag(8'h62),.cmd_read_tag(8'h55),
        .cfg_valid,.cfg_ready,.cfg_enable,.cfg_allow_read,.cfg_allow_write,.cfg_base,.cfg_end,.cfg_tag,
        .cfg_rsp_valid,.cfg_rsp_ready,.cfg_rsp_tag,.cfg_rsp_status,
        .read_valid,.read_ready,.read_op,.read_beat,.read_tag,.read_rsp_valid,.read_rsp_ready,.read_rsp_op,.read_rsp_tag,
        .read_rsp_payload,.read_rsp_status,.read_rsp_error,.read_rsp_corrected,.rsp_valid,.rsp_ready,
        .rsp_epoch,.rsp_prepare_id,.rsp_desc,.rsp_write_tag,.rsp_read_tag,.rsp_destination,.rsp_status,
        .rsp_install_paid,.rsp_read_paid,.rsp_revoke_paid,.rsp_read_status,.rsp_read_corrected,
        .rsp_verified_bytes,.rsp_verified_payload,.protocol_fault(owner_fault)
    );
    VX_hbm3e_guarded_window_port #(.ADDR_BITS(25),.CLIENT_TAG_BITS(8)) u_window (
        .clk,.reset,.cfg_valid,.cfg_ready,.cfg_enable,.cfg_allow_read,.cfg_allow_write,
        .cfg_window_base(cfg_base),.cfg_window_end(cfg_end),.cfg_tag,.cfg_rsp_valid,.cfg_rsp_ready,.cfg_rsp_tag,.cfg_rsp_status,
        .client_req_valid(read_valid),.client_req_ready(read_ready),.client_req_op(read_op),.client_req_beat(read_beat),
        .client_req_tag(read_tag),.client_req_data(512'b0),.client_req_strobe(64'b0),
        .client_rsp_valid(read_rsp_valid),.client_rsp_ready(read_rsp_ready),.client_rsp_op(read_rsp_op),.client_rsp_tag(read_rsp_tag),
        .client_rsp_data(read_rsp_payload),.client_rsp_status(read_rsp_status),.client_rsp_error(read_rsp_error),.client_rsp_corrected(read_rsp_corrected),
        .guard_req_valid,.guard_req_ready(fabric_ready),.guard_req_op,.guard_req_beat,.guard_req_tag,.guard_req_data,.guard_req_strobe,
        .guard_rsp_valid(fabric_valid),.guard_rsp_ready,.guard_rsp_op(2'd0),.guard_rsp_tag(fabric_tag^SALT),
        .guard_rsp_data(fabric_data),.guard_rsp_corrected(fabric_corrected),.guard_rsp_error(fabric_error),.protocol_fault(window_fault)
    );
    task automatic ck(input logic okay,input string why);
        if (okay!==1'b1) $fatal(1,"stock %0d: %s",checks,why);
        checks++;
    endtask
    task automatic tick;
        #1;
        if (!reset) begin
            if(cfg_valid && cfg_ready) begin
                if(cfg_enable) ck(cfg_allow_read&&!cfg_allow_write&&cfg_base==32'h340&&cfg_end==32'h380,"R-only grant geometry");
                else ck(!cfg_allow_read&&!cfg_allow_write&&cfg_base==0&&cfg_end==0,"revoke has no install permissions");
            end
            if(cfg_rsp_valid && cfg_rsp_ready) begin
                if(cfg_rsp_status==0) begin ck(cfg_rsp_tag==8'h15,"actual native install echo");installs++;end
                else begin ck(cfg_rsp_status==1&&cfg_rsp_tag==8'h75,"actual native revoke echo");revokes++;end
            end
            if(guard_req_valid && fabric_ready) natives++;
            if(read_rsp_valid && read_rsp_ready) client_takes++;
        end
        clk=1;#1;clk=0;#1;
    endtask
    task automatic fresh;
        clk=0;reset=1;row_take=0;write_take=0;cmd_valid=0;rsp_ready=0;fabric_ready=0;fabric_valid=0;
        fabric_error=0;fabric_corrected=0;fabric_data=DATA;fabric_tag=0;installs=0;revokes=0;natives=0;client_takes=0;
        tick();reset=0;#1;
        ck(!cmd_ready&&!cfg_valid&&!guard_req_valid&&!rsp_valid&&!owner_fault&&!window_fault,"reset isolate");
    endtask
    task automatic offer;
        row_take=1;tick();row_take=0;#1;ck(!cmd_ready,"row alone insufficient");
        write_take=1;tick();write_take=0;cmd_valid=1;#1;ck(cmd_ready,"second write receipt qualifies command");
        tick();cmd_valid=0;tick();tick();tick();
        repeat(3) begin
            ck(guard_req_valid&&guard_req_op==0&&guard_req_beat==13&&guard_req_data==0&&guard_req_strobe==0
                &&physical_req_tag[6:0]!=OLD_NATIVE[6:0]&&installs==1&&revokes==0&&natives==0&&!rsp_valid,
                "actual read-only stock request is held on a new physical token");
            tick();
        end
        fabric_tag=physical_req_tag;fabric_ready=1;tick();fabric_ready=0;
        ck(natives==1&&!guard_req_valid&&!rsp_valid,"exactly one accepted physical READ is not yet a result");
    endtask
    task automatic completion(input bit media,input bit corrected,input bit mismatch,input bit stale);
        if(stale) begin
            fabric_valid=1;fabric_tag=OLD_NATIVE;#1;ck(guard_rsp_ready,"foreign old token is diagnosable");
            tick();fabric_valid=0;ck(window_fault&&!read_rsp_valid&&!rsp_valid&&client_takes==0,"old response cannot discharge fresh native debt");
            tick();fabric_tag=SALT;
        end
        fabric_valid=1;fabric_error=media;fabric_corrected=corrected;fabric_data=media?'0:mismatch?(DATA^512'd1):DATA;
        #1;ck(guard_rsp_ready&&!rsp_valid,"actual native response");tick();fabric_valid=0;
        ck(read_rsp_valid&&read_rsp_ready&&read_rsp_tag==8'h55&&read_rsp_status==(stale?6:media?5:0),
            "stock classifies the actual guarded response");
        tick();ck(!rsp_valid&&natives==1&&client_takes==1,"read payment precedes actual revoke");
        tick();ck(!rsp_valid&&revokes==0,"unpaid revoke cannot certify data");
        tick();
        ck(rsp_valid&&rsp_install_paid&&rsp_read_paid&&rsp_revoke_paid&&revokes==1&&installs==1
            &&rsp_epoch==13&&rsp_prepare_id==81&&rsp_desc==8'h19&&rsp_write_tag==8'h62&&rsp_read_tag==8'h55
            &&rsp_destination==64'h340,"exact identity and real lower payments");
        repeat(3) begin
            ck(rsp_status==(stale?3:(media||corrected)?1:mismatch?2:0)
                &&rsp_read_status==(stale?6:media?5:0)&&rsp_read_corrected==corrected
                &&rsp_verified_bytes==((stale||media||corrected||mismatch)?0:64)
                &&rsp_verified_payload===((stale||media||corrected||mismatch)?'0:DATA)
                &&owner_fault==stale,"held receipt and strict result policy");
            tick();
        end
        rsp_ready=1;tick();ck(!rsp_valid&&!cmd_ready&&revokes==1&&natives==1,"single-shot");
    endtask
    initial begin
        checks=0;fresh();offer();completion(0,0,0,0);
        fresh();offer();completion(1,0,0,0);
        fresh();offer();completion(0,1,0,0);
        fresh();offer();completion(0,0,1,0);
        fresh();offer();completion(0,0,0,1);
        $display("P242_SECOND_VERIFY_STOCK_WINDOW_PASS checks=%0d",checks);$finish;
    end
endmodule
