// SPDX-License-Identifier: Apache-2.0
// Same-clock, reset-delimited trusted transport for the fixed P165 queue.
// It does not implement the legacy CP ring or a generic MMIO address map.
module VX_dxa_v2_b2_guarded_host_transport
    import VX_dxa_v2_b2_guarded_transport_pkg::*;
    import VX_dxa_v2_b2_descriptor_queue_pkg::*;
(
    input wire clk,
    input wire reset,
    input wire trusted_enable,
    input wire stop_new,

    input wire command_valid,
    output wire command_ready,
    input command_t command,
    output wire disposition_valid,
    input wire disposition_ready,
    output disposition_t disposition,
    output wire initialization_valid,
    input wire initialization_ready,
    output initialization_receipt_t initialization,

    output wire boot_result_valid,
    input wire boot_result_ready,
    output boot_receipt_t boot_result,
    output wire ingest_result_valid,
    input wire ingest_result_ready,
    output ingest_receipt_t ingest_result,
    output wire post_result_valid,
    input wire post_result_ready,
    output post_receipt_t post_result,
    output wire completion_valid,
    input wire completion_ready,
    output completion_header_t completion,
    output service_report_t completion_service,

    output wire boot_valid,
    input wire boot_ready,
    output wire [31:0] boot_epoch,
    output wire seed_valid,
    input wire seed_ready,
    output wire [31:0] seed_epoch,
    output wire [2:0] seed_index,
    output wire [511:0] seed_data,
    input wire boot_rsp_valid,
    output wire boot_rsp_ready,
    input wire [31:0] boot_rsp_epoch,
    input wire [3:0] boot_rsp_status,
    input wire [3:0] boot_rsp_paid_mask,
    input wire boot_rsp_write_cfg_paid,
    input wire boot_rsp_read_cfg_paid,
    input wire metadata_activated,

    output wire ingest_valid,
    input wire ingest_ready,
    output wire [63:0] ingest_ticket,
    output wire [31:0] ingest_epoch,
    output wire [7:0] ingest_tag,
    input wire ingest_rsp_valid,
    output wire ingest_rsp_ready,
    input wire [63:0] ingest_rsp_ticket,
    input wire [31:0] ingest_rsp_epoch,
    input wire [7:0] ingest_rsp_tag,
    input wire [3:0] ingest_rsp_status,
    input wire [1:0] ingest_rsp_meta_beats,
    input wire ingest_rsp_stage_paid,

    input wire host_valid,
    output wire host_ready,
    input completion_header_t host,
    input service_report_t host_service,
    VX_cp_axil_s_if.master axil,

    output wire parked,
    output wire protocol_fault
);
    localparam logic [1:0] OKAY = 2'b00;
    typedef enum logic [3:0] {
        COLD, BOOT_PHASE, SEED_PHASE, WAIT_ACTIVE, INGEST_PHASE,
        LO_PHASE, HI_PHASE, COMPLETION_PHASE, FINISHED
    } phase_t;
    typedef enum logic [2:0] {
        EMPTY, OFFER, AXIL_WAIT, DISPOSITION, SETUP_REPORT
    } escrow_state_t;
    typedef struct packed {
        logic [63:0] ticket;
        logic [31:0] epoch;
        logic [7:0] tag;
    } identity_t;

    phase_t phase_q;
    escrow_state_t escrow_q;
    command_t command_q;
    disposition_t disposition_q;
    initialization_receipt_t setup_result_q;
    logic exposed_q, closed_q, fault_q, armed_q;
    logic boot_refused_q, ingest_refused_q, host_refused_q;
    logic hi_accepted_q;
    logic [1:0] setup_index_q;
    logic [3:0] setup_mask_q;
    logic [2:0] seed_count_q;
    logic [1:0] stage_count_q, completion_count_q;
    identity_t accepted_identity_q, staged_identity_q [2];

    logic boot_owed_q, boot_take_reported_q;
    logic [31:0] boot_epoch_q;
    logic [15:0] boot_token_q;
    logic ingest_owed_q, ingest_take_reported_q;
    logic [15:0] ingest_token_q;
    logic post_owed_q, post_take_reported_q, post_hi_q;
    logic [15:0] post_token_q;

    logic ax_req_valid, ax_req_ready, ax_taken, ax_rsp_valid, ax_rsp_ready;
    logic [2:0] ax_req_kind, ax_taken_kind, ax_rsp_kind;
    logic [1:0] ax_rsp;
    logic ax_idle, ax_fault;

    function automatic logic known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction
    function automatic logic [63:0] ticket_of(input logic index);
        return index ? 64'd128 : 64'd64;
    endfunction
    function automatic logic same_job(input identity_t a, input identity_t b);
        return known(^{b.ticket,b.epoch,b.tag}) &&
               (a.ticket === b.ticket) && (a.epoch === b.epoch) && (a.tag === b.tag);
    endfunction

    wire unexpected_boot, unexpected_ingest, unexpected_host;
    wire live = (reset === 1'b0);
    wire authorized = (trusted_enable === 1'b1) && (stop_new === 1'b0);
    wire fresh = live && authorized && !closed_q && !fault_q && !ax_fault
        && !unexpected_boot && !unexpected_ingest && !unexpected_host;
    wire offer = live && escrow_q == OFFER;
    // Once a lower offer is exposed, a late stop cannot withdraw it.
    // For AXI-Lite, real internal writer booking is the irrevocable
    // boundary before either physical half; upper capture alone is not.
    // Seed READY in the exact P165 leaf is VALID-independent:
    // a first seed exposure is admitted on the same edge as its true take.
    wire may_offer = fresh || exposed_q;
    wire boot_takes = boot_valid && (boot_ready === 1'b1);
    wire seed_takes = seed_valid && (seed_ready === 1'b1);
    wire ingest_takes = ingest_valid && (ingest_ready === 1'b1);
    wire ax_books = ax_req_valid && ax_req_ready;
    wire setup_cmd = command_q.kind == INITIALIZE;
    wire post_cmd = (command_q.kind == POST_LO) || (command_q.kind == POST_HI);

    assign boot_valid = offer && (command_q.kind == BOOT) && may_offer;
    assign boot_epoch = command_q.epoch;
    assign seed_valid = offer && (command_q.kind == SEED) && fresh
        && (seed_ready === 1'b1) && (boot_rsp_valid === 1'b0);
    assign seed_epoch = command_q.epoch;
    assign seed_index = command_q.index;
    assign seed_data = command_q.seed_data;
    assign ingest_valid = offer && (command_q.kind == INGEST) && may_offer;
    assign ingest_ticket = command_q.ticket;
    assign ingest_epoch = command_q.epoch;
    assign ingest_tag = command_q.tag;

    assign ax_req_valid = offer && (setup_cmd || post_cmd) && may_offer && ax_idle;
    assign ax_req_kind = setup_cmd ? {1'b0,setup_index_q}
        : ((command_q.kind == POST_HI) ? 3'd5 : 3'd4);
    VX_dxa_v2_b2_transport_axil_writer writer (
        .clk, .reset, .req_valid(ax_req_valid), .req_ready(ax_req_ready), .req_kind(ax_req_kind),
        .taken(ax_taken), .taken_kind(ax_taken_kind),
        .result_valid(ax_rsp_valid), .result_ready(ax_rsp_ready),
        .result_kind(ax_rsp_kind), .result_bresp(ax_rsp), .idle(ax_idle), .protocol_fault(ax_fault),
        .axil
    );

    wire command_known = known(^command);
    logic legal_command;
    always_comb begin
        legal_command = 1'b0;
        if (command_known) begin
            case (command.kind)
                INITIALIZE: legal_command = (phase_q == COLD)
                    && ({command.ticket,command.epoch,command.tag,command.index,command.seed_data} == '0);
                BOOT: legal_command = (phase_q == BOOT_PHASE) && (command.epoch != '0)
                    && ({command.ticket,command.tag,command.index,command.seed_data} == '0);
                SEED: legal_command = (phase_q == SEED_PHASE) && (seed_count_q < 3'd4)
                    && boot_owed_q && boot_take_reported_q
                    && (command.epoch == boot_epoch_q) && (command.index == seed_count_q)
                    && ({command.ticket,command.tag} == '0);
                INGEST: legal_command = (phase_q == INGEST_PHASE) && (stage_count_q < 2'd2)
                    && !ingest_owed_q && (command.ticket == ticket_of(stage_count_q[0]))
                    && (command.epoch != '0) && ({command.index,command.seed_data} == '0);
                POST_LO: legal_command = (phase_q == LO_PHASE) && !post_owed_q
                    && ({command.ticket,command.epoch,command.tag,command.index,command.seed_data} == '0);
                POST_HI: legal_command = (phase_q == HI_PHASE) && !post_owed_q
                    && ({command.ticket,command.epoch,command.tag,command.index,command.seed_data} == '0);
                default: legal_command = 1'b0;
            endcase
        end
    end

    // Raw reports can close an unissued seed but never acknowledge it.
    // Refuse fresh capture on an older terminal edge or while it is held.
    assign command_ready = fresh && (escrow_q == EMPTY) && !ingest_owed_q
        && !post_owed_q && (boot_rsp_valid === 1'b0)
        && (phase_q != WAIT_ACTIVE) && (phase_q != COMPLETION_PHASE) && (phase_q != FINISHED);
    wire command_take = command_ready && (command_valid === 1'b1);

    assign disposition_valid = live && escrow_q == DISPOSITION;
    assign disposition = disposition_q;
    wire disposition_pay = disposition_valid && (disposition_ready === 1'b1);
    assign initialization_valid = live && escrow_q == SETUP_REPORT;
    assign initialization = setup_result_q;
    wire setup_report_pay = initialization_valid && (initialization_ready === 1'b1);

    logic boot_shape;
    logic [4:0] sent_mask, preceding_mask;
    always_comb begin
        sent_mask = (5'd1 << seed_count_q) - 5'd1;
        preceding_mask = (seed_count_q == 3'd0) ? 5'b0 : (5'd1 << (seed_count_q-3'd1)) - 5'd1;
        boot_shape = 1'b0;
        if (known(^{boot_rsp_status,boot_rsp_paid_mask,boot_rsp_write_cfg_paid,boot_rsp_read_cfg_paid})) begin
            case (boot_rsp_status)
                4'd0: boot_shape = (seed_count_q == 3'd4) && (boot_rsp_paid_mask == 4'hf)
                    && boot_rsp_write_cfg_paid && boot_rsp_read_cfg_paid;
                4'd1,4'd3,4'd4: boot_shape = (seed_count_q != 3'd0)
                    && ({1'b0,boot_rsp_paid_mask} == preceding_mask)
                    && boot_rsp_write_cfg_paid && !boot_rsp_read_cfg_paid;
                4'd2: boot_shape = (seed_count_q == 3'd0) && (boot_rsp_paid_mask == '0)
                    && !boot_rsp_write_cfg_paid && !boot_rsp_read_cfg_paid;
                4'd5: boot_shape = (seed_count_q == 3'd4) && (boot_rsp_paid_mask == 4'hf)
                    && boot_rsp_write_cfg_paid && !boot_rsp_read_cfg_paid;
                4'd6,4'd7: boot_shape = (({1'b0,boot_rsp_paid_mask} == sent_mask)
                    || ({1'b0,boot_rsp_paid_mask} == preceding_mask))
                    && ((seed_count_q == 3'd0) || boot_rsp_write_cfg_paid)
                    && (!boot_rsp_read_cfg_paid || (boot_rsp_paid_mask == 4'hf));
                default: boot_shape = 1'b0;
            endcase
        end
    end
    wire boot_owned = boot_owed_q && !boot_refused_q && (boot_rsp_epoch === boot_epoch_q) && boot_shape;
    wire boot_good = (boot_rsp_status == '0) && (boot_rsp_paid_mask == 4'hf)
        && boot_rsp_write_cfg_paid && boot_rsp_read_cfg_paid && (seed_count_q == 3'd4);
    wire seed_take_unreported = (escrow_q == DISPOSITION) && (disposition_q.kind == SEED)
        && (disposition_q.status == LOWER_TAKEN);
    // Upper software must learn about preceding genuine seed takes first;
    // an unissued cancellation is independent, not another seed credit.
    assign boot_result_valid = live && boot_take_reported_q && boot_owned
        && !seed_take_unreported && (boot_rsp_valid === 1'b1);
    assign boot_result = {boot_token_q,boot_rsp_epoch,boot_rsp_status,boot_rsp_paid_mask,
                          boot_rsp_write_cfg_paid,boot_rsp_read_cfg_paid};
    assign boot_rsp_ready = boot_result_valid && (boot_result_ready === 1'b1);
    wire boot_pay = boot_rsp_ready;

    logic ingest_shape;
    always_comb begin
        ingest_shape = 1'b0;
        if (known(^{ingest_rsp_status,ingest_rsp_meta_beats,ingest_rsp_stage_paid})
            && (ingest_rsp_stage_paid == (ingest_rsp_status == '0))) begin
            case (ingest_rsp_status)
                4'd0,4'd3,4'd4: ingest_shape = ingest_rsp_meta_beats == 2'd2;
                4'd1,4'd6: ingest_shape = ingest_rsp_meta_beats == 2'd0;
                4'd2,4'd5: ingest_shape = ingest_rsp_meta_beats <= 2'd1;
                default: ingest_shape = 1'b0;
            endcase
        end
    end
    wire ingest_owned = ingest_owed_q && !ingest_refused_q
        && (ingest_rsp_ticket === accepted_identity_q.ticket)
        && (ingest_rsp_epoch === accepted_identity_q.epoch)
        && (ingest_rsp_tag === accepted_identity_q.tag) && ingest_shape;
    wire ingest_good = (ingest_rsp_status == '0) && ingest_rsp_stage_paid
        && (ingest_rsp_meta_beats == 2'd2);
    assign ingest_result_valid = live && ingest_take_reported_q && ingest_owned && (ingest_rsp_valid === 1'b1);
    assign ingest_result = {ingest_token_q,ingest_rsp_ticket,ingest_rsp_epoch,ingest_rsp_tag,
                            ingest_rsp_status,ingest_rsp_meta_beats,ingest_rsp_stage_paid};
    assign ingest_rsp_ready = ingest_result_valid && (ingest_result_ready === 1'b1);
    wire ingest_pay = ingest_rsp_ready;

    wire setup_b = setup_cmd && (escrow_q == AXIL_WAIT) && ax_rsp_valid
        && (ax_rsp_kind == {1'b0,setup_index_q});
    wire post_b = post_owed_q && ax_rsp_valid && (ax_rsp_kind == (post_hi_q ? 3'd5 : 3'd4));
    assign post_result_valid = live && post_take_reported_q && post_b;
    assign post_result = {post_token_q,post_hi_q,ax_rsp};
    wire post_pay = post_result_valid && (post_result_ready === 1'b1);
    assign ax_rsp_ready = live && (setup_b || post_pay);

    // No eager completion skid: even if the real queue has finished before
    // paid HI B, lower HOST remains unaccepted. After HI, only exact old
    // identity goes forward; late stop never "cancels" a held matching result.
    wire completion_window = (phase_q == COMPLETION_PHASE) && (completion_count_q < 2'd2);
    wire host_transport_ok = (host.first_bresp == OKAY) && (host.second_bresp == OKAY);
    wire host_attributed = hi_accepted_q && !host_refused_q && (completion_count_q < 2'd2)
        && same_job(staged_identity_q[completion_count_q[0]],{host.ticket,host.epoch,host.tag})
        && known(^{host.success,host.first_bresp,host.second_bresp,host_service})
        && (!host.success || host_transport_ok);
    wire host_owned = completion_window && host_attributed;
    assign completion_valid = live && host_owned && (host_valid === 1'b1);
    assign completion = host;
    assign completion_service = host_service;
    assign host_ready = completion_valid && (completion_ready === 1'b1);
    wire host_pay = host_ready;

    assign unexpected_boot = live && (boot_rsp_valid !== 1'b0)
        && ((boot_rsp_valid !== 1'b1) || !boot_owned);
    assign unexpected_ingest = live && (ingest_rsp_valid !== 1'b0)
        && ((ingest_rsp_valid !== 1'b1) || !ingest_owned);
    assign unexpected_host = live && (host_valid !== 1'b0)
        && ((host_valid !== 1'b1) || !host_attributed);
    assign protocol_fault = fault_q || ax_fault;
    assign parked = closed_q || protocol_fault;

    always_ff @(posedge clk) begin
        if (reset) begin
            phase_q <= COLD;
            escrow_q <= EMPTY;
            command_q <= '0;
            disposition_q <= '0;
            setup_result_q <= '0;
            {exposed_q,closed_q,fault_q,armed_q} <= '0;
            {boot_refused_q,ingest_refused_q,host_refused_q,hi_accepted_q} <= '0;
            {setup_index_q,setup_mask_q,seed_count_q,stage_count_q,completion_count_q} <= '0;
            accepted_identity_q <= '0;
            staged_identity_q[0] <= '0;
            staged_identity_q[1] <= '0;
            {boot_owed_q,boot_take_reported_q,boot_epoch_q,boot_token_q} <= '0;
            {ingest_owed_q,ingest_take_reported_q,ingest_token_q} <= '0;
            {post_owed_q,post_take_reported_q,post_hi_q,post_token_q} <= '0;
        end else begin
            if (authorized) armed_q <= 1'b1;
            if ((!authorized && armed_q) || ax_fault)
                closed_q <= 1'b1;
            if (unexpected_boot) boot_refused_q <= 1'b1;
            if (unexpected_ingest) ingest_refused_q <= 1'b1;
            if (unexpected_host) host_refused_q <= 1'b1;
            if (unexpected_boot || unexpected_ingest || unexpected_host) begin
                fault_q <= 1'b1;
                closed_q <= 1'b1;
            end

            if (boot_pay) begin
                {boot_owed_q,boot_take_reported_q} <= '0;
                if (boot_good)
                    phase_q <= WAIT_ACTIVE;
                else begin
                    closed_q <= 1'b1;
                    if (boot_rsp_status == '0) fault_q <= 1'b1;
                end
            end
            if ((phase_q == WAIT_ACTIVE) && fresh && (metadata_activated === 1'b1))
                phase_q <= INGEST_PHASE;

            if (ingest_pay) begin
                {ingest_owed_q,ingest_take_reported_q} <= '0;
                if (ingest_good) begin
                    staged_identity_q[stage_count_q[0]] <= accepted_identity_q;
                    stage_count_q <= stage_count_q + 2'd1;
                    if (stage_count_q == 2'd1) phase_q <= LO_PHASE;
                end else begin
                    closed_q <= 1'b1;
                    if ((ingest_rsp_status == '0) || ingest_rsp_stage_paid) fault_q <= 1'b1;
                end
            end

            if (post_pay) begin
                {post_owed_q,post_take_reported_q} <= '0;
                if (ax_rsp == OKAY)
                    phase_q <= post_hi_q ? COMPLETION_PHASE : HI_PHASE;
                else
                    closed_q <= 1'b1;
            end

            if (host_pay) begin
                if (host_transport_ok) begin
                    completion_count_q <= completion_count_q + 2'd1;
                    if (completion_count_q == 2'd1) phase_q <= FINISHED;
                end else begin
                    closed_q <= 1'b1;
                    phase_q <= FINISHED; // Keep younger original HOST unpaid on transport failure.
                    if (host.success) fault_q <= 1'b1;
                end
            end

            case (escrow_q)
                EMPTY: if (command_take) begin
                    command_q <= command;
                    exposed_q <= 1'b0;
                    if (legal_command) begin
                        if (command.kind == INITIALIZE)
                            {setup_index_q,setup_mask_q} <= '0;
                        escrow_q <= OFFER;
                    end else begin
                        disposition_q <= {BAD_COMMAND,
                                          command_known ? command.kind : INITIALIZE,
                                          command_known ? command.token : 16'd0};
                        escrow_q <= DISPOSITION;
                        closed_q <= 1'b1;
                    end
                end
                OFFER: begin
                    if (boot_valid || ingest_valid || ax_req_valid)
                        exposed_q <= 1'b1;
                    if (boot_takes || seed_takes || ingest_takes) begin
                        disposition_q <= {LOWER_TAKEN,command_q.kind,command_q.token};
                        escrow_q <= DISPOSITION;
                        if (boot_takes) begin
                            phase_q <= SEED_PHASE;
                            boot_epoch_q <= command_q.epoch;
                            boot_token_q <= command_q.token;
                            boot_owed_q <= 1'b1;
                        end
                        if (seed_takes)
                            seed_count_q <= seed_count_q + 3'd1;
                        if (ingest_takes) begin
                            accepted_identity_q <= {command_q.ticket,command_q.epoch,command_q.tag};
                            ingest_token_q <= command_q.token;
                            ingest_owed_q <= 1'b1;
                        end
                    end else if (ax_books) begin
                        escrow_q <= AXIL_WAIT;
                    end else if (!exposed_q && (!fresh || ((command_q.kind == SEED) && (boot_rsp_valid === 1'b1)))) begin
                        if (setup_cmd && setup_mask_q != 4'b0) begin
                            // Already paid setup effects are never reclassified
                            // as unissued when authority closes between words.
                            setup_result_q <= {command_q.token,setup_mask_q,OKAY,1'b1};
                            escrow_q <= SETUP_REPORT;
                        end else begin
                            disposition_q <= {NOT_ISSUED,command_q.kind,command_q.token};
                            escrow_q <= DISPOSITION;
                        end
                    end
                end
                AXIL_WAIT: begin
                    if (setup_b) begin
                        if (ax_rsp == OKAY && setup_index_q != 2'd3 && fresh) begin
                            setup_mask_q[setup_index_q] <= 1'b1;
                            setup_index_q <= setup_index_q + 2'd1;
                            exposed_q <= 1'b0;
                            escrow_q <= OFFER;
                        end else begin
                            setup_result_q <= {command_q.token,
                                setup_mask_q | ((ax_rsp == OKAY) ? (4'b0001 << setup_index_q) : 4'b0000),
                                ax_rsp,!fresh};
                            if (ax_rsp != OKAY) closed_q <= 1'b1;
                            escrow_q <= SETUP_REPORT;
                        end
                    end else if (post_cmd && ax_taken && (ax_taken_kind == ax_req_kind)) begin
                        disposition_q <= {LOWER_TAKEN,command_q.kind,command_q.token};
                        escrow_q <= DISPOSITION;
                        post_hi_q <= (command_q.kind == POST_HI);
                        if (command_q.kind == POST_HI) hi_accepted_q <= 1'b1;
                        post_token_q <= command_q.token;
                        post_owed_q <= 1'b1;
                    end
                end
                DISPOSITION: if (disposition_pay) begin
                    if (disposition_q.status == LOWER_TAKEN) begin
                        if (disposition_q.kind == BOOT) boot_take_reported_q <= 1'b1;
                        if (disposition_q.kind == INGEST) ingest_take_reported_q <= 1'b1;
                        if ((disposition_q.kind == POST_LO) || (disposition_q.kind == POST_HI))
                            post_take_reported_q <= 1'b1;
                    end
                    escrow_q <= EMPTY;
                end
                SETUP_REPORT: if (setup_report_pay) begin
                    if ((setup_result_q.completed_mask == 4'hf) && (setup_result_q.bresp == OKAY)
                        && !setup_result_q.interrupted && fresh)
                        phase_q <= BOOT_PHASE;
                    escrow_q <= EMPTY;
                end
                default: begin
                    escrow_q <= EMPTY;
                    closed_q <= 1'b1;
                    fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        disposition_valid && !disposition_ready |=> disposition_valid && $stable(disposition));
    assert property (@(posedge clk) disable iff (reset)
        initialization_valid && !initialization_ready |=> initialization_valid && $stable(initialization));
    assert property (@(posedge clk) disable iff (reset)
        boot_valid && !boot_ready |=> boot_valid && $stable(boot_epoch));
    assert property (@(posedge clk) disable iff (reset)
        ingest_valid && !ingest_ready |=> ingest_valid && $stable({ingest_ticket,ingest_epoch,ingest_tag}));
    assert property (@(posedge clk) disable iff (reset)
        seed_valid |-> seed_ready && !boot_rsp_valid && seed_count_q < 3'd4);
    assert property (@(posedge clk) disable iff (reset)
        boot_result_valid && !boot_result_ready |=> boot_result_valid && $stable(boot_result));
    assert property (@(posedge clk) disable iff (reset)
        ingest_result_valid && !ingest_result_ready |=> ingest_result_valid && $stable(ingest_result));
    assert property (@(posedge clk) disable iff (reset)
        post_result_valid && !post_result_ready |=> post_result_valid && $stable(post_result));
    assert property (@(posedge clk) disable iff (reset)
        completion_valid && !completion_ready |=> completion_valid && $stable({completion,completion_service}));
    assert property (@(posedge clk) disable iff (reset)
        host_ready |-> completion_valid && completion_ready && !post_owed_q);
    assert property (@(posedge clk) disable iff (reset)
        boot_rsp_ready |-> boot_result_valid && boot_result_ready && boot_owed_q && !seed_take_unreported);
    assert property (@(posedge clk) disable iff (reset)
        ingest_rsp_ready |-> ingest_result_valid && ingest_result_ready && ingest_owed_q);
`endif
endmodule
