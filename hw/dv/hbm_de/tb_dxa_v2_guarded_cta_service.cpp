// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_guarded_cta_service_top.h"
#include <verilated.h>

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
using HbmCode = std::array<Word, 18>;
constexpr unsigned ctas = 3, rows = 128, selected = 0x5, read_tag = 0xd0;
constexpr unsigned cta_canary = 0x2, max_cycles = 30000, no_index = 0xffff;
constexpr unsigned normal_src = 0x23d, snappy_src = 0x2be;
constexpr std::array<Word, 5> prior_words{
    0x6107bf99, 0xe0214d32, 0x8401cc11, 0x9a5f0023, 0x4dbb25ed
};
constexpr std::array<Byte, 7> frame{0x08, 0x08, 0x53, 0x6e, 0x41, 0x05, 0x01};
constexpr std::array<Word, 32> rank5_addresses{
    0x23d, 0x241, 0x245, 0x249, 0x24d, 0x251, 0x255, 0x259,
    0x269, 0x26d, 0x271, 0x275, 0x279, 0x27d, 0x281, 0x285,
    0x302, 0x306, 0x30a, 0x30e, 0x312, 0x316, 0x31a, 0x31e,
    0x32e, 0x332, 0x336, 0x33a, 0x33e, 0x342, 0x346, 0x34a
};
// Independent literal LMEM oracle. The modeled HBM and the row scoreboard
// deliberately do not share the generated per-element byte sequence.
constexpr std::array<Word, 32> rank5_words{
    0x6107bf99, 0xe0214d32, 0x8401cc11, 0x9a5f0023,
    0x4dbb25ed, 0x76c150a3, 0xba0594e7, 0xfe49d82b,
    0xcd5aab38, 0x109eef7c, 0x54a33281, 0x98e776c5,
    0xdc2bba09, 0xef6ffe4d, 0x2bbc0d9e, 0x67f849da,
    0x42b32495, 0x8eff60d1, 0xca3bac1d, 0xf766e859,
    0x33a21584, 0x7fee51c0, 0xbb2a9d0c, 0xe455d948,
    0xd544ca3b, 0x1180f766, 0x5dcc33a2, 0x99087fee,
    0xc233bb2a, 0x0677e051, 0x4abb2495, 0x8eff68d9
};
constexpr std::array<Word, 4> snappy_words{0x6e53, 0x4141, 0x4141, 0x4141};

struct Slice {
    Word address;
    unsigned size_log2;
};
struct Beat {
    unsigned number, source;
};
struct Case {
    const char* name;
    unsigned tag, destination, rank, elem_log2, expected, prefix, status;
    bool snappy;
    std::array<Byte, 5> extent;
    std::array<Word, 5> stride;
    std::vector<Slice> source;
    std::vector<Beat> beats;
    unsigned failed_beat = no_index;
    std::vector<Word> output;

    unsigned elem_bytes() const { return 1u << elem_log2; }
    unsigned row_writes() const { return 2 * (prefix / elem_bytes()); }
    unsigned row_requests() const { return row_writes() + unsigned(status == 4); }
    unsigned source_base() const { return snappy ? snappy_src : normal_src; }
    unsigned outcome() const { return status == 0 ? 0 : 2; }
};

Case make_case(unsigned i) {
    switch (i) {
        case 0: {
            Case c{"rank5", 0xa7, 0x03c, 5, 2, 128, 128, 0, false,
                   {2, 2, 2, 2, 2}, {4, 8, 16, 44, 197}, {}, {}, no_index,
                   {rank5_words.begin(), rank5_words.end()}};
            for (Word a : rank5_addresses)
                c.source.push_back({a, 2});
            return c;
        }
        case 1:
            return {"raw-snappy", 0x6e, 0x11c, 1, 1, 8, 8, 0, true,
                    {4, 0, 0, 0, 0}, {2, 0, 0, 0, 0},
                    {{0x2be, 1}, {0x2c0, 2}, {0x2c4, 0}}, {}, no_index,
                    {snappy_words.begin(), snappy_words.end()}};
        case 2: // The entire nominal destination fits in the real endpoint.
            return {"late-phy-read-error", 0xd3, 0xf7c, 5, 2, 128, 8, 3, false,
                    {2, 2, 2, 2, 2}, {4, 8, 16, 44, 197},
                    {{0x23d, 2}, {0x241, 2}, {0x245, 2}}, {}, 3,
                    {rank5_words[0], rank5_words[1]}};
        default: // 13-bit engine address can describe the attempt past 4 KiB.
            return {"endpoint-row-reject", 0xb4, 0xff8, 1, 2, 12, 8, 4, false,
                    {3, 0, 0, 0, 0}, {4, 0, 0, 0, 0},
                    {{0x23d, 2}, {0x241, 2}, {0x245, 2}}, {}, no_index,
                    {rank5_words[0], rank5_words[1], rank5_words[2]}};
    }
}

std::array<Case, 4> workload() {
    std::array<Case, 4> cases{make_case(0), make_case(1), make_case(2), make_case(3)};
    for (auto& c : cases)
        for (unsigned i = 0; i < c.source.size(); ++i) {
            const auto s = c.source[i];
            for (unsigned b = s.address / 64; b <= (s.address + (1u << s.size_log2) - 1) / 64; ++b)
                c.beats.push_back({b, i});
        }
    return cases;
}

Byte memory_byte(Word addr) {
    if (addr >= normal_src && addr - normal_src < 20) {
        const unsigned pos = addr - normal_src;
        return static_cast<Byte>(prior_words[pos / 4] >> (8 * (pos % 4)));
    }
    if (addr >= snappy_src && addr - snappy_src < frame.size())
        return frame[addr - snappy_src];
    return static_cast<Byte>((addr * 113u) ^ (addr >> 4) ^ 0x47u);
}

HbmCode encode(Word beat) {
    HbmCode out{};
    const auto set = [&](unsigned bit) { out[bit / 32] |= Word{1} << (bit % 32); };
    // Independent extended Hamming (72,64), eight native lanes.
    for (unsigned lane = 0; lane < 8; ++lane) {
        unsigned bit = 0, syndrome = 0, parity = 0;
        for (unsigned pos = 1; pos <= 71; ++pos) {
            if ((pos & (pos - 1)) == 0)
                continue;
            if ((memory_byte(beat * 64 + lane * 8 + bit / 8) >> (bit % 8)) & 1u) {
                set(lane * 72 + pos - 1);
                syndrome ^= pos;
                parity ^= 1;
            }
            ++bit;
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
Row unpack_row(const Wide& data) {
    Row result{};
    for (unsigned b = 0; b < result.size(); ++b)
        result[b] = static_cast<Byte>(data[b / 4] >> (8 * (b % 4)));
    return result;
}

template <typename Wide>
void pack_row(Wide& data, const Row& row) {
    for (unsigned w = 0; w < row.size() / 4; ++w) {
        data[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            data[w] |= Word(row[4 * w + b]) << (8 * b);
    }
}

struct PendingRead {
    unsigned index, due, token;
    bool split_tail, error;
    HbmCode code;
};
struct PendingRow {
    unsigned cta, row;
    bool rejected, landed;
    Word strobe;
    Row data;
};
struct LsuSample {
    unsigned accepted, replied, tag = 0, mask = 0;
    Row data{};
};
struct Progress {
    unsigned arms = 0, source = 0, source_returns = 0, guard_reads = 0, guard_returns = 0;
    unsigned phy_reads = 0, phy_returns = 0, ingress = 0, writes = 0, commits = 0;
    unsigned done = 0, retire = 0, recipients = 0, agg = 0;
    std::array<unsigned, ctas> committed{};
};
struct Totals {
    unsigned launches = 0, arms = 0, done = 0, retire = 0;
    unsigned cta_events = 0, aggregates = 0, success = 0, transfer_fail = 0;
    unsigned src_requests = 0, src_responses = 0, guard_reads = 0, guard_returns = 0, guard_errors = 0;
    unsigned phy_reads = 0, phy_returns = 0, phy_errors = 0, phy_writes = 0;
    unsigned ingress = 0, bank_writes = 0, bank_strobes = 0, commits = 0, row_errors = 0, lanes = 0;
    unsigned seed_stores = 0, readbacks = 0, held_readbacks = 0;
    unsigned split_hold = 0, media_hold = 0, cta_hold = 0, agg_hold = 0;
    unsigned queued_cycles = 0, queued_handoffs = 0;
    std::array<unsigned, 2> phy_channels{};
    std::array<unsigned, ctas> bank_by_cta{}, cta_by_id{};
    std::array<std::array<unsigned, 4>, ctas> banks{};
};
class Bench {
public:
    Bench() {
        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = dut.cmd_tag = dut.cmd_rank = dut.cmd_elem_log2 = 0;
        dut.cmd_source_base = dut.cmd_lmem_base = 0;
        dut.cmd_shape = dut.cmd_extent = dut.cmd_origin = 0;
        for (unsigned i = 0; i < 5; ++i)
            dut.cmd_strides[i] = 0;
        dut.cmd_cta_mask = dut.cmd_expected_bytes = dut.cmd_oob_fill = dut.cmd_swizzle = 0;
        dut.cmd_im2col = dut.cmd_batch = dut.cmd_step = dut.cmd_dilation = dut.cmd_pad = 0;
        dut.cmd_decompress = dut.cmd_codec = dut.cmd_input_bytes = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            dut.phy_cpl_token[ch] = 0;
            for (unsigned w = 0; w < 18; ++w)
                dut.phy_cpl_rcode[ch][w] = 0;
        }
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        pack_row(dut.lsu_wdata, Row{});
        dut.cta_ready = cta_canary;
        dut.agg_ready = 0;
        dut.inject_wrong_echo = dut.inject_rsp_op = dut.inject_rsp_tag = 0;
        for (unsigned i = 0; i < 4; ++i) {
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
        check(cases[0].beats.size() == 35 && cases[1].beats.size() == 3 &&
              cases[2].beats.size() == 4 && cases[3].beats.size() == 4, "reference beat workload drift");
        seed_all();
        offer(0);
        for (unsigned idx = 0; idx < cases.size(); ++idx) {
            // If a command was continuously queued, this is the immediately
            // following edge, never the old aggregate's acceptance edge.
            tick();
            check(active == &cases[idx] && !offered, "command did not take the first unowned edge");
            wait_for_engine_terminal();
            if (idx + 1 < cases.size())
                offer(idx + 1);

            wait([&] { return unsigned(dut.cta_valid) == selected; }, "selected CTA records did not appear");
            for (unsigned i = 0; i < 8; ++i)
                tick();
            check(progress.recipients == 0 && !dut.agg_valid, "undelivered CTA records were skipped");

            // Read actual bank data while software-facing receipts are held.
            // On the range-rejection job also read all row-zero aliases.
            switch (idx) {
                case 0:
                    held_read(0, 1); held_read(2, 5); held_read(1, 1);
                    break;
                case 1:
                    held_read(0, 8); held_read(2, 9); held_read(1, 8);
                    break;
                case 2:
                    held_read(0, 124); held_read(2, 124); held_read(1, 124);
                    break;
                default:
                    for (unsigned q = 0; q < ctas; ++q) {
                        held_read(q, 127);
                        held_read(q, 0);
                    }
                    break;
            }

            const unsigned first = (idx & 1) ? 0x1 : 0x4;
            dut.cta_ready = cta_canary | first;
            tick();
            check(progress.recipients == first, "first selected CTA did not independently accept");
            for (unsigned i = 0; i < 6; ++i)
                tick();
            check(progress.recipients == first && !dut.agg_valid,
                  "held sibling CTA was bypassed or served CTA replayed");
            dut.cta_ready = cta_canary | selected;
            tick();
            dut.cta_ready = cta_canary;
            check(progress.recipients == selected, "second selected CTA did not accept");
            wait([&] { return bool(dut.agg_valid); }, "aggregate did not follow final selected CTA");
            for (unsigned i = 0; i < 8; ++i)
                tick();
            dut.agg_ready = 1;
            tick();
            dut.agg_ready = 0;
            check(!active && total.aggregates == idx + 1,
                  "aggregate acceptance did not close exactly one owner");
        }

        for (unsigned q = 0; q < ctas; ++q)
            for (unsigned row = 0; row < rows; ++row)
                read_stock(q, row);
        for (unsigned i = 0; i < 4; ++i)
            tick();
        verify_totals();
    }

    void run_seam() {
        seam_running = true;
        constexpr unsigned tested_row = 0x220 / 32;
        for (unsigned q = 0; q < ctas; ++q) {
            for (unsigned b = 0; b < image[q][tested_row].size(); ++b)
                image[q][tested_row][b] = static_cast<Byte>(0x5a ^ (q * 37 + b * 19));
            stock_request(q, tested_row, true, image[q][tested_row]);
            ++total.seed_stores;
        }

        offer_seam();
        tick();
        check(active == &seam_case && !offered, "seam launch did not acquire the real owner");
        wait([&] { return progress.phy_reads == 1; }, "seam never admitted the real physical READ");
        check(phy[1] && dut.service_read_pending && !dut.guard_rsp_valid && progress.guard_reads == 1 &&
              !progress.phy_returns && !progress.guard_returns, "real guard/token debt was not held before injection");
        const unsigned original_token = phy[1]->token;
        dut.inject_rsp_op = 0;
        dut.inject_rsp_tag = read_tag + 1;
        dut.inject_wrong_echo = 1;
        tick();
        dut.inject_wrong_echo = dut.inject_rsp_tag = 0;
        check(seam_echoes == 1 && dut.service_guard_protocol_fault && dut.service_read_poison &&
              dut.service_read_pending && phy[1] && phy[1]->token == original_token &&
              !progress.phy_returns && !progress.guard_returns && !progress.done && !progress.retire,
              "accepted synthetic wrong tag discharged/replaced real debt or failed to latch local poison");

        wait([&] { return progress.done == 1; }, "genuine clean raw READ did not close poisoned source debt");
        check(seam_outstanding_hold >= 8 && !dut.service_read_pending && !dut.service_read_poison &&
              dut.service_guard_protocol_fault && progress.phy_returns == 1 && progress.guard_returns == 1 &&
              progress.source_returns == 1 && !progress.recipients,
              "seam did not hold the original debt and close only through the true clean raw reply");
        wait([&] { return unsigned(dut.cta_valid) == selected; }, "failed arm did not notify both real CTA sinks");
        for (unsigned i = 0; i < 4; ++i)
            tick();
        dut.cta_ready = cta_canary | 0x4;
        tick();
        check(progress.recipients == 0x4, "seam CTA2 did not independently take typed failure");
        for (unsigned i = 0; i < 4; ++i)
            tick();
        dut.cta_ready = cta_canary | selected;
        tick();
        dut.cta_ready = cta_canary;
        wait([&] { return bool(dut.agg_valid); }, "seam aggregate did not follow both exact failures");
        for (unsigned i = 0; i < 4; ++i)
            tick();
        dut.agg_ready = 1;
        tick();
        dut.agg_ready = 0;
        for (unsigned q = 0; q < ctas; ++q)
            read_stock(q, tested_row);
        for (unsigned i = 0; i < 4; ++i)
            tick();

        check(!active && !offered && !row_op && !phy[0] && !phy[1] && dut.service_guard_protocol_fault &&
              !dut.service_read_pending && !dut.service_read_poison,
              "typed seam failure did not release its one owner while retaining the independent diagnostic");
        check(total.launches == 1 && total.arms == 1 && total.done == 1 && total.retire == 1 &&
              total.cta_events == 2 && total.cta_by_id == std::array<unsigned, ctas>{1, 0, 1} &&
              total.aggregates == 1 && !total.success && total.transfer_fail == 1 &&
              total.src_requests == 1 && total.src_responses == 1 && total.guard_reads == 1 &&
              total.guard_returns == 1 && !total.guard_errors && total.phy_reads == 1 &&
              total.phy_returns == 1 && !total.phy_errors && !total.phy_writes &&
              total.phy_channels == std::array<unsigned, 2>{0, 1} &&
              !total.ingress && !total.bank_writes && !total.bank_strobes && !total.commits &&
              !total.row_errors && !total.lanes && total.seed_stores == 3 && total.readbacks == 3 &&
              seam_echoes == 1 && seam_outstanding_hold >= 8,
              "wrong-echo proof did not use one real READ, one synthetic echo and no actual DMA writes");
    }

    void report_seam() const {
        std::cout << "PASS dxa_v2_guarded_cta_service_seam checks=" << checks << " cycles=" << cycles
                  << " launches=" << total.launches << " arms=" << total.arms
                  << " done=" << total.done << " retires=" << total.retire
                  << " cta_events=" << total.cta_events << " aggregates=" << total.aggregates
                  << " transfer_fail=" << total.transfer_fail << " src_requests=" << total.src_requests
                  << " src_responses=" << total.src_responses << " guard_reads=" << total.guard_reads
                  << " guard_returns=" << total.guard_returns << " guard_errors=" << total.guard_errors
                  << " phy_reads=" << total.phy_reads << " phy_returns=" << total.phy_returns
                  << " phy_errors=" << total.phy_errors << " phy_writes=" << total.phy_writes
                  << " ingress=" << total.ingress << " bank_writes=" << total.bank_writes << " commits=" << total.commits
                  << " seed_stores=" << total.seed_stores << " readbacks=" << total.readbacks
                  << " injected_echoes=" << seam_echoes << " outstanding_hold=" << seam_outstanding_hold
                  << " sticky_fault=" << unsigned(dut.service_guard_protocol_fault) << '\n';
    }

    void report() const {
        std::cout << "PASS dxa_v2_guarded_cta_service checks=" << checks << " cycles=" << cycles
                  << " launches=" << total.launches << " arms=" << total.arms
                  << " done=" << total.done << " retires=" << total.retire
                  << " cta_events=" << total.cta_events << " aggregates=" << total.aggregates
                  << " success=" << total.success << " transfer_fail=" << total.transfer_fail
                  << " src_requests=" << total.src_requests << " src_responses=" << total.src_responses
                  << " guard_reads=" << total.guard_reads << " guard_returns=" << total.guard_returns
                  << " guard_errors=" << total.guard_errors
                  << " phy_reads=" << total.phy_reads << " phy_returns=" << total.phy_returns
                  << " phy_errors=" << total.phy_errors << " phy_writes=" << total.phy_writes
                  << " phy0=" << total.phy_channels[0] << " phy1=" << total.phy_channels[1]
                  << " ingress=" << total.ingress << " bank_writes=" << total.bank_writes
                  << " bank_strobes=" << total.bank_strobes << " commits=" << total.commits
                  << " row_errors=" << total.row_errors << " written_lanes=" << total.lanes
                  << " dma0=" << total.bank_by_cta[0] << " dma1=" << total.bank_by_cta[1]
                  << " dma2=" << total.bank_by_cta[2]
                  << " cta0=" << total.cta_by_id[0] << " cta1=" << total.cta_by_id[1]
                  << " cta2=" << total.cta_by_id[2]
                  << " seed_stores=" << total.seed_stores << " readbacks=" << total.readbacks
                  << " held_readbacks=" << total.held_readbacks
                  << " split_hold=" << total.split_hold << " media_hold=" << total.media_hold
                  << " cta_hold=" << total.cta_hold << " agg_hold=" << total.agg_hold
                  << " queued_cycles=" << total.queued_cycles << " queued_handoffs=" << total.queued_handoffs << '\n';
    }

private:
    Vtb_dxa_v2_guarded_cta_service_top dut;
    const std::array<Case, 4> cases = workload();
    const Case seam_case{"service-wrong-tag", 0x59, 0x220, 1, 2, 4, 0, 3, false,
                         {1, 0, 0, 0, 0}, {4, 0, 0, 0, 0}, {{0x241, 2}}, {{9, 0}}, no_index, {}};
    bool seam_running = false;
    unsigned seam_echoes = 0, seam_outstanding_hold = 0;
    const Case* active = nullptr;
    const Case* offered = nullptr;
    Progress progress;
    Totals total;
    std::array<std::optional<PendingRead>, 2> phy;
    std::optional<PendingRow> row_op;
    std::array<std::array<Row, rows>, ctas> image{};
    unsigned checks = 0, cycles = 0, next_lsu_tag = 0;

    void check(bool predicate, const char* why) {
        ++checks;
        if (!predicate)
            throw std::runtime_error(std::string(active ? active->name : "unowned") + ": " +
                                     why + " at cycle " + std::to_string(cycles));
    }

    template <typename Predicate>
    void wait(Predicate predicate, const char* why) {
        for (unsigned i = 0; i < 800 && !predicate(); ++i)
            tick();
        check(predicate(), why);
    }

    void wait_for_engine_terminal() {
        // Only the dense rank-5 case serializes 35 native READs and 64
        // physical-bank commit paths behind one owner. This is a bench
        // deadline, not a DMA latency claim; short-case waits remain 800.
        const unsigned limit = active == &cases[0] ? 4096 : 800;
        for (unsigned i = 0; i < limit && progress.done == 0; ++i)
            tick();
        if (progress.done == 0) {
            const std::string why = "engine terminal did not arrive: source " +
                std::to_string(progress.source) + "/" + std::to_string(progress.source_returns) +
                " request/return, guard " + std::to_string(progress.guard_reads) + "/" +
                std::to_string(progress.guard_returns) + ", PHY " + std::to_string(progress.phy_reads) +
                "/" + std::to_string(progress.phy_returns) + ", ingress/DMA/commits " +
                std::to_string(progress.ingress) + "/" + std::to_string(progress.writes) + "/" +
                std::to_string(progress.commits);
            check(false, why.c_str());
        }
        check(progress.done == 1, "engine did not deliver exactly one terminal");
    }

    void offer(unsigned i) {
        check(!offered && !dut.cmd_valid, "host attempted to replace a held command");
        offered = &cases[i];
        const auto& c = *offered;
        std::uint64_t axes = 0;
        for (unsigned axis = 0; axis < c.extent.size(); ++axis) {
            axes |= std::uint64_t(c.extent[axis]) << (8 * axis);
            dut.cmd_strides[axis] = c.stride[axis];
        }
        dut.cmd_tag = c.tag;
        dut.cmd_rank = c.rank;
        dut.cmd_elem_log2 = c.elem_log2;
        dut.cmd_source_base = c.source_base();
        dut.cmd_lmem_base = c.destination;
        dut.cmd_shape = axes;
        dut.cmd_extent = axes;
        dut.cmd_cta_mask = selected;
        dut.cmd_expected_bytes = c.expected;
        dut.cmd_decompress = c.snappy;
        dut.cmd_codec = c.snappy ? 1 : 0;
        dut.cmd_input_bytes = c.snappy ? unsigned(frame.size()) : 0;
        dut.cmd_valid = 1;
    }

    void offer_seam() {
        check(!offered && !dut.cmd_valid, "seam attempted to replace an owned command");
        offered = &seam_case;
        dut.cmd_tag = seam_case.tag;
        dut.cmd_rank = seam_case.rank;
        dut.cmd_elem_log2 = seam_case.elem_log2;
        dut.cmd_source_base = seam_case.source.front().address;
        dut.cmd_lmem_base = seam_case.destination;
        dut.cmd_shape = dut.cmd_extent = 1;
        dut.cmd_strides[0] = 4;
        dut.cmd_cta_mask = selected;
        dut.cmd_expected_bytes = seam_case.expected;
        dut.cmd_valid = 1;
    }

    unsigned committed(unsigned cta) const {
        return (selected & (1u << cta)) ? active->prefix : 0;
    }

    PendingRow expected_row(unsigned ordinal) const {
        const auto& c = *active;
        const unsigned elem = ordinal / 2;
        const unsigned addr = c.destination + (elem * c.elem_bytes());
        const unsigned off = addr % 32;
        PendingRow row{(ordinal % 2) * 2, addr / 32, ordinal >= c.row_writes(), false, 0, {}};
        for (unsigned b = 0; b < c.elem_bytes(); ++b) {
            row.strobe |= Word{1} << (off + b);
            row.data[off + b] = static_cast<Byte>(c.output.at(elem) >> (8 * b));
        }
        return row;
    }
    void observe_cta_and_aggregate() {
        const unsigned offered_ctas = dut.cta_valid;
        if (offered_ctas) {
            check(active && progress.retire == 1 && !progress.agg &&
                  offered_ctas == (selected & ~progress.recipients),
                  "CTA offer did not follow the real owned retire or repeated a served recipient");
            for (unsigned q = 0; q < ctas; ++q) {
                const unsigned bit = 1u << q;
                if ((offered_ctas & bit) == 0)
                    continue;
                check(dut.cta_tag[q] == active->tag && dut.cta_outcome[q] == active->outcome() &&
                      dut.cta_bytes[q] == committed(q), "held CTA tag/outcome/own committed count differs");
                if (dut.cta_ready & bit) {
                    progress.recipients |= bit;
                    ++total.cta_events;
                    ++total.cta_by_id[q];
                } else {
                    ++total.cta_hold;
                }
            }
        }
        if (dut.agg_valid) {
            check(active && progress.retire == 1 && progress.recipients == selected &&
                  !progress.agg && !offered_ctas,
                  "aggregate offered before final CTA acceptance or after owner retirement");
            check(dut.agg_tag == active->tag && dut.agg_cta_mask == selected &&
                  dut.agg_notified_mask == selected && dut.agg_outcome == active->outcome() &&
                  dut.agg_status == active->status && dut.agg_codec_status == 0,
                  "held aggregate identity/delivery masks or typed diagnostics differ");
            for (unsigned q = 0; q < ctas; ++q)
                check(dut.agg_bytes[q] == committed(q), "held aggregate committed count differs");
            if (dut.agg_ready) {
                ++progress.agg;
                ++total.aggregates;
                if (active->outcome() == 0)
                    ++total.success;
                else
                    ++total.transfer_fail;
                if (offered)
                    ++total.queued_handoffs;
            } else {
                ++total.agg_hold;
            }
        }
    }

    void observe_terminal() {
        check(bool(dut.expect_fire) == bool(dut.expect_valid && dut.expect_ready) &&
              bool(dut.done_fire) == bool(dut.done_valid && dut.done_ready) &&
              bool(dut.retire_fire) == bool(dut.retire_valid && dut.retire_ready),
              "a passive control monitor did not reflect its true handshake");
        if (dut.retire_valid) {
            check(active && progress.done == 1 && !progress.retire &&
                  dut.retire_tag == active->tag && dut.retire_cta_mask == selected &&
                  dut.retire_outcome == active->outcome() && dut.retire_status == active->status &&
                  dut.retire_codec_status == 0,
                  "receiver retire preceded actual engine terminal or changed typed outcome");
            for (unsigned q = 0; q < ctas; ++q)
                check(dut.retire_bytes[q] == committed(q), "receiver retire committed count differs");
            if (dut.retire_fire) {
                ++progress.retire;
                ++total.retire;
            }
        }
        if (dut.done_valid) {
            check(active && progress.arms == 1 && !progress.done && !row_op && !phy[0] && !phy[1] &&
                  progress.source == active->source.size() && progress.source_returns == active->source.size() &&
                  progress.guard_reads == active->beats.size() && progress.guard_returns == active->beats.size() &&
                  progress.phy_reads == active->beats.size() && progress.phy_returns == active->beats.size() &&
                  progress.ingress == active->row_requests() && progress.writes == active->row_writes() &&
                  progress.commits == active->row_requests(),
                  "engine terminal escaped real source, PHY or stock row/commit debt");
            check(dut.done_tag == active->tag && dut.done_cta_mask == selected &&
                  dut.done_status == active->status && dut.done_codec_status == 0,
                  "engine terminal tag, raw status or codec differs");
            for (unsigned q = 0; q < ctas; ++q)
                check(dut.done_bytes[q] == committed(q) && progress.committed[q] == committed(q),
                      "engine count does not equal independently observed actual committed bytes");
            if (dut.done_fire) {
                ++progress.done;
                ++total.done;
            }
        }
        if (dut.expect_valid) {
            check(active && !progress.arms && dut.expect_tag == active->tag &&
                  dut.expect_cta_mask == selected && dut.expect_bytes == active->expected,
                  "owned reservation was missing, late, duplicated or changed");
            if (dut.expect_fire) {
                ++progress.arms;
                ++total.arms;
            }
        }
    }

    void observe_lmem() {
        const unsigned bank_fire = dut.bank_valid & dut.bank_ready;
        check(bank_fire == dut.bank_fire, "DMA request handshake was not the true stock bank write edge");
        for (unsigned q = 0; q < ctas; ++q)
            if (!(bank_fire & (1u << q)))
                check(dut.bank_write_mask[q] == 0, "stalled/unselected endpoint asserted a DMA bank strobe");

        if (dut.commit_valid) {
            check(active && row_op && dut.commit_id == row_op->cta &&
                  !dut.bank_valid && !dut.ingress_valid,
                  "row receipt lost pending identity or overlapped a new row");
            check(bool(dut.commit_error) == row_op->rejected &&
                  row_op->landed == !row_op->rejected,
                  "commit lacks an earlier true bank edge or row-128 rejection was not clean");
            if (dut.commit_ready) {
                ++progress.commits;
                ++total.commits;
                if (row_op->rejected) {
                    ++total.row_errors;
                } else {
                    progress.committed[row_op->cta] += active->elem_bytes();
                }
                row_op.reset();
            }
        }
        if (dut.bank_valid) {
            check(active && row_op && !row_op->rejected && !row_op->landed,
                  "real stock bank offered a rejected, duplicate or unowned row");
            auto& row = *row_op;
            const unsigned q = row.cta;
            check(dut.bank_valid == (1u << q) && dut.bank_row[q] == row.row &&
                  dut.bank_strb[q] == row.strobe && unpack_row(dut.bank_data[q]) == row.data,
                  "selected stock row, byte strobes or DMA data differ");
            if (bank_fire) {
                unsigned expected_banks = 0;
                for (unsigned b = 0; b < row.data.size(); ++b)
                    if (row.strobe & (Word{1} << b)) {
                        image[q][row.row][b] = row.data[b];
                        expected_banks |= 1u << (b / 8);
                        ++total.lanes;
                    }
                check(expected_banks && dut.bank_write_mask[q] == expected_banks,
                      "actual bank strobes do not match independent lane mask");
                for (unsigned b = 0; b < 4; ++b)
                    if (expected_banks & (1u << b)) {
                        ++total.banks[q][b];
                        ++total.bank_strobes;
                    }
                ++progress.writes;
                ++total.bank_writes;
                ++total.bank_by_cta[q];
                row.landed = true;
            }
        }
        if (dut.ingress_valid) {
            check(active && progress.arms == 1 && !row_op && progress.ingress < active->row_requests() &&
                  (active->snappy ? progress.source_returns > 0 : progress.source_returns > progress.ingress / 2),
                  "CTA ingress was before a genuine source result, duplicated, or after transfer failure");
            const auto row = expected_row(progress.ingress);
            check(dut.ingress_id == row.cta && dut.ingress_row == row.row &&
                  dut.ingress_strb == row.strobe && unpack_row(dut.ingress_data) == row.data,
                  "real DXA CTA ingress row, byte lanes or payload differ");
            if (dut.ingress_ready) {
                row_op = row;
                ++progress.ingress;
                ++total.ingress;
            }
        }
    }

    void observe_byte_and_guard() {
        check(bool(dut.service_read_pending) == (progress.guard_reads != progress.guard_returns),
              "service lost or created true admitted guard read debt");
        if (dut.src_rsp_valid) {
            const unsigned count = progress.source_returns;
            check(active && count < progress.source && count < active->source.size(),
                  "source result had no accepted byte-interface request");
            check(progress.guard_returns > 0 &&
                  active->beats[progress.guard_returns - 1].source == count &&
                  (progress.guard_returns == active->beats.size() ||
                   active->beats[progress.guard_returns].source != count),
                  "DXA source data presented before all required actual guard completions");
            const auto s = active->source[count];
            const bool error = active->failed_beat != no_index &&
                               active->beats[active->failed_beat].source == count;
            std::uint64_t expected_data = 0;
            if (!error)
                for (unsigned b = 0; b < (1u << s.size_log2); ++b)
                    expected_data |= std::uint64_t(memory_byte(s.address + b)) << (8 * b);
            if (seam_running) {
                check(!error && seam_echoes == 1 && progress.guard_returns == 1 &&
                      !total.guard_errors && dut.src_rsp_error && !dut.src_rsp_corrected &&
                      dut.src_rsp_data == 0, "matched clean raw reply did not become exactly one poisoned byte result");
            } else {
                check(bool(dut.src_rsp_error) == error && !dut.src_rsp_corrected &&
                      dut.src_rsp_data == expected_data, "native byte slicing/data or true media error differs");
            }
            if (dut.src_rsp_ready) {
                ++progress.source_returns;
                ++total.src_responses;
            }
        }
        if (dut.guard_rsp_valid) {
            const unsigned ordinal = progress.guard_returns;
            check(active && ordinal < progress.phy_returns && ordinal < progress.guard_reads &&
                  !dut.guard_rsp_write && dut.guard_rsp_op == 0 && dut.guard_rsp_tag == read_tag &&
                  !dut.guard_rsp_corrected, "guard response preceded actual PHY completion or lost read identity");
            const bool error = ordinal == active->failed_beat;
            check(bool(dut.guard_rsp_error) == error, "real PHY media error did not reach the raw guard return");
            const unsigned beat = active->beats[ordinal].number;
            for (unsigned w = 0; w < 16; ++w) {
                Word expected_word = 0;
                if (!error)
                    for (unsigned b = 0; b < 4; ++b)
                        expected_word |= Word(memory_byte(beat * 64 + w * 4 + b)) << (8 * b);
                check(dut.guard_rsp_data[w] == expected_word, "raw guard data differs from independent media bytes");
            }
            if (dut.guard_rsp_ready) {
                ++progress.guard_returns;
                ++total.guard_returns;
                total.guard_errors += unsigned(error);
            }
        }
        if (dut.guard_req_valid) {
            const unsigned ordinal = progress.guard_reads;
            check(active && progress.arms == 1 && ordinal < active->beats.size() &&
                  active->beats[ordinal].source < progress.source &&
                  dut.guard_req_beat == active->beats[ordinal].number && dut.guard_req_tag == read_tag &&
                  dut.guard_req_op == 0 && dut.guard_req_strobe == 0,
                  "logical guard read lost accepted byte request or exact aligned beat identity");
            for (unsigned w = 0; w < 16; ++w)
                check(dut.guard_req_data[w] == 0, "read-only guard request carried nonzero write payload");
            if (dut.guard_req_ready) {
                ++progress.guard_reads;
                ++total.guard_reads;
            }
        }
        if (dut.src_valid) {
            const unsigned index = progress.source;
            check(active && progress.arms == 1 && index < active->source.size() &&
                  dut.src_addr == active->source[index].address && dut.src_size == active->source[index].size_log2,
                  "strided DXA byte-interface request was absent, wrong or beyond the failure");
            if (dut.src_ready) {
                ++progress.source;
                ++total.src_requests;
            }
        }
    }

    void observe_phy() {
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u << ch;
            if (phy[ch] && cycles < phy[ch]->due && (phy[ch]->split_tail || phy[ch]->error)) {
                check(active && !dut.ingress_valid && !dut.bank_valid && !dut.commit_valid &&
                      !dut.done_valid && !dut.retire_valid && !dut.cta_valid && !dut.agg_valid,
                      "real split tail or late media token was bypassed by CTA work or a receipt");
                if (phy[ch]->split_tail) {
                    check(progress.guard_returns == 1 && progress.ingress == 0,
                          "split-tail witness did not leave the first element uncommitted");
                    ++total.split_hold;
                } else {
                    check(progress.commits == 4 && progress.committed[0] == 8 && progress.committed[2] == 8,
                          "late media-error witness did not preserve the acquired stock prefix");
                    ++total.media_hold;
                }
            }
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                check(active && phy[ch] && phy[ch]->index == progress.phy_returns &&
                      dut.phy_cpl_token[ch] == phy[ch]->token &&
                      bool(dut.phy_cpl_error & bit) == phy[ch]->error,
                      "matched physical return token, ordinal or media status differs");
                total.phy_errors += unsigned(phy[ch]->error);
                phy[ch].reset();
                ++progress.phy_returns;
                ++total.phy_returns;
            }
            if (!(dut.phy_cmd_valid & bit))
                continue;
            if (dut.phy_cmd_op[ch] == 3) {
                total.phy_writes += unsigned(bool(dut.phy_cmd_ready & bit));
                check(false, "read-only DXA offered a physical HBM write");
            }
            if (dut.phy_cmd_op[ch] != 2)
                continue;
            const unsigned ordinal = progress.phy_reads;
            const Word beat = (((dut.phy_cmd_row[ch] * 8u + dut.phy_cmd_bank[ch]) *
                                64u + dut.phy_cmd_col[ch]) * 2u) + ch;
            check(active && ordinal < progress.guard_reads && ordinal < active->beats.size() &&
                  beat == active->beats[ordinal].number,
                  "actual physical READ offer was unowned or changed guard beat/channel identity");
            if (dut.phy_cmd_ready & bit) {
                check(!phy[ch], "a physical read replaced an outstanding token");
                const bool split_tail = active == &cases[0] && ordinal == 1;
                const bool error = ordinal == active->failed_beat;
                const unsigned delay = split_tail || error ? 9 : 3 + ordinal % 3;
                phy[ch] = PendingRead{ordinal, cycles + delay, dut.phy_cmd_token[ch],
                                      split_tail, error, encode(beat)};
                if (seam_running)
                    phy[ch]->due += 18;
                ++progress.phy_reads;
                ++total.phy_reads;
                ++total.phy_channels[ch];
            }
        }
    }
    void observe_seam_protocol() {
        check(!dut.guard_protocol_fault && !dut.receiver_protocol_fault && !dut.dispatch_protocol_fault &&
              !dut.phy_protocol_fault && !dut.refresh_overdue && !dut.hbm_corrected_pulse,
              "test-only wrong echo contaminated the actual guard, PHY or typed receiver");
        check(bool(dut.service_guard_protocol_fault) == (seam_echoes != 0) &&
              bool(dut.service_read_poison) == (seam_echoes != 0 && bool(dut.service_read_pending)),
              "wrong-tag diagnostic or pending-read poison changed outside its own true lifetime");
        if (dut.inject_wrong_echo) {
            check(active == &seam_case && !seam_echoes && dut.inject_wrong_echo_fire &&
                  dut.inject_rsp_op == 0 && dut.inject_rsp_tag == read_tag + 1 &&
                  !dut.guard_rsp_valid && !dut.guard_rsp_ready && dut.service_read_pending && phy[1] && !progress.phy_returns,
                  "wrong-tag test pulse did not transfer strictly outside the original real guard response");
        } else {
            check(!dut.inject_wrong_echo_fire, "shim reported an unchosen wrong-echo transfer");
        }
        if (active == &seam_case && progress.phy_reads && !progress.phy_returns) {
            check(dut.service_read_pending && !dut.guard_rsp_valid && !dut.src_rsp_valid &&
                  !dut.done_valid && !dut.retire_valid && !dut.ingress_valid && !dut.bank_valid &&
                  !dut.commit_valid && !dut.cta_valid && !dut.agg_valid && !dut.cmd_ready,
                  "wrong echo retired source/owner or offered stock work before the original physical return");
            if (seam_echoes && phy[1] && cycles < phy[1]->due)
                ++seam_outstanding_hold;
        }
        if (dut.inject_wrong_echo_fire)
            ++seam_echoes;
    }

    LsuSample tick() {
        check(cycles < max_cycles, "fixed workload exceeded cycle bound");
        dut.clk = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u << ch;
            if ((cycles + 2 * ch) % 5 != 1)
                dut.phy_cmd_ready |= bit;
            if (phy[ch] && phy[ch]->due <= cycles) {
                dut.phy_cpl_valid |= bit;
                if (phy[ch]->error)
                    dut.phy_cpl_error |= bit;
                dut.phy_cpl_token[ch] = phy[ch]->token;
                for (unsigned w = 0; w < phy[ch]->code.size(); ++w)
                    dut.phy_cpl_rcode[ch][w] = phy[ch]->code[w];
            }
        }
        dut.eval();

        if (seam_running) {
            observe_seam_protocol();
        } else {
            check(!dut.inject_wrong_echo_fire && !dut.service_read_poison &&
                  !dut.guard_protocol_fault && !dut.service_guard_protocol_fault &&
                  !dut.receiver_protocol_fault && !dut.dispatch_protocol_fault &&
                  !dut.phy_protocol_fault && !dut.refresh_overdue && !dut.hbm_corrected_pulse,
                  "ordinary media test had an injected echo, corrected read or independent protocol/PHY fault");
        }
        const bool launch = dut.cmd_valid && dut.cmd_ready;
        check(bool(dut.launch_fire) == launch && bool(dut.engine_launch_fire) == launch,
              "outer command transfer disagreed with actual child command acceptance");
        if (active) {
            check(!dut.cmd_ready && !dut.engine_launch_fire,
                  "queued next command admitted before the old aggregate retired");
            if (offered)
                ++total.queued_cycles;
        }
        if (launch)
            check(offered && !active && !row_op && !phy[0] && !phy[1],
                  "command admission overlapped a previously owned transfer");

        // Read offer/receipt ledgers oldest-first, before sampling the
        // upstream same-edge transfer, so nothing is credited early.
        observe_cta_and_aggregate();
        observe_terminal();
        observe_lmem();
        observe_byte_and_guard();
        observe_phy();

        LsuSample sample{unsigned(dut.lsu_valid & dut.lsu_ready), unsigned(dut.lsu_rsp_valid & dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < ctas; ++q)
            if (sample.replied & (1u << q)) {
                check(sample.replied == (1u << q), "unexpected parallel stock LSU responses");
                sample.tag = dut.lsu_rsp_tag[q];
                sample.mask = dut.lsu_rsp_mask[q];
                sample.data = unpack_row(dut.lsu_rsp_data[q]);
            }

        dut.clk = 1;
        dut.eval();
        ++cycles;
        if (active && progress.agg)
            active = nullptr;
        if (launch) {
            active = offered;
            offered = nullptr;
            progress = {};
            dut.cmd_valid = 0;
            ++total.launches;
        }
        return sample;
    }

    unsigned stock_request(unsigned q, unsigned row, bool write, const Row& data) {
        const unsigned select = 1u << q;
        const unsigned tag = next_lsu_tag++ & 255;
        dut.lsu_valid = select;
        dut.lsu_write = write;
        dut.lsu_row = row;
        dut.lsu_tag = tag;
        pack_row(dut.lsu_wdata, data);
        for (unsigned i = 0; i < 120; ++i)
            if (tick().accepted == select) {
                dut.lsu_valid = 0;
                return tag;
            }
        check(false, "stock LSU never accepted tagged read/write");
        return 0;
    }

    void seed_all() {
        for (unsigned q = 0; q < ctas; ++q)
            for (unsigned row = 0; row < rows; ++row) {
                for (unsigned b = 0; b < image[q][row].size(); ++b)
                    image[q][row][b] = static_cast<Byte>((57 * q + 19 * row + 13 * b) ^ 0xa5);
                stock_request(q, row, true, image[q][row]);
                ++total.seed_stores;
            }
    }

    void read_stock(unsigned q, unsigned row) {
        const unsigned tag = stock_request(q, row, false, {});
        const unsigned select = 1u << q;
        wait([&] { return bool(dut.lsu_rsp_valid & select); }, "stock LSU did not return a readback");
        dut.lsu_rsp_ready = select;
        const auto rsp = tick();
        dut.lsu_rsp_ready = 0;
        check(rsp.replied == select && rsp.tag == tag && rsp.mask == 0xf,
              "stock all-bank readback ID or mask differs");
        for (unsigned byte = 0; byte < rsp.data.size(); ++byte)
            check(rsp.data[byte] == image[q][row][byte], "stock LSU data or untouched row/CTA sentinel differs");
        ++total.readbacks;
    }

    void held_read(unsigned q, unsigned row) {
        check(active && progress.retire == 1 && !progress.recipients && !dut.agg_valid,
              "causal stock readback did not occur before typed delivery");
        read_stock(q, row);
        check(progress.recipients == 0 && !dut.agg_valid,
              "mailbox or aggregate advanced during causal stock readback");
        ++total.held_readbacks;
    }

    void verify_totals() {
        check(!active && !offered && !row_op && !phy[0] && !phy[1] &&
              total.launches == 4 && total.arms == 4 && total.done == 4 && total.retire == 4 &&
              total.aggregates == 4 && total.success == 2 && total.transfer_fail == 2 &&
              total.cta_events == 8 && total.cta_by_id == std::array<unsigned, ctas>{4, 0, 4},
              "typed launch/arm/terminal/CTA/aggregate totals differ");
        check(total.src_requests == 41 && total.src_responses == 41 &&
              total.guard_reads == 46 && total.guard_returns == 46 && total.guard_errors == 1 &&
              total.phy_reads == 46 && total.phy_returns == 46 && total.phy_errors == 1 &&
              total.phy_writes == 0 && total.phy_channels == std::array<unsigned, 2>{20, 26},
              "real source/guard/PHY totals or exact media error differ");
        check(total.ingress == 81 && total.commits == 81 && total.row_errors == 1 &&
              total.bank_writes == 80 && total.bank_strobes == 80 && total.lanes == 304 &&
              total.bank_by_cta == std::array<unsigned, ctas>{40, 0, 40} &&
              total.banks[0] == std::array<unsigned, 4>{11, 8, 8, 13} &&
              total.banks[1] == std::array<unsigned, 4>{0, 0, 0, 0} && total.banks[2] == total.banks[0],
              "real stock write, one local reject, lane or per-bank totals differ");
        check(total.seed_stores == 384 && total.readbacks == 399 && total.held_readbacks == 15 &&
              total.split_hold >= 8 && total.media_hold >= 8 && total.cta_hold >= 88 &&
              total.agg_hold == 32 && total.queued_handoffs == 3 && total.queued_cycles >= 72,
              "readback or required independent delivery/physical hold coverage was missing");
    }
};
} // namespace

int main(int argc, char** argv) {
    const bool seam = argc == 2 && std::string(argv[1]) == "--seam";
    Verilated::commandArgs(seam ? 1 : argc, argv);
    try {
        Bench b;
        if (seam) {
            b.run_seam();
            b.report_seam();
        } else {
            b.run();
            b.report();
        }
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_dxa_v2_guarded_cta_service: " << e.what() << '\n';
        return 1;
    }
}
