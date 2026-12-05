// SPDX-License-Identifier: Apache-2.0
#ifndef P2_GOLDEN_REF_H
#define P2_GOLDEN_REF_H

#include <array>
#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <vector>

namespace p2_ref {

// -----------------------------------------------------------------------------
// Architectural Constants (mirroring VX_noc_pkg, VX_l2_moesi_pkg, VX_ucie_pkg)
// -----------------------------------------------------------------------------
constexpr int NOC_ARCH_MESH_X    = 2;
constexpr int NOC_ARCH_MESH_Y    = 4;
constexpr int NOC_MAX_NODES      = 16;
constexpr int NOC_NUM_VNS        = 4;
constexpr int NOC_NUM_VCS        = 5;
constexpr int NOC_NUM_PORTS      = 5;
constexpr int NOC_CREDIT_DEPTH   = 16;
constexpr int NOC_FLIT_BYTES     = 64;

constexpr int L2_LINE_BYTES      = 128;
constexpr int L2_SECTOR_BYTES    = 64;
constexpr int L2_SECTORS_PER_LINE= 2;
constexpr int L2_INTERLEAVE_BYTES= 256;
constexpr int L2_MAX_NODES       = 16;

constexpr int UCIE_FLIT_BYTES    = 256;
constexpr int UCIE_SLOTS_PER_FLIT= 4;
constexpr int UCIE_SLOT_BYTES    = 64;
constexpr int UCIE_SEQ_W         = 8;
constexpr int UCIE_CREDIT_VCS    = 4;
constexpr int UCIE_CREDIT_INIT   = 16;
constexpr int UCIE_MAX_RETRIES   = 8;

constexpr uint16_t UCIE_CRC16_POLY = 0x1021U;
constexpr uint32_t UCIE_CRC32_POLY = 0x1EDC6F41U;
constexpr uint8_t  RS_GF_PRIM_POLY = 0x1DU;

extern const std::array<uint64_t, 8> HSIAO_P_MATRIX;

// -----------------------------------------------------------------------------
// Enumerations
// -----------------------------------------------------------------------------
enum class NocVn : uint8_t {
    VN_REQ = 0,
    VN_SNP = 1,
    VN_RSP = 2,
    VN_DAT = 3,
    VN_ESC = 4
};

enum class NocPort : uint8_t {
    PORT_NORTH = 0,
    PORT_EAST  = 1,
    PORT_SOUTH = 2,
    PORT_WEST  = 3,
    PORT_LOCAL = 4
};

enum class NocQos : uint8_t {
    QOS_LOW      = 0,
    QOS_NORMAL   = 1,
    QOS_HIGH     = 2,
    QOS_CRITICAL = 3
};

enum class NocFlitType : uint8_t {
    FLIT_HEAD      = 0,
    FLIT_BODY      = 1,
    FLIT_TAIL      = 2,
    FLIT_HEAD_TAIL = 3
};

enum class NocRouteMode : uint8_t {
    ROUTE_XY       = 0,
    ROUTE_YX_ESC   = 1,
    ROUTE_MCAST_XY = 2
};

enum class MoesiStable : uint8_t {
    MOESI_I = 0,
    MOESI_S = 1,
    MOESI_E = 2,
    MOESI_O = 3,
    MOESI_M = 4
};

enum class CohReqOp : uint8_t {
    COH_REQ_NONE       = 0,
    COH_REQ_GETS       = 1,
    COH_REQ_GETM       = 2,
    COH_REQ_UPGRADE    = 3,
    COH_REQ_PUTS       = 4,
    COH_REQ_PUTE       = 5,
    COH_REQ_PUTO       = 6,
    COH_REQ_PUTM       = 7,
    COH_REQ_ATOMIC     = 8,
    COH_REQ_TENSOR_RED = 9,
    COH_REQ_FLUSH_INV  = 10,
    COH_REQ_D2D_FWD    = 11
};

enum class CohSnpOp : uint8_t {
    COH_SNP_NONE      = 0,
    COH_SNP_SHARED    = 1,
    COH_SNP_UNIQUE    = 2,
    COH_SNP_CLEAN_INV = 3,
    COH_SNP_MAKE_INV  = 4,
    COH_SNP_BACK_INV  = 5
};

enum class CohRspOp : uint8_t {
    COH_RSP_NONE      = 0,
    COH_RSP_DATA_S    = 1,
    COH_RSP_DATA_E    = 2,
    COH_RSP_DATA_O    = 3,
    COH_RSP_DATA_M    = 4,
    COH_RSP_ACK       = 5,
    COH_RSP_NACK      = 6,
    COH_RSP_SNP_HIT_M = 7,
    COH_RSP_SNP_HIT_O = 8,
    COH_RSP_SNP_HIT_S = 9,
    COH_RSP_SNP_MISS  = 10,
    COH_RSP_WB_ACK    = 11,
    COH_RSP_ERR       = 12
};

enum class L2AmoOp : uint8_t {
    L2_AMO_NONE = 0,
    L2_AMO_ADD  = 1,
    L2_AMO_MIN  = 2,
    L2_AMO_MAX  = 3,
    L2_AMO_AND  = 4,
    L2_AMO_OR   = 5,
    L2_AMO_XOR  = 6,
    L2_AMO_SWAP = 7,
    L2_AMO_CAS  = 8,
    L2_AMO_RED  = 9
};

enum class L2Dtype : uint8_t {
    L2_DTYPE_INT32 = 0,
    L2_DTYPE_INT64 = 1,
    L2_DTYPE_FP32  = 2,
    L2_DTYPE_FP16  = 3,
    L2_DTYPE_BF16  = 4
};

enum class L2ReplPolicy : uint8_t {
    L2_REPL_SRRIP = 0,
    L2_REPL_PLRU  = 1
};

enum class UcieLtssmState : uint8_t {
    UCIE_LTSSM_RESET     = 0,
    UCIE_LTSSM_SBINIT    = 1,
    UCIE_LTSSM_MBINIT    = 2,
    UCIE_LTSSM_MBTRAIN   = 3,
    UCIE_LTSSM_LINKINIT  = 4,
    UCIE_LTSSM_ACTIVE    = 5,
    UCIE_LTSSM_L1        = 6,
    UCIE_LTSSM_L2        = 7,
    UCIE_LTSSM_RETRAIN   = 8,
    UCIE_LTSSM_LINKERROR = 9,
    UCIE_LTSSM_DISABLED  = 10
};

enum class UcieProto : uint8_t {
    UCIE_PROTO_NOP       = 0,
    UCIE_PROTO_CXL_MEM   = 1,
    UCIE_PROTO_CXL_CACHE = 2,
    UCIE_PROTO_STREAM    = 3,
    UCIE_PROTO_MGMT      = 4
};

enum class UcieSlotType : uint8_t {
    UCIE_SLOT_EMPTY   = 0,
    UCIE_SLOT_COH_REQ = 1,
    UCIE_SLOT_COH_SNP = 2,
    UCIE_SLOT_COH_RSP = 3,
    UCIE_SLOT_COH_DAT = 4,
    UCIE_SLOT_CREDIT  = 5,
    UCIE_SLOT_ACK_NAK = 6
};

enum class UcieSbMsg : uint8_t {
    UCIE_SB_NOP         = 0,
    UCIE_SB_CLK_REQ     = 1,
    UCIE_SB_CLK_ACK     = 2,
    UCIE_SB_PARAM_EXCH  = 3,
    UCIE_SB_L1_ENTRY    = 4,
    UCIE_SB_L2_ENTRY    = 5,
    UCIE_SB_WAKE_REQ    = 6,
    UCIE_SB_RETRAIN_REQ = 7
};

enum class UcieFecMode : uint8_t {
    UCIE_FEC_NONE = 0,
    UCIE_FEC_LITE = 1,
    UCIE_FEC_FULL = 2
};

// -----------------------------------------------------------------------------
// Structured Data Types
// -----------------------------------------------------------------------------
struct NocCoord {
    uint8_t x = 0;
    uint8_t y = 0;
    bool operator==(const NocCoord& o) const { return x == o.x && y == o.y; }
};

struct NocFlitHdr {
    NocFlitType  flit_type  = NocFlitType::FLIT_HEAD_TAIL;
    NocVn        vn         = NocVn::VN_REQ;
    NocQos       qos        = NocQos::QOS_NORMAL;
    NocRouteMode route_mode = NocRouteMode::ROUTE_XY;
    uint8_t      die_id     = 0;
    NocCoord     src        = {};
    NocCoord     dst        = {};
    uint8_t      pkt_id     = 0;
    uint8_t      seq_num    = 0;
    bool         mcast_en   = false;
    uint16_t     mcast_mask = 0;
    uint8_t      coh_op     = 0;
    bool         poison     = false;
    uint8_t      hdr_ecc    = 0;
};

using Sector512 = std::array<uint64_t, 8>;

struct NocFlit {
    bool       valid    = false;
    NocFlitHdr hdr      = {};
    Sector512  payload  = {};
    uint8_t    data_ecc = 0;
};

struct CohReq {
    bool      valid       = false;
    uint8_t   txn_id      = 0;
    uint8_t   src_node    = 0;
    uint8_t   src_die     = 0;
    CohReqOp  op          = CohReqOp::COH_REQ_NONE;
    L2AmoOp   amo_op      = L2AmoOp::L2_AMO_NONE;
    L2Dtype   dtype       = L2Dtype::L2_DTYPE_INT32;
    uint64_t  addr        = 0;
    uint8_t   sector_mask = 3;
    Sector512 wdata       = {};
    uint64_t  cmp_data    = 0;
    uint8_t   mig_part_id = 0;
    uint8_t   qos         = 1;
    bool      poison      = false;
};

struct CohSnp {
    bool     valid     = false;
    uint8_t  txn_id    = 0;
    uint8_t  tgt_node  = 0;
    uint16_t tgt_mask  = 0;
    CohSnpOp snp_op    = CohSnpOp::COH_SNP_NONE;
    uint64_t addr      = 0;
    bool     need_data = false;
};

struct CohRsp {
    bool        valid       = false;
    uint8_t     txn_id      = 0;
    uint8_t     src_node    = 0;
    uint8_t     dst_node    = 0;
    CohRspOp    rsp_op      = CohRspOp::COH_RSP_NONE;
    MoesiStable grant_state = MoesiStable::MOESI_I;
    uint64_t    addr        = 0;
    Sector512   data        = {};
    uint8_t     sector_mask = 3;
    bool        dirty       = false;
    bool        ecc_ce      = false;
    bool        ecc_ue      = false;
    bool        poison      = false;
};

struct UcieFdiFlit {
    bool         valid     = false;
    UcieSlotType slot_type = UcieSlotType::UCIE_SLOT_EMPTY;
    uint8_t      vc_id     = 0;
    uint8_t      src_die   = 0;
    uint8_t      dst_die   = 0;
    uint8_t      txn_id    = 0;
    uint64_t     addr      = 0;
    uint8_t      coh_op    = 0;
    bool         poison    = false;
    Sector512    payload   = {};
};

struct UcieRdiFlit {
    bool                   valid      = false;
    bool                   is_idle    = false;
    bool                   is_ack     = false;
    bool                   is_nak     = false;
    uint8_t                seq_num    = 0;
    uint8_t                ack_seq    = 0;
    std::array<uint8_t, 4> credit_ret = {};
    Sector512              data_chunk = {};
    uint8_t                chunk_idx  = 0;
    bool                   sop        = false;
    bool                   eop        = false;
    uint16_t               crc16      = 0;
    uint32_t               crc32      = 0;
};

struct UcieSbPkt {
    bool        valid      = false;
    UcieSbMsg   msg        = UcieSbMsg::UCIE_SB_NOP;
    uint16_t    param_data = 0;
    uint8_t     lane_mask  = 0;
    UcieFecMode fec_mode   = UcieFecMode::UCIE_FEC_NONE;
};

// -----------------------------------------------------------------------------
// Wide Bit-Packing Helpers for Verilator WData Arrays
// -----------------------------------------------------------------------------
inline uint64_t wide_get_bits(const uint32_t* words, size_t total_words, size_t bit_off, size_t width) {
    uint64_t out = 0;
    for (size_t i = 0; i < width && i < 64; ++i) {
        size_t b = bit_off + i;
        size_t w = b / 32;
        size_t s = b % 32;
        if (w < total_words) {
            uint64_t bit = (words[w] >> s) & 1ULL;
            out |= (bit << i);
        }
    }
    return out;
}

inline void wide_set_bits(uint32_t* words, size_t total_words, size_t bit_off, size_t width, uint64_t val) {
    for (size_t i = 0; i < width && i < 64; ++i) {
        size_t b = bit_off + i;
        size_t w = b / 32;
        size_t s = b % 32;
        if (w < total_words) {
            if ((val >> i) & 1ULL) {
                words[w] |= (1U << s);
            } else {
                words[w] &= ~(1U << s);
            }
        }
    }
}

template <size_t NW>
inline void wide_zero(uint32_t* words) {
    for (size_t i = 0; i < NW; ++i) {
        words[i] = 0;
    }
}

void pack_sector(uint32_t* dst, size_t total_words, size_t bit_off, const Sector512& sec);
Sector512 unpack_sector(const uint32_t* src, size_t total_words, size_t bit_off);

void pack_noc_flit(uint32_t* dst, size_t total_words, size_t bit_off, const NocFlit& f);
NocFlit unpack_noc_flit(const uint32_t* src, size_t total_words, size_t bit_off);

void pack_coh_req(uint32_t* dst, size_t total_words, size_t bit_off, const CohReq& r);
CohReq unpack_coh_req(const uint32_t* src, size_t total_words, size_t bit_off);

void pack_coh_snp(uint32_t* dst, size_t total_words, size_t bit_off, const CohSnp& s);
CohSnp unpack_coh_snp(const uint32_t* src, size_t total_words, size_t bit_off);

void pack_coh_rsp(uint32_t* dst, size_t total_words, size_t bit_off, const CohRsp& r);
CohRsp unpack_coh_rsp(const uint32_t* src, size_t total_words, size_t bit_off);

void pack_ucie_fdi(uint32_t* dst, size_t total_words, size_t bit_off, const UcieFdiFlit& f);
UcieFdiFlit unpack_ucie_fdi(const uint32_t* src, size_t total_words, size_t bit_off);

void pack_ucie_rdi(uint32_t* dst, size_t total_words, size_t bit_off, const UcieRdiFlit& f);
UcieRdiFlit unpack_ucie_rdi(const uint32_t* src, size_t total_words, size_t bit_off);

uint32_t pack_ucie_sb(const UcieSbPkt& p);
UcieSbPkt unpack_ucie_sb(uint32_t raw);

// -----------------------------------------------------------------------------
// NoC Routing, Multicast & Turn Legality Golden Reference
// -----------------------------------------------------------------------------
uint8_t noc_coord_to_node_id(NocCoord c, int mesh_x);
NocCoord noc_node_id_to_coord(uint8_t node_id, int mesh_x);
NocPort noc_xy_next_port(NocCoord cur, NocCoord dst, NocRouteMode mode);
NocCoord noc_xy_next_coord(NocCoord cur, NocPort port);
bool noc_xy_turn_legal(NocPort in_port, NocPort out_port);
uint8_t noc_mcast_port_mask(NocCoord cur, uint16_t mcast_mask, int mesh_x, int mesh_y);
uint16_t noc_mcast_child_mask(NocCoord cur, uint16_t mcast_mask, NocPort out_port, int mesh_x, int mesh_y);

// -----------------------------------------------------------------------------
// Hsiao(72,64) SECDED Golden Reference
// -----------------------------------------------------------------------------
struct SecdedResult {
    uint64_t corrected_data = 0;
    uint8_t  corrected_par  = 0;
    uint8_t  syndrome       = 0;
    bool     ce             = false;
    bool     ue             = false;
};

uint8_t hsiao_parity(uint64_t data64);
uint64_t hsiao_encode(uint64_t data64);
uint8_t hsiao_syndrome(uint64_t data64, uint8_t stored_par);
SecdedResult hsiao_decode(uint64_t data64, uint8_t stored_par);
uint8_t noc_hdr_ecc_calc(const NocFlitHdr& hdr);
uint8_t noc_flit_folded_parity(const Sector512& payload);

// -----------------------------------------------------------------------------
// Address Interleave Hash Reference
// -----------------------------------------------------------------------------
uint8_t l2_hash_die_id(uint64_t phys_addr, bool dual_die_en);
uint8_t l2_hash_slice_id(uint64_t phys_addr, bool dual_die_en);
uint8_t l2_hash_hbm_pc(uint64_t phys_addr, bool dual_die_en);

// -----------------------------------------------------------------------------
// INT32/INT64 & IEEE-754 FP32/FP16/BF16 Atomics + Kahan Reduction Reference
// -----------------------------------------------------------------------------
struct AtomicResult {
    Sector512 new_sector = {};
    Sector512 old_sector = {};
    uint64_t  scalar_old = 0;
    uint8_t   word_we    = 0;
};

uint32_t fp16_to_fp32_bits(uint16_t h);
uint32_t bf16_to_fp32_bits(uint16_t b);
uint16_t fp32_to_fp16_rne_bits(uint32_t f);
uint16_t fp32_to_bf16_rne_bits(uint32_t f);
uint32_t fp32_add_rne_bits(uint32_t a, uint32_t b);
uint32_t fp32_minmax_bits(uint32_t a, uint32_t b, bool is_max);

AtomicResult eval_atomic_int(L2AmoOp op, L2Dtype dtype, uint8_t byte_offset,
                             const Sector512& mem_sec, const Sector512& arg_sec, uint64_t cmp_data);
AtomicResult eval_atomic_fp(L2AmoOp op, L2Dtype dtype, uint8_t byte_offset,
                            const Sector512& mem_sec, const Sector512& arg_sec, uint64_t cmp_data);

struct KahanState {
    uint32_t sum  = 0;
    uint32_t comp = 0;
    void reset() { sum = 0; comp = 0; }
    void step_fp32(uint32_t operand_bits, bool first_term);
};

// -----------------------------------------------------------------------------
// BDI / Zero / Repeat64 Cacheline Codec Golden Reference
// -----------------------------------------------------------------------------
struct CodecEncoded {
    uint8_t   mode       = 3;
    Sector512 comp_data  = {};
    uint8_t   comp_bytes = 64;
    uint8_t   crc8       = 0;
};

uint8_t l2_line_crc8(const Sector512& sec);
CodecEncoded l2_line_encode(const Sector512& sec, bool allow_zero = true, bool allow_rep64 = true, bool allow_bdi = true);
bool l2_line_decode(const CodecEncoded& enc, Sector512& out_sec);

// -----------------------------------------------------------------------------
// CRC-16-CCITT, CRC-32C, GF(2^8) RS-FEC, SipHash-2-4, and Go-Back-N Replay Model
// -----------------------------------------------------------------------------
uint16_t ucie_crc16_step(uint16_t crc_in, uint8_t byte_in);
uint16_t ucie_crc16_64b(uint64_t data64);
uint32_t ucie_crc32_step(uint32_t crc_in, uint8_t byte_in);
uint32_t ucie_crc32_64b(uint64_t data64);
uint32_t ucie_crc32_512b(const Sector512& data512);
uint32_t ucie_flit_crc32(const std::array<Sector512, 4>& slots, UcieFecMode mode);

uint8_t gf256_mul(uint8_t a, uint8_t b);
uint16_t rs_encode_t1(const std::array<uint8_t, 16>& msg);
uint32_t rs_encode_t2(const std::array<uint8_t, 16>& msg);
bool rs_decode_t2(std::array<uint8_t, 16>& msg, uint32_t parity, int& errors_corrected);

uint64_t siphash_2_4(uint64_t k0, uint64_t k1, const std::array<uint64_t, 8>& msg, uint64_t nonce, uint8_t seq);

struct GoBackNModel {
    uint8_t tx_next_seq = 0;
    uint8_t tx_ack_seq  = 0;
    uint8_t rx_exp_seq  = 0;
    size_t  capacity    = 16;
    std::vector<uint8_t> inflight_seqs;

    explicit GoBackNModel(size_t cap = 16) : capacity(cap) {}
    static bool seq_in_window(uint8_t ack_seq, uint8_t cand_seq, uint8_t head_seq);
    bool push_tx(uint8_t& out_seq);
    bool rx_frame(uint8_t seq, bool crc_ok);
    size_t apply_ack(uint8_t ack_seq);
    size_t replay_from(uint8_t nak_seq);
};

// -----------------------------------------------------------------------------
// MOESI Coherence Directory & Golden Memory Checker (SWMR + Bit-Exact Data)
// -----------------------------------------------------------------------------
struct GoldenCacheLine {
    MoesiStable state = MoesiStable::MOESI_I;
    uint8_t     owner_node = 0;
    bool        has_owner  = false;
    uint16_t    sharer_mask = 0;
    Sector512   sector_data = {};
    bool        dirty = false;
};

class MoesiGoldenChecker {
public:
    explicit MoesiGoldenChecker(int num_nodes = 8) : num_nodes_(num_nodes) {}

    void init_backing_sector(uint64_t sector_addr, const Sector512& data);
    Sector512 read_backing_sector(uint64_t sector_addr) const;
    void write_backing_sector(uint64_t sector_addr, const Sector512& data);

    // Check SWMR invariant across per-node local caches for a 64B sector address
    bool check_swmr_line(uint64_t sector_addr, std::string* err_msg = nullptr) const;

    // Record architectural transition when a node acquires or drops a line
    void on_node_grant(uint8_t node_id, uint64_t sector_addr, MoesiStable new_state, const Sector512& data, bool dirty);
    void on_node_snoop_downgrade(uint8_t node_id, uint64_t sector_addr, MoesiStable new_state);
    void on_node_writeback(uint8_t node_id, uint64_t sector_addr, const Sector512& data, bool dirty);
    void on_atomic_commit(uint64_t sector_addr, const Sector512& new_data);

    // Verify any readable copy matches golden architectural memory state
    bool verify_sector_value(uint64_t sector_addr, const Sector512& observed, std::string* err_msg = nullptr) const;
    Sector512 golden_latest_sector(uint64_t sector_addr) const;

    void reset();

private:
    static uint64_t align_sector(uint64_t addr) { return addr & ~0x3FULL; }

    int num_nodes_;
    std::map<uint64_t, Sector512> backing_mem_;
    std::map<uint64_t, Sector512> arch_mem_;
    std::map<uint64_t, std::array<GoldenCacheLine, 16>> node_caches_;
};

// -----------------------------------------------------------------------------
// Extended Fabric, Directory & UCIe Reference Models
// -----------------------------------------------------------------------------
struct TokenBucketShaper {
    uint16_t cir_tokens = 64;
    uint16_t pir_tokens = 64;
    uint16_t cbs_max    = 128;
    uint16_t pbs_max    = 128;
    uint8_t  cir_step   = 8;
    uint8_t  pir_step   = 12;

    void refill_tick();
    bool try_consume(uint16_t cost, bool allow_excess);
};

struct AgeMatrixArbiterRef {
    static constexpr int MAX_CLIENTS = 16;
    std::array<std::array<bool, MAX_CLIENTS>, MAX_CLIENTS> age_mat{};

    void reset();
    int arbitrate(uint16_t req_mask);
};

struct PacketRobRef {
    struct Entry {
        bool     valid = false;
        uint8_t  seq   = 0;
        uint64_t tag   = 0;
    };
    uint8_t            head_seq = 0;
    std::vector<Entry> slots;

    explicit PacketRobRef(size_t depth = 16) : slots(depth) {}
    bool insert(uint8_t seq, uint64_t tag);
    bool pop_in_order(uint8_t& out_seq, uint64_t& out_tag);
};

enum class SpecPredClass : uint8_t {
    SPEC_MISS_MEM  = 0,
    SPEC_SHARED    = 1,
    SPEC_DIRECT_M  = 2,
    SPEC_MCAST_INV = 3
};

struct SpecSnoopPredictorRef {
    std::array<uint8_t, 64> counters{};
    std::array<uint8_t, 64> last_owner{};

    static size_t hash_addr(uint64_t addr);
    SpecPredClass predict(uint64_t addr, uint8_t& hint_owner) const;
    void train(uint64_t addr, bool was_dirty_hit, uint8_t actual_owner);
};

struct LaneRepairAllocatorRef {
    static constexpr int LOG_LANES   = 64;
    static constexpr int SPARE_LANES = 4;
    std::array<uint8_t, LOG_LANES> map_phys{};

    LaneRepairAllocatorRef() { reset(); }
    void reset();
    bool compute_bijective_remap(uint64_t bad_log_mask, uint8_t bad_spare_mask);
    bool is_bijective() const;
};

struct CoherencyBridgeCodecRef {
    static NocFlit encode_req(const CohReq& req, uint8_t die_id, bool dual_die_en);
    static CohReq  decode_req(const NocFlit& head, const NocFlit* tail);
    static NocFlit encode_snp(const CohSnp& snp, uint8_t src_node, uint8_t die_id);
    static CohSnp  decode_snp(const NocFlit& flit);
    static NocFlit encode_rsp(const CohRsp& rsp, uint8_t die_id);
    static CohRsp  decode_rsp(const NocFlit& head, const NocFlit* tail);
};

struct CollectiveTreeRef {
    enum class CollOp : uint8_t { ALLREDUCE = 0, BROADCAST = 1, REDUCE_SCATTER = 2 };
    uint8_t  group_id      = 0;
    uint16_t member_mask   = 0;
    uint16_t child_mask    = 0;
    bool     is_root       = false;
    L2Dtype  dtype         = L2Dtype::L2_DTYPE_FP32;
    L2AmoOp  red_op        = L2AmoOp::L2_AMO_ADD;

    Sector512 reduce_sectors(const std::vector<Sector512>& inputs) const;
};

struct AdaptiveRouteAdvisorRef {
    NocPort select_port(NocCoord cur, NocCoord dst, uint16_t west_load, uint16_t east_load,
                        uint16_t north_load, uint16_t south_load, uint8_t ecn_level,
                        bool& used_escape) const;
};

struct D2DHomeProxyRef {
    struct Entry {
        bool     valid = false;
        uint8_t  txn_id = 0;
        uint8_t  orig_src_node = 0;
        uint64_t addr = 0;
    };
    std::array<Entry, 32> table{};

    bool alloc(uint8_t txn_id, uint8_t orig_src_node, uint64_t addr);
    bool lookup_and_retire(uint8_t txn_id, uint8_t& out_src_node, uint64_t& out_addr);
    size_t active_count() const;
};

struct ProtoViolationCheckerRef {
    enum class ViolationCode : uint8_t {
        NONE            = 0,
        MULTI_OWNER     = 1,
        WRITER_WITH_SH  = 2,
        EMPTY_SHARED    = 3,
        DWELL_TIMEOUT   = 4
    };
    ViolationCode check_dir_entry(const GoldenCacheLine& e, uint16_t dwell_cycles, uint16_t limit) const;
};

struct FlitAuthRef {
    uint64_t k0 = 0xA1B2C3D4E5F60718ULL;
    uint64_t k1 = 0x293A4B5C6D7E8F90ULL;
    uint64_t nonce_ctr = 1;

    uint64_t sign_flit(const Sector512& payload, uint8_t seq, uint64_t& out_nonce);
    bool verify_flit(const Sector512& payload, uint8_t seq, uint64_t nonce, uint64_t tag) const;
};

struct D2DTsSyncRef {
    uint64_t local_counter = 0;
    int64_t  offset_est    = 0;
    uint16_t last_rtt      = 0;
    bool     locked        = false;

    void step_tick();
    void on_pong(uint64_t t1_send, uint64_t t2_remote, uint64_t t3_recv);
};

struct MigPartitionRef {
    std::array<uint16_t, 8> part_way_masks = {0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF, 0xFFFF};

    bool way_allowed(uint8_t part_id, uint8_t way) const;
    uint16_t mask_for_part(uint8_t part_id) const;
};

struct FairProgArbRef {
    static constexpr int MAX_CLIENTS = 16;
    std::array<uint8_t, MAX_CLIENTS> starvation_cnt{};
    uint8_t rr_ptr = 0;
    uint8_t prog_thresh = 8;

    int pick(uint16_t req_mask);
};

} // namespace p2_ref

#endif // P2_GOLDEN_REF_H
