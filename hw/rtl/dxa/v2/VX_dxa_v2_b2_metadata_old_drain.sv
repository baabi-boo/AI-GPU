// SPDX-License-Identifier: Apache-2.0
//
// The optional one-rollover wrapper supplies only observed handshake
// events from its original checked ingress/host and native AXI path.
// This owner never asserts READY into those older paths.
module VX_dxa_v2_b2_metadata_old_drain #(
    parameter int AXI_ID_W = 6
) (
    input wire clk,
    input wire reset,
    input wire cold_activate_fire,
    input wire [31:0] cold_activate_epoch,
    input wire warm_seed_start_fire,
    input wire independent_fault,

    input wire old_ingest_fire,
    input wire [63:0] old_ingest_ticket,
    input wire [31:0] old_ingest_epoch,
    input wire [7:0] old_ingest_tag,

    input wire ingest_terminal_fire,
    input wire [63:0] ingest_terminal_ticket,
    input wire [31:0] ingest_terminal_epoch,
    input wire [7:0] ingest_terminal_tag,
    input wire ingest_terminal_good,
    input wire ingest_terminal_visible,

    input wire host_terminal_fire,
    input wire [63:0] host_terminal_ticket,
    input wire [31:0] host_terminal_epoch,
    input wire [7:0] host_terminal_tag,
    input wire host_terminal_reusable,
    input wire host_terminal_visible,

    input wire metadata_ar_fire,
    input wire [AXI_ID_W-1:0] metadata_ar_id,
    input wire metadata_ar_one,
    input wire metadata_ar_visible,
    input wire metadata_r_fire,
    input wire [AXI_ID_W-1:0] metadata_r_id,
    input wire metadata_r_clean_last,
    input wire metadata_r_visible,

    input wire [63:0] staged,
    input wire [63:0] qualified,
    input wire [63:0] retired,
    input wire [1:0] slots,
    input wire dispatch_owed,
    input wire queue_busy,

    output wire old_page_booked,
    output wire old_page_drained,
    output wire [31:0] old_page_epoch,
    output wire protocol_fault
);
    localparam logic [63:0] A = 64'd64, B = 64'd128;
    typedef struct packed {
        logic [31:0] epoch;
        logic [7:0] tag;
    } job_t;
    job_t jobs_q[2];
    logic [1:0] admitted_q, ingested_q, reusable_q;
    logic tracking_q, handoff_sealed_q, fault_q;
    logic [31:0] epoch_q;
    logic [2:0] ar_count_q, r_count_q;
    logic read_owed_q;
    logic [AXI_ID_W-1:0] ar_id_q;

    function automatic bit known(input logic v);
        return (v === 1'b0) || (v === 1'b1);
    endfunction
    function automatic bit ticket(input logic [63:0] t);
        return (t === A) || (t === B);
    endfunction
    function automatic bit slot(input logic [63:0] t);
        return t === B;
    endfunction

    wire in_slot = slot(old_ingest_ticket);
    wire ack_slot = slot(ingest_terminal_ticket);
    wire host_slot = slot(host_terminal_ticket);
    // Historical booked identity does not change into a different
    // protocol error on a later transport fault. The lifecycle checks
    // the fault pin separately. After genuine handoff retain the old
    // witness until its typed activation pays, but stop recording new
    // traffic as old. The current empty/retired checks still apply.
    assign old_page_booked = !reset && (tracking_q || handoff_sealed_q) && admitted_q == 2'b11;
    assign old_page_epoch = epoch_q;
    assign old_page_drained = old_page_booked && ingested_q == 2'b11 && reusable_q == 2'b11
        && ar_count_q == 3'd4 && r_count_q == 3'd4 && !read_owed_q
        && (metadata_ar_visible === 1'b0) && (metadata_r_visible === 1'b0)
        && (ingest_terminal_visible === 1'b0) && (host_terminal_visible === 1'b0)
        && (staged === B) && (qualified === B) && (retired === B)
        && (slots === 2'b00) && (dispatch_owed === 1'b0) && (queue_busy === 1'b0);
    assign protocol_fault = !reset && fault_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            jobs_q[0] <= '0;
            jobs_q[1] <= '0;
            admitted_q <= '0;
            ingested_q <= '0;
            reusable_q <= '0;
            epoch_q <= '0;
            tracking_q <= 1'b0;
            handoff_sealed_q <= 1'b0;
            fault_q <= 1'b0;
            ar_count_q <= '0;
            r_count_q <= '0;
            read_owed_q <= 1'b0;
            ar_id_q <= '0;
        end else begin
            if (cold_activate_fire) begin
                if (tracking_q || handoff_sealed_q || !known(^cold_activate_epoch) || (cold_activate_epoch == 32'd0))
                    fault_q <= 1'b1;
                else begin
                    tracking_q <= 1'b1;
                    epoch_q <= cold_activate_epoch;
                end
            end
            if (tracking_q) begin
                if (independent_fault !== 1'b0) fault_q <= 1'b1;

                if (old_ingest_fire) begin
                    if (!ticket(old_ingest_ticket) || admitted_q[in_slot]
                     || (in_slot && !admitted_q[0])
                     || !known(^{old_ingest_epoch,old_ingest_tag}))
                        fault_q <= 1'b1;
                    else begin
                        admitted_q[in_slot] <= 1'b1;
                        jobs_q[in_slot] <= '{epoch:old_ingest_epoch,tag:old_ingest_tag};
                    end
                end
                if (ingest_terminal_fire) begin
                    if (!ticket(ingest_terminal_ticket) || !admitted_q[ack_slot]
                     || ingested_q[ack_slot] || !(ingest_terminal_good === 1'b1)
                     || !(ingest_terminal_epoch === jobs_q[ack_slot].epoch)
                     || !(ingest_terminal_tag === jobs_q[ack_slot].tag))
                        fault_q <= 1'b1;
                    else ingested_q[ack_slot] <= 1'b1;
                end
                if (host_terminal_fire) begin
                    if (!ticket(host_terminal_ticket) || !ingested_q[host_slot]
                     || reusable_q[host_slot] || !(host_terminal_reusable === 1'b1)
                     || (host_slot && !reusable_q[0])
                     || !(host_terminal_epoch === jobs_q[host_slot].epoch)
                     || !(host_terminal_tag === jobs_q[host_slot].tag))
                        fault_q <= 1'b1;
                    else reusable_q[host_slot] <= 1'b1;
                end

                if (metadata_ar_fire) begin
                    if (read_owed_q || !known(^metadata_ar_id) || !(metadata_ar_one === 1'b1)
                     || (ar_count_q == 3'd4))
                        fault_q <= 1'b1;
                    else begin
                        read_owed_q <= 1'b1;
                        ar_id_q <= metadata_ar_id;
                        ar_count_q <= ar_count_q + 3'd1;
                    end
                end
                if (metadata_r_fire) begin
                    if (!read_owed_q || !(metadata_r_id === ar_id_q)
                     || !(metadata_r_clean_last === 1'b1) || (r_count_q == 3'd4))
                        fault_q <= 1'b1;
                    else begin
                        read_owed_q <= 1'b0;
                        r_count_q <= r_count_q + 3'd1;
                    end
                end

                if (warm_seed_start_fire) begin
                    if (!old_page_drained || fault_q || independent_fault !== 1'b0)
                        fault_q <= 1'b1;
                    else
                        handoff_sealed_q <= 1'b1;
                    tracking_q <= 1'b0;
                end
            end else if (warm_seed_start_fire) fault_q <= 1'b1;
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        old_page_drained |-> old_page_booked && !read_owed_q && (ar_count_q == r_count_q));
    assert property (@(posedge clk) disable iff (reset)
        old_page_drained |-> !host_terminal_visible && !ingest_terminal_visible);
`endif
endmodule
