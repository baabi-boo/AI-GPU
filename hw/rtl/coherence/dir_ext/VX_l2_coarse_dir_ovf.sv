// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_coarse_dir_ovf #(
    parameter int OVF_SETS       = 32,
    parameter int OVF_WAYS       = 4,
    parameter int CLUSTER_GROUPS = 4,
    parameter int MAX_SHARERS    = VX_l2_moesi_pkg::L2_MAX_SHARERS
) (
    input  logic                                    clk,
    input  logic                                    reset,
    input  logic                                    dual_die_en,
    input  logic                                    local_die_id,
    // Primary snoop-filter eviction insertion interface
    input  logic                                    ovf_ins_valid,
    output logic                                    ovf_ins_ready,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     ovf_ins_addr,
    input  VX_l2_moesi_pkg::l2_dir_entry_t          ovf_ins_entry,
    // Coarse directory lookup / recall expansion query
    input  logic                                    qry_valid,
    output logic                                    qry_ready,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     qry_addr,
    input  VX_l2_moesi_pkg::coh_req_op_e            qry_op,
    input  logic [VX_l2_moesi_pkg::L2_NODE_ID_W-1:0] qry_src_node,
    output logic                                    qry_rsp_valid,
    input  logic                                    qry_rsp_ready,
    output logic                                    qry_rsp_hit,
    output logic [MAX_SHARERS-1:0]                  qry_rsp_snoop_mask,
    output logic [CLUSTER_GROUPS-1:0]               qry_rsp_grp_mask,
    output logic [1:0]                              qry_rsp_die_mask,
    output logic                                    qry_rsp_remote_die,
    output VX_l2_moesi_pkg::moesi_dir_state_e       qry_rsp_state_hint,
    output logic [1:0]                              qry_rsp_owner_grp,
    output logic                                    qry_rsp_owner_grp_valid,
    // Re-promotion or invalidation clear interface
    input  logic                                    clr_valid,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     clr_addr,
    input  logic [MAX_SHARERS-1:0]                  clr_node_mask,
    input  logic                                    clr_full_line,
    // Capacity-eviction coarse recall output (when overflow way is displaced)
    output logic                                    recall_valid,
    input  logic                                    recall_ready,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]     recall_addr,
    output logic [MAX_SHARERS-1:0]                  recall_snoop_mask,
    output VX_l2_moesi_pkg::coh_snp_op_e            recall_snp_op,
    // Fast Bloom-summary & telemetry outputs
    output logic                                    fast_bloom_hit,
    output logic                                    ovf_non_empty,
    output logic [31:0]                             ovf_active_cnt_out,
    output logic [31:0]                             ovf_inserts_cnt_out,
    output logic [31:0]                             ovf_hits_cnt_out,
    output logic [31:0]                             ovf_recalls_cnt_out,
    output logic [31:0]                             ovf_remote_hits_cnt_out,
    output logic [31:0]                             ovf_merges_cnt_out
);

    import VX_l2_moesi_pkg::*;

    localparam int SET_W   = (OVF_SETS > 1) ? $clog2(OVF_SETS) : 1;
    localparam int WAY_W   = (OVF_WAYS > 1) ? $clog2(OVF_WAYS) : 1;
    localparam int TAG_W   = L2_PA_W - 7;
    localparam int GRP_W   = (CLUSTER_GROUPS > 1) ? $clog2(CLUSTER_GROUPS) : 1;
    localparam int NODES_PER_GRP = MAX_SHARERS / CLUSTER_GROUPS;

    `STATIC_ASSERT(OVF_SETS >= 4 && `IS_POW2(OVF_SETS), ("OVF_SETS must be power of 2 >= 4"))
    `STATIC_ASSERT(OVF_WAYS >= 2 && OVF_WAYS <= 8, ("OVF_WAYS must be in [2, 8]"))
    `STATIC_ASSERT(CLUSTER_GROUPS == 4, ("CLUSTER_GROUPS must be 4 for dual-die coarse tracking"))
    `STATIC_ASSERT(MAX_SHARERS == 16, ("MAX_SHARERS must be 16"))

    typedef struct packed {
        logic                      valid;
        logic [TAG_W-1:0]          line_tag;
        logic [CLUSTER_GROUPS-1:0] coarse_grp_vec;
        logic [GRP_W-1:0]          owner_grp;
        logic                      owner_grp_valid;
        logic                      dirty_hint;
        logic                      poison_hint;
        moesi_dir_state_e          sticky_state;
        logic [1:0]                rrpv;
        logic [3:0]                epoch_gen;
    } coarse_ovf_entry_t;

    // -------------------------------------------------------------------------
    // Combinational Address, Group & Mask Helper Functions
    // -------------------------------------------------------------------------
    function automatic logic [SET_W-1:0] ovf_addr_to_set(
        input logic [L2_PA_W-1:0] addr
    );
        logic guard_zero;
        guard_zero = &{1'b0, addr[L2_PA_W-1:7+SET_W], addr[6:0]};
        return guard_zero ? '0 : addr[7 +: SET_W];
    endfunction

    function automatic logic [TAG_W-1:0] ovf_addr_to_tag(
        input logic [L2_PA_W-1:0] addr
    );
        logic guard_zero;
        guard_zero = &{1'b0, addr[6:0]};
        return guard_zero ? '0 : addr[L2_PA_W-1:7];
    endfunction

    function automatic logic [L2_PA_W-1:0] ovf_tag_to_addr(
        input logic [TAG_W-1:0] tag
    );
        return {tag, 7'd0};
    endfunction

    function automatic logic [CLUSTER_GROUPS-1:0] sharer_vec_to_coarse_grps(
        input logic [MAX_SHARERS-1:0] sharers
    );
        logic [CLUSTER_GROUPS-1:0] grps;
        for (int g = 0; g < CLUSTER_GROUPS; ++g) begin
            grps[g] = |sharers[g*NODES_PER_GRP +: NODES_PER_GRP];
        end
        return grps;
    endfunction

    function automatic logic [MAX_SHARERS-1:0] coarse_grps_to_sharer_mask(
        input logic [CLUSTER_GROUPS-1:0] grps
    );
        logic [MAX_SHARERS-1:0] mask;
        mask = '0;
        for (int g = 0; g < CLUSTER_GROUPS; ++g) begin
            if (grps[g]) begin
                mask[g*NODES_PER_GRP +: NODES_PER_GRP] = {NODES_PER_GRP{1'b1}};
            end
        end
        return mask;
    endfunction

    function automatic logic [GRP_W-1:0] node_to_grp(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:4], nid[1:0]};
        return guard_zero ? '0 : nid[3:2];
    endfunction

    function automatic logic [MAX_SHARERS-1:0] node_to_bitmask(
        input logic [L2_NODE_ID_W-1:0] nid
    );
        logic [MAX_SHARERS-1:0] m;
        logic                   guard_zero;
        guard_zero = &{1'b0, nid[L2_NODE_ID_W-1:4]};
        m = '0;
        m[guard_zero ? 4'd0 : nid[3:0]] = 1'b1;
        return m;
    endfunction

    function automatic logic [5:0] bloom_hash_a(
        input logic [TAG_W-1:0] tag
    );
        logic [5:0] h;
        h = tag[5:0] ^ tag[11:6] ^ tag[17:12] ^ tag[23:18] ^ tag[29:24] ^ tag[35:30] ^ {1'b0, tag[40:36]};
        return h;
    endfunction

    function automatic logic [5:0] bloom_hash_b(
        input logic [TAG_W-1:0] tag
    );
        logic [5:0] h;
        h = {tag[2:0], tag[5:3]} ^ tag[14:9] ^ tag[20:15] ^ tag[26:21] ^ tag[32:27] ^ tag[38:33] ^
            {tag[8:6], 1'b0, tag[40:39]};
        return h;
    endfunction

    function automatic logic [2:0] popcnt4(
        input logic [3:0] v
    );
        return {2'b00, v[0]} + {2'b00, v[1]} + {2'b00, v[2]} + {2'b00, v[3]};
    endfunction

    function automatic moesi_dir_state_e merge_coarse_state(
        input moesi_dir_state_e cur_st,
        input moesi_dir_state_e new_st
    );
        if ((cur_st == DIR_ST_POISON) || (new_st == DIR_ST_POISON)) begin
            return DIR_ST_POISON;
        end else if ((cur_st == DIR_ST_M) || (new_st == DIR_ST_M)) begin
            return DIR_ST_M;
        end else if ((cur_st == DIR_ST_O) || (new_st == DIR_ST_O)) begin
            return DIR_ST_O;
        end else if ((cur_st == DIR_ST_E) || (new_st == DIR_ST_E)) begin
            return DIR_ST_E;
        end else if ((cur_st == DIR_ST_S) || (new_st == DIR_ST_S)) begin
            return DIR_ST_S;
        end else begin
            return new_st;
        end
    endfunction

    // -------------------------------------------------------------------------
    // Overflow Directory Storage & Bloom Summary State
    // -------------------------------------------------------------------------
    coarse_ovf_entry_t ovf_mem_r [OVF_SETS-1:0][OVF_WAYS-1:0];
    logic [63:0]       bloom_filter_r;
    logic [63:0]       bloom_cnt_nz_w;
    logic [3:0]        global_epoch_r;

    // Registered lookup response outputs
    logic                         qry_rsp_valid_r;
    logic                         qry_rsp_hit_r;
    logic [MAX_SHARERS-1:0]       qry_rsp_snoop_mask_r;
    logic [CLUSTER_GROUPS-1:0]    qry_rsp_grp_mask_r;
    logic [1:0]                   qry_rsp_die_mask_r;
    logic                         qry_rsp_remote_die_r;
    moesi_dir_state_e             qry_rsp_state_hint_r;
    logic [GRP_W-1:0]             qry_rsp_owner_grp_r;
    logic                         qry_rsp_owner_grp_valid_r;

    // Registered capacity-recall output channel
    logic                         recall_valid_r;
    logic [L2_PA_W-1:0]           recall_addr_r;
    logic [MAX_SHARERS-1:0]       recall_snoop_mask_r;
    coh_snp_op_e                  recall_snp_op_r;

    // Telemetry counters
    logic [31:0] ovf_active_cnt_r;
    logic [31:0] ovf_inserts_cnt_r;
    logic [31:0] ovf_hits_cnt_r;
    logic [31:0] ovf_recalls_cnt_r;
    logic [31:0] ovf_remote_hits_cnt_r;
    logic [31:0] ovf_merges_cnt_r;

    `UNUSED_VAR (ovf_ins_entry.line_tag)
    `UNUSED_VAR (ovf_ins_entry.sf_tracked)
    `UNUSED_VAR (ovf_ins_entry.rrpv)

    // -------------------------------------------------------------------------
    // Combinational Lookup & Insertion Hazard Evaluation
    // -------------------------------------------------------------------------
    logic [SET_W-1:0] ins_set_w;
    logic [TAG_W-1:0] ins_tag_w;
    logic [CLUSTER_GROUPS-1:0] ins_grp_vec_w;
    logic [GRP_W-1:0] ins_owner_grp_w;
    logic             ins_owner_valid_w;
    logic             ins_has_sharers_w;

    logic             ins_hit_w;
    logic [WAY_W-1:0] ins_hit_way_w;
    logic             ins_free_found_w;
    logic [WAY_W-1:0] ins_free_way_w;
    logic [WAY_W-1:0] ins_victim_way_w;
    logic             ins_need_recall_w;
    coarse_ovf_entry_t ins_victim_entry_w;

    assign ins_set_w         = ovf_addr_to_set(ovf_ins_addr);
    assign ins_tag_w         = ovf_addr_to_tag(ovf_ins_addr);
    assign ins_grp_vec_w     = sharer_vec_to_coarse_grps(ovf_ins_entry.sharer_vec);
    assign ins_owner_grp_w   = node_to_grp(ovf_ins_entry.owner_node);
    assign ins_owner_valid_w = l2_state_has_owner(ovf_ins_entry.state);
    assign ins_has_sharers_w = (|ins_grp_vec_w) || ins_owner_valid_w ||
                               ovf_ins_entry.dirty_in_llc || ovf_ins_entry.poison;

    always_comb begin
        logic [5:0] best_score;
        ins_hit_w          = 1'b0;
        ins_hit_way_w      = '0;
        ins_free_found_w   = 1'b0;
        ins_free_way_w     = '0;
        ins_victim_way_w   = '0;
        ins_need_recall_w  = 1'b0;
        ins_victim_entry_w = '0;
        best_score         = 6'd0;

        for (int w = 0; w < OVF_WAYS; ++w) begin
            if (ovf_mem_r[ins_set_w][w].valid &&
                (ovf_mem_r[ins_set_w][w].line_tag == ins_tag_w)) begin
                ins_hit_w     = 1'b1;
                ins_hit_way_w = WAY_W'(w);
            end else if (!ovf_mem_r[ins_set_w][w].valid && !ins_free_found_w) begin
                ins_free_found_w = 1'b1;
                ins_free_way_w   = WAY_W'(w);
            end
        end

        // Select SRRIP + age + low-fanout victim when set is full and insertion misses
        for (int w = 0; w < OVF_WAYS; ++w) begin
            coarse_ovf_entry_t ent;
            logic [5:0] score;
            logic       older_epoch;
            ent = ovf_mem_r[ins_set_w][w];
            older_epoch = (global_epoch_r - ent.epoch_gen) > 4'd4;
            score = {ent.rrpv, !ent.dirty_hint && !ent.poison_hint,
                     (popcnt4(ent.coarse_grp_vec) <= 3'd1),
                     older_epoch, (ent.sticky_state == DIR_ST_S)};
            if ((w == 0) || (score > best_score)) begin
                best_score         = score;
                ins_victim_way_w   = WAY_W'(w);
                ins_victim_entry_w = ent;
            end
        end

        if (!ins_hit_w && !ins_free_found_w && ins_victim_entry_w.valid) begin
            ins_need_recall_w = 1'b1;
        end
    end

    `UNUSED_VAR (ins_victim_entry_w.sticky_state)
    `UNUSED_VAR (ins_victim_entry_w.rrpv)
    `UNUSED_VAR (ins_victim_entry_w.epoch_gen)
    `UNUSED_VAR (ins_victim_entry_w.poison_hint)

    // Ready logic: stall insertion if a victim recall is required and recall channel is busy
    logic recall_can_push_w;
    assign recall_can_push_w = (~recall_valid_r) || recall_ready;
    assign ovf_ins_ready     = (!ins_need_recall_w) || recall_can_push_w;

    // -------------------------------------------------------------------------
    // Combinational Query Evaluation
    // -------------------------------------------------------------------------
    logic [SET_W-1:0] qry_set_w;
    logic [TAG_W-1:0] qry_tag_w;
    logic             qry_hit_w;
    logic [WAY_W-1:0] qry_hit_way_w;
    coarse_ovf_entry_t qry_hit_entry_w;
    logic [MAX_SHARERS-1:0] qry_raw_mask_w;
    logic [MAX_SHARERS-1:0] qry_src_bit_w;
    logic [MAX_SHARERS-1:0] qry_eff_mask_w;
    logic [1:0]             qry_die_mask_w;
    logic                   qry_remote_die_w;

    assign qry_set_w     = ovf_addr_to_set(qry_addr);
    assign qry_tag_w     = ovf_addr_to_tag(qry_addr);
    assign qry_src_bit_w = node_to_bitmask(qry_src_node);

    always_comb begin
        qry_hit_w       = 1'b0;
        qry_hit_way_w   = '0;
        qry_hit_entry_w = '0;
        for (int w = 0; w < OVF_WAYS; ++w) begin
            coarse_ovf_entry_t ent;
            ent = ovf_mem_r[qry_set_w][w];
            if (ent.valid && (ent.line_tag == qry_tag_w)) begin
                qry_hit_w       = 1'b1;
                qry_hit_way_w   = WAY_W'(w);
                qry_hit_entry_w = ent;
            end
        end

        qry_raw_mask_w = coarse_grps_to_sharer_mask(qry_hit_entry_w.coarse_grp_vec);
        if (qry_hit_entry_w.owner_grp_valid) begin
            qry_raw_mask_w[qry_hit_entry_w.owner_grp*NODES_PER_GRP +: NODES_PER_GRP] =
                {NODES_PER_GRP{1'b1}};
        end

        // Exclude requesting node from its own snoop mask except on explicit flush-inv
        if (qry_op == COH_REQ_FLUSH_INV) begin
            qry_eff_mask_w = qry_raw_mask_w;
        end else begin
            qry_eff_mask_w = qry_raw_mask_w & (~qry_src_bit_w);
        end

        qry_die_mask_w[0] = |qry_eff_mask_w[7:0];
        qry_die_mask_w[1] = |qry_eff_mask_w[15:8];
        if (dual_die_en) begin
            qry_remote_die_w = (local_die_id == 1'b0) ? qry_die_mask_w[1] : qry_die_mask_w[0];
        end else begin
            qry_remote_die_w = 1'b0;
        end
    end

    `UNUSED_VAR (qry_hit_entry_w.valid)
    `UNUSED_VAR (qry_hit_entry_w.line_tag)
    `UNUSED_VAR (qry_hit_entry_w.dirty_hint)
    `UNUSED_VAR (qry_hit_entry_w.poison_hint)
    `UNUSED_VAR (qry_hit_entry_w.rrpv)
    `UNUSED_VAR (qry_hit_entry_w.epoch_gen)

    assign qry_ready = (~qry_rsp_valid_r) || qry_rsp_ready;

    // Bloom check for 0-cycle fast filter hint
    logic [5:0] qry_bloom_a_w;
    logic [5:0] qry_bloom_b_w;
    assign qry_bloom_a_w  = bloom_hash_a(qry_tag_w);
    assign qry_bloom_b_w  = bloom_hash_b(qry_tag_w);
    assign fast_bloom_hit = bloom_filter_r[qry_bloom_a_w] && bloom_filter_r[qry_bloom_b_w];

    // Clear port decode
    logic [SET_W-1:0] clr_set_w;
    logic [TAG_W-1:0] clr_tag_w;
    logic [CLUSTER_GROUPS-1:0] clr_grp_mask_w;
    assign clr_set_w      = ovf_addr_to_set(clr_addr);
    assign clr_tag_w      = ovf_addr_to_tag(clr_addr);
    assign clr_grp_mask_w = sharer_vec_to_coarse_grps(clr_node_mask);

    // Recompute Bloom filter presence mask from active storage
    always_comb begin
        bloom_cnt_nz_w = '0;
        for (int s = 0; s < OVF_SETS; ++s) begin
            for (int w = 0; w < OVF_WAYS; ++w) begin
                if (ovf_mem_r[s][w].valid) begin
                    bloom_cnt_nz_w[bloom_hash_a(ovf_mem_r[s][w].line_tag)] = 1'b1;
                    bloom_cnt_nz_w[bloom_hash_b(ovf_mem_r[s][w].line_tag)] = 1'b1;
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // Sequential State Update: Insert, Query, Clear, Recall, Telemetry
    // -------------------------------------------------------------------------
    always_ff @(posedge clk) begin
        if (reset) begin
            for (int s = 0; s < OVF_SETS; ++s) begin
                for (int w = 0; w < OVF_WAYS; ++w) begin
                    ovf_mem_r[s][w] <= '0;
                end
            end
            bloom_filter_r            <= '0;
            global_epoch_r            <= 4'd1;
            qry_rsp_valid_r           <= 1'b0;
            qry_rsp_hit_r             <= 1'b0;
            qry_rsp_snoop_mask_r      <= '0;
            qry_rsp_grp_mask_r        <= '0;
            qry_rsp_die_mask_r        <= '0;
            qry_rsp_remote_die_r      <= 1'b0;
            qry_rsp_state_hint_r      <= DIR_ST_I;
            qry_rsp_owner_grp_r       <= '0;
            qry_rsp_owner_grp_valid_r <= 1'b0;
            recall_valid_r            <= 1'b0;
            recall_addr_r             <= '0;
            recall_snoop_mask_r       <= '0;
            recall_snp_op_r           <= COH_SNP_NONE;
            ovf_active_cnt_r          <= 32'd0;
            ovf_inserts_cnt_r         <= 32'd0;
            ovf_hits_cnt_r            <= 32'd0;
            ovf_recalls_cnt_r         <= 32'd0;
            ovf_remote_hits_cnt_r     <= 32'd0;
            ovf_merges_cnt_r          <= 32'd0;
        end else begin
            logic signed [31:0] active_delta;
            active_delta = 32'sd0;

            if (recall_valid_r && recall_ready) begin
                recall_valid_r <= 1'b0;
            end

            if (qry_rsp_valid_r && qry_rsp_ready) begin
                qry_rsp_valid_r <= 1'b0;
            end

            if (qry_valid && qry_ready) begin
                qry_rsp_valid_r           <= 1'b1;
                qry_rsp_hit_r             <= qry_hit_w;
                qry_rsp_snoop_mask_r      <= qry_hit_w ? qry_eff_mask_w : '0;
                qry_rsp_grp_mask_r        <= qry_hit_w ? qry_hit_entry_w.coarse_grp_vec : '0;
                qry_rsp_die_mask_r        <= qry_hit_w ? qry_die_mask_w : 2'b00;
                qry_rsp_remote_die_r      <= qry_hit_w ? qry_remote_die_w : 1'b0;
                qry_rsp_state_hint_r      <= qry_hit_w ? qry_hit_entry_w.sticky_state : DIR_ST_I;
                qry_rsp_owner_grp_r       <= qry_hit_w ? qry_hit_entry_w.owner_grp : '0;
                qry_rsp_owner_grp_valid_r <= qry_hit_w ? qry_hit_entry_w.owner_grp_valid : 1'b0;

                if (qry_hit_w) begin
                    ovf_hits_cnt_r <= ovf_hits_cnt_r + 32'd1;
                    if (qry_remote_die_w) begin
                        ovf_remote_hits_cnt_r <= ovf_remote_hits_cnt_r + 32'd1;
                    end
                    ovf_mem_r[qry_set_w][qry_hit_way_w].rrpv <= 2'd0;
                end
            end

            if (ovf_ins_valid && ovf_ins_ready && ovf_ins_entry.valid && ins_has_sharers_w) begin
                ovf_inserts_cnt_r <= ovf_inserts_cnt_r + 32'd1;
                global_epoch_r    <= global_epoch_r + 4'd1;

                if (ins_hit_w) begin
                    coarse_ovf_entry_t merged;
                    merged = ovf_mem_r[ins_set_w][ins_hit_way_w];
                    merged.coarse_grp_vec  = merged.coarse_grp_vec | ins_grp_vec_w;
                    merged.dirty_hint      = merged.dirty_hint | ovf_ins_entry.dirty_in_llc |
                                             l2_state_is_dirty_owner(ovf_ins_entry.state);
                    merged.poison_hint     = merged.poison_hint | ovf_ins_entry.poison;
                    merged.sticky_state    = merge_coarse_state(merged.sticky_state, ovf_ins_entry.state);
                    if (ins_owner_valid_w) begin
                        merged.owner_grp       = ins_owner_grp_w;
                        merged.owner_grp_valid = 1'b1;
                        merged.coarse_grp_vec[ins_owner_grp_w] = 1'b1;
                    end
                    merged.rrpv      = 2'd1;
                    merged.epoch_gen = global_epoch_r;
                    ovf_mem_r[ins_set_w][ins_hit_way_w] <= merged;
                    ovf_merges_cnt_r <= ovf_merges_cnt_r + 32'd1;
                end else if (ins_free_found_w) begin
                    coarse_ovf_entry_t fresh;
                    fresh = '0;
                    fresh.valid           = 1'b1;
                    fresh.line_tag        = ins_tag_w;
                    fresh.coarse_grp_vec  = ins_grp_vec_w;
                    fresh.owner_grp       = ins_owner_grp_w;
                    fresh.owner_grp_valid = ins_owner_valid_w;
                    if (ins_owner_valid_w) begin
                        fresh.coarse_grp_vec[ins_owner_grp_w] = 1'b1;
                    end
                    fresh.dirty_hint   = ovf_ins_entry.dirty_in_llc ||
                                         l2_state_is_dirty_owner(ovf_ins_entry.state);
                    fresh.poison_hint  = ovf_ins_entry.poison;
                    fresh.sticky_state = ovf_ins_entry.state;
                    fresh.rrpv         = 2'd2;
                    fresh.epoch_gen    = global_epoch_r;
                    ovf_mem_r[ins_set_w][ins_free_way_w] <= fresh;
                    active_delta = active_delta + 32'sd1;
                end else begin
                    coarse_ovf_entry_t fresh;
                    logic [MAX_SHARERS-1:0] vic_mask;
                    vic_mask = coarse_grps_to_sharer_mask(ins_victim_entry_w.coarse_grp_vec);
                    if (ins_victim_entry_w.owner_grp_valid) begin
                        vic_mask[ins_victim_entry_w.owner_grp*NODES_PER_GRP +: NODES_PER_GRP] =
                            {NODES_PER_GRP{1'b1}};
                    end

                    if (ins_need_recall_w && (|vic_mask)) begin
                        recall_valid_r      <= 1'b1;
                        recall_addr_r       <= ovf_tag_to_addr(ins_victim_entry_w.line_tag);
                        recall_snoop_mask_r <= vic_mask;
                        recall_snp_op_r     <= ins_victim_entry_w.dirty_hint ? COH_SNP_CLEAN_INV : COH_SNP_BACK_INV;
                        ovf_recalls_cnt_r   <= ovf_recalls_cnt_r + 32'd1;
                    end

                    fresh = '0;
                    fresh.valid           = 1'b1;
                    fresh.line_tag        = ins_tag_w;
                    fresh.coarse_grp_vec  = ins_grp_vec_w;
                    fresh.owner_grp       = ins_owner_grp_w;
                    fresh.owner_grp_valid = ins_owner_valid_w;
                    if (ins_owner_valid_w) begin
                        fresh.coarse_grp_vec[ins_owner_grp_w] = 1'b1;
                    end
                    fresh.dirty_hint   = ovf_ins_entry.dirty_in_llc ||
                                         l2_state_is_dirty_owner(ovf_ins_entry.state);
                    fresh.poison_hint  = ovf_ins_entry.poison;
                    fresh.sticky_state = ovf_ins_entry.state;
                    fresh.rrpv         = 2'd2;
                    fresh.epoch_gen    = global_epoch_r;
                    ovf_mem_r[ins_set_w][ins_victim_way_w] <= fresh;
                end

                for (int w = 0; w < OVF_WAYS; ++w) begin
                    if (ovf_mem_r[ins_set_w][w].valid && (ovf_mem_r[ins_set_w][w].rrpv != 2'd3)) begin
                        if ((!ins_hit_w || (WAY_W'(w) != ins_hit_way_w)) &&
                            (!ins_free_found_w || (WAY_W'(w) != ins_free_way_w)) &&
                            ((ins_hit_w || ins_free_found_w) || (WAY_W'(w) != ins_victim_way_w))) begin
                            ovf_mem_r[ins_set_w][w].rrpv <= ovf_mem_r[ins_set_w][w].rrpv + 2'd1;
                        end
                    end
                end
            end

            if (clr_valid) begin
                for (int w = 0; w < OVF_WAYS; ++w) begin
                    if (ovf_mem_r[clr_set_w][w].valid && (ovf_mem_r[clr_set_w][w].line_tag == clr_tag_w)) begin
                        logic [CLUSTER_GROUPS-1:0] rem_grps;
                        rem_grps = ovf_mem_r[clr_set_w][w].coarse_grp_vec & (~clr_grp_mask_w);
                        if (clr_full_line || (rem_grps == '0)) begin
                            if (!(ovf_ins_valid && ovf_ins_ready && ins_has_sharers_w &&
                                  (ins_set_w == clr_set_w) && (ins_tag_w == clr_tag_w))) begin
                                ovf_mem_r[clr_set_w][w] <= '0;
                                active_delta = active_delta - 32'sd1;
                            end
                        end else begin
                            ovf_mem_r[clr_set_w][w].coarse_grp_vec <= rem_grps;
                            if (ovf_mem_r[clr_set_w][w].owner_grp_valid &&
                                clr_grp_mask_w[ovf_mem_r[clr_set_w][w].owner_grp]) begin
                                ovf_mem_r[clr_set_w][w].owner_grp_valid <= 1'b0;
                                ovf_mem_r[clr_set_w][w].dirty_hint      <= 1'b0;
                            end
                        end
                    end
                end
            end

            bloom_filter_r <= bloom_cnt_nz_w;
            if (active_delta > 32'sd0) begin
                ovf_active_cnt_r <= ovf_active_cnt_r + 32'(active_delta);
            end else if ((active_delta < 32'sd0) && (ovf_active_cnt_r >= 32'(-active_delta))) begin
                ovf_active_cnt_r <= ovf_active_cnt_r - 32'(-active_delta);
            end
        end
    end

    assign qry_rsp_valid           = qry_rsp_valid_r;
    assign qry_rsp_hit             = qry_rsp_hit_r;
    assign qry_rsp_snoop_mask      = qry_rsp_snoop_mask_r;
    assign qry_rsp_grp_mask        = qry_rsp_grp_mask_r;
    assign qry_rsp_die_mask        = qry_rsp_die_mask_r;
    assign qry_rsp_remote_die      = qry_rsp_remote_die_r;
    assign qry_rsp_state_hint      = qry_rsp_state_hint_r;
    assign qry_rsp_owner_grp       = qry_rsp_owner_grp_r;
    assign qry_rsp_owner_grp_valid = qry_rsp_owner_grp_valid_r;

    assign recall_valid            = recall_valid_r;
    assign recall_addr             = recall_addr_r;
    assign recall_snoop_mask       = recall_snoop_mask_r;
    assign recall_snp_op           = recall_snp_op_r;

    assign ovf_non_empty           = (ovf_active_cnt_r != 32'd0);
    assign ovf_active_cnt_out      = ovf_active_cnt_r;
    assign ovf_inserts_cnt_out     = ovf_inserts_cnt_r;
    assign ovf_hits_cnt_out        = ovf_hits_cnt_r;
    assign ovf_recalls_cnt_out     = ovf_recalls_cnt_r;
    assign ovf_remote_hits_cnt_out = ovf_remote_hits_cnt_r;
    assign ovf_merges_cnt_out      = ovf_merges_cnt_r;

    `RUNTIME_ASSERT(ovf_active_cnt_r <= 32'(OVF_SETS * OVF_WAYS), ("Coarse overflow active count exceeded capacity"))

endmodule
