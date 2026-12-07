// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_guarded_cta_service_top.h"
#include <verilated.h>
#include <zlib.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Row = std::array<Byte, 32>;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr unsigned ctas = 3, rows = 128, selected = 5, canary = 2, max_cycles = 30000;
constexpr Word fixed_base = 0x23d, dynamic_base = 0x32d, tail_addr = 0x340;
constexpr Byte trailing_byte = 0xa7;
constexpr unsigned ok = 0, de_error = 5, raw_size = 2, transfer_fail = 2, read_tag = 0xd0;
constexpr std::array<Byte, 12> fixed_frame{0x33, 0xac, 0x3f, 0xc4, 0x89, 0x0b, 0x3f, 0x54, 0x8a, 0xdc, 0x02, 0x00};
constexpr std::array<Byte, 19> dynamic_frame{0x0d, 0x83, 0x05, 0x09, 0x00, 0x00, 0x00, 0x80, 0xb6, 0xf9, 0x7f, 0x94, 0x11, 0xb8, 0xbb, 0xbb, 0xbb, 0xbb, 0x60};
constexpr std::array<unsigned, 4> media_beats{8, 9, 12, 13};
// Independent clean SECDED backing words, low wire byte first. Each includes
// the real surrounding sentinels; the extra byte is real data, not a PHY error.
constexpr std::array<const char*, 4> media_literals{
    "bf66a290cda854b0b8746eb381ef8a7692fcbaf79c3281ec08f4a071ff8d23a3ce2ad6e4"
    "2644fe4c4520cca8a9ed4cef5d6702ee8aed2255d86e3964806c91e3ddc9ff1bc60ceb1f",
    "289c71e10f9522b78101a02b99debb67835e933314aab0dd39e582583b05bb92ff1bc7c6"
    "0c8076447411fd990bc78867555633dfbb4f099150e62855b1ddf3c29941f70a7793ffb7",
    "b667a092c9ac5034307d6fb183eb8e721674b3f69e3085e80c702878fe8f21a7ca2e526c"
    "2f45fc4e4124c82c21e54deddf6346c3e082c700008000a06d7ebf28190277eeeeee2e30",
    "bfaa388af89d41251257ab299bdabf6307d69a3216a8b4d93d610a513a07b996fb1f434e"
    "058174467015f91d83ce8965575237db3fc7009052e42c51b5597bcb9843f50e73977b3f"
};

struct Slice {
    Word addr;
    unsigned bytes;
    std::uint64_t little_endian;
};
constexpr std::array<Slice, 4> fixed_slices{{
    {0x23d, 1, 0x33ULL},
    {0x23e, 2, 0x3facULL},
    {0x240, 8, 0x02dc8a543f0b89c4ULL},
    {0x248, 1, 0x00ULL}
}};
constexpr std::array<Slice, 5> dynamic_slices{{
    {0x32d, 1, 0x0dULL},
    {0x32e, 2, 0x0583ULL},
    {0x330, 8, 0x7ff9b68000000009ULL},
    {0x338, 8, 0x60bbbbbbbbb81194ULL},
    {0x340, 1, 0xa7ULL}
}};

struct Case {
    const char* name;
    unsigned tag, destination;
    bool fixed, tail;

    Word base() const { return fixed ? fixed_base : dynamic_base; }
    unsigned packed_bytes() const { return fixed ? fixed_frame.size() : dynamic_frame.size() + unsigned(tail); }
    unsigned reads() const { return 4 + unsigned(tail); }
    unsigned outcome() const { return tail ? transfer_fail : ok; }
    unsigned status() const { return tail ? de_error : ok; }
    unsigned codec() const { return tail ? raw_size : ok; }
    const Slice& slice(unsigned i) const { return fixed ? fixed_slices[i] : dynamic_slices[i]; }
};
constexpr std::array<Case, 4> cases{{
    {"real-fixed", 0xa7, 0x05c, true, false},
    {"real-dynamic", 0x6e, 0x15c, false, false},
    {"real-trailing-byte", 0xd3, 0x25c, false, true},
    {"real-dynamic-recovery", 0xb4, 0x35c, false, false}
}};

Row expected_payload(bool fixed) {
    Row out{};
    if (fixed) {
        constexpr std::array<Byte, 4> motif{0x31, 0x7f, 0xc2, 0x09};
        for (unsigned i = 0; i < 28; ++i)
            out[i] = motif[i % 4];
        out[28] = 0xe1; out[29] = 0x22; out[30] = 0x59; out[31] = 0xb4;
    } else {
        for (unsigned i = 0; i < 29; ++i)
            out[i] = (i & 1) ? 0xff : 0x41;
        out[29] = 0x41; out[30] = 0x41; out[31] = 0xff;
    }
    return out;
}

Byte memory_byte(Word addr) {
    if (addr >= fixed_base && addr - fixed_base < fixed_frame.size())
        return fixed_frame[addr - fixed_base];
    if (addr >= dynamic_base && addr - dynamic_base < dynamic_frame.size())
        return dynamic_frame[addr - dynamic_base];
    if (addr == tail_addr)
        return trailing_byte;
    return static_cast<Byte>((addr * 113u) ^ (addr >> 4) ^ 0x47u);
}

Beat media_data(unsigned beat) {
    Beat bytes{};
    for (unsigned i = 0; i < bytes.size(); ++i)
        bytes[i] = memory_byte(beat * 64 + i);
    return bytes;
}

unsigned nibble(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
    throw std::runtime_error("invalid literal codeword");
}

Code code_from_hex(const char* hex) {
    Code out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = static_cast<Byte>((nibble(hex[2*i]) << 4) | nibble(hex[2*i+1]));
    if (hex[2*out.size()] != '\0')
        throw std::runtime_error("extra media code bytes");
    return out;
}

template <unsigned N, typename Wide>
std::array<Byte, N> unpack(const Wide& wide) {
    std::array<Byte, N> bytes{};
    for (unsigned b = 0; b < N; ++b)
        bytes[b] = static_cast<Byte>(wide[b / 4] >> (8*(b % 4)));
    return bytes;
}

template <unsigned N, typename Wide>
void pack(Wide& wide, const std::array<Byte, N>& bytes) {
    static_assert(N % 4 == 0);
    for (unsigned w = 0; w < N / 4; ++w) {
        wide[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            wide[w] |= Word(bytes[4*w + b]) << (8*b);
    }
}

struct EndInflate {
    z_stream& z;
    ~EndInflate() { inflateEnd(&z); }
};

struct PendingPhy {
    unsigned index, token, due, beat;
    bool tail;
};

struct OwnedRow {
    unsigned cta, row;
    Word strobe;
    Row bytes;
    bool landed = false;
};

struct LsuSample {
    unsigned accepted, responded, tag = 0, mask = 0;
    Row bytes{};
};

struct Progress {
    unsigned arm = 0, src_req = 0, src_rsp = 0, guard_req = 0, guard_rsp = 0;
    unsigned phy_req = 0, phy_rsp = 0, ingress = 0, writes = 0, commits = 0;
    unsigned done = 0, retire = 0, recipients = 0, agg = 0;
    std::array<unsigned, ctas> committed_bytes{};
};

struct Totals {
    unsigned launches = 0, arms = 0, done = 0, retire = 0, aggregates = 0, success = 0, transfer = 0;
    unsigned cta_events = 0, src_req = 0, src_rsp = 0, compressed_bytes = 0;
    unsigned guard_req = 0, guard_rsp = 0, phy_req = 0, phy_rsp = 0, phy_write = 0, phy_error = 0;
    unsigned ingress = 0, dma = 0, strobes = 0, commits = 0, bytes = 0;
    unsigned seeded = 0, readbacks = 0, causal_reads = 0, tail_accepted = 0, tail_returned = 0;
    unsigned tail_hold = 0, tail_after_commits = 0, cta_hold = 0, agg_hold = 0, queued = 0;
    unsigned libz = 0, libz_remainder = 0;
    std::array<unsigned, 2> channels{}, btypes{};
    std::array<unsigned, 4> beats{};
    std::array<unsigned, ctas> dma_cta{}, cta_by_id{};
};
class Bench {
public:
    Bench() {
        for (unsigned i = 0; i < backing.size(); ++i)
            backing[i] = code_from_hex(media_literals[i]);
        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = dut.cmd_tag = dut.cmd_source_base = dut.cmd_lmem_base = 0;
        dut.cmd_rank = 1;
        dut.cmd_elem_log2 = 2;
        dut.cmd_shape = dut.cmd_extent = 8;
        dut.cmd_origin = dut.cmd_oob_fill = 0;
        dut.cmd_strides[0] = 4;
        for (unsigned i = 1; i < 5; ++i)
            dut.cmd_strides[i] = 0;
        dut.cmd_cta_mask = selected;
        dut.cmd_expected_bytes = 32;
        dut.cmd_swizzle = dut.cmd_im2col = dut.cmd_batch = dut.cmd_step = dut.cmd_dilation = dut.cmd_pad = 0;
        dut.cmd_decompress = 1;
        dut.cmd_codec = 2;
        dut.cmd_input_bytes = 0;
        dut.inject_wrong_echo = dut.inject_rsp_op = dut.inject_rsp_tag = 0;
        dut.cta_ready = canary;
        dut.agg_ready = 0;
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        pack<32>(dut.lsu_wdata, Row{});
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            dut.phy_cpl_token[ch] = 0;
            pack<72>(dut.phy_cpl_rcode[ch], Code{});
        }
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0;
            dut.eval();
            dut.clk = 1;
            dut.eval();
        }
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
    }

    void run() {
        verify_libz();
        for (const auto& c : cases)
            for (unsigned q = 0; q < ctas; ++q)
                for (unsigned row = c.destination/32 - 1; row <= c.destination/32 + 2; ++row) {
                    auto& bytes = image[q][row];
                    for (unsigned b = 0; b < bytes.size(); ++b)
                        bytes[b] = static_cast<Byte>((57*q + 19*row + 13*b) ^ 0xa5);
                    request_lsu(q, row, true, bytes);
                    ++total.seeded;
                }

        offer(0);
        for (unsigned i = 0; i < cases.size(); ++i) {
            tick();
            verify(active == &cases[i] && !queued, "offered descriptor did not take first idle edge");
            if (active->tail) {
                wait([&] { return p.commits == 16 && p.phy_req == 5; },
                     "real tail was not independently owed after complete sparse DMA work");
                verify(pending[1] && pending[1]->tail && pending[1]->due == 0 && p.phy_rsp == 4 &&
                       p.src_rsp == 4 && !p.done && !p.retire && !dut.cta_valid && !dut.agg_valid,
                       "typed result or source slice escaped before tail token");
                offer(i + 1); // Next genuine job must wait for this failed owner to release.
                read_lsu(0, active->destination / 32);
                ++total.causal_reads;
                read_lsu(2, active->destination / 32 + 1);
                ++total.causal_reads;
                verify(pending[1] && pending[1]->tail && p.commits == 16 && p.phy_rsp == 4 && !p.done,
                       "provisional bytes not proven by independent real LSU before tail acknowledgment");
                pending[1]->due = cycles + 9;
            }
            wait([&] { return p.done == 1; }, "engine did not produce actual terminal");
            if (!queued && i + 1 < cases.size())
                offer(i + 1);
            wait([&] { return dut.cta_valid == selected; }, "both selected typed CTA records not offered");
            for (unsigned n = 0; n < 4; ++n) {
                tick();
                verify(dut.cta_valid == selected, "both held CTA records were not retained");
            }
            const unsigned first = (i & 1) ? 1 : 4;
            dut.cta_ready = canary | first;
            tick();
            verify(p.recipients == first, "first CTA was not independently accepted");
            for (unsigned n = 0; n < 6; ++n) {
                tick();
                verify(dut.cta_valid == (selected & ~first), "held sibling dropped or served CTA replayed");
            }
            dut.cta_ready = canary | selected;
            tick();
            dut.cta_ready = canary;
            verify(p.recipients == selected, "both actual typed mailbox transfers missing");
            wait([&] { return bool(dut.agg_valid); }, "aggregate did not follow both selected transfers");
            for (unsigned n = 0; n < 8; ++n) {
                tick();
                verify(dut.agg_valid, "held aggregate withdrew VALID");
            }
            dut.agg_ready = 1;
            tick();
            dut.agg_ready = 0;
            verify(!active && total.aggregates == i + 1, "aggregate did not close exactly one owner");
        }
        for (const auto& c : cases)
            for (unsigned q = 0; q < ctas; ++q)
                for (unsigned row = c.destination/32 - 1; row <= c.destination/32 + 2; ++row)
                    read_lsu(q, row);
        for (unsigned n = 0; n < 4; ++n)
            tick();
        verify_totals();
    }

    void report() const {
        std::cout << "PASS dxa_v2_guarded_cta_deflate_huffman checks=" << checks << " cycles=" << cycles
                  << " libz_cases=" << total.libz << " libz_remainder=" << total.libz_remainder
                  << " btype1=" << total.btypes[0] << " btype2=" << total.btypes[1]
                  << " launches=" << total.launches << " arms=" << total.arms << " done=" << total.done
                  << " retires=" << total.retire << " cta_events=" << total.cta_events << " aggregates=" << total.aggregates
                  << " success=" << total.success << " transfer_fail=" << total.transfer
                  << " src_requests=" << total.src_req << " src_responses=" << total.src_rsp
                  << " compressed_bytes=" << total.compressed_bytes
                  << " guard_reads=" << total.guard_req << " guard_returns=" << total.guard_rsp
                  << " phy_reads=" << total.phy_req << " phy_returns=" << total.phy_rsp
                  << " phy_errors=" << total.phy_error << " phy_writes=" << total.phy_write
                  << " lane0=" << total.channels[0] << " lane1=" << total.channels[1]
                  << " beat8=" << total.beats[0] << " beat9=" << total.beats[1]
                  << " beat12=" << total.beats[2] << " beat13=" << total.beats[3]
                  << " ingress=" << total.ingress << " dma=" << total.dma << " strobes=" << total.strobes
                  << " commits=" << total.commits << " written_lanes=" << total.bytes
                  << " dma0=" << total.dma_cta[0] << " dma1=" << total.dma_cta[1] << " dma2=" << total.dma_cta[2]
                  << " cta0=" << total.cta_by_id[0] << " cta1=" << total.cta_by_id[1] << " cta2=" << total.cta_by_id[2]
                  << " seeded=" << total.seeded << " readbacks=" << total.readbacks << " causal_reads=" << total.causal_reads
                  << " tail_accept=" << total.tail_accepted << " tail_return=" << total.tail_returned
                  << " tail_hold=" << total.tail_hold << " post_commit_hold=" << total.tail_after_commits
                  << " cta_hold=" << total.cta_hold << " agg_hold=" << total.agg_hold
                  << " queued=" << total.queued << '\n';
    }

private:
    Vtb_dxa_v2_guarded_cta_service_top dut;
    std::array<Code, 4> backing{};
    std::array<std::array<Row, rows>, ctas> image{};
    std::array<std::optional<PendingPhy>, 2> pending{};
    std::optional<OwnedRow> row_op;
    const Case* active = nullptr;
    const Case* queued = nullptr;
    Progress p;
    Totals total;
    unsigned checks = 0, cycles = 0, lsu_tag = 0;

    void verify(bool condition, const char* why) {
        ++checks;
        if (!condition)
            throw std::runtime_error(std::string(active ? active->name : "idle") + ": " + why +
                " at cycle " + std::to_string(cycles) + ", source/PHY/commit " +
                std::to_string(p.src_rsp) + "/" + std::to_string(p.phy_rsp) + "/" + std::to_string(p.commits));
    }

    template <typename Ready>
    void wait(Ready ready, const char* why) {
        for (unsigned n = 0; n < 1600 && !ready(); ++n)
            tick();
        verify(ready(), why);
    }

    void verify_libz() {
        verify(std::string(ZLIB_VERSION) == "1.3.1" && std::string(zlibVersion()) == "1.3.1",
               "pinned real libz runtime and headers are required");
        for (const auto& c : cases) {
            std::vector<Byte> input;
            for (unsigned i = 0; i < c.packed_bytes(); ++i)
                input.push_back(memory_byte(c.base() + i));
            const unsigned btype = (input[0] >> 1) & 3u;
            verify((input[0] & 1) && btype == (c.fixed ? 1u : 2u), "independent first/final Huffman block type differs");
            z_stream z{};
            verify(inflateInit2(&z, -15) == Z_OK, "libz raw inflater could not initialize");
            const EndInflate end{z};
            std::array<Byte, 33> result{};
            z.next_in = input.data();
            z.avail_in = uInt(input.size());
            z.next_out = result.data();
            z.avail_out = uInt(result.size());
            verify(inflate(&z, Z_FINISH) == Z_STREAM_END && z.total_out == 32 &&
                   z.avail_in == unsigned(c.tail) && z.total_in == input.size() - unsigned(c.tail),
                   "real libz EOB consumption/decoded size differs");
            if (c.tail)
                verify(z.next_in == input.data() + dynamic_frame.size() && *z.next_in == trailing_byte,
                       "libz did not leave the isolated true trailing byte unconsumed");
            verify(result_to_row(result) == expected_payload(c.fixed), "real libz data and independent literal differ");
            ++total.libz;
            total.libz_remainder += z.avail_in;
            ++total.btypes[btype - 1];
        }
    }

    static Row result_to_row(const std::array<Byte, 33>& result) {
        Row row{};
        for (unsigned b = 0; b < row.size(); ++b)
            row[b] = result[b];
        return row;
    }

    void offer(unsigned i) {
        verify(!queued && !dut.cmd_valid, "host changed pending command");
        queued = &cases[i];
        dut.cmd_tag = queued->tag;
        dut.cmd_source_base = queued->base();
        dut.cmd_lmem_base = queued->destination;
        dut.cmd_input_bytes = queued->packed_bytes();
        dut.cmd_valid = 1;
    }

    static unsigned count_for(unsigned cta) { return selected & (1u << cta) ? 32u : 0u; }

    OwnedRow expected_row(unsigned ordinal) const {
        const unsigned elem = ordinal / 2;
        const unsigned addr = active->destination + 4*elem;
        const unsigned off = addr % 32;
        const auto bytes = expected_payload(active->fixed);
        OwnedRow row{(ordinal % 2) * 2, addr / 32, Word{0xf} << off, {}, false};
        for (unsigned i = 0; i < 4; ++i)
            row.bytes[off + i] = bytes[elem*4 + i];
        return row;
    }
    void observe_deliveries() {
        const unsigned visible = dut.cta_valid;
        if (visible) {
            verify(active && p.retire == 1 && !p.agg && visible == (selected & ~p.recipients),
                   "typed CTA work preceded true receiver retirement or repeated a recipient");
            for (unsigned q = 0; q < ctas; ++q) {
                const unsigned bit = 1u << q;
                if (!(visible & bit))
                    continue;
                verify(dut.cta_tag[q] == active->tag && dut.cta_outcome[q] == active->outcome() &&
                       dut.cta_bytes[q] == count_for(q), "typed held CTA outcome/tag or exact committed prefix differs");
                if (dut.cta_ready & bit) {
                    p.recipients |= bit;
                    ++total.cta_events;
                    ++total.cta_by_id[q];
                } else {
                    ++total.cta_hold;
                }
            }
        }
        if (!dut.agg_valid)
            return;
        verify(active && p.retire == 1 && !p.agg && !visible && p.recipients == selected,
               "typed aggregate preceded actual independent CTA acceptance");
        verify(dut.agg_tag == active->tag && dut.agg_cta_mask == selected && dut.agg_notified_mask == selected &&
               dut.agg_outcome == active->outcome() && dut.agg_status == active->status() &&
               dut.agg_codec_status == active->codec(),
               "aggregate hid raw SIZE2 or changed exact typed outcome/owner");
        for (unsigned q = 0; q < ctas; ++q)
            verify(dut.agg_bytes[q] == count_for(q), "typed aggregate invented or rolled back committed bytes");
        if (dut.agg_ready) {
            ++p.agg;
            ++total.aggregates;
            total.success += unsigned(!active->tail);
            total.transfer += unsigned(active->tail);
            total.queued += unsigned(queued != nullptr);
        } else {
            ++total.agg_hold;
        }
    }

    void observe_terminals() {
        verify(bool(dut.expect_fire) == bool(dut.expect_valid && dut.expect_ready) &&
               bool(dut.done_fire) == bool(dut.done_valid && dut.done_ready) &&
               bool(dut.retire_fire) == bool(dut.retire_valid && dut.retire_ready),
               "wrapper passive control handshake mismatch");
        if (dut.retire_valid) {
            verify(active && p.done == 1 && !p.retire && dut.retire_tag == active->tag &&
                   dut.retire_cta_mask == selected && dut.retire_outcome == active->outcome() &&
                   dut.retire_status == active->status() && dut.retire_codec_status == active->codec(),
                   "receiver did not preserve actual Huffman engine typed result");
            for (unsigned q = 0; q < ctas; ++q)
                verify(dut.retire_bytes[q] == count_for(q), "receiver transfer count differs");
            if (dut.retire_fire) {
                ++p.retire;
                ++total.retire;
            }
        }
        if (dut.done_valid) {
            verify(active && p.arm == 1 && !p.done && !row_op && !pending[0] && !pending[1] &&
                   p.src_req == active->reads() && p.src_rsp == active->reads() &&
                   p.guard_req == active->reads() && p.guard_rsp == active->reads() &&
                   p.phy_req == active->reads() && p.phy_rsp == active->reads() &&
                   p.ingress == 16 && p.writes == 16 && p.commits == 16,
                   "engine Huffman terminal escaped real guarded source or committed row debt");
            verify(dut.done_tag == active->tag && dut.done_cta_mask == selected &&
                   dut.done_status == active->status() && dut.done_codec_status == active->codec(),
                   "actual trailing byte did not map to DE_ERROR with raw SIZE2 (or clean result changed)");
            for (unsigned q = 0; q < ctas; ++q)
                verify(dut.done_bytes[q] == count_for(q) && p.committed_bytes[q] == count_for(q),
                       "engine counted other than actual selected committed bytes");
            if (dut.done_fire) {
                ++p.done;
                ++total.done;
            }
        }
        if (dut.expect_valid) {
            verify(active && !p.arm && dut.expect_tag == active->tag &&
                   dut.expect_cta_mask == selected && dut.expect_bytes == 32,
                   "Huffman descriptor did not reserve exact sparse 32-byte output");
            if (dut.expect_fire) {
                ++p.arm;
                ++total.arms;
            }
        }
    }

    void observe_stock() {
        const unsigned fire = dut.bank_valid & dut.bank_ready;
        verify(fire == dut.bank_fire, "DMA accepted edge was not actual stock bank fire");
        for (unsigned q = 0; q < ctas; ++q)
            if (!(fire & (1u << q)))
                verify(!dut.bank_write_mask[q], "unselected or stalled stock bank enabled a write");

        if (dut.commit_valid) {
            verify(active && row_op && row_op->landed && !dut.commit_error && dut.commit_id == row_op->cta &&
                   !dut.ingress_valid && !dut.bank_valid, "CTA commit did not follow an earlier actual bank write");
            if (dut.commit_ready) {
                p.committed_bytes[row_op->cta] += 4;
                ++p.commits;
                ++total.commits;
                row_op.reset();
            }
        }
        if (dut.bank_valid) {
            verify(active && row_op && !row_op->landed, "unowned, duplicate or unselected stock DMA offer");
            auto& row = *row_op;
            const unsigned q = row.cta;
            verify(dut.bank_valid == (1u << q) && dut.bank_row[q] == row.row && dut.bank_strb[q] == row.strobe &&
                   unpack<32>(dut.bank_data[q]) == row.bytes, "real selected bank row, byte lanes or data differ");
            if (fire) {
                unsigned mask = 0;
                for (unsigned i = 0; i < row.bytes.size(); ++i)
                    if (row.strobe & (Word{1} << i)) {
                        image[q][row.row][i] = row.bytes[i];
                        mask |= 1u << (i / 8);
                        ++total.bytes;
                    }
                verify(mask && !(mask & (mask - 1)) && dut.bank_write_mask[q] == mask,
                       "actual bank write mask differs from independent packed data mask");
                row.landed = true;
                ++p.writes;
                ++total.dma;
                ++total.strobes;
                ++total.dma_cta[q];
            }
        }
        if (dut.ingress_valid) {
            verify(active && p.arm && p.src_rsp && !row_op && p.ingress < 16,
                   "decoded row offered before actual source or beyond complete payload");
            const auto row = expected_row(p.ingress);
            verify(dut.ingress_id == row.cta && dut.ingress_row == row.row && dut.ingress_strb == row.strobe &&
                   unpack<32>(dut.ingress_data) == row.bytes, "Huffman data/row did not match independent exact oracle");
            if (dut.ingress_ready) {
                row_op = row;
                ++p.ingress;
                ++total.ingress;
            }
        }
    }

    void observe_source() {
        verify(bool(dut.service_read_pending) == (p.guard_req != p.guard_rsp),
               "physical guard debt did not follow actual read admission and retirement");
        if (dut.src_rsp_valid) {
            const unsigned i = p.src_rsp;
            verify(active && i < active->reads() && i < p.guard_rsp && i < p.src_req &&
                   !dut.src_rsp_error && !dut.src_rsp_corrected &&
                   dut.src_rsp_data == active->slice(i).little_endian,
                   "real source alignment, exact little-endian bytes or read status differs");
            if (i == 4)
                verify(active->tail && p.commits == 16 && total.tail_returned == 1 &&
                       dut.src_rsp_data == trailing_byte, "isolated real tail was not delivered after provisional rows");
            if (dut.src_rsp_ready) {
                ++p.src_rsp;
                ++total.src_rsp;
                total.compressed_bytes += active->slice(i).bytes;
            }
        }
        if (dut.guard_rsp_valid) {
            const unsigned i = p.guard_rsp;
            verify(active && i < active->reads() && i < p.phy_rsp && i < p.guard_req &&
                   dut.guard_rsp_op == 0 && !dut.guard_rsp_write && dut.guard_rsp_tag == read_tag &&
                   !dut.guard_rsp_error && !dut.guard_rsp_corrected &&
                   unpack<64>(dut.guard_rsp_data) == media_data(active->slice(i).addr >> 6),
                   "guard reply lost real PHY identity, decoded sentinels or source data");
            if (dut.guard_rsp_ready) {
                ++p.guard_rsp;
                ++total.guard_rsp;
            }
        }
        if (dut.guard_req_valid) {
            const unsigned i = p.guard_req;
            verify(active && i < active->reads() && i < p.src_req && dut.guard_req_op == 0 &&
                   dut.guard_req_tag == read_tag && dut.guard_req_strobe == 0 &&
                   unpack<64>(dut.guard_req_data) == Beat{} &&
                   dut.guard_req_beat == (active->slice(i).addr >> 6),
                   "guard offered an extra read/write or changed exact physical beat mapping");
            if (dut.guard_req_ready) {
                ++p.guard_req;
                ++total.guard_req;
            }
        }
        if (dut.src_valid) {
            const unsigned i = p.src_req;
            verify(active && p.arm && i < active->reads() && dut.src_addr == active->slice(i).addr &&
                   (1u << dut.src_size) == active->slice(i).bytes,
                   "DXA actual feeder requested non-fixture address/size or read outside declared raw extent");
            if (dut.src_ready) {
                ++p.src_req;
                ++total.src_req;
            }
        }
    }

    unsigned media_index(unsigned beat) {
        for (unsigned i = 0; i < media_beats.size(); ++i)
            if (media_beats[i] == beat)
                return i;
        verify(false, "physical media requested unprovisioned fixture beat");
        return 0;
    }

    void observe_phy() {
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u << ch;
            if (pending[ch] && pending[ch]->tail && (!pending[ch]->due || cycles < pending[ch]->due)) {
                verify(active && active->tail && p.phy_rsp == 4 && p.guard_rsp == 4 && p.src_rsp == 4 &&
                       !dut.done_valid && !dut.retire_valid && !dut.cta_valid && !dut.agg_valid,
                       "real held tail allowed premature decode terminal, mailbox or aggregate");
                ++total.tail_hold;
                total.tail_after_commits += unsigned(p.commits == 16);
            }
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                verify(active && pending[ch] && pending[ch]->index == p.phy_rsp &&
                       dut.phy_cpl_token[ch] == pending[ch]->token, "actual PHY acknowledgment token was not owed");
                total.phy_error += unsigned(bool(dut.phy_cpl_error & bit));
                if (pending[ch]->tail) {
                    verify(ch == 1 && pending[ch]->beat == 13 && p.commits == 16 && p.writes == 16 &&
                           total.causal_reads == 2 && total.tail_after_commits >= 8 &&
                           !(dut.phy_cpl_error & bit) && !dut.done_valid,
                           "tail token did not prove actual clean delayed acknowledgment after 16 true commits");
                    ++total.tail_returned;
                }
                pending[ch].reset();
                ++p.phy_rsp;
                ++total.phy_rsp;
            }
            if (!(dut.phy_cmd_valid & bit))
                continue;
            if (dut.phy_cmd_op[ch] == 3) {
                total.phy_write += unsigned(bool(dut.phy_cmd_ready & bit));
                verify(false, "read-only raw DEFLATE fixture offered HBM WRITE");
            }
            if (dut.phy_cmd_op[ch] != 2)
                continue;
            const unsigned i = p.phy_req;
            const Word beat = (((Word(dut.phy_cmd_row[ch]) * 8 + dut.phy_cmd_bank[ch]) * 64 +
                                dut.phy_cmd_col[ch]) * 2) + ch;
            verify(active && i < active->reads() && i < p.guard_req && beat == (active->slice(i).addr >> 6),
                   "actual physical READ offered excess/wrong beat/channel");
            if (dut.phy_cmd_ready & bit) {
                verify(!pending[ch], "new real physical READ replaced outstanding token");
                const bool tail = i == 4;
                const auto idx = media_index(beat);
                pending[ch] = PendingPhy{i, dut.phy_cmd_token[ch], tail ? 0 : cycles + 3 + i % 3, beat, tail};
                total.tail_accepted += unsigned(tail);
                ++p.phy_req;
                ++total.phy_req;
                ++total.beats[idx];
                ++total.channels[ch];
            }
        }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u << ch;
            if ((cycles + 2*ch) % 5 != 1)
                dut.phy_cmd_ready |= bit;
            if (pending[ch] && pending[ch]->due && pending[ch]->due <= cycles) {
                dut.phy_cpl_valid |= bit;
                dut.phy_cpl_token[ch] = pending[ch]->token;
                pack<72>(dut.phy_cpl_rcode[ch], backing[media_index(pending[ch]->beat)]);
            }
        }
    }

    LsuSample tick() {
        verify(cycles < max_cycles, "fixed Huffman workload exceeded cycle cap");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        verify(!dut.inject_wrong_echo_fire && !dut.service_read_poison &&
               !dut.service_guard_protocol_fault && !dut.receiver_protocol_fault &&
               !dut.dispatch_protocol_fault && !dut.guard_protocol_fault &&
               !dut.phy_protocol_fault && !dut.refresh_overdue && !dut.hbm_corrected_pulse,
               "ordinary codec status must not become a media/ownership/protocol diagnostic");
        const bool launch = dut.cmd_valid && dut.cmd_ready;
        verify(bool(dut.cmd_valid) == (queued != nullptr) && bool(dut.launch_fire) == launch &&
               bool(dut.engine_launch_fire) == launch, "actual child launch disagreed with public guarded admission");
        if (queued)
            verify(dut.cmd_tag == queued->tag && dut.cmd_source_base == queued->base() &&
                   dut.cmd_lmem_base == queued->destination && dut.cmd_input_bytes == queued->packed_bytes(),
                   "queued descriptor changed before real acceptance");
        if (active)
            verify(!dut.cmd_ready && !launch, "next owner admitted before prior aggregate actually transferred");

        observe_deliveries();
        observe_terminals();
        observe_stock();
        observe_source();
        observe_phy();

        LsuSample result{unsigned(dut.lsu_valid & dut.lsu_ready), unsigned(dut.lsu_rsp_valid & dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < ctas; ++q)
            if (result.responded & (1u << q)) {
                verify(result.responded == (1u << q), "ambiguous independent stock LSU receipt");
                result.tag = dut.lsu_rsp_tag[q];
                result.mask = dut.lsu_rsp_mask[q];
                result.bytes = unpack<32>(dut.lsu_rsp_data[q]);
            }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        if (active && p.agg)
            active = nullptr;
        if (launch) {
            verify(!active && queued && !row_op && !pending[0] && !pending[1],
                   "launch overlapped unresolved real source/stock ownership");
            active = queued;
            queued = nullptr;
            p = {};
            dut.cmd_valid = 0;
            ++total.launches;
        }
        return result;
    }

    unsigned request_lsu(unsigned q, unsigned row, bool write, const Row& bytes) {
        const unsigned select = 1u << q;
        const unsigned tag = lsu_tag++ & 255u;
        dut.lsu_valid = select;
        dut.lsu_write = write;
        dut.lsu_row = row;
        dut.lsu_tag = tag;
        pack<32>(dut.lsu_wdata, bytes);
        for (unsigned n = 0; n < 120; ++n)
            if (tick().accepted == select) {
                dut.lsu_valid = 0;
                return tag;
            }
        verify(false, "stock LSU request did not really transfer");
        return 0;
    }

    void read_lsu(unsigned q, unsigned row) {
        const unsigned tag = request_lsu(q, row, false, Row{});
        const unsigned select = 1u << q;
        wait([&] { return bool(dut.lsu_rsp_valid & select); }, "true stock readback not presented");
        dut.lsu_rsp_ready = select;
        const auto rsp = tick();
        dut.lsu_rsp_ready = 0;
        verify(rsp.responded == select && rsp.tag == tag && rsp.mask == 0xf &&
               rsp.bytes == image[q][row], "independent true stock payload/neighbor/unselected sentinel differs");
        ++total.readbacks;
    }

    void verify_totals() {
        verify(!active && !queued && !row_op && !pending[0] && !pending[1] &&
               total.libz == 4 && total.libz_remainder == 1 && total.btypes == std::array<unsigned, 2>{1, 3},
               "real independent raw reference or transaction count differs");
        verify(total.launches == 4 && total.arms == 4 && total.done == 4 && total.retire == 4 &&
               total.aggregates == 4 && total.success == 3 && total.transfer == 1 &&
               total.cta_events == 8 && total.cta_by_id == std::array<unsigned, ctas>{4, 0, 4} &&
               total.cta_hold >= 60 && total.agg_hold == 32 && total.queued == 3,
               "actual typed/held CTA/aggregate coverage differs");
        verify(total.src_req == 17 && total.src_rsp == 17 && total.compressed_bytes == 70 &&
               total.guard_req == 17 && total.guard_rsp == 17 && total.phy_req == 17 && total.phy_rsp == 17 &&
               total.phy_error == 0 && total.phy_write == 0 && total.channels == std::array<unsigned, 2>{14, 3} &&
               total.beats == std::array<unsigned, 4>{2, 2, 12, 1},
               "real aligned raw source/guard/PHY traffic differs");
        verify(total.ingress == 64 && total.dma == 64 && total.strobes == 64 && total.commits == 64 &&
               total.bytes == 256 && total.dma_cta == std::array<unsigned, ctas>{32, 0, 32} &&
               total.seeded == 48 && total.readbacks == 50 && total.causal_reads == 2 &&
               total.tail_accepted == 1 && total.tail_returned == 1 && total.tail_hold >= 8 &&
               total.tail_after_commits >= 8,
               "real stock commits/retained prefix or delayed clean trailing byte witness differs");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench bench;
        bench.run();
        bench.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_dxa_v2_guarded_cta_deflate_huffman: " << e.what() << '\n';
        return 1;
    }
}
