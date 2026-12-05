// SPDX-License-Identifier: Apache-2.0
#include "p2_golden_ref.h"

#include <algorithm>
#include <cstring>
#include <sstream>

namespace p2_ref {

const std::array<uint64_t, 8> HSIAO_P_MATRIX = {
    0xFF000000001FFFFFULL,
    0xFF00000FFFE0003FULL,
    0xFF003FF003E007C1ULL,
    0x0F0FC0F03C207842ULL,
    0x7171C711C4438884ULL,
    0x92B65926488C9108ULL,
    0xA4DAAA4A91152210ULL,
    0x48ED348D221A4420ULL
};

namespace {

inline int parity64(uint64_t x) {
    return __builtin_parityll(x);
}

inline int popcount8(uint8_t x) {
    return __builtin_popcount(static_cast<unsigned>(x));
}

constexpr uint32_t FP32_CANON_QNAN = 0x7FC00000U;
constexpr uint16_t FP16_CANON_QNAN = 0x7E00U;
constexpr uint16_t BF16_CANON_QNAN = 0x7FC0U;

uint64_t rotr64(uint64_t x, int r) {
    return (x << r) | (x >> (64 - r));
}

void sip_round(uint64_t& v0, uint64_t& v1, uint64_t& v2, uint64_t& v3) {
    v0 += v1;
    v1 = rotr64(v1, 13) ^ v0;
    v0 = rotr64(v0, 32);
    v2 += v3;
    v3 = rotr64(v3, 16) ^ v2;
    v0 += v3;
    v3 = rotr64(v3, 21) ^ v0;
    v2 += v1;
    v1 = rotr64(v1, 17) ^ v2;
    v2 = rotr64(v2, 32);
}

uint8_t gf256_pow(uint8_t base, int exp) {
    uint8_t r = 1;
    for (int i = 0; i < exp; ++i) {
        r = gf256_mul(r, base);
    }
    return r;
}

uint8_t gf256_inv(uint8_t a) {
    if (a == 0) return 0;
    return gf256_pow(a, 254);
}

} // namespace

// -----------------------------------------------------------------------------
// Wide Bit-Packing Helpers (matching SV packed structs MSB-to-LSB ordering)
// -----------------------------------------------------------------------------
void pack_sector(uint32_t* dst, size_t total_words, size_t bit_off, const Sector512& sec) {
    for (int w = 0; w < 8; ++w) {
        wide_set_bits(dst, total_words, bit_off + static_cast<size_t>(w) * 64, 64, sec[w]);
    }
}

Sector512 unpack_sector(const uint32_t* src, size_t total_words, size_t bit_off) {
    Sector512 sec = {};
    for (int w = 0; w < 8; ++w) {
        sec[w] = wide_get_bits(src, total_words, bit_off + static_cast<size_t>(w) * 64, 64);
    }
    return sec;
}

// noc_flit_t:
//   data_ecc [7:0]
//   payload  [519:8]
//   hdr      [588:520]:
//     hdr_ecc(8), poison(1), coh_op(5), mcast_mask(16), mcast_en(1),
//     seq_num(4), pkt_id(8), dst.y(4), dst.x(4), src.y(4), src.x(4),
//     die_id(1), route_mode(2), qos(2), vn(3), flit_type(2)
//   valid    [589]
void pack_noc_flit(uint32_t* dst, size_t total_words, size_t bit_off, const NocFlit& f) {
    size_t b = bit_off;
    auto put = [&](size_t w, uint64_t v) {
        wide_set_bits(dst, total_words, b, w, v);
        b += w;
    };
    put(8, f.data_ecc);
    pack_sector(dst, total_words, b, f.payload);
    b += 512;
    put(8, f.hdr.hdr_ecc);
    put(1, f.hdr.poison ? 1ULL : 0ULL);
    put(5, f.hdr.coh_op);
    put(16, f.hdr.mcast_mask);
    put(1, f.hdr.mcast_en ? 1ULL : 0ULL);
    put(4, f.hdr.seq_num);
    put(8, f.hdr.pkt_id);
    put(4, f.hdr.dst.y);
    put(4, f.hdr.dst.x);
    put(4, f.hdr.src.y);
    put(4, f.hdr.src.x);
    put(1, f.hdr.die_id);
    put(2, static_cast<uint64_t>(f.hdr.route_mode));
    put(2, static_cast<uint64_t>(f.hdr.qos));
    put(3, static_cast<uint64_t>(f.hdr.vn));
    put(2, static_cast<uint64_t>(f.hdr.flit_type));
    put(1, f.valid ? 1ULL : 0ULL);
}

NocFlit unpack_noc_flit(const uint32_t* src, size_t total_words, size_t bit_off) {
    NocFlit f;
    size_t b = bit_off;
    auto get = [&](size_t w) -> uint64_t {
        uint64_t v = wide_get_bits(src, total_words, b, w);
        b += w;
        return v;
    };
    f.data_ecc = static_cast<uint8_t>(get(8));
    f.payload  = unpack_sector(src, total_words, b);
    b += 512;
    f.hdr.hdr_ecc    = static_cast<uint8_t>(get(8));
    f.hdr.poison     = get(1) != 0;
    f.hdr.coh_op     = static_cast<uint8_t>(get(5));
    f.hdr.mcast_mask = static_cast<uint16_t>(get(16));
    f.hdr.mcast_en   = get(1) != 0;
    f.hdr.seq_num    = static_cast<uint8_t>(get(4));
    f.hdr.pkt_id     = static_cast<uint8_t>(get(8));
    f.hdr.dst.y      = static_cast<uint8_t>(get(4));
    f.hdr.dst.x      = static_cast<uint8_t>(get(4));
    f.hdr.src.y      = static_cast<uint8_t>(get(4));
    f.hdr.src.x      = static_cast<uint8_t>(get(4));
    f.hdr.die_id     = static_cast<uint8_t>(get(1));
    f.hdr.route_mode = static_cast<NocRouteMode>(get(2));
    f.hdr.qos        = static_cast<NocQos>(get(2));
    f.hdr.vn         = static_cast<NocVn>(get(3));
    f.hdr.flit_type  = static_cast<NocFlitType>(get(2));
    f.valid          = get(1) != 0;
    return f;
}

// l2_coh_req_t:
//   poison(1), qos(2), mig_part_id(3), cmp_data(64), wdata(512),
//   sector_mask(2), addr(48), dtype(3), amo_op(4), op(5), src_die(1),
//   src_node(5), txn_id(8), valid(1) => 659 bits
void pack_coh_req(uint32_t* dst, size_t total_words, size_t bit_off, const CohReq& r) {
    size_t b = bit_off;
    auto put = [&](size_t w, uint64_t v) {
        wide_set_bits(dst, total_words, b, w, v);
        b += w;
    };
    put(1, r.poison ? 1ULL : 0ULL);
    put(2, r.qos);
    put(3, r.mig_part_id);
    put(64, r.cmp_data);
    pack_sector(dst, total_words, b, r.wdata);
    b += 512;
    put(2, r.sector_mask);
    put(48, r.addr);
    put(3, static_cast<uint64_t>(r.dtype));
    put(4, static_cast<uint64_t>(r.amo_op));
    put(5, static_cast<uint64_t>(r.op));
    put(1, r.src_die);
    put(5, r.src_node);
    put(8, r.txn_id);
    put(1, r.valid ? 1ULL : 0ULL);
}

CohReq unpack_coh_req(const uint32_t* src, size_t total_words, size_t bit_off) {
    CohReq r;
    size_t b = bit_off;
    auto get = [&](size_t w) -> uint64_t {
        uint64_t v = wide_get_bits(src, total_words, b, w);
        b += w;
        return v;
    };
    r.poison      = get(1) != 0;
    r.qos         = static_cast<uint8_t>(get(2));
    r.mig_part_id = static_cast<uint8_t>(get(3));
    r.cmp_data    = get(64);
    r.wdata       = unpack_sector(src, total_words, b);
    b += 512;
    r.sector_mask = static_cast<uint8_t>(get(2));
    r.addr        = get(48);
    r.dtype       = static_cast<L2Dtype>(get(3));
    r.amo_op      = static_cast<L2AmoOp>(get(4));
    r.op          = static_cast<CohReqOp>(get(5));
    r.src_die     = static_cast<uint8_t>(get(1));
    r.src_node    = static_cast<uint8_t>(get(5));
    r.txn_id      = static_cast<uint8_t>(get(8));
    r.valid       = get(1) != 0;
    return r;
}

// l2_coh_snp_t:
//   need_data(1), addr(48), snp_op(4), tgt_mask(16), tgt_node(5), txn_id(8), valid(1) => 83 bits
void pack_coh_snp(uint32_t* dst, size_t total_words, size_t bit_off, const CohSnp& s) {
    size_t b = bit_off;
    auto put = [&](size_t w, uint64_t v) {
        wide_set_bits(dst, total_words, b, w, v);
        b += w;
    };
    put(1, s.need_data ? 1ULL : 0ULL);
    put(48, s.addr);
    put(4, static_cast<uint64_t>(s.snp_op));
    put(16, s.tgt_mask);
    put(5, s.tgt_node);
    put(8, s.txn_id);
    put(1, s.valid ? 1ULL : 0ULL);
}

CohSnp unpack_coh_snp(const uint32_t* src, size_t total_words, size_t bit_off) {
    CohSnp s;
    size_t b = bit_off;
    auto get = [&](size_t w) -> uint64_t {
        uint64_t v = wide_get_bits(src, total_words, b, w);
        b += w;
        return v;
    };
    s.need_data = get(1) != 0;
    s.addr      = get(48);
    s.snp_op    = static_cast<CohSnpOp>(get(4));
    s.tgt_mask  = static_cast<uint16_t>(get(16));
    s.tgt_node  = static_cast<uint8_t>(get(5));
    s.txn_id    = static_cast<uint8_t>(get(8));
    s.valid     = get(1) != 0;
    return s;
}

// l2_coh_rsp_t:
//   poison(1), ecc_ue(1), ecc_ce(1), dirty(1), sector_mask(2), data(512),
//   addr(48), grant_state(3), rsp_op(4), dst_node(5), src_node(5), txn_id(8), valid(1) => 592 bits
void pack_coh_rsp(uint32_t* dst, size_t total_words, size_t bit_off, const CohRsp& r) {
    size_t b = bit_off;
    auto put = [&](size_t w, uint64_t v) {
        wide_set_bits(dst, total_words, b, w, v);
        b += w;
    };
    put(1, r.poison ? 1ULL : 0ULL);
    put(1, r.ecc_ue ? 1ULL : 0ULL);
    put(1, r.ecc_ce ? 1ULL : 0ULL);
    put(1, r.dirty ? 1ULL : 0ULL);
    put(2, r.sector_mask);
    pack_sector(dst, total_words, b, r.data);
    b += 512;
    put(48, r.addr);
    put(3, static_cast<uint64_t>(r.grant_state));
    put(4, static_cast<uint64_t>(r.rsp_op));
    put(5, r.dst_node);
    put(5, r.src_node);
    put(8, r.txn_id);
    put(1, r.valid ? 1ULL : 0ULL);
}

CohRsp unpack_coh_rsp(const uint32_t* src, size_t total_words, size_t bit_off) {
    CohRsp r;
    size_t b = bit_off;
    auto get = [&](size_t w) -> uint64_t {
        uint64_t v = wide_get_bits(src, total_words, b, w);
        b += w;
        return v;
    };
    r.poison      = get(1) != 0;
    r.ecc_ue      = get(1) != 0;
    r.ecc_ce      = get(1) != 0;
    r.dirty       = get(1) != 0;
    r.sector_mask = static_cast<uint8_t>(get(2));
    r.data        = unpack_sector(src, total_words, b);
    b += 512;
    r.addr        = get(48);
    r.grant_state = static_cast<MoesiStable>(get(3));
    r.rsp_op      = static_cast<CohRspOp>(get(4));
    r.dst_node    = static_cast<uint8_t>(get(5));
    r.src_node    = static_cast<uint8_t>(get(5));
    r.txn_id      = static_cast<uint8_t>(get(8));
    r.valid       = get(1) != 0;
    return r;
}

// ucie_fdi_flit_t:
//   payload(512), poison(1), coh_op(5), addr(48), txn_id(8), dst_die(1), src_die(1),
//   vc_id(2), slot_type(3), valid(1) => 582 bits
void pack_ucie_fdi(uint32_t* dst, size_t total_words, size_t bit_off, const UcieFdiFlit& f) {
    size_t b = bit_off;
    auto put = [&](size_t w, uint64_t v) {
        wide_set_bits(dst, total_words, b, w, v);
        b += w;
    };
    pack_sector(dst, total_words, b, f.payload);
    b += 512;
    put(1, f.poison ? 1ULL : 0ULL);
    put(5, f.coh_op);
    put(48, f.addr);
    put(8, f.txn_id);
    put(1, f.dst_die);
    put(1, f.src_die);
    put(2, f.vc_id);
    put(3, static_cast<uint64_t>(f.slot_type));
    put(1, f.valid ? 1ULL : 0ULL);
}

UcieFdiFlit unpack_ucie_fdi(const uint32_t* src, size_t total_words, size_t bit_off) {
    UcieFdiFlit f;
    size_t b = bit_off;
    auto get = [&](size_t w) -> uint64_t {
        uint64_t v = wide_get_bits(src, total_words, b, w);
        b += w;
        return v;
    };
    f.payload = unpack_sector(src, total_words, b);
    b += 512;
    f.poison    = get(1) != 0;
    f.coh_op    = static_cast<uint8_t>(get(5));
    f.addr      = get(48);
    f.txn_id    = static_cast<uint8_t>(get(8));
    f.dst_die   = static_cast<uint8_t>(get(1));
    f.src_die   = static_cast<uint8_t>(get(1));
    f.vc_id     = static_cast<uint8_t>(get(2));
    f.slot_type = static_cast<UcieSlotType>(get(3));
    f.valid     = get(1) != 0;
    return f;
}

// ucie_rdi_flit_t:
//   crc32(32), crc16(16), eop(1), sop(1), chunk_idx(2), data_chunk(512),
//   credit_ret[4](16), ack_seq(8), seq_num(8), is_nak(1), is_ack(1), is_idle(1), valid(1) => 600 bits
void pack_ucie_rdi(uint32_t* dst, size_t total_words, size_t bit_off, const UcieRdiFlit& f) {
    size_t b = bit_off;
    auto put = [&](size_t w, uint64_t v) {
        wide_set_bits(dst, total_words, b, w, v);
        b += w;
    };
    put(32, f.crc32);
    put(16, f.crc16);
    put(1, f.eop ? 1ULL : 0ULL);
    put(1, f.sop ? 1ULL : 0ULL);
    put(2, f.chunk_idx);
    pack_sector(dst, total_words, b, f.data_chunk);
    b += 512;
    for (int vc = 0; vc < 4; ++vc) {
        put(4, f.credit_ret[vc]);
    }
    put(8, f.ack_seq);
    put(8, f.seq_num);
    put(1, f.is_nak ? 1ULL : 0ULL);
    put(1, f.is_ack ? 1ULL : 0ULL);
    put(1, f.is_idle ? 1ULL : 0ULL);
    put(1, f.valid ? 1ULL : 0ULL);
}

UcieRdiFlit unpack_ucie_rdi(const uint32_t* src, size_t total_words, size_t bit_off) {
    UcieRdiFlit f;
    size_t b = bit_off;
    auto get = [&](size_t w) -> uint64_t {
        uint64_t v = wide_get_bits(src, total_words, b, w);
        b += w;
        return v;
    };
    f.crc32     = static_cast<uint32_t>(get(32));
    f.crc16     = static_cast<uint16_t>(get(16));
    f.eop       = get(1) != 0;
    f.sop       = get(1) != 0;
    f.chunk_idx = static_cast<uint8_t>(get(2));
    f.data_chunk = unpack_sector(src, total_words, b);
    b += 512;
    for (int vc = 0; vc < 4; ++vc) {
        f.credit_ret[vc] = static_cast<uint8_t>(get(4));
    }
    f.ack_seq = static_cast<uint8_t>(get(8));
    f.seq_num = static_cast<uint8_t>(get(8));
    f.is_nak  = get(1) != 0;
    f.is_ack  = get(1) != 0;
    f.is_idle = get(1) != 0;
    f.valid   = get(1) != 0;
    return f;
}

uint32_t pack_ucie_sb(const UcieSbPkt& p) {
    uint32_t v = 0;
    v |= (static_cast<uint32_t>(p.fec_mode) & 0x3U);
    v |= (static_cast<uint32_t>(p.lane_mask) & 0xFU) << 2;
    v |= (static_cast<uint32_t>(p.param_data) & 0xFFFFU) << 6;
    v |= (static_cast<uint32_t>(p.msg) & 0x7U) << 22;
    v |= (p.valid ? 1U : 0U) << 25;
    return v;
}

UcieSbPkt unpack_ucie_sb(uint32_t raw) {
    UcieSbPkt p;
    p.fec_mode   = static_cast<UcieFecMode>(raw & 0x3U);
    p.lane_mask  = static_cast<uint8_t>((raw >> 2) & 0xFU);
    p.param_data = static_cast<uint16_t>((raw >> 6) & 0xFFFFU);
    p.msg        = static_cast<UcieSbMsg>((raw >> 22) & 0x7U);
    p.valid      = ((raw >> 25) & 0x1U) != 0;
    return p;
}

// -----------------------------------------------------------------------------
// NoC Routing, Multicast & Turn Legality
// -----------------------------------------------------------------------------
uint8_t noc_coord_to_node_id(NocCoord c, int mesh_x) {
    uint32_t idx = static_cast<uint32_t>(c.y) * static_cast<uint32_t>(mesh_x) + static_cast<uint32_t>(c.x);
    return static_cast<uint8_t>(idx & 0x1FU);
}

NocCoord noc_node_id_to_coord(uint8_t node_id, int mesh_x) {
    uint32_t mx = (mesh_x > 0) ? static_cast<uint32_t>(mesh_x) : 1U;
    NocCoord c;
    c.x = static_cast<uint8_t>((node_id % mx) & 0xFU);
    c.y = static_cast<uint8_t>((node_id / mx) & 0xFU);
    return c;
}

NocPort noc_xy_next_port(NocCoord cur, NocCoord dst, NocRouteMode mode) {
    if (mode == NocRouteMode::ROUTE_YX_ESC) {
        if (dst.y > cur.y) return NocPort::PORT_SOUTH;
        if (dst.y < cur.y) return NocPort::PORT_NORTH;
        if (dst.x > cur.x) return NocPort::PORT_EAST;
        if (dst.x < cur.x) return NocPort::PORT_WEST;
        return NocPort::PORT_LOCAL;
    }
    if (dst.x > cur.x) return NocPort::PORT_EAST;
    if (dst.x < cur.x) return NocPort::PORT_WEST;
    if (dst.y > cur.y) return NocPort::PORT_SOUTH;
    if (dst.y < cur.y) return NocPort::PORT_NORTH;
    return NocPort::PORT_LOCAL;
}

NocCoord noc_xy_next_coord(NocCoord cur, NocPort port) {
    NocCoord nxt = cur;
    switch (port) {
        case NocPort::PORT_NORTH: nxt.y = static_cast<uint8_t>((cur.y - 1) & 0xFU); break;
        case NocPort::PORT_SOUTH: nxt.y = static_cast<uint8_t>((cur.y + 1) & 0xFU); break;
        case NocPort::PORT_EAST:  nxt.x = static_cast<uint8_t>((cur.x + 1) & 0xFU); break;
        case NocPort::PORT_WEST:  nxt.x = static_cast<uint8_t>((cur.x - 1) & 0xFU); break;
        default: break;
    }
    return nxt;
}

bool noc_xy_turn_legal(NocPort in_port, NocPort out_port) {
    bool in_is_y  = (in_port == NocPort::PORT_NORTH) || (in_port == NocPort::PORT_SOUTH);
    bool out_is_x = (out_port == NocPort::PORT_EAST) || (out_port == NocPort::PORT_WEST);
    return !(in_is_y && out_is_x);
}

uint8_t noc_mcast_port_mask(NocCoord cur, uint16_t mcast_mask, int mesh_x, int mesh_y) {
    uint8_t pmask = 0;
    int limit = mesh_x * mesh_y;
    for (int idx = 0; idx < 16; ++idx) {
        if (((mcast_mask >> idx) & 1U) && idx < limit) {
            NocCoord tgt = noc_node_id_to_coord(static_cast<uint8_t>(idx), mesh_x);
            NocPort p = noc_xy_next_port(cur, tgt, NocRouteMode::ROUTE_XY);
            pmask |= static_cast<uint8_t>(1U << static_cast<uint8_t>(p));
        }
    }
    return pmask;
}

uint16_t noc_mcast_child_mask(NocCoord cur, uint16_t mcast_mask, NocPort out_port, int mesh_x, int mesh_y) {
    uint16_t cmask = 0;
    int limit = mesh_x * mesh_y;
    for (int idx = 0; idx < 16; ++idx) {
        if (((mcast_mask >> idx) & 1U) && idx < limit) {
            NocCoord tgt = noc_node_id_to_coord(static_cast<uint8_t>(idx), mesh_x);
            if (noc_xy_next_port(cur, tgt, NocRouteMode::ROUTE_XY) == out_port) {
                cmask |= static_cast<uint16_t>(1U << idx);
            }
        }
    }
    return cmask;
}

// -----------------------------------------------------------------------------
// Hsiao(72,64) SECDED
// -----------------------------------------------------------------------------
uint8_t hsiao_parity(uint64_t data64) {
    uint8_t par = 0;
    for (int p = 0; p < 8; ++p) {
        if (parity64(data64 & HSIAO_P_MATRIX[p])) {
            par |= static_cast<uint8_t>(1U << p);
        }
    }
    return par;
}

uint64_t hsiao_encode(uint64_t data64) {
    return data64;
}

uint8_t hsiao_syndrome(uint64_t data64, uint8_t stored_par) {
    return static_cast<uint8_t>(stored_par ^ hsiao_parity(data64));
}

SecdedResult hsiao_decode(uint64_t data64, uint8_t stored_par) {
    SecdedResult res;
    res.corrected_data = data64;
    res.corrected_par  = stored_par;
    res.syndrome       = hsiao_syndrome(data64, stored_par);
    if (res.syndrome == 0) {
        return res;
    }
    bool odd_wt = (popcount8(res.syndrome) & 1) != 0;
    if (!odd_wt) {
        res.ue = true;
        return res;
    }
    for (int b = 0; b < 64; ++b) {
        uint8_t col_sig = 0;
        for (int p = 0; p < 8; ++p) {
            if ((HSIAO_P_MATRIX[p] >> b) & 1ULL) {
                col_sig |= static_cast<uint8_t>(1U << p);
            }
        }
        if (res.syndrome == col_sig) {
            res.corrected_data = data64 ^ (1ULL << b);
            res.ce = true;
            return res;
        }
    }
    for (int p = 0; p < 8; ++p) {
        if (res.syndrome == static_cast<uint8_t>(1U << p)) {
            res.corrected_par = static_cast<uint8_t>(stored_par ^ (1U << p));
            res.ce = true;
            return res;
        }
    }
    res.ue = true;
    return res;
}

uint8_t noc_hdr_ecc_calc(const NocFlitHdr& hdr) {
    uint32_t words[3] = {0, 0, 0};
    NocFlit f;
    f.hdr = hdr;
    pack_noc_flit(words, 3, 0, NocFlit{false, hdr, {}, 0});
    // Actually pack hdr directly matching SV noc_flit_hdr_t bits [68:8]
    wide_zero<3>(words);
    size_t b = 0;
    auto put = [&](size_t w, uint64_t v) {
        wide_set_bits(words, 3, b, w, v);
        b += w;
    };
    put(8, 0);
    put(1, hdr.poison ? 1ULL : 0ULL);
    put(5, hdr.coh_op);
    put(16, hdr.mcast_mask);
    put(1, hdr.mcast_en ? 1ULL : 0ULL);
    put(4, hdr.seq_num);
    put(8, hdr.pkt_id);
    put(4, hdr.dst.y);
    put(4, hdr.dst.x);
    put(4, hdr.src.y);
    put(4, hdr.src.x);
    put(1, hdr.die_id);
    put(2, static_cast<uint64_t>(hdr.route_mode));
    put(2, static_cast<uint64_t>(hdr.qos));
    put(3, static_cast<uint64_t>(hdr.vn));
    put(2, static_cast<uint64_t>(hdr.flit_type));
    uint64_t top61 = wide_get_bits(words, 3, 8, 61);
    uint64_t folded = (top61 << 3);
    return hsiao_parity(folded);
}

uint8_t noc_flit_folded_parity(const Sector512& payload) {
    uint8_t acc = 0;
    for (int l = 0; l < 8; ++l) {
        acc ^= hsiao_parity(payload[l]);
    }
    return acc;
}

// -----------------------------------------------------------------------------
// Address Interleave Hash
// -----------------------------------------------------------------------------
uint8_t l2_hash_die_id(uint64_t phys_addr, bool dual_die_en) {
    if (!dual_die_en) return 0;
    uint64_t g = (phys_addr >> 8) & 0xFFFFFFFFFFULL;
    return static_cast<uint8_t>((g ^ (g >> 6) ^ (g >> 12)) & 1ULL);
}

uint8_t l2_hash_slice_id(uint64_t phys_addr, bool dual_die_en) {
    uint64_t g = (phys_addr >> 8) & 0xFFFFFFFFFFULL;
    uint64_t gs = dual_die_en ? (g >> 1) : g;
    return static_cast<uint8_t>((gs ^ (gs >> 4) ^ (gs >> 9)) & 7ULL);
}

uint8_t l2_hash_hbm_pc(uint64_t phys_addr, bool dual_die_en) {
    uint8_t slc = l2_hash_slice_id(phys_addr, dual_die_en);
    uint8_t lo  = static_cast<uint8_t>((phys_addr >> 11) & 7ULL);
    return static_cast<uint8_t>((slc << 3) | lo);
}

// -----------------------------------------------------------------------------
// IEEE-754 FP32 / FP16 / BF16 & Integer Atomics + Kahan Reduction
// -----------------------------------------------------------------------------
uint32_t fp16_to_fp32_bits(uint16_t h) {
    uint32_t s = (h >> 15) & 1U;
    uint32_t e = (h >> 10) & 0x1FU;
    uint32_t m = h & 0x3FFU;
    if (e == 0) {
        if (m == 0) return s << 31;
        int sh = 0;
        uint32_t nm = m;
        for (int k = 9; k >= 0; --k) {
            if ((nm & (1U << 9)) == 0) {
                nm <<= 1;
                ++sh;
            }
        }
        uint32_t exp32 = static_cast<uint32_t>(127 - 15 - sh) & 0xFFU;
        uint32_t man32 = (nm & 0x1FFU) << 14;
        return (s << 31) | (exp32 << 23) | man32;
    } else if (e == 0x1FU) {
        if (m == 0) return (s << 31) | 0x7F800000U;
        return (s << 31) | 0x7FC00000U | ((m & 0x1FFU) << 13);
    } else {
        uint32_t exp32 = (e + 112U) & 0xFFU;
        return (s << 31) | (exp32 << 23) | (m << 13);
    }
}

uint32_t bf16_to_fp32_bits(uint16_t b) {
    uint32_t s = (b >> 15) & 1U;
    uint32_t e = (b >> 7) & 0xFFU;
    uint32_t m = b & 0x7FU;
    if (e == 0xFFU && m != 0) {
        return (s << 31) | 0x7FC00000U | ((m & 0x3FU) << 16);
    }
    return static_cast<uint32_t>(b) << 16;
}

uint16_t fp32_to_fp16_rne_bits(uint32_t f) {
    uint32_t s = (f >> 31) & 1U;
    uint32_t e = (f >> 23) & 0xFFU;
    uint32_t m = f & 0x7FFFFFU;
    if (e == 0xFFU) {
        if (m == 0) return static_cast<uint16_t>((s << 15) | 0x7C00U);
        return FP16_CANON_QNAN;
    } else if (e == 0) {
        return static_cast<uint16_t>(s << 15);
    }
    int32_t eu = static_cast<int32_t>(e) - 127;
    if (eu > 15) return static_cast<uint16_t>((s << 15) | 0x7C00U);
    if (eu < -25) return static_cast<uint16_t>(s << 15);
    if (eu >= -14) {
        uint32_t mant10 = m >> 13;
        bool g = ((m >> 12) & 1U) != 0;
        bool r = ((m >> 11) & 1U) != 0;
        bool st = (m & 0x7FFU) != 0;
        bool ru = g && (r || st || ((mant10 & 1U) != 0));
        uint32_t rounded = mant10 + (ru ? 1U : 0U);
        if (rounded & 0x400U) {
            if (eu == 15) return static_cast<uint16_t>((s << 15) | 0x7C00U);
            uint32_t exp5 = static_cast<uint32_t>(eu + 16) & 0x1FU;
            return static_cast<uint16_t>((s << 15) | (exp5 << 10) | (rounded & 0x3FFU));
        }
        uint32_t exp5 = static_cast<uint32_t>(eu + 15) & 0x1FU;
        return static_cast<uint16_t>((s << 15) | (exp5 << 10) | (rounded & 0x3FFU));
    }
    int rsh = -15 - eu;
    uint32_t sig24 = (1U << 23) | m;
    uint32_t ext_sig = sig24 << 1;
    bool sticky = false;
    for (int b = 0; b < 25; ++b) {
        if (b < rsh && ((ext_sig >> b) & 1U)) sticky = true;
    }
    uint32_t shifted = ext_sig >> rsh;
    bool g = ((shifted >> 14) & 1U) != 0;
    bool r = ((shifted >> 13) & 1U) != 0;
    sticky = sticky || ((shifted & 0x1FFFU) != 0);
    bool ru = g && (r || sticky || (((shifted >> 15) & 1U) != 0));
    uint32_t rounded = ((shifted >> 15) & 0x3FFU) + (ru ? 1U : 0U);
    if (rounded & 0x400U) {
        return static_cast<uint16_t>((s << 15) | (1U << 10) | (rounded & 0x3FFU));
    }
    return static_cast<uint16_t>((s << 15) | (rounded & 0x3FFU));
}

uint16_t fp32_to_bf16_rne_bits(uint32_t f) {
    uint32_t s = (f >> 31) & 1U;
    uint32_t e = (f >> 23) & 0xFFU;
    uint32_t m = f & 0x7FFFFFU;
    if (e == 0xFFU && m != 0) return BF16_CANON_QNAN;
    if (e == 0xFFU) return static_cast<uint16_t>((s << 15) | 0x7F80U);
    uint16_t upper16 = static_cast<uint16_t>(f >> 16);
    bool g = ((f >> 15) & 1U) != 0;
    bool r = ((f >> 14) & 1U) != 0;
    bool st = (f & 0x3FFFU) != 0;
    bool ru = g && (r || st || ((upper16 & 1U) != 0));
    return static_cast<uint16_t>(upper16 + (ru ? 1U : 0U));
}

uint32_t fp32_add_rne_bits(uint32_t a, uint32_t b) {
    uint32_t sa = (a >> 31) & 1U, sb = (b >> 31) & 1U;
    uint32_t ea = (a >> 23) & 0xFFU, eb = (b >> 23) & 0xFFU;
    uint32_t ma = a & 0x7FFFFFU, mb = b & 0x7FFFFFU;

    bool a_zero = (ea == 0) && (ma == 0);
    bool b_zero = (eb == 0) && (mb == 0);
    bool a_inf  = (ea == 0xFFU) && (ma == 0);
    bool b_inf  = (eb == 0xFFU) && (mb == 0);
    bool a_nan  = (ea == 0xFFU) && (ma != 0);
    bool b_nan  = (eb == 0xFFU) && (mb != 0);

    if (a_nan || b_nan) return FP32_CANON_QNAN;
    if (a_inf && b_inf) {
        return (sa != sb) ? FP32_CANON_QNAN : ((sa << 31) | 0x7F800000U);
    }
    if (a_inf) return a;
    if (b_inf) return b;
    if (a_zero && b_zero) return (sa & sb) << 31;
    if (a_zero) return b;
    if (b_zero) return a;

    uint32_t siga = (ea == 0) ? ma : ((1U << 23) | ma);
    uint32_t sigb = (eb == 0) ? mb : ((1U << 23) | mb);
    uint32_t expa = (ea == 0) ? 1U : ea;
    uint32_t expb = (eb == 0) ? 1U : eb;

    bool a_ge_b = (expa > expb) || ((expa == expb) && (siga >= sigb));
    uint32_t s_big = a_ge_b ? sa : sb;
    uint32_t s_sml = a_ge_b ? sb : sa;
    uint32_t e_big = a_ge_b ? expa : expb;
    uint32_t e_sml = a_ge_b ? expb : expa;
    uint32_t m_big = a_ge_b ? siga : sigb;
    uint32_t m_sml = a_ge_b ? sigb : siga;

    uint32_t res_sign = s_big;
    bool eff_sub = (s_big != s_sml);
    uint32_t exp_diff = e_big - e_sml;

    uint32_t big_ext = m_big << 3;
    uint32_t sml_ext = m_sml << 3;
    uint32_t sml_aligned = 0;
    if (exp_diff >= 28U) {
        sml_aligned = 0;
    } else {
        bool sticky_align = false;
        for (uint32_t k = 0; k < exp_diff; ++k) {
            if ((sml_ext >> k) & 1U) sticky_align = true;
        }
        sml_aligned = sml_ext >> exp_diff;
        if (sticky_align) sml_aligned |= 1U;
    }

    uint32_t sum_ext = eff_sub ? (big_ext - sml_aligned) : (big_ext + sml_aligned);
    if (sum_ext == 0) return 0U;

    uint32_t norm_sig = 0;
    int32_t norm_exp = static_cast<int32_t>(e_big);
    if ((sum_ext >> 27) & 1U) {
        norm_sig = ((sum_ext >> 2) << 1) | ((sum_ext & 3U) != 0 ? 1U : 0U);
        norm_sig &= 0x7FFFFFFU;
        norm_exp += 1;
    } else {
        uint32_t scan_v = sum_ext & 0x7FFFFFFU;
        for (int k = 26; k >= 0; --k) {
            if (((scan_v >> 26) & 1U) == 0 && (norm_exp > 1)) {
                scan_v = (scan_v << 1) & 0x7FFFFFFU;
                norm_exp -= 1;
            }
        }
        norm_sig = scan_v;
    }

    bool g = ((norm_sig >> 2) & 1U) != 0;
    bool r = ((norm_sig >> 1) & 1U) != 0;
    bool s = (norm_sig & 1U) != 0;
    bool ru = g && (r || s || (((norm_sig >> 3) & 1U) != 0));
    uint32_t rounded_sig = (norm_sig >> 3) + (ru ? 1U : 0U);
    if ((rounded_sig >> 24) & 1U) {
        norm_exp += 1;
        rounded_sig >>= 1;
    }
    if (norm_exp >= 255) {
        return (res_sign << 31) | 0x7F800000U;
    } else if (norm_exp <= 1 && ((rounded_sig >> 23) & 1U) == 0) {
        return (res_sign << 31) | (rounded_sig & 0x7FFFFFU);
    }
    return (res_sign << 31) | ((static_cast<uint32_t>(norm_exp) & 0xFFU) << 23) | (rounded_sig & 0x7FFFFFU);
}

uint32_t fp32_minmax_bits(uint32_t a, uint32_t b, bool is_max) {
    uint32_t sa = (a >> 31) & 1U, sb = (b >> 31) & 1U;
    uint32_t ea = (a >> 23) & 0xFFU, eb = (b >> 23) & 0xFFU;
    uint32_t ma = a & 0x7FFFFFU, mb = b & 0x7FFFFFU;
    bool a_nan = (ea == 0xFFU) && (ma != 0);
    bool b_nan = (eb == 0xFFU) && (mb != 0);
    bool a_zero = (ea == 0) && (ma == 0);
    bool b_zero = (eb == 0) && (mb == 0);

    if (a_nan && b_nan) return FP32_CANON_QNAN;
    if (a_nan) return b;
    if (b_nan) return a;
    if (a_zero && b_zero) {
        return is_max ? ((sa & sb) << 31) : ((sa | sb) << 31);
    }
    bool a_lt_b = false;
    if (sa != sb) {
        a_lt_b = (sa != 0);
    } else if (sa == 0) {
        a_lt_b = (a & 0x7FFFFFFFU) < (b & 0x7FFFFFFFU);
    } else {
        a_lt_b = (a & 0x7FFFFFFFU) > (b & 0x7FFFFFFFU);
    }
    return is_max ? (a_lt_b ? b : a) : (a_lt_b ? a : b);
}

namespace {

uint32_t get_u32(const Sector512& s, int lane) {
    int w = lane / 2;
    int sh = (lane & 1) * 32;
    return static_cast<uint32_t>((s[w] >> sh) & 0xFFFFFFFFULL);
}

void set_u32(Sector512& s, int lane, uint32_t v) {
    int w = lane / 2;
    int sh = (lane & 1) * 32;
    uint64_t mask = 0xFFFFFFFFULL << sh;
    s[w] = (s[w] & ~mask) | (static_cast<uint64_t>(v) << sh);
}

uint16_t get_u16(const Sector512& s, int lane) {
    int w = lane / 4;
    int sh = (lane & 3) * 16;
    return static_cast<uint16_t>((s[w] >> sh) & 0xFFFFULL);
}

void set_u16(Sector512& s, int lane, uint16_t v) {
    int w = lane / 4;
    int sh = (lane & 3) * 16;
    uint64_t mask = 0xFFFFULL << sh;
    s[w] = (s[w] & ~mask) | (static_cast<uint64_t>(v) << sh);
}

uint32_t exec_int32(L2AmoOp op, uint32_t old_v, uint32_t arg_v, uint32_t cmp_v) {
    int32_t so = static_cast<int32_t>(old_v);
    int32_t sa = static_cast<int32_t>(arg_v);
    switch (op) {
        case L2AmoOp::L2_AMO_ADD:  return old_v + arg_v;
        case L2AmoOp::L2_AMO_MIN:  return (so < sa) ? old_v : arg_v;
        case L2AmoOp::L2_AMO_MAX:  return (so > sa) ? old_v : arg_v;
        case L2AmoOp::L2_AMO_AND:  return old_v & arg_v;
        case L2AmoOp::L2_AMO_OR:   return old_v | arg_v;
        case L2AmoOp::L2_AMO_XOR:  return old_v ^ arg_v;
        case L2AmoOp::L2_AMO_SWAP: return arg_v;
        case L2AmoOp::L2_AMO_CAS:  return (old_v == cmp_v) ? arg_v : old_v;
        default:                   return old_v;
    }
}

uint64_t exec_int64(L2AmoOp op, uint64_t old_v, uint64_t arg_v, uint64_t cmp_v) {
    int64_t so = static_cast<int64_t>(old_v);
    int64_t sa = static_cast<int64_t>(arg_v);
    switch (op) {
        case L2AmoOp::L2_AMO_ADD:  return old_v + arg_v;
        case L2AmoOp::L2_AMO_MIN:  return (so < sa) ? old_v : arg_v;
        case L2AmoOp::L2_AMO_MAX:  return (so > sa) ? old_v : arg_v;
        case L2AmoOp::L2_AMO_AND:  return old_v & arg_v;
        case L2AmoOp::L2_AMO_OR:   return old_v | arg_v;
        case L2AmoOp::L2_AMO_XOR:  return old_v ^ arg_v;
        case L2AmoOp::L2_AMO_SWAP: return arg_v;
        case L2AmoOp::L2_AMO_CAS:  return (old_v == cmp_v) ? arg_v : old_v;
        default:                   return old_v;
    }
}

uint32_t exec_fp32(L2AmoOp op, uint32_t old_v, uint32_t arg_v, uint32_t cmp_v) {
    switch (op) {
        case L2AmoOp::L2_AMO_ADD:  return fp32_add_rne_bits(old_v, arg_v);
        case L2AmoOp::L2_AMO_MIN:  return fp32_minmax_bits(old_v, arg_v, false);
        case L2AmoOp::L2_AMO_MAX:  return fp32_minmax_bits(old_v, arg_v, true);
        case L2AmoOp::L2_AMO_SWAP: return arg_v;
        case L2AmoOp::L2_AMO_CAS:  return (old_v == cmp_v) ? arg_v : old_v;
        default:                   return old_v;
    }
}

} // namespace

AtomicResult eval_atomic_int(L2AmoOp op, L2Dtype dtype, uint8_t byte_offset,
                             const Sector512& mem_sec, const Sector512& arg_sec, uint64_t cmp_data) {
    AtomicResult r;
    r.old_sector = mem_sec;
    r.new_sector = mem_sec;
    if (dtype == L2Dtype::L2_DTYPE_INT64) {
        int t64 = (byte_offset >> 3) & 7;
        uint64_t old_v = mem_sec[t64];
        r.scalar_old = old_v;
        if (op == L2AmoOp::L2_AMO_RED) {
            uint64_t sum = 0;
            for (int i = 0; i < 8; ++i) {
                uint64_t ps = mem_sec[i] + arg_sec[i];
                r.new_sector[i] = ps;
                sum += ps;
            }
            r.new_sector[t64] = sum;
            r.word_we = 0xFF;
        } else {
            r.new_sector[t64] = exec_int64(op, old_v, arg_sec[t64], cmp_data);
            r.word_we = static_cast<uint8_t>(1U << t64);
        }
    } else {
        int t32 = (byte_offset >> 2) & 15;
        uint32_t old_v = get_u32(mem_sec, t32);
        r.scalar_old = old_v;
        if (op == L2AmoOp::L2_AMO_RED) {
            uint32_t sum = 0;
            for (int i = 0; i < 16; ++i) {
                uint32_t ps = get_u32(mem_sec, i) + get_u32(arg_sec, i);
                set_u32(r.new_sector, i, ps);
                sum += ps;
            }
            set_u32(r.new_sector, t32, sum);
            r.word_we = 0xFF;
        } else {
            set_u32(r.new_sector, t32, exec_int32(op, old_v, get_u32(arg_sec, t32), static_cast<uint32_t>(cmp_data)));
            r.word_we = static_cast<uint8_t>(1U << (t32 >> 1));
        }
    }
    return r;
}

AtomicResult eval_atomic_fp(L2AmoOp op, L2Dtype dtype, uint8_t byte_offset,
                            const Sector512& mem_sec, const Sector512& arg_sec, uint64_t cmp_data) {
    AtomicResult r;
    r.old_sector = mem_sec;
    r.new_sector = mem_sec;
    int t16 = (byte_offset >> 1) & 31;
    int t32 = (byte_offset >> 2) & 15;

    if (dtype == L2Dtype::L2_DTYPE_FP16) {
        if (op == L2AmoOp::L2_AMO_RED) {
            std::array<uint32_t, 32> pair_sum = {};
            for (int i = 0; i < 32; ++i) {
                pair_sum[i] = fp32_add_rne_bits(fp16_to_fp32_bits(get_u16(mem_sec, i)),
                                                fp16_to_fp32_bits(get_u16(arg_sec, i)));
                set_u16(r.new_sector, i, fp32_to_fp16_rne_bits(pair_sum[i]));
            }
            std::array<uint32_t, 16> l1 = {};
            std::array<uint32_t, 8>  l2 = {};
            std::array<uint32_t, 4>  l3 = {};
            std::array<uint32_t, 2>  l4 = {};
            for (int i = 0; i < 16; ++i) l1[i] = fp32_add_rne_bits(pair_sum[2 * i], pair_sum[2 * i + 1]);
            for (int i = 0; i < 8; ++i)  l2[i] = fp32_add_rne_bits(l1[2 * i], l1[2 * i + 1]);
            for (int i = 0; i < 4; ++i)  l3[i] = fp32_add_rne_bits(l2[2 * i], l2[2 * i + 1]);
            for (int i = 0; i < 2; ++i)  l4[i] = fp32_add_rne_bits(l3[2 * i], l3[2 * i + 1]);
            uint16_t red16 = fp32_to_fp16_rne_bits(fp32_add_rne_bits(l4[0], l4[1]));
            set_u16(r.new_sector, t16, red16);
            r.scalar_old = get_u16(mem_sec, t16);
            r.word_we = 0xFF;
        } else {
            uint16_t old_h = get_u16(mem_sec, t16);
            uint16_t arg_h = get_u16(arg_sec, t16);
            uint16_t res_h = old_h;
            if (op == L2AmoOp::L2_AMO_CAS) {
                res_h = (old_h == static_cast<uint16_t>(cmp_data & 0xFFFFU)) ? arg_h : old_h;
            } else if (op == L2AmoOp::L2_AMO_SWAP) {
                res_h = arg_h;
            } else {
                uint32_t res32 = exec_fp32(op, fp16_to_fp32_bits(old_h), fp16_to_fp32_bits(arg_h), 0);
                res_h = fp32_to_fp16_rne_bits(res32);
            }
            set_u16(r.new_sector, t16, res_h);
            r.scalar_old = old_h;
            r.word_we = static_cast<uint8_t>(1U << (t16 >> 2));
        }
    } else if (dtype == L2Dtype::L2_DTYPE_BF16) {
        if (op == L2AmoOp::L2_AMO_RED) {
            std::array<uint32_t, 32> pair_sum = {};
            for (int i = 0; i < 32; ++i) {
                pair_sum[i] = fp32_add_rne_bits(bf16_to_fp32_bits(get_u16(mem_sec, i)),
                                                bf16_to_fp32_bits(get_u16(arg_sec, i)));
                set_u16(r.new_sector, i, fp32_to_bf16_rne_bits(pair_sum[i]));
            }
            std::array<uint32_t, 16> l1 = {};
            std::array<uint32_t, 8>  l2 = {};
            std::array<uint32_t, 4>  l3 = {};
            std::array<uint32_t, 2>  l4 = {};
            for (int i = 0; i < 16; ++i) l1[i] = fp32_add_rne_bits(pair_sum[2 * i], pair_sum[2 * i + 1]);
            for (int i = 0; i < 8; ++i)  l2[i] = fp32_add_rne_bits(l1[2 * i], l1[2 * i + 1]);
            for (int i = 0; i < 4; ++i)  l3[i] = fp32_add_rne_bits(l2[2 * i], l2[2 * i + 1]);
            for (int i = 0; i < 2; ++i)  l4[i] = fp32_add_rne_bits(l3[2 * i], l3[2 * i + 1]);
            uint16_t red16 = fp32_to_bf16_rne_bits(fp32_add_rne_bits(l4[0], l4[1]));
            set_u16(r.new_sector, t16, red16);
            r.scalar_old = get_u16(mem_sec, t16);
            r.word_we = 0xFF;
        } else {
            uint16_t old_b = get_u16(mem_sec, t16);
            uint16_t arg_b = get_u16(arg_sec, t16);
            uint16_t res_b = old_b;
            if (op == L2AmoOp::L2_AMO_CAS) {
                res_b = (old_b == static_cast<uint16_t>(cmp_data & 0xFFFFU)) ? arg_b : old_b;
            } else if (op == L2AmoOp::L2_AMO_SWAP) {
                res_b = arg_b;
            } else {
                uint32_t res32 = exec_fp32(op, bf16_to_fp32_bits(old_b), bf16_to_fp32_bits(arg_b), 0);
                res_b = fp32_to_bf16_rne_bits(res32);
            }
            set_u16(r.new_sector, t16, res_b);
            r.scalar_old = old_b;
            r.word_we = static_cast<uint8_t>(1U << (t16 >> 2));
        }
    } else {
        if (op == L2AmoOp::L2_AMO_RED) {
            std::array<uint32_t, 16> pair_sum = {};
            for (int i = 0; i < 16; ++i) {
                pair_sum[i] = fp32_add_rne_bits(get_u32(mem_sec, i), get_u32(arg_sec, i));
                set_u32(r.new_sector, i, pair_sum[i]);
            }
            std::array<uint32_t, 8> l1 = {};
            std::array<uint32_t, 4> l2 = {};
            std::array<uint32_t, 2> l3 = {};
            for (int i = 0; i < 8; ++i) l1[i] = fp32_add_rne_bits(pair_sum[2 * i], pair_sum[2 * i + 1]);
            for (int i = 0; i < 4; ++i) l2[i] = fp32_add_rne_bits(l1[2 * i], l1[2 * i + 1]);
            for (int i = 0; i < 2; ++i) l3[i] = fp32_add_rne_bits(l2[2 * i], l2[2 * i + 1]);
            set_u32(r.new_sector, t32, fp32_add_rne_bits(l3[0], l3[1]));
            r.scalar_old = get_u32(mem_sec, t32);
            r.word_we = 0xFF;
        } else {
            uint32_t old_f = get_u32(mem_sec, t32);
            uint32_t arg_f = get_u32(arg_sec, t32);
            set_u32(r.new_sector, t32, exec_fp32(op, old_f, arg_f, static_cast<uint32_t>(cmp_data)));
            r.scalar_old = old_f;
            r.word_we = static_cast<uint8_t>(1U << (t32 >> 1));
        }
    }
    return r;
}

void KahanState::step_fp32(uint32_t operand_bits, bool first_term) {
    if (first_term) {
        sum  = operand_bits;
        comp = 0;
        return;
    }
    uint32_t y = fp32_add_rne_bits(operand_bits, comp ^ 0x80000000U);
    uint32_t t = fp32_add_rne_bits(sum, y);
    uint32_t diff_t_sum = fp32_add_rne_bits(t, sum ^ 0x80000000U);
    comp = fp32_add_rne_bits(diff_t_sum, y ^ 0x80000000U);
    sum  = t;
}

// -----------------------------------------------------------------------------
// BDI / Zero / Repeat64 Cacheline Codec
// -----------------------------------------------------------------------------
namespace {
uint8_t crc8_step(uint8_t crc, uint8_t b) {
    uint8_t c = static_cast<uint8_t>(crc ^ b);
    for (int i = 0; i < 8; ++i) {
        c = (c & 0x80U) ? static_cast<uint8_t>(((c << 1) ^ 0x07U) & 0xFFU)
                        : static_cast<uint8_t>((c << 1) & 0xFFU);
    }
    return c;
}
} // namespace

uint8_t l2_line_crc8(const Sector512& sec) {
    uint8_t c = 0xFFU;
    for (int w = 0; w < 8; ++w) {
        uint64_t wd = sec[w];
        uint8_t folded = 0;
        for (int k = 0; k < 8; ++k) {
            folded ^= static_cast<uint8_t>((wd >> (k * 8)) & 0xFFU);
        }
        c = crc8_step(c, folded);
    }
    return c;
}

CodecEncoded l2_line_encode(const Sector512& sec, bool allow_zero, bool allow_rep64, bool allow_bdi) {
    CodecEncoded out;
    out.crc8 = l2_line_crc8(sec);
    bool all_zero = true;
    bool all_eq   = true;
    bool bdi_ok   = true;
    int64_t base  = static_cast<int64_t>(sec[0]);
    for (int w = 0; w < 8; ++w) {
        if (sec[w] != 0ULL) all_zero = false;
        if (sec[w] != sec[0]) all_eq = false;
        int64_t delta = static_cast<int64_t>(sec[w]) - base;
        if (delta < -32768 || delta > 32767) bdi_ok = false;
    }
    if (allow_zero && all_zero) {
        out.mode       = 0;
        out.comp_bytes = 1;
        out.comp_data  = {};
    } else if (allow_rep64 && all_eq) {
        out.mode         = 1;
        out.comp_bytes   = 9;
        out.comp_data    = {};
        out.comp_data[0] = sec[0];
    } else if (allow_bdi && bdi_ok) {
        out.mode         = 2;
        out.comp_bytes   = 25;
        out.comp_data    = {};
        out.comp_data[0] = sec[0];
        for (int w = 0; w < 8; ++w) {
            int16_t d16 = static_cast<int16_t>(static_cast<int64_t>(sec[w]) - base);
            set_u16(out.comp_data, 4 + w, static_cast<uint16_t>(d16));
        }
    } else {
        out.mode       = 3;
        out.comp_bytes = 64;
        out.comp_data  = sec;
    }
    return out;
}

bool l2_line_decode(const CodecEncoded& enc, Sector512& out_sec) {
    switch (enc.mode) {
        case 0:
            if (enc.comp_bytes != 1) return false;
            out_sec = {};
            return true;
        case 1:
            if (enc.comp_bytes != 9) return false;
            for (int w = 0; w < 8; ++w) out_sec[w] = enc.comp_data[0];
            return true;
        case 2: {
            if (enc.comp_bytes != 25) return false;
            int64_t base = static_cast<int64_t>(enc.comp_data[0]);
            for (int w = 0; w < 8; ++w) {
                int16_t d16 = static_cast<int16_t>(get_u16(enc.comp_data, 4 + w));
                out_sec[w] = static_cast<uint64_t>(base + static_cast<int64_t>(d16));
            }
            return true;
        }
        case 3:
            if (enc.comp_bytes != 64) return false;
            out_sec = enc.comp_data;
            return true;
        default:
            return false;
    }
}

// -----------------------------------------------------------------------------
// CRC-16-CCITT, CRC-32C, GF(2^8) RS-FEC, SipHash-2-4, Go-Back-N
// -----------------------------------------------------------------------------
uint16_t ucie_crc16_step(uint16_t crc_in, uint8_t byte_in) {
    uint16_t c = static_cast<uint16_t>(crc_in ^ (static_cast<uint16_t>(byte_in) << 8));
    for (int b = 0; b < 8; ++b) {
        if (c & 0x8000U) {
            c = static_cast<uint16_t>((c << 1) ^ UCIE_CRC16_POLY);
        } else {
            c = static_cast<uint16_t>(c << 1);
        }
    }
    return c;
}

uint16_t ucie_crc16_64b(uint64_t data64) {
    uint16_t c = 0xFFFFU;
    for (int idx = 7; idx >= 0; --idx) {
        c = ucie_crc16_step(c, static_cast<uint8_t>((data64 >> (idx * 8)) & 0xFFU));
    }
    return c;
}

uint32_t ucie_crc32_step(uint32_t crc_in, uint8_t byte_in) {
    uint32_t c = crc_in ^ (static_cast<uint32_t>(byte_in) << 24);
    for (int b = 0; b < 8; ++b) {
        if (c & 0x80000000U) {
            c = (c << 1) ^ UCIE_CRC32_POLY;
        } else {
            c = (c << 1);
        }
    }
    return c;
}

uint32_t ucie_crc32_64b(uint64_t data64) {
    uint32_t c = 0xFFFFFFFFU;
    for (int idx = 7; idx >= 0; --idx) {
        c = ucie_crc32_step(c, static_cast<uint8_t>((data64 >> (idx * 8)) & 0xFFU));
    }
    return c ^ 0xFFFFFFFFU;
}

uint32_t ucie_crc32_512b(const Sector512& data512) {
    uint32_t c = 0xFFFFFFFFU;
    for (int idx = 63; idx >= 0; --idx) {
        int w = idx / 8;
        int sh = (idx % 8) * 8;
        uint8_t byte = static_cast<uint8_t>((data512[w] >> sh) & 0xFFU);
        c = ucie_crc32_step(c, byte);
    }
    return c ^ 0xFFFFFFFFU;
}

uint32_t ucie_flit_crc32(const std::array<Sector512, 4>& slots, UcieFecMode mode) {
    uint32_t sc[4];
    for (int s = 0; s < 4; ++s) {
        sc[s] = ucie_crc32_512b(slots[s]);
    }
    uint8_t digest[16];
    for (int b = 0; b < 4; ++b) {
        digest[12 + b] = static_cast<uint8_t>((sc[0] >> (b * 8)) & 0xFFU);
        digest[8 + b]  = static_cast<uint8_t>((sc[1] >> (b * 8)) & 0xFFU);
        digest[4 + b]  = static_cast<uint8_t>((sc[2] >> (b * 8)) & 0xFFU);
        digest[0 + b]  = static_cast<uint8_t>((sc[3] >> (b * 8)) & 0xFFU);
    }
    uint32_t folded = 0xFFFFFFFFU;
    for (int b = 15; b >= 0; --b) {
        folded = ucie_crc32_step(folded, digest[b]);
    }
    uint32_t salt = 0;
    if (mode == UcieFecMode::UCIE_FEC_LITE) salt = 0x0000A55AU;
    else if (mode == UcieFecMode::UCIE_FEC_FULL) salt = 0x00005AA5U;
    return (folded ^ 0xFFFFFFFFU) ^ salt;
}

uint8_t gf256_mul(uint8_t a, uint8_t b) {
    uint8_t p = 0;
    for (int i = 0; i < 8; ++i) {
        if (b & 1U) p ^= a;
        bool hi = (a & 0x80U) != 0;
        a = static_cast<uint8_t>(a << 1);
        if (hi) a ^= RS_GF_PRIM_POLY;
        b >>= 1;
    }
    return p;
}

uint16_t rs_encode_t1(const std::array<uint8_t, 16>& msg) {
    uint8_t r0 = 0, r1 = 0;
    for (int idx = 15; idx >= 0; --idx) {
        uint8_t fb = static_cast<uint8_t>(msg[idx] ^ r1);
        r1 = static_cast<uint8_t>(r0 ^ gf256_mul(fb, 0x03U));
        r0 = gf256_mul(fb, 0x02U);
    }
    return static_cast<uint16_t>((static_cast<uint16_t>(r1) << 8) | r0);
}

uint32_t rs_encode_t2(const std::array<uint8_t, 16>& msg) {
    uint8_t r0 = 0, r1 = 0, r2 = 0, r3 = 0;
    for (int idx = 15; idx >= 0; --idx) {
        uint8_t fb = static_cast<uint8_t>(msg[idx] ^ r3);
        r3 = static_cast<uint8_t>(r2 ^ gf256_mul(fb, 0x0FU));
        r2 = static_cast<uint8_t>(r1 ^ gf256_mul(fb, 0x36U));
        r1 = static_cast<uint8_t>(r0 ^ gf256_mul(fb, 0x78U));
        r0 = gf256_mul(fb, 0x40U);
    }
    return (static_cast<uint32_t>(r3) << 24) |
           (static_cast<uint32_t>(r2) << 16) |
           (static_cast<uint32_t>(r1) << 8) |
            static_cast<uint32_t>(r0);
}

bool rs_decode_t2(std::array<uint8_t, 16>& msg, uint32_t parity, int& errors_corrected) {
    errors_corrected = 0;
    std::array<uint8_t, 20> cw = {};
    cw[0] = static_cast<uint8_t>(parity & 0xFFU);
    cw[1] = static_cast<uint8_t>((parity >> 8) & 0xFFU);
    cw[2] = static_cast<uint8_t>((parity >> 16) & 0xFFU);
    cw[3] = static_cast<uint8_t>((parity >> 24) & 0xFFU);
    for (int i = 0; i < 16; ++i) cw[4 + i] = msg[i];

    uint8_t s[4] = {};
    for (int r = 0; r < 4; ++r) {
        uint8_t alpha = gf256_pow(2, r);
        uint8_t acc = 0;
        for (int pos = 19; pos >= 0; --pos) {
            acc = static_cast<uint8_t>(gf256_mul(acc, alpha) ^ cw[pos]);
        }
        s[r] = acc;
    }
    if ((s[0] | s[1] | s[2] | s[3]) == 0) {
        return true;
    }

    // Try single-error correction first
    uint8_t lam1_single = (s[0] != 0) ? gf256_mul(s[1], gf256_inv(s[0])) : 0;
    bool single_match = (s[0] != 0) &&
                        (gf256_mul(s[1], lam1_single) == s[2]) &&
                        (gf256_mul(s[2], lam1_single) == s[3]);
    if (single_match) {
        for (int pos = 0; pos < 20; ++pos) {
            if (gf256_pow(2, pos) == lam1_single) {
                cw[pos] ^= s[0];
                errors_corrected = 1;
                for (int i = 0; i < 16; ++i) msg[i] = cw[4 + i];
                return true;
            }
        }
        return false;
    }

    // Two-error Peterson-Gorenstein-Zierler solver
    uint8_t det = static_cast<uint8_t>(gf256_mul(s[0], s[2]) ^ gf256_mul(s[1], s[1]));
    if (det == 0) return false;
    uint8_t inv_det = gf256_inv(det);
    uint8_t l1 = gf256_mul(static_cast<uint8_t>(gf256_mul(s[1], s[2]) ^ gf256_mul(s[0], s[3])), inv_det);
    uint8_t l2 = gf256_mul(static_cast<uint8_t>(gf256_mul(s[1], s[3]) ^ gf256_mul(s[2], s[2])), inv_det);

    std::vector<int> err_pos;
    for (int pos = 0; pos < 20; ++pos) {
        uint8_t xinv = gf256_pow(2, (255 - pos) % 255);
        uint8_t eval = static_cast<uint8_t>(1U ^ gf256_mul(l1, xinv) ^ gf256_mul(l2, gf256_mul(xinv, xinv)));
        if (eval == 0) err_pos.push_back(pos);
    }
    if (err_pos.size() != 2) return false;
    uint8_t x0 = gf256_pow(2, err_pos[0]);
    uint8_t x1 = gf256_pow(2, err_pos[1]);
    uint8_t denom = static_cast<uint8_t>(x0 ^ x1);
    if (denom == 0) return false;
    uint8_t e1 = gf256_mul(static_cast<uint8_t>(s[1] ^ gf256_mul(s[0], x0)), gf256_inv(denom));
    uint8_t e0 = static_cast<uint8_t>(s[0] ^ e1);
    cw[err_pos[0]] ^= e0;
    cw[err_pos[1]] ^= e1;
    errors_corrected = 2;
    for (int i = 0; i < 16; ++i) msg[i] = cw[4 + i];
    return true;
}

uint64_t siphash_2_4(uint64_t k0, uint64_t k1, const std::array<uint64_t, 8>& msg, uint64_t nonce, uint8_t seq) {
    uint64_t v0 = 0x736F6D6570736575ULL ^ k0;
    uint64_t v1 = 0x646F72616E646F6DULL ^ k1;
    uint64_t v2 = 0x6C7967656E657261ULL ^ k0;
    uint64_t v3 = 0x7465646279746573ULL ^ k1;

    auto feed = [&](uint64_t m) {
        v3 ^= m;
        sip_round(v0, v1, v2, v3);
        sip_round(v0, v1, v2, v3);
        v0 ^= m;
    };

    feed(nonce ^ (static_cast<uint64_t>(seq) << 56));
    for (int i = 0; i < 8; ++i) {
        feed(msg[i]);
    }
    feed(72ULL << 56);
    v2 ^= 0xFFULL;
    for (int r = 0; r < 4; ++r) {
        sip_round(v0, v1, v2, v3);
    }
    return v0 ^ v1 ^ v2 ^ v3;
}

bool GoBackNModel::seq_in_window(uint8_t ack_seq, uint8_t cand_seq, uint8_t head_seq) {
    uint8_t span_head = static_cast<uint8_t>(head_seq - ack_seq);
    uint8_t span_cand = static_cast<uint8_t>(cand_seq - ack_seq);
    return span_cand < span_head;
}

bool GoBackNModel::push_tx(uint8_t& out_seq) {
    if (inflight_seqs.size() >= capacity) return false;
    out_seq = tx_next_seq;
    inflight_seqs.push_back(out_seq);
    tx_next_seq = static_cast<uint8_t>(tx_next_seq + 1U);
    return true;
}

bool GoBackNModel::rx_frame(uint8_t seq, bool crc_ok) {
    if (!crc_ok || seq != rx_exp_seq) {
        return false;
    }
    rx_exp_seq = static_cast<uint8_t>(rx_exp_seq + 1U);
    return true;
}

size_t GoBackNModel::apply_ack(uint8_t ack_seq) {
    if (inflight_seqs.empty() || ack_seq == tx_ack_seq) return 0;
    if (!seq_in_window(tx_ack_seq, ack_seq, static_cast<uint8_t>(tx_next_seq + 1U))) return 0;
    uint8_t delta = static_cast<uint8_t>(ack_seq - tx_ack_seq);
    if (delta > inflight_seqs.size()) return 0;
    inflight_seqs.erase(inflight_seqs.begin(), inflight_seqs.begin() + delta);
    tx_ack_seq = ack_seq;
    return delta;
}

size_t GoBackNModel::replay_from(uint8_t nak_seq) {
    if (inflight_seqs.empty()) return 0;
    if (!seq_in_window(tx_ack_seq, nak_seq, tx_next_seq)) return 0;
    uint8_t offset = static_cast<uint8_t>(nak_seq - tx_ack_seq);
    if (offset >= inflight_seqs.size()) return 0;
    return inflight_seqs.size() - offset;
}

// -----------------------------------------------------------------------------
// MOESI Coherence Directory & Golden Memory Checker
// -----------------------------------------------------------------------------
void MoesiGoldenChecker::init_backing_sector(uint64_t sector_addr, const Sector512& data) {
    uint64_t a = align_sector(sector_addr);
    backing_mem_[a] = data;
    if (arch_mem_.find(a) == arch_mem_.end()) {
        arch_mem_[a] = data;
    }
}

Sector512 MoesiGoldenChecker::read_backing_sector(uint64_t sector_addr) const {
    uint64_t a = align_sector(sector_addr);
    auto it = backing_mem_.find(a);
    if (it == backing_mem_.end()) return Sector512{};
    return it->second;
}

void MoesiGoldenChecker::write_backing_sector(uint64_t sector_addr, const Sector512& data) {
    uint64_t a = align_sector(sector_addr);
    backing_mem_[a] = data;
}

bool MoesiGoldenChecker::check_swmr_line(uint64_t sector_addr, std::string* err_msg) const {
    uint64_t a = align_sector(sector_addr);
    auto it = node_caches_.find(a);
    if (it == node_caches_.end()) return true;

    int writers = 0;
    int owners  = 0;
    int readers = 0;
    for (int n = 0; n < num_nodes_ && n < 16; ++n) {
        const GoldenCacheLine& cl = it->second[n];
        switch (cl.state) {
            case MoesiStable::MOESI_M:
                ++writers;
                ++owners;
                ++readers;
                break;
            case MoesiStable::MOESI_E:
                ++writers;
                ++owners;
                ++readers;
                break;
            case MoesiStable::MOESI_O:
                ++owners;
                ++readers;
                break;
            case MoesiStable::MOESI_S:
                ++readers;
                break;
            case MoesiStable::MOESI_I:
            default:
                break;
        }
    }
    if (writers > 1 || (writers == 1 && readers > 1) || owners > 1) {
        if (err_msg) {
            std::ostringstream oss;
            oss << "SWMR violation at addr=0x" << std::hex << a
                << std::dec << " writers=" << writers << " owners=" << owners << " readers=" << readers;
            *err_msg = oss.str();
        }
        return false;
    }
    return true;
}

void MoesiGoldenChecker::on_node_grant(uint8_t node_id, uint64_t sector_addr, MoesiStable new_state,
                                       const Sector512& data, bool dirty) {
    if (node_id >= 16) return;
    uint64_t a = align_sector(sector_addr);
    auto& arr = node_caches_[a];
    if (new_state == MoesiStable::MOESI_M || new_state == MoesiStable::MOESI_E) {
        for (int n = 0; n < 16; ++n) {
            if (n != node_id) {
                arr[n].state = MoesiStable::MOESI_I;
                arr[n].dirty = false;
            }
        }
    } else if (new_state == MoesiStable::MOESI_S) {
        for (int n = 0; n < 16; ++n) {
            if (n != node_id) {
                if (arr[n].state == MoesiStable::MOESI_M) {
                    arr[n].state = MoesiStable::MOESI_O;
                } else if (arr[n].state == MoesiStable::MOESI_E) {
                    arr[n].state = MoesiStable::MOESI_S;
                }
            }
        }
    }
    arr[node_id].state       = new_state;
    arr[node_id].sector_data = data;
    arr[node_id].dirty       = dirty;
    arch_mem_[a]             = data;
}

void MoesiGoldenChecker::on_node_snoop_downgrade(uint8_t node_id, uint64_t sector_addr, MoesiStable new_state) {
    if (node_id >= 16) return;
    uint64_t a = align_sector(sector_addr);
    auto& arr = node_caches_[a];
    arr[node_id].state = new_state;
    if (new_state == MoesiStable::MOESI_I || new_state == MoesiStable::MOESI_S) {
        arr[node_id].dirty = false;
    }
}

void MoesiGoldenChecker::on_node_writeback(uint8_t node_id, uint64_t sector_addr, const Sector512& data, bool dirty) {
    if (node_id >= 16) return;
    uint64_t a = align_sector(sector_addr);
    auto& arr = node_caches_[a];
    arr[node_id].state = MoesiStable::MOESI_I;
    arr[node_id].dirty = false;
    if (dirty) {
        arr[node_id].sector_data = data;
        arch_mem_[a] = data;
    }
}

void MoesiGoldenChecker::on_atomic_commit(uint64_t sector_addr, const Sector512& new_data) {
    uint64_t a = align_sector(sector_addr);
    auto& arr = node_caches_[a];
    for (int n = 0; n < 16; ++n) {
        arr[n].state = MoesiStable::MOESI_I;
        arr[n].dirty = false;
    }
    arch_mem_[a] = new_data;
}

bool MoesiGoldenChecker::verify_sector_value(uint64_t sector_addr, const Sector512& observed, std::string* err_msg) const {
    Sector512 exp = golden_latest_sector(sector_addr);
    for (int w = 0; w < 8; ++w) {
        if (exp[w] != observed[w]) {
            if (err_msg) {
                std::ostringstream oss;
                oss << "Data mismatch at addr=0x" << std::hex << align_sector(sector_addr)
                    << " word=" << std::dec << w << " exp=0x" << std::hex << exp[w]
                    << " got=0x" << observed[w];
                *err_msg = oss.str();
            }
            return false;
        }
    }
    return true;
}

Sector512 MoesiGoldenChecker::golden_latest_sector(uint64_t sector_addr) const {
    uint64_t a = align_sector(sector_addr);
    auto it = arch_mem_.find(a);
    if (it != arch_mem_.end()) return it->second;
    return read_backing_sector(a);
}

void MoesiGoldenChecker::reset() {
    backing_mem_.clear();
    arch_mem_.clear();
    node_caches_.clear();
}

// -----------------------------------------------------------------------------
// Extended Fabric, Directory & UCIe Reference Models
// -----------------------------------------------------------------------------
void TokenBucketShaper::refill_tick() {
    uint32_t c_next = static_cast<uint32_t>(cir_tokens) + cir_step;
    uint32_t p_next = static_cast<uint32_t>(pir_tokens) + pir_step;
    cir_tokens = static_cast<uint16_t>(std::min<uint32_t>(c_next, cbs_max));
    pir_tokens = static_cast<uint16_t>(std::min<uint32_t>(p_next, pbs_max));
}

bool TokenBucketShaper::try_consume(uint16_t cost, bool allow_excess) {
    if (cir_tokens >= cost) {
        cir_tokens = static_cast<uint16_t>(cir_tokens - cost);
        if (pir_tokens >= cost) {
            pir_tokens = static_cast<uint16_t>(pir_tokens - cost);
        } else {
            pir_tokens = 0;
        }
        return true;
    }
    if (allow_excess && pir_tokens >= cost) {
        pir_tokens = static_cast<uint16_t>(pir_tokens - cost);
        return true;
    }
    return false;
}

void AgeMatrixArbiterRef::reset() {
    for (int i = 0; i < MAX_CLIENTS; ++i) {
        for (int j = 0; j < MAX_CLIENTS; ++j) {
            age_mat[i][j] = (i < j);
        }
    }
}

int AgeMatrixArbiterRef::arbitrate(uint16_t req_mask) {
    int winner = -1;
    for (int i = 0; i < MAX_CLIENTS; ++i) {
        if (((req_mask >> i) & 1U) == 0U) continue;
        bool older_exists = false;
        for (int j = 0; j < MAX_CLIENTS; ++j) {
            if (i != j && ((req_mask >> j) & 1U) != 0U && age_mat[j][i]) {
                older_exists = true;
                break;
            }
        }
        if (!older_exists) {
            winner = i;
            break;
        }
    }
    if (winner >= 0) {
        for (int j = 0; j < MAX_CLIENTS; ++j) {
            if (j != winner) {
                age_mat[winner][j] = false;
                age_mat[j][winner] = true;
            }
        }
    }
    return winner;
}

bool PacketRobRef::insert(uint8_t seq, uint64_t tag) {
    if (slots.empty()) return false;
    uint8_t offset = static_cast<uint8_t>(seq - head_seq);
    if (offset >= slots.size()) return false;
    size_t idx = seq % slots.size();
    if (slots[idx].valid) return false;
    slots[idx].valid = true;
    slots[idx].seq   = seq;
    slots[idx].tag   = tag;
    return true;
}

bool PacketRobRef::pop_in_order(uint8_t& out_seq, uint64_t& out_tag) {
    if (slots.empty()) return false;
    size_t idx = head_seq % slots.size();
    if (!slots[idx].valid || slots[idx].seq != head_seq) return false;
    out_seq = slots[idx].seq;
    out_tag = slots[idx].tag;
    slots[idx].valid = false;
    head_seq = static_cast<uint8_t>(head_seq + 1U);
    return true;
}

size_t SpecSnoopPredictorRef::hash_addr(uint64_t addr) {
    return static_cast<size_t>(((addr >> 7) ^ (addr >> 13)) & 63ULL);
}

SpecPredClass SpecSnoopPredictorRef::predict(uint64_t addr, uint8_t& hint_owner) const {
    size_t idx = hash_addr(addr);
    hint_owner = last_owner[idx];
    uint8_t c  = counters[idx] & 3U;
    return static_cast<SpecPredClass>(c);
}

void SpecSnoopPredictorRef::train(uint64_t addr, bool was_dirty_hit, uint8_t actual_owner) {
    size_t idx = hash_addr(addr);
    if (was_dirty_hit) {
        if (counters[idx] < 3U) ++counters[idx];
        last_owner[idx] = actual_owner;
    } else {
        if (counters[idx] > 0U) --counters[idx];
    }
}

void LaneRepairAllocatorRef::reset() {
    for (int i = 0; i < LOG_LANES; ++i) {
        map_phys[i] = static_cast<uint8_t>(i);
    }
}

bool LaneRepairAllocatorRef::compute_bijective_remap(uint64_t bad_log_mask, uint8_t bad_spare_mask) {
    reset();
    std::vector<int> free_spares;
    for (int s = 0; s < SPARE_LANES; ++s) {
        if (((bad_spare_mask >> s) & 1U) == 0U) {
            free_spares.push_back(LOG_LANES + s);
        }
    }
    size_t sp_idx = 0;
    for (int l = 0; l < LOG_LANES; ++l) {
        if ((bad_log_mask >> l) & 1ULL) {
            if (sp_idx >= free_spares.size()) return false;
            map_phys[l] = static_cast<uint8_t>(free_spares[sp_idx++]);
        }
    }
    return is_bijective();
}

bool LaneRepairAllocatorRef::is_bijective() const {
    std::array<bool, LOG_LANES + SPARE_LANES> seen{};
    for (int l = 0; l < LOG_LANES; ++l) {
        uint8_t p = map_phys[l];
        if (p >= LOG_LANES + SPARE_LANES || seen[p]) return false;
        seen[p] = true;
    }
    return true;
}

NocFlit CoherencyBridgeCodecRef::encode_req(const CohReq& req, uint8_t die_id, bool dual_die_en) {
    NocFlit f{};
    bool has_w = (req.op == CohReqOp::COH_REQ_PUTO || req.op == CohReqOp::COH_REQ_PUTM ||
                  req.op == CohReqOp::COH_REQ_ATOMIC || req.op == CohReqOp::COH_REQ_TENSOR_RED);
    uint8_t slc = l2_hash_slice_id(req.addr, dual_die_en);
    f.valid          = req.valid;
    f.hdr.flit_type  = has_w ? NocFlitType::FLIT_HEAD : NocFlitType::FLIT_HEAD_TAIL;
    f.hdr.vn         = NocVn::VN_REQ;
    f.hdr.qos        = static_cast<NocQos>(req.qos & 3U);
    f.hdr.route_mode = NocRouteMode::ROUTE_XY;
    f.hdr.die_id     = die_id;
    f.hdr.src        = noc_node_id_to_coord(req.src_node, NOC_ARCH_MESH_X);
    f.hdr.dst        = noc_node_id_to_coord(slc, NOC_ARCH_MESH_X);
    f.hdr.pkt_id     = req.txn_id;
    f.hdr.coh_op     = static_cast<uint8_t>(req.op);
    f.hdr.poison     = req.poison;
    uint32_t words[16] = {};
    wide_set_bits(words, 16, 0, 48, req.addr);
    wide_set_bits(words, 16, 48, 5, req.src_node);
    wide_set_bits(words, 16, 53, 1, req.src_die);
    wide_set_bits(words, 16, 54, 5, static_cast<uint64_t>(req.op));
    wide_set_bits(words, 16, 59, 4, static_cast<uint64_t>(req.amo_op));
    wide_set_bits(words, 16, 63, 3, static_cast<uint64_t>(req.dtype));
    wide_set_bits(words, 16, 66, 2, req.sector_mask);
    wide_set_bits(words, 16, 68, 3, req.mig_part_id);
    wide_set_bits(words, 16, 71, 2, req.qos);
    wide_set_bits(words, 16, 73, 1, req.poison ? 1ULL : 0ULL);
    wide_set_bits(words, 16, 74, 8, req.txn_id);
    wide_set_bits(words, 16, 82, 64, req.cmp_data);
    wide_set_bits(words, 16, 146, 1, has_w ? 1ULL : 0ULL);
    f.payload        = unpack_sector(words, 16, 0);
    f.hdr.hdr_ecc    = noc_hdr_ecc_calc(f.hdr);
    f.data_ecc       = hsiao_parity(f.payload[0]);
    return f;
}

CohReq CoherencyBridgeCodecRef::decode_req(const NocFlit& head, const NocFlit* tail) {
    CohReq r{};
    uint32_t words[16] = {};
    pack_sector(words, 16, 0, head.payload);
    r.valid       = head.valid;
    r.addr        = wide_get_bits(words, 16, 0, 48);
    r.src_node    = static_cast<uint8_t>(wide_get_bits(words, 16, 48, 5));
    r.src_die     = static_cast<uint8_t>(wide_get_bits(words, 16, 53, 1));
    r.op          = static_cast<CohReqOp>(wide_get_bits(words, 16, 54, 5));
    r.amo_op      = static_cast<L2AmoOp>(wide_get_bits(words, 16, 59, 4));
    r.dtype       = static_cast<L2Dtype>(wide_get_bits(words, 16, 63, 3));
    r.sector_mask = static_cast<uint8_t>(wide_get_bits(words, 16, 66, 2));
    r.mig_part_id = static_cast<uint8_t>(wide_get_bits(words, 16, 68, 3));
    r.qos         = static_cast<uint8_t>(wide_get_bits(words, 16, 71, 2));
    r.poison      = (wide_get_bits(words, 16, 73, 1) != 0) || head.hdr.poison;
    r.txn_id      = static_cast<uint8_t>(wide_get_bits(words, 16, 74, 8));
    r.cmp_data    = wide_get_bits(words, 16, 82, 64);
    if (tail) {
        r.wdata  = tail->payload;
        r.poison = r.poison || tail->hdr.poison;
    }
    return r;
}

NocFlit CoherencyBridgeCodecRef::encode_snp(const CohSnp& snp, uint8_t src_node, uint8_t die_id) {
    NocFlit f{};
    bool is_mcast = (snp.tgt_mask != 0) && ((snp.tgt_mask & (snp.tgt_mask - 1)) != 0);
    f.valid          = snp.valid;
    f.hdr.flit_type  = NocFlitType::FLIT_HEAD_TAIL;
    f.hdr.vn         = NocVn::VN_SNP;
    f.hdr.qos        = NocQos::QOS_HIGH;
    f.hdr.route_mode = is_mcast ? NocRouteMode::ROUTE_MCAST_XY : NocRouteMode::ROUTE_XY;
    f.hdr.die_id     = die_id;
    f.hdr.src        = noc_node_id_to_coord(src_node, NOC_ARCH_MESH_X);
    f.hdr.dst        = noc_node_id_to_coord(snp.tgt_node, NOC_ARCH_MESH_X);
    f.hdr.pkt_id     = snp.txn_id;
    f.hdr.mcast_en   = is_mcast;
    f.hdr.mcast_mask = snp.tgt_mask;
    f.hdr.coh_op     = static_cast<uint8_t>(snp.snp_op);
    uint32_t words[16] = {};
    wide_set_bits(words, 16, 0, 48, snp.addr);
    wide_set_bits(words, 16, 48, 5, snp.tgt_node);
    wide_set_bits(words, 16, 53, 16, snp.tgt_mask);
    wide_set_bits(words, 16, 69, 4, static_cast<uint64_t>(snp.snp_op));
    wide_set_bits(words, 16, 73, 1, snp.need_data ? 1ULL : 0ULL);
    wide_set_bits(words, 16, 74, 8, snp.txn_id);
    wide_set_bits(words, 16, 82, 5, src_node);
    f.payload        = unpack_sector(words, 16, 0);
    f.hdr.hdr_ecc    = noc_hdr_ecc_calc(f.hdr);
    f.data_ecc       = hsiao_parity(f.payload[0]);
    return f;
}

CohSnp CoherencyBridgeCodecRef::decode_snp(const NocFlit& flit) {
    CohSnp s{};
    uint32_t words[16] = {};
    pack_sector(words, 16, 0, flit.payload);
    s.valid     = flit.valid;
    s.addr      = wide_get_bits(words, 16, 0, 48);
    s.tgt_node  = static_cast<uint8_t>(wide_get_bits(words, 16, 48, 5));
    s.tgt_mask  = static_cast<uint16_t>(wide_get_bits(words, 16, 53, 16));
    s.snp_op    = static_cast<CohSnpOp>(wide_get_bits(words, 16, 69, 4));
    s.need_data = wide_get_bits(words, 16, 73, 1) != 0;
    s.txn_id    = static_cast<uint8_t>(wide_get_bits(words, 16, 74, 8));
    return s;
}

NocFlit CoherencyBridgeCodecRef::encode_rsp(const CohRsp& rsp, uint8_t die_id) {
    NocFlit f{};
    bool has_d = (rsp.rsp_op == CohRspOp::COH_RSP_DATA_S || rsp.rsp_op == CohRspOp::COH_RSP_DATA_E ||
                  rsp.rsp_op == CohRspOp::COH_RSP_DATA_O || rsp.rsp_op == CohRspOp::COH_RSP_DATA_M ||
                  rsp.rsp_op == CohRspOp::COH_RSP_SNP_HIT_M || rsp.rsp_op == CohRspOp::COH_RSP_SNP_HIT_O);
    f.valid          = rsp.valid;
    f.hdr.flit_type  = has_d ? NocFlitType::FLIT_HEAD : NocFlitType::FLIT_HEAD_TAIL;
    f.hdr.vn         = has_d ? NocVn::VN_DAT : NocVn::VN_RSP;
    f.hdr.qos        = NocQos::QOS_CRITICAL;
    f.hdr.route_mode = NocRouteMode::ROUTE_XY;
    f.hdr.die_id     = die_id;
    f.hdr.src        = noc_node_id_to_coord(rsp.src_node, NOC_ARCH_MESH_X);
    f.hdr.dst        = noc_node_id_to_coord(rsp.dst_node, NOC_ARCH_MESH_X);
    f.hdr.pkt_id     = rsp.txn_id;
    f.hdr.coh_op     = static_cast<uint8_t>(rsp.rsp_op);
    f.hdr.poison     = rsp.poison || rsp.ecc_ue;
    uint32_t words[16] = {};
    wide_set_bits(words, 16, 0, 48, rsp.addr);
    wide_set_bits(words, 16, 48, 5, rsp.src_node);
    wide_set_bits(words, 16, 53, 5, rsp.dst_node);
    wide_set_bits(words, 16, 58, 4, static_cast<uint64_t>(rsp.rsp_op));
    wide_set_bits(words, 16, 62, 3, static_cast<uint64_t>(rsp.grant_state));
    wide_set_bits(words, 16, 65, 2, rsp.sector_mask);
    wide_set_bits(words, 16, 67, 1, rsp.dirty ? 1ULL : 0ULL);
    wide_set_bits(words, 16, 68, 1, rsp.ecc_ce ? 1ULL : 0ULL);
    wide_set_bits(words, 16, 69, 1, rsp.ecc_ue ? 1ULL : 0ULL);
    wide_set_bits(words, 16, 70, 1, rsp.poison ? 1ULL : 0ULL);
    wide_set_bits(words, 16, 71, 8, rsp.txn_id);
    f.payload        = unpack_sector(words, 16, 0);
    f.hdr.hdr_ecc    = noc_hdr_ecc_calc(f.hdr);
    f.data_ecc       = hsiao_parity(f.payload[0]);
    return f;
}

CohRsp CoherencyBridgeCodecRef::decode_rsp(const NocFlit& head, const NocFlit* tail) {
    CohRsp r{};
    uint32_t words[16] = {};
    pack_sector(words, 16, 0, head.payload);
    r.valid       = head.valid;
    r.addr        = wide_get_bits(words, 16, 0, 48);
    r.src_node    = static_cast<uint8_t>(wide_get_bits(words, 16, 48, 5));
    r.dst_node    = static_cast<uint8_t>(wide_get_bits(words, 16, 53, 5));
    r.rsp_op      = static_cast<CohRspOp>(wide_get_bits(words, 16, 58, 4));
    r.grant_state = static_cast<MoesiStable>(wide_get_bits(words, 16, 62, 3));
    r.sector_mask = static_cast<uint8_t>(wide_get_bits(words, 16, 65, 2));
    r.dirty       = wide_get_bits(words, 16, 67, 1) != 0;
    r.ecc_ce      = wide_get_bits(words, 16, 68, 1) != 0;
    r.ecc_ue      = (wide_get_bits(words, 16, 69, 1) != 0) || head.hdr.poison;
    r.poison      = (wide_get_bits(words, 16, 70, 1) != 0) || head.hdr.poison;
    r.txn_id      = static_cast<uint8_t>(wide_get_bits(words, 16, 71, 8));
    if (tail) {
        r.data   = tail->payload;
        r.ecc_ue = r.ecc_ue || tail->hdr.poison;
        r.poison = r.poison || tail->hdr.poison;
    }
    return r;
}

Sector512 CollectiveTreeRef::reduce_sectors(const std::vector<Sector512>& inputs) const {
    if (inputs.empty()) return Sector512{};
    Sector512 acc = inputs[0];
    for (size_t idx = 1; idx < inputs.size(); ++idx) {
        for (int lane = 0; lane < 16; ++lane) {
            int w  = lane / 2;
            int sh = (lane & 1) * 32;
            uint32_t a = static_cast<uint32_t>((acc[w] >> sh) & 0xFFFFFFFFULL);
            uint32_t b = static_cast<uint32_t>((inputs[idx][w] >> sh) & 0xFFFFFFFFULL);
            uint32_t r = a;
            if (dtype == L2Dtype::L2_DTYPE_FP32) {
                if (red_op == L2AmoOp::L2_AMO_ADD) r = fp32_add_rne_bits(a, b);
                else if (red_op == L2AmoOp::L2_AMO_MIN) r = fp32_minmax_bits(a, b, false);
                else if (red_op == L2AmoOp::L2_AMO_MAX) r = fp32_minmax_bits(a, b, true);
            } else {
                int32_t sa = static_cast<int32_t>(a);
                int32_t sb = static_cast<int32_t>(b);
                if (red_op == L2AmoOp::L2_AMO_ADD) r = a + b;
                else if (red_op == L2AmoOp::L2_AMO_MIN) r = (sa < sb) ? a : b;
                else if (red_op == L2AmoOp::L2_AMO_MAX) r = (sa > sb) ? a : b;
            }
            uint64_t mask = 0xFFFFFFFFULL << sh;
            acc[w] = (acc[w] & ~mask) | (static_cast<uint64_t>(r) << sh);
        }
    }
    return acc;
}

NocPort AdaptiveRouteAdvisorRef::select_port(NocCoord cur, NocCoord dst, uint16_t west_load, uint16_t east_load,
                                             uint16_t north_load, uint16_t south_load, uint8_t ecn_level,
                                             bool& used_escape) const {
    used_escape = (ecn_level >= 3U);
    if (cur == dst) return NocPort::PORT_LOCAL;
    NocPort xy_p = noc_xy_next_port(cur, dst, NocRouteMode::ROUTE_XY);
    NocPort yx_p = noc_xy_next_port(cur, dst, NocRouteMode::ROUTE_YX_ESC);
    if (used_escape || xy_p == yx_p) return used_escape ? yx_p : xy_p;

    auto port_load = [&](NocPort p) -> uint16_t {
        switch (p) {
            case NocPort::PORT_NORTH: return north_load;
            case NocPort::PORT_EAST:  return east_load;
            case NocPort::PORT_SOUTH: return south_load;
            case NocPort::PORT_WEST:  return west_load;
            default:                  return 0;
        }
    };
    if (port_load(xy_p) > port_load(yx_p) + 4U) {
        return yx_p;
    }
    return xy_p;
}

bool D2DHomeProxyRef::alloc(uint8_t txn_id, uint8_t orig_src_node, uint64_t addr) {
    size_t idx = txn_id & 31U;
    if (table[idx].valid) return false;
    table[idx].valid         = true;
    table[idx].txn_id        = txn_id;
    table[idx].orig_src_node = orig_src_node;
    table[idx].addr          = addr;
    return true;
}

bool D2DHomeProxyRef::lookup_and_retire(uint8_t txn_id, uint8_t& out_src_node, uint64_t& out_addr) {
    size_t idx = txn_id & 31U;
    if (!table[idx].valid || table[idx].txn_id != txn_id) return false;
    out_src_node = table[idx].orig_src_node;
    out_addr     = table[idx].addr;
    table[idx].valid = false;
    return true;
}

size_t D2DHomeProxyRef::active_count() const {
    size_t c = 0;
    for (const auto& e : table) {
        if (e.valid) ++c;
    }
    return c;
}

ProtoViolationCheckerRef::ViolationCode
ProtoViolationCheckerRef::check_dir_entry(const GoldenCacheLine& e, uint16_t dwell_cycles, uint16_t limit) const {
    if (dwell_cycles > limit) return ViolationCode::DWELL_TIMEOUT;
    int sh = 0;
    for (int i = 0; i < 16; ++i) {
        if ((e.sharer_mask >> i) & 1U) ++sh;
    }
    if ((e.state == MoesiStable::MOESI_M || e.state == MoesiStable::MOESI_E) && sh > 1) {
        return ViolationCode::WRITER_WITH_SH;
    }
    if (e.state == MoesiStable::MOESI_S && sh == 0) {
        return ViolationCode::EMPTY_SHARED;
    }
    if (e.has_owner && ((e.sharer_mask >> e.owner_node) & 1U) == 0U && sh > 0) {
        return ViolationCode::MULTI_OWNER;
    }
    return ViolationCode::NONE;
}

uint64_t FlitAuthRef::sign_flit(const Sector512& payload, uint8_t seq, uint64_t& out_nonce) {
    out_nonce = nonce_ctr++;
    return siphash_2_4(k0, k1, payload, out_nonce, seq);
}

bool FlitAuthRef::verify_flit(const Sector512& payload, uint8_t seq, uint64_t nonce, uint64_t tag) const {
    return siphash_2_4(k0, k1, payload, nonce, seq) == tag;
}

void D2DTsSyncRef::step_tick() {
    ++local_counter;
}

void D2DTsSyncRef::on_pong(uint64_t t1_send, uint64_t t2_remote, uint64_t t3_recv) {
    uint64_t rtt = (t3_recv >= t1_send) ? (t3_recv - t1_send) : 0ULL;
    last_rtt   = static_cast<uint16_t>(std::min<uint64_t>(rtt, 0xFFFFULL));
    offset_est = static_cast<int64_t>(t2_remote) - static_cast<int64_t>(t1_send + (rtt / 2ULL));
    locked     = true;
}

bool MigPartitionRef::way_allowed(uint8_t part_id, uint8_t way) const {
    uint16_t m = part_way_masks[part_id & 7U];
    if (m == 0U) return true;
    return ((m >> (way & 15U)) & 1U) != 0U;
}

uint16_t MigPartitionRef::mask_for_part(uint8_t part_id) const {
    uint16_t m = part_way_masks[part_id & 7U];
    return (m == 0U) ? 0xFFFFU : m;
}

int FairProgArbRef::pick(uint16_t req_mask) {
    if (req_mask == 0U) return -1;
    int chosen = -1;
    for (int i = 0; i < MAX_CLIENTS; ++i) {
        if (((req_mask >> i) & 1U) != 0U && starvation_cnt[i] >= prog_thresh) {
            chosen = i;
            break;
        }
    }
    if (chosen < 0) {
        for (int off = 0; off < MAX_CLIENTS; ++off) {
            int cand = (rr_ptr + off) % MAX_CLIENTS;
            if ((req_mask >> cand) & 1U) {
                chosen = cand;
                break;
            }
        }
    }
    if (chosen >= 0) {
        for (int i = 0; i < MAX_CLIENTS; ++i) {
            if (i == chosen) {
                starvation_cnt[i] = 0;
            } else if (((req_mask >> i) & 1U) != 0U && starvation_cnt[i] < 255) {
                ++starvation_cnt[i];
            }
        }
        rr_ptr = static_cast<uint8_t>((chosen + 1) % MAX_CLIENTS);
    }
    return chosen;
}

} // namespace p2_ref
