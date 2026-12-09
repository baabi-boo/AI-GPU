// SPDX-License-Identifier: Apache-2.0
// Ownership bridge for one actual descriptor service and one dedicated
// stock completion writer + passive two-response observer. The binder owns
// aperture checks and supplies the true accepted dispatch. No global claim.
module VX_dxa_v2_b2_descriptor_host_owner #(
    parameter integer TAG_WIDTH = 8,
    parameter integer EPOCH_WIDTH = 32,
    parameter integer RESULT_WIDTH = 32,
    parameter logic [63:0] COMPLETION_BASE = 64'h1000
) (
    input wire clk,
    input wire reset,

    // A pulse on the real stock descriptor-service command handshake.
    input wire dispatch_fire,
    input wire [63:0] dispatch_ticket,
    input wire [EPOCH_WIDTH-1:0] dispatch_epoch,
    input wire [TAG_WIDTH-1:0] dispatch_tag,

    input wire service_valid,
    output wire service_ready,
    input wire [TAG_WIDTH-1:0] service_tag,
    input wire [RESULT_WIDTH-1:0] service_result,
    input wire service_success,
    // An attributed, checked typed failure may still retire for progress.
    // False means corruption or unqualified ownership, not media failure.
    input wire service_reusable,

    // Serial connection to source zero of the actual stock writer.
    output wire writer_valid,
    input wire writer_ready,
    output wire [63:0] writer_sequence,
    output wire [63:0] writer_base,
    output wire [EPOCH_WIDTH-1:0] writer_epoch,

    // Actual qualified observer receipt. Valid alone is historical.
    input wire observe_valid,
    input wire observe_update,
    input wire [5:0] observe_qid,
    input wire [EPOCH_WIDTH-1:0] observe_epoch,
    input wire [63:0] observe_sequence,
    input wire [1:0] observe_first_bresp,
    input wire [1:0] observe_second_bresp,
    input wire observe_fault,

    output wire host_valid,
    input wire host_ready,
    output wire [63:0] host_ticket,
    output wire [EPOCH_WIDTH-1:0] host_epoch,
    output wire [TAG_WIDTH-1:0] host_tag,
    output wire [RESULT_WIDTH-1:0] host_result,
    output wire host_success,
    output wire [1:0] host_first_bresp,
    output wire [1:0] host_second_bresp,

    // Sole release edge, not writer enqueue or observer watermark. Transport
    // failure may be reported but must not make the old allocation reusable.
    output wire retire_valid,
    output wire [63:0] retire_ticket,
    output wire [EPOCH_WIDTH-1:0] retire_epoch,
    output wire retire_reusable,

    output wire idle,
    output wire parked,
    output logic fault
);
    typedef enum logic [2:0] {
        IDLE, WAIT_SERVICE, OFFER_WRITER, WAIT_OBSERVER, OFFER_HOST, PARK
    } state_t;
    state_t state_q;
    logic [63:0] ticket_q;
    logic [EPOCH_WIDTH-1:0] epoch_q;
    logic [TAG_WIDTH-1:0] tag_q;
    logic [RESULT_WIDTH-1:0] result_q;
    logic service_success_q;
    logic [1:0] first_q, second_q;

    localparam bit BASE_DEFINED = (COMPLETION_BASE[5:0] == 6'd0)
        && (COMPLETION_BASE <= 64'hffff_ffff_ffff_ff80);
    wire dispatch_defined = BASE_DEFINED && (dispatch_ticket != 64'd0)
        && (dispatch_ticket[5:0] == 6'd0);
    wire service_match = service_tag == tag_q;
    wire observer_match = observe_valid && (observe_qid == 6'd0)
        && (observe_epoch == epoch_q) && (observe_sequence == ticket_q);
    wire transport_ok = (first_q == 2'b00) && (second_q == 2'b00);
    wire protocol_now = observe_fault
        || (dispatch_fire && ((state_q != IDLE) || !dispatch_defined))
        || (service_valid && ((state_q != WAIT_SERVICE)
                           || !service_match || !service_reusable))
        || (writer_ready && (state_q != OFFER_WRITER))
        || (observe_update && ((state_q != WAIT_OBSERVER) || !observer_match));

    assign service_ready = !reset && (state_q == WAIT_SERVICE)
        && !fault && !protocol_now;
    assign writer_valid = !reset && (state_q == OFFER_WRITER);
    assign writer_base = COMPLETION_BASE;
    assign writer_sequence = ticket_q;
    assign writer_epoch = epoch_q;
    assign host_valid = !reset && (state_q == OFFER_HOST);
    assign host_ticket = ticket_q;
    assign host_epoch = epoch_q;
    assign host_tag = tag_q;
    assign host_result = result_q;
    assign host_success = service_success_q && transport_ok;
    assign host_first_bresp = first_q;
    assign host_second_bresp = second_q;
    assign retire_valid = host_valid && host_ready;
    assign retire_ticket = ticket_q;
    assign retire_epoch = epoch_q;
    assign retire_reusable = retire_valid && transport_ok && !fault && !protocol_now;
    assign idle = !reset && (state_q == IDLE) && !fault;
    assign parked = !reset && (state_q == PARK);

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            ticket_q <= '0;
            epoch_q <= '0;
            tag_q <= '0;
            result_q <= '0;
            service_success_q <= 1'b0;
            first_q <= '0;
            second_q <= '0;
            fault <= 1'b0;
        end else begin
            if (protocol_now)
                fault <= 1'b1;
            case (state_q)
                IDLE: begin
                    if (fault || protocol_now) begin
                        state_q <= PARK;
                    end else if (dispatch_fire) begin
                        ticket_q <= dispatch_ticket;
                        epoch_q <= dispatch_epoch;
                        tag_q <= dispatch_tag;
                        state_q <= WAIT_SERVICE;
                    end
                end
                WAIT_SERVICE: begin
                    if (fault || protocol_now) begin
                        state_q <= PARK;
                    end else if (service_valid && service_ready) begin
                        result_q <= service_result;
                        service_success_q <= service_success;
                        state_q <= OFFER_WRITER;
                    end
                end
                OFFER_WRITER: begin
                    // An irrevocable visible offer survives unexpected events
                    // until the real writer accepts it. It cannot release.
                    if (writer_valid && writer_ready)
                        state_q <= WAIT_OBSERVER;
                end
                WAIT_OBSERVER: begin
                    if (fault || protocol_now) begin
                        state_q <= PARK;
                    end else if (observe_update && observer_match) begin
                        first_q <= observe_first_bresp;
                        second_q <= observe_second_bresp;
                        state_q <= OFFER_HOST;
                    end
                end
                OFFER_HOST: begin
                    // Keep the report immutable even if a later fault stops
                    // allocation reuse before the host accepts it.
                    if (retire_valid)
                        state_q <= retire_reusable ? IDLE : PARK;
                end
                PARK: begin end
                default: begin
                    state_q <= PARK;
                    fault <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        writer_valid && !writer_ready |=> writer_valid
        && $stable({writer_sequence, writer_base, writer_epoch}));
    assert property (@(posedge clk) disable iff (reset)
        host_valid && !host_ready |=> host_valid
        && $stable({host_ticket, host_epoch, host_tag, host_result,
                    host_success, host_first_bresp, host_second_bresp}));
    assert property (@(posedge clk) disable iff (reset)
        $rose(host_valid) |-> $past(state_q == WAIT_OBSERVER
                    && observe_update && observer_match && !fault && !protocol_now));
    assert property (@(posedge clk) disable iff (reset)
        retire_reusable |-> retire_valid && transport_ok);
    assert property (@(posedge clk) disable iff (reset)
        retire_valid |=> !host_valid);
    assert property (@(posedge clk) disable iff (reset)
        parked |=> parked);
`endif
endmodule
