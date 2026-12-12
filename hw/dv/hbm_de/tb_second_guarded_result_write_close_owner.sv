// SPDX-License-Identifier: Apache-2.0

module tb_second_guarded_result_write_close_owner;
    localparam [31:0] EPOCH=32'h1e2a0beb, COOKIE=32'h15e09032;
    localparam [7:0] DESC=8'h24, INSTALL=8'hb5, WRITE_TAG=8'h62, READ_TAG=8'h55, NEXT=INSTALL^8'h3d;
    localparam [511:0] BEAT_DATA={8{64'h6e1cc53b63d981ad}};
    logic clk, reset, independent_fault, write_route_owned, write_path_quiet, lease_live;
    logic [31:0] lease_epoch,lease_prepare_id;
    logic [127:0] retired_tag_classes;
    logic install_valid,install_enable,install_allow_read,install_allow_write,install_rsp_ready;
    logic [31:0] install_base,install_end;
    logic [7:0] install_tag;
    wire install_ready,install_rsp_valid;
    wire [7:0] install_rsp_tag;
    wire [1:0] install_rsp_status;
    logic grant_take,grant_cfg_paid,grant_live;
    logic [31:0] grant_epoch,grant_prepare_id,live_grant_epoch;
    logic [7:0] grant_desc,grant_tag;
    logic [1:0] grant_status,grant_cfg_status;
    logic [63:0] live_grant_base,live_grant_end;
    logic write_take,write_paid;
    logic [31:0] write_epoch,write_prepare_id;
    logic [7:0] write_desc,write_tag;
    logic [63:0] write_destination;
    logic [1:0] write_status;
    logic [2:0] write_window_status;
    logic verify_take,verify_install_paid,verify_read_paid,verify_revoke_paid,verify_read_corrected;
    logic [31:0] verify_epoch,verify_prepare_id;
    logic [7:0] verify_desc,verify_write_tag,verify_read_tag;
    logic [63:0] verify_destination;
    logic [1:0] verify_status;
    logic [2:0] verify_read_status;
    logic [6:0] verify_bytes;
    logic cmd_valid;
    logic [31:0] cmd_epoch,cmd_prepare_id;
    logic [7:0] cmd_desc,cmd_install_tag,cmd_write_tag,cmd_read_tag;
    wire cmd_ready;
    wire cfg_valid,cfg_enable,cfg_allow_read,cfg_allow_write,cfg_rsp_ready;
    wire [31:0] cfg_base,cfg_end;
    wire [7:0] cfg_tag;
    wire rsp_valid,rsp_cfg_paid,write_policy_fenced,actual_revoke_paid,close_complete,protocol_fault;
    logic rsp_ready;
    wire [31:0] rsp_epoch,rsp_prepare_id;
    wire [7:0] rsp_desc,rsp_install_tag,rsp_write_tag,rsp_read_tag,rsp_close_tag;
    wire [63:0] rsp_base,rsp_end;
    wire [1:0] rsp_status,rsp_cfg_status;

    // Real stock mode proves actual permission removal and window refusal.
    // Scripted mode is used only to challenge otherwise impossible heads.
    logic use_stock, allow_cfg;
    wire sw_cfg_valid,sw_cfg_ready,sw_cfg_rsp_ready,sw_cfg_rsp_valid;
    wire [7:0] sw_cfg_rsp_tag;
    wire [1:0] sw_cfg_rsp_status;
    logic stub_ready,stub_rsp_valid;
    logic [7:0] stub_rsp_tag;
    logic [1:0] stub_rsp_status;
    wire cfg_ready=use_stock ? (allow_cfg && sw_cfg_ready) : stub_ready;
    wire cfg_rsp_valid=use_stock ? sw_cfg_rsp_valid : stub_rsp_valid;
    wire [7:0] cfg_rsp_tag=use_stock ? sw_cfg_rsp_tag : stub_rsp_tag;
    wire [1:0] cfg_rsp_status=use_stock ? sw_cfg_rsp_status : stub_rsp_status;
    assign sw_cfg_valid=use_stock && allow_cfg && cfg_valid;
    assign sw_cfg_rsp_ready=use_stock && cfg_rsp_ready;

    logic sw_req_valid,sw_rsp_ready,guard_req_ready,guard_rsp_valid;
    logic [1:0] sw_req_op;
    logic [24:0] sw_req_beat;
    logic [7:0] sw_req_tag,guard_rsp_tag;
    logic [511:0] sw_req_data;
    logic [63:0] sw_req_strobe;
    wire sw_req_ready,sw_rsp_valid,sw_rsp_error,sw_rsp_corrected,guard_req_valid,guard_rsp_ready,sw_fault;
    wire [1:0] sw_rsp_op,guard_req_op;
    wire [2:0] sw_rsp_status;
    wire [7:0] sw_rsp_tag,guard_req_tag;
    wire [24:0] guard_req_beat;
    wire [511:0] sw_rsp_data,guard_req_data;
    wire [63:0] guard_req_strobe;
    VX_dxa_v2_second_guarded_result_write_close_owner dut(.*);
    VX_hbm3e_guarded_window_port #(.ADDR_BITS(25),.CLIENT_TAG_BITS(8)) stock(
        .clk,.reset,.cfg_valid(sw_cfg_valid),.cfg_ready(sw_cfg_ready),.cfg_enable,
        .cfg_allow_read,.cfg_allow_write,.cfg_window_base(cfg_base),.cfg_window_end(cfg_end),.cfg_tag,
        .cfg_rsp_valid(sw_cfg_rsp_valid),.cfg_rsp_ready(sw_cfg_rsp_ready),
        .cfg_rsp_tag(sw_cfg_rsp_tag),.cfg_rsp_status(sw_cfg_rsp_status),
        .client_req_valid(sw_req_valid),.client_req_ready(sw_req_ready),.client_req_op(sw_req_op),.client_req_beat(sw_req_beat),
        .client_req_tag(sw_req_tag),.client_req_data(sw_req_data),.client_req_strobe(sw_req_strobe),
        .client_rsp_valid(sw_rsp_valid),.client_rsp_ready(sw_rsp_ready),.client_rsp_op(sw_rsp_op),.client_rsp_tag(sw_rsp_tag),
        .client_rsp_data(sw_rsp_data),.client_rsp_status(sw_rsp_status),.client_rsp_error(sw_rsp_error),
        .client_rsp_corrected(sw_rsp_corrected),.guard_req_valid,.guard_req_ready,.guard_req_op,.guard_req_beat,.guard_req_tag,
        .guard_req_data,.guard_req_strobe,.guard_rsp_valid,.guard_rsp_ready,.guard_rsp_tag,
        .guard_rsp_op(2'd1),.guard_rsp_data(512'd0),.guard_rsp_corrected(1'b0),.guard_rsp_error(1'b0),
        .protocol_fault(sw_fault));
    int checks=0, clean_requests=0, accepted_revokes=0, lower_retires=0, public_commands=0, public_reports=0;
    int accepted_data=0, native_data=0, denied_data=0;
    task automatic ck(input logic okay,input string label);
        if(okay!==1'b1) $fatal(1,"check %0d: %s",checks,label);
        checks++;
    endtask
    task automatic tick;
        #1;
        if(reset===1'b0) begin
            if(cfg_valid===1'b1 && cfg_ready===1'b1)
                if(cfg_enable===1'b1) clean_requests++; else accepted_revokes++;
            if(actual_revoke_paid) begin
                ck(cfg_rsp_valid&&cfg_rsp_ready&&cfg_rsp_tag===NEXT&&cfg_rsp_status===2'd1,"only actual exact stock REVOKED pays");
                lower_retires++;
            end
            if(cmd_valid===1'b1 && cmd_ready===1'b1) public_commands++;
            if(rsp_valid===1'b1 && rsp_ready===1'b1) public_reports++;
            if(sw_req_valid && sw_req_ready) accepted_data++;
            if(guard_req_valid && guard_req_ready) native_data++;
            if(sw_rsp_valid && sw_rsp_ready && sw_rsp_error) denied_data++;
        end
        clk=1;#1;clk=0;#1;
    endtask

    task automatic fresh(input logic real_stock);
        clk=0;reset=1;independent_fault=0;write_route_owned=1;write_path_quiet=1;lease_live=1;
        lease_epoch=EPOCH;lease_prepare_id=COOKIE;retired_tag_classes='0;
        retired_tag_classes[7'h1d]=1;retired_tag_classes[7'h1b]=1;retired_tag_classes[7'h52]=1;
        install_valid=0;install_enable=1;install_allow_read=0;install_allow_write=1;
        install_base=32'h340;install_end=32'h380;install_tag=INSTALL;install_rsp_ready=0;
        grant_take=0;grant_cfg_paid=1;grant_live=0;grant_epoch=EPOCH;grant_prepare_id=COOKIE;
        live_grant_epoch=EPOCH;grant_desc=DESC;grant_tag=INSTALL;grant_status=0;grant_cfg_status=0;
        live_grant_base=64'h340;live_grant_end=64'h380;
        write_take=0;write_paid=1;write_epoch=EPOCH;write_prepare_id=COOKIE;write_desc=DESC;write_tag=WRITE_TAG;
        write_destination=64'h340;write_status=0;write_window_status=0;
        verify_take=0;verify_install_paid=1;verify_read_paid=1;verify_revoke_paid=1;verify_read_corrected=0;
        verify_epoch=EPOCH;verify_prepare_id=COOKIE;verify_desc=DESC;verify_write_tag=WRITE_TAG;verify_read_tag=READ_TAG;
        verify_destination=64'h340;verify_status=0;verify_read_status=0;verify_bytes=64;
        cmd_valid=0;cmd_epoch=EPOCH;cmd_prepare_id=COOKIE;cmd_desc=DESC;
        cmd_install_tag=INSTALL;cmd_write_tag=WRITE_TAG;cmd_read_tag=READ_TAG;rsp_ready=0;
        use_stock=real_stock;allow_cfg=1;stub_ready=1;stub_rsp_valid=0;stub_rsp_tag=INSTALL;stub_rsp_status=0;
        sw_req_valid=0;sw_rsp_ready=0;guard_req_ready=0;guard_rsp_valid=0;guard_rsp_tag=0;
        sw_req_op=0;sw_req_beat=0;sw_req_tag=0;sw_req_data=0;sw_req_strobe=0;
        clean_requests=0;accepted_revokes=0;lower_retires=0;public_commands=0;
        public_reports=0;accepted_data=0;native_data=0;denied_data=0;
        tick();reset=0;#1;
        ck(!cmd_ready&&!rsp_valid&&!write_policy_fenced&&!close_complete&&!protocol_fault,
           "reset cannot leave stale ownership or evidence");
    endtask
    task automatic passthrough_install;
        install_valid=1;allow_cfg=0;stub_ready=0;#1;
        repeat(2) begin
            ck(cfg_valid&&cfg_enable&&!cfg_allow_read&&cfg_allow_write&&cfg_base==32'h340&&cfg_end==32'h380&&cfg_tag==INSTALL
                && !install_ready&&!cfg_rsp_ready&&!write_policy_fenced&&!cmd_ready,"legacy offer stays intact on stall");
            tick();
        end
        allow_cfg=1;stub_ready=1;#1;ck(install_ready&&cfg_ready,"legacy READY unmodified");
        tick();install_valid=0;
        if(!use_stock) stub_rsp_valid=1;
        #1;
        repeat(2) begin
            ck(install_rsp_valid&&install_rsp_tag===INSTALL&&install_rsp_status===2'd0&&!cfg_rsp_ready
                &&!cmd_ready&&!rsp_valid&&clean_requests==1&&lower_retires==0,"held old receipt is not a close or paid install");
            tick();
        end
        install_rsp_ready=1;#1;
        ck(install_rsp_valid&&cfg_rsp_ready&&cfg_rsp_valid,"original owner pays same actual stock configuration");
        tick();install_rsp_ready=0;stub_rsp_valid=0;#1;
        ck(!install_rsp_valid&&!cfg_rsp_valid&&!write_policy_fenced&&!cmd_ready,"native install paid but P242 unseen");
    endtask
    task automatic take_grant;
        grant_take=1;tick();grant_take=0;grant_live=1;#1;
        ck(!cmd_ready&&!rsp_valid&&!close_complete,"auth cannot stand in for WRITE or verify");
    endtask
    task automatic take_write;
        write_take=1;tick();write_take=0;#1;
        ck(!cmd_ready&&!rsp_valid&&!close_complete,"paid WRITE cannot stand in for verification");
    endtask
    task automatic take_verify;
        verify_take=1;tick();verify_take=0;#1;
        ck(!cmd_ready&&!rsp_valid&&!write_policy_fenced,"same-edge P242 receipt is not settled close admission");
        tick();
    endtask
    task automatic all_priors;
        passthrough_install();take_grant();take_write();take_verify();
        ck(cmd_ready&&!cfg_valid&&!rsp_valid&&!protocol_fault,"owned, quiet and fully paid proof is armed");
    endtask
    task automatic book;
        cmd_valid=1;#1;
        ck(cmd_ready&&cfg_ready&&!write_policy_fenced&&!cfg_valid&&!rsp_valid&&!actual_revoke_paid,
           "separate public booking before lower permission removal");
        tick();
        cmd_valid=0;#1;
        ck(public_commands==1&&write_policy_fenced&&!rsp_valid&&!close_complete&&!install_ready,
           "booked fence does not imply native revoke");
    endtask
    task automatic exact_offer;
        ck(cfg_valid&&!cfg_enable&&!cfg_allow_read&&!cfg_allow_write&&{cfg_base,cfg_end}==0&&cfg_tag===NEXT
            &&!cmd_ready&&!rsp_valid&&!actual_revoke_paid,"one held disable using relation to paid native install tag");
    endtask
    task automatic stock_revoke;
        exact_offer();
        ck(cfg_ready,"actual second write config accepts disable");tick();
        ck(actual_revoke_paid&&cfg_rsp_valid&&cfg_rsp_ready&&cfg_rsp_tag==NEXT&&cfg_rsp_status==2'd1
            &&!close_complete&&!rsp_valid,"actual stock REVOKED offer is not yet paid");
        tick();
    endtask
    task automatic held_report(input logic [1:0] status_expected,input logic cfg_paid_expected);
        repeat(3) begin
            ck(rsp_valid&&rsp_epoch===EPOCH&&rsp_prepare_id===COOKIE&&rsp_desc===DESC
                &&rsp_install_tag===INSTALL&&rsp_write_tag===WRITE_TAG&&rsp_read_tag===READ_TAG&&rsp_close_tag===NEXT
                &&rsp_base===64'h340&&rsp_end===64'h380&&rsp_status===status_expected&&rsp_cfg_paid===cfg_paid_expected
                &&rsp_cfg_status===(cfg_paid_expected?2'd1:2'd0)&&close_complete===cfg_paid_expected
                &&!cmd_ready&&!cfg_valid&&write_policy_fenced,"held report has exact owner and separate physical pay bit");
            ck(lower_retires==int'(cfg_paid_expected)&&public_reports==0&&!actual_revoke_paid,"no repeated ACK or provisional payment");
            tick();
        end
    endtask
    task automatic retire_report;
        rsp_ready=1;tick();rsp_ready=0;#1;
        ck(!rsp_valid&&public_reports==1&&!cmd_ready&&write_policy_fenced&&!cfg_valid&&!install_ready,"one-shot retired, installation remains fenced");
    endtask
    task automatic deny_data(input logic [1:0] op,input logic [24:0] address,input logic [2:0] reason);
        sw_req_valid=1;sw_req_op=op;sw_req_beat=address;sw_req_tag=8'hab;sw_req_data=op==1?BEAT_DATA:0;
        sw_req_strobe=op==1?'1:'0;#1;ck(sw_req_ready&&!guard_req_valid,"direct fixture reaches actual stock adapter");
        tick();sw_req_valid=0;#1;
        ck(sw_rsp_valid&&sw_rsp_error&&sw_rsp_status==reason&&sw_rsp_op==op&&sw_rsp_tag==8'hab
            &&sw_rsp_data=='0&&!sw_rsp_corrected&&!guard_req_valid&&!sw_fault,"actual local denial never reaches lowered data");
        sw_rsp_ready=1;tick();sw_rsp_ready=0;#1;
        ck(!sw_rsp_valid&&!guard_req_valid,"local denial paid exactly once");
    endtask
    task automatic write_data;
        sw_req_valid=1;sw_req_op=1;sw_req_beat=13;sw_req_tag=WRITE_TAG;sw_req_data=BEAT_DATA;sw_req_strobe='1;
        #1;ck(sw_req_ready&&!guard_req_valid,"before revoke the same stock W-only window accepts data");
        tick();sw_req_valid=0;#1;
        repeat(2) begin
            ck(guard_req_valid&&guard_req_op==1&&guard_req_beat==13&&guard_req_strobe=='1
                &&guard_req_data===BEAT_DATA,"actual complete guarded beat with stable lower offer");tick();
        end
        guard_rsp_tag=guard_req_tag;guard_req_ready=1;tick();guard_req_ready=0;guard_rsp_valid=1;
        #1;ck(guard_rsp_ready&&!sw_rsp_valid&&!guard_req_valid,"modeled owned guard completion");tick();
        guard_rsp_valid=0;#1;
        ck(sw_rsp_valid&&sw_rsp_status==0&&!sw_rsp_error&&!sw_rsp_corrected&&sw_rsp_data=='0&&sw_rsp_tag===WRITE_TAG,
           "real guarded-window WRITE receipt");sw_rsp_ready=1;tick();sw_rsp_ready=0;#1;
        ck(!sw_rsp_valid&&native_data==1,"one actual lower request/response in this fixture");
    endtask
    task automatic require_block(input string label);
        cmd_valid=1;#1;
        repeat(2) begin
            ck(!cmd_ready&&!cfg_valid&&!rsp_valid&&!write_policy_fenced&&!close_complete&&accepted_revokes==0,label);
            tick();
        end
        // End an intentionally rejected fixture offer; no Book/Pay edge.
        cmd_valid=0;#1;
    endtask

    initial begin
        // Real W-only configure and data route, followed by a real disable.
        fresh(1);passthrough_install();take_grant();
        deny_data(2'd0,25'd13,3'd3); // W-only denies an in-range READ.
        deny_data(2'd1,25'd12,3'd2); // The adjacent first slot is not this grant.
        write_data();take_write();
        #1;ck(!cmd_ready&&!cfg_valid,"a still-unpaid verification cannot book P243");
        take_verify();book();stock_revoke();
        held_report(2'd0,1'b1);
        rsp_ready=1'bx;tick();
        ck(rsp_valid&&close_complete&&public_reports==0,"unknown READY cannot consume the immutable report");
        independent_fault=1;tick();
        ck(protocol_fault&&rsp_valid&&rsp_status==0&&rsp_cfg_paid,"late fault does not rewrite already visible success");
        retire_report();
        deny_data(2'd1,25'd13,3'd1); deny_data(2'd0,25'd13,3'd1);
        cmd_valid=1;install_valid=1;#1;
        repeat(3) begin
            ck(!install_ready&&!cfg_valid&&!cmd_ready&&!rsp_valid&&close_complete,
                "sealed owner cannot reopen from a legacy reinstall or a public replay");tick();
        end
        ck(clean_requests==1&&accepted_revokes==1&&public_commands==1&&public_reports==1
            &&accepted_data==5&&denied_data==4&&native_data==1,"no post-revoke data reached the physical lane");

        // Loss before any booking cannot revoke a valid window. Loss after
        // booking may finish a safe exact decrease in permission.
        fresh(1);all_priors();independent_fault=1;require_block("fresh command barred by independent fault");
        ck(protocol_fault&&!close_complete&&clean_requests==1,"earlier paid install is not a current revoke");
        fresh(1);all_priors();book();independent_fault=1;#1;
        stock_revoke();held_report(2'd2,1'b1);retire_report();
        deny_data(2'd1,25'd13,3'd1);

        // If the actual route is no longer qualified before first VALID, an
        // accepted public command pays an unpaid diagnostic, not fake close.
        fresh(1);all_priors();book();write_route_owned=0;#1;
        ck(!cfg_valid&&!actual_revoke_paid,"fresh native removal cannot touch an unproven route");tick();
        held_report(2'd2,1'b0);retire_report();
        ck(accepted_revokes==0&&lower_retires==0&&protocol_fault,"logical fence did not delete the stock grant");
        write_data(); // DIRECT stock fixture only: the physical W grant still exists.

        // A stalled, exposed offer and an accepted request both retain debt.
        fresh(1);all_priors();book();allow_cfg=0;#1;exact_offer();tick();
        lease_live=0;write_route_owned=0;write_path_quiet=0;#1;
        repeat(3) begin exact_offer();ck(!cfg_ready&&accepted_revokes==0,"held CFG remains immutable during scope fault");tick();end
        allow_cfg=1;#1;stock_revoke();held_report(2'd2,1'b1);retire_report();
        deny_data(2'd1,25'd13,3'd1);
        fresh(1);all_priors();book();exact_offer();tick();
        independent_fault=1;lease_prepare_id=COOKIE+1;#1;
        ck(cfg_rsp_valid&&cfg_rsp_ready&&actual_revoke_paid&&!rsp_valid&&!close_complete,"owed native completion survives fault");
        tick();held_report(2'd2,1'b1);retire_report();
        ck(protocol_fault&&accepted_revokes==1&&lower_retires==1,"only one exact lower cleanup payment");

        // Inputs with missing or counterfeit precedent cannot supply credit.
        fresh(0);take_grant();require_block("public AUTH without true physical install is not authority");ck(protocol_fault,"unordered proof");
        fresh(0);install_valid=1;tick();install_valid=0;stub_rsp_valid=1;stub_rsp_tag=INSTALL^8'h80;
        install_rsp_ready=1;tick();stub_rsp_valid=0;install_rsp_ready=0;require_block("wrong high bit on paid native install");
        ck(protocol_fault,"foreign native CONFIG could not book next token");
        fresh(0);passthrough_install();grant_prepare_id=COOKIE+1;take_grant();require_block("wrong P240 cookie");ck(protocol_fault,"stale grant");
        fresh(0);passthrough_install();take_grant();write_destination=64'h300;take_write();require_block("wrong P241 destination");
        ck(protocol_fault,"no cross-slot issuance");
        fresh(0);passthrough_install();take_grant();write_status=1;write_window_status=5;
        take_write();require_block("a genuine P241 device error supplies no proof");ck(!protocol_fault,"no synthetic fault for typed device failure");
        fresh(0);passthrough_install();take_grant();take_write();verify_revoke_paid=0;take_verify();
        require_block("verify without paid distinct R-only revoke");ck(protocol_fault,"bad success shape");
        fresh(0);passthrough_install();take_grant();take_write();verify_desc=DESC+1;take_verify();
        require_block("verify descriptor stale even with full schedule");ck(protocol_fault,"wrong verify owner");
        fresh(0);passthrough_install();take_grant();take_write();verify_read_corrected=1;take_verify();
        require_block("corrected read cannot certify close");ck(protocol_fault,"bad verify success");
        fresh(0);passthrough_install();take_grant();take_write();verify_bytes=63;take_verify();
        require_block("partial readback cannot certify close");ck(protocol_fault,"bad count");
        fresh(0);passthrough_install();take_grant();take_write();verify_status=2;verify_bytes=0;
        take_verify();require_block("paid read mismatch and revoke are not successful verification");ck(!protocol_fault,"no synthetic device fault");
        fresh(0);passthrough_install();take_grant();take_write();verify_read_tag=8'h48;take_verify();
        require_block("read install transform collides with derived WRITE revoke");ck(protocol_fault,"namespace alias");
        fresh(0);passthrough_install();take_grant();take_write();retired_tag_classes[NEXT[6:0]]=1;take_verify();
        require_block("snapshot rejects derived revoke alias with prior tag class");ck(protocol_fault,"retired alias");
        fresh(0);all_priors();retired_tag_classes[NEXT[6:0]]=1'bx;
        require_block("unknown live class cannot make revoke tag fresh");ck(protocol_fault,"four-state live alias");
        fresh(0);all_priors();cmd_install_tag=INSTALL^8'h80;
        require_block("command must echo full paid install tag");ck(protocol_fault,"old high-bit alias refused");
        fresh(0);all_priors();cmd_valid=1'bx;#1;ck(!cmd_ready,"unknown command valid is not payable");tick();
        ck(!write_policy_fenced&&!cfg_valid&&protocol_fault,"no ownership from unknown command");

        // Direct fixtures exercise a foreign/held raw head that an exact
        // stock adapter would never generate in a healthy product run.
        fresh(0);all_priors();book();stub_rsp_valid=1;stub_rsp_tag=NEXT;stub_rsp_status=1;#1;
        ck(!cfg_valid&&!cfg_rsp_ready&&!actual_revoke_paid,"early raw REVOKED not tied to accepted native disable");tick();
        stub_rsp_valid=0;#1;held_report(2'd2,1'b0);retire_report();
        fresh(0);all_priors();book();exact_offer();tick();
        stub_rsp_valid=1;stub_rsp_tag=NEXT^8'h80;stub_rsp_status=1;#1;
        ck(!cfg_rsp_ready&&!actual_revoke_paid&&!rsp_valid,"exact low seven alone cannot pay a stale raw response");
        tick();stub_rsp_tag=NEXT;#1;
        ck(!cfg_rsp_ready&&!actual_revoke_paid,"cannot mutate a refused continuously held response into ours");tick();
        stub_rsp_valid=0;tick();
        stub_rsp_valid=1;stub_rsp_status=2'bx;#1;
        ck(!cfg_rsp_ready&&!actual_revoke_paid,"unknown raw status cannot revoke");tick();
        stub_rsp_status=1;#1;ck(!cfg_rsp_ready,"same held foreign head remains refused");tick();
        stub_rsp_valid=0;tick();
        stub_rsp_valid=1;stub_rsp_status=0;#1;
        ck(!cfg_rsp_ready&&!actual_revoke_paid,"matching INSTALLED is not a disable receipt");tick();
        stub_rsp_valid=0;tick();
        stub_rsp_valid=1;stub_rsp_status=1;#1;
        ck(cfg_rsp_ready&&actual_revoke_paid,"subsequent exact actual-shaped completion discharges outstanding modeled debt");tick();
        stub_rsp_valid=0;#1;held_report(2'd2,1'b1);retire_report();
        ck(accepted_revokes==1&&lower_retires==1&&protocol_fault,"no stale raw heads counted as revoke");

        $display("P243_SECOND_WRITE_CLOSE_OWNER_PASS checks=%0d stock=real held_fault=paid wrong_route=unpaid after_close_data=denied",checks);
        $finish;
    end
endmodule
