// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_hbm_cta_lmem.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using u8 = std::uint8_t;
using u32 = std::uint32_t;
constexpr unsigned ncta = 3, rows = 128, row_bytes = 32;
constexpr u32 normal_src = 0x23d, snappy_src = 0x2be;
constexpr std::array<u32, 5> words{0x6107bf99, 0xe0214d32, 0x8401cc11, 0x9a5f0023, 0x4dbb25ed};
constexpr std::array<u8, 7> frame{8, 0x08, 'S', 'n', 'A', 0x05, 1};
using Row = std::array<u8, row_bytes>;
using HbmCode = std::array<u32, 18>;

struct Slice {
    u32 address;
    unsigned log2_size;
};

struct Case {
    const char* name;
    bool snappy;
    unsigned tag, destination, element_bytes;
    std::vector<u8> payload;
    std::vector<Slice> reads;
    std::vector<u32> beats;
};

Case direct_case() {
    Case c{"direct", false, 0xa7, 0x03c, 4, {}, {}, {8, 9, 9, 9, 9, 9}};
    for (unsigned i = 0; i < words.size(); ++i) {
        c.reads.push_back({normal_src + 4 * i, 2});
        for (unsigned j = 0; j < 4; ++j)
            c.payload.push_back(static_cast<u8>(words[i] >> (8 * j)));
    }
    return c;
}

Case snappy_case() {
    return {"raw Snappy", true, 0x6e, 0x11c, 2,
            {'S', 'n', 'A', 'A', 'A', 'A', 'A', 'A'},
            {{0x2be, 1}, {0x2c0, 2}, {0x2c4, 0}}, {10, 11, 11}};
}

u8 memory_byte(u32 addr) {
    if (addr >= normal_src && addr - normal_src < 20) {
        const auto offset = addr - normal_src;
        return static_cast<u8>(words[offset / 4] >> (8 * (offset % 4)));
    }
    if (addr >= snappy_src && addr - snappy_src < frame.size())
        return frame[addr - snappy_src];
    return static_cast<u8>((addr * 113u) ^ (addr >> 4) ^ 0x47u);
}

HbmCode encode(u32 beat) {
    // Independent extended-Hamming (72,64) reference, one code per lane.
    HbmCode out{};
    const auto set = [&](unsigned bit) { out[bit / 32] |= u32{1} << (bit % 32); };
    for (unsigned lane = 0; lane < 8; ++lane) {
        unsigned data_bit = 0, syndrome = 0, parity = 0;
        for (unsigned pos = 1; pos <= 71; ++pos) {
            if (!(pos & (pos - 1)))
                continue;
            if ((memory_byte(beat * 64 + lane * 8 + data_bit / 8) >> (data_bit % 8)) & 1u) {
                set(lane * 72 + pos - 1);
                syndrome ^= pos;
                parity ^= 1;
            }
            ++data_bit;
        }
        for (unsigned p = 1; p <= 64; p <<= 1)
            if (syndrome & p) {
                set(lane * 72 + p - 1);
                parity ^= 1;
            }
        if (parity)
            set(lane * 72 + 71);
    }
    return out;
}

template <typename Wide>
Row read_wide(const Wide& packed) {
    Row out{};
    for (unsigned i = 0; i < row_bytes; ++i)
        out[i] = static_cast<u8>(packed[i / 4] >> (8 * (i % 4)));
    return out;
}

template <typename Wide>
void write_wide(Wide& packed, const Row& row) {
    for (unsigned w = 0; w < row_bytes / 4; ++w) {
        packed[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            packed[w] |= u32{row[w * 4 + b]} << (b * 8);
    }
}

struct Return {
    unsigned due, token;
    bool first_split_tail;
    HbmCode code;
};

struct RowWrite {
    unsigned endpoint, row;
    u32 strb;
    Row data;
    bool landed = false;
};

struct Sample {
    unsigned accepted, responded, tag = 0, mask = 0;
    Row data{};
};

struct Progress {
    unsigned launched = 0, armed = 0, expect_wait = 0, done = 0, done_wait = 0;
    unsigned source = 0, guard_read = 0, phy_read = 0, phy_return = 0, guard_return = 0;
    unsigned requests = 0, writes = 0, commits = 0;
    std::array<unsigned, ncta> committed_bytes{};
};

class Bench {
public:
    Bench() {
        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = dut.snappy = dut.expect_ready = dut.done_ready = dut.commit_allow = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            dut.phy_cpl_token[ch] = 0;
            for (unsigned i = 0; i < 18; ++i)
                dut.phy_cpl_rcode[ch][i] = 0;
        }
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        write_wide(dut.lsu_wdata, Row{});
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

    void check(bool ok, const char* why) {
        ++checks;
        if (!ok)
            throw std::runtime_error(std::string(test ? test->name : "readback") + ": " + why +
                                     " at cycle " + std::to_string(cycles));
    }

    template <typename Predicate>
    void wait(Predicate predicate, const char* why) {
        for (unsigned n = 0; n < 800 && !predicate(); ++n)
            tick();
        check(predicate(), why);
    }

    void seed_all() {
        for (unsigned q = 0; q < ncta; ++q)
            for (unsigned row = 0; row < rows; ++row) {
                auto& bytes = image[q][row];
                for (unsigned b = 0; b < row_bytes; ++b)
                    bytes[b] = static_cast<u8>((57 * q + 19 * row + 13 * b) ^ 0xa5);
                lsu_request(q, row, true, bytes);
                ++seed_stores;
            }
    }

    void check_all() {
        for (unsigned q = 0; q < ncta; ++q)
            for (unsigned row = 0; row < rows; ++row)
                read(q, row);
    }

    void execute(const Case& c) {
        check(!test && !row_write && !phy[0] && !phy[1], "previous transfer left debt");
        test = &c;
        progress = {};
        dut.snappy = c.snappy;
        dut.cmd_valid = 1;
        dut.expect_ready = dut.done_ready = dut.commit_allow = 0;
        wait([&] { return progress.launched == 1; }, "DXA did not accept descriptor");
        dut.cmd_valid = 0;
        wait([&] { return progress.expect_wait >= 4; }, "expect was not held");
        dut.expect_ready = 1;
        wait([&] { return progress.armed == 1; }, "expect handshake missing");
        wait([&] { return bool(dut.commit_valid); }, "no bridge result after actual bank write");
        check(progress.writes == 1 && progress.requests == 1 && progress.commits == 0 &&
              dut.commit_id == 0 && !dut.commit_ready && !dut.done_valid,
              "first bank result did not remain held on both commit sides");
        if (!c.snappy) {
            // No synthesized result may substitute for these real bank
            // reads. CTA0 has landed the first element; CTA2 still has its
            // original sentinel for the same full stock row.
            read(0, 1);
            read(2, 1);
            causal_reads += 2;
            check(split_phy_hold >= 3, "first split beat tail was not stalled");
        } else {
            for (unsigned n = 0; n < 4; ++n)
                tick();
        }
        check(progress.writes == 1 && progress.requests == 1 && progress.commits == 0 &&
              dut.commit_valid && !dut.commit_ready && !dut.done_valid,
              "retarget, duplicate write or premature terminal during commit hold");
        dut.commit_allow = 1;
        wait([&] { return progress.done_wait >= 4; }, "done was not independently held");
        dut.done_ready = 1;
        tick();
        dut.done_ready = dut.expect_ready = 0;
        check(progress.done == 1 && progress.commits == expected_rows() &&
              progress.committed_bytes == std::array<unsigned, ncta>{
                  static_cast<unsigned>(c.payload.size()), 0, static_cast<unsigned>(c.payload.size())},
              "did not retire only the committed bytes of this transfer");
        test = nullptr;
        ++cases;
        for (unsigned n = 0; n < 4; ++n)
            tick();
    }

    void verify_totals() {
        check(cases == 2 && byte_reads == 8 && guard_reads == 9 && guard_returns == 9 &&
              phy_reads == 9 && phy_returns == 9 && phy_writes == 0 &&
              row_requests == 18 && dma_writes == 18 && bank_strobes == 18 && commits == 18 &&
              written_bytes == 56 && dma_cta == std::array<unsigned, ncta>{9, 0, 9} &&
              seed_stores == 384 && readbacks == 770 && causal_reads == 2 &&
              split_phy_hold >= 3 && expect_hold >= 8 && grant_hold >= 18 &&
              commit_hold >= 8 && done_hold >= 8,
              "exact combined workload or causal stall coverage differs");
    }

    void report() const {
        std::cout << "PASS dxa_v2_hbm_cta_lmem checks=" << checks << " cycles=" << cycles
                  << " cases=" << cases << " byte_reads=" << byte_reads
                  << " guard_reads=" << guard_reads << " guard_returns=" << guard_returns
                  << " phy_reads=" << phy_reads << " phy_returns=" << phy_returns << " phy_writes=" << phy_writes
                  << " row_requests=" << row_requests << " dma_writes=" << dma_writes
                  << " bank_strobes=" << bank_strobes << " commits=" << commits
                  << " written_bytes=" << written_bytes
                  << " cta0=" << dma_cta[0] << " cta1=" << dma_cta[1] << " cta2=" << dma_cta[2]
                  << " seed_stores=" << seed_stores << " readbacks=" << readbacks << " causal_reads=" << causal_reads
                  << " split_phy_hold=" << split_phy_hold << " expect_hold=" << expect_hold
                  << " grant_hold=" << grant_hold << " commit_hold=" << commit_hold << " done_hold=" << done_hold
                  << '\n';
    }

private:
    Vtb_dxa_v2_hbm_cta_lmem dut;
    const Case* test = nullptr;
    Progress progress;
    std::array<std::array<Row, rows>, ncta> image{};
    std::array<std::optional<Return>, 2> phy{};
    std::optional<RowWrite> row_write;
    std::array<unsigned, ncta> dma_cta{};
    unsigned next_tag = 0, checks = 0, cycles = 0, cases = 0;
    unsigned byte_reads = 0, guard_reads = 0, guard_returns = 0;
    unsigned phy_reads = 0, phy_returns = 0, phy_writes = 0, split_phy_hold = 0;
    unsigned row_requests = 0, dma_writes = 0, bank_strobes = 0, commits = 0, written_bytes = 0;
    unsigned expect_hold = 0, grant_hold = 0, commit_hold = 0, done_hold = 0;
    unsigned seed_stores = 0, readbacks = 0, causal_reads = 0;

    unsigned expected_rows() const {
        return 2 * (test->payload.size() / test->element_bytes);
    }

    RowWrite expected_write(unsigned ordinal) const {
        const unsigned q = (ordinal % 2) * 2;
        const unsigned base = (ordinal / 2) * test->element_bytes;
        const unsigned addr = test->destination + base;
        const unsigned offset = addr % row_bytes;
        RowWrite r{q, addr / row_bytes, 0, {}};
        for (unsigned b = 0; b < test->element_bytes; ++b) {
            r.strb |= u32{1} << (offset + b);
            r.data[offset + b] = test->payload[base + b];
        }
        return r;
    }

    void check_sources() {
        if (dut.src_valid) {
            check(test && progress.armed == 1 && progress.source < test->reads.size(),
                  "byte read before reservation or beyond reference workload");
            const auto want = test->reads[progress.source];
            check(dut.src_addr == want.address && dut.src_size == want.log2_size,
                  "wrong DXA byte read or aligned codec input slice");
            if (dut.src_ready) {
                ++progress.source;
                ++byte_reads;
            }
        }
        if (dut.guard_req_valid) {
            check(test && progress.armed == 1 && progress.guard_read < test->beats.size() &&
                  dut.guard_req_beat == test->beats[progress.guard_read] && dut.guard_req_tag == 0xd0,
                  "wrong aligned physical beat or tag at guard port 0");
            if (dut.guard_req_ready) {
                ++progress.guard_read;
                ++guard_reads;
            }
        }
        if (dut.guard_rsp_valid) {
            check(test && progress.guard_return < progress.phy_return &&
                  dut.guard_rsp_tag == 0xd0 && !dut.guard_rsp_write && !dut.guard_rsp_error,
                  "guard response arrived before actual PHY return or lost read status/tag");
            if (dut.guard_rsp_ready) {
                ++progress.guard_return;
                ++guard_returns;
            }
        }
    }

    void check_phy() {
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u << ch;
            if (phy[ch] && phy[ch]->first_split_tail && cycles < phy[ch]->due) {
                check(progress.guard_return == 1 && progress.requests == 0 &&
                      !dut.ingress_valid && !dut.bank_valid && !dut.commit_valid && !dut.done_valid,
                      "split element escaped before the second physical return");
                ++split_phy_hold;
            }
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                check(test && phy[ch].has_value(), "physical completion had no modeled read");
                phy[ch].reset();
                ++progress.phy_return;
                ++phy_returns;
            }
            if (!(dut.phy_cmd_valid & bit))
                continue;
            if (dut.phy_cmd_op[ch] == 3) {
                if (dut.phy_cmd_ready & bit)
                    ++phy_writes;
                check(false, "read-only DXA drove a physical write");
            }
            if (dut.phy_cmd_op[ch] != 2 || !(dut.phy_cmd_ready & bit))
                continue;
            check(test && progress.phy_read < progress.guard_read && !phy[ch],
                  "unarmed or overlapping physical read");
            const u32 beat = (((dut.phy_cmd_row[ch] * 8u + dut.phy_cmd_bank[ch]) *
                              64u + dut.phy_cmd_col[ch]) * 2u) + ch;
            check(beat == test->beats[progress.phy_read], "physical address did not preserve guard beat identity");
            const bool split_tail = !test->snappy && progress.phy_read == 1;
            const unsigned delay = split_tail ? 9 : 3 + (progress.phy_read % 3);
            phy[ch] = Return{cycles + delay, dut.phy_cmd_token[ch], split_tail, encode(beat)};
            ++progress.phy_read;
            ++phy_reads;
        }
    }

    void check_destination() {
        // A success cannot be authorized by this edge's ingress or DMA
        // offer. The previous stock per-bank write must already be observed.
        if (dut.commit_valid) {
            check(test && row_write && row_write->landed && !dut.commit_error &&
                  dut.commit_id == row_write->endpoint && !dut.bank_valid && !dut.ingress_ready,
                  "commit was not caused by the already landed selected row");
            if (dut.commit_ready) {
                progress.committed_bytes[row_write->endpoint] += test->element_bytes;
                ++progress.commits;
                ++commits;
                row_write.reset();
            } else {
                ++commit_hold;
                check(!dut.done_valid, "terminal ran ahead of held CTA commit");
            }
        }
        const unsigned fire = dut.bank_valid & dut.bank_ready;
        check(dut.bank_fire == fire, "DMA handshake was not the stock unit bank fire");
        for (unsigned q = 0; q < ncta; ++q)
            if (!(fire & (1u << q)))
                check(!dut.bank_write_mask[q], "wrong or stalled endpoint enabled its banks");
        if (dut.bank_valid) {
            check(test && row_write && !row_write->landed, "unexpected stock DMA offer");
            auto& r = *row_write;
            const unsigned q = r.endpoint;
            check(dut.bank_valid == (1u << q) && dut.bank_row[q] == r.row && dut.bank_strb[q] == r.strb &&
                  read_wide(dut.bank_data[q]) == r.data, "direct selected DMA payload or row mismatch");
            if (fire) {
                unsigned enabled_banks = 0;
                for (unsigned b = 0; b < row_bytes; ++b)
                    if (r.strb & (u32{1} << b)) {
                        image[q][r.row][b] = r.data[b];
                        enabled_banks |= 1u << (b / 8);
                        ++written_bytes;
                    }
                check(dut.bank_write_mask[q] == enabled_banks &&
                      enabled_banks && !(enabled_banks & (enabled_banks - 1)),
                      "actual stock bank strobe disagrees with independent byte mask");
                r.landed = true;
                ++progress.writes;
                ++dma_writes;
                ++bank_strobes;
                ++dma_cta[q];
            } else {
                ++grant_hold;
                check(!dut.commit_valid, "result offered while real stock grant stalled");
            }
        }
        if (dut.ingress_valid) {
            check(test && progress.armed == 1 && !row_write && progress.requests < expected_rows() &&
                  progress.guard_return >= (test->snappy ? 1 : progress.requests / 2 + 2),
                  "CTA row before its native source return, or multiple owned rows");
            auto r = expected_write(progress.requests);
            check(dut.ingress_id == r.endpoint && dut.ingress_row == r.row && dut.ingress_strb == r.strb &&
                  read_wide(dut.ingress_data) == r.data, "real DXA row format/bytes or selected CTA differs");
            if (dut.ingress_ready) {
                row_write = r;
                ++progress.requests;
                ++row_requests;
            }
        }
    }

    void check_results() {
        if (dut.cmd_valid && dut.cmd_ready) {
            check(test && !progress.launched, "duplicate command");
            ++progress.launched;
        }
        if (dut.expect_valid) {
            check(test && progress.launched == 1 && progress.armed == 0 && dut.expect_tag == test->tag &&
                  dut.expect_cta_mask == 5 && dut.expect_bytes == test->payload.size(), "wrong arm metadata");
            if (dut.expect_ready)
                ++progress.armed;
            else {
                ++progress.expect_wait;
                ++expect_hold;
            }
        }
        if (dut.done_valid) {
            check(test && !row_write && !phy[0] && !phy[1] && progress.armed == 1 &&
                  progress.source == test->reads.size() && progress.guard_read == test->beats.size() &&
                  progress.guard_return == test->beats.size() && progress.phy_read == test->beats.size() &&
                  progress.phy_return == test->beats.size() && progress.requests == expected_rows() &&
                  progress.writes == expected_rows() && progress.commits == expected_rows() &&
                  dut.done_tag == test->tag && dut.done_cta_mask == 5 && dut.done_status == 0 &&
                  dut.done_codec_status == 0 && dut.done_bytes[0] == test->payload.size() &&
                  !dut.done_bytes[1] && dut.done_bytes[2] == test->payload.size(),
                  "terminal omitted source/physical/commit work or exposed incorrect byte counts");
            if (dut.done_ready)
                ++progress.done;
            else {
                ++progress.done_wait;
                ++done_hold;
            }
        }
    }

    Sample tick() {
        check(cycles < 30000, "global cycle budget exceeded");
        dut.clk = 0;
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            if ((cycles + 2 * ch) % 5 != 1)
                dut.phy_cmd_ready |= 1u << ch;
            if (phy[ch] && phy[ch]->due <= cycles) {
                dut.phy_cpl_valid |= 1u << ch;
                dut.phy_cpl_token[ch] = phy[ch]->token;
                for (unsigned w = 0; w < phy[ch]->code.size(); ++w)
                    dut.phy_cpl_rcode[ch][w] = phy[ch]->code[w];
            }
        }
        dut.eval();
        check(!(dut.phy_protocol_fault || dut.guard_protocol_fault || dut.refresh_overdue ||
                dut.hbm_corrected_pulse), "unexpected native guard/PHY/ECC diagnostic");
        check_sources();
        check_phy();
        check_results();
        check_destination();

        Sample s{static_cast<unsigned>(dut.lsu_valid & dut.lsu_ready),
                 static_cast<unsigned>(dut.lsu_rsp_valid & dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < ncta; ++q)
            if (s.responded & (1u << q)) {
                check(s.responded == (1u << q), "overlapped independent LSU readbacks");
                s.tag = dut.lsu_rsp_tag[q];
                s.mask = dut.lsu_rsp_mask[q];
                s.data = read_wide(dut.lsu_rsp_data[q]);
            }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        return s;
    }

    unsigned lsu_request(unsigned q, unsigned row, bool write, const Row& data) {
        const unsigned bit = 1u << q;
        const unsigned tag = next_tag++ & 255;
        dut.lsu_valid = bit;
        dut.lsu_write = write;
        dut.lsu_row = row;
        dut.lsu_tag = tag;
        write_wide(dut.lsu_wdata, data);
        for (unsigned n = 0; n < 100; ++n) {
            if (tick().accepted == bit) {
                dut.lsu_valid = 0;
                return tag;
            }
        }
        check(false, "stock LSU port did not accept request");
        return 0;
    }

    void read(unsigned q, unsigned row) {
        const unsigned tag = lsu_request(q, row, false, {});
        const unsigned bit = 1u << q;
        wait([&] { return bool(dut.lsu_rsp_valid & bit); }, "stock LSU read did not respond");
        dut.lsu_rsp_ready = bit;
        const auto rsp = tick();
        dut.lsu_rsp_ready = 0;
        check(rsp.responded == bit && rsp.tag == tag && rsp.mask == 0xf, "stock LSU readback metadata differs");
        for (unsigned i = 0; i < row_bytes; ++i)
            check(rsp.data[i] == image[q][row][i], "real bank data, neighbor or unselected sentinel differs");
        ++readbacks;
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench b;
        b.seed_all();
        b.check_all();
        b.execute(direct_case());
        b.execute(snappy_case());
        b.check_all();
        b.verify_totals();
        b.report();
    } catch (const std::exception& e) {
        std::cerr << "test_dxa_v2_hbm_cta_lmem: " << e.what() << '\n';
        return 1;
    }
}
