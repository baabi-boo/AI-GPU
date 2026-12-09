// SPDX-License-Identifier: Apache-2.0

// Optional one-job sequencer above the fixed guarded gzip/TMEM/INT8/export
// pipeline. Only actual command and corresponding terminal transfers spend
// a stage. Coordinated reset is the only reuse/recovery mechanism.
module VX_dxa_v2_guarded_tensor_job_owner
    import VX_tmem_pkg::*, VX_tcu_v2_pkg::*;
(
    input  wire                    clk,
    input  wire                    reset,

    input  wire                    allocation_ready,
    input  wire                    window_installed,
    input  wire                    import_published,
    input  wire                    export_published,
    input  wire                    pipeline_protocol_fault,

    input  wire                    desc_valid,
    output wire                    desc_ready,
    input  wire [7:0]              desc_source_tag,
    input  wire [47:0]             desc_source_base,
    input  wire [31:0]             desc_source_bytes,
    input  wire [7:0]              desc_compute_tag,
    input  wire [7:0]              desc_export_tag,

    output wire                    import_cmd_valid,
    input  wire                    import_cmd_ready,
    output wire [7:0]              import_cmd_tag,
    output wire [47:0]             import_cmd_base,
    output wire [31:0]             import_cmd_bytes,
    input  wire                    import_rsp_valid,
    output wire                    import_rsp_ready,
    input  wire [7:0]              import_rsp_tag,
    input  wire [2:0]              import_rsp_status,

    output wire                    compute_cmd_valid,
    input  wire                    compute_cmd_ready,
    output wire [7:0]              compute_cmd_tag,
    input  wire                    compute_rsp_valid,
    output wire                    compute_rsp_ready,
    input  wire [7:0]              compute_rsp_tag,
    input  wire [1:0]              compute_rsp_status,
    input  wire                    compute_rsp_tile_paid,
    input  wire [1:0]              compute_rsp_tile_status,
    input  wire tcu_v2_fp_flags_t   compute_rsp_tile_flags,
    input  wire                    compute_rsp_tmem_paid,
    input  wire tmem_status_e      compute_rsp_tmem_status,
    input  wire [7:0]              compute_rsp_write_mask,

    output wire                    export_cmd_valid,
    input  wire                    export_cmd_ready,
    output wire [7:0]              export_cmd_result_tag,
    output wire [7:0]              export_cmd_tag,
    input  wire                    export_result_valid,
    output wire                    export_result_ready,
    input  wire [7:0]              export_result_tag,
    input  wire [7:0]              export_result_source_tag,
    input  wire [2:0]              export_result_status,
    input  wire                    export_result_ld_paid,
    input  wire tmem_status_e      export_result_ld_status,
    input  wire                    export_result_ld_ecc_ce,
    input  wire                    export_result_ld_ecc_ue,
    input  wire                    export_result_axi_b_paid,
    input  wire [1:0]              export_result_axi_bresp,
    input  wire                    export_result_window_paid,
    input  wire [2:0]              export_result_window_status,

    output wire                    desc_rsp_valid,
    input  wire                    desc_rsp_ready,
    output wire [7:0]              desc_rsp_source_tag,
    output wire [7:0]              desc_rsp_compute_tag,
    output wire [7:0]              desc_rsp_export_tag,
    output wire [2:0]              desc_rsp_status,
    output wire [2:0]              desc_rsp_stages_paid,
    output wire [2:0]              desc_rsp_import_status,
    output wire [1:0]              desc_rsp_compute_status,
    output wire [2:0]              desc_rsp_export_status,
    output wire                    descriptor_published,
    output wire                    busy,
    output wire                    parked,
    output wire                    protocol_fault
);
    localparam logic [2:0] JOB_OK = 3'd0, IMPORT_FAILED = 3'd1,
        COMPUTE_FAILED = 3'd2, EXPORT_FAILED = 3'd3, PROTOCOL_FAILED = 3'd4;

    typedef enum logic [3:0] {
        IDLE, OFFER_IMPORT, WAIT_IMPORT, CHECK_IMPORT,
        OFFER_COMPUTE, WAIT_COMPUTE, OFFER_EXPORT, WAIT_EXPORT, CHECK_EXPORT,
        HOLD, DONE, PARK
    } state_t;

    state_t state_q;
    logic [7:0] source_tag_q, compute_tag_q, export_tag_q;
    logic [47:0] source_base_q;
    logic [31:0] source_bytes_q;
    logic [2:0] status_q, stages_paid_q, import_status_q, export_status_q;
    logic [1:0] compute_status_q;
    logic [2:0] refused_q;
    logic fault_q, published_q;

    function automatic bit known_bit(input logic value);
        return (value === 1'b0) || (value === 1'b1);
    endfunction

    wire live = reset === 1'b0;
    wire stock_open = (allocation_ready === 1'b1) && (window_installed === 1'b1);
    wire import_open = import_published === 1'b1;
    wire export_open = export_published === 1'b1;

    // Arming a registered OFFER commits a promise. Neither a fault nor
    // downstream capacity may cancel or alter that promise before transfer.
    assign import_cmd_valid = live && state_q == OFFER_IMPORT;
    assign import_cmd_tag = source_tag_q;
    assign import_cmd_base = source_base_q;
    assign import_cmd_bytes = source_bytes_q;
    assign compute_cmd_valid = live && state_q == OFFER_COMPUTE;
    assign compute_cmd_tag = compute_tag_q;
    assign export_cmd_valid = live && state_q == OFFER_EXPORT;
    assign export_cmd_result_tag = compute_tag_q;
    assign export_cmd_tag = export_tag_q;

    wire import_cmd_take = import_cmd_valid && (import_cmd_ready === 1'b1);
    wire compute_cmd_take = compute_cmd_valid && (compute_cmd_ready === 1'b1);
    wire export_cmd_take = export_cmd_valid && (export_cmd_ready === 1'b1);

    // An exact older terminal can drain under fault. A refused early or
    // foreign head never becomes eligible later; the other channel's
    // independent owed transfer can still pay. The stock child terminals
    // are registered and cannot return a new command on its issue edge.
    wire import_head = state_q == WAIT_IMPORT && !refused_q[0]
        && (import_rsp_tag === source_tag_q) && known_bit(^import_rsp_status);
    wire compute_head = state_q == WAIT_COMPUTE && !refused_q[1]
        && (compute_rsp_tag === compute_tag_q) && known_bit(^compute_rsp_status);
    wire export_head = state_q == WAIT_EXPORT && !refused_q[2]
        && (export_result_tag === export_tag_q) && (export_result_source_tag === compute_tag_q)
        && known_bit(^export_result_status);

    assign import_rsp_ready = live && import_head && (import_rsp_valid === 1'b1);
    assign compute_rsp_ready = live && compute_head && (compute_rsp_valid === 1'b1);
    assign export_result_ready = live && export_head && (export_result_valid === 1'b1);

    wire import_rsp_take = import_rsp_ready && (import_rsp_valid === 1'b1);
    wire compute_rsp_take = compute_rsp_ready && (compute_rsp_valid === 1'b1);
    wire export_result_take = export_result_ready && (export_result_valid === 1'b1);
    wire [2:0] unexpected_head = {
        (export_result_valid !== 1'b0) && !export_result_take,
        (compute_rsp_valid !== 1'b0) && !compute_rsp_take,
        (import_rsp_valid !== 1'b0) && !import_rsp_take};

    wire import_good = import_rsp_status === 3'd0;
    wire import_failed = (import_rsp_status === 3'd1) || (import_rsp_status === 3'd2);

    wire compute_tile_good = (compute_rsp_tile_paid === 1'b1)
        && (compute_rsp_tile_status === 2'd0) && known_bit(^compute_rsp_tile_flags);
    wire compute_good = (compute_rsp_status === 2'd0) && compute_tile_good
        && (compute_rsp_tmem_paid === 1'b1) && (compute_rsp_tmem_status === TMEM_STATUS_OK)
        && (compute_rsp_write_mask === 8'hff);
    wire compute_ld_failed = (compute_rsp_status === 2'd1) && (compute_rsp_tile_paid === 1'b1)
        && (compute_rsp_tile_status === 2'd1) && (compute_rsp_tile_flags === '0)
        && (compute_rsp_tmem_paid === 1'b0) && (compute_rsp_tmem_status === TMEM_STATUS_OK)
        && (compute_rsp_write_mask === 8'h00);
    wire compute_store_failed = (compute_rsp_status === 2'd2) && compute_tile_good
        && (compute_rsp_tmem_paid === 1'b1) && known_bit(^compute_rsp_tmem_status)
        && (compute_rsp_tmem_status !== TMEM_STATUS_OK) && (compute_rsp_write_mask === 8'h00);
    wire compute_failed = compute_ld_failed || compute_store_failed;

    wire export_ld_good = (export_result_ld_paid === 1'b1)
        && (export_result_ld_status === TMEM_STATUS_OK)
        && (export_result_ld_ecc_ce === 1'b0) && (export_result_ld_ecc_ue === 1'b0);
    wire export_pair_paid = (export_result_window_paid === 1'b1)
        && (export_result_axi_b_paid === 1'b1);
    wire export_good = (export_result_status === 3'd0) && export_ld_good && export_pair_paid
        && (export_result_window_status === 3'd0) && (export_result_axi_bresp === 2'b00);
    wire export_store_failed = (export_result_status === 3'd2) && export_ld_good && export_pair_paid
        && (export_result_window_status === 3'd5) && (export_result_axi_bresp === 2'b10);
    wire export_ld_bad = (export_result_ld_paid === 1'b1)
        && known_bit(^{export_result_ld_ecc_ce, export_result_ld_ecc_ue})
        && (((export_result_ld_status === TMEM_STATUS_OK)
                && (export_result_ld_ecc_ce === 1'b1) && (export_result_ld_ecc_ue === 1'b0))
            || ((export_result_ld_status === TMEM_STATUS_ECC_UE) && (export_result_ld_ecc_ue === 1'b1))
            || ((export_result_ld_status === TMEM_STATUS_NOT_ALLOCED)
                && (export_result_ld_ecc_ce === 1'b0) && (export_result_ld_ecc_ue === 1'b0)));
    wire export_ld_failed = (export_result_status === 3'd1) && export_ld_bad
        && (export_result_window_paid === 1'b0) && (export_result_window_status === 3'd0)
        && (export_result_axi_b_paid === 1'b0) && (export_result_axi_bresp === 2'b00);
    wire export_failed = export_ld_failed || export_store_failed;

    wire bad_paid_tuple = (import_rsp_take && !(import_good || import_failed))
        || (compute_rsp_take && !(compute_good || compute_failed))
        || (export_result_take && !(export_good || export_failed));
    // Status PROTOCOL and malformed attributable tuples both settle that
    // interface's debt, but cannot mint a typed ordinary failure or success.
    wire job_outstanding = state_q != IDLE && state_q != DONE && state_q != PARK;
    wire after_import = state_q == CHECK_IMPORT || state_q == OFFER_COMPUTE
        || state_q == WAIT_COMPUTE || state_q == OFFER_EXPORT || state_q == WAIT_EXPORT
        || state_q == CHECK_EXPORT || (state_q == HOLD && status_q == JOB_OK);
    wire after_export = state_q == CHECK_EXPORT || (state_q == HOLD && status_q == JOB_OK);
    wire fault_now = live && ((pipeline_protocol_fault !== 1'b0)
        || (job_outstanding && !stock_open) || (after_import && !import_open)
        || (after_export && !export_open) || (|unexpected_head) || bad_paid_tuple);
    wire fault_active = fault_q || fault_now;

    // The child checks the untruncated compressed byte range. The owner
    // does not replace the genuine import status with its own range result.
    wire known_descriptor = known_bit(^{desc_source_tag, desc_source_base,
        desc_source_bytes, desc_compute_tag, desc_export_tag});
    assign desc_ready = live && state_q == IDLE && stock_open && known_descriptor && !fault_active;
    wire desc_take = (desc_valid === 1'b1) && desc_ready;

    assign desc_rsp_valid = live && state_q == HOLD;
    assign desc_rsp_source_tag = desc_rsp_valid ? source_tag_q : '0;
    assign desc_rsp_compute_tag = desc_rsp_valid ? compute_tag_q : '0;
    assign desc_rsp_export_tag = desc_rsp_valid ? export_tag_q : '0;
    assign desc_rsp_status = desc_rsp_valid ? status_q : JOB_OK;
    assign desc_rsp_stages_paid = desc_rsp_valid ? stages_paid_q : '0;
    assign desc_rsp_import_status = desc_rsp_valid ? import_status_q : '0;
    assign desc_rsp_compute_status = desc_rsp_valid ? compute_status_q : '0;
    assign desc_rsp_export_status = desc_rsp_valid ? export_status_q : '0;
    wire desc_rsp_take = desc_rsp_valid && (desc_rsp_ready === 1'b1);

    // Historical, reset-only publication. The mount still closes fresh
    // host AR on current health and must preserve already-forwarded AR/R.
    assign descriptor_published = live && published_q;
    assign busy = live && job_outstanding;
    assign parked = live && (fault_active || state_q == PARK
        || (desc_rsp_valid && status_q != JOB_OK));
    assign protocol_fault = live && fault_active;

    always_ff @(posedge clk) begin
        if (reset) begin
            state_q <= IDLE;
            source_tag_q <= '0;
            source_base_q <= '0;
            source_bytes_q <= '0;
            compute_tag_q <= '0;
            export_tag_q <= '0;
            status_q <= JOB_OK;
            stages_paid_q <= '0;
            import_status_q <= '0;
            compute_status_q <= '0;
            export_status_q <= '0;
            refused_q <= '0;
            fault_q <= 1'b0;
            published_q <= 1'b0;
        end else if (live) begin
            if (fault_now)
                fault_q <= 1'b1;
            refused_q <= refused_q | unexpected_head;

            case (state_q)
                IDLE: if (desc_take) begin
                    source_tag_q <= desc_source_tag;
                    source_base_q <= desc_source_base;
                    source_bytes_q <= desc_source_bytes;
                    compute_tag_q <= desc_compute_tag;
                    export_tag_q <= desc_export_tag;
                    state_q <= OFFER_IMPORT;
                end else if (fault_active) begin
                    state_q <= PARK;
                end
                OFFER_IMPORT: if (import_cmd_take)
                    state_q <= WAIT_IMPORT;
                WAIT_IMPORT: if (import_rsp_take) begin
                    stages_paid_q[0] <= 1'b1;
                    import_status_q <= import_rsp_status;
                    if (fault_active || import_failed) begin
                        status_q <= fault_active ? PROTOCOL_FAILED : IMPORT_FAILED;
                        state_q <= HOLD;
                    end else begin
                        state_q <= CHECK_IMPORT;
                    end
                end
                CHECK_IMPORT: begin
                    if (fault_active)
                        status_q <= PROTOCOL_FAILED;
                    state_q <= fault_active ? HOLD : OFFER_COMPUTE;
                end
                OFFER_COMPUTE: if (compute_cmd_take)
                    state_q <= WAIT_COMPUTE;
                WAIT_COMPUTE: if (compute_rsp_take) begin
                    stages_paid_q[1] <= 1'b1;
                    compute_status_q <= compute_rsp_status;
                    if (fault_active || compute_failed) begin
                        status_q <= fault_active ? PROTOCOL_FAILED : COMPUTE_FAILED;
                        state_q <= HOLD;
                    end else begin
                        state_q <= OFFER_EXPORT;
                    end
                end
                OFFER_EXPORT: if (export_cmd_take)
                    state_q <= WAIT_EXPORT;
                WAIT_EXPORT: if (export_result_take) begin
                    stages_paid_q[2] <= 1'b1;
                    export_status_q <= export_result_status;
                    if (fault_active || export_failed) begin
                        status_q <= fault_active ? PROTOCOL_FAILED : EXPORT_FAILED;
                        state_q <= HOLD;
                    end else begin
                        state_q <= CHECK_EXPORT;
                    end
                end
                CHECK_EXPORT: begin
                    if (fault_active)
                        status_q <= PROTOCOL_FAILED;
                    state_q <= HOLD;
                end
                HOLD: if (desc_rsp_take) begin
                    if (status_q == JOB_OK && !fault_active) begin
                        published_q <= 1'b1;
                        state_q <= DONE;
                    end else begin
                        state_q <= PARK;
                    end
                end
                DONE: if (fault_active)
                    state_q <= PARK;
                PARK: begin end
                default: begin
                    fault_q <= 1'b1;
                    state_q <= PARK;
                end
            endcase
        end
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        import_cmd_valid && !import_cmd_take |=> import_cmd_valid
        && $stable({import_cmd_tag, import_cmd_base, import_cmd_bytes}));
    assert property (@(posedge clk) disable iff (reset)
        compute_cmd_valid && !compute_cmd_take |=> compute_cmd_valid && $stable(compute_cmd_tag));
    assert property (@(posedge clk) disable iff (reset)
        export_cmd_valid && !export_cmd_take |=> export_cmd_valid
        && $stable({export_cmd_result_tag, export_cmd_tag}));
    assert property (@(posedge clk) disable iff (reset)
        compute_cmd_valid |-> stages_paid_q == 3'b001 && import_status_q == 3'd0);
    assert property (@(posedge clk) disable iff (reset)
        export_cmd_valid |-> stages_paid_q == 3'b011 && compute_status_q == 2'd0);
    assert property (@(posedge clk) disable iff (reset)
        $onehot0({import_rsp_take, compute_rsp_take, export_result_take}));
    assert property (@(posedge clk) disable iff (reset)
        desc_rsp_valid && !desc_rsp_take |=> desc_rsp_valid
        && $stable({desc_rsp_source_tag, desc_rsp_compute_tag, desc_rsp_export_tag,
            desc_rsp_status, desc_rsp_stages_paid, desc_rsp_import_status,
            desc_rsp_compute_status, desc_rsp_export_status}));
    assert property (@(posedge clk) disable iff (reset)
        desc_rsp_valid && desc_rsp_status == JOB_OK |-> desc_rsp_stages_paid == 3'b111
        && desc_rsp_import_status == 3'd0 && desc_rsp_compute_status == 2'd0
        && desc_rsp_export_status == 3'd0);
    assert property (@(posedge clk) disable iff (reset)
        $rose(descriptor_published) |-> $past(desc_rsp_take && desc_rsp_status == JOB_OK
            && !fault_active && export_open));
`endif
endmodule
