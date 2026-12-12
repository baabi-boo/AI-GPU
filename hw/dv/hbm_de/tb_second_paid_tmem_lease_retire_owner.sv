// SPDX-License-Identifier: Apache-2.0

// Four-state fixtures drive the exact native one-cycle pulse and typed held
// reporting boundaries. There is no hardware SRAM erase or product mount.
module tb_second_paid_tmem_lease_retire_owner;
    import VX_tmem_pkg::*;
    localparam [31:0] OLD_E=32'h1e2a0bea, OLD_ID=32'h15e09031, EPOCH=OLD_E+1, PREP=OLD_ID+1;
    localparam [7:0] DESC=8'h24, INST=8'hb5, WR=8'h62, RD=8'h55, R_CLOSE=RD^8'h20, W_CLOSE=INST^8'h3d;
    localparam [TMEM_REGION_ID_W-1:0] REGION=1;
    localparam tmem_alloc_req_t SETUP_REQ='{
        is_dealloc:0,region_id:REGION,col_offset:0,num_columns:64,num_rows:32,
        swizzle:TMEM_SWIZZLE_NONE,double_buf_en:0,owner_warp:2
    };
    localparam tmem_region_entry_t REGION_SNAPSHOT='{
        allocated:1,active_buf:0,double_buf_en:0,region_id:REGION,col_offset:0,num_columns:64,num_rows:32,
        swizzle:TMEM_SWIZZLE_NONE,owner_warp:2,granule_mask:3
    };
    logic clk,reset,independent_fault,backend_quiet,stock_route_owned,allocation_live,confirmed_lease;
    logic [31:0] confirmed_epoch,confirmed_prepare_id;
    logic first_retire_take,second_boot_take,prepare_cmd_take,prepare_take;
    logic [31:0] first_retire_epoch,first_retire_id,second_boot_epoch,prepare_cmd_id,prepare_id;
    logic [1:0] first_retire_status,first_retire_seen,prepare_status,prepare_seen;
    tmem_status_e prepare_alloc_status,prepare_query_status;
    logic native_stock_take;
    logic [2:0] native_stock_op;
    tmem_alloc_req_t native_stock_req;
    tmem_alloc_rsp_t native_stock_rsp;
    logic native_query_valid;
    tmem_region_entry_t native_query_entry;
    logic auth_take,auth_cfg_paid;
    logic [31:0] auth_epoch,auth_prepare_id;
    logic [7:0] auth_desc,auth_install_tag;
    logic [1:0] auth_status,auth_cfg_status;
    logic c3_revoke_take,c3_enable,c3_allow_read,c3_allow_write;
    logic [1:0] c3_revoke_status;
    logic [7:0] c3_revoke_tag;
    logic [31:0] c3_base,c3_end;
    logic verify_take,verify_install_paid,verify_read_paid,verify_revoke_paid,verify_corrected;
    logic [31:0] verify_epoch,verify_prepare_id;
    logic [7:0] verify_desc,verify_write_tag,verify_read_tag;
    logic [63:0] verify_destination;
    logic [1:0] verify_status;
    logic [2:0] verify_read_status;
    logic [6:0] verify_bytes;
    logic c2_revoke_take,c2_enable,c2_allow_read,c2_allow_write;
    logic [1:0] c2_revoke_status;
    logic [7:0] c2_revoke_tag;
    logic [31:0] c2_base,c2_end;
    logic write_fenced,write_window_closed,write_permission_live,write_close_take,write_close_cfg_paid;
    logic [31:0] write_close_epoch,write_close_prepare_id;
    logic [7:0] write_close_desc,write_close_install_tag,write_close_write_tag,write_close_read_tag,write_close_tag;
    logic [63:0] write_close_base,write_close_end;
    logic [1:0] write_close_status,write_close_cfg_status;
    logic second_host_valid,second_host_ready;
    wire second_host_take=(second_host_valid===1'b1) && (second_host_ready===1'b1);
    logic [31:0] second_host_epoch,second_host_prepare_id;
    logic [7:0] second_host_desc,second_host_install_tag,second_host_write_tag,second_host_read_tag,second_host_close_tag;
    logic [63:0] second_host_destination;
    logic cmd_valid;
    wire cmd_ready;
    logic [31:0] cmd_epoch,cmd_prepare_id;
    logic [7:0] cmd_desc;
    logic [TMEM_REGION_ID_W-1:0] cmd_region;
    logic [4:0] cmd_owner;
    wire lower_valid,lower_drained,lower_rsp_ready;
    logic lower_ready,lower_rsp_valid;
    wire [31:0] lower_id;
    logic [31:0] lower_rsp_id;
    logic [1:0] lower_rsp_status,lower_rsp_seen;
    logic rsp_ready;
    wire rsp_valid,rsp_lower_paid,lease_fenced,raw_empty_proven,reuse_permitted,protocol_fault;
    wire [31:0] rsp_epoch,rsp_prepare_id;
    wire [7:0] rsp_desc;
    wire [TMEM_REGION_ID_W-1:0] rsp_region;
    wire [4:0] rsp_owner;
    wire [1:0] rsp_status,rsp_raw_stock_seen;
    VX_dxa_v2_second_paid_tmem_lease_retire_owner dut(.*);

    int checks=0, cmd_count, lower_count, raw_frees, raw_empty_queries, lower_paid, public_paid;
    task automatic ck(input logic truth,input string proof);
        if(truth!==1'b1) $fatal(1,"P245 %0d: %s",checks,proof);
        checks++;
    endtask
    task automatic tick;
        #1;
        if(reset===1'b0) begin
            if(cmd_valid===1'b1 && cmd_ready) cmd_count++;
            if(lower_valid && lower_ready===1'b1) lower_count++;
            if(lower_rsp_valid===1'b1 && lower_rsp_ready) lower_paid++;
            if(rsp_valid && rsp_ready===1'b1) public_paid++;
            if(lower_count!=0 && native_stock_take===1'b1) begin
                if(native_stock_op==1) raw_frees++;
                if(native_stock_op==2) raw_empty_queries++;
            end
        end
        clk=1;#1;clk=0;#1;
    endtask
    task automatic fresh;
        clk=0;reset=1;independent_fault=0;backend_quiet=1;stock_route_owned=1;allocation_live=0;
        confirmed_lease=0;confirmed_epoch=EPOCH;confirmed_prepare_id=PREP;
        first_retire_take=0;first_retire_epoch=OLD_E;first_retire_id=OLD_ID;first_retire_status=0;first_retire_seen=3;
        second_boot_take=0;second_boot_epoch=EPOCH;prepare_cmd_take=0;prepare_cmd_id=PREP;prepare_take=0;
        prepare_id=PREP;prepare_status=0;prepare_seen=3;prepare_alloc_status=TMEM_STATUS_OK;prepare_query_status=TMEM_STATUS_OK;
        native_stock_take=0;native_stock_op=0;native_stock_req='0;native_stock_rsp='0;native_query_valid=0;native_query_entry='0;
        auth_take=0;auth_epoch=EPOCH;auth_prepare_id=PREP;auth_desc=DESC;auth_install_tag=INST;
        auth_status=0;auth_cfg_status=0;auth_cfg_paid=1;
        c3_revoke_take=0;c3_revoke_status=1;c3_revoke_tag=R_CLOSE;
        {c3_enable,c3_allow_read,c3_allow_write,c3_base,c3_end}='0;
        verify_take=0;verify_epoch=EPOCH;verify_prepare_id=PREP;verify_desc=DESC;verify_write_tag=WR;verify_read_tag=RD;
        verify_destination=64'h340;verify_status=0;verify_read_status=0;verify_corrected=0;verify_bytes=64;
        {verify_install_paid,verify_read_paid,verify_revoke_paid}='1;
        c2_revoke_take=0;c2_revoke_status=1;c2_revoke_tag=W_CLOSE;
        {c2_enable,c2_allow_read,c2_allow_write,c2_base,c2_end}='0;
        write_close_take=0;write_close_epoch=EPOCH;write_close_prepare_id=PREP;write_close_desc=DESC;
        write_close_install_tag=INST;write_close_write_tag=WR;write_close_read_tag=RD;write_close_tag=W_CLOSE;
        write_close_base=64'h340;write_close_end=64'h380;write_close_status=0;write_close_cfg_paid=1;write_close_cfg_status=1;
        write_fenced=0;write_window_closed=0;write_permission_live=1;
        second_host_valid=0;second_host_ready=0;second_host_epoch=EPOCH;second_host_prepare_id=PREP;second_host_desc=DESC;
        second_host_install_tag=INST;second_host_write_tag=WR;second_host_read_tag=RD;second_host_close_tag=W_CLOSE;
        second_host_destination=64'h340;cmd_valid=0;cmd_epoch=EPOCH;cmd_prepare_id=PREP;cmd_desc=DESC;
        cmd_region=REGION;cmd_owner=2;
        lower_ready=0;lower_rsp_valid=0;lower_rsp_id=PREP;lower_rsp_status=0;lower_rsp_seen=3;rsp_ready=0;
        cmd_count=0;lower_count=0;raw_frees=0;raw_empty_queries=0;lower_paid=0;public_paid=0;
        tick();reset=0;#1;
        ck(!cmd_ready&&!lower_valid&&!rsp_valid&&!lease_fenced&&!raw_empty_proven&&!reuse_permitted&&!protocol_fault,
           "reset cannot inherit authority");
    endtask
    task automatic first_and_boot;
        first_retire_take=1;tick();first_retire_take=0;
        second_boot_take=1;tick();second_boot_take=0;
        ck(!cmd_ready&&!lower_valid&&!lease_fenced,"first close and newer boot cannot authorize second stock release");
    endtask
    task automatic native_cmd(input logic [2:0] op,input logic [4:0] warp);
        native_stock_take=1;native_stock_op=op;native_stock_req=SETUP_REQ;
        native_stock_req.is_dealloc=op==1;native_stock_req.owner_warp=warp;
        tick();native_stock_take=0;native_stock_req='0;
    endtask
    task automatic native_ack(input logic query,input logic empty,input logic malformed);
        native_stock_rsp.valid=1;native_stock_rsp.region_id=REGION;
        if(empty) native_stock_rsp.status=TMEM_STATUS_NOT_ALLOCED;
        else native_stock_rsp.status=TMEM_STATUS_OK;
        native_stock_rsp.num_columns=empty?0:64;
        native_query_valid=query;
        native_query_entry=query && !empty?REGION_SNAPSHOT:'0;
        if(malformed) native_query_entry.granule_mask=TMEM_NUM_ALLOC_UNITS'(1);
        tick();native_stock_rsp='0;native_query_valid=0;native_query_entry='0;#1;
    endtask
    // A returned occupied entry here has no owned QUERY request. It can
    // contradict a past empty observation, but cannot alter a held report.
    task automatic unexpected_occupied_reply(input logic valid);
        native_stock_rsp.valid=valid;native_stock_rsp.status=TMEM_STATUS_OK;
        native_stock_rsp.region_id=REGION;native_stock_rsp.num_columns=10'd64;
        native_query_valid=valid;native_query_entry=REGION_SNAPSHOT;#1;
    endtask
    task automatic clear_native_reply;
        native_stock_rsp='0;native_query_valid=0;native_query_entry='0;#1;
    endtask
    task automatic lease_setup;
        prepare_cmd_take=1;tick();prepare_cmd_take=0;
        native_cmd(0,2);native_ack(0,0,0);
        native_cmd(2,2);native_ack(1,0,0);
        prepare_take=1;tick();prepare_take=0;
        allocation_live=1;tick();confirmed_lease=1;tick();
        ck(!protocol_fault&&!cmd_ready&&!lower_valid&&!reuse_permitted,"exact paid ALLOC + QUERY and separate confirmation");
    endtask
    task automatic start_verify;
        auth_take=1;tick();auth_take=0;
        c3_revoke_take=1;tick();c3_revoke_take=0;
    endtask
    task automatic take_verify;
        verify_take=1;tick();verify_take=0;
    endtask
    task automatic write_revoke;
        write_fenced=1;write_permission_live=0;c2_revoke_take=1;
        tick();c2_revoke_take=0;write_window_closed=1;
        write_close_take=1;tick();write_close_take=0;
        ck(!cmd_ready&&!lower_valid&&!lease_fenced&&!protocol_fault,"two windows closed do not spend unobserved host packet");
    endtask
    task automatic pay_host;
        second_host_valid=1;second_host_ready=1;tick();second_host_valid=0;second_host_ready=0;
        ck(!cmd_ready&&!lower_valid&&!lease_fenced,"same-edge host payment does not retire settled TMEM");
    endtask
    task automatic valid_lineage;
        first_and_boot();lease_setup();start_verify();take_verify();write_revoke();pay_host();tick();
        ck(cmd_ready&&!protocol_fault,"fully paid exact second result and idle lease arm");
    endtask
    task automatic book;
        cmd_valid=1;#1;
        ck(cmd_ready&&!lease_fenced&&!lower_valid&&allocation_live,"public close confirms live exact lifetime");
        tick();cmd_valid=0;
        ck(lease_fenced&&allocation_live&&!raw_empty_proven&&!reuse_permitted&&cmd_count==1&&!rsp_valid,
           "local fence does not imply actual stock empty");
    endtask
    task automatic lower_cmd;
        lower_ready=1;#1;
        ck(lower_valid&&lower_drained&&lower_id===PREP,"only exact second prepared ID over stock endpoint");
        tick();lower_ready=0;allocation_live=0;confirmed_lease=0;#1;
        ck(lower_count==1&&!lower_valid&&!rsp_valid&&!reuse_permitted,"accepted lower command owed a distinct terminal");
    endtask
    task automatic finish_raw(input logic malformed_empty);
        native_cmd(1,2);native_ack(0,0,0);
        ck(!raw_empty_proven&&!rsp_valid&&!reuse_permitted,"actual DEALLOC alone is not independent empty QUERY");
        native_cmd(2,2);native_ack(1,1,malformed_empty);
        ck(raw_empty_proven===!malformed_empty&&!rsp_valid&&!reuse_permitted,"exact empty QUERY not yet public settlement");
    endtask
    task automatic pay_lower(input logic [1:0] stat,input logic [1:0] bits);
        lower_rsp_status=stat;lower_rsp_seen=bits;lower_rsp_valid=1;#1;
        ck(lower_rsp_ready&&lower_paid==0,"exact owned stock terminal drains on exact READY");
        tick();lower_rsp_valid=0;#1;
        ck(lower_paid==1&&!lower_rsp_ready,"typed stock terminal paid once");
    endtask
    task automatic report(input logic [1:0] stat,input logic [1:0] bits,input logic paid);
        repeat(3) begin
            ck(rsp_valid&&rsp_status===stat&&rsp_raw_stock_seen===bits&&rsp_lower_paid===paid&&
                rsp_epoch===EPOCH&&rsp_prepare_id===PREP&&rsp_desc===DESC&&rsp_region===REGION&&rsp_owner===5'd2
                &&!reuse_permitted&&!cmd_ready&&!lower_valid&&public_paid==0,"stable exact separate second lease report");
            tick();
        end
    endtask
    task automatic finish_public(input logic reusable);
        rsp_ready=1;tick();rsp_ready=0;
        ck(!rsp_valid&&!reuse_permitted&&public_paid==1,"pay report before next settled sample, never release on offer");
        repeat(2) tick();
        ck(reuse_permitted===reusable&&!rsp_valid&&!cmd_ready&&!lower_valid&&lease_fenced,
           "reuse evidence allowed only on proven empty healthy paid closure");
    endtask
    task automatic blocked(input string label);
        cmd_valid=1;#1;
        repeat(2) begin
            ck(!cmd_ready&&!lower_valid&&!rsp_valid&&!reuse_permitted&&!lease_fenced,label);tick();
        end
        cmd_valid=0;
    endtask
    task automatic prepare_only;
        fresh();first_and_boot();lease_setup();
    endtask

    initial begin
        prepare_only();start_verify();take_verify();write_revoke();
        second_host_valid=1;second_host_ready=0;backend_quiet=0;cmd_valid=1;
        repeat(5) begin
            ck(!cmd_ready&&!lower_valid&&!lease_fenced&&allocation_live,"held unpaid P244 does not withdraw allocation");tick();
        end
        cmd_valid=0;pay_host();
        repeat(2) begin ck(!cmd_ready&&!lower_valid&&allocation_live,"paid host alone cannot assert backend quiet");tick();end
        backend_quiet=1;tick();book();lower_cmd();finish_raw(0);pay_lower(0,3);report(0,3,1);
        rsp_ready=1'bx;tick();ck(rsp_valid&&rsp_lower_paid&&!reuse_permitted,"unknown upper READY cannot pay");
        finish_public(1);ck(raw_frees==1&&raw_empty_queries==1&&lower_count==1&&lower_paid==1&&cmd_count==1,"strict one-shot raw ledger");

        fresh();valid_lineage();book();independent_fault=1;#1;
        ck(!lower_valid&&!raw_empty_proven&&allocation_live,"fault before first lower offer prevents destructive fresh effect");tick();
        report(3,0,0);finish_public(0);ck(lower_count==0&&lower_paid==0,"no invented raw or stock completion");

        fresh();valid_lineage();book();lower_ready=1'bx;tick();backend_quiet=0;independent_fault=1;
        repeat(4) begin
            ck(lower_valid&&lower_drained&&lower_id===PREP&&lower_count==0&&!reuse_permitted,
               "held release debt survives fault without retargeting");tick();
        end
        lower_cmd();finish_raw(0);pay_lower(0,3);report(3,3,1);finish_public(0);
        ck(protocol_fault&&raw_empty_proven&&raw_frees==1&&raw_empty_queries==1,"real historical empty proof does not permit faulted reuse");

        fresh();valid_lineage();book();lower_cmd();
        native_cmd(1,2);native_ack(0,0,0);
        independent_fault=1;pay_lower(3,1);report(3,1,1);finish_public(0);
        ck(raw_frees==1&&raw_empty_queries==0&&!raw_empty_proven,"physical free alone or stock interruption is not certified empty");

        fresh();valid_lineage();book();lower_cmd();independent_fault=1;
        pay_lower(3,0);report(3,0,1);finish_public(0);ck(raw_frees==0&&raw_empty_queries==0,"owned failure before raw request retires as diagnostic");

        fresh();valid_lineage();book();lower_cmd();finish_raw(1);pay_lower(0,3);
        report(3,1,1);finish_public(0);ck(raw_empty_queries==1&&!raw_empty_proven,"malformed raw QUERY cannot borrow typed stock success");

        fresh();valid_lineage();book();lower_cmd();finish_raw(0);pay_lower(0,3);report(0,3,1);
        independent_fault=1;tick();
        ck(rsp_valid&&rsp_status==0&&rsp_raw_stock_seen==3&&!reuse_permitted&&protocol_fault,
           "late diagnostic cannot alter already held report but prevents reuse");
        finish_public(0);

        fresh();valid_lineage();book();lower_cmd();
        lower_rsp_valid=1;#1;ck(!lower_rsp_ready&&!rsp_valid,"early exact ID + nominal success cannot pay absent raw work");
        tick();lower_rsp_valid=0;tick();finish_raw(0);
        lower_rsp_valid=1;lower_rsp_id=OLD_ID;#1;ck(!lower_rsp_ready,"first lifetime ID cannot pay second retire");
        tick();lower_rsp_id=PREP;#1;ck(!lower_rsp_ready,"relabeling stalled foreign head cannot pay");tick();
        lower_rsp_valid=0;tick();
        pay_lower(0,3);report(3,3,1);finish_public(0);


        // Matching lower PROTOCOL/11 is separate from the earlier upper-only
        // diagnostic with a successful lower terminal. The raw fixture is
        // genuinely shaped here; the separate stock bench owns native fault.
        fresh();valid_lineage();book();lower_cmd();finish_raw(0);pay_lower(3,3);
        report(3,3,1);finish_public(0);
        ck(protocol_fault&&raw_empty_proven&&lower_paid==1&&public_paid==1,
           "lower diagnostic can drain with an exact historical empty snapshot but no reuse");
        unexpected_occupied_reply(1'bx);
        ck(!raw_empty_proven&&!reuse_permitted&&!lower_rsp_ready&&!rsp_valid,
           "unknown native activity while PARK invalidates empty immediately");
        tick();clear_native_reply();
        ck(!raw_empty_proven&&!reuse_permitted&&protocol_fault&&lower_paid==1&&public_paid==1,
           "PARK cannot re-expose historical empty or mint a second paid terminal");

        fresh();valid_lineage();book();lower_cmd();finish_raw(0);
        lower_rsp_status=3;lower_rsp_seen=1;lower_rsp_valid=1;#1;
        ck(lower_rsp_ready&&!raw_empty_proven&&!reuse_permitted,
           "same-cookie lower mask contradiction drains only diagnostically");
        tick();lower_rsp_valid=0;#1;
        report(3,3,1);finish_public(0);
        ck(!raw_empty_proven&&protocol_fault&&lower_paid==1&&public_paid==1,
           "historical native mask 11 is not an empty certificate after contradictory lower report");

        fresh();valid_lineage();book();lower_cmd();finish_raw(0);pay_lower(0,3);report(0,3,1);
        unexpected_occupied_reply(1'b1);
        ck(rsp_valid&&rsp_status==0&&rsp_raw_stock_seen==3&&rsp_lower_paid&&!raw_empty_proven&&!reuse_permitted,
           "REPORT emptiness fails immediately while the earlier immutable packet stays put");
        tick();clear_native_reply();report(0,3,1);finish_public(0);
        ck(!raw_empty_proven&&protocol_fault&&lower_paid==1&&public_paid==1,
           "drain the historical report once even after live proof was revoked");

        fresh();valid_lineage();book();lower_cmd();finish_raw(0);pay_lower(0,3);report(0,3,1);
        rsp_ready=1;tick();rsp_ready=0;
        ck(!rsp_valid&&raw_empty_proven&&!reuse_permitted&&public_paid==1,
           "public payment independently settles before any reuse witness");
        allocation_live=1'bx;#1;
        ck(!raw_empty_proven&&!reuse_permitted,"SETTLE may not borrow a stale empty proof under unknown live status");
        tick();allocation_live=0;#1;tick();
        ck(!raw_empty_proven&&!reuse_permitted&&protocol_fault&&lower_paid==1&&public_paid==1,
           "an apparently quiet later SETTLE sample cannot restore contradicted proof");

        fresh();valid_lineage();book();lower_cmd();finish_raw(0);pay_lower(0,3);report(0,3,1);finish_public(1);
        native_stock_take=1;native_stock_op=0;native_stock_req=SETUP_REQ;#1;
        ck(!raw_empty_proven&&!reuse_permitted&&!rsp_valid,
           "unexpected native ALLOC at SEALED masks the live witness immediately");
        tick();native_stock_take=0;native_stock_req='0;#1;
        ck(!raw_empty_proven&&!reuse_permitted&&protocol_fault&&lower_paid==1&&public_paid==1,
           "SEALED cannot resume reuse from the sticky seen mask after unexpected traffic");

        fresh();valid_lineage();book();lower_cmd();
        native_stock_take=1'bx;tick();native_stock_take=0;#1;
        lower_rsp_valid=1;#1;
        ck(!lower_rsp_ready&&!raw_empty_proven&&!rsp_valid,
           "RAW_BAD alone cannot pay a nominal-success head without an accepted empty QUERY");
        tick();lower_rsp_valid=0;tick();
        pay_lower(3,0);report(3,0,1);finish_public(0);
        ck(!raw_empty_proven&&lower_paid==1&&public_paid==1&&raw_frees==0&&raw_empty_queries==0,
           "the later exact lower cancellation drains without credit for the refused success");

        fresh();native_stock_rsp.valid=1;first_retire_take=1;tick();first_retire_take=0;native_stock_rsp='0;
        blocked("first public payment cannot concurrently substitute for raw native debt");
        ck(protocol_fault,"prior stock port must actually be settled");
        fresh();first_retire_seen=1;first_retire_take=1;tick();first_retire_take=0;
        blocked("first retirement without empty QUERY");ck(protocol_fault,"first precedent is a settled paid proof");
        fresh();second_boot_epoch=OLD_E;first_and_boot();blocked("stale boot lifetime cannot start lease binding");ck(protocol_fault,"must be newer");
        fresh();first_and_boot();prepare_cmd_id=OLD_ID;prepare_cmd_take=1;tick();prepare_cmd_take=0;
        blocked("stock prepare must use newer cookie");ck(protocol_fault,"older first cookie refused");
        fresh();first_and_boot();prepare_cmd_take=1;tick();prepare_cmd_take=0;native_cmd(0,3);
        blocked("foreign actual stock warp cannot establish handle");ck(protocol_fault,"reject mismatched native owner");
        fresh();first_and_boot();prepare_id=PREP+1;prepare_cmd_take=1;tick();prepare_cmd_take=0;
        native_cmd(0,2);native_ack(0,0,0);native_cmd(2,2);native_ack(1,0,0);prepare_take=1;tick();prepare_take=0;
        blocked("typed prepare cannot relabel the actual booked handle");ck(protocol_fault,"paid setup ID mismatch");
        prepare_only();start_verify();verify_corrected=1;take_verify();blocked("corrected payload cannot certify preconditions");
        ck(protocol_fault,"malformed clean verification");
        prepare_only();start_verify();verify_status=1;verify_read_status=5;verify_bytes=0;take_verify();
        blocked("paid R-only revoke on actual typed read failure cannot grant lease close");ck(!protocol_fault,"expected typed predecessor denial");
        prepare_only();c3_revoke_tag=R_CLOSE^8'h80;start_verify();take_verify();blocked("exact R revoke is not a low-seven alias");
        ck(protocol_fault,"wrong R-only identity");
        prepare_only();start_verify();take_verify();write_fenced=1;write_window_closed=1;write_permission_live=0;
        write_close_take=1;tick();write_close_take=0;
        blocked("policy and typed W close cannot replace raw actual c2 revoke");ck(protocol_fault,"no borrowed W proof");
        prepare_only();start_verify();take_verify();write_revoke();second_host_prepare_id=OLD_ID;pay_host();
        blocked("old generation host payload cannot spend current lease");ck(protocol_fault,"wrong P244 cookie");
        prepare_only();start_verify();take_verify();write_revoke();second_host_destination=64'h300;pay_host();
        blocked("primary host identity cannot spend second lease");ck(protocol_fault,"wrong host slot");
        fresh();valid_lineage();cmd_owner=5'bx;blocked("unknown close handle owner cannot book");
        ck(protocol_fault,"unknown command must fail closed");

        $display("P245_SECOND_TMEM_LEASE_RETIRE_OWNER_PASS checks=%0d raw_fixture=1 no_zeroization=1",checks);
        $finish;
    end
endmodule
