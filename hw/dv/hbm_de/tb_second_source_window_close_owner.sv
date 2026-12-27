// SPDX-License-Identifier: Apache-2.0
module tb_second_source_window_close_owner;
    logic clk=0, reset, independent_fault;
    logic first_source_close_take, second_boot_take, second_lease_confirmed;
    logic [31:0] first_closed_boot_id, first_closed_epoch, second_boot_id;
    logic [31:0] second_lease_epoch, second_lease_prepare;
    logic [127:0] excluded_cfg_classes;
    logic [1:0][127:0] retired_guard_classes;
    logic retired_guard_frozen;
    wire [1:0] cfg_native_take, cfg_native_rsp_valid, cfg_native_rsp_take;
    wire [1:0] cfg_native_enable, cfg_native_read, cfg_native_write;
    wire [1:0][31:0] cfg_native_base, cfg_native_end;
    wire [1:0][7:0] cfg_native_tag, cfg_native_rsp_tag;
    wire [1:0][1:0] cfg_native_rsp_status;
    logic consume_take;
    logic [31:0] consume_epoch, consume_prepare;
    logic [7:0] consume_tag;
    logic [47:0] consume_base;
    logic [31:0] consume_bytes;
    logic source_byte_take, source_byte_last, source_terminal_take;
    logic [7:0] source_terminal_tag;
    logic [1:0] source_terminal_status;
    logic [31:0] source_terminal_bytes;
    logic source_terminal_corrected;
    logic [1:0] guard_req_valid, guard_req_take, guard_rsp_valid, guard_rsp_take;
    logic [1:0][1:0] guard_req_op, guard_rsp_op;
    logic [1:0][24:0] guard_req_beat;
    logic [1:0][7:0] guard_req_tag, guard_rsp_tag;
    logic [1:0][63:0] guard_req_strobe;
    logic [1:0] guard_rsp_error, guard_rsp_corrected, source_slot_idle;
    logic source_phy_idle;
    logic p245_take;
    logic [31:0] p245_epoch, p245_prepare;
    logic [7:0] p245_desc;
    logic [3:0] p245_region;
    logic [4:0] p245_owner;
    logic [1:0] p245_status, p245_seen;
    logic p245_lower_paid, p245_stock_empty, p245_reuse_witness, previous_routes_fenced;
    logic cmd_valid;
    wire cmd_ready;
    logic [31:0] cmd_epoch, cmd_prepare;
    logic [7:0] cmd_source_tag;
    logic [1:0] cfg_route_owned, cfg_terminal_allow;
    wire [1:0] cfg_req_ready, cfg_req_valid, cfg_rsp_ready;
    wire [1:0][7:0] cfg_req_tag;
    wire [1:0] cfg_req_enable, cfg_req_read, cfg_req_write;
    wire [1:0][31:0] cfg_req_base, cfg_req_end;
    wire cfg_route_pinned;
    wire [1:0] cfg_owed, actual_revoke_paid;
    wire [127:0] reserved_cfg_classes, accepted_guard_classes;
    wire rsp_valid;
    logic rsp_ready;
    wire [31:0] rsp_epoch, rsp_prepare;
    wire [7:0] rsp_source_tag, rsp_p245_desc;
    wire [1:0][7:0] rsp_install_tag, rsp_revoke_tag;
    wire [1:0] rsp_status, rsp_native_revoked;
    wire source_closed, source_close_ack, protocol_fault;
    wire [31:0] second_closed_epoch, second_closed_prepare;
    wire source_fence_valid;
    wire [31:0] source_fence_epoch, source_fence_prepare;
    wire [7:0] source_fence_tag;
    wire [1:0] source_installed, source_revoked, source_guard_owed;
    wire error_permit, error_cmd_ready, error_active, error_protocol_fault;
    wire [31:0] error_permit_epoch, error_permit_prepare;
    wire [7:0] error_permit_tag;
    wire [2:0] error_permit_status;
    wire error_fault_sample;
    logic error_scope_live, error_handoff_ok, error_cmd_valid, error_rsp_ready;
    logic [31:0] error_cmd_epoch, error_cmd_prepare;
    logic [7:0] error_cmd_tag;
    wire [1:0] error_booked, error_cfg_owed, error_known, error_revoked;
    wire error_rsp_valid, error_rsp_cleanup_fault;
    wire [31:0] error_rsp_epoch, error_rsp_prepare;
    wire [7:0] error_rsp_source_tag;
    wire [1:0][7:0] error_rsp_install_tag, error_rsp_revoke_tag;
    wire [2:0] error_rsp_read_status;
    wire [1:0] error_rsp_booked, error_rsp_known, error_rsp_revoked;
    wire [113:0] error_report = {error_rsp_epoch,error_rsp_prepare,error_rsp_source_tag,
        error_rsp_install_tag,error_rsp_revoke_tag,error_rsp_read_status,error_rsp_booked,
        error_rsp_known,error_rsp_revoked,error_rsp_cleanup_fault};
    wire error_idle = {error_cmd_ready,error_active,error_protocol_fault,error_booked,error_cfg_owed,
        error_known,error_revoked,error_rsp_valid,error_report} === '0;
`ifdef P248_SOURCE_ERROR
    localparam bit TEST_ERROR_REVOKE = 1'b1;
`else
    localparam bit TEST_ERROR_REVOKE = 1'b0;
    assign error_fault_sample = 1'b0;
    assign {error_permit,error_permit_epoch,error_permit_prepare,error_permit_tag,error_permit_status} = '0;
`endif
    logic [1:0] install_valid, install_rsp_ready, install_read, install_write, install_enable, allow_cfg, corrupt_disable;
    logic [1:0][31:0] install_base, install_end;
    logic [1:0][7:0] install_tag;
    wire [1:0] selected_cfg_valid, selected_cfg_rsp_ready, physical_cfg_ready;
    localparam logic [15:0] ORIGINAL_INSTALL = {8'hdb,8'hd8};
    localparam logic [15:0] EXPECTED_REVOKE = {8'he6,8'he5};
    localparam logic [127:0] HELD_CLASSES =
        (128'd1<<7'h58)|(128'd1<<7'h5b)|(128'd1<<7'h65)|(128'd1<<7'h66);
    wire [115:0] report = {rsp_epoch,rsp_prepare,rsp_source_tag,rsp_p245_desc,
                           rsp_install_tag,rsp_revoke_tag,rsp_status,rsp_native_revoked};
    logic [115:0] held_report;
    int checks=0, cases=0, presentations=0, paid_reports=0, acknowledgements=0;
    int requests[2], payments[2], reads[2];

`ifdef P248_REAL_VERIFY
    wire retained_scope;
`endif
    VX_dxa_v2_second_source_window_close_owner #(
        .ENABLE_CLOSE        (1'b1),
        .ENABLE_ERROR_REVOKE (TEST_ERROR_REVOKE)
    ) dut (
`ifdef P248_REAL_VERIFY
        .error_scope_live (retained_scope),
`endif
        .*
    );
    assign cfg_req_ready = physical_cfg_ready & allow_cfg & {2{cfg_route_pinned}};
    assign selected_cfg_valid = cfg_route_pinned ? cfg_req_valid & allow_cfg : install_valid;
    assign selected_cfg_rsp_ready = cfg_route_pinned ? cfg_rsp_ready : install_rsp_ready;
`ifdef P246_REAL_SOURCE
    assign cfg_native_take = selected_cfg_valid & physical_cfg_ready;
    assign cfg_native_rsp_take = cfg_native_rsp_valid & selected_cfg_rsp_ready;
`else
    logic [1:0] extra_request, extra_payment, dropped_payment;
    assign cfg_native_take = (selected_cfg_valid & physical_cfg_ready) | extra_request;
    assign cfg_native_rsp_take = (cfg_native_rsp_valid & selected_cfg_rsp_ready & ~dropped_payment) | extra_payment;
`endif
    assign cfg_native_tag = cfg_route_pinned ? cfg_req_tag : install_tag;
    assign cfg_native_enable = cfg_route_pinned ? cfg_req_enable : install_enable;
    assign cfg_native_read = cfg_route_pinned ? cfg_req_read : install_read;
    assign cfg_native_write = cfg_route_pinned ? cfg_req_write : install_write;
    for (genvar w=0; w<2; ++w) begin : g_mux
        assign cfg_native_base[w] = cfg_route_pinned
            ? (corrupt_disable[w] ? 32'h240 : cfg_req_base[w]) : install_base[w];
        assign cfg_native_end[w] = cfg_route_pinned ? cfg_req_end[w] : install_end[w];
    end
    always #5 clk = !clk;
    always @(posedge clk) begin
        if (reset) begin
            presentations <= 0; paid_reports <= 0; acknowledgements <= 0;
            for (int i=0;i<2;++i) begin requests[i]<=0; payments[i]<=0; reads[i]<=0; end
        end else begin
            if (rsp_valid === 1'b1)
                presentations <= presentations+1;
            if (rsp_valid === 1'b1 && rsp_ready === 1'b1)
                paid_reports <= paid_reports+1;
            if (source_close_ack === 1'b1)
                acknowledgements <= acknowledgements+1;
            for (int i=0;i<2;++i) begin
                if (cfg_native_take[i] === 1'b1 && cfg_route_pinned)
                    requests[i] <= requests[i]+1;
                if (actual_revoke_paid[i] === 1'b1)
                    payments[i] <= payments[i]+1;
                if (guard_req_take[i] === 1'b1)
                    reads[i] <= reads[i]+1;
            end
        end
    end

`ifndef P246_REAL_SOURCE
    logic [1:0] fixture_rsp_valid;
    logic [1:0][7:0] fixture_rsp_tag;
    logic [1:0][1:0] fixture_rsp_status;
    assign physical_cfg_ready = 2'b11;
    assign cfg_native_rsp_valid = fixture_rsp_valid;
    assign cfg_native_rsp_tag = fixture_rsp_tag;
    assign cfg_native_rsp_status = fixture_rsp_status;
    wire off_ready, off_pinned, off_valid, off_closed, off_ack, off_fault;
    wire [1:0] off_c_req, off_c_ready, off_c_en, off_c_read, off_c_write, off_owed, off_revoke, off_status, off_seen;
    wire [1:0][31:0] off_c_base, off_c_end;
    wire [1:0][7:0] off_c_tag, off_install, off_revoked;
    wire [127:0] off_reserved, off_guard;
    wire [31:0] off_epoch, off_prepare, off_closed_epoch, off_closed_prepare;
    wire [7:0] off_source, off_desc;
    wire off_fence_valid;
    wire [31:0] off_fence_epoch, off_fence_prepare;
    wire [7:0] off_fence_tag;
    wire [1:0] off_installed, off_revoked_history, off_guard_owed;
    VX_dxa_v2_second_source_window_close_owner off (
        .cmd_ready(off_ready), .cfg_req_valid(off_c_req), .cfg_rsp_ready(off_c_ready), .cfg_req_tag(off_c_tag),
        .cfg_req_enable(off_c_en), .cfg_req_read(off_c_read), .cfg_req_write(off_c_write),
        .cfg_req_base(off_c_base), .cfg_req_end(off_c_end), .cfg_route_pinned(off_pinned),
        .cfg_owed(off_owed), .actual_revoke_paid(off_revoke), .reserved_cfg_classes(off_reserved),
        .accepted_guard_classes(off_guard), .rsp_valid(off_valid), .rsp_epoch(off_epoch),
        .rsp_prepare(off_prepare), .rsp_source_tag(off_source), .rsp_p245_desc(off_desc),
        .rsp_install_tag(off_install), .rsp_revoke_tag(off_revoked), .rsp_status(off_status),
        .rsp_native_revoked(off_seen), .source_closed(off_closed), .source_close_ack(off_ack),
        .protocol_fault          (off_fault),
        .second_closed_epoch     (off_closed_epoch),
        .second_closed_prepare   (off_closed_prepare),
        .source_fence_valid      (off_fence_valid),
        .source_fence_epoch      (off_fence_epoch),
        .source_fence_prepare    (off_fence_prepare),
        .source_fence_tag        (off_fence_tag),
        .source_installed        (off_installed),
        .source_revoked          (off_revoked_history),
        .source_guard_owed       (off_guard_owed),
        .error_cmd_ready         (),
        .error_active            (),
        .error_protocol_fault    (),
        .error_booked            (),
        .error_cfg_owed          (),
        .error_known             (),
        .error_revoked           (),
        .error_rsp_valid         (),
        .error_rsp_epoch         (),
        .error_rsp_prepare       (),
        .error_rsp_source_tag    (),
        .error_rsp_install_tag   (),
        .error_rsp_revoke_tag    (),
        .error_rsp_read_status   (),
        .error_rsp_booked        (),
        .error_rsp_known         (),
        .error_rsp_revoked       (),
        .error_rsp_cleanup_fault (),
        .*
    );
    always @(negedge clk)
        if ({off_ready,off_c_req,off_c_ready,off_c_tag,off_c_en,off_c_read,off_c_write,off_c_base,off_c_end,
             off_pinned,off_owed,off_revoke,off_reserved,off_guard,off_valid,off_epoch,off_prepare,off_source,
             off_desc,off_install,off_revoked,off_status,off_seen,off_closed,off_ack,off_fault,
             off_closed_epoch,off_closed_prepare,off_fence_valid,off_fence_epoch,off_fence_prepare,off_fence_tag,
             off_installed,off_revoked_history,off_guard_owed} !== '0)
            $fatal(1,"default-off close owner drove a pin");
`endif

`ifdef P246_REAL_SOURCE
    logic feed_offer, allow_bytes, allow_terminal;
`endif
`ifdef P246_REAL_SOURCE
    logic [1:0] probe_active, probe_valid, probe_ready, probe_write;
`endif
    task automatic check(input logic ok, input string detail);
        checks++;
        if (ok !== 1'b1) $fatal(1,"case %0d / check %0d: %s",cases,checks,detail);
    endtask
    task automatic tick;
        @(posedge clk); #1;
        if (!TEST_ERROR_REVOKE && !error_idle) begin
            $fatal(1, "disabled error-side owner drove a pin");
        end
    endtask
    task automatic fresh;
        cases++;
        reset=1; independent_fault=0; first_source_close_take=0;
        first_closed_boot_id=32'h13; first_closed_epoch=32'h15;
        second_boot_take=0; second_boot_id=32'h33; second_lease_confirmed=0;
        second_lease_epoch=second_boot_id; second_lease_prepare=32'h305;
        excluded_cfg_classes = (128'd1<<7'h10)|(128'd1<<7'h20);
        retired_guard_classes = {2{128'd1<<7'h50}}; retired_guard_frozen=1'b1;
        install_valid=0; install_rsp_ready=0; install_enable='1; install_read='1; install_write='0;
        install_base={2{32'h240}}; install_end={2{32'h300}}; install_tag=ORIGINAL_INSTALL;
        allow_cfg=2'b11; cfg_route_owned=2'b11; cfg_terminal_allow=2'b11; corrupt_disable=0;
        consume_epoch=second_boot_id; consume_prepare=second_lease_prepare;
        consume_tag=8'h72; consume_base=48'h27e; consume_bytes=32'd4;
        p245_take=0; p245_epoch=second_boot_id; p245_prepare=second_lease_prepare; p245_desc=8'ha7;
        p245_region=4'd1; p245_owner=5'd2; p245_status=0; p245_seen=3; p245_lower_paid=1;
        p245_stock_empty=0; p245_reuse_witness=0; previous_routes_fenced=0;
        cmd_valid=0; cmd_epoch=second_boot_id; cmd_prepare=second_lease_prepare; cmd_source_tag=consume_tag; rsp_ready=0;
        error_scope_live=1; error_handoff_ok=1; error_cmd_valid=0; error_rsp_ready=0;
        error_cmd_epoch=second_boot_id; error_cmd_prepare=second_lease_prepare; error_cmd_tag=consume_tag;
`ifdef P248_SOURCE_ERROR
        reset_error_driver();
`endif
`ifdef P246_REAL_SOURCE
        feed_offer=0; allow_bytes=0; allow_terminal=0; probe_active=0; probe_valid=0; probe_ready=0; probe_write=0;
`else
        extra_request=0; extra_payment=0; dropped_payment=0;
        fixture_rsp_valid=0; fixture_rsp_tag=0; fixture_rsp_status=0;
        consume_take=0; source_byte_take=0; source_byte_last=0; source_terminal_take=0;
        source_terminal_tag=8'h72; source_terminal_status=0; source_terminal_bytes=4; source_terminal_corrected=0;
        guard_req_valid=0; guard_req_take=0; guard_rsp_valid=0; guard_rsp_take=0; guard_req_op=0; guard_rsp_op=0;
        guard_req_beat=0; guard_req_tag=0; guard_rsp_tag=0; guard_req_strobe=0; guard_rsp_error=0; guard_rsp_corrected=0;
        source_slot_idle=2'b11; source_phy_idle=1;
`endif
        tick(); reset=0; #1;
        check({cmd_ready,cfg_req_valid,cfg_rsp_ready,cfg_route_pinned,cfg_owed,actual_revoke_paid,
               rsp_valid,source_closed,source_close_ack,protocol_fault,source_fence_valid,source_fence_epoch,
               source_fence_prepare,source_fence_tag,source_installed,source_revoked,source_guard_owed}==='0,
               "reset releases no source authority");
    endtask
    task automatic first_closed;
        first_source_close_take=1; tick(); first_source_close_take=0;
        check(!protocol_fault && !cmd_ready && cfg_req_valid==0, "old source closure does not authorize second revoke");
    endtask
    task automatic lease;
        first_closed();
        second_boot_take=1; tick(); second_boot_take=0;
        second_lease_confirmed=1; tick();
        check(!protocol_fault && !cmd_ready && cfg_req_valid==0, "paid boot and confirmed stock lease alone are insufficient");
    endtask
    task automatic install_offer;
        install_valid=2'b11; #1;
        check(cfg_native_take===2'b11 && cfg_req_valid==0 && cfg_rsp_ready==0,
              "separate existing install driver books the two actual read-only configurations");
        tick(); install_valid=0; #1;
        check(reserved_cfg_classes===HELD_CLASSES && !protocol_fault && !cmd_ready,
              "actual install headers reserve both install/revoke classes");
    endtask
    task automatic install_pays;
`ifndef P246_REAL_SOURCE
        fixture_rsp_valid=2'b11; fixture_rsp_tag=install_tag; fixture_rsp_status='0;
`endif
        #1;
        check(cfg_native_rsp_valid===2'b11 && cfg_native_rsp_take==0 && cfg_rsp_ready==0,
              "held install report is neither paid nor stolen by close owner");
        install_rsp_ready=2'b01; tick();
`ifndef P246_REAL_SOURCE
        fixture_rsp_valid=2'b10;
`endif
        check(!cmd_ready && !protocol_fault && source_installed == 2'b01 && !source_fence_valid,
              "paying only lane 0 cannot complete source installation");
        install_rsp_ready=2'b10; tick(); install_rsp_ready=0;
`ifndef P246_REAL_SOURCE
        fixture_rsp_valid=0;
`endif
        #1;
        check(!cmd_ready && !protocol_fault && !cfg_route_pinned && source_installed == 2'b11 && !source_fence_valid,
              "both paid native installs are observed passively");
    endtask
`ifndef P246_REAL_SOURCE
    task automatic start_consume;
        consume_take=1; tick(); consume_take=0;
        check(!protocol_fault && cfg_req_valid==0 && !cmd_ready, "exact second-source consume identity records once");
    endtask
`endif
    task automatic retire_exact;
        second_lease_confirmed=0; previous_routes_fenced=1; p245_stock_empty=1; p245_take=1;
        tick(); p245_take=0; cmd_valid=1; #1;
        check(!cmd_ready && cfg_req_valid==0 && !source_fence_valid, "P245 pay and fence not yet settled reuse");
        p245_reuse_witness=1; tick();
        check(cmd_ready && cfg_req_valid==0 && !protocol_fault, "later P245 witness permits close booking only");
    endtask
    task automatic book;
        tick(); cmd_valid=0; #1;
        check(cfg_route_pinned && cfg_req_valid==2'b11 && cfg_req_tag===EXPECTED_REVOKE &&
              {cfg_req_enable,cfg_req_read,cfg_req_write,cfg_req_base,cfg_req_end}==='0 &&
              !rsp_valid && !source_closed, "pinned same-adapter canonical disables and distinct tags");
    endtask
    task automatic check_report(input logic [1:0] status, flags);
        check(rsp_valid && rsp_status===status && rsp_native_revoked===flags && source_revoked===flags && cfg_owed==0
              && actual_revoke_paid==0 && !source_closed && !cmd_ready, "typed response does not prepay the closure");
        check({rsp_epoch,rsp_prepare,rsp_source_tag,rsp_p245_desc,rsp_install_tag,rsp_revoke_tag}===
              {32'h33,32'h305,8'h72,8'ha7,ORIGINAL_INSTALL,EXPECTED_REVOKE}, "held typed identity matches both stock lanes");
    endtask
    task automatic pay_report(input logic should_close);
        rsp_ready=1; tick(); rsp_ready=0;
        check(!source_close_ack && !source_closed && paid_reports==1, "successful typed pay needs later settled source sample");
        tick();
        check(source_close_ack===should_close && source_closed===should_close,
              "single clean settled acknowledgement is the third-boot observer input");
        check({second_closed_epoch,second_closed_prepare}===
                (should_close ? {32'h33,32'h305} : 64'd0), "ack carries exact retired lifetime");
        tick();
        check(!source_close_ack && acknowledgements==int'(should_close) && source_closed===should_close
              && !cmd_ready && cfg_req_valid===2'b00, "ack is one shot, no second close");
    endtask

`ifndef P246_REAL_SOURCE
    task automatic quiet_raw;
        guard_req_valid=0; guard_req_take=0; guard_rsp_valid=0; guard_rsp_take=0;
    endtask
    task automatic selected_reads;
        guard_req_valid='1; guard_req_take='1; guard_req_beat={25'd10,25'd9};
        guard_req_tag={8'h01,8'h00}; tick(); quiet_raw();
        guard_rsp_valid='1; guard_rsp_take='1; guard_rsp_tag={8'h01,8'h00};
        tick(); quiet_raw();
        check(accepted_guard_classes===128'd3 && source_guard_owed==0 && !source_fence_valid && !protocol_fault,
              "actual assigned source read tokens settle on both precise lanes");
    endtask
    task automatic selected_bytes(input logic good_last);
        source_byte_take=1; source_byte_last=0;
        repeat (3) tick();
        source_byte_last=good_last; tick();
        source_byte_take=0; source_byte_last=0;
    endtask
    task automatic stream_through;
        lease(); install_offer(); install_pays(); start_consume(); selected_reads(); selected_bytes(1);
    endtask
    task automatic source_ended;
        source_terminal_take=1; tick(); source_terminal_take=0;
        #1;
        check(!protocol_fault && !cmd_ready && !source_closed && source_fence_valid
              && {source_fence_epoch,source_fence_prepare,source_fence_tag} === {consume_epoch,consume_prepare,consume_tag},
              "actual last byte and exact feeder terminal, not retirement alone");
    endtask
    task automatic configured_close;
        stream_through(); source_ended(); retire_exact(); book();
    endtask
    task automatic respond(input logic [1:0] lanes, input logic [1:0][7:0] tags, input logic [1:0][1:0] statuses);
        fixture_rsp_valid=lanes; fixture_rsp_tag=tags; fixture_rsp_status=statuses; #1;
    endtask
    task automatic refuse(input string reason);
        #1;
        check(!cmd_ready && cfg_req_valid==0 && !rsp_valid && !source_closed,reason);
        tick();
        check(protocol_fault && requests[0]==0 && requests[1]==0 && acknowledgements==0,
              "inexact input cannot pay or silently open source close");
    endtask

    initial begin
        fresh(); configured_close(); tick();
        check(cfg_owed===2'b11 && requests[0]==1 && requests[1]==1, "each physical disable is booked separately");
        cfg_terminal_allow=0; respond(3,EXPECTED_REVOKE,{2'd1,2'd1}); repeat(2) tick();
        check(cfg_owed==3 && actual_revoke_paid==0 && !rsp_valid, "held raw revoked is not paid");
        cfg_terminal_allow=2'b01; #1;
        check(actual_revoke_paid==2'b01,"native lane 0 pays alone");
        tick(); fixture_rsp_valid=2'b10; cfg_terminal_allow=2'b10; #1;
        check(cfg_owed==2'b10 && actual_revoke_paid==2'b10 && !rsp_valid, "lane 1 must independently pay");
        tick(); fixture_rsp_valid=0; #1; check_report(0,3);
        held_report=report; rsp_ready=1'bx; repeat(2) tick();
        check(report===held_report && rsp_valid && paid_reports==0 && !source_closed && presentations>=2,
              "held public report is stable across unknown READY");
        pay_report(1);
        cmd_valid=1; repeat(3) tick();
        check(requests[0]==1 && requests[1]==1 && payments[0]==1 && payments[1]==1 && !rsp_valid,
              "duplicate close is absent even after payment");

        fresh(); second_boot_take=1; refuse("a second boot cannot substitute for first source retirement");
        fresh(); first_closed(); second_boot_id=first_closed_boot_id; second_boot_take=1;
        refuse("an earlier boot ID cannot qualify second source");
        fresh(); lease(); install_base={2{32'h300}}; install_end={2{32'h340}}; install_valid=2'b11;
        refuse("original destination CFG is not source CFG");
        fresh(); lease(); install_base={2{32'h340}}; install_end={2{32'h380}}; install_valid=2'b11;
        refuse("second destination CFG cannot establish source authority");
        fresh(); lease(); install_end={2{32'h2c0}}; install_valid=2'b11; refuse("truncated source range");
        fresh(); lease(); install_write=2'b01; install_valid=2'b11; refuse("write capability is not the read-only source policy");
        fresh(); lease(); install_tag={8'h58,8'hd8}; install_valid=2'b11; refuse("high-bit install alias across the two CFG lanes");
        fresh(); lease(); install_tag={8'he5,8'hd8}; install_valid=2'b11; refuse("install aliases the other lane's future disable");
        fresh(); lease(); excluded_cfg_classes[7'h65]=1; install_valid=2'b11; refuse("disable aliases excluded retired CFG class");
        fresh(); lease(); install_tag[0]='x; install_valid=2'b11; refuse("unknown install identity not owned");
        fresh(); lease(); install_offer(); respond(3,{8'hdb,8'hd9},0);
        refuse("wrong actual installed tag cannot be inferred from ready");
        fresh(); lease(); install_offer(); respond(3,ORIGINAL_INSTALL,{2'd1,2'd0});
        refuse("revoke or denial cannot be treated as source installation");
        fresh(); lease(); install_offer(); consume_take=1; refuse("a held or missing install response is not both paid installs");
        fresh(); lease(); install_offer(); install_pays(); consume_epoch=first_closed_epoch; consume_take=1;
        refuse("first-source import echo is not second consume");
        fresh(); lease(); install_offer(); install_pays(); consume_prepare=second_lease_prepare+1; consume_take=1;
        refuse("consume cookie must match the exact paid second lease");
        fresh(); lease(); install_offer(); install_pays(); consume_base=48'h2ff; consume_take=1;
        refuse("consume end cannot wrap or cross source aperture");
        fresh(); lease(); install_offer(); install_pays(); start_consume();
        guard_req_valid=1; guard_req_take=1; guard_req_beat[0]=25'd9; guard_req_tag[0]=8'hd0;
        refuse("earlier per-Guard native tag alias refused during second source");
        fresh(); lease(); install_offer(); install_pays(); start_consume();
        guard_req_valid=1; guard_req_take=1; guard_req_beat[0]=25'd12;
        refuse("actual target beat on source tap is rejected");
        fresh(); lease(); install_offer(); install_pays(); start_consume();
        guard_req_valid=1; guard_req_take=1; guard_req_beat[0]=25'd9; guard_req_op[0]=2'd1;
        refuse("actual source WRITE cannot establish read completion");
        fresh(); lease(); install_offer(); install_pays(); start_consume(); selected_reads();
        source_byte_take=1; source_byte_last=1; refuse("early byte marked last");
        fresh(); lease(); install_offer(); install_pays(); start_consume(); selected_reads(); selected_bytes(0);
        check(protocol_fault && !cmd_ready, "final byte without last cannot qualify");
        fresh(); lease(); install_offer(); install_pays(); start_consume(); selected_bytes(1); source_terminal_take=1;
        refuse("forged serializer/terminal cannot replace real guard coverage");
        fresh(); stream_through(); source_slot_idle=2'b01; source_terminal_take=1;
        refuse("held reader slot cannot be retired");
        fresh(); stream_through(); source_terminal_tag=8'he5; source_terminal_take=1;
        refuse("terminal must carry consumed source tag, not CFG tag");
        fresh(); stream_through(); p245_take=1; refuse("P245 cannot replace separate paid source terminal");
        fresh(); stream_through(); source_ended(); p245_take=1; previous_routes_fenced=1;
        refuse("P245 logical fence does not imply stock empty");
        fresh(); stream_through(); source_ended(); p245_take=1; p245_stock_empty=1; previous_routes_fenced=1;
        p245_prepare=p245_prepare-1; refuse("retired stale prepare identity cannot close later source");
        fresh(); stream_through(); source_ended(); p245_take=1; p245_stock_empty=1; previous_routes_fenced=1;
        p245_seen=2'b01; refuse("DEALLOC without exact empty QUERY does not qualify");
        fresh(); stream_through(); source_ended(); retire_exact(); cmd_source_tag=8'hf2;
        refuse("same low order tag class cannot stand for exact source tag");

        fresh(); configured_close(); independent_fault=1'bx; #1;
        check(cfg_req_valid==0, "pre-exposed fault cannot emit either disable");
        tick(); check_report(3,0); pay_report(0);
        check(requests[0]==0 && requests[1]==0 && protocol_fault, "no actual cfg effects on unoffered fault");

        fresh(); configured_close(); allow_cfg=2'b01; tick();
        check(cfg_owed==2'b01 && requests[0]==1 && requests[1]==0 && cfg_req_valid==2'b10, "accepted plus held raw lane");
        cfg_route_owned=2'b01; cfg_terminal_allow=2'b01;
        respond(1,EXPECTED_REVOKE,{2'd1,2'd1});
        check(cfg_req_valid==2'b10 && cfg_req_tag[1]===8'he6 && actual_revoke_paid==2'b01,
              "route alarm cannot withdraw prior held lane or pending exact response");
        tick(); fixture_rsp_valid=0; allow_cfg=2'b10; tick();
        check(cfg_owed==2'b10 && requests[1]==1 && protocol_fault, "stalled second lane accepts exactly once after fault");
        cfg_terminal_allow=2'b10; respond(2,EXPECTED_REVOKE,{2'd1,2'd1}); tick(); fixture_rsp_valid=0; #1;
        check_report(3,3); pay_report(0);

        fresh(); configured_close(); corrupt_disable=2'b10; tick();
        respond(3,EXPECTED_REVOKE,{2'd1,2'd1});
        check(actual_revoke_paid==2'b01 && cfg_rsp_ready==2'b11,"malformed raw disable can pay physically but not as proof");
        tick(); fixture_rsp_valid=0; #1; check_report(3,1); pay_report(0);

        fresh(); configured_close(); tick(); respond(3,{8'he5,8'he6},{2'd1,2'd1});
        check(cfg_rsp_ready==0 && cfg_owed==3 && actual_revoke_paid==0, "cross-lane echoes cannot pay");
        tick(); respond(3,EXPECTED_REVOKE,{2'd1,2'd1}); tick();
        check(cfg_rsp_ready==0 && cfg_owed==3 && !rsp_valid, "rewritten held native header is still foreign");
        fixture_rsp_valid=0; tick(); respond(3,EXPECTED_REVOKE,{2'd1,2'd1}); tick(); fixture_rsp_valid=0; #1;
        check_report(3,3); pay_report(0);

        fresh(); configured_close(); tick();
        respond(3,EXPECTED_REVOKE,{2'd0,2'd1}); tick(); fixture_rsp_valid=0; #1;
        check_report(3,1); pay_report(0);

        fresh(); configured_close(); tick();
        respond(3,EXPECTED_REVOKE,{2'd1,2'd1}); tick(); fixture_rsp_valid=0; #1;
        check_report(0,3); held_report=report; independent_fault=1; repeat(2) tick();
        check(report===held_report && protocol_fault, "late fault freezes good public tuple but prevents qualification");
        pay_report(0);

        fresh();
        stream_through();
        source_ended();
        source_phy_idle = 0;
        repeat (7) begin
            tick();
        end
        check(!source_fence_valid && !cmd_ready && !cfg_route_pinned && !protocol_fault
              && {source_fence_epoch,source_fence_prepare,source_fence_tag} === {consume_epoch,consume_prepare,consume_tag}
              && {source_installed,source_revoked,source_guard_owed,cfg_owed} === 8'hc0,
              "a shared PHY operation preserves the spent source identity without asserting a data fence");
        source_phy_idle = 1;
        tick();
        check(source_fence_valid && !cmd_ready && !source_closed && !cfg_route_pinned,
              "a quiet PHY restores the passive fence without granting closure");

`ifdef P248_SOURCE_ERROR
        error_exercise();
`else
        $display("P246 second source close four-state PASS: %0d checks, %0d cases",checks,cases);
`endif
        $finish;
    end
`endif
`ifdef P246_REAL_SOURCE
    // Exact stock feeder and both exact stock window adapters. The two
    // backing guarded media shapes are deterministic behavioral fixtures.
    wire feed_ready, feed_out_valid, feed_out_ready, feed_rsp_valid;
    wire [7:0] feed_byte;
    wire [1:0] feed_guard_fault;
    wire feed_fault;
    wire [1:0] frame_req, frame_ready, frame_rsp_valid, frame_rsp_ready;
    wire [1:0][1:0] frame_req_op, frame_rsp_op;
    wire [1:0][24:0] frame_req_beat;
    wire [1:0][7:0] frame_req_tag, frame_rsp_tag;
    wire [1:0][511:0] frame_req_data, frame_rsp_data;
    wire [1:0][63:0] frame_req_strobe;
    wire [1:0] frame_rsp_ce, frame_rsp_error;
    wire [1:0] client_ready, client_rsp_valid, window_fault, guard_ready, peripheral_rsp_ready;
    wire [1:0][1:0] client_rsp_op;
    wire [1:0][7:0] client_rsp_tag;
    wire [1:0][2:0] client_rsp_status;
    wire [1:0][511:0] client_rsp_data, raw_data, guard_data_unused;
    wire [1:0] client_rsp_ce, client_rsp_error, model_pending;
    logic seen_both_slots;
    int verified_bytes;
    wire p246_model_guard_quiet = model_pending == 2'b00;

    assign consume_take = feed_offer && feed_ready;
    assign feed_out_ready = allow_bytes || !source_byte_last;
    assign source_byte_take = feed_out_valid && feed_out_ready;
    assign source_terminal_take = feed_rsp_valid && allow_terminal;
    wire [1:0] reader_slot_busy;
    assign source_slot_idle = ~reader_slot_busy;
    assign source_phy_idle = p246_model_guard_quiet;
    assign guard_req_take = guard_req_valid & guard_ready;
    assign guard_rsp_take = guard_rsp_valid & peripheral_rsp_ready;
    assign guard_rsp_op='0;
    assign guard_rsp_error='0;
    assign guard_rsp_corrected='0;
    VX_dxa_v2_hbm_two_slot_frame_feed #(.READ_TAG(8'hc0)) u_feed (
        .reader_slot_busy,
        .clk,.reset,.cmd_valid(feed_offer),.cmd_ready(feed_ready),.cmd_tag(consume_tag),
        .cmd_base(consume_base),.cmd_bytes(consume_bytes),.cmd_window_base(32'h240),.cmd_window_end(32'h300),
        .out_valid(feed_out_valid),.out_ready(feed_out_ready),.out_data(feed_byte),.out_last(source_byte_last),
        .rsp_valid(feed_rsp_valid),.rsp_ready(allow_terminal),.rsp_tag(source_terminal_tag),
        .rsp_status(source_terminal_status),.rsp_bytes(source_terminal_bytes),.rsp_prefix_corrected(source_terminal_corrected),
        .guard_req_valid(frame_req),.guard_req_ready(frame_ready),.guard_req_op(frame_req_op),
        .guard_req_beat(frame_req_beat),.guard_req_tag(frame_req_tag),.guard_req_data(frame_req_data),
        .guard_req_strobe(frame_req_strobe),.guard_rsp_valid(frame_rsp_valid),.guard_rsp_ready(frame_rsp_ready),
        .guard_rsp_op(frame_rsp_op),.guard_rsp_tag(frame_rsp_tag),.guard_rsp_data(frame_rsp_data),
        .guard_rsp_corrected(frame_rsp_ce),.guard_rsp_error(frame_rsp_error),
        .guard_protocol_fault(feed_guard_fault),.protocol_fault(feed_fault)
    );
    for (genvar g=0;g<2;++g) begin : g_actual
        assign frame_ready[g] = !probe_active[g] && client_ready[g];
        assign frame_rsp_valid[g] = !probe_active[g] && client_rsp_valid[g];
        assign frame_rsp_op[g] = client_rsp_op[g];
        assign frame_rsp_tag[g] = client_rsp_tag[g];
        assign frame_rsp_data[g] = client_rsp_data[g];
        assign frame_rsp_ce[g] = client_rsp_ce[g];
        assign frame_rsp_error[g] = client_rsp_error[g];
        VX_hbm3e_guarded_window_port u_source_window (
            .clk,.reset,.cfg_valid(selected_cfg_valid[g]),.cfg_ready(physical_cfg_ready[g]),
            .cfg_enable(cfg_native_enable[g]),.cfg_allow_read(cfg_native_read[g]),.cfg_allow_write(cfg_native_write[g]),
            .cfg_window_base(cfg_native_base[g]),.cfg_window_end(cfg_native_end[g]),.cfg_tag(cfg_native_tag[g]),
            .cfg_rsp_valid(cfg_native_rsp_valid[g]),.cfg_rsp_ready(selected_cfg_rsp_ready[g]),
            .cfg_rsp_tag(cfg_native_rsp_tag[g]),.cfg_rsp_status(cfg_native_rsp_status[g]),
            .client_req_valid(probe_active[g] ? probe_valid[g] : frame_req[g]),.client_req_ready(client_ready[g]),
            .client_req_op(probe_active[g] ? 2'(probe_write[g]) : frame_req_op[g]),
            .client_req_beat(probe_active[g] ? 25'd9 : frame_req_beat[g]),
            .client_req_tag(probe_active[g] ? 8'h9d : frame_req_tag[g]),
            .client_req_data(probe_active[g] ? 512'd0 : frame_req_data[g]),
            .client_req_strobe(probe_active[g] ? (probe_write[g] ? '1 : '0) : frame_req_strobe[g]),
            .client_rsp_valid(client_rsp_valid[g]),.client_rsp_ready(probe_active[g] ? probe_ready[g] : frame_rsp_ready[g]),
            .client_rsp_op(client_rsp_op[g]),.client_rsp_tag(client_rsp_tag[g]),.client_rsp_data(client_rsp_data[g]),
            .client_rsp_corrected(client_rsp_ce[g]),.client_rsp_error(client_rsp_error[g]),.client_rsp_status(client_rsp_status[g]),
            .guard_req_valid(guard_req_valid[g]),.guard_req_ready(guard_ready[g]),.guard_req_op(guard_req_op[g]),
            .guard_req_beat(guard_req_beat[g]),.guard_req_tag(guard_req_tag[g]),.guard_req_data(guard_data_unused[g]),
            .guard_req_strobe(guard_req_strobe[g]),.guard_rsp_valid(guard_rsp_valid[g]),.guard_rsp_ready(peripheral_rsp_ready[g]),
            .guard_rsp_op(guard_rsp_op[g]),.guard_rsp_tag(guard_rsp_tag[g]),.guard_rsp_data(raw_data[g]),
            .guard_rsp_corrected(guard_rsp_corrected[g]),.guard_rsp_error(guard_rsp_error[g]),.protocol_fault(window_fault[g])
        );

        logic owed;
        logic [1:0] hold_cycles;
        logic [24:0] beat_q;
        logic [7:0] tag_q;
        assign model_pending[g] = owed;
        assign guard_ready[g] = !owed;
        assign guard_rsp_valid[g] = owed && hold_cycles==0;
        assign guard_rsp_tag[g] = guard_rsp_valid[g] ? tag_q : '0;
        for (genvar j=0;j<64;++j)
            assign raw_data[g][8*j+:8] = 8'(({7'd0,beat_q}<<6)+j);
        always @(posedge clk) begin
            if (reset) begin
                owed <= 0; hold_cycles <= 0; beat_q <= 0; tag_q <= 0;
            end else if (guard_req_take[g]) begin
                if (guard_req_op[g] !== 2'd0 || guard_req_strobe[g] !== '0 || guard_data_unused[g] !== '0)
                    $fatal(1,"source emitted a non-READ payload");
                owed <= 1;
                hold_cycles <= 2'(2-g);
                beat_q <= guard_req_beat[g]; tag_q <= guard_req_tag[g];
            end else if (guard_rsp_take[g]) owed <= 0;
            else if (owed && hold_cycles != 0) hold_cycles <= hold_cycles-1;
        end
    end
    always @(posedge clk) begin
        if (reset) begin
            seen_both_slots <= 0; verified_bytes <= 0;
        end else begin
            if (source_slot_idle === 2'b00) seen_both_slots <= 1;
            if (source_byte_take) begin
                if (feed_byte !== 8'(consume_base + 48'(verified_bytes))
                    || source_byte_last !== (verified_bytes+1 == consume_bytes))
                    $fatal(1,"native two-slot source data/last reordered at %0d",verified_bytes);
                verified_bytes <= verified_bytes+1;
            end
        end
    end

    task automatic probe_denied(input logic [1:0] write_mask, input logic [2:0] reason);
        automatic int orig = reads[0]+reads[1];
        probe_write=write_mask; probe_active=2'b11; probe_valid=2'b11; #1;
        check(client_ready==2'b11, "upper test client can present to the two same adapters");
        tick(); probe_valid=0;
        check(client_rsp_valid==2'b11 && client_rsp_error==2'b11 && client_rsp_ce==0
              && client_rsp_status=={reason,reason} && guard_req_valid==0,
              "local denial, not a new raw guard request");
        check(client_rsp_tag==16'h9d9d && client_rsp_data=='0
              && client_rsp_op=={2'(write_mask[1]),2'(write_mask[0])}, "same adapter returns owned typed deny");
        probe_ready=2'b11; tick(); probe_ready=0; probe_active=0; #1;
        check(reads[0]+reads[1]==orig && !protocol_fault,"denial creates zero new physical data commands");
    endtask
    task automatic actual_stream;
        consume_base=48'h27c; consume_bytes=32'd132;
        feed_offer=1; #1;
        check(consume_take,"real feeder accepts exact second consume");
        tick(); feed_offer=0;
        for (int i=0;i<480 && !source_byte_last;++i) tick();
        check(source_byte_last && verified_bytes==131 && !feed_rsp_valid && !source_closed,
              "real feeder reaches ordered last byte but cannot pay while it stalls");
        repeat(3) tick();
        check(source_byte_last && verified_bytes==131 && !feed_rsp_valid,"held last byte remains unpaid");
        allow_bytes=1; tick();
        for (int i=0;i<16 && !feed_rsp_valid;++i) tick();
        check(feed_rsp_valid && !source_terminal_take && source_terminal_status==0
              && source_terminal_tag==consume_tag && source_terminal_bytes==consume_bytes,
              "real later terminal holds independently of byte 132");
        check(verified_bytes==132 && seen_both_slots && reads[0]>0 && reads[1]>0
              && source_slot_idle==2'b11 && source_phy_idle && accepted_guard_classes!='0,
              "both real slots overlap, ordered bytes verified and their data debt clears");
        repeat(2) tick();
        check(feed_rsp_valid && !source_closed && !cmd_ready && !protocol_fault && !source_fence_valid,
              "held real source terminal is not physical source closure");
        allow_terminal=1; tick(); allow_terminal=0;
        check(!feed_rsp_valid && !feed_fault && feed_guard_fault==0 && window_fault==0
              && !protocol_fault && cfg_req_valid==0 && source_fence_valid && source_guard_owed==0
              && {source_fence_epoch,source_fence_prepare,source_fence_tag} === {consume_epoch,consume_prepare,consume_tag},
              "exact native source pay; no automatic disable or post");
    endtask

    initial begin
        fresh(); lease(); install_offer(); install_pays();
        probe_denied(2'b11,3'd3);
        actual_stream(); retire_exact(); book();
        cfg_terminal_allow=0; tick();
        check(cfg_owed==3 && cfg_native_rsp_valid==3 && cfg_native_rsp_status==4'b0101
              && actual_revoke_paid==0 && !source_closed && !rsp_valid,"real held native REVOKED receipts are unpaid");
        cfg_terminal_allow=2'b01; #1;
        check(actual_revoke_paid==2'b01,"only paid stock lane 0 confirms revocation");
        tick(); cfg_terminal_allow=2'b10; #1;
        check(cfg_owed==2'b10 && actual_revoke_paid==2'b10 && !source_closed,
              "different actual adapter pays its own disable later");
        tick(); check_report(0,3); pay_report(1);
        probe_denied(2'b00,3'd1);
        probe_denied(2'b11,3'd1);
        check(requests[0]==1 && requests[1]==1 && payments[0]==1 && payments[1]==1 && acknowledgements==1,
              "only one successful native revoke per actual adapter, zero new source transport");

        fresh(); lease(); install_offer(); install_pays(); actual_stream(); retire_exact(); book();
        allow_cfg=2'b01; cfg_terminal_allow=0; tick();
        check(cfg_owed==2'b01 && cfg_req_valid==2'b10 && cfg_native_rsp_valid==2'b01,
              "actual lane 0 accepted; actual second disable still held");
        independent_fault=1; cfg_terminal_allow=2'b01; #1;
        check(cfg_req_valid==2'b10 && actual_revoke_paid==2'b01, "fault does not retract the held or accepted native debt");
        tick(); allow_cfg=2'b10; cfg_terminal_allow=2'b10; tick();
        check(cfg_owed==2'b10 && cfg_native_rsp_valid==2'b10 && actual_revoke_paid==2'b10,
              "second independently held real disable must drain even after scope loss");
        tick(); check_report(3,3); pay_report(0);
        check(!source_closed && requests[0]==1 && requests[1]==1 && payments[0]==1 && payments[1]==1
              && protocol_fault, "paid physical disable under fault is not a third-boot handoff");

`ifdef P248_SOURCE_ERROR
        error_exercise();
`else
        $display("P246 exact two-slot source/stock adapter composition PASS: %0d checks, %0d cases",checks,cases);
`endif
        $finish;
    end
`endif
`ifdef P248_SOURCE_ERROR
    `include "tb_second_source_error_revoke.svh"
`endif
endmodule
