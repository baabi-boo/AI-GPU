// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_snoop_filter #(
    parameter int SF_SETS = VX_l2_moesi_pkg::L2_SIM_SF_SETS,
    parameter int SF_WAYS = VX_l2_moesi_pkg::L2_SIM_SF_WAYS
) (
    input  logic                                   clk,
    input  logic                                   reset,
    input  logic                                   local_die_id,
    // Lookup / filter query from coherence ordering queue
    input  logic                                   qry_valid,
    output logic                                   qry_ready,
    input  VX_l2_moesi_pkg::l2_coh_req_t           qry_req,
    // Registered FSM request, from eval acceptance until its final directory write.
    input  logic                                   fsm_busy,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-8:0]    fsm_line_tag,
    // Filter evaluation output to MOESI FSM
    output logic                                   eval_valid,
    input  logic                                   eval_ready,
    output VX_l2_moesi_pkg::l2_coh_req_t           eval_req,
    output logic                                   eval_dir_hit,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] eval_dir_way,
    output VX_l2_moesi_pkg::l2_dir_entry_t         eval_dir_entry,
    output logic                                   eval_need_alloc,
    output logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] eval_alloc_way,
    output logic                                   eval_need_back_inv,
    output VX_l2_moesi_pkg::l2_dir_entry_t         eval_victim_entry,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    eval_victim_addr,
    output logic                                   eval_capacity_stall,
    output logic                                   eval_snoop_filtered,
    output logic                                   eval_remote_sharer_present,
    output logic                                   eval_ecc_ce,
    output logic                                   eval_ecc_ue,
    // Commit update from MOESI FSM
    input  logic                                   commit_valid,
    output logic                                   commit_ready,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]    commit_addr,
    input  logic [$clog2(SF_WAYS > 1 ? SF_WAYS : 2)-1:0] commit_way,
    input  VX_l2_moesi_pkg::l2_dir_entry_t         commit_entry,
    // Fault injection & snoop filter telemetry
    input  logic                                   ecc_inj_en,
    input  logic [71:0]                            ecc_inj_mask,
    output logic                                   ecc_ce_pulse,
    output logic                                   ecc_ue_pulse,
    output logic [7:0]                             ecc_last_syndrome,
    output logic [15:0]                            ecc_last_set,
    output logic [3:0]                             ecc_last_way,
    output logic [31:0]                            sf_hits_out,
    output logic [31:0]                            sf_misses_out,
    output logic [31:0]                            sf_filtered_out,
    output logic [31:0]                            sf_evictions_out,
    output logic [31:0]                            sf_remote_tracked_out,
    output logic [31:0]                            sf_valid_entries_out
);

    import VX_l2_moesi_pkg::*;

    localparam int SET_W = (SF_SETS > 1) ? $clog2(SF_SETS) : 1;
    localparam int WAY_W = (SF_WAYS > 1) ? $clog2(SF_WAYS) : 1;
    localparam int TAG_W = L2_PA_W - 7;

    `UNUSED_PARAM (SET_W)

    function automatic logic [L2_MAX_SHARERS-1:0] node_bit(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic [L2_MAX_SHARERS-1:0] m;
        logic                      guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:4]};
        m = '0;
        m[nid[3:0]] = guard_zero ? 1'b0 : 1'b1;
        return m;
    endfunction

    function automatic logic [L2_PA_W-1:0] build_line_addr(
        input logic [TAG_W-1:0] ltag
    );
        return {ltag, 7'd0};
    endfunction

    function automatic logic has_remote_die_sharer(
        input logic [L2_MAX_SHARERS-1:0] mask,
        input logic                      loc_die
    );
        if (loc_die == 1'b0) begin
            return |mask[15:8];
        end else begin
            return |mask[7:0];
        end
    endfunction

    // Directory SRAM interface wires
    logic                  sram_lookup_valid;
    logic                  sram_lookup_ready;
    logic [L2_PA_W-1:0]    sram_lookup_addr;
    logic                  sram_rsp_valid;
    logic                  sram_rsp_ready;
    logic [L2_PA_W-1:0]    sram_rsp_addr;
    logic                  sram_rsp_hit;
    logic [WAY_W-1:0]      sram_rsp_way;
    l2_dir_entry_t         sram_rsp_entry;
    logic                  sram_rsp_free_found;
    logic [WAY_W-1:0]      sram_rsp_free_way;
    logic                  sram_rsp_vic_avail;
    logic [WAY_W-1:0]      sram_rsp_vic_way;
    l2_dir_entry_t         sram_rsp_vic_entry;
    logic                  sram_rsp_ecc_ce;
    logic                  sram_rsp_ecc_ue;

    // Request metadata buffered alongside SRAM 1-cycle lookup
    logic                  pend_valid_r;
    l2_coh_req_t           pend_req_r;

    // Registered evaluation stage outputs (output-owned)
    logic                  eval_valid_r;
    l2_coh_req_t           eval_req_r;
    logic                  eval_dir_hit_r;
    logic [WAY_W-1:0]      eval_dir_way_r;
    l2_dir_entry_t         eval_dir_entry_r;
    logic                  eval_need_alloc_r;
    logic [WAY_W-1:0]      eval_alloc_way_r;
    logic                  eval_need_back_inv_r;
    l2_dir_entry_t         eval_victim_entry_r;
    logic [L2_PA_W-1:0]    eval_victim_addr_r;
    logic                  eval_cap_stall_r;
    logic                  eval_snoop_filt_r;
    logic                  eval_rem_sharer_r;
    logic                  eval_ecc_ce_r;
    logic                  eval_ecc_ue_r;

    // Snoop filter counters
    logic [31:0]           sf_hits_r;
    logic [31:0]           sf_misses_r;
    logic [31:0]           sf_filtered_r;
    logic [31:0]           sf_evictions_r;
    logic [31:0]           sf_remote_tracked_r;

    // Handshake gating between input query, SRAM lookup, and output eval register
    logic stage_accept;
    logic same_line_pending;
    // The order queue does not see a transient until PLAN_LOOKUP. In the gap,
    // a second lookup would latch the first request's pre-commit sharer mask.
    // Compare the full 128B line at every registered handoff; other lines can
    // still pipeline, and the separate writeback race channel is unchanged.
    assign same_line_pending =
           (pend_valid_r && (pend_req_r.addr[L2_PA_W-1:7] == qry_req.addr[L2_PA_W-1:7]))
        || (eval_valid_r && (eval_req_r.addr[L2_PA_W-1:7] == qry_req.addr[L2_PA_W-1:7]))
        || (fsm_busy && (fsm_line_tag == qry_req.addr[L2_PA_W-1:7]));
    assign stage_accept     = (~eval_valid_r) || eval_ready;
    assign qry_ready        = sram_lookup_ready && ((!pend_valid_r) || stage_accept) && !same_line_pending;
    assign sram_lookup_valid = qry_valid && qry_ready;
    assign sram_lookup_addr  = qry_req.addr;
    assign sram_rsp_ready    = stage_accept;

    VX_l2_dir_sram #(
        .SF_SETS (SF_SETS),
        .SF_WAYS (SF_WAYS)
    ) u_dir_sram (
        .clk               (clk),
        .reset             (reset),
        .lookup_valid      (sram_lookup_valid),
        .lookup_ready      (sram_lookup_ready),
        .lookup_addr       (sram_lookup_addr),
        .rsp_valid         (sram_rsp_valid),
        .rsp_ready         (sram_rsp_ready),
        .rsp_addr          (sram_rsp_addr),
        .rsp_hit           (sram_rsp_hit),
        .rsp_way           (sram_rsp_way),
        .rsp_entry         (sram_rsp_entry),
        .rsp_free_found    (sram_rsp_free_found),
        .rsp_free_way      (sram_rsp_free_way),
        .rsp_victim_avail  (sram_rsp_vic_avail),
        .rsp_victim_way    (sram_rsp_vic_way),
        .rsp_victim_entry  (sram_rsp_vic_entry),
        .rsp_ecc_ce        (sram_rsp_ecc_ce),
        .rsp_ecc_ue        (sram_rsp_ecc_ue),
        .upd_valid         (commit_valid),
        .upd_ready         (commit_ready),
        .upd_addr          (commit_addr),
        .upd_way           (commit_way),
        .upd_entry         (commit_entry),
        .ecc_inj_en        (ecc_inj_en),
        .ecc_inj_mask      (ecc_inj_mask),
        .ecc_ce_pulse      (ecc_ce_pulse),
        .ecc_ue_pulse      (ecc_ue_pulse),
        .ecc_last_syndrome (ecc_last_syndrome),
        .ecc_last_set      (ecc_last_set),
        .ecc_last_way      (ecc_last_way),
        .valid_entries_out (sf_valid_entries_out)
    );

    // Combinational snoop-filtering & back-invalidation analysis on SRAM response
    logic                  comb_need_alloc;
    logic [WAY_W-1:0]      comb_alloc_way;
    logic                  comb_need_back_inv;
    logic                  comb_cap_stall;
    logic                  comb_snoop_filtered;
    logic                  comb_rem_sharer;
    l2_dir_entry_t         comb_eff_entry;

    always_comb begin
        logic [L2_MAX_SHARERS-1:0] req_mask;
        logic [L2_MAX_SHARERS-1:0] other_mask;
        logic                      is_evict_or_wb;

        req_mask       = node_bit(pend_req_r.src_node);
        other_mask     = '0;
        is_evict_or_wb = (pend_req_r.op == COH_REQ_PUTS) ||
                         (pend_req_r.op == COH_REQ_PUTE) ||
                         (pend_req_r.op == COH_REQ_PUTO) ||
                         (pend_req_r.op == COH_REQ_PUTM);

        comb_need_alloc     = 1'b0;
        comb_alloc_way      = sram_rsp_way;
        comb_need_back_inv  = 1'b0;
        comb_cap_stall      = 1'b0;
        comb_snoop_filtered = 1'b0;
        comb_rem_sharer     = 1'b0;
        comb_eff_entry      = sram_rsp_entry;

        if (sram_rsp_hit) begin
            other_mask      = sram_rsp_entry.sharer_vec & (~req_mask);
            comb_alloc_way  = sram_rsp_way;
            comb_rem_sharer = has_remote_die_sharer(sram_rsp_entry.sharer_vec, local_die_id);

            // Snoop filtering: suppress unnecessary broadcasts when no remote sharer needs probing
            if ((sram_rsp_entry.state == DIR_ST_I) || (sram_rsp_entry.sharer_vec == '0)) begin
                comb_snoop_filtered = 1'b1;
            end else if ((sram_rsp_entry.state == DIR_ST_S) && (pend_req_r.op == COH_REQ_GETS)) begin
                comb_snoop_filtered = 1'b1;
            end else if (((pend_req_r.op == COH_REQ_GETM) || (pend_req_r.op == COH_REQ_UPGRADE)) &&
                         (other_mask == '0)) begin
                comb_snoop_filtered = 1'b1;
            end else if (is_evict_or_wb) begin
                comb_snoop_filtered = 1'b1;
            end
        end else begin
            // Miss in snoop filter: no cached sharers anywhere -> snoop filtered out completely!
            comb_snoop_filtered = 1'b1;
            comb_eff_entry              = '0;
            comb_eff_entry.valid        = 1'b0;
            comb_eff_entry.state        = DIR_ST_I;
            comb_eff_entry.line_tag     = pend_req_r.addr[L2_PA_W-1:7];
            comb_eff_entry.sf_tracked   = 1'b1;

            // A clean upgrade miss never allocates, evicts or waits for capacity.
            // Keep the existing allocation/error path for poison or uncorrectable ECC.
            if (!is_evict_or_wb && (pend_req_r.op != COH_REQ_FLUSH_INV)
                && ((pend_req_r.op != COH_REQ_UPGRADE) || pend_req_r.poison || sram_rsp_ecc_ue)) begin
                comb_need_alloc = 1'b1;
                if (sram_rsp_free_found) begin
                    comb_alloc_way     = sram_rsp_free_way;
                    comb_need_back_inv = 1'b0;
                end else if (sram_rsp_vic_avail) begin
                    comb_alloc_way     = sram_rsp_vic_way;
                    comb_need_back_inv = (sram_rsp_vic_entry.sharer_vec != '0);
                end else begin
                    comb_cap_stall     = 1'b1;
                end
            end
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            pend_valid_r          <= 1'b0;
            pend_req_r            <= '0;
            eval_valid_r          <= 1'b0;
            eval_req_r            <= '0;
            eval_dir_hit_r        <= 1'b0;
            eval_dir_way_r        <= '0;
            eval_dir_entry_r      <= '0;
            eval_need_alloc_r     <= 1'b0;
            eval_alloc_way_r      <= '0;
            eval_need_back_inv_r  <= 1'b0;
            eval_victim_entry_r   <= '0;
            eval_victim_addr_r    <= '0;
            eval_cap_stall_r      <= 1'b0;
            eval_snoop_filt_r     <= 1'b0;
            eval_rem_sharer_r     <= 1'b0;
            eval_ecc_ce_r         <= 1'b0;
            eval_ecc_ue_r         <= 1'b0;
            sf_hits_r             <= 32'd0;
            sf_misses_r           <= 32'd0;
            sf_filtered_r         <= 32'd0;
            sf_evictions_r        <= 32'd0;
            sf_remote_tracked_r   <= 32'd0;
        end else begin
            // Capture incoming request in parallel with SRAM lookup
            if (sram_lookup_valid && sram_lookup_ready) begin
                pend_valid_r <= 1'b1;
                pend_req_r   <= qry_req;
            end else if (sram_rsp_valid && sram_rsp_ready) begin
                pend_valid_r <= 1'b0;
            end

            // Register evaluated snoop-filter decision
            if (sram_rsp_valid && sram_rsp_ready) begin
                eval_valid_r         <= 1'b1;
                eval_req_r           <= pend_req_r;
                eval_dir_hit_r       <= sram_rsp_hit;
                eval_dir_way_r       <= sram_rsp_hit ? sram_rsp_way : comb_alloc_way;
                eval_dir_entry_r     <= comb_eff_entry;
                eval_need_alloc_r    <= comb_need_alloc;
                eval_alloc_way_r     <= comb_alloc_way;
                eval_need_back_inv_r <= comb_need_back_inv;
                eval_victim_entry_r  <= sram_rsp_vic_entry;
                eval_victim_addr_r   <= build_line_addr(sram_rsp_vic_entry.line_tag);
                eval_cap_stall_r     <= comb_cap_stall;
                eval_snoop_filt_r    <= comb_snoop_filtered;
                eval_rem_sharer_r    <= comb_rem_sharer;
                eval_ecc_ce_r        <= sram_rsp_ecc_ce;
                eval_ecc_ue_r        <= sram_rsp_ecc_ue;

                if (sram_rsp_hit) begin
                    sf_hits_r <= sf_hits_r + 32'd1;
                end else begin
                    sf_misses_r <= sf_misses_r + 32'd1;
                end
                if (comb_snoop_filtered) begin
                    sf_filtered_r <= sf_filtered_r + 32'd1;
                end
                if (comb_need_back_inv) begin
                    sf_evictions_r <= sf_evictions_r + 32'd1;
                end
                if (comb_rem_sharer) begin
                    sf_remote_tracked_r <= sf_remote_tracked_r + 32'd1;
                end
            end else if (eval_valid_r && eval_ready) begin
                eval_valid_r <= 1'b0;
            end
        end
    end

    assign eval_valid                 = eval_valid_r;
    assign eval_req                   = eval_req_r;
    assign eval_dir_hit               = eval_dir_hit_r;
    assign eval_dir_way               = eval_dir_way_r;
    assign eval_dir_entry             = eval_dir_entry_r;
    assign eval_need_alloc            = eval_need_alloc_r;
    assign eval_alloc_way             = eval_alloc_way_r;
    assign eval_need_back_inv         = eval_need_back_inv_r;
    assign eval_victim_entry          = eval_victim_entry_r;
    assign eval_victim_addr           = eval_victim_addr_r;
    assign eval_capacity_stall        = eval_cap_stall_r;
    assign eval_snoop_filtered        = eval_snoop_filt_r;
    assign eval_remote_sharer_present = eval_rem_sharer_r;
    assign eval_ecc_ce                = eval_ecc_ce_r;
    assign eval_ecc_ue                = eval_ecc_ue_r;

    assign sf_hits_out           = sf_hits_r;
    assign sf_misses_out         = sf_misses_r;
    assign sf_filtered_out       = sf_filtered_r;
    assign sf_evictions_out      = sf_evictions_r;
    assign sf_remote_tracked_out = sf_remote_tracked_r;

    `UNUSED_VAR (sram_rsp_addr)
    `UNUSED_VAR (pend_req_r.src_node[L2_NODE_ID_W-1:4])

endmodule
