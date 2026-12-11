// SPDX-License-Identifier: Apache-2.0

// Book at most one subsequent cold import, without reopening the first
// admission gate. Downstream READY must not depend on job_valid. This
// owner shares the actual descriptor take; it does not queue commands or
// endow a reported epoch with authority over an unconfirmed lease.
module VX_dxa_v2_second_cold_import_admission (
    input wire clk, reset,
    input wire independent_fault,
    input wire first_import_take,
    input wire [31:0] first_epoch,
    input wire [7:0] first_tag,
    input wire second_boot_lifetime,
    input wire second_lease_confirmed,
    input wire [31:0] confirmed_boot_id, confirmed_prepare_id,
    input wire allocation_live,
    input wire import_route_idle,

    input wire desc_valid,
    output wire desc_ready,
    input wire [31:0] desc_epoch, desc_bytes,
    input wire [7:0] desc_tag,
    input wire [47:0] desc_base,
    input wire [1:0] desc_codec,
    input wire desc_crc_present,
    input wire [31:0] desc_crc,

    input wire job_ready,
    output wire job_valid,
    output wire [31:0] job_epoch, job_bytes, job_prepare_id, job_crc,
    output wire [7:0] job_tag,
    output wire [47:0] job_base,
    output wire [1:0] job_codec,
    output wire job_crc_present,
    output wire protocol_fault
);
    localparam logic [48:0] WINDOW_BASE = 49'h240, WINDOW_END = 49'h300;
    typedef enum logic [2:0] { FIRST, SECOND_LEASE, ARMED, SPENT, PARK } phase_t;
    phase_t phase_q;
    logic [31:0] original_epoch_q, next_epoch_q, next_prepare_q;
    logic [6:0] original_row_tags_q;
    logic fault_q;

    function automatic bit known(input logic reduced_value);
        return (reduced_value === 1'b0) || (reduced_value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire first_good = (first_import_take === 1'b1) && phase_q == FIRST
        && known(^{first_epoch, first_tag}) && first_epoch != 32'd0;
    wire lease_present = (second_boot_lifetime === 1'b1) && (second_lease_confirmed === 1'b1)
        && (allocation_live === 1'b1);
    wire lease_good = lease_present && known(^{confirmed_boot_id, confirmed_prepare_id})
        && confirmed_boot_id > original_epoch_q && confirmed_prepare_id != 32'd0;
    wire stable_lease = lease_good && (confirmed_boot_id === next_epoch_q)
        && (confirmed_prepare_id === next_prepare_q);

    // The two row tags differ by bit 7. Either bit-7 encoding of the
    // previous import's tag would alias one of its real retired writes.
    wire [48:0] desc_end = {1'b0, desc_base} + {17'd0, desc_bytes};
    wire desc_known = known(^{desc_epoch, desc_bytes, desc_tag, desc_base, desc_codec, desc_crc_present});
    wire desc_good = desc_known && (desc_epoch === next_epoch_q)
        && (desc_tag[6:0] != original_row_tags_q)
        && (desc_bytes != 32'd0) && {1'b0, desc_base} >= WINDOW_BASE && desc_end <= WINDOW_END
        && ((desc_codec === 2'd0 && desc_crc_present === 1'b0)
            || ((desc_codec === 2'd1 || desc_codec === 2'd2) && desc_crc_present === 1'b1 && known(^desc_crc)));

    wire fault_now = live && ((independent_fault !== 1'b0)
        || ((first_import_take !== 1'b0) && !first_good)
        || ((second_lease_confirmed !== 1'b0) &&
            ((phase_q == FIRST) || (phase_q == SECOND_LEASE && !lease_good)))
        || (phase_q == ARMED && (!stable_lease || ((desc_valid !== 1'b0)
            && ((desc_valid !== 1'b1) || !desc_good)))));
    assign desc_ready = live && !fault_q && !fault_now && phase_q == ARMED
        && desc_good && (import_route_idle === 1'b1) && (job_ready === 1'b1);
    assign job_valid = desc_ready && (desc_valid === 1'b1);

    // Metadata is independent of READY/VALID. The destination may inspect it
    // while deciding whether it can accept the one joint transaction.
    assign job_epoch = desc_epoch;
    assign job_bytes = desc_bytes;
    assign job_tag = desc_tag;
    assign job_base = desc_base;
    assign job_codec = desc_codec;
    assign job_crc_present = desc_crc_present;
    assign job_crc = desc_crc_present ? desc_crc : '0;
    assign job_prepare_id = next_prepare_q;
    assign protocol_fault = live && fault_q;

    always_ff @(posedge clk) begin
        if (reset === 1'b1) begin
            phase_q <= FIRST;
            {original_epoch_q, original_row_tags_q, next_epoch_q, next_prepare_q, fault_q} <= '0;
        end else if (live) begin
            if (fault_q || fault_now) begin
                fault_q <= 1'b1;
                phase_q <= PARK;
            end else begin
                case (phase_q)
                    FIRST: if (first_good) begin
                        original_epoch_q <= first_epoch;
                        original_row_tags_q <= first_tag[6:0];
                        phase_q <= SECOND_LEASE;
                    end
                    SECOND_LEASE: if (lease_good) begin
                        next_epoch_q <= confirmed_boot_id;
                        next_prepare_q <= confirmed_prepare_id;
                        phase_q <= ARMED;
                    end
                    ARMED: if (job_valid)
                        phase_q <= SPENT;
                    SPENT, PARK: begin end
                    default: begin
                        fault_q <= 1'b1;
                        phase_q <= PARK;
                    end
                endcase
            end
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        job_valid |-> desc_ready && desc_good && stable_lease && import_route_idle && job_ready);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        job_valid |=> !desc_ready && !job_valid);
    assert property (@(posedge clk) disable iff (reset !== 1'b0)
        protocol_fault |-> !desc_ready && !job_valid);
`endif
endmodule
