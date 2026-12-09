// SPDX-License-Identifier: Apache-2.0
//
// One admitted 64-byte stored gzip member per coordinated reset. Independent
// checked frame bytes and modeled PHY completions witness the original source;
// a separate per-bank ledger checks actual protected TMEM SRAM, not ST ACK.
#include "Vtb_guarded_gzip_tmem_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Quad = std::uint64_t;
using Beat = std::array<Byte, 64>;
using Frame = std::array<Byte, 87>;
using HbmCode = std::array<Byte, 72>;
using TmemCode = std::array<Byte, 9>;
constexpr unsigned never = std::numeric_limits<unsigned>::max();
constexpr unsigned src = 0x271, lo = 0x240, hi = 0x300, footer = 0x2c0;
constexpr unsigned first_beat = 9, read_tag = 0xd0, phy_read = 2, phy_write = 3;
constexpr unsigned stock_row = 3, adjacent_row = 4, lane_count = 8;
constexpr unsigned bank_mask = 0xff, withheld_bank = 0x80;
constexpr unsigned hold = 8, missing_hold = 40, cap = 2500;
static_assert(src + 15 + 64 == footer && src + 87 == footer + 8);
static_assert(stock_row * 8 == 24 && adjacent_row * 8 == 32);
enum class Mode { Mounted, BadCrc, MissingCommit };

struct Slice {
    unsigned addr, bytes;
    constexpr unsigned beat() const { return addr / 64; }
};
constexpr std::array<Slice, 13> slices{{
    {0x271, 1}, {0x272, 2}, {0x274, 4}, {0x278, 8}, {0x280, 8},
    {0x288, 8}, {0x290, 8}, {0x298, 8}, {0x2a0, 8}, {0x2a8, 8},
    {0x2b0, 8}, {0x2b8, 8}, {0x2c0, 8},
}};
constexpr unsigned tail = unsigned(slices.size() - 1);

bool bit(Word x, unsigned b) { return ((x >> b) & 1u) != 0; }

template <std::size_t N, typename Wide>
std::array<Byte, N> unpack(const Wide& bus) {
    std::array<Byte, N> a{};
    for (unsigned i = 0; i < N; ++i) a[i] = Byte(bus[i / 4] >> (8 * (i % 4)));
    return a;
}
template <std::size_t N, typename Wide>
void pack(Wide& bus, const std::array<Byte, N>& a) {
    static_assert(N % 4 == 0);
    for (unsigned i = 0; i < N; i += 4)
        bus[i / 4] = Word(a[i]) | Word(a[i + 1]) << 8 | Word(a[i + 2]) << 16 | Word(a[i + 3]) << 24;
}

Word host_crc(const Beat& payload) {
    // Nonreflected polynomial with bit-reversed IO, independent of the RTL's
    // reflected shift implementation and the explicit known fixture CRC.
    const auto reverse = [](Word x, unsigned n) {
        Word y = 0;
        for (unsigned i = 0; i < n; ++i) { y = (y << 1) | (x & 1u); x >>= 1; }
        return y;
    };
    Word rem = 0xffffffffu;
    for (Byte b : payload) {
        rem ^= reverse(b, 8) << 24;
        for (unsigned i = 0; i < 8; ++i)
            rem = (rem << 1) ^ ((rem >> 31) ? 0x04c11db7u : 0u);
    }
    return ~reverse(rem, 32);
}

HbmCode media_secded(const Beat& data) {
    // Rounded 64b HBM Hamming words, independent of the stock encoders.
    HbmCode out{};
    for (unsigned w = 0; w < 8; ++w) {
        std::array<unsigned, 73> v{};
        unsigned j = 0;
        for (unsigned p = 1; p <= 71; ++p)
            if (p & (p - 1)) {
                v[p] = (data[w * 8 + j / 8] >> (j % 8)) & 1u;
                ++j;
            }
        for (unsigned k = 1; k <= 64; k <<= 1)
            for (unsigned p = 1; p <= 71; ++p)
                if ((p & k) && p != k) v[k] ^= v[p];
        for (unsigned p = 1; p <= 71; ++p) v[72] ^= v[p];
        for (unsigned p = 0; p < 72; ++p) out[w * 9 + p / 8] |= Byte(v[p + 1] << (p % 8));
    }
    return out;
}

TmemCode local_hsiao(Quad data) {
    // Independent column-XOR reference for the fixed stock Hsiao wire code.
    // TMEM stores {parity,data}; do not reuse the PHY Hamming representation.
    constexpr std::array<Quad, 8> masks{{
        0xff000000001fffffull, 0xff00000fffe0003full, 0xff003ff003e007c1ull,
        0x0f0fc0f03c207842ull, 0x7171c711c4438884ull, 0x92b65926488c9108ull,
        0xa4daaa4a91152210ull, 0x48ed348d221a4420ull,
    }};
    TmemCode out{};
    for (unsigned b = 0; b < 8; ++b) out[b] = Byte(data >> (8 * b));
    for (unsigned i = 0; i < 64; ++i) {
        if (((data >> i) & 1u) == 0) continue;
        unsigned column = 0;
        for (unsigned p = 0; p < 8; ++p)
            column |= unsigned((masks[p] >> i) & 1u) << p;
        out[8] ^= Byte(column);
    }
    return out;
}

struct Flight {
    int slot = -1;
    unsigned guard_sequence = never, native_tag = never, token = never, due = never;
    bool native_paid = false, phy_paid = false, guard_paid = false, narrow_paid = false;
};

class Sim {
    Vtb_guarded_gzip_tmem_top d;
    const Mode mode;
    Beat plain{};
    Frame frame{};
    std::array<Beat, 3> backing{};
    std::array<HbmCode, 3> code{};
    std::array<Quad, lane_count> lane_words{};
    std::array<TmemCode, lane_count> lane_codes{};
    std::array<Flight, slices.size()> f{};
    std::array<int, 2> reader{{-1, -1}}, physical{{-1, -1}};

    unsigned cycles = 0, checks = 0;
    unsigned alloc_take_at = never, alloc_rsp_at = never, cmd_at = never;
    unsigned narrow_take = 0, narrow_pay = 0, guard_take = 0, guard_pay = 0;
    unsigned native_take = 0, native_pay = 0, phy_take = 0, phy_pay = 0;
    unsigned lane_phy[2]{};
    unsigned loaded_bytes = 0, in_bytes = 0, out_bytes = 0, trailer_bytes = 0;
    unsigned tail_seen_at = never, tail_pay_at = never, codec_last_at = never;
    unsigned source_pay_at = never, gzip_pay_at = never, record_pay_at = never;
    unsigned footer_held = 0, both_terminals_held = 0, codec_only_held = 0;
    unsigned store_take_at = never, store_ack_at = never;
    unsigned first_commit_at = never, last_commit_at = never;
    unsigned physical_writes = 0, committed = 0, delivered = 0;
    unsigned public_offer_at = never, public_pay_at = never, public_held = 0;
    unsigned ld_take_at = never, ld_read_mask = 0, ld_return_mask = 0;
    unsigned ld_pay = 0, ld_held = 0, ld_bank_reads = 0, ld_bank_returns = 0;
    unsigned ld_offer_at = never, data_ld_pay_at = never, adjacent_ld_pay_at = never;
    unsigned denied_ld_samples = 0;
    bool old_public_held = false, old_ld_held = false;

    bool bad_crc() const { return mode == Mode::BadCrc; }
    bool missing() const { return mode == Mode::MissingCommit; }
    unsigned tag() const { return bad_crc() ? 0x9b : 0x71; }
    bool before(unsigned at) const { return at != never && at < cycles; }

    void need(bool condition, const char* why) {
        ++checks;
        if (!condition)
            throw std::runtime_error(std::string(why) + " at cycle " + std::to_string(cycles)
                + " (source=" + std::to_string(in_bytes) + ", staged=" + std::to_string(out_bytes)
                + ", bank_mask=" + std::to_string(committed) + ", observed=" + std::to_string(delivered) + ")");
    }
    template <typename P>
    unsigned one(P&& p, const char* what) {
        unsigned at = unsigned(slices.size());
        for (unsigned i = 0; i < slices.size(); ++i) {
            if (!p(i)) continue;
            need(at == slices.size(), "ambiguous admitted source debt");
            at = i;
        }
        need(at < slices.size(), what);
        return at;
    }
    template <typename P>
    void until(P&& p, const char* what) {
        unsigned steps = 0;
        while (!p() && steps++ < cap && cycles < cap) tick();
        need(p(), what);
    }
    Beat image(unsigned beat) const { return backing.at(beat - first_beat); }
    Quad narrow_image(unsigned i) const {
        const auto& s = slices[i];
        Quad word = 0;
        for (unsigned b = 0; b < s.bytes; ++b) word |= Quad(backing[s.beat() - first_beat][(s.addr + b) % 64]) << (8 * b);
        return word;
    }

    void setup_fixture() {
        for (unsigned i = 0; i < plain.size(); ++i) plain[i] = Byte(73u * i + 0x29);
        constexpr std::array<Byte, 15> head{{0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff, 1, 0x40, 0, 0xbf, 0xff}};
        for (unsigned i = 0; i < head.size(); ++i) frame[i] = head[i];
        for (unsigned i = 0; i < plain.size(); ++i) frame[15 + i] = plain[i];
        const Word crc = host_crc(plain);
        need(crc == 0x5810cadeu, "independent 64-byte payload CRC changed");
        for (unsigned i = 0; i < 4; ++i) frame[79 + i] = Byte(crc >> (8 * i));
        frame[83] = 64;
        if (bad_crc()) frame[82] ^= Byte{0x80};
        for (unsigned j = 0; j < backing.size(); ++j)
            for (unsigned i = 0; i < 64; ++i) backing[j][i] = Byte(0xa5u ^ (19u * i + 29u * j));
        for (unsigned i = 0; i < frame.size(); ++i)
            backing[(src + i) / 64 - first_beat][(src + i) % 64] = frame[i];
        for (unsigned j = 0; j < backing.size(); ++j) code[j] = media_secded(backing[j]);
        auto good_footer = backing[2];
        if (bad_crc()) good_footer[3] ^= Byte{0x80};
        const std::array<Byte, 8> footer_good{{0xde, 0xca, 0x10, 0x58, 0x40, 0, 0, 0}};
        for (unsigned j = 0; j < footer_good.size(); ++j)
            need(good_footer[j] == footer_good[j], "fixture corrupts anything other than selected readable CRC bit");
        need((code[2] != media_secded(good_footer)) == bad_crc(),
            "CRC variant did not independently encode its changed readable data");
        unsigned cursor = src;
        for (const auto& s : slices) {
            need(cursor == s.addr && (s.addr & (s.bytes - 1)) == 0 && s.beat() == (s.addr + s.bytes - 1) / 64
                && s.addr >= lo && s.addr + s.bytes <= hi, "inconsistent independent narrow source slice");
            cursor += s.bytes;
        }
        need(cursor == src + frame.size(), "independent narrow source slices do not span exact member");
        for (unsigned l = 0; l < lane_count; ++l) {
            for (unsigned b = 0; b < 8; ++b) lane_words[l] |= Quad(plain[8 * l + b]) << (8 * b);
            lane_codes[l] = local_hsiao(lane_words[l]);
            need(lane_words[l] != 0, "independent written data must differ from reset SRAM");
        }
        constexpr std::array<Byte, 8> parity{{0x13, 0xda, 0x93, 0xd3, 0x66, 0x2a, 0x40, 0x6e}};
        for (unsigned l = 0; l < lane_count; ++l)
            need(lane_codes[l][8] == parity[l], "known 72-bit TMEM protected row parity changed");
        need(lane_words[0] == 0x28df964d04bb7229ull && lane_words[7] == 0x20d78e45fcb36a21ull,
            "independent full-word little-endian endpoints changed");
    }

    void update_phy_response() {
        d.phy_cpl_valid = 0;
        d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            HbmCode payload{};
            d.phy_cpl_token[lane] = 0;
            if (physical[lane] >= 0) {
                const unsigned i = unsigned(physical[lane]);
                if (cycles >= f[i].due) {
                    d.phy_cpl_valid |= 1u << lane;
                    d.phy_cpl_token[lane] = f[i].token;
                    payload = code[slices[i].beat() - first_beat];
                }
            }
            pack(d.phy_cpl_rcode[lane], payload);
        }
    }

    void source_transport() {
        for (unsigned slot = 0; slot < 2; ++slot) {
            if (bit(d.guard_req_valid, slot)) {
                need(reader[slot] >= 0, "guard READ offered without a prior true narrow slice");
                const unsigned i = unsigned(reader[slot]);
                need(f[i].guard_sequence == never && d.guard_req_op[slot] == 0 && d.guard_req_tag[slot] == read_tag
                    && d.guard_req_beat[slot] == slices[i].beat() && d.guard_req_strobe[slot] == 0
                    && unpack<64>(d.guard_req_data[slot]) == Beat{}, "guard offer did not carry the authorized slice's exact read beat");
                if (bit(d.guard_req_ready, slot)) f[i].guard_sequence = ++guard_take;
            }
            if (bit(d.guard_rsp_valid, slot)) {
                need(reader[slot] >= 0, "true guard terminal has no original slice owner");
                const unsigned i = unsigned(reader[slot]);
                need(f[i].native_paid && !f[i].guard_paid && d.guard_rsp_op[slot] == 0 && d.guard_rsp_tag[slot] == read_tag
                    && !bit(d.guard_rsp_corrected | d.guard_rsp_error, slot)
                    && unpack<64>(d.guard_rsp_data[slot]) == image(slices[i].beat()),
                    "true guard terminal preceded actual physical-native payment or changed original data");
                if (bit(d.guard_rsp_ready, slot)) {
                    f[i].guard_paid = true;
                    ++guard_pay;
                }
            }
        }

        if (d.native_req_valid) {
            unsigned selected = unsigned(slices.size()), oldest = never;
            for (unsigned i = 0; i < slices.size(); ++i) {
                if (slices[i].beat() != d.native_req_beat) continue;
                need(f[i].native_tag == never || f[i].native_paid,
                    "same-beat true native offer bypassed earlier unpaid debt");
                if (f[i].native_tag == never && f[i].guard_sequence < oldest) {
                    selected = i;
                    oldest = f[i].guard_sequence;
                }
            }
            need(selected < slices.size() && !d.native_req_write && unpack<64>(d.native_req_data) == Beat{},
                "real native READ offer neither admitted nor a canonical read");
            if (d.native_req_ready) {
                for (const auto& x : f)
                    need(x.native_tag == never || x.native_paid || x.native_tag != d.native_req_tag,
                        "simultaneous live native source tags aliased");
                f[selected].native_tag = d.native_req_tag;
                ++native_take;
            }
        }
        if (d.native_rsp_valid) {
            const unsigned i = one([&](unsigned x) {
                return f[x].native_tag == d.native_rsp_tag && !f[x].native_paid;
            }, "unmatched real native read return");
            need(f[i].phy_paid && !d.native_rsp_write && !d.native_rsp_error && !d.native_rsp_corrected
                && unpack<64>(d.native_rsp_data) == image(slices[i].beat()), "native return lost the actual PHY result");
            if (d.native_rsp_ready) {
                f[i].native_paid = true;
                ++native_pay;
            }
        }

        for (unsigned lane = 0; lane < 2; ++lane) {
            if (bit(d.phy_cmd_valid, lane)) {
                need(d.phy_cmd_op[lane] != phy_write, "guarded gzip path offered a modeled physical WRITE");
                if (d.phy_cmd_op[lane] == phy_read) {
                    const unsigned beat = (((unsigned(d.phy_cmd_row[lane]) * 8 + d.phy_cmd_bank[lane]) * 64
                        + d.phy_cmd_col[lane]) * 2) + lane;
                    const unsigned i = one([&](unsigned x) {
                        return f[x].native_tag != never && f[x].token == never && slices[x].beat() == beat;
                    }, "real physical READ unbound from original native beat");
                    need(d.phy_cmd_bank[lane] == 0 && d.phy_cmd_row[lane] == 0
                        && d.phy_cmd_col[lane] == (beat >> 1) && unpack<72>(d.phy_cmd_wcode[lane]) == HbmCode{},
                        "wrong exact physical stripe/bank/column or read shape");
                    if (bit(d.phy_cmd_ready, lane)) {
                        need(physical[lane] < 0, "unexpected second live physical READ on same fixture lane");
                        physical[lane] = int(i);
                        f[i].token = d.phy_cmd_token[lane];
                        f[i].due = i == tail ? never : cycles + 4;
                        if (i == tail) tail_seen_at = cycles;
                        ++phy_take;
                        ++lane_phy[lane];
                    }
                }
            }
            if (bit(d.phy_cpl_valid & d.phy_cpl_ready, lane)) {
                need(physical[lane] >= 0, "physical completion accepted without actual issue");
                const unsigned i = unsigned(physical[lane]);
                need(!f[i].phy_paid && d.phy_cpl_token[lane] == f[i].token && !bit(d.phy_cpl_error, lane),
                    "independent returned completion not paid against its actual token");
                f[i].phy_paid = true;
                physical[lane] = -1;
                if (i == tail) tail_pay_at = cycles;
                ++phy_pay;
            }
        }
    }

    void source_streams() {
        const bool feed_transfer = d.feed_out_valid && d.feed_out_ready;
        const bool gzip_transfer = d.gzip_in_valid && d.gzip_in_ready;
        need(feed_transfer == gzip_transfer, "actual compressed source transfer did not enter checked gzip");
        if (d.feed_out_valid || d.gzip_in_valid)
            need(before(cmd_at) && in_bytes < frame.size() && in_bytes < loaded_bytes
                && d.feed_out_valid && d.gzip_in_valid && d.feed_out_data == frame[in_bytes]
                && d.gzip_in_data == frame[in_bytes] && bool(d.feed_out_last) == (in_bytes + 1 == frame.size()),
                "ordered source offered incorrect frame bytes or LAST");
        need(bool(d.gzip_trailer_fire) == (gzip_transfer && in_bytes >= 79), "gzip actual CRC/ISIZE trailer boundaries changed");
        if (d.gzip_trailer_fire) ++trailer_bytes;
        if (gzip_transfer) ++in_bytes;
        if (d.gzip_out_valid) {
            need(before(cmd_at) && out_bytes < plain.size() && d.gzip_out_data == plain[out_bytes]
                && bool(d.gzip_out_last) == (out_bytes + 1 == plain.size()),
                "incorrect actual provisional gzip output or LAST");
            if (d.gzip_out_ready) {
                ++out_bytes;
                if (d.gzip_out_last) codec_last_at = cycles;
            }
        }

        if (d.read_rsp_valid) {
            const unsigned i = narrow_pay;
            need(i < narrow_take && i < slices.size() && f[i].slot >= 0 && reader[unsigned(f[i].slot)] == int(i)
                && f[i].guard_paid && !f[i].narrow_paid && d.read_rsp_tag == unsigned(f[i].slot)
                && d.read_rsp_data == narrow_image(i) && !d.read_rsp_corrected && !d.read_rsp_error,
                "actual ordered narrow terminal lost paid guard/byte-range/slot identity");
            if (d.read_rsp_ready) {
                need(loaded_bytes == in_bytes, "ordered source overwrote older unconsumed bytes");
                f[i].narrow_paid = true;
                reader[unsigned(f[i].slot)] = -1;
                ++narrow_pay;
                loaded_bytes += slices[i].bytes;
            }
        }
        if (d.read_req_valid && d.read_req_ready) {
            need(before(cmd_at) && narrow_take < slices.size(), "duplicate or unowned narrow source acceptance");
            const unsigned i = narrow_take++, slot = d.read_req_tag;
            const auto& s = slices[i];
            need(slot < reader.size() && reader[slot] < 0 && f[i].slot < 0 && s.addr == d.read_req_addr
                && s.bytes == (1u << d.read_req_size), "actual source slice tag/address/size wrong");
            reader[slot] = int(i);
            f[i].slot = int(slot);
        }
    }
    void source_terminals() {
        const bool take = d.cmd_valid && d.cmd_ready;
        need(take == bool(d.feed_cmd_valid && d.feed_cmd_ready)
            && take == bool(d.gzip_req_valid && d.gzip_req_ready), "public source admission disagrees with both true child admissions");
        if (take) {
            need(before(alloc_rsp_at) && cmd_at == never && d.allocation_ready && d.cmd_tag == tag()
                && d.cmd_base == src && d.cmd_bytes == frame.size() && d.cmd_window_base == lo && d.cmd_window_end == hi
                && d.gzip_req_input_bytes == frame.size() && d.gzip_req_output_bytes == plain.size(),
                "real gzip job accepted before allocation or with wrong command");
            cmd_at = cycles;
        }
        if (d.feed_rsp_valid && d.gzip_rsp_valid && !d.feed_rsp_ready && !d.gzip_rsp_ready) ++both_terminals_held;
        if (before(source_pay_at) && d.gzip_rsp_valid && !d.gzip_rsp_ready) ++codec_only_held;
        if (d.feed_rsp_valid) {
            need(before(cmd_at) && source_pay_at == never && in_bytes == frame.size() && narrow_pay == slices.size()
                && phy_pay == slices.size() && d.feed_rsp_tag == tag() && d.feed_rsp_status == 0
                && d.feed_rsp_bytes == frame.size() && !d.feed_rsp_prefix_corrected
                && bool(d.feed_rsp_ready) == bool(d.source_terminal_allow), "genuine feeder terminal before exact source drain");
            if (d.feed_rsp_ready) source_pay_at = cycles;
        }
        if (d.gzip_rsp_valid) {
            need(before(cmd_at) && gzip_pay_at == never && in_bytes == frame.size() && trailer_bytes == 8
                && out_bytes == plain.size() && before(codec_last_at) && before(tail_pay_at)
                && d.gzip_rsp_status == (bad_crc() ? 5u : 0u) && d.gzip_raw_error == 0
                && bool(d.gzip_rsp_ready) == bool(d.gzip_terminal_allow),
                "genuine gzip terminal did not prove stored frame plus exact CRC disposition");
            if (d.gzip_rsp_ready) gzip_pay_at = cycles;
        }
        if (before(tail_seen_at) && tail_pay_at == never && !d.phy_cpl_valid && out_bytes == plain.size()) {
            need(in_bytes == 79 && !d.feed_rsp_valid && !d.gzip_rsp_valid && !d.record_rsp_valid
                && !d.st_req_valid && !d.rsp_valid,
                "observed provisional full payload escaped while an original footer READ was still unpaid");
            ++footer_held;
        }
        if (d.record_rsp_valid) {
            need(before(source_pay_at) && before(gzip_pay_at) && record_pay_at == never
                && d.record_rsp_tag == tag() && d.record_rsp_status == (bad_crc() ? 2u : 0u)
                && d.record_rsp_source_valid && d.record_rsp_source_status == 0
                && d.record_rsp_source_bytes == frame.size() && !d.record_rsp_source_prefix_corrected
                && d.record_rsp_gzip_valid && d.record_rsp_gzip_status == (bad_crc() ? 5u : 0u)
                && d.record_rsp_raw_error == 0 && d.record_rsp_staged_bytes == plain.size()
                && unpack<64>(d.record_rsp_record) == (bad_crc() ? Beat{} : plain),
                "checked record offered before paid exact children or failed record leaked data");
            if (d.record_rsp_ready) record_pay_at = cycles;
        } else {
            need(unpack<64>(d.record_rsp_record) == Beat{},
                "provisional record data escaped actual checked record channel");
        }
    }

    void raw_sram() {
        for (unsigned b = 0; b < lane_count; ++b)
            need(unpack<9>(d.raw_target_row[b]) == (bit(committed, b) ? lane_codes[b] : TmemCode{})
                && unpack<9>(d.raw_adjacent_row[b]) == TmemCode{}, "real TMEM raw target/adjacent row differs from paid write ledger");
        need(unpack<9>(d.raw_neighbor_bank) == TmemCode{}, "neighbor bank's actual protected backing changed");
    }

    void allocation() {
        if (d.alloc_take) {
            need(alloc_take_at == never && alloc_rsp_at == never && !d.allocation_ready && !d.alloc_region_live,
                "unexpected repeated or already-owned allocation");
            alloc_take_at = cycles;
        }
        if (d.alloc_rsp_valid) {
            need(before(alloc_take_at) && alloc_rsp_at == never && !d.allocation_ready && d.alloc_rsp_status == 0
                && d.alloc_rsp_region == 1 && d.alloc_rsp_col == 0 && d.alloc_rsp_cols == 64 && d.alloc_rsp_buf_b == 0,
                "actual stock allocation response changed identity, geometry or timing");
            alloc_rsp_at = cycles;
        }
        if (before(alloc_rsp_at) || d.allocation_ready) {
            need(before(alloc_rsp_at) && d.allocation_ready && d.alloc_region_live && d.alloc_region_id == 1
                && d.alloc_region_owner == 2 && d.alloc_region_col == 0 && d.alloc_region_cols == 64
                && d.alloc_region_rows == 32 && d.alloc_region_swizzle == 0 && !d.alloc_region_doublebuf,
                "original true allocated region not exact live exclusive epoch geometry");
        }
        if (cmd_at != never) need(!d.cmd_ready || cmd_at == cycles, "second command became eligible before coordinated reset");
    }

    void store_and_commit() {
        raw_sram(); // Before this edge's real SRAM writes.
        if (public_pay_at == never)
            need(d.import_commit_mask == delivered && bool(d.import_ack_paid) == before(store_ack_at),
                "selected owner's booked bank mask/ACK differs from earlier actual sampled proof");
        if (d.st_req_valid) {
            need(!bad_crc() && before(record_pay_at) && store_take_at == never
                && d.st_req_tag == tag() && d.st_req_region_id == 1 && d.st_req_warp_id == 2
                && d.st_req_row_base == stock_row && d.st_req_col_base == 0
                && d.st_req_num_rows == 1 && d.st_req_num_cols == lane_count
                && !d.st_req_col_major && !d.st_req_cell32_mode && d.st_req_last,
                "actual TMEM ST offered before verified record or wrong fixed descriptor");
            for (unsigned l = 0; l < lane_count; ++l)
                need(d.st_req_be[l] == 0xff && d.st_req_data[l] == lane_words[l],
                    "actual TMEM ST did not carry an entire expected little-endian word");
            if (d.st_req_ready) store_take_at = cycles;
        }
        if (d.st_ack_valid) {
            need(!bad_crc() && before(store_take_at) && store_ack_at == never
                && d.st_ack_tag == tag() && d.st_ack_warp_id == 2 && d.st_ack_status == 0,
                "unearned, duplicate or mismatched stock store ACK");
            if (d.st_ack_ready) store_ack_at = cycles;
        }
        const unsigned writes = d.tmem_sram_write;
        need(d.full_write_commit_valid == writes && (writes & ~bank_mask) == 0
            && (writes & committed) == 0, "commit export differs from actual full SRAM write or repeats a bank");
        need(d.import_commit_valid == (writes & ~(missing() ? withheld_bank : 0u)),
            "the checked owner observation differs from real full-bank writes beyond selected DV cut");
        need(d.import_commit_take == d.import_commit_valid,
            "exclusive owner did not genuinely accept its observed bank mask");
        if (writes) {
            need(!bad_crc() && before(store_take_at), "true local SRAM write lacked prior verified full-word store");
            if (first_commit_at == never) first_commit_at = cycles;
            last_commit_at = cycles;
        }
        for (unsigned b = 0; b < lane_count; ++b) {
            if (bit(writes, b)) {
                need(d.full_write_commit_addr[b] == stock_row * 8 && d.tmem_sram_write_addr[b] == stock_row * 8
                    && d.full_write_commit_data[b] == lane_words[b] && unpack<9>(d.tmem_sram_write_code[b]) == lane_codes[b],
                    "actual full SRAM commit differs from exact bank address/64-bit data/Hsiao codeword");
                ++physical_writes;
            } else {
                need(d.full_write_commit_addr[b] == 0 && d.full_write_commit_data[b] == 0,
                    "inactive stock final bank export did not suppress addresses/data");
            }
        }
        committed |= writes;
        delivered |= d.import_commit_take;
    }

    void public_result() {
        need(bool(d.published) == (!bad_crc() && before(public_pay_at)), "public success became read-authoritative without earlier acceptance");
        if (old_public_held) need(d.rsp_valid, "held import result withdrew");
        if (d.rsp_valid) {
            need(!missing() && before(record_pay_at) && public_pay_at == never && d.rsp_tag == tag()
                && d.rsp_status == (bad_crc() ? 1u : 0u), "public import result before true checked outcome, or missing observation was credited");
            if (bad_crc()) {
                need(store_take_at == never && store_ack_at == never && committed == 0 && delivered == 0
                    && !d.st_req_valid, "real readable bad CRC reached TMEM or claimed commit");
            } else {
                need(before(store_ack_at) && before(last_commit_at) && committed == bank_mask
                    && delivered == bank_mask && physical_writes == lane_count,
                    "public success escaped before paid stock ACK AND every physical bank write");
            }
            if (public_offer_at == never) public_offer_at = cycles;
            if (d.rsp_ready) {
                need(!d.ld_ready && !d.native_ld_valid, "same-edge import result payment prematurely enabled a real TMEM LD");
                public_pay_at = cycles;
            } else {
                ++public_held;
            }
        }
        old_public_held = d.rsp_valid && !d.rsp_ready;
    }

    void local_load() {
        const bool native_take_ld = d.native_ld_valid && d.native_ld_ready;
        need(native_take_ld == bool(d.ld_valid && d.ld_ready),
            "public load transfer is not the exact original real TMEM descriptor acceptance");
        if (!d.published) {
            need(!d.ld_ready && !d.native_ld_valid && !d.ld_rsp_valid,
                "unpaid/failed import exposed a real consumer");
            if (d.ld_valid) ++denied_ld_samples;
        }
        if (d.native_ld_valid) {
            need(before(public_pay_at) && ld_take_at == never && ld_pay < 2 && d.native_ld_region == 1
                && d.native_ld_warp == 2 && d.native_ld_rows == 1 && d.native_ld_cols == lane_count
                && d.native_ld_elem_bytes == 3 && !d.native_ld_col_major && d.ld_col == 0
                && d.ld_row == (ld_pay == 0 ? stock_row : adjacent_row)
                && d.ld_tag == (ld_pay == 0 ? 0x41u : 0x42u), "true post-publish LD descriptor changed owner or geometry");
            if (native_take_ld) ld_take_at = cycles;
        }

        const unsigned reads = d.tmem_sram_ld_read;
        const unsigned returns = d.tmem_sram_ld_return;
        need(((reads | returns) & ~bank_mask) == 0 && !(reads & ld_read_mask) && !(returns & ld_return_mask),
            "actual physical TMEM load used unexpected or repeated banks");
        need((returns & ~ld_read_mask) == 0, "TMEM read decoder paid before earlier actual SRAM read");
        const unsigned read_addr = (ld_pay == 0 ? stock_row : adjacent_row) * 8;
        if (reads || returns)
            need(before(ld_take_at), "physical local read/return lacked older true consumer descriptor");
        for (unsigned b = 0; b < lane_count; ++b) {
            if (bit(reads, b)) {
                need(d.tmem_sram_ld_addr[b] == read_addr, "real bank SRAM load addressed the wrong row");
                ++ld_bank_reads;
            }
            if (bit(returns, b)) {
                need(!bit(d.tmem_sram_ld_ce | d.tmem_sram_ld_ue, b)
                    && d.tmem_sram_ld_data[b] == (ld_pay == 0 ? lane_words[b] : 0),
                    "actual TMEM repaired/failed or returned the wrong retained bank word");
                ++ld_bank_returns;
            }
        }
        if (old_ld_held) need(d.ld_rsp_valid, "held TMEM readonly result withdrew");
        if (d.ld_rsp_valid) {
            // Every physical SRAM read was already sampled; the final bank
            // decoder VALID may legally share this observed result edge.
            need(before(ld_take_at) && (ld_return_mask | returns) == bank_mask && ld_read_mask == bank_mask
                && ld_pay < 2 && d.ld_rsp_tag == (ld_pay == 0 ? 0x41u : 0x42u)
                && d.native_ld_rsp_warp == 2 && d.ld_rsp_status == 0 && d.ld_rsp_lane_mask == bank_mask
                && d.ld_rsp_last && !d.ld_rsp_ecc_ce && !d.ld_rsp_ecc_ue,
                "post-publish TMEM native LD result missing real bank data or exact held identity");
            for (unsigned b = 0; b < lane_count; ++b)
                need(d.ld_rsp_data[b] == (ld_pay == 0 ? lane_words[b] : 0), "held TMEM receiving lane lost exact data");
            if (ld_offer_at == never) ld_offer_at = cycles;
            if (d.ld_rsp_ready) {
                if (ld_pay == 0) data_ld_pay_at = cycles;
                else adjacent_ld_pay_at = cycles;
                ++ld_pay;
            } else {
                ++ld_held;
            }
        }
        ld_read_mask |= reads;
        ld_return_mask |= returns;
        if (d.ld_rsp_valid && d.ld_rsp_ready) {
            ld_take_at = never;
            ld_offer_at = never;
            ld_read_mask = ld_return_mask = 0;
        }
        old_ld_held = d.ld_rsp_valid && !d.ld_rsp_ready;
    }

    void tick() {
        need(cycles < cap, "bounded fixture cycle timeout");
        d.clk = 0;
        update_phy_response();
        d.eval();
        if (!d.reset) {
            need(!d.protocol_fault && !d.allocation_fault && !d.guard_protocol_fault && !d.source_protocol_fault
                && !d.backend_guard_protocol_fault && !d.phy_protocol_fault && !d.refresh_overdue
                && !d.tmem_bounds_fault && !d.tmem_deadlock_fault, "unexpected independent guard, PHY or TMEM fault");
            allocation();
            source_transport();
            source_streams();
            source_terminals();
            store_and_commit();
            public_result();
            local_load();
        }
        d.clk = 1;
        d.eval();
        d.clk = 0;
        d.eval();
        ++cycles;
    }
    void ticks(unsigned n) {
        for (unsigned i = 0; i < n; ++i) tick();
    }

    long long report_cycle(unsigned which) const {
        return which == never ? -1 : static_cast<long long>(which);
    }
public:
    explicit Sim(Mode run) : mode(run) { setup_fixture(); }

    void run() {
        d.clk = 0;
        d.reset = 1;
        d.cmd_valid = 0;
        d.cmd_tag = tag();
        d.cmd_base = src;
        d.cmd_bytes = frame.size();
        d.cmd_window_base = lo;
        d.cmd_window_end = hi;
        d.source_terminal_allow = 0;
        d.gzip_terminal_allow = 0;
        d.rsp_ready = 0;
        d.ld_valid = 0;
        d.ld_tag = 0x41;
        d.ld_row = stock_row;
        d.ld_col = 0;
        d.ld_rsp_ready = 0;
        d.phy_cmd_ready = 3;
        ticks(4);
        d.reset = 0;
        d.cmd_valid = 1;
        d.ld_valid = 1; // Held unchanged until genuine later pay, or end of negative run.
        until([&] { return cmd_at != never; }, "actual fixed allocation never enabled a true gzip command");
        d.cmd_valid = 0;
        until([&] { return tail_seen_at != never && out_bytes == plain.size(); },
            "never witnessed real outstanding footer READ behind complete provisional output");
        ticks(hold);
        need(footer_held >= hold && tail_pay_at == never, "genuine held footer window did not occur");
        f[tail].due = cycles;
        until([&] { return both_terminals_held != 0; }, "source and gzip never exposed genuinely held exact terminals");
        ticks(hold);
        d.source_terminal_allow = 1;
        until([&] { return source_pay_at != never; }, "actual feeder terminal never accepted");
        ticks(hold);
        need(both_terminals_held >= hold && codec_only_held >= hold && gzip_pay_at == never,
            "did not hold both original terminals then independently hold only real gzip");
        d.gzip_terminal_allow = 1;

        if (missing()) {
            until([&] { return store_ack_at != never && committed == bank_mask && delivered == (bank_mask & ~withheld_bank); },
                "independent true stock ACK and exact eight SRAM writes did not reach DV cut");
            ticks(missing_hold);
            need(public_offer_at == never && public_pay_at == never && !d.published && !d.ld_ready && !d.native_ld_valid
                && !d.ld_rsp_valid && ld_pay == 0 && ld_bank_reads == 0 && physical_writes == lane_count,
                "bounded withheld-owner bank observation incorrectly enabled success or access");
        } else {
            until([&] { return public_offer_at != never; }, "expected checked import result never offered");
            ticks(hold);
            d.rsp_ready = 1;
            until([&] { return public_pay_at != never; }, "checked import offered but never truly paid");
            d.rsp_ready = 0;
            need(public_held >= hold, "actual public result did not remain held before payment");
            if (bad_crc()) {
                ticks(hold);
                need(!d.published && !d.ld_ready && !d.native_ld_valid && !d.ld_rsp_valid
                    && ld_pay == 0 && ld_bank_reads == 0 && physical_writes == 0,
                    "readable bad gzip CRC authorized surrounding TMEM read or write");
            } else {
                until([&] { return ld_take_at != never; }, "held consumer did not take genuinely after paid success");
                d.ld_valid = 0;
                until([&] { return ld_offer_at != never; }, "real imported-row TMEM data never returned");
                ticks(hold);
                d.ld_rsp_ready = 1;
                until([&] { return ld_pay == 1; }, "actual imported-row data never paid");
                d.ld_rsp_ready = 0;
                d.ld_row = adjacent_row;
                d.ld_tag = 0x42;
                d.ld_valid = 1;
                until([&] { return ld_take_at != never; }, "adjacent row genuine stock descriptor never accepted");
                d.ld_valid = 0;
                until([&] { return ld_offer_at != never; }, "adjacent reset row never returned");
                ticks(hold);
                d.ld_rsp_ready = 1;
                until([&] { return ld_pay == 2; }, "adjacent reset row real result never paid");
                d.ld_rsp_ready = 0;
                need(ld_held >= 2 * hold && ld_bank_reads == 2 * lane_count && ld_bank_returns == 2 * lane_count,
                    "hold or exact two true TMEM loads did not occur");
            }
        }

        // The deliberately denied consumer keeps its original VALID and payload.
        // An attempted second job must also remain unaccepted before reset.
        d.cmd_tag = 0x78;
        d.cmd_valid = 1;
        ticks(hold);
        need(before(alloc_rsp_at) && before(cmd_at) && before(source_pay_at) && before(gzip_pay_at) && before(record_pay_at)
            && narrow_take == slices.size() && narrow_pay == slices.size() && guard_take == slices.size() && guard_pay == slices.size()
            && native_take == slices.size() && native_pay == slices.size() && phy_take == slices.size() && phy_pay == slices.size()
            && lane_phy[0] == 8 && lane_phy[1] == 5
            && in_bytes == frame.size() && loaded_bytes == frame.size() && out_bytes == plain.size() && trailer_bytes == 8
            && denied_ld_samples >= hold && reader[0] < 0 && reader[1] < 0 && physical[0] < 0 && physical[1] < 0,
            "true final source/guard/native/PHY debt, withheld LD or transport ledger did not reconcile");
        raw_sram();
        d.final();
    }

    void report() const {
        const char* suffix = bad_crc() ? "bad_crc" : missing() ? "missing_bank_commit" : "mounted";
        std::cout << "PASS guarded_gzip_tmem_" << suffix
            << " checks=" << checks << " cycles=" << cycles << " alloc_request_at=" << report_cycle(alloc_take_at)
            << " alloc_response_at=" << report_cycle(alloc_rsp_at) << " command_at=" << report_cycle(cmd_at)
            << " narrow_take=" << narrow_take << " narrow_pay=" << narrow_pay << " guard_take=" << guard_take
            << " guard_pay=" << guard_pay << " native_take=" << native_take << " native_pay=" << native_pay
            << " phy_take=" << phy_take << " phy_pay=" << phy_pay << " phy_lane0=" << lane_phy[0]
            << " phy_lane1=" << lane_phy[1] << " source_bytes=" << in_bytes << " staged_bytes=" << out_bytes
            << " gzip_status=" << (bad_crc() ? 5 : 0) << " footer_read_at=" << report_cycle(tail_seen_at)
            << " footer_pay_at=" << report_cycle(tail_pay_at) << " provisional_last_at=" << report_cycle(codec_last_at)
            << " footer_held=" << footer_held << " both_terminals_held=" << both_terminals_held
            << " gzip_terminal_held=" << codec_only_held << " source_pay_at=" << report_cycle(source_pay_at)
            << " gzip_pay_at=" << report_cycle(gzip_pay_at) << " record_pay_at=" << report_cycle(record_pay_at)
            << " store_at=" << report_cycle(store_take_at) << " stock_ack_at=" << report_cycle(store_ack_at)
            << " first_bank_at=" << report_cycle(first_commit_at) << " last_bank_at=" << report_cycle(last_commit_at)
            << " bank_sram_writes=" << physical_writes << " bank_commit_mask=" << committed
            << " owner_commit_mask=" << delivered << " result_offer_at=" << report_cycle(public_offer_at)
            << " result_pay_at=" << report_cycle(public_pay_at) << " result_held=" << public_held
            << " published=" << (!bad_crc() && public_pay_at != never)
            << " ld_blocked=" << denied_ld_samples << " ld_pay=" << ld_pay << " ld_held=" << ld_held
            << " ld_bank_reads=" << ld_bank_reads << " ld_bank_returns=" << ld_bank_returns
            << " imported_ld_pay_at=" << report_cycle(data_ld_pay_at) << " adjacent_ld_pay_at=" << report_cycle(adjacent_ld_pay_at)
            << " cutoff_cycles=" << (missing() ? missing_hold : 0) << '\n';
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        Mode mode = Mode::Mounted;
        if (argc == 2 && std::string(argv[1]) == "--bad-crc") mode = Mode::BadCrc;
        else if (argc == 2 && std::string(argv[1]) == "--missing-bank-commit") mode = Mode::MissingCommit;
        else if (argc != 1) throw std::runtime_error("usage: [--bad-crc|--missing-bank-commit]");
        Verilated::commandArgs(argc, argv);
        Sim sim(mode);
        sim.run();
        sim.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL guarded_gzip_tmem: " << e.what() << '\n';
        return 1;
    }
}
