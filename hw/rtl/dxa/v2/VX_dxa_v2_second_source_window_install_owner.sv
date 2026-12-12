// SPDX-License-Identifier: Apache-2.0

// Install a paired, one-use read-only aperture on the two existing
// second-source reader adapters. There is no data or boot actuator.
module VX_dxa_v2_second_source_window_install_owner #(
    parameter bit ENABLE_INSTALL = 1'b0,
    parameter bit ROLLBACK_PARTIAL = 1'b1
) (
    input wire clk, reset, independent_fault,
    input wire first_retire_take, first_close_take,
    input wire [31:0] first_retire_epoch, first_retire_prepare,
    input wire [1:0] first_retire_status, first_retire_seen,
    input wire [31:0] first_close_epoch, first_close_boot,
    input wire second_boot_take, second_mount_fire,
    input wire [31:0] second_boot_epoch,
    input wire [3:0] second_boot_status,
    input wire [7:0] second_boot_committed, second_boot_verified,
    input wire second_boot_fault_address,
    input wire second_prepare_take,
    input wire [31:0] second_prepare_id,
    input wire [1:0] second_prepare_status, second_prepare_seen,
    input wire [3:0] second_alloc_status, second_query_status,
    input wire second_lease_confirmed,
    input wire [31:0] second_lease_epoch, second_lease_prepare,
    input wire stock_route_owned, source_path_quiet,
    input wire [127:0] excluded_cfg_classes,

    input wire cmd_valid,
    output wire cmd_ready,
    input wire [31:0] cmd_epoch, cmd_prepare, cmd_base, cmd_end,
    input wire [1:0][7:0] cmd_install_tag,

    // Actual request/response observation below the per-role CFG mux.
    input wire [1:0] cfg_native_take, cfg_native_rsp_valid, cfg_native_rsp_take,
    input wire [1:0] cfg_native_enable, cfg_native_read, cfg_native_write,
    input wire [1:0][31:0] cfg_native_base, cfg_native_end,
    input wire [1:0][7:0] cfg_native_tag, cfg_native_rsp_tag,
    input wire [1:0][1:0] cfg_native_rsp_status,
    input wire [1:0] cfg_req_ready, cfg_terminal_allow,
    output wire [1:0] cfg_req_valid, cfg_rsp_ready,
    output wire [1:0] cfg_req_enable, cfg_req_read, cfg_req_write,
    output wire [1:0][31:0] cfg_req_base, cfg_req_end,
    output wire [1:0][7:0] cfg_req_tag,
    output wire cfg_pinned,
    output wire [1:0] cfg_owed, actual_install_paid, actual_rollback_paid,
    output wire [1:0] native_installed,
    output wire [127:0] reserved_cfg_classes,

    output wire rsp_valid,
    input wire rsp_ready,
    output wire [31:0] rsp_epoch, rsp_prepare,
    output wire [1:0][7:0] rsp_install_tag,
    output wire [1:0] rsp_status, rsp_install_seen, rsp_rolled_back,

    // The paired native grant isn't live source permission until the
    // separate successful typed receipt pays and settles. Consume once.
    input wire source_take,
    input wire [31:0] source_epoch, source_prepare, source_bytes,
    input wire [47:0] source_base,
    input wire [7:0] source_tag,
    output wire source_allow, source_used, close_handoff_allowed, protocol_fault
);
    localparam logic [31:0] BASE = 32'h240, END_EXCL = 32'h300;
    localparam logic [1:0] INSTALLED = 2'd0, REVOKED = 2'd1;
    localparam logic [1:0] OK = 2'd0, PROTOCOL = 2'd3;
    localparam logic [7:0] REVOKE_XOR = 8'h3d;
    typedef enum logic [3:0] {WAIT_FIRST_RETIRE, WAIT_FIRST_CLOSE, WAIT_BOOT, WAIT_PREPARE, WAIT_CONFIRM,
        ARMED, INSTALL, CLEAN, REPORT, SETTLE, SOURCE, SPENT, PARK} phase_t;
    phase_t phase_q;
    logic [31:0] old_epoch_q, old_prepare_q, old_boot_q, epoch_q, prepare_q;
    logic [1:0][7:0] tags_q;
    logic [1:0] booked_q, mapped_q, held_q, settled_q, refused_q, seen_q, live_grant_q, rolled_back_q;
    logic [1:0] status_q;
    logic fault_q, pinned_q, report_paid_q, quiet_q;

    function automatic bit known(input logic parity);
        return parity === 1'b0 || parity === 1'b1;
    endfunction
    function automatic logic [127:0] class_pair(input logic [6:0] tag);
        return (128'd1 << tag) | (128'd1 << (tag ^ REVOKE_XOR[6:0]));
    endfunction

    wire live = ENABLE_INSTALL && reset === 1'b0;
    wire first_ok = phase_q == WAIT_FIRST_RETIRE && first_retire_take === 1'b1
        && known(^{first_retire_epoch,first_retire_prepare}) && first_retire_epoch != 0 && first_retire_prepare != 0
        && {first_retire_status,first_retire_seen} === 4'b0011;
    wire close_ok = phase_q == WAIT_FIRST_CLOSE && first_close_take === 1'b1 && first_close_epoch === old_epoch_q
        && known(^first_close_boot) && first_close_boot != 0;
    wire boot_ok = phase_q == WAIT_BOOT && {second_boot_take,second_mount_fire} === 2'b11
        && known(^second_boot_epoch) && second_boot_epoch > old_epoch_q && second_boot_epoch > old_boot_q
        && {second_boot_status,second_boot_committed,second_boot_verified,second_boot_fault_address} === {4'd0,8'd3,8'd3,1'b0};
    wire prepare_ok = phase_q == WAIT_PREPARE && second_prepare_take === 1'b1
        && known(^second_prepare_id) && second_prepare_id > old_prepare_q
        && {second_prepare_status,second_prepare_seen,second_alloc_status,second_query_status} === 12'h300;
    wire exact_lease = second_lease_confirmed === 1'b1 && {second_lease_epoch,second_lease_prepare} === {epoch_q,prepare_q};

    wire [127:0] planned0 = class_pair(cmd_install_tag[0][6:0]);
    wire [127:0] planned1 = class_pair(cmd_install_tag[1][6:0]);
    wire [127:0] reserved = class_pair(tags_q[0][6:0]) | class_pair(tags_q[1][6:0]);
    wire have_exclusions = known(^excluded_cfg_classes) && excluded_cfg_classes != '0;
    wire namespace_ok = have_exclusions && (excluded_cfg_classes & reserved) === '0;
    wire command_ok = {cmd_epoch,cmd_prepare,cmd_base,cmd_end} === {epoch_q,prepare_q,BASE,END_EXCL}
        && known(^cmd_install_tag) && (planned0 & planned1) === '0 && ((planned0 | planned1) & 128'd1) === '0
        && have_exclusions && ((planned0 | planned1) & excluded_cfg_classes) === '0;
    wire route_ok = stock_route_owned === 1'b1 && source_path_quiet === 1'b1;
    wire cfg_idle = {cfg_native_take,cfg_native_rsp_valid,cfg_native_rsp_take} === '0;
    wire installing = phase_q == INSTALL;
    wire cleaning = phase_q == CLEAN;
    wire observing = phase_q != SPENT;
    wire [1:0] issue_take, native_mapped, owned_head, native_pay, skipped, bad_req, bad_rsp, bad_pay, bad_status;
    wire [1:0] have_terminal = settled_q | native_pay | skipped;
    wire [1:0] install_seen_after = seen_q | actual_install_paid;
    wire [1:0] grants_after = (live_grant_q | (native_pay &
        {cfg_native_rsp_status[1] === INSTALLED, cfg_native_rsp_status[0] === INSTALLED}))
        & ~actual_rollback_paid;
    wire [1:0] cleanup_needed = live_grant_q;
    wire [1:0] cleanup_after = rolled_back_q | actual_rollback_paid;
    wire lineage_fault = (first_retire_take !== 1'b0 && !first_ok) || (first_close_take !== 1'b0 && !close_ok)
        || ({second_boot_take,second_mount_fire} !== 2'b00 && !boot_ok)
        || (second_prepare_take !== 1'b0 && !prepare_ok)
        || (phase_q == WAIT_CONFIRM && second_lease_confirmed !== 1'b0 && !exact_lease);
    wire required_lease = phase_q == ARMED || phase_q == INSTALL || phase_q == SETTLE || phase_q == SOURCE
        || (phase_q == REPORT && status_q == OK);
    wire core_fault = independent_fault !== 1'b0 || lineage_fault || (required_lease && !exact_lease)
        || (pinned_q && phase_q != SPENT && (!route_ok || !namespace_ok))
        || (phase_q == ARMED && cmd_valid !== 1'b0 && (cmd_valid !== 1'b1 || !command_ok));
    wire block_install = fault_q || core_fault || !route_ok || !namespace_ok || (|bad_rsp) || (|bad_status);
    wire [48:0] limit = {1'b0,source_base} + {17'd0,source_bytes};
    wire source_match = {source_epoch,source_prepare} === {epoch_q,prepare_q}
        && known(^{source_tag,source_base,source_bytes}) && source_bytes != 0
        && source_base >= 48'(BASE) && limit <= 49'(END_EXCL);
    // No feedback from the source acceptance itself into the compound
    // admission READY. Speculative/foreign takes still latch a diagnostic.
    // SOURCE follows a paid and clean registered SETTLE. The installer
    // cannot emit CFG in SOURCE, and the bound mux still selects it.
    // Only registered stock response presence has a same-edge veto;
    // post-mux CFG-take diagnostics must not loop via source_take to the closer.
    wire source_clean = !fault_q && !core_fault && cfg_native_rsp_valid === 2'b00
        && route_ok && exact_lease && namespace_ok;
    assign source_allow = live && phase_q == SOURCE && source_match && source_clean;
    wire consume_exact = source_take === 1'b1 && source_allow;
    wire fault_now = core_fault || (observing && ((|bad_req) || (|bad_rsp) || (|bad_pay) || (|bad_status)))
        || (source_take !== 1'b0 && !consume_exact);
    wire fault_active = fault_now || fault_q;
    assign cmd_ready = live && phase_q == ARMED && quiet_q && command_ok && route_ok && cfg_idle && !fault_active;
    wire book = cmd_ready && cmd_valid === 1'b1;

    assign cfg_pinned = live && pinned_q && phase_q != SPENT;
    assign cfg_owed = live && (installing || cleaning) ? booked_q & ~settled_q : '0;
    // This is the installer-owned mask, not a close witness after handoff.
    assign native_installed = cfg_pinned ? live_grant_q : '0;
    assign reserved_cfg_classes = live && pinned_q ? reserved : '0;
    assign source_used = live && phase_q == SPENT;
    assign close_handoff_allowed = source_used && !fault_active;
    assign protocol_fault = live && fault_q;

    for (genvar g=0; g<2; ++g) begin : g_lane
        wire [7:0] intended_tag = tags_q[g] ^ (cleaning ? REVOKE_XOR : 8'd0);
        wire target = installing || (cleaning && cleanup_needed[g]);
        // An independently verified canonical disable may be offered
        // during partial-install quarantine. Unsafe mapping or nonquiet
        // data waits fail-closed; it cannot reopen or drop older debt.
        wire offer_safe = installing ? !block_install : (route_ok && namespace_ok);
        assign cfg_req_valid[g] = live && target && !booked_q[g] && !settled_q[g]
            && (held_q[g] || offer_safe);
        assign cfg_req_enable[g] = cfg_req_valid[g] && installing;
        assign cfg_req_read[g] = cfg_req_enable[g];
        assign cfg_req_write[g] = 1'b0;
        assign cfg_req_base[g] = cfg_req_enable[g] ? BASE : '0;
        assign cfg_req_end[g] = cfg_req_enable[g] ? END_EXCL : '0;
        assign cfg_req_tag[g] = cfg_req_valid[g] ? intended_tag : '0;
        assign issue_take[g] = cfg_req_valid[g] && cfg_req_ready[g] === 1'b1;
        assign native_mapped[g] = issue_take[g] && cfg_native_take[g] === 1'b1
            && {cfg_native_enable[g],cfg_native_read[g],cfg_native_write[g],cfg_native_base[g],cfg_native_end[g],cfg_native_tag[g]}
            === {cfg_req_enable[g],cfg_req_read[g],cfg_req_write[g],cfg_req_base[g],cfg_req_end[g],intended_tag};

        assign owned_head[g] = (installing || cleaning) && booked_q[g] && !settled_q[g] && !refused_q[g]
            && cfg_native_rsp_valid[g] === 1'b1 && cfg_native_rsp_tag[g] === intended_tag
            && known(^cfg_native_rsp_status[g]);
        assign cfg_rsp_ready[g] = live && owned_head[g] && cfg_terminal_allow[g] === 1'b1;
        assign native_pay[g] = cfg_rsp_ready[g] && cfg_native_rsp_take[g] === 1'b1;
        assign actual_install_paid[g] = installing && native_pay[g] && mapped_q[g] && cfg_native_rsp_status[g] === INSTALLED;
        assign actual_rollback_paid[g] = cleaning && native_pay[g] && mapped_q[g] && cfg_native_rsp_status[g] === REVOKED;
        assign skipped[g] = (installing && !booked_q[g] && !settled_q[g] && !cfg_req_valid[g])
            || (cleaning && !cleanup_needed[g] && !booked_q[g]);
        // Current post-mux auditing must not return to the request VALID
        // on the same combinational edge. The fault commits at the edge.
        assign bad_req[g] = (cfg_native_take[g] !== 1'b0 || issue_take[g]) && !native_mapped[g];
        assign bad_rsp[g] = cfg_native_rsp_valid[g] !== 1'b0 && !owned_head[g];
        assign bad_pay[g] = cfg_native_rsp_take[g] !== 1'b0 && !native_pay[g];
        assign bad_status[g] = owned_head[g]
            && cfg_native_rsp_status[g] !== (installing ? INSTALLED : REVOKED);
    end

    assign rsp_valid = live && phase_q == REPORT;
    assign {rsp_epoch,rsp_prepare,rsp_install_tag,rsp_status,rsp_install_seen,rsp_rolled_back} = rsp_valid
        ? {epoch_q,prepare_q,tags_q,status_q,seen_q,rolled_back_q} : '0;
    wire pay = rsp_valid && rsp_ready === 1'b1;
    wire cleanup_possible = ROLLBACK_PARTIAL && grants_after != 0;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            phase_q <= WAIT_FIRST_RETIRE;
            {old_epoch_q,old_prepare_q,old_boot_q,epoch_q,prepare_q,tags_q,booked_q,mapped_q,held_q,settled_q,
             refused_q,seen_q,live_grant_q,rolled_back_q,status_q,fault_q,pinned_q,report_paid_q,quiet_q} <= '0;
        end else if (live) begin
            fault_q <= fault_active;
            quiet_q <= phase_q == ARMED && route_ok && cfg_idle && exact_lease;
            held_q <= cfg_req_valid & ~issue_take;
            for (int i=0; i<2; ++i) begin
                if (cfg_native_rsp_valid[i] === 1'b0) refused_q[i] <= 1'b0;
                else if (bad_rsp[i]) refused_q[i] <= 1'b1;
            end
            if (installing || cleaning) begin
                booked_q <= booked_q | issue_take;
                mapped_q <= mapped_q | native_mapped;
                settled_q <= have_terminal;
                seen_q <= install_seen_after;
                live_grant_q <= grants_after;
                rolled_back_q <= cleanup_after;
            end

            case (phase_q)
                WAIT_FIRST_RETIRE: if (fault_active) phase_q <= PARK;
                    else if (first_ok) begin
                        {old_epoch_q,old_prepare_q} <= {first_retire_epoch,first_retire_prepare};
                        phase_q <= WAIT_FIRST_CLOSE;
                    end
                WAIT_FIRST_CLOSE: if (fault_active) phase_q <= PARK;
                    else if (close_ok) begin old_boot_q <= first_close_boot; phase_q <= WAIT_BOOT; end
                WAIT_BOOT: if (fault_active) phase_q <= PARK;
                    else if (boot_ok) begin epoch_q <= second_boot_epoch; phase_q <= WAIT_PREPARE; end
                WAIT_PREPARE: if (fault_active) phase_q <= PARK;
                    else if (prepare_ok) begin prepare_q <= second_prepare_id; phase_q <= WAIT_CONFIRM; end
                WAIT_CONFIRM: if (fault_active) phase_q <= PARK;
                    else if (exact_lease) phase_q <= ARMED;
                ARMED: if (fault_active) phase_q <= PARK;
                    else if (book) begin tags_q <= cmd_install_tag; pinned_q <= 1'b1; phase_q <= INSTALL; end
                INSTALL: if (have_terminal === 2'b11) begin
                    if (install_seen_after === 2'b11 && !fault_active) phase_q <= REPORT;
                    else begin
                        status_q <= PROTOCOL;
                        if (cleanup_possible) begin
                            {booked_q,mapped_q,held_q,settled_q,refused_q} <= '0;
                            phase_q <= CLEAN;
                        end else phase_q <= REPORT;
                    end
                end
                CLEAN: if (have_terminal === 2'b11) begin
                    if (report_paid_q) phase_q <= PARK;
                    else phase_q <= REPORT;
                end
                REPORT: if (pay) begin
                    report_paid_q <= 1'b1;
                    if (status_q == OK && !fault_active) phase_q <= SETTLE;
                    else if (status_q == OK && cleanup_possible) begin
                        {booked_q,mapped_q,held_q,settled_q,refused_q} <= '0;
                        phase_q <= CLEAN;
                    end else phase_q <= PARK;
                end
                SETTLE,SOURCE: if (fault_active) begin
                        if (cleanup_possible) begin
                            {booked_q,mapped_q,held_q,settled_q,refused_q} <= '0;
                            phase_q <= CLEAN;
                        end else phase_q <= PARK;
                    end else if (consume_exact) phase_q <= SPENT;
                    else phase_q <= SOURCE;
                SPENT, PARK: ;
                default: begin phase_q <= PARK; fault_q <= 1'b1; end
            endcase
        end
    end

`ifdef ASSERTIONS
    for (genvar g=0; g<2; ++g) begin : g_contract
        assert property (@(posedge clk) disable iff (!live)
            cfg_req_valid[g] && !issue_take[g] |=> cfg_req_valid[g] && $stable({
                cfg_req_tag[g],cfg_req_enable[g],cfg_req_read[g],cfg_req_write[g],cfg_req_base[g],cfg_req_end[g]}));
        assert property (@(posedge clk) disable iff (!live)
            actual_rollback_paid[g] |-> !source_allow && !source_used && cfg_owed[g]);
        assert property (@(posedge clk) disable iff (!live)
            actual_install_paid[g] |-> cfg_owed[g] && cfg_native_rsp_take[g] && cfg_pinned);
    end
    assert property (@(posedge clk) disable iff (!live)
        rsp_valid && !pay |=> rsp_valid &&
        $stable({rsp_epoch,rsp_prepare,rsp_install_tag,rsp_status,rsp_install_seen,rsp_rolled_back}));
    assert property (@(posedge clk) disable iff (!live)
        source_allow |-> native_installed == 2'b11 && report_paid_q && cfg_owed == 2'b00 && !rsp_valid);
    assert property (@(posedge clk) disable iff (!live)
        source_used |=> source_used && !source_allow && cfg_req_valid == 2'b00);
`endif
endmodule
