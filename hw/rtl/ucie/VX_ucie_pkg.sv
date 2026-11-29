// SPDX-License-Identifier: Apache-2.0
`ifndef VX_UCIE_PKG_SV
`define VX_UCIE_PKG_SV

package VX_ucie_pkg;

    // -------------------------------------------------------------------------
    // UCIe 2.0 Die-to-Die Coherent Streaming Link Architectural Constants
    // -------------------------------------------------------------------------
    localparam int UCIE_DATA_RATE_GT      = 32;
    localparam int UCIE_LANES_PER_MODULE  = 64;
    localparam int UCIE_MODULES_PER_EDGE  = 40;
    localparam int UCIE_TOTAL_LANES_BIDIR = 2560;
    localparam int UCIE_INTERLEAVE_BYTES  = 256;
    localparam int UCIE_ROUNDTRIP_NS      = 12;

    // Flit & framing geometry (256B architectural UCIe flit = 4 x 512b slots)
    localparam int UCIE_FLIT_BYTES        = 256;
    localparam int UCIE_FLIT_BITS         = 2048;
    localparam int UCIE_SLOTS_PER_FLIT    = 4;
    localparam int UCIE_SLOT_BITS         = 512;
    localparam int UCIE_SUBFLIT_BITS      = 512;  // streaming FDI/RDI datapath width
    localparam int UCIE_HDR_BYTES         = 8;
    localparam int UCIE_CRC16_W           = 16;
    localparam int UCIE_CRC32_W           = 32;

    // Go-Back-N replay / retry & credit flow-control geometry
    localparam int UCIE_RETRY_ENTRIES     = 128;
    localparam int UCIE_SIM_RETRY_ENTRIES = 16;
    localparam int UCIE_SEQ_W             = 8;
    localparam int UCIE_CREDIT_VCS        = 4;
    localparam int UCIE_CREDIT_INIT       = 16;
    localparam int UCIE_CREDIT_CNT_W      = 5;
    localparam int UCIE_MAX_RETRIES       = 8;

    // Standard CRC-16-CCITT and CRC-32C (Castagnoli) polynomials (normal form)
    localparam logic [15:0] UCIE_CRC16_POLY = 16'h1021;
    localparam logic [31:0] UCIE_CRC32_POLY = 32'h1EDC_6F41;

    // -------------------------------------------------------------------------
    // UCIe 2.0 LTSSM, Protocol, Flit Slot & Link Event Enumerations
    // -------------------------------------------------------------------------
    typedef enum logic [3:0] {
        UCIE_LTSSM_RESET     = 4'd0,
        UCIE_LTSSM_SBINIT    = 4'd1,
        UCIE_LTSSM_MBINIT    = 4'd2,
        UCIE_LTSSM_MBTRAIN   = 4'd3,
        UCIE_LTSSM_LINKINIT  = 4'd4,
        UCIE_LTSSM_ACTIVE    = 4'd5,
        UCIE_LTSSM_L1        = 4'd6,
        UCIE_LTSSM_L2        = 4'd7,
        UCIE_LTSSM_RETRAIN   = 4'd8,
        UCIE_LTSSM_LINKERROR = 4'd9,
        UCIE_LTSSM_DISABLED  = 4'd10
    } ucie_ltssm_state_e;

    typedef enum logic [2:0] {
        UCIE_PROTO_NOP       = 3'd0,
        UCIE_PROTO_CXL_MEM   = 3'd1,
        UCIE_PROTO_CXL_CACHE = 3'd2,
        UCIE_PROTO_STREAM    = 3'd3,
        UCIE_PROTO_MGMT      = 3'd4
    } ucie_proto_e;

    typedef enum logic [2:0] {
        UCIE_SLOT_EMPTY   = 3'd0,
        UCIE_SLOT_COH_REQ = 3'd1,
        UCIE_SLOT_COH_SNP = 3'd2,
        UCIE_SLOT_COH_RSP = 3'd3,
        UCIE_SLOT_COH_DAT = 3'd4,
        UCIE_SLOT_CREDIT  = 3'd5,
        UCIE_SLOT_ACK_NAK = 3'd6
    } ucie_slot_type_e;

    typedef enum logic [2:0] {
        UCIE_SB_NOP         = 3'd0,
        UCIE_SB_CLK_REQ     = 3'd1,
        UCIE_SB_CLK_ACK     = 3'd2,
        UCIE_SB_PARAM_EXCH  = 3'd3,
        UCIE_SB_L1_ENTRY    = 3'd4,
        UCIE_SB_L2_ENTRY    = 3'd5,
        UCIE_SB_WAKE_REQ    = 3'd6,
        UCIE_SB_RETRAIN_REQ = 3'd7
    } ucie_sb_msg_e;

    typedef enum logic [1:0] {
        UCIE_FEC_NONE = 2'd0,
        UCIE_FEC_LITE = 2'd1,
        UCIE_FEC_FULL = 2'd2
    } ucie_fec_mode_e;

    // -------------------------------------------------------------------------
    // Packed FDI, RDI, 256B Flit Header, Replay, Sideband & Telemetry Structs
    // -------------------------------------------------------------------------
    typedef struct packed {
        logic                      valid;
        ucie_slot_type_e           slot_type;
        logic [1:0]                vc_id;
        logic                      src_die;
        logic                      dst_die;
        logic [7:0]                txn_id;
        logic [47:0]               addr;
        logic [4:0]                coh_op;
        logic                      poison;
        logic [UCIE_SLOT_BITS-1:0] payload;
    } ucie_fdi_flit_t;

    typedef struct packed {
        logic                         valid;
        logic                         is_idle;
        logic                         is_ack;
        logic                         is_nak;
        logic [UCIE_SEQ_W-1:0]        seq_num;
        logic [UCIE_SEQ_W-1:0]        ack_seq;
        logic [UCIE_CREDIT_VCS-1:0][3:0] credit_ret;
        logic [UCIE_SUBFLIT_BITS-1:0] data_chunk;
        logic [1:0]                   chunk_idx;
        logic                         sop;
        logic                         eop;
        logic [UCIE_CRC16_W-1:0]      crc16;
        logic [UCIE_CRC32_W-1:0]      crc32;
    } ucie_rdi_flit_t;

    typedef struct packed {
        ucie_proto_e                         proto;
        logic [UCIE_SEQ_W-1:0]               seq_num;
        logic [UCIE_SEQ_W-1:0]               ack_seq;
        logic                                ack_valid;
        logic                                nak_valid;
        logic [UCIE_SLOTS_PER_FLIT-1:0]      slot_valid_mask;
        logic [UCIE_SLOTS_PER_FLIT-1:0][2:0] slot_types;
        logic [UCIE_CREDIT_VCS-1:0][3:0]     credit_return;
        logic [UCIE_CRC16_W-1:0]             hdr_crc16;
    } ucie_flit_256b_hdr_t;

    typedef struct packed {
        logic                                              valid;
        ucie_flit_256b_hdr_t                               hdr;
        logic [UCIE_SLOTS_PER_FLIT-1:0][UCIE_SLOT_BITS-1:0] slots;
        logic [UCIE_CRC32_W-1:0]                           trailer_crc32;
    } ucie_flit_256b_t;

    typedef struct packed {
        logic           valid;
        ucie_sb_msg_e   msg;
        logic [15:0]    param_data;
        logic [3:0]     lane_mask;
        ucie_fec_mode_e fec_mode;
    } ucie_sb_pkt_t;

    typedef struct packed {
        ucie_ltssm_state_e     ltssm_state;
        logic                  link_up;
        logic                  retrain_active;
        logic                  replay_active;
        logic                  crc_err_latched;
        logic                  fatal_link_err;
        logic [UCIE_SEQ_W-1:0] tx_next_seq;
        logic [UCIE_SEQ_W-1:0] tx_ack_seq;
        logic [UCIE_SEQ_W-1:0] rx_exp_seq;
        logic [7:0]            retry_occupancy;
    } ucie_link_status_t;

    typedef struct packed {
        logic [31:0] flits_tx;
        logic [31:0] flits_rx;
        logic [31:0] crc_errors;
        logic [31:0] nak_sent;
        logic [31:0] nak_recv;
        logic [31:0] replay_events;
        logic [31:0] retrain_events;
        logic [31:0] credit_stalls;
        logic [31:0] remote_fwd_reqs;
    } ucie_perf_cnt_t;

    // -------------------------------------------------------------------------
    // CRC-16, CRC-32C, Sequence & Dual-Die Address Interleave Helpers
    // -------------------------------------------------------------------------
    function automatic logic [UCIE_CRC16_W-1:0] ucie_crc16_step(
        input logic [UCIE_CRC16_W-1:0] crc_in,
        input logic [7:0]              byte_in
    );
        logic [UCIE_CRC16_W-1:0] c;
        c = crc_in ^ {byte_in, 8'h00};
        for (int b = 0; b < 8; ++b) begin
            if (c[15]) begin
                c = {c[14:0], 1'b0} ^ UCIE_CRC16_POLY;
            end else begin
                c = {c[14:0], 1'b0};
            end
        end
        return c;
    endfunction

    function automatic logic [UCIE_CRC16_W-1:0] ucie_crc16_64b(
        input logic [63:0] data64
    );
        logic [UCIE_CRC16_W-1:0] c;
        c = 16'hFFFF;
        for (int idx = 7; idx >= 0; --idx) begin
            c = ucie_crc16_step(c, data64[idx*8 +: 8]);
        end
        return c;
    endfunction

    function automatic logic [UCIE_CRC32_W-1:0] ucie_crc32_step(
        input logic [UCIE_CRC32_W-1:0] crc_in,
        input logic [7:0]              byte_in
    );
        logic [UCIE_CRC32_W-1:0] c;
        c = crc_in ^ {byte_in, 24'h00_0000};
        for (int b = 0; b < 8; ++b) begin
            if (c[31]) begin
                c = {c[30:0], 1'b0} ^ UCIE_CRC32_POLY;
            end else begin
                c = {c[30:0], 1'b0};
            end
        end
        return c;
    endfunction

    function automatic logic [UCIE_CRC32_W-1:0] ucie_crc32_64b(
        input logic [63:0] data64
    );
        logic [UCIE_CRC32_W-1:0] c;
        c = 32'hFFFF_FFFF;
        for (int idx = 7; idx >= 0; --idx) begin
            c = ucie_crc32_step(c, data64[idx*8 +: 8]);
        end
        return c ^ 32'hFFFF_FFFF;
    endfunction

    function automatic logic [UCIE_CRC32_W-1:0] ucie_crc32_512b(
        input logic [511:0] data512
    );
        logic [UCIE_CRC32_W-1:0] c;
        c = 32'hFFFF_FFFF;
        for (int idx = 63; idx >= 0; --idx) begin
            c = ucie_crc32_step(c, data512[idx*8 +: 8]);
        end
        return c ^ 32'hFFFF_FFFF;
    endfunction

    function automatic logic ucie_seq_in_ack_window(
        input logic [UCIE_SEQ_W-1:0] ack_seq,
        input logic [UCIE_SEQ_W-1:0] cand_seq,
        input logic [UCIE_SEQ_W-1:0] head_seq
    );
        logic [UCIE_SEQ_W-1:0] span_head;
        logic [UCIE_SEQ_W-1:0] span_cand;
        span_head = head_seq - ack_seq;
        span_cand = cand_seq - ack_seq;
        return (span_cand < span_head);
    endfunction

    function automatic logic ucie_dual_die_home(
        input logic [47:0] phys_addr,
        input logic        dual_die_en
    );
        logic [39:0] granule;
        logic        unused_zero;
        granule     = phys_addr[47:8];
        unused_zero = &{1'b0, phys_addr[7:0], granule[39:13], granule[11:7], granule[5:1]};
        return dual_die_en ? (unused_zero ? 1'b0 : (granule[0] ^ granule[6] ^ granule[12])) : 1'b0;
    endfunction

    function automatic logic ucie_ltssm_is_operational(
        input ucie_ltssm_state_e st
    );
        return (st == UCIE_LTSSM_ACTIVE) || (st == UCIE_LTSSM_L1) || (st == UCIE_LTSSM_L2);
    endfunction

    function automatic logic ucie_arch_params_valid();
        return (UCIE_DATA_RATE_GT == 32) &&
               (UCIE_LANES_PER_MODULE == 64) &&
               (UCIE_MODULES_PER_EDGE == 40) &&
               (UCIE_TOTAL_LANES_BIDIR == 2560) &&
               (UCIE_INTERLEAVE_BYTES == 256) &&
               (UCIE_ROUNDTRIP_NS == 12) &&
               (UCIE_FLIT_BYTES == 256) &&
               (UCIE_FLIT_BITS == 2048) &&
               (UCIE_HDR_BYTES == 8) &&
               (UCIE_RETRY_ENTRIES == 128) &&
               (UCIE_SIM_RETRY_ENTRIES == 16) &&
               (UCIE_CREDIT_VCS == 4) &&
               (UCIE_CREDIT_INIT == 16) &&
               (UCIE_CREDIT_CNT_W == 5) &&
               (UCIE_MAX_RETRIES == 8);
    endfunction

endpackage

`endif // VX_UCIE_PKG_SV
