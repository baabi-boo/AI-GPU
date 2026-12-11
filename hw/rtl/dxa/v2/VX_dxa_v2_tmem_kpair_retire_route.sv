// SPDX-License-Identifier: Apache-2.0

// One-way handover within an exclusive, one-job stock TMEM scope.
// Import owns two serial stores; compute owns two serial loads. The owners,
// not this router, validate and retire their individual ACK/commit/LD debts.
// Routing remains attached to an owner after later loss of fresh permission.
module VX_dxa_v2_tmem_kpair_retire_route
    import VX_tmem_pkg::*;
    import VX_dxa_v2_tmem_shared_ports_pkg::*;
(
    input wire clk,
    input wire reset,
    input wire independent_fault,
    input tile_commit_origin_t commit_origin,
    output tile_commit_origin_t import_commit_origin,

    // Actual accepted clean import receipt, independently validated from
    // the full original write proof. Publication becomes live only later.
    input wire import_paid_ok,
    input wire [TMEM_TAG_W-1:0] import_paid_tag,
    input wire [31:0] import_paid_epoch,
    input wire import_published,
    input wire [31:0] import_published_epoch,
    input wire write_retired,
    output wire result_store_route,
    output wire result_load_route,
    output wire [TMEM_TAG_W-1:0] bound_import_tag,
    output wire [31:0] bound_import_epoch,
    output wire route_protocol_fault,

    input wire [1:0] owner_st_valid,
    output wire [1:0] owner_st_ready,
    input tile_store_t owner_st [2],
    output wire [1:0] owner_ack_valid,
    input wire [1:0] owner_ack_ready,
    output tile_store_ack_t owner_ack [2],
    output tile_full_commit_t owner_commit [2],

    output wire st_valid,
    input wire st_ready,
    output tile_store_t st,
    input wire ack_valid,
    output wire ack_ready,
    input tile_store_ack_t ack,
    input tile_full_commit_t commit,

    input wire [1:0] owner_ld_valid,
    output wire [1:0] owner_ld_ready,
    input tile_load_t owner_ld [2],
    output wire [1:0] owner_ld_rsp_valid,
    input wire [1:0] owner_ld_rsp_ready,
    output tile_load_rsp_t owner_ld_rsp [2],

    output wire ld_valid,
    input wire ld_ready,
    output tile_load_t ld,
    input wire ld_rsp_valid,
    output wire ld_rsp_ready,
    input tile_load_rsp_t ld_rsp,
    input wire terminal_take,
    input wire [31:0] terminal_epoch,
    output wire terminal_ready
);
    logic import_paid_q, result_store_q, result_load_q, fault_q, retired_q;
    logic [31:0] import_epoch_q;
    logic [TMEM_TAG_W-1:0] import_tag_q;
    wire live = reset === 1'b0;
    wire bad_paid = import_paid_ok !== 1'b0 &&
        ((import_paid_ok !== 1'b1) || import_paid_q ||
         !(((^{import_paid_epoch, import_paid_tag}) === 1'b0) ||
           ((^{import_paid_epoch, import_paid_tag}) === 1'b1)) || import_paid_epoch == '0);
    wire bad_publication = import_published !== 1'b0 &&
        ((import_published !== 1'b1) || !import_paid_q || import_published_epoch !== import_epoch_q);
    // Unexpected old offers after a granted handover quarantine fresh work;
    // they must not reselect an old owner or steal a younger held terminal.
    wire old_owner_returned = (result_store_q && (owner_st_valid[0] !== 1'b0)) ||
                              (result_load_q && (owner_ld_valid[0] !== 1'b0));
    wire bad_write_retirement = write_retired !== 1'b0 &&
        ((write_retired !== 1'b1) || !result_store_q);
    wire local_fault = bad_paid || bad_publication || old_owner_returned || bad_write_retirement;
    wire block_fresh = !live || fault_q || local_fault || (independent_fault !== 1'b0);
    wire grant_st = !block_fresh && !retired_q && !result_store_q && import_paid_q && import_published &&
        (owner_st_valid[0] === 1'b0) && (ack_valid === 1'b0) && (commit.valid === '0);
    wire grant_ld = !block_fresh && !retired_q && !result_load_q && (write_retired === 1'b1) &&
        (owner_ld_valid[0] === 1'b0) && (ld_rsp_valid === 1'b0);

    // Consumers can gate future offers on the registered diagnosis.
    // Immediate contradictions interlock grants inside this owner; directly
    // exporting them would make an offer depend on its own route diagnosis.
    wire terminal_owned = (terminal_take === 1'b1) && terminal_ready;
    wire bad_terminal = (terminal_take !== 1'b0) && !terminal_owned;
    wire raw_idle = (owner_st_valid === '0) && (owner_ld_valid === '0) &&
                    (ack_valid === 1'b0) && (ld_rsp_valid === 1'b0) && (commit.valid === '0);
    assign terminal_ready = !block_fresh && !retired_q && import_paid_q &&
                            result_store_q && result_load_q && (write_retired === 1'b1) &&
                            (terminal_epoch === import_epoch_q) && raw_idle;
    wire late_traffic = retired_q && (!raw_idle || import_paid_ok !== 1'b0);
    assign route_protocol_fault = live && fault_q;
    assign result_store_route = live && !retired_q && result_store_q;
    assign result_load_route = live && !retired_q && result_load_q;
    assign bound_import_tag = live && import_paid_q ? import_tag_q : '0;
    assign bound_import_epoch = live && import_paid_q ? import_epoch_q : '0;

    always_ff @(posedge clk) begin
        if (reset) begin
            import_paid_q <= 1'b0;
            result_store_q <= 1'b0;
            result_load_q <= 1'b0;
            fault_q <= 1'b0;
            retired_q <= 1'b0;
            import_epoch_q <= '0;
            import_tag_q <= '0;
        end else if (live) begin
            if (local_fault || (independent_fault !== 1'b0) || bad_terminal || late_traffic)
                fault_q <= 1'b1;
            if (terminal_owned) begin
                retired_q <= 1'b1;
                import_paid_q <= 1'b0;
                {import_epoch_q, import_tag_q} <= '0;
            end
            if (!block_fresh && !retired_q && (import_paid_ok === 1'b1)) begin
                import_paid_q <= 1'b1;
                import_epoch_q <= import_paid_epoch;
                import_tag_q <= import_paid_tag;
            end
            if (grant_st) result_store_q <= 1'b1;
            if (grant_ld) result_load_q <= 1'b1;
        end
    end

    // Provenance follows exactly the same registered grant as the raw
    // import commit. It cannot grant the route itself.
    assign import_commit_origin = live && !retired_q && !result_store_q ? commit_origin : '0;

    // True raw terminals and bank observations only reach their selected
    // owner. Later faults may close its new commands, not a booked route.
    assign st_valid = live && !retired_q && owner_st_valid[result_store_q];
    assign st = st_valid ? owner_st[result_store_q] : '0;
    assign ack_ready = live && !retired_q && owner_ack_ready[result_store_q];
    assign ld_valid = live && !retired_q && owner_ld_valid[result_load_q];
    assign ld = ld_valid ? owner_ld[result_load_q] : '0;
    assign ld_rsp_ready = live && !retired_q && owner_ld_rsp_ready[result_load_q];

    for (genvar i=0;i<2;++i) begin : g_owner
        localparam logic OWNER = 1'(i);
        wire owns_st = live && !retired_q && result_store_q == OWNER;
        wire owns_ld = live && !retired_q && result_load_q == OWNER;
        assign owner_st_ready[i] = owns_st && st_ready;
        assign owner_ack_valid[i] = owns_st && ack_valid;
        assign owner_ack[i] = owner_ack_valid[i] ? ack : '0;
        assign owner_commit[i] = owns_st ? commit : '0;
        assign owner_ld_ready[i] = owns_ld && ld_ready;
        assign owner_ld_rsp_valid[i] = owns_ld && ld_rsp_valid;
        assign owner_ld_rsp[i] = owner_ld_rsp_valid[i] ? ld_rsp : '0;
    end

`ifdef ASSERTIONS
    assert property (@(posedge clk) disable iff (reset)
        terminal_owned |=> !result_store_route && !result_load_route && bound_import_epoch == 0);
    assert property (@(posedge clk) disable iff (reset)
        grant_st |-> (!st_valid && !ack_valid && (commit.valid == '0)));
    assert property (@(posedge clk) disable iff (reset)
        grant_ld |-> (!ld_valid && !ld_rsp_valid && result_store_route));
    assert property (@(posedge clk) disable iff (reset)
        result_store_route && !terminal_owned |=> result_store_route);
    assert property (@(posedge clk) disable iff (reset)
        result_load_route && !terminal_owned |=> result_load_route);
    assert property (@(posedge clk) disable iff (reset)
        $onehot0(owner_st_ready) && $onehot0(owner_ack_valid) &&
        $onehot0(owner_ld_ready) && $onehot0(owner_ld_rsp_valid));
    assert property (@(posedge clk) disable iff (reset)
        st_valid && !st_ready |=> st_valid && $stable(st));
    assert property (@(posedge clk) disable iff (reset)
        ld_valid && !ld_ready |=> ld_valid && $stable(ld));
`endif
endmodule
