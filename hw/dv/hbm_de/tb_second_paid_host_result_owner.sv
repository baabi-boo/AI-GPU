// SPDX-License-Identifier: Apache-2.0

module tb_second_paid_host_result_owner;
    logic clk,reset,independent_fault,lease_live,first_take,cancel_take,auth_take,verify_take,close_take;
    logic [31:0] lease_epoch,lease_prepare_id,first_epoch,cancel_epoch,auth_epoch,auth_prepare_id;
    logic [31:0] verify_epoch,verify_prepare_id,close_epoch,close_prepare_id,cmd_epoch,cmd_prepare_id;
    logic [31:0] result_epoch,result_prepare_id;
    logic [7:0] first_desc,first_export_tag,first_verify_tag,cancel_desc,auth_desc,auth_install_tag;
    logic [7:0] verify_desc,verify_write_tag,verify_read_tag;
    logic [7:0] close_desc,close_install_tag,close_write_tag,close_read_tag,close_tag;
    logic [63:0] first_destination,verify_destination,close_base,close_end,result_destination;
    logic [1:0] auth_status,auth_cfg_status,verify_status,native_revoke_status,close_status,close_cfg_status;
    logic auth_cfg_paid,verify_install_paid,verify_read_paid,verify_revoke_paid,verify_read_corrected;
    logic [2:0] verify_read_status;
    logic [6:0] verify_bytes;
    logic [511:0] verify_payload,result_payload;
    logic native_revoke_pay,write_policy_fenced,write_close_complete,write_permission_live,close_cfg_paid;
    logic native_cfg_enable,native_cfg_allow_read,native_cfg_allow_write;
    logic [31:0] native_cfg_base,native_cfg_end;
    logic [7:0] native_revoke_tag,cmd_desc,cmd_install_tag,cmd_write_tag,cmd_read_tag,cmd_close_tag;
    logic [7:0] result_desc,result_install_tag,result_write_tag,result_read_tag,result_close_tag;
    logic cmd_valid,cmd_ready,result_valid,result_ready,protocol_fault;
    localparam logic [511:0] DATA={128'haf631b2e687f951c3dc8e402793b65a7,128'h83e4d129f6005a297e9b16d08cc27123,
        128'ha3168b25ffb2a4ba3c2e1499654d4c62,128'hc44bd12cf6a0d3f3b2ef97a7d622d559};
    localparam logic [31:0] FIRST=32'h15e09031,SECOND=32'h15e09032,COOKIE=32'h1e2a0beb;
    localparam logic [7:0] DESC=8'h24,INSTALL=8'hb5,WR_TAG=8'h62,RD_TAG=8'h55,CLOSE=8'h88;
    integer checks=0,command_count,result_count;
    VX_dxa_v2_second_paid_host_result_owner dut (.*);

    task automatic ck(input logic good,input string reason);
        if(good!==1'b1) $fatal(1,"P244 %0d: %s",checks,reason);
        checks++;
    endtask
    task automatic tick;
        #1;
        if(!reset) begin
            if(cmd_ready===1'b1 && cmd_valid===1'b1) command_count++;
            if(result_valid===1'b1 && result_ready===1'b1) result_count++;
        end
        clk=1;#1;clk=0;#1;
    endtask
    task automatic no_packet(input string reason);
        ck(result_valid===1'b0 &&
            {result_epoch,result_prepare_id,result_desc,result_install_tag,result_write_tag,result_read_tag,
             result_close_tag,result_destination,result_payload}==='0,reason);
    endtask
    task automatic packet(input string reason);
        ck(result_valid===1'b1 && result_epoch===SECOND && result_prepare_id===COOKIE
            && {result_desc,result_install_tag,result_write_tag,result_read_tag,result_close_tag}
                ==={DESC,INSTALL,WR_TAG,RD_TAG,CLOSE}
            && result_destination===64'h340 && result_payload===DATA && cmd_ready===1'b0,reason);
    endtask
    task automatic fresh;
        clk=0;reset=1;independent_fault=0;lease_live=0;lease_epoch=0;lease_prepare_id=0;
        first_take=0;first_epoch=FIRST;first_desc='h72;first_export_tag='h9b;first_verify_tag='h87;first_destination='h300;
        cancel_take=0;cancel_epoch=SECOND;cancel_desc=DESC;
        auth_take=0;auth_epoch=SECOND;auth_prepare_id=COOKIE;auth_desc=DESC;auth_install_tag=INSTALL;
        auth_status=0;auth_cfg_paid=1;auth_cfg_status=0;
        verify_take=0;verify_epoch=SECOND;verify_prepare_id=COOKIE;verify_desc=DESC;
        verify_write_tag=WR_TAG;verify_read_tag=RD_TAG;verify_destination='h340;verify_status=0;
        verify_install_paid=1;verify_read_paid=1;verify_revoke_paid=1;verify_read_status=0;
        verify_read_corrected=0;verify_bytes=64;verify_payload=DATA;
        native_revoke_pay=0;native_revoke_tag=CLOSE;native_revoke_status=1;native_cfg_enable=0;native_cfg_allow_read=0;
        native_cfg_allow_write=0;native_cfg_base=0;native_cfg_end=0;
        write_policy_fenced=0;write_close_complete=0;write_permission_live=0;
        close_take=0;close_epoch=SECOND;close_prepare_id=COOKIE;close_desc=DESC;close_install_tag=INSTALL;
        close_write_tag=WR_TAG;close_read_tag=RD_TAG;close_tag=CLOSE;close_base='h340;close_end='h380;
        close_status=0;close_cfg_status=1;close_cfg_paid=1;
        cmd_valid=0;cmd_epoch=SECOND;cmd_prepare_id=COOKIE;cmd_desc=DESC;cmd_install_tag=INSTALL;
        cmd_write_tag=WR_TAG;cmd_read_tag=RD_TAG;cmd_close_tag=CLOSE;result_ready=0;
        command_count=0;result_count=0;tick();reset=0;#1;
        no_packet("reset clears all outward bytes and identity");
        ck(!cmd_ready&&!protocol_fault,"cold channel cannot authorize delivery");
    endtask
    task automatic prior;
        first_take=1;tick();first_take=0;
        lease_live=1;lease_epoch=SECOND;lease_prepare_id=COOKIE;#1;
        no_packet("actual first host payment is not second egress");
    endtask
    task automatic grant;
        auth_take=1;tick();auth_take=0;write_permission_live=1;#1;
        no_packet("paid W-only authorization is not verification");
        ck(!cmd_ready&&!protocol_fault,"grant only");
    endtask
    task automatic verify;
        verify_take=1;tick();verify_take=0;verify_payload=~DATA;#1;
        no_packet("escrowing real bytes alone cannot release host result");
        ck(!cmd_ready&&!protocol_fault,"P242 is not P243 close");
    endtask
    task automatic start_close;
        write_policy_fenced=1;write_permission_live=0;#1;
        no_packet("a write policy fence does not pay the physical revoke");
    endtask
    task automatic native_paid;
        native_revoke_pay=1;tick();native_revoke_pay=0;write_close_complete=1;#1;
        no_packet("raw native REVOKED does not pay the upper P243 report");
        ck(!cmd_ready&&!protocol_fault,"native-only evidence");
    endtask
    task automatic close_paid;
        close_take=1;tick();close_take=0;#1;
        no_packet("paid P243 report cannot substitute for explicit host egress");
        ck(cmd_ready&&!protocol_fault,"only exact complete identity is eligible");
    endtask
    task automatic verified;
        fresh();prior();grant();verify();
    endtask
    task automatic through_close;
        verified();start_close();native_paid();close_paid();
    endtask
    task automatic offer;
        cmd_valid=1;#1;
        ck(cmd_ready&&!result_valid,"exact command does not produce a look-through packet");
        tick();cmd_valid=0;#1;
        packet("accepted command offers exact held tuple and escrowed bytes");
        ck(command_count==1&&result_count==0,"separate command and result accounting");
    endtask
    task automatic exact_payment;
        result_ready=1;#1;
        packet("one exact ready pays the held authenticated result");
        tick();
        no_packet("result disappears and zeroes only after actual payment");
        ck(command_count==1&&result_count==1&&!cmd_ready,"bounded once");
        cmd_valid=1;
        repeat(3) begin tick();no_packet("transport cannot duplicate a second or add a third packet");end
        ck(command_count==1&&result_count==1,"exact post-payment transfer accounting");
    endtask
    initial begin
        fresh();cmd_valid=1;
        repeat(4) begin tick();no_packet("an unaccepted early command is not egress");ck(!cmd_ready,"no primary receipt");end
        prior();grant();
        repeat(3) begin tick();no_packet("visible but unpaid P242 pins never escrow");ck(!cmd_ready,"verify payment required");end
        verify();start_close();
        repeat(4) begin tick();no_packet("visible raw ACK pins without payment");ck(!cmd_ready,"native revoke due");end
        native_paid();
        repeat(4) begin tick();no_packet("unpaid exact upper P243 report");ck(!cmd_ready,"logical report due");end
        close_paid();cmd_valid=0;offer();
        repeat(11) begin tick();packet("full held tuple stable for eleven denied-ready samples");end
        exact_payment();
        lease_live=0;tick();ck(!protocol_fault,"a later separate lease close is not part of egress");

        through_close();offer();
        independent_fault=1;lease_live=0;cancel_take=1;result_ready=1'bx;cmd_valid=1'bx;
        repeat(5) begin tick();packet("late fault, cancel and unknown READY cannot retract or relabel VALID");end
        ck(protocol_fault&&result_count==0,"unknown READY or diagnostics never pay the outstanding packet");
        cmd_valid=0;cancel_take=0;exact_payment();ck(protocol_fault,"late fault remains separately diagnosable");

        through_close();cmd_valid=1;independent_fault=1;#1;
        ck(!cmd_ready,"same-edge independent fault vetoes a fresh public command");
        tick();no_packet("pre-offer fault has no held host debt");
        ck(protocol_fault&&command_count==0&&result_count==0,"fault before admission is not a held packet");

        through_close();cmd_valid=1;write_permission_live=1;#1;ck(!cmd_ready,"revived WRITE scope invalidates fresh delivery");
        tick();no_packet("no packet after grant reopens");ck(protocol_fault,"reopened permission diagnosed");

        fresh();prior();cancel_take=1;tick();cancel_take=0;cmd_valid=1;tick();
        no_packet("real canceled second compute stays denied");ck(!cmd_ready&&!protocol_fault,"cancellation is not egress or protocol fault");
        fresh();prior();cancel_epoch=FIRST;cancel_take=1;tick();
        no_packet("stale cancellation cannot authenticate");ck(protocol_fault,"wrong-generation cancellation diagnosed");

        fresh();auth_take=1;lease_live=1;lease_epoch=SECOND;lease_prepare_id=COOKIE;tick();
        no_packet("logical authority before original host packet");ck(protocol_fault,"unexpected predecessor");
        fresh();first_destination='h340;first_take=1;tick();
        no_packet("a secondary packet cannot masquerade as the first");ck(protocol_fault,"primary address required");
        fresh();prior();auth_cfg_paid=0;auth_take=1;tick();
        no_packet("unpaid install cannot book authority");ck(protocol_fault,"unpaid grant diagnosed");
        fresh();prior();auth_prepare_id^=1;auth_take=1;tick();
        no_packet("grant from stale prepare cookie");ck(protocol_fault,"stale grant diagnosed");
        fresh();prior();auth_install_tag=8'h1b;auth_take=1;tick();
        no_packet("first export tag class aliased by W grant");ck(protocol_fault,"class alias diagnosed");

        for(int mode=0;mode<12;mode++) begin
            fresh();prior();grant();
            case(mode)
                0: verify_install_paid=0;
                1: verify_read_paid=0;
                2: verify_revoke_paid=0;
                3: verify_read_corrected=1;
                4: verify_bytes=63;
                5: verify_payload[511]=1'bx;
                6: verify_epoch=FIRST;
                7: verify_prepare_id^=1;
                8: verify_destination='h300;
                9: verify_desc^=1;
                10: verify_read_tag=8'he2;
                11: verify_read_status=6;
                default: $fatal(1,"bad case");
            endcase
            verify_take=1;tick();verify_take=0;cmd_valid=1;tick();
            no_packet("malformed P242 success must not escrow bytes for egress");
            ck(!cmd_ready&&protocol_fault&&command_count==0,"must fault before any host booking");
        end
        for(int mode=0;mode<4;mode++) begin
            fresh();prior();grant();verify_bytes=0;verify_payload=0;
            case(mode)
                0: begin verify_status=1;verify_read_status=5;end
                1: begin verify_status=1;verify_read_corrected=1;end
                2: verify_status=2;
                3: begin verify_status=3;verify_read_status=6;end
                default: $fatal(1,"bad case");
            endcase
            verify_take=1;tick();verify_take=0;cmd_valid=1;tick();
            no_packet("typed media/corrected/mismatch/protocol is not a successful P242 payload");
            ck(!cmd_ready&&!protocol_fault,"unhealthy terminal cannot create data");
        end

        verified();start_close();write_close_complete=1;close_take=1;tick();
        no_packet("close flag and logical success cannot impersonate raw c2 payment");
        ck(protocol_fault,"must observe actual paid matching revoke");
        verified();start_close();native_revoke_pay=1;close_take=1;tick();
        no_packet("native revoke cannot be coalesced into the later logical payment");ck(protocol_fault,"strict separate ordering");
        for(int mode=0;mode<6;mode++) begin
            verified();start_close();
            case(mode)
                0: native_revoke_tag=8'h75;
                1: native_revoke_tag=8'h08;
                2: native_revoke_status=0;
                3: native_cfg_allow_write=1;
                4: native_cfg_base='h340;
                5: native_cfg_enable=1'bx;
                default: $fatal(1,"bad case");
            endcase
            native_revoke_pay=1;tick();native_revoke_pay=0;
            no_packet("foreign tag, wrong permission or wrong status cannot pay a physical revoke");ck(protocol_fault,"raw rejection");
        end
        verified();start_close();close_take=1;close_status=2;close_cfg_paid=0;close_cfg_status=0;tick();
        no_packet("logical policy fence with unpaid failure never affords host egress");ck(!protocol_fault,"typed no-CFG denial");
        verified();start_close();native_paid();close_take=1;close_status=2;tick();
        no_packet("physically paid revoke with a protocol status never affords host egress");ck(!protocol_fault,"typed paid denial");
        for(int mode=0;mode<8;mode++) begin
            verified();start_close();native_paid();
            case(mode)
                0: close_cfg_paid=0;
                1: close_epoch=FIRST;
                2: close_prepare_id^=1;
                3: close_desc^=1;
                4: close_write_tag^=8'h80;
                5: close_tag^=8'h80;
                6: close_end='h340;
                7: lease_live=0;
                default: $fatal(1,"bad case");
            endcase
            close_take=1;tick();close_take=0;
            no_packet("wrong P243 logical receipt cannot ratify authentic native payment");ck(protocol_fault,"logical close ownership rejected");
        end
        for(int mode=0;mode<8;mode++) begin
            through_close();
            case(mode)
                0: cmd_epoch=FIRST;
                1: cmd_prepare_id^=1;
                2: cmd_desc^=1;
                3: cmd_install_tag^=8'h80;
                4: cmd_write_tag^=8'h80;
                5: cmd_read_tag^=8'h80;
                6: cmd_close_tag^=8'h80;
                7: cmd_valid=1'bx;
                default: $fatal(1,"bad case");
            endcase
            if(mode!=7) cmd_valid=1;
            #1;ck(!cmd_ready,"inexact explicit egress command cannot book");
            tick();no_packet("stale egress command cannot consume sealed second bytes");
            ck(protocol_fault&&command_count==0&&result_count==0,"no unowned transactions");
        end

        through_close();offer();reset=1;#1;no_packet("joint reset flushes outstanding result");
        tick();reset=0;#1;ck(!cmd_ready&&!protocol_fault,"no reset replay");
        $display("P244_SECOND_PAID_HOST_RESULT_OWNER_PASS checks=%0d",checks);
        $finish;
    end
endmodule
