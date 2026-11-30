// SPDX-License-Identifier: Apache-2.0
`include "VX_platform.vh"

module VX_l2_slc_datapath_top #(
    parameter int SLICE_ID   = 0,
    parameter int NUM_SETS   = VX_l2_moesi_pkg::L2_SIM_SETS,
    parameter int NUM_WAYS   = VX_l2_moesi_pkg::L2_SIM_WAYS,
    parameter int NUM_BANKS  = VX_l2_moesi_pkg::L2_SIM_BANKS,
    parameter int MSHR_DEPTH = VX_l2_moesi_pkg::L2_SIM_MSHR_DEPTH,
    parameter int WB_DEPTH   = VX_l2_moesi_pkg::L2_SIM_WB_DEPTH
) (
    input  logic                                       clk,
    input  logic                                       reset,
    // Tag & Data access command from MOESI slice controller
    input  logic                                       cmd_valid,
    output logic                                       cmd_ready,
    input  logic                                       cmd_is_write,
    input  logic                                       cmd_is_fill,
    input  logic                                       cmd_is_evict,
    input  logic                                       cmd_is_amo,
    input  VX_l2_moesi_pkg::l2_amo_op_e                cmd_amo_op,
    input  VX_l2_moesi_pkg::l2_dtype_e                 cmd_dtype,
    input  VX_l2_moesi_pkg::l2_repl_policy_e           repl_policy,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0]    cmd_txn_id,
    input  logic [VX_l2_moesi_pkg::L2_PA_W-1:0]        cmd_addr,
    input  logic [1:0]                                 cmd_sector_mask,
    input  logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] cmd_wdata,
    input  logic [63:0]                                cmd_cmp_data,
    input  logic [2:0]                                 cmd_mig_part_id,
    input  logic [3:0]                                 cmd_way_override,
    input  logic                                       cmd_way_override_en,
    // Tag/Data response back to MOESI FSM
    output logic                                       rsp_valid,
    input  logic                                       rsp_ready,
    output logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0]    rsp_txn_id,
    output logic                                       rsp_hit,
    output logic                                       rsp_dirty,
    output logic [3:0]                                 rsp_way,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] rsp_rdata,
    output logic [VX_l2_moesi_pkg::L2_PA_W-1:0]        rsp_victim_addr,
    output logic                                       rsp_victim_valid,
    output logic                                       rsp_victim_dirty,
    output logic [VX_l2_moesi_pkg::L2_SECTOR_BITS-1:0] rsp_victim_data,
    output logic                                       rsp_ecc_ce,
    output logic                                       rsp_ecc_ue,
    // MSHR allocation & lookup bridge
    input  logic                                       mshr_alloc_valid,
    output logic                                       mshr_alloc_ready,
    input  VX_l2_moesi_pkg::l2_mshr_entry_t            mshr_alloc_entry,
    input  logic                                       mshr_retire_valid,
    input  logic [VX_l2_moesi_pkg::L2_TXN_ID_W-1:0]    mshr_retire_txn_id,
    output logic                                       mshr_full,
    output logic [$clog2(MSHR_DEPTH):0]                mshr_occ_count,
    // Writeback / eviction drain to backing memory
    output VX_p2_coh_bridge_pkg::p2_backing_mem_req_t  wb_mem_req,
    input  logic                                       wb_mem_req_ready,
    // ECC fault injection, patrol scrub & telemetry
    input  logic                                       scrub_en,
    input  logic                                       ecc_inj_en,
    input  logic [71:0]                                ecc_inj_mask,
    output VX_l2_moesi_pkg::l2_ecc_status_t            ecc_status_out,
    output logic [31:0]                                atomic_ops_out,
    output logic [31:0]                                wb_count_out
);
    import VX_l2_moesi_pkg::*;
    import VX_p2_coh_bridge_pkg::*;

    localparam int SET_W     = (NUM_SETS > 1) ? $clog2(NUM_SETS) : 1;
    localparam int WAY_W     = (NUM_WAYS > 1) ? $clog2(NUM_WAYS) : 1;
    localparam int BANK_W    = (NUM_BANKS > 1) ? $clog2(NUM_BANKS) : 1;
    localparam int TAG_W     = L2_PA_W - 7 - SET_W;
    localparam int CODE_BITS = 8 * L2_ECC_CODE_W; // 576

    `UNUSED_PARAM (SLICE_ID)
    `STATIC_ASSERT((NUM_SETS >= 1) && `IS_POW2(NUM_SETS), ("VX_l2_slc_datapath_top: NUM_SETS must be pow2"))
    `STATIC_ASSERT((NUM_WAYS >= 2) && `IS_POW2(NUM_WAYS) && (NUM_WAYS <= 16), ("VX_l2_slc_datapath_top: NUM_WAYS pow2 in [2,16]"))
    `STATIC_ASSERT((NUM_BANKS >= 1) && `IS_POW2(NUM_BANKS), ("VX_l2_slc_datapath_top: NUM_BANKS must be pow2"))
    `STATIC_ASSERT((TAG_W >= 4), ("VX_l2_slc_datapath_top: TAG_W must be >= 4"))

    // -------------------------------------------------------------------------
    // Address Decomposition (128B Line = addr[47:7], Sector Bit = addr[6])
    // -------------------------------------------------------------------------
    logic [SET_W-1:0]  cmd_set;
    logic [TAG_W-1:0]  cmd_tag;
    logic [SET_W-1:0]  lat_set;
    logic [TAG_W-1:0]  lat_tag;
    logic [BANK_W-1:0] lat_bank;

    assign cmd_set = cmd_addr[7 +: SET_W];
    assign cmd_tag = cmd_addr[L2_PA_W-1 : 7+SET_W];
    assign lat_set = lat_addr_r[7 +: SET_W];
    assign lat_tag = lat_addr_r[L2_PA_W-1 : 7+SET_W];
    if (NUM_BANKS == 1) begin : g_single_bank_top
        assign lat_bank = '0;
    end else begin : g_multi_bank_top
        assign lat_bank = lat_set[BANK_W-1:0];
    end

    `UNUSED_VAR (cmd_addr[6:0])
    `UNUSED_VAR (lat_addr_r[6])
    if (WAY_W < 4) begin : g_spare_override_bits
        `UNUSED_VAR (cmd_way_override[3:WAY_W])
    end

    // -------------------------------------------------------------------------
    // Main Datapath Pipeline FSM
    // -------------------------------------------------------------------------
    typedef enum logic [3:0] {
        DP_IDLE           = 4'd0,
        DP_FILL_VICTIM_RD = 4'd1,
        DP_FILL_VICTIM_WT = 4'd2,
        DP_FILL_WB_ENQ    = 4'd3,
        DP_FILL_WRITE     = 4'd4,
        DP_FILL_WR_WT     = 4'd5,
        DP_EVICT_RD       = 4'd6,
        DP_EVICT_WT       = 4'd7,
        DP_DEMAND_RD      = 4'd8,
        DP_DEMAND_WT      = 4'd9,
        DP_AMO_EXEC       = 4'd10,
        DP_AMO_WAIT       = 4'd11,
        DP_AMO_WB         = 4'd12,
        DP_AMO_WB_WT      = 4'd13,
        DP_RSP_HOLD       = 4'd14
    } dp_state_e;

    dp_state_e                    state_r;

    // Latched command context
    logic                         lat_is_write_r;
    logic                         lat_is_amo_r;
    l2_amo_op_e                   lat_amo_op_r;
    l2_dtype_e                    lat_dtype_r;
    logic [L2_TXN_ID_W-1:0]       lat_txn_id_r;
    logic [L2_PA_W-1:0]           lat_addr_r;
    logic [1:0]                   lat_sector_mask_r;
    logic [L2_SECTOR_BITS-1:0]    lat_wdata_r;
    logic [63:0]                  lat_cmp_data_r;
    logic [2:0]                   lat_mig_part_r;
    logic [WAY_W-1:0]             lat_way_r;
    logic                         lat_hit_r;
    logic                         lat_dirty_r;
    logic                         lat_victim_valid_r;
    logic                         lat_victim_dirty_r;
    logic [L2_PA_W-1:0]           lat_victim_addr_r;
    logic [L2_SECTOR_BITS-1:0]    lat_victim_data_r;
    logic [L2_SECTOR_BITS-1:0]    lat_rdata_r;
    logic                         lat_ecc_ce_r;
    logic                         lat_ecc_ue_r;
    logic                         lat_wb_snoop_hit_r;

    // Telemetry counters
    logic [31:0]                  atomic_ops_r;

    // -------------------------------------------------------------------------
    // Submodule Interconnect Signals
    // -------------------------------------------------------------------------
    // Tag array signals
    logic                         tag_lookup_en;
    logic [SET_W-1:0]             tag_lookup_set;
    logic [TAG_W-1:0]             tag_lookup_tag;
    logic                         tag_lookup_hit;
    logic [WAY_W-1:0]             tag_lookup_hit_way;
    logic                         tag_lookup_hit_dirty;
    logic [1:0]                   tag_lookup_hit_sm;
    logic                         tag_lookup_par_err;
    logic [NUM_WAYS-1:0]          tag_ways_valid;
    logic [NUM_WAYS-1:0]          tag_ways_dirty;
    logic [NUM_WAYS-1:0]          tag_ways_mig_allowed;
    logic [NUM_WAYS-1:0][TAG_W-1:0] tag_ways_tag_unused;
    logic [NUM_WAYS-1:0][1:0]     tag_ways_sm_unused;
    logic [WAY_W-1:0]             tag_victim_way_sel;
    logic                         tag_victim_valid;
    logic                         tag_victim_dirty;
    logic [TAG_W-1:0]             tag_victim_tag;
    logic [1:0]                   tag_victim_sm_unused;
    logic                         tag_upd_en;
    logic [SET_W-1:0]             tag_upd_set;
    logic [WAY_W-1:0]             tag_upd_way;
    logic                         tag_upd_valid;
    logic                         tag_upd_dirty;
    logic [TAG_W-1:0]             tag_upd_tag;
    logic [1:0]                   tag_upd_sm;
    logic [2:0]                   tag_upd_mig;

    // Replacement policy signals
    logic [WAY_W-1:0]             repl_victim_way;
    logic                         repl_victim_from_inv_unused;
    logic                         repl_upd_en;
    logic                         repl_upd_is_hit;
    logic [SET_W-1:0]             repl_upd_set;
    logic [WAY_W-1:0]             repl_upd_way;

    // ECC encoder signals
    logic                         enc_valid_in;
    logic [L2_SECTOR_BITS-1:0]    enc_data_in;
    logic                         enc_valid_out_unused;
    logic [CODE_BITS-1:0]         enc_cw_out;
    logic [7:0][7:0]              enc_parity_unused;

    // ECC decoder signals
    logic                         dec_valid_in;
    logic [CODE_BITS-1:0]         dec_cw_in;
    logic                         dec_valid_out_unused;
    logic [L2_SECTOR_BITS-1:0]    dec_data_out;
    logic [CODE_BITS-1:0]         dec_corrected_cw_unused;
    logic [7:0]                   dec_ce_vec_unused;
    logic [7:0]                   dec_ue_vec_unused;
    logic                         dec_any_ce;
    logic                         dec_any_ue;
    logic [7:0]                   dec_first_syn;

    // Bank arbiter & data bank signals
    logic                         arb_amo_wr_valid;
    logic                         arb_amo_wr_ready;
    logic [SET_W-1:0]             arb_amo_wr_set;
    logic [WAY_W-1:0]             arb_amo_wr_way;
    logic [7:0]                   arb_amo_wr_word_en;
    logic [CODE_BITS-1:0]         arb_amo_wr_cw;

    logic                         arb_demand_valid;
    logic                         arb_demand_ready;
    logic                         arb_demand_write;
    logic [SET_W-1:0]             arb_demand_set;
    logic [WAY_W-1:0]             arb_demand_way;
    logic [7:0]                   arb_demand_word_en;
    logic [CODE_BITS-1:0]         arb_demand_wdata_cw;

    logic                         arb_wb_rd_valid;
    logic                         arb_wb_rd_ready;
    logic [SET_W-1:0]             arb_wb_rd_set;
    logic [WAY_W-1:0]             arb_wb_rd_way;

    logic                         arb_scrub_valid;
    logic                         arb_scrub_ready;
    logic                         arb_scrub_write;
    logic [SET_W-1:0]             arb_scrub_set;
    logic [WAY_W-1:0]             arb_scrub_way;
    logic [7:0]                   arb_scrub_word_en;
    logic [CODE_BITS-1:0]         arb_scrub_wdata_cw;

    logic [NUM_BANKS-1:0]         bank_req_valid;
    logic [NUM_BANKS-1:0]         bank_req_write;
    logic [NUM_BANKS-1:0]         bank_req_is_scrub;
    logic [NUM_BANKS-1:0][SET_W-1:0] bank_req_set;
    logic [NUM_BANKS-1:0][WAY_W-1:0] bank_req_way;
    logic [NUM_BANKS-1:0][7:0]    bank_req_word_en;
    logic [NUM_BANKS-1:0][CODE_BITS-1:0] bank_req_wdata_cw;

    logic [NUM_BANKS-1:0]         bank_rsp_valid;
    logic [NUM_BANKS-1:0]         bank_rsp_was_write;
    logic [NUM_BANKS-1:0]         bank_rsp_was_scrub;
    logic [NUM_BANKS-1:0][SET_W-1:0] bank_rsp_set;
    logic [NUM_BANKS-1:0][WAY_W-1:0] bank_rsp_way;
    logic [NUM_BANKS-1:0][CODE_BITS-1:0] bank_rsp_rdata_cw;

    logic [31:0]                  bank_conflict_cnt_unused;

    // MSHR signals
    logic                         mshr_cam_hit_unused;
    logic [$clog2(MSHR_DEPTH)-1:0] mshr_cam_idx_unused;
    l2_mshr_entry_t               mshr_cam_entry_unused;
    logic                         mshr_empty_unused;
    logic [7:0]                   mshr_oldest_age_unused;

    // Writeback buffer signals
    logic                         wb_enq_valid;
    logic                         wb_enq_ready;
    logic                         wb_snoop_hit;
    logic [L2_SECTOR_BITS-1:0]    wb_snoop_data;
    logic                         wb_snoop_poison_unused;
    logic                         wb_full_unused;
    logic                         wb_empty_unused;
    logic [$clog2(WB_DEPTH):0]    wb_occ_unused;

    // Atomic ALU signals
    logic                         is_fp_dtype;
    logic                         int_amo_valid_in;
    logic                         int_amo_valid_out;
    logic [L2_SECTOR_BITS-1:0]    int_amo_new_sector;
    logic [L2_SECTOR_BITS-1:0]    int_amo_old_sector;
    logic [63:0]                  int_amo_scalar_old_unused;
    logic [7:0]                   int_amo_word_we;

    logic                         fp_amo_valid_in;
    logic                         fp_amo_valid_out;
    logic [L2_SECTOR_BITS-1:0]    fp_amo_new_sector;
    logic [L2_SECTOR_BITS-1:0]    fp_amo_old_sector;
    logic [63:0]                  fp_amo_scalar_old_unused;
    logic [7:0]                   fp_amo_word_we;

    logic                         amo_done_valid;
    logic [L2_SECTOR_BITS-1:0]    amo_done_new_sector;
    logic [7:0]                   amo_done_word_we;
    logic [L2_SECTOR_BITS-1:0]    amo_new_sector_r;
    logic [7:0]                   amo_word_we_r;

    // Scrubber demand-ECC tap signals
    logic                         demand_ecc_valid_r;
    logic                         demand_ecc_ce_r;
    logic                         demand_ecc_ue_r;
    logic [7:0]                   demand_ecc_syn_r;
    logic [SET_W-1:0]             demand_ecc_set_r;
    logic [WAY_W-1:0]             demand_ecc_way_r;

    // -------------------------------------------------------------------------
    // Tag Array Instantiation
    // -------------------------------------------------------------------------
    assign tag_lookup_en  = (state_r == DP_IDLE) && cmd_valid;
    assign tag_lookup_set = cmd_set;
    assign tag_lookup_tag = cmd_tag;

    assign tag_victim_way_sel = cmd_way_override_en ? cmd_way_override[WAY_W-1:0] : repl_victim_way;

    VX_l2_tag_array #(
        .NUM_SETS (NUM_SETS),
        .NUM_WAYS (NUM_WAYS),
        .TAG_W    (TAG_W)
    ) u_tag_array (
        .clk                    (clk),
        .reset                  (reset),
        .lookup_en              (tag_lookup_en),
        .lookup_set             (tag_lookup_set),
        .lookup_tag             (tag_lookup_tag),
        .lookup_mig_part_id     (cmd_mig_part_id),
        .lookup_hit             (tag_lookup_hit),
        .lookup_hit_way         (tag_lookup_hit_way),
        .lookup_hit_dirty       (tag_lookup_hit_dirty),
        .lookup_hit_sector_mask (tag_lookup_hit_sm),
        .lookup_parity_err      (tag_lookup_par_err),
        .ways_valid_out         (tag_ways_valid),
        .ways_dirty_out         (tag_ways_dirty),
        .ways_mig_allowed_out   (tag_ways_mig_allowed),
        .ways_tag_out           (tag_ways_tag_unused),
        .ways_sector_mask_out   (tag_ways_sm_unused),
        .victim_way_sel         (tag_victim_way_sel),
        .victim_valid_out       (tag_victim_valid),
        .victim_dirty_out       (tag_victim_dirty),
        .victim_tag_out         (tag_victim_tag),
        .victim_sector_mask_out (tag_victim_sm_unused),
        .upd_en                 (tag_upd_en),
        .upd_set                (tag_upd_set),
        .upd_way                (tag_upd_way),
        .upd_valid              (tag_upd_valid),
        .upd_dirty              (tag_upd_dirty),
        .upd_tag                (tag_upd_tag),
        .upd_sector_mask        (tag_upd_sm),
        .upd_mig_part_id        (tag_upd_mig),
        .mig_part_en            (1'b0),
        .mig_way_masks          ('0)
    );
    `UNUSED_VAR (tag_ways_dirty)
    `UNUSED_VAR (tag_ways_tag_unused)
    `UNUSED_VAR (tag_ways_sm_unused)
    `UNUSED_VAR (tag_victim_sm_unused)
    `UNUSED_VAR (tag_lookup_hit_sm)

    // -------------------------------------------------------------------------
    // Replacement Policy Instantiation (SRRIP / PLRU)
    // -------------------------------------------------------------------------
    VX_l2_repl_policy #(
        .NUM_SETS (NUM_SETS),
        .NUM_WAYS (NUM_WAYS)
    ) u_repl_policy (
        .clk                 (clk),
        .reset               (reset),
        .repl_policy         (repl_policy),
        .query_set           (cmd_set),
        .ways_valid          (tag_ways_valid),
        .ways_mig_allowed    (tag_ways_mig_allowed),
        .victim_way_out      (repl_victim_way),
        .victim_from_invalid (repl_victim_from_inv_unused),
        .upd_en              (repl_upd_en),
        .upd_is_hit          (repl_upd_is_hit),
        .upd_set             (repl_upd_set),
        .upd_way             (repl_upd_way)
    );
    `UNUSED_VAR (repl_victim_from_inv_unused)

    // -------------------------------------------------------------------------
    // ECC Encoder & Decoder Instantiations
    // -------------------------------------------------------------------------
    assign enc_valid_in = (state_r == DP_FILL_WRITE) ||
                          (state_r == DP_DEMAND_RD && lat_is_write_r && lat_hit_r) ||
                          (state_r == DP_AMO_WB);
    assign enc_data_in  = (state_r == DP_AMO_WB) ? amo_new_sector_r : lat_wdata_r;

    VX_l2_ecc_enc #(
        .NUM_WORDS (8),
        .OUT_REG   (1'b0)
    ) u_ecc_enc (
        .clk           (clk),
        .reset         (reset),
        .valid_in      (enc_valid_in),
        .data_in       (enc_data_in),
        .inj_en        (ecc_inj_en),
        .inj_mask      (ecc_inj_mask),
        .inj_word_mask (8'h01),
        .valid_out     (enc_valid_out_unused),
        .codeword_out  (enc_cw_out),
        .parity_out    (enc_parity_unused)
    );
    `UNUSED_VAR (enc_valid_out_unused)
    `UNUSED_VAR (enc_parity_unused)

    // Bank read response extraction (from non-scrub bank responses)
    logic                 demand_bank_rsp_hit;
    logic                 demand_bank_rsp_wr;
    logic [CODE_BITS-1:0] demand_bank_rsp_cw;

    always_comb begin
        demand_bank_rsp_hit = 1'b0;
        demand_bank_rsp_wr  = 1'b0;
        demand_bank_rsp_cw  = '0;
        if (bank_rsp_valid[lat_bank] && !bank_rsp_was_scrub[lat_bank]) begin
            demand_bank_rsp_hit = 1'b1;
            demand_bank_rsp_wr  = bank_rsp_was_write[lat_bank];
            demand_bank_rsp_cw  = bank_rsp_rdata_cw[lat_bank];
        end
    end

    assign dec_valid_in = demand_bank_rsp_hit && !demand_bank_rsp_wr;
    assign dec_cw_in    = demand_bank_rsp_cw;

    VX_l2_ecc_dec #(
        .NUM_WORDS (8),
        .OUT_REG   (1'b0)
    ) u_ecc_dec (
        .clk                (clk),
        .reset              (reset),
        .valid_in           (dec_valid_in),
        .codeword_in        (dec_cw_in),
        .valid_out          (dec_valid_out_unused),
        .data_out           (dec_data_out),
        .corrected_cw_out   (dec_corrected_cw_unused),
        .ce_vec_out         (dec_ce_vec_unused),
        .ue_vec_out         (dec_ue_vec_unused),
        .any_ce_out         (dec_any_ce),
        .any_ue_out         (dec_any_ue),
        .first_syndrome_out (dec_first_syn)
    );
    `UNUSED_VAR (dec_valid_out_unused)
    `UNUSED_VAR (dec_corrected_cw_unused)
    `UNUSED_VAR (dec_ce_vec_unused)
    `UNUSED_VAR (dec_ue_vec_unused)

    // -------------------------------------------------------------------------
    // Bank Arbiter & Multi-Bank Data SRAM Instantiations
    // -------------------------------------------------------------------------
    always_comb begin
        arb_amo_wr_valid   = (state_r == DP_AMO_WB);
        arb_amo_wr_set     = lat_set;
        arb_amo_wr_way     = lat_way_r;
        arb_amo_wr_word_en = amo_word_we_r;
        arb_amo_wr_cw      = enc_cw_out;

        arb_demand_valid    = 1'b0;
        arb_demand_write    = 1'b0;
        arb_demand_set      = lat_set;
        arb_demand_way      = lat_way_r;
        arb_demand_word_en  = 8'hFF;
        arb_demand_wdata_cw = enc_cw_out;

        arb_wb_rd_valid = 1'b0;
        arb_wb_rd_set   = lat_set;
        arb_wb_rd_way   = lat_way_r;

        if (state_r == DP_FILL_VICTIM_RD) begin
            arb_wb_rd_valid = 1'b1;
            arb_wb_rd_set   = lat_set;
            arb_wb_rd_way   = lat_way_r;
        end else if (state_r == DP_FILL_WRITE) begin
            arb_demand_valid    = 1'b1;
            arb_demand_write    = 1'b1;
            arb_demand_set      = lat_set;
            arb_demand_way      = lat_way_r;
            arb_demand_word_en  = 8'hFF;
            arb_demand_wdata_cw = enc_cw_out;
        end else if (state_r == DP_EVICT_RD) begin
            arb_wb_rd_valid = 1'b1;
            arb_wb_rd_set   = lat_set;
            arb_wb_rd_way   = lat_way_r;
        end else if (state_r == DP_DEMAND_RD) begin
            arb_demand_valid    = 1'b1;
            arb_demand_write    = lat_is_write_r;
            arb_demand_set      = lat_set;
            arb_demand_way      = lat_way_r;
            arb_demand_word_en  = 8'hFF;
            arb_demand_wdata_cw = enc_cw_out;
        end
    end

    VX_l2_bank_arbiter #(
        .NUM_SETS  (NUM_SETS),
        .NUM_WAYS  (NUM_WAYS),
        .NUM_BANKS (NUM_BANKS)
    ) u_bank_arbiter (
        .clk                   (clk),
        .reset                 (reset),
        .amo_wr_valid          (arb_amo_wr_valid),
        .amo_wr_ready          (arb_amo_wr_ready),
        .amo_wr_set            (arb_amo_wr_set),
        .amo_wr_way            (arb_amo_wr_way),
        .amo_wr_word_en        (arb_amo_wr_word_en),
        .amo_wr_cw             (arb_amo_wr_cw),
        .demand_valid          (arb_demand_valid),
        .demand_ready          (arb_demand_ready),
        .demand_write          (arb_demand_write),
        .demand_set            (arb_demand_set),
        .demand_way            (arb_demand_way),
        .demand_word_en        (arb_demand_word_en),
        .demand_wdata_cw       (arb_demand_wdata_cw),
        .wb_rd_valid           (arb_wb_rd_valid),
        .wb_rd_ready           (arb_wb_rd_ready),
        .wb_rd_set             (arb_wb_rd_set),
        .wb_rd_way             (arb_wb_rd_way),
        .scrub_valid           (arb_scrub_valid),
        .scrub_ready           (arb_scrub_ready),
        .scrub_write           (arb_scrub_write),
        .scrub_set             (arb_scrub_set),
        .scrub_way             (arb_scrub_way),
        .scrub_word_en         (arb_scrub_word_en),
        .scrub_wdata_cw        (arb_scrub_wdata_cw),
        .bank_req_valid        (bank_req_valid),
        .bank_req_write        (bank_req_write),
        .bank_req_is_scrub     (bank_req_is_scrub),
        .bank_req_set          (bank_req_set),
        .bank_req_way          (bank_req_way),
        .bank_req_word_en      (bank_req_word_en),
        .bank_req_wdata_cw     (bank_req_wdata_cw),
        .bank_conflict_cnt_out (bank_conflict_cnt_unused)
    );
    `UNUSED_VAR (bank_conflict_cnt_unused)

    VX_l2_data_bank #(
        .NUM_SETS  (NUM_SETS),
        .NUM_WAYS  (NUM_WAYS),
        .NUM_BANKS (NUM_BANKS)
    ) u_data_bank (
        .clk                (clk),
        .reset              (reset),
        .bank_req_valid     (bank_req_valid),
        .bank_req_write     (bank_req_write),
        .bank_req_is_scrub  (bank_req_is_scrub),
        .bank_req_set       (bank_req_set),
        .bank_req_way       (bank_req_way),
        .bank_req_word_en   (bank_req_word_en),
        .bank_req_wdata_cw  (bank_req_wdata_cw),
        .bank_rsp_valid     (bank_rsp_valid),
        .bank_rsp_was_write (bank_rsp_was_write),
        .bank_rsp_was_scrub (bank_rsp_was_scrub),
        .bank_rsp_set       (bank_rsp_set),
        .bank_rsp_way       (bank_rsp_way),
        .bank_rsp_rdata_cw  (bank_rsp_rdata_cw)
    );

    // -------------------------------------------------------------------------
    // ECC Patrol Scrubber Instantiation
    // -------------------------------------------------------------------------
    VX_l2_ecc_scrubber #(
        .NUM_SETS  (NUM_SETS),
        .NUM_WAYS  (NUM_WAYS),
        .NUM_BANKS (NUM_BANKS)
    ) u_ecc_scrubber (
        .clk                 (clk),
        .reset               (reset),
        .scrub_en            (scrub_en),
        .scrub_req_valid     (arb_scrub_valid),
        .scrub_req_ready     (arb_scrub_ready),
        .scrub_req_write     (arb_scrub_write),
        .scrub_req_set       (arb_scrub_set),
        .scrub_req_way       (arb_scrub_way),
        .scrub_req_word_en   (arb_scrub_word_en),
        .scrub_req_wdata_cw  (arb_scrub_wdata_cw),
        .bank_rsp_valid      (bank_rsp_valid),
        .bank_rsp_was_write  (bank_rsp_was_write),
        .bank_rsp_was_scrub  (bank_rsp_was_scrub),
        .bank_rsp_set        (bank_rsp_set),
        .bank_rsp_way        (bank_rsp_way),
        .bank_rsp_rdata_cw   (bank_rsp_rdata_cw),
        .demand_ecc_valid    (demand_ecc_valid_r),
        .demand_ecc_ce       (demand_ecc_ce_r),
        .demand_ecc_ue       (demand_ecc_ue_r),
        .demand_ecc_syndrome (demand_ecc_syn_r),
        .demand_ecc_set      (demand_ecc_set_r),
        .demand_ecc_way      (demand_ecc_way_r),
        .ecc_status_out      (ecc_status_out)
    );

    // -------------------------------------------------------------------------
    // MSHR Table Instantiation
    // -------------------------------------------------------------------------
    VX_l2_mshr_table #(
        .MSHR_DEPTH (MSHR_DEPTH)
    ) u_mshr_table (
        .clk              (clk),
        .reset            (reset),
        .alloc_valid      (mshr_alloc_valid),
        .alloc_ready      (mshr_alloc_ready),
        .alloc_entry      (mshr_alloc_entry),
        .retire_valid     (mshr_retire_valid),
        .retire_txn_id    (mshr_retire_txn_id),
        .cam_lookup_valid (cmd_valid && (state_r == DP_IDLE)),
        .cam_lookup_addr  (cmd_addr),
        .cam_hit          (mshr_cam_hit_unused),
        .cam_hit_idx      (mshr_cam_idx_unused),
        .cam_hit_entry    (mshr_cam_entry_unused),
        .mshr_full        (mshr_full),
        .mshr_empty       (mshr_empty_unused),
        .mshr_occ_count   (mshr_occ_count),
        .oldest_age_out   (mshr_oldest_age_unused)
    );
    `UNUSED_VAR (mshr_cam_hit_unused)
    `UNUSED_VAR (mshr_cam_idx_unused)
    `UNUSED_VAR (mshr_cam_entry_unused)
    `UNUSED_VAR (mshr_empty_unused)
    `UNUSED_VAR (mshr_oldest_age_unused)

    // -------------------------------------------------------------------------
    // Writeback / Eviction Buffer Instantiation
    // -------------------------------------------------------------------------
    assign wb_enq_valid = (state_r == DP_FILL_WB_ENQ);

    VX_l2_wb_buffer #(
        .WB_DEPTH (WB_DEPTH)
    ) u_wb_buffer (
        .clk              (clk),
        .reset            (reset),
        .enq_valid        (wb_enq_valid),
        .enq_ready        (wb_enq_ready),
        .enq_txn_id       (lat_txn_id_r),
        .enq_addr         (lat_victim_addr_r),
        .enq_data         (lat_victim_data_r),
        .enq_mig_part_id  (lat_mig_part_r),
        .enq_poison       (lat_ecc_ue_r),
        .snoop_valid      (cmd_valid && (state_r == DP_IDLE)),
        .snoop_addr       (cmd_addr),
        .snoop_hit        (wb_snoop_hit),
        .snoop_data       (wb_snoop_data),
        .snoop_poison     (wb_snoop_poison_unused),
        .wb_mem_req       (wb_mem_req),
        .wb_mem_req_ready (wb_mem_req_ready),
        .wb_full          (wb_full_unused),
        .wb_empty         (wb_empty_unused),
        .wb_occ_count     (wb_occ_unused),
        .wb_count_out     (wb_count_out)
    );
    `UNUSED_VAR (wb_snoop_poison_unused)
    `UNUSED_VAR (wb_full_unused)
    `UNUSED_VAR (wb_empty_unused)
    `UNUSED_VAR (wb_occ_unused)

    // -------------------------------------------------------------------------
    // Integer & Floating-Point Atomic / Tensor Reduction ALUs
    // -------------------------------------------------------------------------
    assign is_fp_dtype      = (lat_dtype_r == L2_DTYPE_FP32) ||
                              (lat_dtype_r == L2_DTYPE_FP16) ||
                              (lat_dtype_r == L2_DTYPE_BF16);
    assign int_amo_valid_in = (state_r == DP_AMO_EXEC) && !is_fp_dtype;
    assign fp_amo_valid_in  = (state_r == DP_AMO_EXEC) && is_fp_dtype;

    VX_l2_atomic_int_alu u_atomic_int_alu (
        .clk               (clk),
        .reset             (reset),
        .valid_in          (int_amo_valid_in),
        .amo_op            (lat_amo_op_r),
        .dtype             (lat_dtype_r),
        .byte_offset       (lat_addr_r[5:0]),
        .mem_sector_in     (lat_rdata_r),
        .operand_sector_in (lat_wdata_r),
        .cmp_data_in       (lat_cmp_data_r),
        .valid_out         (int_amo_valid_out),
        .new_sector_out    (int_amo_new_sector),
        .old_sector_out    (int_amo_old_sector),
        .scalar_old_out    (int_amo_scalar_old_unused),
        .word_we_mask_out  (int_amo_word_we)
    );
    `UNUSED_VAR (int_amo_scalar_old_unused)
    `UNUSED_VAR (int_amo_old_sector)

    VX_l2_atomic_fp_alu u_atomic_fp_alu (
        .clk               (clk),
        .reset             (reset),
        .valid_in          (fp_amo_valid_in),
        .amo_op            (lat_amo_op_r),
        .dtype             (lat_dtype_r),
        .byte_offset       (lat_addr_r[5:0]),
        .mem_sector_in     (lat_rdata_r),
        .operand_sector_in (lat_wdata_r),
        .cmp_data_in       (lat_cmp_data_r),
        .valid_out         (fp_amo_valid_out),
        .new_sector_out    (fp_amo_new_sector),
        .old_sector_out    (fp_amo_old_sector),
        .scalar_old_out    (fp_amo_scalar_old_unused),
        .word_we_mask_out  (fp_amo_word_we)
    );
    `UNUSED_VAR (fp_amo_scalar_old_unused)
    `UNUSED_VAR (fp_amo_old_sector)

    assign amo_done_valid      = int_amo_valid_out || fp_amo_valid_out;
    assign amo_done_new_sector = fp_amo_valid_out ? fp_amo_new_sector : int_amo_new_sector;
    assign amo_done_word_we    = fp_amo_valid_out ? fp_amo_word_we    : int_amo_word_we;

    // -------------------------------------------------------------------------
    // Tag & Replacement Update Controls
    // -------------------------------------------------------------------------
    always_comb begin
        tag_upd_en    = 1'b0;
        tag_upd_set   = lat_set;
        tag_upd_way   = lat_way_r;
        tag_upd_valid = 1'b0;
        tag_upd_dirty = 1'b0;
        tag_upd_tag   = lat_tag;
        tag_upd_sm    = lat_sector_mask_r;
        tag_upd_mig   = lat_mig_part_r;

        repl_upd_en     = 1'b0;
        repl_upd_is_hit = 1'b0;
        repl_upd_set    = lat_set;
        repl_upd_way    = lat_way_r;

        if (state_r == DP_FILL_WRITE && arb_demand_ready) begin
            tag_upd_en      = 1'b1;
            tag_upd_valid   = 1'b1;
            tag_upd_dirty   = lat_is_write_r;
            repl_upd_en     = 1'b1;
            repl_upd_is_hit = 1'b0;
        end else if (state_r == DP_EVICT_RD && arb_wb_rd_ready) begin
            tag_upd_en    = 1'b1;
            tag_upd_valid = 1'b0;
            tag_upd_dirty = 1'b0;
        end else if (state_r == DP_DEMAND_RD && arb_demand_ready && lat_hit_r) begin
            repl_upd_en     = 1'b1;
            repl_upd_is_hit = 1'b1;
            if (lat_is_write_r) begin
                tag_upd_en    = 1'b1;
                tag_upd_valid = 1'b1;
                tag_upd_dirty = 1'b1;
            end
        end else if (state_r == DP_AMO_WB && arb_amo_wr_ready) begin
            tag_upd_en      = 1'b1;
            tag_upd_valid   = 1'b1;
            tag_upd_dirty   = 1'b1;
            repl_upd_en     = 1'b1;
            repl_upd_is_hit = 1'b1;
        end
    end

    // -------------------------------------------------------------------------
    // Main Sequential Control FSM & Response Generation
    // -------------------------------------------------------------------------
    assign cmd_ready = (state_r == DP_IDLE);

    always_ff @(posedge clk) begin
        if (reset) begin
            state_r             <= DP_IDLE;
            lat_is_write_r      <= 1'b0;
            lat_is_amo_r        <= 1'b0;
            lat_amo_op_r        <= L2_AMO_NONE;
            lat_dtype_r         <= L2_DTYPE_INT32;
            lat_txn_id_r        <= '0;
            lat_addr_r          <= '0;
            lat_sector_mask_r   <= 2'b00;
            lat_wdata_r         <= '0;
            lat_cmp_data_r      <= 64'd0;
            lat_mig_part_r      <= 3'd0;
            lat_way_r           <= '0;
            lat_hit_r           <= 1'b0;
            lat_dirty_r         <= 1'b0;
            lat_victim_valid_r  <= 1'b0;
            lat_victim_dirty_r  <= 1'b0;
            lat_victim_addr_r   <= '0;
            lat_victim_data_r   <= '0;
            lat_rdata_r         <= '0;
            lat_ecc_ce_r        <= 1'b0;
            lat_ecc_ue_r        <= 1'b0;
            lat_wb_snoop_hit_r  <= 1'b0;
            amo_new_sector_r    <= '0;
            amo_word_we_r       <= 8'h00;
            atomic_ops_r        <= 32'd0;
            demand_ecc_valid_r  <= 1'b0;
            demand_ecc_ce_r     <= 1'b0;
            demand_ecc_ue_r     <= 1'b0;
            demand_ecc_syn_r    <= 8'd0;
            demand_ecc_set_r    <= '0;
            demand_ecc_way_r    <= '0;
        end else begin
            demand_ecc_valid_r <= 1'b0;
            demand_ecc_ce_r    <= 1'b0;
            demand_ecc_ue_r    <= 1'b0;

            case (state_r)
                DP_IDLE: begin
                    if (cmd_valid) begin
                        lat_is_write_r      <= cmd_is_write;
                        lat_is_amo_r        <= cmd_is_amo;
                        lat_amo_op_r        <= cmd_amo_op;
                        lat_dtype_r         <= cmd_dtype;
                        lat_txn_id_r        <= cmd_txn_id;
                        lat_addr_r          <= cmd_addr;
                        lat_sector_mask_r   <= cmd_sector_mask;
                        lat_wdata_r         <= cmd_wdata;
                        lat_cmp_data_r      <= cmd_cmp_data;
                        lat_mig_part_r      <= cmd_mig_part_id;
                        lat_rdata_r         <= '0;
                        lat_victim_data_r   <= '0;
                        lat_ecc_ce_r        <= 1'b0;
                        lat_ecc_ue_r        <= tag_lookup_par_err;
                        lat_wb_snoop_hit_r  <= wb_snoop_hit;

                        if (cmd_is_fill) begin
                            logic [WAY_W-1:0] fill_way;
                            logic             fill_evict_victim;
                            fill_way          = cmd_way_override_en ? cmd_way_override[WAY_W-1:0] :
                                                (tag_lookup_hit ? tag_lookup_hit_way : repl_victim_way);
                            fill_evict_victim = !tag_lookup_hit && tag_victim_valid && tag_victim_dirty;
                            lat_way_r          <= fill_way;
                            lat_hit_r          <= tag_lookup_hit;
                            lat_dirty_r        <= cmd_is_write;
                            lat_victim_valid_r <= tag_lookup_hit ? 1'b0 : tag_victim_valid;
                            lat_victim_dirty_r <= tag_lookup_hit ? 1'b0 : tag_victim_dirty;
                            lat_victim_addr_r  <= {tag_victim_tag, cmd_set, 7'd0};
                            if (fill_evict_victim) begin
                                state_r <= DP_FILL_VICTIM_RD;
                            end else begin
                                state_r <= DP_FILL_WRITE;
                            end
                        end else if (cmd_is_evict) begin
                            logic [WAY_W-1:0] evict_way;
                            evict_way = tag_lookup_hit ? tag_lookup_hit_way :
                                        (cmd_way_override_en ? cmd_way_override[WAY_W-1:0] : repl_victim_way);
                            lat_way_r          <= evict_way;
                            lat_hit_r          <= tag_lookup_hit;
                            lat_dirty_r        <= tag_lookup_hit ? tag_lookup_hit_dirty : tag_victim_dirty;
                            lat_victim_valid_r <= tag_lookup_hit ? 1'b1 : tag_victim_valid;
                            lat_victim_dirty_r <= tag_lookup_hit ? tag_lookup_hit_dirty : tag_victim_dirty;
                            lat_victim_addr_r  <= tag_lookup_hit ? {cmd_addr[L2_PA_W-1:7], 7'd0}
                                                                 : {tag_victim_tag, cmd_set, 7'd0};
                            if (tag_lookup_hit || tag_victim_valid) begin
                                state_r <= DP_EVICT_RD;
                            end else begin
                                state_r <= DP_RSP_HOLD;
                            end
                        end else begin
                            // Normal read/write/AMO lookup
                            lat_way_r          <= tag_lookup_hit_way;
                            lat_hit_r          <= tag_lookup_hit || wb_snoop_hit;
                            lat_dirty_r        <= tag_lookup_hit ? tag_lookup_hit_dirty : wb_snoop_hit;
                            lat_victim_valid_r <= 1'b0;
                            lat_victim_dirty_r <= 1'b0;
                            lat_victim_addr_r  <= '0;
                            if (tag_lookup_hit) begin
                                state_r <= DP_DEMAND_RD;
                            end else if (wb_snoop_hit) begin
                                // Forward dirty line still waiting in WB buffer
                                lat_rdata_r <= wb_snoop_data;
                                if (cmd_is_amo) begin
                                    state_r <= DP_AMO_EXEC;
                                end else begin
                                    state_r <= DP_RSP_HOLD;
                                end
                            end else begin
                                state_r <= DP_RSP_HOLD;
                            end
                        end
                    end
                end

                DP_FILL_VICTIM_RD: begin
                    if (arb_wb_rd_ready) begin
                        state_r <= DP_FILL_VICTIM_WT;
                    end
                end

                DP_FILL_VICTIM_WT: begin
                    if (dec_valid_in) begin
                        lat_victim_data_r  <= dec_data_out;
                        lat_ecc_ce_r       <= lat_ecc_ce_r || dec_any_ce;
                        lat_ecc_ue_r       <= lat_ecc_ue_r || dec_any_ue;
                        demand_ecc_valid_r <= dec_any_ce || dec_any_ue;
                        demand_ecc_ce_r    <= dec_any_ce;
                        demand_ecc_ue_r    <= dec_any_ue;
                        demand_ecc_syn_r   <= dec_first_syn;
                        demand_ecc_set_r   <= lat_set;
                        demand_ecc_way_r   <= lat_way_r;
                        state_r            <= DP_FILL_WB_ENQ;
                    end
                end

                DP_FILL_WB_ENQ: begin
                    if (wb_enq_ready) begin
                        state_r <= DP_FILL_WRITE;
                    end
                end

                DP_FILL_WRITE: begin
                    if (arb_demand_ready) begin
                        state_r <= DP_FILL_WR_WT;
                    end
                end

                DP_FILL_WR_WT: begin
                    if (demand_bank_rsp_hit) begin
                        lat_rdata_r <= lat_wdata_r;
                        state_r     <= DP_RSP_HOLD;
                    end
                end

                DP_EVICT_RD: begin
                    if (arb_wb_rd_ready) begin
                        state_r <= DP_EVICT_WT;
                    end
                end

                DP_EVICT_WT: begin
                    if (dec_valid_in) begin
                        lat_victim_data_r  <= dec_data_out;
                        lat_rdata_r        <= dec_data_out;
                        lat_ecc_ce_r       <= lat_ecc_ce_r || dec_any_ce;
                        lat_ecc_ue_r       <= lat_ecc_ue_r || dec_any_ue;
                        demand_ecc_valid_r <= dec_any_ce || dec_any_ue;
                        demand_ecc_ce_r    <= dec_any_ce;
                        demand_ecc_ue_r    <= dec_any_ue;
                        demand_ecc_syn_r   <= dec_first_syn;
                        demand_ecc_set_r   <= lat_set;
                        demand_ecc_way_r   <= lat_way_r;
                        state_r            <= DP_RSP_HOLD;
                    end
                end

                DP_DEMAND_RD: begin
                    if (arb_demand_ready) begin
                        state_r <= DP_DEMAND_WT;
                    end
                end

                DP_DEMAND_WT: begin
                    if (demand_bank_rsp_hit) begin
                        if (lat_is_write_r) begin
                            lat_rdata_r <= lat_wdata_r;
                            lat_dirty_r <= 1'b1;
                            state_r     <= DP_RSP_HOLD;
                        end else begin
                            lat_rdata_r        <= dec_data_out;
                            lat_ecc_ce_r       <= lat_ecc_ce_r || dec_any_ce;
                            lat_ecc_ue_r       <= lat_ecc_ue_r || dec_any_ue;
                            demand_ecc_valid_r <= dec_any_ce || dec_any_ue;
                            demand_ecc_ce_r    <= dec_any_ce;
                            demand_ecc_ue_r    <= dec_any_ue;
                            demand_ecc_syn_r   <= dec_first_syn;
                            demand_ecc_set_r   <= lat_set;
                            demand_ecc_way_r   <= lat_way_r;
                            if (lat_is_amo_r) begin
                                state_r <= DP_AMO_EXEC;
                            end else begin
                                state_r <= DP_RSP_HOLD;
                            end
                        end
                    end
                end

                DP_AMO_EXEC: begin
                    state_r <= DP_AMO_WAIT;
                end

                DP_AMO_WAIT: begin
                    if (amo_done_valid) begin
                        amo_new_sector_r <= amo_done_new_sector;
                        amo_word_we_r    <= amo_done_word_we;
                        atomic_ops_r     <= atomic_ops_r + 32'd1;
                        if (lat_wb_snoop_hit_r) begin
                            // WB snoop hit case: return old value without writing stale bank slot
                            state_r <= DP_RSP_HOLD;
                        end else begin
                            state_r <= DP_AMO_WB;
                        end
                    end
                end

                DP_AMO_WB: begin
                    if (arb_amo_wr_ready) begin
                        state_r <= DP_AMO_WB_WT;
                    end
                end

                DP_AMO_WB_WT: begin
                    if (demand_bank_rsp_hit) begin
                        lat_dirty_r <= 1'b1;
                        state_r     <= DP_RSP_HOLD;
                    end
                end

                DP_RSP_HOLD: begin
                    if (rsp_ready) begin
                        state_r <= DP_IDLE;
                    end
                end

                default: begin
                    state_r <= DP_IDLE;
                end
            endcase
        end
    end

    // -------------------------------------------------------------------------
    // Output Assignments
    // -------------------------------------------------------------------------
    assign rsp_valid        = (state_r == DP_RSP_HOLD);
    assign rsp_txn_id       = lat_txn_id_r;
    assign rsp_hit          = lat_hit_r;
    assign rsp_dirty        = lat_dirty_r;
    assign rsp_way          = {{(4-WAY_W){1'b0}}, lat_way_r};
    assign rsp_rdata        = lat_rdata_r;
    assign rsp_victim_addr  = lat_victim_addr_r;
    assign rsp_victim_valid = lat_victim_valid_r;
    assign rsp_victim_dirty = lat_victim_dirty_r;
    assign rsp_victim_data  = lat_victim_data_r;
    assign rsp_ecc_ce       = lat_ecc_ce_r;
    assign rsp_ecc_ue       = lat_ecc_ue_r;
    assign atomic_ops_out   = atomic_ops_r;

endmodule
