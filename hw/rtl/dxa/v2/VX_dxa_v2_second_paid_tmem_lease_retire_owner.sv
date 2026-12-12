// SPDX-License-Identifier: Apache-2.0

// Retire the second lifetime of the existing fixed stock TMEM handle only.
// Observe native allocation/query and paid result-chain identities without
// sending raw allocator commands, using the same stock retire endpoint.
module VX_dxa_v2_second_paid_tmem_lease_retire_owner
    import VX_tmem_pkg::*;
(
    input wire clk, reset, independent_fault,
    input wire backend_quiet, stock_route_owned,
    input wire allocation_live, confirmed_lease,
    input wire [31:0] confirmed_epoch, confirmed_prepare_id,

    input wire first_retire_take,
    input wire [31:0] first_retire_epoch, first_retire_id,
    input wire [1:0] first_retire_status, first_retire_seen,
    input wire second_boot_take,
    input wire [31:0] second_boot_epoch,
    input wire prepare_cmd_take,
    input wire [31:0] prepare_cmd_id,
    input wire prepare_take,
    input wire [31:0] prepare_id,
    input wire [1:0] prepare_status, prepare_seen,
    input tmem_status_e prepare_alloc_status, prepare_query_status,

    // Passive observation of the same dedicated allocator used by the
    // stock lease owner. Its native response is a registered pulse, not
    // a held public READY/VALID response.
    input wire native_stock_take,
    input wire [2:0] native_stock_op,
    input tmem_alloc_req_t native_stock_req,
    input tmem_alloc_rsp_t native_stock_rsp,
    input wire native_query_valid,
    input tmem_region_entry_t native_query_entry,

    input wire auth_take,
    input wire [31:0] auth_epoch, auth_prepare_id,
    input wire [7:0] auth_desc, auth_install_tag,
    input wire [1:0] auth_status, auth_cfg_status,
    input wire auth_cfg_paid,

    input wire c3_revoke_take,
    input wire [1:0] c3_revoke_status,
    input wire [7:0] c3_revoke_tag,
    input wire c3_enable, c3_allow_read, c3_allow_write,
    input wire [31:0] c3_base, c3_end,
    input wire verify_take,
    input wire [31:0] verify_epoch, verify_prepare_id,
    input wire [7:0] verify_desc, verify_write_tag, verify_read_tag,
    input wire [63:0] verify_destination,
    input wire [1:0] verify_status,
    input wire verify_install_paid, verify_read_paid, verify_revoke_paid,
    input wire [2:0] verify_read_status,
    input wire verify_corrected,
    input wire [6:0] verify_bytes,

    input wire c2_revoke_take,
    input wire [1:0] c2_revoke_status,
    input wire [7:0] c2_revoke_tag,
    input wire c2_enable, c2_allow_read, c2_allow_write,
    input wire [31:0] c2_base, c2_end,
    input wire write_fenced, write_window_closed, write_permission_live,
    input wire write_close_take,
    input wire [31:0] write_close_epoch, write_close_prepare_id,
    input wire [7:0] write_close_desc, write_close_install_tag,
    input wire [7:0] write_close_write_tag, write_close_read_tag, write_close_tag,
    input wire [63:0] write_close_base, write_close_end,
    input wire [1:0] write_close_status, write_close_cfg_status,
    input wire write_close_cfg_paid,

    input wire second_host_take,
    input wire [31:0] second_host_epoch, second_host_prepare_id,
    input wire [7:0] second_host_desc, second_host_install_tag,
    input wire [7:0] second_host_write_tag, second_host_read_tag, second_host_close_tag,
    input wire [63:0] second_host_destination,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch, cmd_prepare_id,
    input wire [7:0] cmd_desc,
    input wire [TMEM_REGION_ID_W-1:0] cmd_region,
    input wire [4:0] cmd_owner,

    // Keep the actual stock transport pinned after a lower offer is
    // exposed. Its sole real command field is the confirmed prepare ID.
    output wire lower_valid,
    input wire lower_ready,
    output wire [31:0] lower_id,
    output wire lower_drained,
    input wire lower_rsp_valid,
    output wire lower_rsp_ready,
    input wire [31:0] lower_rsp_id,
    input wire [1:0] lower_rsp_status, lower_rsp_seen,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_epoch, rsp_prepare_id,
    output wire [7:0] rsp_desc,
    output wire [TMEM_REGION_ID_W-1:0] rsp_region,
    output wire [4:0] rsp_owner,
    output wire [1:0] rsp_status, rsp_raw_stock_seen,
    output wire rsp_lower_paid,
    output wire lease_fenced, raw_empty_proven, reuse_permitted,
    output wire protocol_fault
);
    localparam [TMEM_REGION_ID_W-1:0] REGION=TMEM_REGION_ID_W'(1);
    localparam [4:0] OWNER=5'd2;
    localparam [63:0] BASE=64'h340, END_EXCL=64'h380;
    localparam [1:0] OK=2'd0, REVOKED=2'd1, PROTOCOL=2'd3;
    localparam [2:0] ALLOC=3'd0, DEALLOC=3'd1, QUERY=3'd2;
    localparam tmem_alloc_req_t STOCK_REQUEST='{
        is_dealloc:1'b0, region_id:REGION, col_offset:'0, num_columns:10'd64,
        num_rows:8'd32, swizzle:TMEM_SWIZZLE_NONE, double_buf_en:1'b0, owner_warp:OWNER
    };
    localparam tmem_region_entry_t STOCK_REGION='{
        allocated:1'b1, active_buf:1'b0, double_buf_en:1'b0, region_id:REGION,
        col_offset:'0, num_columns:10'd64, num_rows:8'd32, swizzle:TMEM_SWIZZLE_NONE,
        owner_warp:OWNER, granule_mask:TMEM_NUM_ALLOC_UNITS'(3)
    };
    typedef enum logic [4:0] {WAIT_FIRST, WAIT_BOOT, WAIT_PREPARE_CMD, WAIT_ALLOC, WAIT_ALLOC_ACK, WAIT_QUERY, WAIT_QUERY_ACK,
        WAIT_PREPARE, WAIT_CONFIRM, WAIT_AUTH, WAIT_C3, WAIT_VERIFY, WAIT_C2, WAIT_WRITE_CLOSE, WAIT_HOST,
        ARMED, OFFER, WAIT_LOWER, REPORT, SETTLE, SEALED, PARK} phase_t;
    typedef enum logic [2:0] {FREE_REQ, FREE_ACK, EMPTY_REQ, EMPTY_ACK, RAW_DONE, RAW_BAD} raw_phase_t;
    phase_t phase_q;
    raw_phase_t raw_q;
    logic [31:0] old_epoch_q, old_prepare_q, epoch_q, prepare_q;
    logic [7:0] desc_q, install_q, write_q, read_q, c3_q;
    logic [1:0] stock_seen_q, status_q;
    logic quiet_q, fenced_q, fault_q, held_q, refused_q, lower_paid_q;
    logic free_accepted_q, empty_accepted_q, empty_invalid_q;

    function automatic bit known(input logic parity);
        return parity===1'b0 || parity===1'b1;
    endfunction
    function automatic tmem_alloc_req_t request_shape(input logic freeing);
        tmem_alloc_req_t r;
        r=STOCK_REQUEST; r.is_dealloc=freeing; return r;
    endfunction

    wire live=reset===1'b0;
    wire native_idle=native_stock_take===1'b0 && native_stock_rsp.valid===1'b0 && native_query_valid===1'b0;
    wire pending_release=phase_q==WAIT_LOWER;
    wire good_first=phase_q==WAIT_FIRST && first_retire_take===1'b1 && allocation_live===1'b0 && native_idle
        && known(^{first_retire_epoch,first_retire_id}) && first_retire_id!=0 && first_retire_epoch!=0
        && first_retire_status===OK && first_retire_seen===2'b11;
    wire good_boot=phase_q==WAIT_BOOT && second_boot_take===1'b1 && allocation_live===1'b0
        && known(^second_boot_epoch) && second_boot_epoch>old_epoch_q;
    wire good_prepare_cmd=phase_q==WAIT_PREPARE_CMD && prepare_cmd_take===1'b1 && allocation_live===1'b0
        && known(^prepare_cmd_id) && prepare_cmd_id>old_prepare_q;
    wire exact_lease=allocation_live===1'b1 && confirmed_lease===1'b1
        && confirmed_epoch===epoch_q && confirmed_prepare_id===prepare_q;

    wire native_offer=native_stock_take===1'b1 && native_stock_rsp.valid===1'b0 && native_query_valid===1'b0;
    wire setup_alloc_req=phase_q==WAIT_ALLOC && native_offer && native_stock_op===ALLOC
        && native_stock_req===STOCK_REQUEST && allocation_live===1'b0;
    wire setup_query_req=phase_q==WAIT_QUERY && native_offer && native_stock_op===QUERY
        && native_stock_req===STOCK_REQUEST && allocation_live===1'b0;
    wire allocated_header=native_stock_rsp.valid===1'b1 && native_stock_rsp.status===TMEM_STATUS_OK
        && native_stock_rsp.region_id===REGION && native_stock_rsp.col_offset==='0
        && native_stock_rsp.buf_b_col_offset==='0 && native_stock_rsp.num_columns===10'd64
        && native_stock_take===1'b0;
    wire setup_alloc_ack=phase_q==WAIT_ALLOC_ACK && allocated_header && native_query_valid===1'b0;
    wire setup_query_ack=phase_q==WAIT_QUERY_ACK && allocated_header && native_query_valid===1'b1
        && native_query_entry===STOCK_REGION;
    wire good_prepare=phase_q==WAIT_PREPARE && prepare_take===1'b1 && allocation_live===1'b0
        && prepare_id===prepare_q && prepare_status===OK && prepare_seen===2'b11
        && prepare_alloc_status===TMEM_STATUS_OK && prepare_query_status===TMEM_STATUS_OK;

    wire auth_owned=phase_q==WAIT_AUTH && auth_take===1'b1 && exact_lease
        && auth_epoch===epoch_q && auth_prepare_id===prepare_q && known(^{auth_desc,auth_install_tag,auth_status});
    wire good_auth=auth_owned && auth_status===OK && auth_cfg_status===OK && auth_cfg_paid===1'b1;
    wire auth_denied=auth_owned && auth_status!==OK;
    wire good_c3=phase_q==WAIT_C3 && c3_revoke_take===1'b1 && exact_lease
        && c3_revoke_status===REVOKED && known(^c3_revoke_tag)
        && {c3_enable,c3_allow_read,c3_allow_write,c3_base,c3_end}==='0;
    wire [7:0] close_tag=install_q^8'h3d;
    wire verify_owned=(phase_q==WAIT_C3 || phase_q==WAIT_VERIFY) && verify_take===1'b1 && exact_lease
        && verify_epoch===epoch_q && verify_prepare_id===prepare_q && verify_desc===desc_q
        && verify_destination===BASE && known(^{verify_write_tag,verify_read_tag,verify_status})
        && verify_write_tag[6:0]!=verify_read_tag[6:0]
        && verify_write_tag[6:0]!=install_q[6:0] && verify_write_tag[6:0]!=close_tag[6:0]
        && verify_read_tag[6:0]!=install_q[6:0] && verify_read_tag[6:0]!=close_tag[6:0];
    wire good_verify=verify_owned && phase_q==WAIT_VERIFY && verify_status===OK && verify_read_status===3'd0
        && {verify_install_paid,verify_read_paid,verify_revoke_paid,verify_corrected}===4'b1110
        && verify_bytes===7'd64 && (verify_read_tag^8'h20)===c3_q && c3_q[6:0]!=close_tag[6:0];
    wire verify_denied=verify_owned && verify_status!==OK && verify_bytes==='0
        && (phase_q==WAIT_C3 ? verify_revoke_paid===1'b0 :
            verify_revoke_paid===1'b1 && (verify_read_tag^8'h20)===c3_q);
    wire good_c2=phase_q==WAIT_C2 && c2_revoke_take===1'b1 && exact_lease
        && c2_revoke_status===REVOKED && c2_revoke_tag===close_tag
        && {c2_enable,c2_allow_read,c2_allow_write,c2_base,c2_end}==='0
        && {write_fenced,write_window_closed,write_permission_live}===3'b100;
    wire windows_closed={write_fenced,write_window_closed,write_permission_live}===3'b110;
    wire write_close_owned=(phase_q==WAIT_C2 || phase_q==WAIT_WRITE_CLOSE)
        && write_close_take===1'b1 && exact_lease
        && write_close_epoch===epoch_q && write_close_prepare_id===prepare_q && write_close_desc===desc_q
        && write_close_install_tag===install_q && write_close_write_tag===write_q && write_close_read_tag===read_q
        && write_close_tag===close_tag && write_close_base===BASE && write_close_end===END_EXCL;
    wire good_write_close=write_close_owned && phase_q==WAIT_WRITE_CLOSE && windows_closed
        && write_close_status===OK && write_close_cfg_status===REVOKED && write_close_cfg_paid===1'b1;
    wire write_close_denied=write_close_owned && write_close_status===2'd2
        && (phase_q==WAIT_C2 ? write_close_cfg_paid===1'b0 && write_close_cfg_status===OK
            && {write_fenced,write_window_closed,write_permission_live}===3'b100 :
            windows_closed && write_close_cfg_paid===1'b1 && write_close_cfg_status===REVOKED);
    wire good_host=phase_q==WAIT_HOST && second_host_take===1'b1 && exact_lease && windows_closed
        && second_host_epoch===epoch_q && second_host_prepare_id===prepare_q && second_host_desc===desc_q
        && second_host_install_tag===install_q && second_host_write_tag===write_q && second_host_read_tag===read_q
        && second_host_close_tag===close_tag && second_host_destination===BASE;
    wire good_cmd=cmd_epoch===epoch_q && cmd_prepare_id===prepare_q && cmd_desc===desc_q
        && cmd_region===REGION && cmd_owner===OWNER;

    wire free_request=pending_release && raw_q==FREE_REQ && native_offer && native_stock_op===DEALLOC
        && native_stock_req===request_shape(1'b1) && allocation_live===1'b0;
    wire free_ack=pending_release && raw_q==FREE_ACK && allocation_live===1'b0
        && allocated_header && native_query_valid===1'b0;
    wire empty_request=pending_release && raw_q==EMPTY_REQ && native_offer && native_stock_op===QUERY
        && native_stock_req===STOCK_REQUEST && allocation_live===1'b0;
    wire empty_ack=pending_release && raw_q==EMPTY_ACK && native_stock_take===1'b0
        && native_stock_rsp.valid===1'b1 && native_stock_rsp.status===TMEM_STATUS_NOT_ALLOCED
        && native_stock_rsp.region_id===REGION && native_stock_rsp.col_offset==='0
        && native_stock_rsp.buf_b_col_offset==='0 && native_stock_rsp.num_columns==='0
        && native_query_valid===1'b1 && native_query_entry==='0 && allocation_live===1'b0;
    wire setup_wait_ack=phase_q==WAIT_ALLOC_ACK || phase_q==WAIT_QUERY_ACK;
    wire retire_wait_ack=pending_release && (raw_q==FREE_ACK || raw_q==EMPTY_ACK);
    wire native_owned=setup_alloc_req || setup_alloc_ack || setup_query_req || setup_query_ack
        || free_request || free_ack || empty_request || empty_ack;
    // The fenced endpoint stays observable in REPORT, SETTLE, SEALED and
    // PARK. A later native transfer or unknown head can contradict a past
    // empty snapshot even when no new retirement is allowed.
    wire raw_check_active=phase_q!=WAIT_FIRST && phase_q!=SEALED && phase_q!=PARK;
    wire bad_native=!native_owned && ((raw_check_active && (!native_idle || setup_wait_ack || retire_wait_ack))
        || (fenced_q && !native_idle));

    // The held terminal belongs to a real accepted lower command, never
    // an offer with a matching cookie. A nominal lower success after an
    // actually booked but malformed QUERY can drain only diagnostically.
    wire lower_owned=pending_release && !refused_q && lower_rsp_valid===1'b1
        && lower_rsp_id===prepare_q && native_idle && allocation_live===1'b0;
    wire lower_ok_head=lower_owned && lower_rsp_status===OK && lower_rsp_seen===2'b11
        && (raw_q==RAW_DONE || (raw_q==RAW_BAD && empty_accepted_q));
    wire lower_failure=lower_owned && lower_rsp_status===PROTOCOL && !retire_wait_ack
        && (lower_rsp_seen===2'b00 || (lower_rsp_seen===2'b01 && free_accepted_q)
            || (lower_rsp_seen===2'b11 && empty_accepted_q));
    wire lower_owned_head=lower_ok_head || lower_failure;
    wire lower_foreign=lower_rsp_valid!==1'b0 && !lower_owned_head && phase_q!=WAIT_FIRST;
    wire lower_mask_bad=lower_owned_head && lower_rsp_seen!==stock_seen_q;

    // The typed historical mask never changes under backpressure. A fresh
    // native empty observation is narrower: the exact raw chain and the
    // current settled port must still agree. Existing unrelated faults
    // deny reuse without rewriting good raw history or a held packet.
    wire invalidate_empty_now=(raw_q==RAW_DONE || empty_ack)
        && (bad_native || lower_foreign || lower_mask_bad || allocation_live!==1'b0);

    wire need_live=phase_q>=WAIT_AUTH && phase_q<=OFFER;
    wire clean_route=stock_route_owned===1'b1 && backend_quiet===1'b1;
    wire bad=independent_fault!==1'b0 || bad_native || lower_foreign || lower_mask_bad || invalidate_empty_now
        || (first_retire_take!==1'b0 && !good_first)
        || (second_boot_take!==1'b0 && !good_boot) || (prepare_cmd_take!==1'b0 && !good_prepare_cmd)
        || (prepare_take!==1'b0 && !good_prepare) || (auth_take!==1'b0 && !(good_auth || auth_denied))
        || (c3_revoke_take!==1'b0 && !good_c3) || (verify_take!==1'b0 && !(good_verify || verify_denied))
        || (c2_revoke_take!==1'b0 && !good_c2)
        || (write_close_take!==1'b0 && !(good_write_close || write_close_denied))
        || (second_host_take!==1'b0 && !good_host)
        || (need_live && !exact_lease)
        || ((phase_q==WAIT_HOST || phase_q==ARMED || phase_q==OFFER || pending_release) && !windows_closed)
        || ((pending_release || (phase_q==OFFER && held_q)) && !clean_route)
        || (pending_release && allocation_live!==1'b0)
        || ((phase_q==REPORT || phase_q==SETTLE || phase_q==SEALED) && stock_seen_q==2'b11 && allocation_live!==1'b0)
        || (phase_q==ARMED && cmd_valid!==1'b0 && (cmd_valid!==1'b1 || !good_cmd));
    assign cmd_ready=live && phase_q==ARMED && quiet_q && clean_route && native_idle && good_cmd && !bad && !fault_q;
    wire book=cmd_ready && cmd_valid===1'b1;
    // The caller fences ALL new data work atomically when booked. Once a
    // lower offer is sampled, route ownership cannot be reassigned by fault.
    assign lower_valid=live && phase_q==OFFER && (held_q || (clean_route && !bad && !fault_q));
    wire lower_take=lower_valid && lower_ready===1'b1;
    assign lower_id=lower_valid ? prepare_q : '0;
    assign lower_drained=lower_valid;
    assign lower_rsp_ready=live && lower_owned_head;

    assign rsp_valid=live && phase_q==REPORT;
    assign {rsp_epoch,rsp_prepare_id,rsp_desc,rsp_region,rsp_owner}=
        rsp_valid ? {epoch_q,prepare_q,desc_q,REGION,OWNER} : '0;
    assign rsp_status=rsp_valid ? status_q : '0;
    assign rsp_raw_stock_seen=rsp_valid ? stock_seen_q : '0;
    assign rsp_lower_paid=rsp_valid && lower_paid_q;
    assign lease_fenced=live && fenced_q;
    assign raw_empty_proven=live && fenced_q && raw_q==RAW_DONE && stock_seen_q===2'b11
        && allocation_live===1'b0 && native_idle && !empty_invalid_q && !invalidate_empty_now;
    // A proof for a separate future lifetime, not permission to enqueue
    // another setup here, and certainly not proof of data zeroization.
    assign reuse_permitted=live && phase_q==SEALED && raw_empty_proven && lower_paid_q
        && status_q==OK && clean_route && windows_closed && !bad && !fault_q;
    assign protocol_fault=live && fault_q;

    always_ff @(posedge clk) begin
        if (reset===1'b1) begin
            phase_q<=WAIT_FIRST; raw_q<=FREE_REQ;
            {old_epoch_q,old_prepare_q,epoch_q,prepare_q,desc_q,install_q,write_q,read_q,c3_q,
                stock_seen_q,status_q,quiet_q,fenced_q,fault_q,held_q,refused_q,lower_paid_q,
                free_accepted_q,empty_accepted_q,empty_invalid_q}<='0;
        end else if (live) begin
            if (bad) fault_q<=1'b1;
            if (invalidate_empty_now) empty_invalid_q<=1'b1;
            quiet_q<=phase_q==ARMED && clean_route && native_idle;
            held_q<=lower_valid && !lower_take;
            if (lower_rsp_valid===1'b0) refused_q<=1'b0;
            else if (lower_foreign) refused_q<=1'b1;

            if (pending_release) begin
                if (free_request) begin free_accepted_q<=1'b1; raw_q<=FREE_ACK; end
                else if (free_ack) begin stock_seen_q[0]<=1'b1; raw_q<=EMPTY_REQ; end
                else if (empty_request) begin empty_accepted_q<=1'b1; raw_q<=EMPTY_ACK; end
                else if (empty_ack) begin stock_seen_q[1]<=1'b1; raw_q<=RAW_DONE; end
                else if (bad_native) raw_q<=RAW_BAD;
            end
            case (phase_q)
                WAIT_FIRST: if (good_first && !bad) begin
                    {old_epoch_q,old_prepare_q}<={first_retire_epoch,first_retire_id}; phase_q<=WAIT_BOOT;
                end else if (bad || fault_q) phase_q<=PARK;
                WAIT_BOOT: if (bad || fault_q) phase_q<=PARK;
                    else if (good_boot) begin epoch_q<=second_boot_epoch; phase_q<=WAIT_PREPARE_CMD; end
                WAIT_PREPARE_CMD: if (bad || fault_q) phase_q<=PARK;
                    else if (good_prepare_cmd) begin prepare_q<=prepare_cmd_id; phase_q<=WAIT_ALLOC; end
                WAIT_ALLOC: if (bad || fault_q) phase_q<=PARK;
                    else if (setup_alloc_req) phase_q<=WAIT_ALLOC_ACK;
                WAIT_ALLOC_ACK: if (setup_alloc_ack && !bad && !fault_q) phase_q<=WAIT_QUERY; else phase_q<=PARK;
                WAIT_QUERY: if (bad || fault_q) phase_q<=PARK;
                    else if (setup_query_req) phase_q<=WAIT_QUERY_ACK;
                WAIT_QUERY_ACK: if (setup_query_ack && !bad && !fault_q) phase_q<=WAIT_PREPARE; else phase_q<=PARK;
                WAIT_PREPARE: if (bad || fault_q) phase_q<=PARK;
                    else if (good_prepare) phase_q<=WAIT_CONFIRM;
                WAIT_CONFIRM: if (bad || fault_q || (confirmed_lease!==1'b0 && !exact_lease)) begin
                        phase_q<=PARK; fault_q<=1'b1;
                    end else if (exact_lease) phase_q<=WAIT_AUTH;
                WAIT_AUTH: if (bad || fault_q || auth_denied) phase_q<=PARK;
                    else if (good_auth) begin {desc_q,install_q}<={auth_desc,auth_install_tag}; phase_q<=WAIT_C3; end
                WAIT_C3: if (bad || fault_q || verify_denied) phase_q<=PARK;
                    else if (good_c3) begin c3_q<=c3_revoke_tag;phase_q<=WAIT_VERIFY;end
                WAIT_VERIFY: if (bad || fault_q || verify_denied) phase_q<=PARK;
                    else if (good_verify) begin {write_q,read_q}<={verify_write_tag,verify_read_tag};phase_q<=WAIT_C2;end
                WAIT_C2: if (bad || fault_q || write_close_denied) phase_q<=PARK;
                    else if (good_c2) phase_q<=WAIT_WRITE_CLOSE;
                WAIT_WRITE_CLOSE: if (bad || fault_q || write_close_denied) phase_q<=PARK;
                    else if (good_write_close) phase_q<=WAIT_HOST;
                WAIT_HOST: if (bad || fault_q) phase_q<=PARK;
                    else if (good_host) phase_q<=ARMED;
                ARMED: if (bad || fault_q) phase_q<=PARK;
                    else if (book) begin fenced_q<=1'b1;phase_q<=OFFER;end
                OFFER: if (lower_take) begin raw_q<=FREE_REQ;phase_q<=WAIT_LOWER;end
                    else if (!lower_valid) begin status_q<=PROTOCOL;fault_q<=1'b1;phase_q<=REPORT;end
                WAIT_LOWER: if (lower_rsp_ready) begin
                    lower_paid_q<=1'b1;
                    if (!lower_ok_head || !raw_empty_proven || bad || fault_q) begin
                        status_q<=PROTOCOL;fault_q<=1'b1;
                    end
                    phase_q<=REPORT;
                end
                REPORT: if (rsp_ready===1'b1) begin
                    if (status_q==OK && !bad && !fault_q) phase_q<=SETTLE; else phase_q<=PARK;
                end
                SETTLE: if (bad || fault_q) phase_q<=PARK;
                    else if (clean_route && native_idle && allocation_live===1'b0) phase_q<=SEALED;
                SEALED,PARK: ;
                default: begin phase_q<=PARK;fault_q<=1'b1;end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        lower_valid && lower_ready!==1'b1 |=> lower_valid && $stable({lower_id,lower_drained}));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        rsp_valid && rsp_ready!==1'b1 |=> rsp_valid &&
        $stable({rsp_epoch,rsp_prepare_id,rsp_desc,rsp_region,rsp_owner,rsp_status,rsp_raw_stock_seen,rsp_lower_paid}));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        rsp_valid && rsp_status==OK |-> rsp_lower_paid && rsp_raw_stock_seen==2'b11);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        $rose(rsp_valid) && rsp_status==OK |-> $past(lower_rsp_ready && lower_ok_head && raw_empty_proven && !bad && !fault_q));
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        invalidate_empty_now |-> !raw_empty_proven);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        empty_invalid_q |=> empty_invalid_q && !raw_empty_proven);
    assert property (@(posedge clk) disable iff (reset!==1'b0)
        reuse_permitted |-> !allocation_live && lease_fenced && raw_empty_proven && !rsp_valid && !lower_valid);
`endif
endmodule
