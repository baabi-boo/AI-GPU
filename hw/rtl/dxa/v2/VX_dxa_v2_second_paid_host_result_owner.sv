// SPDX-License-Identifier: Apache-2.0

// Optional one-shot second result egress. All input transfers are passive
// observations of existing owners; this block cannot spend an older READY,
// touch the primary host channel, change memory permissions, or close a lease.
module VX_dxa_v2_second_paid_host_result_owner (
    input wire clk, reset, independent_fault,
    input wire lease_live,
    input wire [31:0] lease_epoch, lease_prepare_id,

    input wire first_take,
    input wire [31:0] first_epoch,
    input wire [7:0] first_desc, first_export_tag, first_verify_tag,
    input wire [63:0] first_destination,

    input wire cancel_take,
    input wire [31:0] cancel_epoch,
    input wire [7:0] cancel_desc,

    input wire auth_take,
    input wire [31:0] auth_epoch, auth_prepare_id,
    input wire [7:0] auth_desc, auth_install_tag,
    input wire [1:0] auth_status, auth_cfg_status,
    input wire auth_cfg_paid,

    input wire verify_take,
    input wire [31:0] verify_epoch, verify_prepare_id,
    input wire [7:0] verify_desc, verify_write_tag, verify_read_tag,
    input wire [63:0] verify_destination,
    input wire [1:0] verify_status,
    input wire verify_install_paid, verify_read_paid, verify_revoke_paid,
    input wire [2:0] verify_read_status,
    input wire verify_read_corrected,
    input wire [6:0] verify_bytes,
    input wire [511:0] verify_payload,

    // Exact matching payment on P243's actual c2 CFG bus. Not the P242
    // read-window revoke and not a logical P243 "policy fenced" indication.
    input wire native_revoke_pay,
    input wire [7:0] native_revoke_tag,
    input wire [1:0] native_revoke_status,
    input wire native_cfg_enable, native_cfg_allow_read, native_cfg_allow_write,
    input wire [31:0] native_cfg_base, native_cfg_end,
    input wire write_policy_fenced, write_close_complete, write_permission_live,

    input wire close_take,
    input wire [31:0] close_epoch, close_prepare_id,
    input wire [7:0] close_desc, close_install_tag, close_write_tag, close_read_tag, close_tag,
    input wire [63:0] close_base, close_end,
    input wire [1:0] close_status, close_cfg_status,
    input wire close_cfg_paid,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch, cmd_prepare_id,
    input wire [7:0] cmd_desc, cmd_install_tag, cmd_write_tag, cmd_read_tag, cmd_close_tag,

    output wire result_valid,
    input wire result_ready,
    output wire [31:0] result_epoch, result_prepare_id,
    output wire [7:0] result_desc, result_install_tag, result_write_tag, result_read_tag, result_close_tag,
    output wire [63:0] result_destination,
    output wire [511:0] result_payload,
    output wire protocol_fault
);
    localparam logic [63:0] FIRST_DST=64'h300, SECOND_DST=64'h340, END_EXCL=64'h380;
    localparam logic [1:0] OK=2'd0, INSTALLED=2'd0, REVOKED=2'd1, CLOSE_PROTOCOL=2'd2;
    localparam logic [7:0] CLOSE_XOR=8'h3d;
    typedef enum logic [3:0] {WAIT_FIRST, WAIT_AUTH, WAIT_VERIFY, WAIT_NATIVE_REVOKE,
        WAIT_CLOSE, ARMED, HOLD, DONE, DENIED, FAULTED} phase_t;
    phase_t phase_q;
    logic [31:0] first_epoch_q, epoch_q, prepare_q;
    logic [6:0] first_export_class_q, first_verify_class_q;
    logic [7:0] desc_q, install_q, write_q, read_q;
    logic [511:0] payload_q;
    logic fault_q;
    wire [7:0] expected_close = install_q ^ CLOSE_XOR;

    function automatic bit known(input logic reduced_value);
        return reduced_value===1'b0 || reduced_value===1'b1;
    endfunction

    function automatic bit separate_from_first(input logic [6:0] candidate, prior_export, prior_verify);
        return candidate!=prior_export && candidate!=prior_verify;
    endfunction

    wire live = reset===1'b0;
    wire exact_lease_shape = lease_live===1'b1 && known(^{lease_epoch,lease_prepare_id})
        && lease_epoch!=0 && lease_prepare_id!=0 && lease_epoch!=first_epoch_q;
    wire owned_lease = exact_lease_shape && lease_epoch===epoch_q && lease_prepare_id===prepare_q;
    wire first_exact = phase_q==WAIT_FIRST && first_take===1'b1
        && known(^{first_epoch,first_desc,first_export_tag,first_verify_tag})
        && first_epoch!=0 && first_destination===FIRST_DST;
    // The actual public cancel terminal belongs before any second grant.
    // Holding its offer with no payment cannot qualify or create a packet.
    wire cancel_exact = phase_q==WAIT_AUTH && cancel_take===1'b1 && exact_lease_shape
        && cancel_epoch===lease_epoch && known(^cancel_desc) && auth_take===1'b0;
    wire auth_owned = phase_q==WAIT_AUTH && auth_take===1'b1 && exact_lease_shape && cancel_take===1'b0
        && auth_epoch===lease_epoch && auth_prepare_id===lease_prepare_id
        && known(^{auth_desc,auth_install_tag,auth_status,auth_cfg_status,auth_cfg_paid})
        && separate_from_first(auth_install_tag[6:0],first_export_class_q,first_verify_class_q)
        && separate_from_first(auth_install_tag[6:0]^CLOSE_XOR[6:0],first_export_class_q,first_verify_class_q);
    wire auth_exact = auth_owned && auth_status===OK && auth_cfg_paid===1'b1 && auth_cfg_status===INSTALLED;
    wire auth_denied = auth_owned && auth_status!==OK;

    wire verify_owned = phase_q==WAIT_VERIFY && verify_take===1'b1 && owned_lease
        && verify_epoch===epoch_q && verify_prepare_id===prepare_q && verify_desc===desc_q
        && verify_destination===SECOND_DST && known(^{verify_write_tag,verify_read_tag,verify_status,
            verify_install_paid,verify_read_paid,verify_revoke_paid,verify_read_status,verify_read_corrected,verify_bytes})
        && separate_from_first(verify_write_tag[6:0],first_export_class_q,first_verify_class_q) && separate_from_first(verify_read_tag[6:0],first_export_class_q,first_verify_class_q)
        && verify_write_tag[6:0]!=install_q[6:0] && verify_write_tag[6:0]!=expected_close[6:0]
        && verify_read_tag[6:0]!=install_q[6:0] && verify_read_tag[6:0]!=expected_close[6:0]
        && verify_write_tag[6:0]!=verify_read_tag[6:0];
    wire verify_exact = verify_owned && verify_status===OK && verify_install_paid===1'b1
        && verify_read_paid===1'b1 && verify_revoke_paid===1'b1 && verify_read_status===3'd0
        && verify_read_corrected===1'b0 && verify_bytes===7'd64 && known(^verify_payload)
        && {write_policy_fenced,write_close_complete,write_permission_live}===3'b001;
    wire verify_denied = verify_owned && verify_status!==OK && verify_bytes==='0 && verify_payload==='0;

    wire closed_safe = {write_policy_fenced,write_close_complete,write_permission_live}===3'b110;
    wire native_exact = phase_q==WAIT_NATIVE_REVOKE && native_revoke_pay===1'b1
        && owned_lease && native_revoke_tag===expected_close && native_revoke_status===REVOKED
        && {native_cfg_enable,native_cfg_allow_read,native_cfg_allow_write,native_cfg_base,native_cfg_end}==='0
        && {write_policy_fenced,write_close_complete,write_permission_live}===3'b100;
    wire close_identity = close_take===1'b1 && owned_lease
        && close_epoch===epoch_q && close_prepare_id===prepare_q && close_desc===desc_q
        && close_install_tag===install_q && close_write_tag===write_q && close_read_tag===read_q
        && close_tag===expected_close && close_base===SECOND_DST && close_end===END_EXCL;
    wire close_exact = phase_q==WAIT_CLOSE && close_identity && close_status===OK
        && close_cfg_paid===1'b1 && close_cfg_status===REVOKED && closed_safe;
    // A typed abort/protocol outcome remains non-authoritative even when it
    // happened to physically remove permission. Never promote a policy fence.
    wire close_denied = close_identity && close_status===CLOSE_PROTOCOL &&
        ((phase_q==WAIT_NATIVE_REVOKE && close_cfg_paid===1'b0 && close_cfg_status===INSTALLED
            && {write_policy_fenced,write_close_complete,write_permission_live}===3'b100)
        || (phase_q==WAIT_CLOSE && close_cfg_paid===1'b1 && close_cfg_status===REVOKED && closed_safe));

    wire cmd_exact = known(^{cmd_epoch,cmd_prepare_id,cmd_desc,cmd_install_tag,cmd_write_tag,cmd_read_tag,cmd_close_tag})
        && cmd_epoch===epoch_q && cmd_prepare_id===prepare_q && cmd_desc===desc_q && cmd_install_tag===install_q
        && cmd_write_tag===write_q && cmd_read_tag===read_q && cmd_close_tag===expected_close;
    wire needs_lease = phase_q==WAIT_VERIFY || phase_q==WAIT_NATIVE_REVOKE ||
        phase_q==WAIT_CLOSE || phase_q==ARMED || phase_q==HOLD;
    wire bad = independent_fault!==1'b0 || !known(cmd_valid)
        || (first_take!==1'b0 && !first_exact) || (cancel_take!==1'b0 && !cancel_exact)
        || (auth_take!==1'b0 && !(auth_exact || auth_denied))
        || (verify_take!==1'b0 && !(verify_exact || verify_denied))
        || (native_revoke_pay!==1'b0 && !native_exact) || (close_take!==1'b0 && !(close_exact || close_denied))
        || (needs_lease && !owned_lease)
        || (phase_q==WAIT_NATIVE_REVOKE && write_close_complete!==1'b0)
        || ((phase_q==WAIT_CLOSE || phase_q==ARMED || phase_q==HOLD) && !closed_safe)
        || (phase_q==ARMED && cmd_valid===1'b1 && !cmd_exact)
        || (phase_q==HOLD && !known(result_ready));

    assign cmd_ready = live && phase_q==ARMED && owned_lease && closed_safe && cmd_exact && !bad && !fault_q;
    wire cmd_take = cmd_ready && cmd_valid===1'b1;
    assign result_valid = live && phase_q==HOLD;
    assign result_epoch = result_valid ? epoch_q : '0;
    assign result_prepare_id = result_valid ? prepare_q : '0;
    assign result_desc = result_valid ? desc_q : '0;
    assign result_install_tag = result_valid ? install_q : '0;
    assign result_write_tag = result_valid ? write_q : '0;
    assign result_read_tag = result_valid ? read_q : '0;
    assign result_close_tag = result_valid ? expected_close : '0;
    assign result_destination = result_valid ? SECOND_DST : '0;
    assign result_payload = result_valid ? payload_q : '0;
    wire result_take = result_valid && result_ready===1'b1;
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset===1'b1) begin
            phase_q<=WAIT_FIRST;
            {first_epoch_q,first_export_class_q,first_verify_class_q,epoch_q,prepare_q,desc_q,
                install_q,write_q,read_q,payload_q,fault_q}<='0;
        end else if (live) begin
            if (bad) fault_q<=1'b1;
            // Once VALID is observable, a later fault or cancel cannot erase
            // the host's owed exact packet. Only a new exact READY pays it.
            if (phase_q==HOLD) begin
                if (result_take) begin payload_q<='0; phase_q<=DONE; end
            end else if (phase_q!=DONE) begin
                if (bad || fault_q) begin payload_q<='0; phase_q<=FAULTED; end
                else case (phase_q)
                    WAIT_FIRST: if (first_exact) begin
                        {first_epoch_q,first_export_class_q,first_verify_class_q}
                            <={first_epoch,first_export_tag[6:0],first_verify_tag[6:0]};
                        phase_q<=WAIT_AUTH;
                    end
                    WAIT_AUTH: if (cancel_exact || auth_denied) phase_q<=DENIED;
                        else if (auth_exact) begin
                            {epoch_q,prepare_q,desc_q,install_q}<={auth_epoch,auth_prepare_id,auth_desc,auth_install_tag};
                            phase_q<=WAIT_VERIFY;
                        end
                    WAIT_VERIFY: if (verify_denied) phase_q<=DENIED;
                        else if (verify_exact) begin
                            {write_q,read_q,payload_q}<={verify_write_tag,verify_read_tag,verify_payload};
                            phase_q<=WAIT_NATIVE_REVOKE;
                        end
                    WAIT_NATIVE_REVOKE: if (close_denied) begin payload_q<='0;phase_q<=DENIED;end
                        else if (native_exact) phase_q<=WAIT_CLOSE;
                    WAIT_CLOSE: if (close_denied) begin payload_q<='0;phase_q<=DENIED;end
                        else if (close_exact) phase_q<=ARMED;
                    ARMED: if (cmd_take) phase_q<=HOLD;
                    DENIED,FAULTED: ;
                    default: begin payload_q<='0;phase_q<=FAULTED;fault_q<=1'b1;end
                endcase
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        $rose(result_valid) |-> $past(cmd_take && closed_safe && owned_lease && !bad));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        result_valid && result_ready!==1'b1 |=> result_valid &&
        $stable({result_epoch,result_prepare_id,result_desc,result_install_tag,result_write_tag,
            result_read_tag,result_close_tag,result_destination,result_payload}));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        result_take |=> !result_valid && !cmd_ready);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        phase_q==DONE |=> phase_q==DONE && !result_valid && !cmd_ready);
`endif
endmodule
