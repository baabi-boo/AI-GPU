// SPDX-License-Identifier: Apache-2.0
module tb_second_source_window_install #(parameter bit CHECK_NO_ROLLBACK=1'b0);
    localparam logic [15:0] INSTALL_TAGS = {8'hdb,8'hd8};
    localparam logic [15:0] DISABLE_TAGS = {8'he6,8'he5};
    localparam logic [127:0] FOUR_CLASSES =
        (128'd1 << 7'h58) | (128'd1 << 7'h5b) | (128'd1 << 7'h65) | (128'd1 << 7'h66);
    logic clk=0, reset, independent_fault;
    logic first_retire_take, first_close_take;
    logic [31:0] first_retire_epoch, first_retire_prepare;
    logic [1:0] first_retire_status, first_retire_seen;
    logic [31:0] first_close_epoch, first_close_boot;
    logic second_boot_take, second_mount_fire;
    logic [31:0] second_boot_epoch;
    logic [3:0] second_boot_status;
    logic [7:0] second_boot_committed, second_boot_verified;
    logic second_boot_fault_address, second_prepare_take;
    logic [31:0] second_prepare_id;
    logic [1:0] second_prepare_status, second_prepare_seen;
    logic [3:0] second_alloc_status, second_query_status;
    logic second_lease_confirmed;
    logic [31:0] second_lease_epoch, second_lease_prepare;
    logic stock_route_owned, source_path_quiet;
    logic [127:0] excluded_cfg_classes;
    logic cmd_valid;
    wire cmd_ready;
    logic [31:0] cmd_epoch, cmd_prepare, cmd_base, cmd_end;
    logic [1:0][7:0] cmd_install_tag;
    wire [1:0] cfg_native_take, cfg_native_rsp_valid, cfg_native_rsp_take;
    wire [1:0] cfg_native_enable, cfg_native_read, cfg_native_write;
    wire [1:0][31:0] cfg_native_base, cfg_native_end;
    wire [1:0][7:0] cfg_native_tag, cfg_native_rsp_tag;
    wire [1:0][1:0] cfg_native_rsp_status;
    wire [1:0] cfg_req_ready;
    logic [1:0] cfg_terminal_allow;
    wire [1:0] cfg_req_valid, cfg_rsp_ready, cfg_req_enable, cfg_req_read, cfg_req_write;
    wire [1:0][31:0] cfg_req_base, cfg_req_end;
    wire [1:0][7:0] cfg_req_tag;
    wire cfg_pinned;
    wire [1:0] cfg_owed, actual_install_paid, actual_rollback_paid, native_installed;
    wire [127:0] reserved_cfg_classes;
    wire rsp_valid;
    logic rsp_ready;
    wire [31:0] rsp_epoch, rsp_prepare;
    wire [1:0][7:0] rsp_install_tag;
    wire [1:0] rsp_status, rsp_install_seen, rsp_rolled_back;
    logic source_take;
    logic [31:0] source_epoch, source_prepare, source_bytes;
    logic [47:0] source_base;
    logic [7:0] source_tag;
    wire source_allow, source_used, close_handoff_allowed, protocol_fault;
    logic [1:0] allow_req;

    int checks=0, cases=0, reports=0;
    int install_requests[2], rollback_requests[2], install_pays[2], rollback_pays[2];
    wire [85:0] receipt = {rsp_epoch,rsp_prepare,rsp_install_tag,rsp_status,rsp_install_seen,rsp_rolled_back};
    logic [85:0] held_receipt;
    VX_dxa_v2_second_source_window_install_owner #(.ENABLE_INSTALL(1'b1), .ROLLBACK_PARTIAL(!CHECK_NO_ROLLBACK)) dut (.*);
    always #5 clk = !clk;
    always @(posedge clk) begin
        if (reset) begin
            reports <= 0;
            for (int i=0;i<2;++i) begin
                install_requests[i]<=0; rollback_requests[i]<=0;
                install_pays[i]<=0; rollback_pays[i]<=0;
            end
        end else begin
            if (rsp_valid && rsp_ready===1'b1) reports <= reports+1;
            for (int i=0;i<2;++i) begin
                if (cfg_native_take[i]===1'b1 && cfg_pinned) begin
                    if (cfg_native_enable[i]===1'b1) install_requests[i] <= install_requests[i]+1;
                    else rollback_requests[i] <= rollback_requests[i]+1;
                end
                if (actual_install_paid[i]===1'b1) install_pays[i] <= install_pays[i]+1;
                if (actual_rollback_paid[i]===1'b1) rollback_pays[i] <= rollback_pays[i]+1;
            end
        end
    end

`ifndef P246_REAL_INSTALL
    logic [1:0] native_valid_fixture, corrupt_install;
    logic [1:0][7:0] native_tag_fixture;
    logic [1:0][1:0] native_status_fixture;
    assign cfg_req_ready = allow_req;
    assign cfg_native_take = cfg_req_ready & cfg_req_valid;
    assign cfg_native_enable = cfg_req_enable;
    assign cfg_native_read = cfg_req_read;
    assign cfg_native_write = cfg_req_write;
    assign cfg_native_end = cfg_req_end;
    assign cfg_native_tag = cfg_req_tag;
    assign cfg_native_rsp_valid = native_valid_fixture;
    assign cfg_native_rsp_tag = native_tag_fixture;
    assign cfg_native_rsp_status = native_status_fixture;
    assign cfg_native_rsp_take = native_valid_fixture & cfg_rsp_ready;
    for (genvar g=0;g<2;++g)
        assign cfg_native_base[g] = (corrupt_install[g] && cfg_req_enable[g]) ? 32'h300 : cfg_req_base[g];

    wire off_ready, off_pinned, off_valid, off_allow, off_used, off_handoff, off_fault;
    wire [1:0] off_cvalid, off_cready, off_en, off_rd, off_wr, off_owed, off_paid, off_rb, off_live, off_stat, off_seen, off_rb_seen;
    wire [1:0][7:0] off_tag, off_rsp_tag;
    wire [127:0] off_reserved;
    wire [1:0][31:0] off_base, off_end;
    wire [31:0] off_epoch, off_prepare;
    VX_dxa_v2_second_source_window_install_owner disabled (
        .cmd_ready(off_ready), .cfg_req_valid(off_cvalid), .cfg_rsp_ready(off_cready), .cfg_req_enable(off_en),
        .cfg_req_read(off_rd),.cfg_req_write(off_wr),.cfg_req_base(off_base),.cfg_req_end(off_end),.cfg_req_tag(off_tag),
        .cfg_pinned(off_pinned),.cfg_owed(off_owed),.actual_install_paid(off_paid),.actual_rollback_paid(off_rb),
        .native_installed(off_live),.reserved_cfg_classes(off_reserved),.rsp_valid(off_valid),.rsp_epoch(off_epoch),
        .rsp_prepare(off_prepare),.rsp_install_tag(off_rsp_tag),.rsp_status(off_stat),.rsp_install_seen(off_seen),
        .rsp_rolled_back(off_rb_seen),.source_allow(off_allow),.source_used(off_used),.close_handoff_allowed(off_handoff),
        .protocol_fault(off_fault),.*
    );
    always @(negedge clk)
        if ({off_ready,off_pinned,off_valid,off_allow,off_used,off_handoff,off_fault,off_cvalid,off_cready,off_en,off_rd,
             off_wr,off_owed,off_paid,off_rb,off_live,off_stat,off_seen,off_rb_seen,off_tag,off_rsp_tag,
             off_reserved,off_base,off_end,off_epoch,off_prepare} !== '0)
            $fatal(1,"default-off installer leaked outputs");
`else
    logic feeder_valid, allow_bytes, allow_feed_terminal;
    logic close_switch_valid, close_cmd_valid, close_rsp_ready, prior_routes_fenced, p245_take, p245_reuse_witness;
    logic hostile_data;
`endif

    task automatic check(input logic ok,input string text);
        checks++;
        if (ok !== 1'b1) $fatal(1,"case %0d / check %0d: %s",cases,checks,text);
    endtask
    task automatic tick; @(posedge clk); #1; endtask
    task automatic reset_case;
        cases++;
        reset=1; independent_fault=0; first_retire_take=0; first_close_take=0;
        first_retire_epoch=32'h15; first_retire_prepare=32'h100; first_retire_status=0; first_retire_seen=3;
        first_close_epoch=first_retire_epoch; first_close_boot=32'h17;
        second_boot_take=0; second_mount_fire=0; second_boot_epoch=32'h33; second_boot_status=0;
        second_boot_committed=3; second_boot_verified=3; second_boot_fault_address=0; second_prepare_take=0;
        second_prepare_id=32'h305; second_prepare_status=0; second_prepare_seen=3; second_alloc_status=0; second_query_status=0;
        second_lease_confirmed=0; second_lease_epoch=second_boot_epoch; second_lease_prepare=second_prepare_id;
        excluded_cfg_classes=(128'd1<<7'h10)|(128'd1<<7'h20);
        cmd_valid=0; cmd_epoch=second_boot_epoch; cmd_prepare=second_prepare_id; cmd_base=32'h240; cmd_end=32'h300;
        cmd_install_tag=INSTALL_TAGS; allow_req=2'b11; cfg_terminal_allow=0; rsp_ready=0;
        source_epoch=second_boot_epoch; source_prepare=second_prepare_id;
        source_tag=8'h72; source_base=48'h27c; source_bytes=32'd132;
`ifndef P246_REAL_INSTALL
        native_tag_fixture=0; native_status_fixture=0; native_valid_fixture=0; corrupt_install=0;
        source_take=0; stock_route_owned=1; source_path_quiet=1;
`else
        feeder_valid=0; allow_bytes=0; allow_feed_terminal=0; close_switch_valid=0;
        close_cmd_valid=0; close_rsp_ready=0; prior_routes_fenced=0; p245_take=0; p245_reuse_witness=0;
        hostile_data=0;
`endif
        tick(); reset=0; #1;
        check({cmd_ready,cfg_req_valid,source_allow,source_used,cfg_pinned,protocol_fault,rsp_valid}==='0,
              "reset provides no authority");
    endtask
    task automatic old_pay;
        first_retire_take=1; tick(); first_retire_take=0;
        first_close_take=1; tick(); first_close_take=0;
        check(!cmd_ready && cfg_req_valid==0 && !protocol_fault,"old observed paid histories alone");
    endtask
    task automatic boot_pay;
        second_boot_take=1; second_mount_fire=1; tick(); second_boot_take=0; second_mount_fire=0;
        check(!cmd_ready && cfg_req_valid==0 && !protocol_fault,"stock second mount must be followed by prepare");
    endtask
    task automatic arm;
        old_pay(); boot_pay();
        second_prepare_take=1; tick(); second_prepare_take=0;
        #1; check(!cmd_ready,"held confirmation cannot authorize native configuration");
        second_lease_confirmed=1; tick(); tick();
        check(cmd_ready && !source_allow && cfg_req_valid==0 && !protocol_fault,
              "exact prepared lease privately arms command only");
    endtask
    task automatic book;
        cmd_valid=1; tick(); cmd_valid=0; #1;
        check(cfg_pinned && cfg_req_valid==3 && cfg_req_tag===INSTALL_TAGS && cfg_req_enable==3
              && cfg_req_read==3 && cfg_req_write==0 && cfg_req_base=={2{32'h240}}
              && cfg_req_end=={2{32'h300}} && reserved_cfg_classes===FOUR_CLASSES && !source_allow,
              "two separately driven genuine read-only SOURCE requests with all four classes reserved");
    endtask
    task automatic report_is(input logic [1:0] status, seen, rolled);
        check(rsp_valid && {rsp_status,rsp_install_seen,rsp_rolled_back}==={status,seen,rolled}
              && cfg_owed==0 && cfg_req_valid==0 && !source_allow && cfg_pinned,
              "typed setup terminal has precise evidence and cannot prepay data");
        check({rsp_epoch,rsp_prepare,rsp_install_tag}==={32'h33,32'h305,INSTALL_TAGS},
              "report preserves exact generation and both tags");
    endtask
    task automatic report_pay(input logic good);
        rsp_ready=1; tick(); rsp_ready=0; #1;
        check(!source_allow && reports==1 && !source_used,"paid report still not the settled feeder aperture");
        tick();
        check(source_allow===good && !source_used && !close_handoff_allowed,"later source-consume ability only if healthy");
    endtask
    task automatic rollback_offer(input logic [1:0] lanes);
        check(cfg_req_valid===lanes && {cfg_req_enable,cfg_req_read,cfg_req_write,cfg_req_base,cfg_req_end}==='0
              && !source_allow && !source_used && !close_handoff_allowed && cfg_pinned,
              "permission-removing rollback only for possible native live grants");
        if (lanes[0]) begin
            check(cfg_req_tag[0] === DISABLE_TAGS[7:0], "exact same C0 rollback tag");
        end
        if (lanes[1]) begin
            check(cfg_req_tag[1] === DISABLE_TAGS[15:8], "exact same C1 rollback tag");
        end
    endtask

`ifndef P246_REAL_INSTALL
    task automatic reply(input logic [1:0] mask, input logic [1:0][7:0] tags, input logic [1:0][1:0] statuses);
        native_valid_fixture=mask; native_tag_fixture=tags; native_status_fixture=statuses; #1;
    endtask
    task automatic refused(input string name);
        #1; check(!cmd_ready && !source_allow && cfg_req_valid==0 && !cfg_pinned,name);
        tick(); check(protocol_fault && !rsp_valid && install_requests[0]==0 && install_requests[1]==0,
                      "denied lineage or request has no native effect");
    endtask
    task automatic completed_install;
        arm();book();tick(); cfg_terminal_allow=3; reply(3,INSTALL_TAGS,0);
        tick(); native_valid_fixture=0; #1;
        report_is(0,3,0);
    endtask

    initial begin
        if (CHECK_NO_ROLLBACK) begin
            reset_case(); arm(); book(); tick();
            independent_fault=1; cfg_terminal_allow=3; reply(3,INSTALL_TAGS,0);
            tick(); native_valid_fixture=0; #1;
            report_is(3,3,0); report_pay(0);
            check(native_installed==3 && rollback_requests[0]==0 && rollback_requests[1]==0 && !close_handoff_allowed,
                  "rollback flag off preserves physical quarantine, never implies raw revocation");
            $display("P246 optional rollback-off quarantine PASS: %0d checks",checks);
            $finish;
        end
        reset_case(); arm(); allow_req=2'b01; book(); tick();
        check(cfg_owed===2'b01 && cfg_req_valid===2'b10 && install_requests[0]==1 && !source_allow,
              "one accepted lane and different held lane carry independent debt");
        reply(1,INSTALL_TAGS,0); repeat(2) tick();
        check(native_installed==0 && !source_allow && !rsp_valid,"held raw install is not paid");
        cfg_terminal_allow=2'b01; #1;
        check(actual_install_paid===2'b01,"real raw lane-0 pay occurs");
        tick(); native_valid_fixture=0;
        cfg_terminal_allow=2'b10; allow_req=2'b10; tick();
        check(native_installed===2'b01 && cfg_owed===2'b10 && !source_allow,"partial live permission cannot authorize any intake");
        reply(2,INSTALL_TAGS,0); tick(); native_valid_fixture=0; #1;
        report_is(0,3,0);
        held_receipt=receipt; rsp_ready=1'bx; repeat(2) tick();
        check(rsp_valid && receipt===held_receipt && !source_allow && reports==0,"typed report held immutable at unknown READY");
        report_pay(1);
        source_base=48'h300; #1; check(!source_allow,"even two paid grants do not widen aperture");
        source_base=48'h27c; source_take=1; tick(); source_take=0; #1;
        check(source_used && close_handoff_allowed && !source_allow && !cfg_pinned && reports==1,
              "exact accepted source consumes ticket; later close may only begin on its own path");
        repeat(2) tick(); check(source_used && cfg_req_valid==0 && !rsp_valid,"no second grant or source consume");

        reset_case(); first_retire_take=1; first_retire_seen=2'b01; refused("old logical fence without stock evidence");
        reset_case(); first_retire_take=1; tick(); first_retire_take=0; first_close_epoch=32'h18;
        first_close_take=1; refused("first source closure must bind old epoch");
        reset_case(); old_pay(); second_boot_take=1; refused("typed boot without true stock mount does not authorize");
        reset_case(); old_pay(); second_mount_fire=1; second_boot_take=1; second_boot_verified=2;
        refused("short raw verification receipt cannot book generation");
        reset_case(); old_pay(); second_mount_fire=1;second_boot_take=1;second_boot_epoch=first_close_boot;
        refused("retired boot ID cannot be replayed");
        reset_case(); old_pay(); boot_pay(); second_prepare_take=1; second_prepare_id=first_retire_prepare;
        refused("prepare ID not newer than old true stock closure");
        reset_case(); old_pay(); boot_pay(); second_prepare_take=1; second_query_status=4'd5;
        refused("typed source grant cannot ignore stock query failure");
        reset_case(); old_pay(); boot_pay(); second_prepare_take=1;tick();second_prepare_take=0;
        second_lease_prepare=32'h306;second_lease_confirmed=1; refused("independent live lease/cookie mismatch");
        reset_case(); arm(); cmd_valid=1;cmd_base=32'h300;cmd_end=32'h340;refused("first result is not source");
        reset_case(); arm(); cmd_valid=1;cmd_base=32'h340;cmd_end=32'h380;refused("second result is not source");
        reset_case(); arm(); cmd_valid=1;cmd_epoch=first_retire_epoch;refused("stale command epoch");
        reset_case(); arm(); cmd_valid=1;cmd_prepare=first_retire_prepare;refused("stale prepare command");
        reset_case(); arm(); cmd_valid=1;cmd_install_tag={8'h58,8'hd8};refused("lane install high-bit class alias");
        reset_case(); arm(); cmd_valid=1;cmd_install_tag={8'he5,8'hd8};refused("lane tag steals planned disable class");
        reset_case(); arm(); cmd_valid=1;excluded_cfg_classes[7'h66]=1;refused("planned close class reserved by another owner");
        reset_case(); arm(); cmd_valid=1;cmd_install_tag[0]=8'hbd;refused("derived zero tag class");
        reset_case(); arm(); cmd_valid=1;cmd_install_tag[0]='x;refused("unknown CFG identity");
        reset_case(); arm(); source_take=1; refused("speculative source intake prior real installs");

        reset_case(); arm(); book(); independent_fault=1'bx; #1;
        check(cfg_req_valid==0,"fault before exposed CFG cannot install a grant");
        tick(); report_is(3,0,0); report_pay(0);

        reset_case(); arm(); allow_req=2'b01; book(); tick();
        check(cfg_owed==1 && cfg_req_valid==2,"partial native installation plan holds");
        independent_fault=1; cfg_terminal_allow=2'b01; reply(1,INSTALL_TAGS,0);
        check(cfg_req_valid==2 && cfg_req_tag[1]===8'hdb && actual_install_paid==1,
              "exposed untouched lane and accepted lane survive scope fault");
        tick(); native_valid_fixture=0; allow_req=2'b10; tick();cfg_terminal_allow=2'b10;
        reply(2,INSTALL_TAGS,{2'd3,2'd0}); tick(); native_valid_fixture=0; #1;
        check(native_installed==1 && !source_allow,"known stock denial is not a second paid install");
        rollback_offer(1); allow_req=3; tick(); cfg_terminal_allow=3;
        reply(1,DISABLE_TAGS,{2'd1,2'd1}); tick(); native_valid_fixture=0; #1;
        report_is(3,1,1); report_pay(0);
        check(native_installed==0 && rollback_requests[1]==0 && rollback_pays[0]==1,
              "only actually live lane rolled back; no fictional second terminal");

        reset_case(); arm();book();corrupt_install=1;tick();cfg_terminal_allow=3;reply(3,INSTALL_TAGS,0);
        check(actual_install_paid==2,"matching status cannot replace malformed native CFG header");
        tick();native_valid_fixture=0;#1;rollback_offer(3);tick();reply(3,DISABLE_TAGS,{2'd1,2'd1});
        tick();native_valid_fixture=0;#1;report_is(3,2,3);report_pay(0);

        reset_case(); arm();book();tick();cfg_terminal_allow=3;reply(3,{8'hd8,8'hdb},0);
        check(cfg_rsp_ready==0 && cfg_owed==3,"foreign raw lane heads never pay");
        tick();reply(3,INSTALL_TAGS,0);tick();
        check(cfg_rsp_ready==0 && cfg_owed==3 && !rsp_valid,"mutated high VALID may not settle real debt");
        native_valid_fixture=0;tick();reply(3,INSTALL_TAGS,0);tick();native_valid_fixture=0;#1;
        rollback_offer(3);tick();reply(3,DISABLE_TAGS,{2'd1,2'd1});tick();native_valid_fixture=0;#1;
        report_is(3,3,3);report_pay(0);

        reset_case(); completed_install(); held_receipt=receipt;
        independent_fault=1;repeat(2)tick();
        check(rsp_valid && receipt===held_receipt && !source_allow,"late scope loss cannot edit stalled good tuple");
        rsp_ready=1;tick();rsp_ready=0;#1;rollback_offer(3);tick();reply(3,DISABLE_TAGS,{2'd1,2'd1});
        tick();native_valid_fixture=0;repeat(3)tick();
        check(reports==1 && native_installed==0 && !rsp_valid && !source_allow,
              "late rollback supplies actual revokes without a second report");

        reset_case(); completed_install(); report_pay(1);
        source_take=1;tick();source_take=0;independent_fault=1;repeat(4)tick();
        check(source_used && !source_allow && !close_handoff_allowed && rollback_requests[0]==0 && rollback_requests[1]==0,
              "never auto-revoke once real feeder command may hold data obligations");

        $display("P246 second source install four-state PASS: %0d checks, %0d cases",checks,cases);
        $finish;
    end
`endif
`ifdef P246_REAL_INSTALL
    wire close_selected, close_switch_ready, data_active, binder_fault, source_start_ready;
    wire [1:0] unused_reader_busy;
    wire [1:0][1:0] role_ready;
    wire [1:0] closer_cfg_valid, closer_cfg_rsp_ready, close_cfg_enable, close_cfg_read, close_cfg_write;
    wire [1:0][31:0] close_cfg_base, close_cfg_end;
    wire [1:0][7:0] close_cfg_tag;
    wire close_cmd_ready, close_rsp_valid, source_closed, source_close_ack, close_fault, close_route_pinned;
    wire [1:0] close_owed, raw_revoke_paid, close_rsp_status, close_rsp_mask;
    wire [1:0][7:0] close_rsp_install, close_rsp_revoke;
    wire [31:0] closed_epoch, closed_prepare, close_report_epoch, close_report_prepare;
    wire [7:0] close_report_desc, close_report_source;
    wire [127:0] close_reserved, close_native_tags;
    wire source_fence_valid;
    wire [31:0] source_fence_epoch, source_fence_prepare;
    wire [7:0] source_fence_tag;
    wire [1:0] source_installed, source_revoked, source_guard_owed;

    wire feed_ready, byte_valid, byte_ready, byte_last, feed_rsp_valid, feed_terminal_take, feed_corrected, feed_fault;
    wire [7:0] byte_data, feed_tag;
    wire [31:0] feed_bytes;
    wire [1:0] feed_status, feed_guard_fault;
    wire [1:0] up_req, up_ready, up_rsp_valid, up_rsp_ready;
    wire [1:0][1:0] up_op, up_rsp_op;
    wire [1:0][24:0] up_beat;
    wire [1:0][7:0] up_tag, up_rsp_tag;
    wire [1:0][511:0] up_data, up_rsp_data;
    wire [1:0][63:0] up_strobe;
    wire [1:0] up_rsp_ce, up_rsp_error;

    wire [1:0] grd_req, grd_ready, grd_rsp_valid, grd_rsp_ready, grd_take, grd_pay;
    wire [1:0][1:0] grd_op;
    wire [1:0][24:0] grd_beat;
    wire [1:0][7:0] grd_tag, grd_rsp_tag;
    wire [1:0][511:0] grd_data, grd_rsp_data;
    wire [1:0][63:0] grd_strobe;
    wire [1:0] physical_pending;
    wire phys_quiet = physical_pending === '0;
    wire [1:0] installed_actual = {u_pair.g_pair.g_lane[1].u_window.grant_active_q,
                                    u_pair.g_pair.g_lane[0].u_window.grant_active_q};
    logic slots_overlapped;
    int byte_count, source_pay_count, close_pay_count, guard_reads[2];

    assign stock_route_owned = !close_selected;
    assign cfg_req_ready = role_ready[0] & allow_req;
    assign source_take = feeder_valid && source_start_ready && feed_ready;
    assign byte_ready = allow_bytes || !byte_last;
    assign feed_terminal_take = feed_rsp_valid && allow_feed_terminal;
    assign grd_take = grd_req & grd_ready;
    assign grd_pay = grd_rsp_valid & grd_rsp_ready;

    VX_dxa_v2_second_source_window_pair #(.ENABLE_WINDOWS(1'b1)) u_pair (
        .clk,.reset,.start_take(source_take),.start_allowed(source_allow),
        .start_ready(source_start_ready),.independent_data_fault(independent_fault),
        .feed_terminal_take,.feed_terminal_success(feed_status==0 && !feed_corrected),
        .installer_release(close_handoff_allowed),.close_switch_valid,.close_switch_ready,.close_selected,
        .data_active,.data_quiet(source_path_quiet),.protocol_fault(binder_fault),
        .closer_cfg_valid,.install_cfg_valid(cfg_req_valid & allow_req),
        .owner_cfg_rsp_ready({closer_cfg_rsp_ready,cfg_rsp_ready}),
        .owner_cfg_ready(role_ready),.owner_cfg_enable({close_cfg_enable,cfg_req_enable}),
        .owner_cfg_read({close_cfg_read,cfg_req_read}),.owner_cfg_write({close_cfg_write,cfg_req_write}),
        .owner_cfg_base({close_cfg_base,cfg_req_base}),.owner_cfg_end({close_cfg_end,cfg_req_end}),
        .owner_cfg_tag({close_cfg_tag,cfg_req_tag}),
        .cfg_native_take,.cfg_native_rsp_valid,.cfg_native_rsp_take,.cfg_native_enable,.cfg_native_read,.cfg_native_write,
        .cfg_native_base,.cfg_native_end,.cfg_native_tag,.cfg_native_rsp_tag,.cfg_native_rsp_status,
        .client_req_valid(hostile_data ? 2'b11 : up_req),.client_rsp_ready(up_rsp_ready),
        .client_req_ready(up_ready),.client_rsp_valid(up_rsp_valid),
        .client_req_op(hostile_data ? 4'b0 : up_op),.client_req_beat(hostile_data ? {25'd9,25'd9} : up_beat),
        .client_req_tag(up_tag),.client_req_data(up_data),.client_req_strobe(up_strobe),
        .client_rsp_op(up_rsp_op),.client_rsp_tag(up_rsp_tag),.client_rsp_data(up_rsp_data),
        .client_rsp_corrected(up_rsp_ce),.client_rsp_error(up_rsp_error),
        .guard_req_valid(grd_req),.guard_rsp_ready(grd_rsp_ready),.guard_req_ready(grd_ready),.guard_rsp_valid(grd_rsp_valid),
        .guard_req_op(grd_op),.guard_req_beat(grd_beat),.guard_req_tag(grd_tag),.guard_req_data(grd_data),
        .guard_req_strobe(grd_strobe),.guard_rsp_op(4'b0),.guard_rsp_tag(grd_rsp_tag),.guard_rsp_data(grd_rsp_data),
        .guard_rsp_corrected(2'b0),.guard_rsp_error(2'b0)
    );

    VX_dxa_v2_hbm_two_slot_frame_feed #(.READ_TAG(8'hc0)) u_feed (
        .clk,.reset,.cmd_valid(feeder_valid && source_start_ready),.cmd_ready(feed_ready),.cmd_tag(source_tag),
        .reader_slot_busy(unused_reader_busy),
        .cmd_base(source_base),.cmd_bytes(source_bytes),.cmd_window_base(32'h240),.cmd_window_end(32'h300),
        .out_valid(byte_valid),.out_ready(byte_ready),.out_data(byte_data),.out_last(byte_last),
        .rsp_valid(feed_rsp_valid),.rsp_ready(allow_feed_terminal),.rsp_tag(feed_tag),.rsp_status(feed_status),
        .rsp_bytes(feed_bytes),.rsp_prefix_corrected(feed_corrected),
        .guard_req_valid(up_req),.guard_req_ready(up_ready),.guard_req_op(up_op),.guard_req_beat(up_beat),
        .guard_req_tag(up_tag),.guard_req_data(up_data),.guard_req_strobe(up_strobe),.guard_rsp_valid(up_rsp_valid),
        .guard_rsp_ready(up_rsp_ready),.guard_rsp_op(up_rsp_op),.guard_rsp_tag(up_rsp_tag),.guard_rsp_data(up_rsp_data),
        .guard_rsp_corrected(up_rsp_ce),.guard_rsp_error(up_rsp_error),.guard_protocol_fault(feed_guard_fault),
        .protocol_fault(feed_fault)
    );

    VX_dxa_v2_second_source_window_close_owner #(.ENABLE_CLOSE(1'b1)) u_close (
        .clk,.reset,.independent_fault,.first_source_close_take(first_close_take),.first_closed_boot_id(first_close_boot),
        .first_closed_epoch(first_close_epoch),.second_boot_take,.second_boot_id(second_boot_epoch),
        .second_lease_confirmed,.second_lease_epoch,.second_lease_prepare,.excluded_cfg_classes,
        .retired_guard_classes({2{128'd1<<7'h50}}),.retired_guard_frozen(1'b1),
        .cfg_native_take,.cfg_native_rsp_valid,.cfg_native_rsp_take,.cfg_native_enable,.cfg_native_read,.cfg_native_write,
        .cfg_native_base,.cfg_native_end,.cfg_native_tag,.cfg_native_rsp_tag,.cfg_native_rsp_status,
        .consume_take(source_take),.consume_epoch(source_epoch),.consume_prepare(source_prepare),.consume_tag(source_tag),
        .consume_base(source_base),.consume_bytes(source_bytes),.source_byte_take(byte_valid&&byte_ready),
        .source_byte_last(byte_last),.source_terminal_take(feed_terminal_take),.source_terminal_tag(feed_tag),
        .source_terminal_status(feed_status),.source_terminal_bytes(feed_bytes),.source_terminal_corrected(feed_corrected),
        .guard_req_valid(grd_req),.guard_req_take(grd_take),.guard_rsp_valid(grd_rsp_valid),.guard_rsp_take(grd_pay),
        .guard_req_op(grd_op),.guard_rsp_op(4'b0),.guard_req_beat(grd_beat),.guard_req_tag(grd_tag),
        .guard_rsp_tag(grd_rsp_tag),.guard_req_strobe(grd_strobe),.guard_rsp_error(2'b0),.guard_rsp_corrected(2'b0),
        .source_slot_idle        (~unused_reader_busy),
        .source_phy_idle         (phys_quiet),
        .p245_take,.p245_epoch(second_boot_epoch),.p245_prepare(second_prepare_id),.p245_desc(8'ha7),
        .p245_region(4'd1),.p245_owner(5'd2),.p245_status(2'd0),.p245_seen(2'b11),.p245_lower_paid(prior_routes_fenced),
        .p245_stock_empty(prior_routes_fenced),.p245_reuse_witness,.previous_routes_fenced(prior_routes_fenced),
        .cmd_valid(close_cmd_valid),.cmd_ready(close_cmd_ready),.cmd_epoch(source_epoch),.cmd_prepare(source_prepare),
        .cmd_source_tag(source_tag),.cfg_route_owned({2{close_selected}}),.cfg_req_ready(role_ready[1]),
        .cfg_terminal_allow(2'b11),.cfg_req_valid(closer_cfg_valid),.cfg_rsp_ready(closer_cfg_rsp_ready),
        .cfg_req_tag(close_cfg_tag),.cfg_req_enable(close_cfg_enable),.cfg_req_read(close_cfg_read),
        .cfg_req_write(close_cfg_write),.cfg_req_base(close_cfg_base),.cfg_req_end(close_cfg_end),.cfg_route_pinned(close_route_pinned),
        .cfg_owed(close_owed),.actual_revoke_paid(raw_revoke_paid),.reserved_cfg_classes(close_reserved),
        .accepted_guard_classes(close_native_tags),.rsp_valid(close_rsp_valid),.rsp_ready(close_rsp_ready),
        .rsp_epoch(close_report_epoch),.rsp_prepare(close_report_prepare),.rsp_source_tag(close_report_source),
        .rsp_p245_desc(close_report_desc),.rsp_install_tag(close_rsp_install),.rsp_revoke_tag(close_rsp_revoke),
        .rsp_status(close_rsp_status),.rsp_native_revoked(close_rsp_mask),.source_closed,.source_close_ack,.protocol_fault(close_fault),
        .second_closed_epoch     (closed_epoch),
        .second_closed_prepare   (closed_prepare),
        .source_fence_valid,
        .source_fence_epoch,
        .source_fence_prepare,
        .source_fence_tag,
        .source_installed,
        .source_revoked,
        .source_guard_owed,
        .error_permit            (1'b0),
        .error_permit_epoch      (32'd0),
        .error_permit_prepare    (32'd0),
        .error_permit_tag        (8'd0),
        .error_permit_status     (3'd0),
        .error_scope_live        (1'b0),
        .error_handoff_ok        (1'b0),
        .error_fault_sample      (1'b0),
        .error_cmd_valid         (1'b0),
        .error_cmd_ready         (),
        .error_cmd_epoch         (32'd0),
        .error_cmd_prepare       (32'd0),
        .error_cmd_tag           (8'd0),
        .error_active            (),
        .error_protocol_fault    (),
        .error_booked            (),
        .error_cfg_owed          (),
        .error_known             (),
        .error_revoked           (),
        .error_rsp_valid         (),
        .error_rsp_ready         (1'b0),
        .error_rsp_epoch         (),
        .error_rsp_prepare       (),
        .error_rsp_source_tag    (),
        .error_rsp_install_tag   (),
        .error_rsp_revoke_tag    (),
        .error_rsp_read_status   (),
        .error_rsp_booked        (),
        .error_rsp_known         (),
        .error_rsp_revoked       (),
        .error_rsp_cleanup_fault ()
    );
    for (genvar g=0;g<2;++g) begin : g_media
        logic pending_q;
        logic [1:0] delay_q;
        logic [24:0] beat_q;
        logic [7:0] tag_q;
        assign physical_pending[g] = pending_q;
        assign grd_ready[g] = !pending_q;
        assign grd_rsp_valid[g] = pending_q && delay_q==0;
        assign grd_rsp_tag[g] = grd_rsp_valid[g] ? tag_q : '0;
        for (genvar j=0;j<64;++j)
            assign grd_rsp_data[g][8*j+:8] = 8'(({7'd0,beat_q}<<6)+j);
        always @(posedge clk) begin
            if (reset) begin
                pending_q<=0; delay_q<=0; beat_q<=0; tag_q<=0; guard_reads[g]<=0;
            end else if (grd_take[g]) begin
                if (grd_op[g]!==2'b00 || grd_data[g]!=='0 || grd_strobe[g]!=='0)
                    $fatal(1,"unexpected data operation");
                pending_q<=1; delay_q<=2'(2-g); beat_q<=grd_beat[g]; tag_q<=grd_tag[g]; guard_reads[g]<=guard_reads[g]+1;
            end else if (grd_pay[g]) pending_q<=0;
            else if (pending_q && delay_q!=0) delay_q<=delay_q-1;
        end
    end
    always @(posedge clk) begin
        if (reset) begin
            slots_overlapped<=0; byte_count<=0; source_pay_count<=0; close_pay_count<=0;
        end else begin
            if (u_feed.reader_slot_busy==2'b11) slots_overlapped<=1;
            if (source_take) source_pay_count<=source_pay_count+1;
            if (source_close_ack) close_pay_count<=close_pay_count+1;
            if (byte_valid && byte_ready) begin
                if (byte_data !== 8'(source_base + 48'(byte_count)) || byte_last !== (byte_count+1==source_bytes))
                    $fatal(1,"actual unchanged two-slot byte order changed at %0d",byte_count);
                byte_count<=byte_count+1;
            end
        end
    end

    task automatic actual_data;
        feeder_valid=1; #1;
        check(source_take,"settled paired permission actually books the original feeder command");
        tick(); feeder_valid=0; #1;
        check(source_used && !source_allow && close_handoff_allowed && data_active && !close_switch_ready,
              "physical data gate is now pinned but cannot hand off before terminal");
        for (int i=0;i<480 && !byte_last;++i) tick();
        check(byte_last && byte_count==131 && !feed_rsp_valid && !close_switch_ready,"held final byte is still transport debt");
        repeat(3)tick();
        check(byte_last && byte_count==131 && data_active,"stable byte tail under backpressure");
        allow_bytes=1;tick();
        for (int i=0;i<16 && !feed_rsp_valid;++i) tick();
        check(feed_rsp_valid && feed_tag==source_tag && feed_bytes==132 && feed_status==0 && !feed_corrected,
              "actual typed feeder terminal proves 132 ordered bytes");
        check(slots_overlapped && guard_reads[0]>0 && guard_reads[1]>0 && source_pay_count==1,
              "both independent stock-window reader slots overlap without serialization");
        repeat(3)tick();
        check(feed_rsp_valid && !close_switch_ready && data_active,"a held feeder terminal is not handoff authority");
        allow_feed_terminal=1;tick();allow_feed_terminal=0;
        check(!feed_rsp_valid && !data_active && phys_quiet && source_path_quiet && !binder_fault && !feed_fault
              && feed_guard_fault==0 && !close_fault && close_native_tags!='0,"settled independent raw/source debt before CFG transfer");
    endtask

    initial begin
        reset_case(); arm(); book();
        feeder_valid=1; close_switch_valid=1; tick();
        check(cfg_owed==3 && installed_actual==0 && cfg_native_rsp_valid==3 && !data_active && !source_take
              && !close_selected && role_ready[1]==0 && grd_req==0,"held real paired install, no default fallback or early closer");
        cfg_terminal_allow=1;#1;
        check(actual_install_paid==1 && cfg_native_rsp_take==1 && !source_allow,"actual installed C0 alone is insufficient");
        tick(); cfg_terminal_allow=2;#1;
        check(installed_actual==1 && cfg_owed==2 && actual_install_paid==2 && !source_take && grd_req==0,
              "real one-sided hardware grant cannot admit old second-source data");
        tick(); feeder_valid=0; close_switch_valid=0;
        check(installed_actual==3 && close_reserved===FOUR_CLASSES,"same stock pair now physically installed and recorded by closer");
        report_is(0,3,0);report_pay(1);actual_data();
        check(close_switch_ready && !close_cmd_ready && !cfg_pinned && !source_fence_valid
              && source_installed == 3 && source_guard_owed == 0,
              "installer released; no close before exact P245 fixture");
        second_lease_confirmed=0; prior_routes_fenced=1; p245_take=1;
        tick();p245_take=0;p245_reuse_witness=1;close_switch_valid=1;tick();close_switch_valid=0;tick();
        check(close_selected && role_ready[0]==0 && close_cmd_ready && !data_active,"exclusive both-direction raw CFG mux transfer");
        close_cmd_valid=1;tick();close_cmd_valid=0;#1;
        check(close_route_pinned && closer_cfg_valid==3 && close_cfg_tag===DISABLE_TAGS && !cfg_pinned,
              "sealed closer uses both original actual adapters and exact paired disable tags");
        tick();
        check(close_owed==3 && raw_revoke_paid==3 && installed_actual==3 && !source_closed && grd_req==0,
              "same-stock native REVOKED takes, prior grant remains until that paid edge");
        tick();
        check(installed_actual==0 && close_rsp_valid && close_rsp_status==0 && close_rsp_mask==3 && source_revoked==3 &&
              close_rsp_install===INSTALL_TAGS && close_rsp_revoke===DISABLE_TAGS && !source_closed,
              "both actual grants removed independently before typed source closure");
        check({close_report_epoch,close_report_prepare,close_report_desc,close_report_source}===
              {32'h33,32'h305,8'ha7,8'h72},"closer bound original paid epoch/prepare and unaffected source tag");
        close_rsp_ready=1;tick();close_rsp_ready=0;tick();
        check(source_close_ack && source_closed && closed_epoch==32'h33 && closed_prepare==32'h305,
              "true same-adapter source release acknowledgement for future boot observer");
        tick(); feeder_valid=1;repeat(3)tick();
        check(close_pay_count==1 && source_pay_count==1 && !data_active && grd_req==0 && !source_allow && !close_fault,
              "no new guarded or default ungated data after exact close");

        reset_case();arm();allow_req=1;book();tick();
        cfg_terminal_allow=1;tick();
        independent_fault=1; cfg_terminal_allow=3; allow_req=3;tick();
        check(installed_actual==1 && cfg_owed==2 && source_path_quiet && !source_allow,
              "stall/fault drains the remaining exact native offer without a second-source intake");
        tick();
        check(installed_actual==3 && !data_active && grd_req==0,"both paid native grants are quarantined");
        rollback_offer(3);tick();tick();
        report_is(3,3,3);report_pay(0);
        check(installed_actual==0 && guard_reads[0]==0 && guard_reads[1]==0
              && source_pay_count==0 && !close_selected && reports==1,"actual rollback removed both quarantined grants without data");

        reset_case();arm();book();tick();cfg_terminal_allow=3;tick();
        // Even two real hardware grants cannot be used by an upper
        // request slipping ahead of the typed admission/feeder intake.
        hostile_data=1; #1;
        check(installed_actual==3 && !data_active && up_ready==0 && grd_req==0 &&
              !source_allow && !source_take && role_ready[1]==0,"enabled path has no direct legacy escape");
        tick();hostile_data=0;
        check(binder_fault && grd_req==0 && guard_reads[0]==0 && guard_reads[1]==0,
              "escaped request is blocked and diagnosed without raw effects");

        $display("P246 exact paired install + two-slot read + same-adapter close PASS: %0d checks, %0d cases",checks,cases);
        $finish;
    end
`endif
endmodule
