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
`ifdef DXA_READ_FAILURE
    logic collateral, diagnostic_ready;
    logic expected_cleanup, expected_fence, expected_known;
    integer verify_payments, diagnostic_payments, returns;
    wire verify_fault = window_fault || collateral;
`else
    wire verify_fault = window_fault;
`endif
    VX_dxa_v2_second_guarded_result_verify_owner u_verify (
        .clk,
        .reset,
        .independent_fault (verify_fault),
        .lease_live        (1'b1),
        .lease_epoch       (32'd13),
        .lease_prepare_id  (32'd81),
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
`ifdef DXA_READ_FAILURE
    // The source and grant context are fixtures. All C3 operations and
    // payments below are from the stock adapter and real verify owner.
    wire [3:0] debt, snapshot_debt;
    wire fenced, diag_fault, diagnostic_valid;
    wire [31:0] epoch, prepare;
    wire [7:0] source, desc, writer, reader;
    wire [63:0] destination;
    wire [1:0] operation, installed, revoked, cfg_owed, guard_owed;
    wire [2:0] status;
    wire data_fenced, read_revoked, grant_live, host_visible, tmem_live;
    wire reuse, reset_required, ownership_known, cleanup_fault;
    integer diagnostic_cases;
    VX_dxa_v2_second_read_failure_owner #(
        .ENABLE_FAILURE (1'b1)
    ) u_failure (
        .clk,
        .reset,
        .independent_fault          (verify_fault || owner_fault),
        .source_fence_valid         (1'b1),
        .source_fence_epoch         (32'd13),
        .source_fence_prepare       (32'd81),
        .source_fence_tag           (8'h72),
        .source_installed           (2'b11),
        .source_revoked             (2'b00),
        .source_cfg_owed            (2'b00),
        .source_guard_owed          (2'b00),
        .source_revoke_take         (1'b0),
        .source_revoke_active       (1'b0),
        .source_revoke_known        (2'b00),
        .source_revoke_permit       (),
        .source_revoke_epoch        (),
        .source_revoke_prepare      (),
        .source_revoke_tag          (),
        .source_revoke_status       (),
        .source_revoke_fault_sample (),
        .data_quiet                 (!guard_req_valid && !fabric_valid && !read_valid && !read_rsp_valid),
        .lease_live                 (1'b1),
        .lease_epoch                (32'd13),
        .lease_prepare              (32'd81),
        .write_grant_live           (1'b1),
        .write_grant_epoch          (32'd13),
        .write_grant_base           (64'h340),
        .write_grant_end            (64'h380),
        .host_valid                 (1'b0),
        .reuse_witness              (1'b0),
        .write_pay                  (write_take),
        .write_epoch                (32'd13),
        .write_prepare              (32'd81),
        .write_desc                 (8'h19),
        .write_tag                  (8'h62),
        .write_destination          (64'h340),
        .write_status               (2'd0),
        .write_paid                 (1'b1),
        .write_window_status        (3'd0),
        .cmd_take                   (cmd_valid && cmd_ready),
        .cmd_enable                 (1'b1),
        .cmd_epoch                  (32'd13),
        .cmd_prepare                (32'd81),
        .cmd_desc                   (8'h19),
        .cmd_write_tag              (8'h62),
        .cmd_read_tag               (8'h55),
        .cfg_take                   (cfg_valid && cfg_ready),
        .cfg_enable,
        .cfg_allow_read,
        .cfg_allow_write,
        .cfg_base,
        .cfg_end,
        .cfg_tag,
        .cfg_pay                    (cfg_rsp_valid && cfg_rsp_ready),
        .cfg_rsp_tag,
        .cfg_rsp_status,
        .read_take                  (read_valid && read_ready),
        .read_op,
        .read_beat,
        .read_tag,
        .guard_take                 (guard_req_valid && fabric_ready),
        .guard_op                   (guard_req_op),
        .guard_beat                 (guard_req_beat),
        .guard_tag                  (physical_req_tag),
        .guard_pay                  (fabric_valid && guard_rsp_ready),
        .guard_rsp_tag              (fabric_tag),
        .guard_rsp_op               (2'd0),
        .guard_rsp_error            (fabric_error),
        .guard_rsp_corrected        (fabric_corrected),
        .guard_rsp_zero             (fabric_data === '0),
        .read_pay                   (read_rsp_valid && read_rsp_ready),
        .read_rsp_op,
        .read_rsp_tag,
        .read_rsp_status,
        .read_rsp_error,
        .read_rsp_corrected,
        .read_rsp_zero              (read_rsp_payload === '0),
        .verify_pay                 (rsp_valid && rsp_ready === 1'b1),
        .verify_epoch               (rsp_epoch),
        .verify_prepare             (rsp_prepare_id),
        .verify_desc                (rsp_desc),
        .verify_write_tag           (rsp_write_tag),
        .verify_read_tag            (rsp_read_tag),
        .verify_destination         (rsp_destination),
        .verify_status              (rsp_status),
        .verify_install_paid        (rsp_install_paid),
        .verify_read_paid           (rsp_read_paid),
        .verify_revoke_paid         (rsp_revoke_paid),
        .verify_read_status         (rsp_read_status),
        .verify_corrected           (rsp_read_corrected),
        .verify_empty               ({rsp_verified_bytes,rsp_verified_payload} === '0),
        .verify_full                (rsp_verified_bytes === 7'd64),
        .verify_owed                (debt),
        .quarantined                (fenced),
        .protocol_fault             (diag_fault),
        .rsp_valid                  (diagnostic_valid),
        .rsp_ready                  (diagnostic_ready),
        .rsp_epoch                  (epoch),
        .rsp_prepare                (prepare),
        .rsp_source_tag             (source),
        .rsp_desc                   (desc),
        .rsp_write_tag              (writer),
        .rsp_read_tag               (reader),
        .rsp_destination            (destination),
        .rsp_op                     (operation),
        .rsp_read_status            (status),
        .rsp_installed              (installed),
        .rsp_revoked                (revoked),
        .rsp_cfg_owed               (cfg_owed),
        .rsp_guard_owed             (guard_owed),
        .rsp_verify_owed            (snapshot_debt),
        .rsp_data_fenced            (data_fenced),
        .rsp_read_revoked           (read_revoked),
        .rsp_write_grant_live       (grant_live),
        .rsp_host_visible           (host_visible),
        .rsp_tmem_live              (tmem_live),
        .rsp_reuse                  (reuse),
        .rsp_reset_required         (reset_required),
        .rsp_ownership_known        (ownership_known),
        .rsp_cleanup_fault          (cleanup_fault)
    );

    wire receipt_exact = {epoch,prepare,source,desc,writer,reader,destination,operation,status}
        === {32'd13,32'd81,8'h72,8'h19,8'h62,8'h55,64'h340,2'd0,3'd5}
        && {installed,revoked,cfg_owed,guard_owed,snapshot_debt,debt} === 16'hc000
        && {data_fenced,read_revoked,grant_live,host_visible,tmem_live,reuse,reset_required,
            ownership_known,cleanup_fault} === {expected_fence,6'b110101,expected_known,expected_cleanup};
`endif
    task automatic ck(input logic okay,input string why);
        if (okay!==1'b1) $fatal(1,"stock %0d: %s",checks,why);
        checks++;
    endtask
    task automatic tick;
        #1;
        if (!reset) begin
`ifdef DXA_READ_FAILURE
            if (diagnostic_valid && (rsp_valid || !fenced || !receipt_exact || guard_req_valid
                || cfg_valid || read_valid || revokes != 1 || natives != 1)) begin
                $fatal(1, "failure terminal must follow the paid stock read and real disable");
            end
            if (fabric_valid && guard_rsp_ready) begin
                returns++;
                if (rsp_valid) begin
                    expected_known = 0;
                end
            end
            if (rsp_valid && rsp_ready === 1'b1) begin
                verify_payments++;
                expected_cleanup = owner_fault || window_fault || collateral || fabric_valid || rsp_status == 3;
                expected_fence = !fabric_valid;
            end
            if (diagnostic_valid && diagnostic_ready === 1'b1) begin
                diagnostic_payments++;
            end
`endif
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
`ifdef DXA_READ_FAILURE
    task automatic collect(input logic media, input logic stale);
        diagnostic_cases++;
        if (media) begin
            repeat (11) begin
                if (diagnostic_valid !== 1'b1 || receipt_exact !== 1'b1 || diag_fault !== collateral) begin
                    $fatal(1, "missing or unstable stock read diagnostic");
                end
                tick();
            end
            diagnostic_ready = 1;
            tick();
        end
        repeat (64) begin
            if (diagnostic_valid !== 1'b0 || fenced !== media || diag_fault !== (stale || collateral)
                || debt !== (stale ? 4'b1101 : 4'b0000) || guard_req_valid || cfg_valid || read_valid || rsp_valid) begin
                $fatal(1, "unexpected post-terminal stock activity or lost evidence");
            end
            tick();
        end
    endtask
`endif

    task automatic fresh;
`ifdef DXA_READ_FAILURE
        collateral = 0;
        diagnostic_ready = 0;
        expected_cleanup = 0;
        expected_fence = 1;
        expected_known = 1;
        verify_payments = 0;
        diagnostic_payments = 0;
        returns = 0;
`endif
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
`ifdef DXA_READ_FAILURE
        collect(media, stale);
`endif
    endtask
`ifdef DXA_READ_FAILURE
    // Inject a physical second return after the genuine status-5 beat.
    // The stock window accepts and diagnoses that extra head even when
    // the original client, revoke or public report pays on the same edge.
    task automatic late_return(input int boundary, input int shape);
        fresh();
        offer();
        fabric_error = 1;
        fabric_data = '0;
        fabric_valid = 1;
        tick();
        fabric_valid = 0;
        ck(returns == 1 && fenced && debt == 5 && !diag_fault && read_rsp_status == 5,
           "exact matched Guard failure precedes the independent disturbance");
        for (int edge_id = 0; edge_id < 8; ++edge_id) begin
            if (edge_id == boundary) begin
                if (shape < 3) begin
                    fabric_valid = 1;
                    fabric_error = shape == 0;
                    fabric_data = shape == 0 ? '0 : DATA;
                    // The previous offer is no longer valid. Reuse its
                    // saved external token, with or without the alias.
                    fabric_tag = fabric_tag ^ (shape == 2 ? 8'h80 : 8'h00);
                    ck(guard_rsp_ready, "duplicate actually enters the stock adapter");
                end else begin
                    rsp_ready = shape == 3 ? 1'bx : 1'bz;
                end
            end
            if (edge_id == 4) begin
                ck(verify_payments == 0 && rsp_valid && rsp_read_status == 5
                    && rsp_install_paid && rsp_read_paid && rsp_revoke_paid && !rsp_verified_bytes
                    && rsp_verified_payload === '0 && (rsp_status == 1 || rsp_status == 3),
                    "public error must retain the paid lower operations until exact READY");
                rsp_ready = 1;
            end
            if (edge_id == 6) begin
                diagnostic_ready = 1;
            end
            tick();
            fabric_valid = 0;
            if (edge_id == 4 || edge_id == 5) begin
                ck(verify_payments == 1 && diagnostic_valid && status == 5 && !debt
                    && diagnostic_payments == 0 && receipt_exact
                    && cleanup_fault == (boundary <= 4 && shape < 3),
                    "owned verification payment always exposes the original media error");
            end
        end
        repeat (128) begin
            tick();
            if (!fenced || debt != 0 || diagnostic_valid || rsp_valid || cfg_valid || guard_req_valid || read_valid
                || verify_payments != 1 || diagnostic_payments != 1 || diag_fault !== (shape < 3)) begin
                $fatal(1, "lost or repeated original error after secondary disturbance");
            end
        end
        ck(returns == (shape < 3 ? 2 : 1) && installs == 1 && revokes == 1 && natives == 1 && client_takes == 1,
           "one owned physical transaction despite an additional unowned head");
        diagnostic_cases++;
    endtask
`endif

    initial begin
`ifdef DXA_READ_FAILURE
        diagnostic_cases = 0;
`endif
        checks=0;fresh();offer();completion(0,0,0,0);
        fresh();offer();completion(1,0,0,0);
        fresh();offer();completion(0,1,0,0);
        fresh();offer();completion(0,0,1,0);
        fresh();offer();completion(0,0,0,1);
`ifdef DXA_READ_FAILURE
        if (checks != 102) begin
            $fatal(1, "missing original stock verification controls");
        end
        fresh();
        offer();
        repeat (128) begin
            if (debt !== 4'b1101 || rsp_valid || diagnostic_valid || diag_fault || fenced || revokes != 0) begin
                $fatal(1, "denied physical response escaped");
            end
            tick();
        end
        fabric_error = 1;
        fabric_data = '0;
        fabric_valid = 1;
        tick();
        fabric_valid = 0;
        collateral = 1;
        repeat (3) begin
            tick();
        end
        if (!rsp_valid || rsp_status !== 2'd3 || rsp_read_status !== 3'd5 || !rsp_revoke_paid
            || !owner_fault || !fenced || diagnostic_valid || debt !== 4'b0001) begin
            $fatal(1, "independent fault cannot substitute for the actual original error");
        end
        rsp_ready = 1;
        tick();
        collect(1, 0);
        for (int shape = 0; shape < 3; ++shape) begin
            for (int at = 0; at < 8; ++at) begin
                late_return(at, shape);
            end
        end
        late_return(3, 3);
        late_return(3, 4);
        $display("SECOND_READ_FAILURE_STOCK_PASS cases=%0d checks=%0d", diagnostic_cases, checks);
`else
        $display("P242_SECOND_VERIFY_STOCK_WINDOW_PASS checks=%0d",checks);
`endif
        $finish;
    end
endmodule
