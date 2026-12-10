// SPDX-License-Identifier: Apache-2.0

// Convert the first cold source's actual paid receipts to exactly one
// authorization for its old boot identity. No independent timer, source
// permission, or native completion is inferred by this owner.
module VX_dxa_v2_paid_source_boot_rearm_owner (
    input wire clk,
    input wire reset,
    input wire independent_fault,

    input wire first_boot_paid,
    input wire [31:0] first_boot_id,
    input wire first_import_taken,
    input wire [31:0] first_import_epoch,
    input wire old_source_close_paid,
    input wire [31:0] closed_boot_id, closed_import_epoch,

    input wire rearm_request_valid,
    input wire [31:0] rearm_retired_id,
    output wire rearm_request_ready,
    output wire authorized_rearm_valid,
    output wire [31:0] authorized_retired_id,
    input wire authorized_rearm_ready,

    output wire second_boot_lifetime,
    output wire protocol_fault
);
    typedef enum logic [2:0] { FIRST_BOOT, FIRST_IMPORT, SOURCE_CLOSE, REARM, SECOND_BOOT, PARK } state_t;
    state_t state_q;
    logic [31:0] boot_id_q, import_epoch_q;
    logic fault_q;
    wire first_boot = first_boot_paid === 1'b1;
    wire first_import = first_import_taken === 1'b1;
    wire old_source_close = old_source_close_paid === 1'b1;
    wire valid_boot = first_boot && state_q == FIRST_BOOT && (|first_boot_id === 1'b1)
        && ((^first_boot_id) !== 1'bx);
    wire valid_import = first_import && state_q == FIRST_IMPORT && (|first_import_epoch === 1'b1)
        && ((^first_import_epoch) !== 1'bx);
    wire valid_close = old_source_close && state_q == SOURCE_CLOSE
        && (closed_boot_id === boot_id_q) && (closed_import_epoch === import_epoch_q);
    wire bad_evidence = ((first_boot_paid !== 1'b0) && !valid_boot)
        || ((first_import_taken !== 1'b0) && !valid_import)
        || ((old_source_close_paid !== 1'b0) && !valid_close);
    wire fault_now = !reset && ((independent_fault !== 1'b0) || bad_evidence);
    wire gate = !reset && !fault_q && !fault_now && state_q == REARM && (rearm_retired_id === boot_id_q);
    assign authorized_rearm_valid = gate && (rearm_request_valid === 1'b1);
    assign authorized_retired_id = gate ? boot_id_q : '0;
    assign rearm_request_ready = gate && (authorized_rearm_ready === 1'b1);
    wire take = authorized_rearm_valid && rearm_request_ready;
    assign second_boot_lifetime = !reset && state_q == SECOND_BOOT;
    // Same-edge evidence still vetoes the local take. Publish only the
    // latched alarm: some first-import pins originate at an owner that uses
    // the aggregate diagnostic advisory, so there must be no return arc.
    assign protocol_fault = !reset && fault_q;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= FIRST_BOOT;
            {boot_id_q,import_epoch_q,fault_q} <= '0;
        end else if (fault_now || fault_q) begin
            fault_q <= 1'b1;
            // Preserve ownership after a successful transition. The old
            // fence must never regain new-boot observations on a late fault.
            if (state_q != SECOND_BOOT)
                state_q <= PARK;
        end else begin
            case (state_q)
                FIRST_BOOT: if (valid_boot) begin
                    boot_id_q <= first_boot_id;
                    state_q <= FIRST_IMPORT;
                end
                FIRST_IMPORT: if (valid_import) begin
                    import_epoch_q <= first_import_epoch;
                    state_q <= SOURCE_CLOSE;
                end
                SOURCE_CLOSE: if (valid_close)
                    state_q <= REARM;
                REARM: if (take)
                    state_q <= SECOND_BOOT;
                SECOND_BOOT, PARK: begin end
                default: begin
                    state_q <= PARK;
                    fault_q <= 1'b1;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        take |=> second_boot_lifetime && !rearm_request_ready);
    assert property (@(posedge clk) disable iff (reset)
        second_boot_lifetime |=> second_boot_lifetime);
    assert property (@(posedge clk) disable iff (reset)
        fault_now |-> !authorized_rearm_valid);
`endif
endmodule
