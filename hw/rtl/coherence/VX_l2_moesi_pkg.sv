// SPDX-License-Identifier: Apache-2.0
`ifndef VX_L2_MOESI_PKG_SV
`define VX_L2_MOESI_PKG_SV

package VX_l2_moesi_pkg;

    // -------------------------------------------------------------------------
    // Distributed L2/SLC & MOESI Directory Architectural Constants
    // -------------------------------------------------------------------------
    localparam int L2_ARCH_SLICES_PER_DIE  = 8;
    localparam int L2_ARCH_SLICE_BYTES     = 16 * 1024 * 1024;  // 16 MiB/slice
    localparam int L2_ARCH_TOTAL_BYTES     = 128 * 1024 * 1024; // 128 MiB/die
    localparam int L2_ARCH_WAYS            = 16;
    localparam int L2_ARCH_BANKS_PER_SLICE = 8;
    localparam int L2_ARCH_SF_ENTRIES      = 65536;
    localparam int L2_ARCH_SF_WAYS         = 16;

    // Cache line & interleave geometry
    localparam int L2_LINE_BYTES           = 128;
    localparam int L2_SECTOR_BYTES         = 64;
    localparam int L2_SECTORS_PER_LINE     = 2;
    localparam int L2_LINE_BITS            = L2_LINE_BYTES * 8;   // 1024b
    localparam int L2_SECTOR_BITS          = L2_SECTOR_BYTES * 8; // 512b
    localparam int L2_INTERLEAVE_BYTES     = 256;
    localparam int L2_PA_W                 = 48;
    localparam int L2_MAX_NODES            = 16;                  // up to dual-die
    localparam int L2_MAX_SHARERS          = 16;

    // Compact simulation/formal defaults (overridable via module parameters)
    localparam int L2_SIM_SETS             = 64;
    localparam int L2_SIM_WAYS             = 4;
    localparam int L2_SIM_BANKS            = 4;
    localparam int L2_SIM_MSHR_DEPTH       = 8;
    localparam int L2_SIM_WB_DEPTH         = 4;
    localparam int L2_SIM_SF_SETS          = 64;
    localparam int L2_SIM_SF_WAYS          = 4;

    localparam int L2_DATA_WORD_W          = 64;
    localparam int L2_ECC_PARITY_W         = 8;
    localparam int L2_ECC_CODE_W           = 72; // Hsiao(72,64) SECDED

    localparam int L2_TXN_ID_W             = 8;
    localparam int L2_NODE_ID_W            = 5;
    localparam int L2_SLICE_ID_W           = 3;

    localparam logic [7:0][63:0] L2_HSIAO_P_MATRIX = '{
        64'h48ED_348D_221A_4420,
        64'hA4DA_AA4A_9115_2210,
        64'h92B6_5926_488C_9108,
        64'h7171_C711_C443_8884,
        64'h0F0F_C0F0_3C20_7842,
        64'hFF00_3FF0_03E0_07C1,
        64'hFF00_000F_FFE0_003F,
        64'hFF00_0000_001F_FFFF
    };

    // -------------------------------------------------------------------------
    // MOESI Stable & Transient States
    // -------------------------------------------------------------------------
    typedef enum logic [2:0] {
        MOESI_I = 3'd0,
        MOESI_S = 3'd1,
        MOESI_E = 3'd2,
        MOESI_O = 3'd3,
        MOESI_M = 3'd4
    } moesi_stable_e;

    typedef enum logic [4:0] {
        DIR_ST_I       = 5'd0,
        DIR_ST_S       = 5'd1,
        DIR_ST_E       = 5'd2,
        DIR_ST_O       = 5'd3,
        DIR_ST_M       = 5'd4,
        DIR_ST_IS_D    = 5'd5,   // Invalid -> Shared awaiting mem/owner data
        DIR_ST_IE_D    = 5'd6,   // Invalid -> Exclusive awaiting mem data
        DIR_ST_IM_AD   = 5'd7,   // Invalid -> Modified awaiting acks + data
        DIR_ST_IM_A    = 5'd8,   // Invalid -> Modified awaiting inv acks
        DIR_ST_IM_D    = 5'd9,   // Invalid -> Modified awaiting data
        DIR_ST_SM_AD   = 5'd10,  // Shared -> Modified awaiting inv acks + data
        DIR_ST_SM_A    = 5'd11,  // Shared -> Modified awaiting inv acks
        DIR_ST_OM_A    = 5'd12,  // Owned -> Modified awaiting inv acks
        DIR_ST_EM_A    = 5'd13,  // Exclusive -> Modified awaiting owner ack
        DIR_ST_MI_A    = 5'd14,  // Modified -> Invalid (eviction/flush WB)
        DIR_ST_OI_A    = 5'd15,  // Owned -> Invalid (eviction/inv WB)
        DIR_ST_EI_A    = 5'd16,  // Exclusive -> Invalid (eviction probe)
        DIR_ST_SI_A    = 5'd17,  // Shared -> Invalid (capacity eviction)
        DIR_ST_MO_A    = 5'd18,  // Modified -> Owned on remote GetS
        DIR_ST_MS_A    = 5'd19,  // Modified -> Shared on downgrade WB
        DIR_ST_II_A    = 5'd20,  // Race cleanup awaiting ack before Invalid
        DIR_ST_POISON  = 5'd21   // Uncorrectable ECC poison containment
    } moesi_dir_state_e;

    // -------------------------------------------------------------------------
    // Coherence Request, Snoop, Response, Atomic & Tensor Reduction Opcodes
    // -------------------------------------------------------------------------
    typedef enum logic [4:0] {
        COH_REQ_NONE       = 5'd0,
        COH_REQ_GETS       = 5'd1,
        COH_REQ_GETM       = 5'd2,
        COH_REQ_UPGRADE    = 5'd3,
        COH_REQ_PUTS       = 5'd4,
        COH_REQ_PUTE       = 5'd5,
        COH_REQ_PUTO       = 5'd6,
        COH_REQ_PUTM       = 5'd7,
        COH_REQ_ATOMIC     = 5'd8,
        COH_REQ_TENSOR_RED = 5'd9,
        COH_REQ_FLUSH_INV  = 5'd10,
        COH_REQ_D2D_FWD    = 5'd11
    } coh_req_op_e;

    typedef enum logic [3:0] {
        COH_SNP_NONE      = 4'd0,
        COH_SNP_SHARED    = 4'd1,  // Probe shared read (M->O/S, E->S)
        COH_SNP_UNIQUE    = 4'd2,  // Probe exclusive/invalidate
        COH_SNP_CLEAN_INV = 4'd3,  // Flush dirty & invalidate
        COH_SNP_MAKE_INV  = 4'd4,  // Invalidate sharer
        COH_SNP_BACK_INV  = 4'd5   // Directory/SF capacity back-invalidation
    } coh_snp_op_e;

    typedef enum logic [3:0] {
        COH_RSP_NONE      = 4'd0,
        COH_RSP_DATA_S    = 4'd1,
        COH_RSP_DATA_E    = 4'd2,
        COH_RSP_DATA_O    = 4'd3,
        COH_RSP_DATA_M    = 4'd4,
        COH_RSP_ACK       = 4'd5,
        COH_RSP_NACK      = 4'd6,
        COH_RSP_SNP_HIT_M = 4'd7,
        COH_RSP_SNP_HIT_O = 4'd8,
        COH_RSP_SNP_HIT_S = 4'd9,
        COH_RSP_SNP_MISS  = 4'd10,
        COH_RSP_WB_ACK    = 4'd11,
        COH_RSP_ERR       = 4'd12
    } coh_rsp_op_e;

    typedef enum logic [3:0] {
        L2_AMO_NONE = 4'd0,
        L2_AMO_ADD  = 4'd1,
        L2_AMO_MIN  = 4'd2,
        L2_AMO_MAX  = 4'd3,
        L2_AMO_AND  = 4'd4,
        L2_AMO_OR   = 4'd5,
        L2_AMO_XOR  = 4'd6,
        L2_AMO_SWAP = 4'd7,
        L2_AMO_CAS  = 4'd8,
        L2_AMO_RED  = 4'd9
    } l2_amo_op_e;

    typedef enum logic [2:0] {
        L2_DTYPE_INT32 = 3'd0,
        L2_DTYPE_INT64 = 3'd1,
        L2_DTYPE_FP32  = 3'd2,
        L2_DTYPE_FP16  = 3'd3,
        L2_DTYPE_BF16  = 3'd4
    } l2_dtype_e;

    typedef enum logic [1:0] {
        L2_REPL_SRRIP = 2'd0,
        L2_REPL_PLRU  = 2'd1
    } l2_repl_policy_e;

    // -------------------------------------------------------------------------
    // Packed Coherence, Directory, MSHR, Atomic, ECC & Telemetry Structs
    // -------------------------------------------------------------------------
    typedef struct packed {
        logic                      valid;
        logic [L2_TXN_ID_W-1:0]    txn_id;
        logic [L2_NODE_ID_W-1:0]   src_node;
        logic                      src_die;
        coh_req_op_e               op;
        l2_amo_op_e                amo_op;
        l2_dtype_e                 dtype;
        logic [L2_PA_W-1:0]        addr;
        logic [1:0]                sector_mask;
        logic [L2_SECTOR_BITS-1:0] wdata;
        logic [63:0]               cmp_data;
        logic [2:0]                mig_part_id;
        logic [1:0]                qos;
        logic                      poison;
    } l2_coh_req_t;

    typedef struct packed {
        logic                      valid;
        logic [L2_TXN_ID_W-1:0]    txn_id;
        logic [L2_NODE_ID_W-1:0]   tgt_node;
        logic [L2_MAX_SHARERS-1:0] tgt_mask;
        coh_snp_op_e               snp_op;
        logic [L2_PA_W-1:0]        addr;
        logic                      need_data;
    } l2_coh_snp_t;

    typedef struct packed {
        logic                      valid;
        logic [L2_TXN_ID_W-1:0]    txn_id;
        logic [L2_NODE_ID_W-1:0]   src_node;
        logic [L2_NODE_ID_W-1:0]   dst_node;
        coh_rsp_op_e               rsp_op;
        moesi_stable_e             grant_state;
        logic [L2_PA_W-1:0]        addr;
        logic [L2_SECTOR_BITS-1:0] data;
        logic [1:0]                sector_mask;
        logic                      dirty;
        logic                      ecc_ce;
        logic                      ecc_ue;
        logic                      poison;
    } l2_coh_rsp_t;

    typedef struct packed {
        logic                      valid;
        moesi_dir_state_e          state;
        logic [L2_PA_W-8:0]        line_tag;    // addr[47:7] (128B line)
        logic [L2_NODE_ID_W-1:0]   owner_node;
        logic [L2_MAX_SHARERS-1:0] sharer_vec;
        logic                      dirty_in_llc;
        logic                      sf_tracked;
        logic [1:0]                rrpv;        // SRRIP re-reference prediction value
        logic                      poison;
    } l2_dir_entry_t;

    typedef struct packed {
        logic                      valid;
        logic [L2_TXN_ID_W-1:0]    txn_id;
        coh_req_op_e               orig_op;
        moesi_dir_state_e          pend_state;
        logic [L2_PA_W-1:0]        addr;
        logic [L2_NODE_ID_W-1:0]   req_node;
        logic [L2_MAX_SHARERS-1:0] ack_pend_vec;
        logic                      data_pend;
        logic                      mem_pend;
        logic                      wb_pend;
        logic                      race_nack;
        logic [7:0]                age_cnt;
    } l2_mshr_entry_t;

    typedef struct packed {
        logic        ce_detected;
        logic        ue_detected;
        logic [7:0]  last_syndrome;
        logic [15:0] last_set;
        logic [3:0]  last_way;
        logic [31:0] ce_total;
        logic [31:0] ue_total;
        logic [31:0] scrub_cycles;
    } l2_ecc_status_t;

    typedef struct packed {
        logic [31:0] req_count;
        logic [31:0] hit_count;
        logic [31:0] miss_count;
        logic [31:0] snoop_sent;
        logic [31:0] snoop_hits;
        logic [31:0] wb_count;
        logic [31:0] atomic_ops;
        logic [31:0] tensor_red_ops;
        logic [31:0] mshr_stalls;
        logic [31:0] ecc_ce_count;
        logic [31:0] ecc_ue_count;
    } l2_perf_cnt_t;

    // -------------------------------------------------------------------------
    // Home-Node Address Hash, MOESI State & SECDED Helpers
    // -------------------------------------------------------------------------
    // Matches b2_arch_spec.py compute_home_node(phys_addr, num_dies, slices_per_die=8):
    //   256 B interleave granule => granule = addr >> 8
    //   die_id   = (granule ^ (granule >> 6) ^ (granule >> 12)) & (num_dies - 1)
    //   slice_id = ((granule >> shift) ^ (granule >> (shift+4)) ^ (granule >> (shift+9))) & 7
    function automatic logic l2_hash_die_id(
        input logic [L2_PA_W-1:0] phys_addr,
        input logic               dual_die_en
    );
        logic [L2_PA_W-9:0] granule;
        logic               folded;
        logic               unused_zero;
        granule     = phys_addr[L2_PA_W-1:8];
        unused_zero = &{1'b0, phys_addr[7:0], granule[39:13], granule[11:7], granule[5:1]};
        folded      = granule[0] ^ granule[6] ^ granule[12];
        return dual_die_en ? (unused_zero ? 1'b0 : folded) : 1'b0;
    endfunction

    function automatic logic [L2_SLICE_ID_W-1:0] l2_hash_slice_id(
        input logic [L2_PA_W-1:0] phys_addr,
        input logic               dual_die_en
    );
        logic [L2_PA_W-9:0] granule;
        logic [L2_PA_W-9:0] g_shifted;
        logic [2:0]         s_raw;
        logic               unused_zero;
        granule     = phys_addr[L2_PA_W-1:8];
        g_shifted   = dual_die_en ? (granule >> 1) : granule;
        unused_zero = &{1'b0, phys_addr[7:0], g_shifted[39:12], g_shifted[8:7], g_shifted[3]};
        s_raw       = g_shifted[2:0] ^ g_shifted[6:4] ^ g_shifted[11:9];
        return unused_zero ? 3'd0 : s_raw;
    endfunction

    function automatic logic [5:0] l2_hash_hbm_pc(
        input logic [L2_PA_W-1:0] phys_addr,
        input logic               dual_die_en
    );
        logic [2:0] slice_id;
        slice_id = l2_hash_slice_id(phys_addr, dual_die_en);
        return {slice_id, phys_addr[13:11]};
    endfunction

    function automatic logic l2_state_is_stable(
        input moesi_dir_state_e st
    );
        return (st == DIR_ST_I) || (st == DIR_ST_S) || (st == DIR_ST_E) ||
               (st == DIR_ST_O) || (st == DIR_ST_M);
    endfunction

    function automatic logic l2_state_has_owner(
        input moesi_dir_state_e st
    );
        return (st == DIR_ST_E) || (st == DIR_ST_O) || (st == DIR_ST_M);
    endfunction

    function automatic logic l2_state_is_dirty_owner(
        input moesi_dir_state_e st
    );
        return (st == DIR_ST_O) || (st == DIR_ST_M);
    endfunction

    function automatic logic [L2_ECC_PARITY_W-1:0] l2_ecc_parity(
        input logic [L2_DATA_WORD_W-1:0] data
    );
        logic [L2_ECC_PARITY_W-1:0] par;
        for (int p = 0; p < L2_ECC_PARITY_W; ++p) begin
            par[p] = ^(data & L2_HSIAO_P_MATRIX[p]);
        end
        return par;
    endfunction

    function automatic logic [L2_ECC_CODE_W-1:0] l2_ecc_encode(
        input logic [L2_DATA_WORD_W-1:0] data
    );
        return {l2_ecc_parity(data), data};
    endfunction

    function automatic logic [L2_ECC_PARITY_W-1:0] l2_ecc_syndrome(
        input logic [L2_ECC_CODE_W-1:0] cw
    );
        return cw[L2_ECC_CODE_W-1:L2_DATA_WORD_W] ^ l2_ecc_parity(cw[L2_DATA_WORD_W-1:0]);
    endfunction

    function automatic logic l2_arch_params_valid();
        return (L2_ARCH_SLICES_PER_DIE == 8) &&
               (L2_ARCH_TOTAL_BYTES == (L2_ARCH_SLICES_PER_DIE * L2_ARCH_SLICE_BYTES)) &&
               (L2_ARCH_WAYS == 16) &&
               (L2_ARCH_BANKS_PER_SLICE == 8) &&
               (L2_ARCH_SF_ENTRIES == 65536) &&
               (L2_ARCH_SF_WAYS == 16) &&
               (L2_LINE_BYTES == 128) &&
               (L2_SECTOR_BYTES == 64) &&
               (L2_SECTORS_PER_LINE == 2) &&
               (L2_LINE_BITS == 1024) &&
               (L2_INTERLEAVE_BYTES == 256) &&
               (L2_MAX_NODES == 16) &&
               (L2_SIM_SETS == 64) &&
               (L2_SIM_WAYS == 4) &&
               (L2_SIM_BANKS == 4) &&
               (L2_SIM_MSHR_DEPTH == 8) &&
               (L2_SIM_WB_DEPTH == 4) &&
               (L2_SIM_SF_SETS == 64) &&
               (L2_SIM_SF_WAYS == 4);
    endfunction

endpackage

`endif // VX_L2_MOESI_PKG_SV
