// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_guarded_descriptor_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Row = std::array<Byte, 32>;
using HbmCode = std::array<Word, 18>;
constexpr unsigned ctas = 3, rows = 128, selected = 0x5, read_tag = 0xd0;
constexpr unsigned cta_canary = 0x2, max_cycles = 30000;
constexpr unsigned normal_src = 0x23d, payload_begin = 0x200, payload_end = 0x380;
constexpr std::array<Word, 5> prior_words{
    0x6107bf99, 0xe0214d32, 0x8401cc11, 0x9a5f0023, 0x4dbb25ed
};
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

using Record = std::array<Byte,128>;
enum Mode { Good, UpperMedia, Reserved, BadStride, ShortWindow, Reuse };
constexpr unsigned nibble(char c) { return c <= '9' ? unsigned(c-'0') : unsigned(c-'a'+10); }
constexpr Record record_hex(std::string_view text) {
    if (text.size() != 256) throw "wrong 128-byte record literal";
    Record out{};
    for (unsigned i = 0; i < out.size(); ++i) out[i] = Byte(16*nibble(text[2*i])+nibble(text[2*i+1]));
    return out;
}
// These fixed LE records are authored independently from the actual SV
// decode. The erroneous record still carries valid physical ECC.
constexpr Record rank5_frame = record_hex(
    "44584132010502003d0200000000000002000200020002000200020002000200"
    "0200020000000000000000000000000000000000000000000400000000000800"
    "000000001000000000002c0000000000c5000000000000000000000000008000"
    "0000000000000000000000000000000000000000000000000000000000000000");
constexpr Record reserved_frame = record_hex(
    "44584132010502003d0200000000000002000200020002000200020002000200"
    "0200020000000000000000000000000000000000000000000400000000000800"
    "000000001000000000002c0000000000c5000000000000000000000000008000"
    "0000000000000000000000000000000000000000800000000000000000000000");
constexpr Record stride_frame = record_hex(
    "44584132010502003d0200000000000002000200020002000200020002000200"
    "0200020000000000000000000000000000000000000000000400000000000800"
    "000000001000000000002c000000000000010000000000000000000000008000"
    "0000000000000000000000000000000000000000000000000000000000000000");
constexpr Record reuse_frame = record_hex(
    "44584132010102003d0200000000000005000000000000000000050000000000"
    "0000000000000000000000000000000000000000000000000400000000000000"
    "0000000000000000000000000000000000000000000000000000000000001400"
    "0000000000000000000000000000000000000000000000000000000000000000");

constexpr unsigned context_bad = 1, media_bad = 2, schema_bad = 3, span_bad = 4;
struct Slice { Word address; unsigned size_log2; };
struct BeatAt { unsigned number, source; };
struct Case {
    Mode mode;
    const char* name;
    unsigned tag, desc, desc_lo, desc_end, destination, lmem_end, rank, expected, fetch_status;
    std::array<Byte,5> extent;
    std::array<Word,5> stride;
    std::vector<Slice> source;
    std::vector<BeatAt> beats;
    std::vector<Word> output;

    bool success() const { return fetch_status == 0; }
    unsigned meta_size() const { return fetch_status == context_bad ? 0 : 2; }
    unsigned meta_clean() const { return meta_size()-unsigned(fetch_status == media_bad); }
    unsigned elem_bytes() const { return 4; }
    unsigned row_writes() const { return expected/2; }
    unsigned row_requests() const { return row_writes(); }
};
std::array<Case,6> workload() {
    std::array<Case,6> out{{
        {Good,"rank5",0xa7,0x180,0x180,0x200,0x03c,0x100,5,128,0,{2,2,2,2,2},{4,8,16,44,197},{},{},{}},
        {UpperMedia,"upper-media",0x6e,0x480,0x480,0x500,0x11c,0x240,5,128,media_bad,{2,2,2,2,2},{4,8,16,44,197},{},{},{}},
        {Reserved,"reserved",0xb4,0x500,0x500,0x580,0x13c,0x240,5,128,schema_bad,{2,2,2,2,2},{4,8,16,44,197},{},{},{}},
        {BadStride,"stride-span",0xd3,0x580,0x580,0x600,0x17c,0x240,5,128,span_bad,{2,2,2,2,2},{4,8,16,44,256},{},{},{}},
        {ShortWindow,"short-metadata-window",0x76,0x640,0x600,0x680,0x15c,0x240,1,20,context_bad,{5,0,0,0,0},{4,0,0,0,0},{},{},{}},
        {Reuse,"rank1-reuse",0xe7,0x600,0x600,0x680,0x19c,0x240,1,20,0,{5,0,0,0,0},{4,0,0,0,0},{},{},{}},
    }};
    for (auto& c : out) if (c.success()) {
        for (unsigned i = 0; i < c.expected/4; ++i) {
            const unsigned a = rank5_addresses[i];
            c.source.push_back({a,2});
            c.output.push_back(rank5_words[i]);
            for (unsigned b = a/64; b <= (a+3)/64; ++b) c.beats.push_back({b,i});
        }
    }
    return out;
}
struct Stored { unsigned at; const Record& bits; };
const std::array<Stored,5> descriptors{{
    {0x180,rank5_frame},{0x480,rank5_frame},{0x500,reserved_frame},
    {0x580,stride_frame},{0x600,reuse_frame}
}};
Byte memory_byte(Word addr) {
    for (const auto& entry : descriptors)
        if (addr >= entry.at && addr-entry.at < entry.bits.size()) return entry.bits[addr-entry.at];
    if (addr >= normal_src && addr-normal_src < 20) {
        const unsigned off = addr-normal_src;
        return Byte(prior_words[off/4] >> (8*(off%4)));
    }
    return Byte((addr*113u) ^ (addr>>4) ^ 0x47u);
}
constexpr std::uint64_t end_of_tensor(const std::array<Byte,5>& shape, const std::array<Word,5>& stride, unsigned rank) {
    std::uint64_t end = normal_src+4;
    for (unsigned i = 0; i < rank; ++i) end += std::uint64_t(shape[i]-1u)*stride[i];
    return end;
}
static_assert(end_of_tensor({2,2,2,2,2},{4,8,16,44,197},5) == 0x34e);
static_assert(end_of_tensor({2,2,2,2,2},{4,8,16,44,256},5) == 0x389 && 0x389 > payload_end);
static_assert(end_of_tensor({5,0,0,0,0},{4,0,0,0,0},1) == 0x251);
static_assert(rank5_frame[80] == 197 && stride_frame[80] == 0 && stride_frame[81] == 1 &&
              reserved_frame[116] == 0x80 && reuse_frame[94] == 20);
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
    unsigned due, token;
    HbmCode code;
};
struct ReadDebt {
    bool meta;
    unsigned ordinal, beat, tag;
    bool error, native = false, issued = false, paid = false, returned = false;
    unsigned native_tag = 0;
};
struct PendingRow {
    unsigned cta, row;
    bool landed;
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
    std::array<unsigned,ctas> committed{};
};
struct Totals {
    unsigned fetch = 0, fetch_rsp = 0, accepted = 0, bad_context = 0, bad_media = 0, bad_record = 0, bad_span = 0;
    unsigned meta_reads = 0, meta_returns = 0, meta_clean = 0, meta_errors = 0;
    unsigned launch_hold = 0, rsp_hold = 0, upper_hold = 0, upper_error_hold = 0;
    unsigned launches = 0, arms = 0, done = 0, retire = 0, cta_events = 0, aggregates = 0;
    unsigned src_requests = 0, src_responses = 0, guard_reads = 0, guard_returns = 0;
    unsigned native_req = 0, native_ret = 0, phy_reads = 0, phy_returns = 0, phy_errors = 0;
    unsigned ingress = 0, bank_writes = 0, bank_strobes = 0, commits = 0, lanes = 0;
    unsigned seed_stores = 0, readbacks = 0, held_readbacks = 0;
    unsigned cta_hold = 0, agg_hold = 0;
    std::array<unsigned,2> phy_channels{};
    std::array<unsigned,ctas> bank_by_cta{}, cta_by_id{};
};
class Bench {
public:
    Bench() {
        dut.clk = 0; dut.reset = 1;
        dut.fetch_valid = dut.fetch_tag = dut.fetch_rsp_ready = dut.child_allow = 0;
        dut.fetch_desc_addr = dut.fetch_desc_window_base = dut.fetch_desc_window_end = 0;
        dut.fetch_payload_window_base = dut.fetch_payload_window_end = 0;
        dut.fetch_lmem_base = dut.fetch_lmem_window_base = dut.fetch_lmem_window_end = dut.fetch_cta_mask = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < 2; ++c) {
            dut.phy_cpl_token[c] = 0;
            for (unsigned w = 0; w < 18; ++w) dut.phy_cpl_rcode[c][w] = 0;
        }
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        pack_row(dut.lsu_wdata,Row{});
        dut.cta_ready = cta_canary; dut.agg_ready = 0;
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval();
        }
        dut.clk = 0; dut.reset = 0; dut.eval();
    }

    void run() {
        check(cases.front().beats.size() == 35 && cases.back().beats.size() == 6,"independent source/physical plan size");
        for (const auto& c : cases) if (c.success())
            for (unsigned i = 0; i < c.source.size(); ++i) {
                Word word = 0;
                for (unsigned b = 0; b < 4; ++b) word |= Word(memory_byte(c.source[i].address+b)) << (8*b);
                check(word == c.output[i],"independent literal rank5/rank1 output differs from seeded payload image");
            }
        seed_all();
        for (const auto& c : cases) {
            start(c);
            if (c.mode == Good || c.mode == UpperMedia) {
                wait([&]{ return holding_upper(); },"genuine second metadata PHY READ token not retained");
                hold(12);
                check(holding_upper() && meta_retired == 1 && !dut.dxa_cmd_valid &&
                      !dut.fetch_rsp_valid && !dut.src_valid && !dut.bank_valid,
                      "old upper media debt was bypassed by assembled command, receipt or stock write");
                phy[1]->due = cycles+2;
            }

            if (c.success()) {
                wait([&]{ return bool(dut.dxa_cmd_valid); },"whole validated descriptor did not offer actual child");
                hold(10);
                check(!dut.dxa_cmd_ready && !active && !dut.src_valid && !dut.guard_req_valid && !dut.fetch_rsp_valid,
                      "held actual child readiness allowed premature acceptance or payload traffic");
                dut.child_allow = 1;
                wait([&]{ return active == &c; },"real guarded CTA child did not accept descriptor command");
            }
            take_fetch();
            if (c.success()) {
                finish_child(c);
                dut.child_allow = 0;
            } else check(!active && !dut.dxa_cmd_valid && !dut.src_valid && !dut.bank_valid,
                         "invalid descriptor left an unowned child/physical bank effect");
            check(!debt && !phy[0] && !phy[1] && meta_issued == c.meta_size() &&
                  meta_retired == c.meta_size() && meta_good == c.meta_clean(),
                  "finite descriptor request did not discharge known real metadata debt");
            front = nullptr;
        }
        for (unsigned q = 0; q < ctas; ++q)
            for (unsigned row = 0; row < rows; ++row)
                read_stock(q,row);
        hold(4);
        verify_totals();
    }
    void print() const {
        std::cout << "PASS dxa_v2_guarded_descriptor checks=" << checks << " cycles=" << cycles
                  << " fetch=" << total.fetch << " fetch_rsp=" << total.fetch_rsp
                  << " accepted=" << total.accepted << " bad_context=" << total.bad_context
                  << " metadata_error=" << total.bad_media << " bad_record=" << total.bad_record
                  << " bad_span=" << total.bad_span << " metadata_reads=" << total.meta_reads
                  << " metadata_returns=" << total.meta_returns << " metadata_clean=" << total.meta_clean
                  << " metadata_errors=" << total.meta_errors << " upper_hold=" << total.upper_hold
                  << " upper_error_hold=" << total.upper_error_hold << " launch_hold=" << total.launch_hold
                  << " fetch_rsp_hold=" << total.rsp_hold << " child_launches=" << total.launches
                  << " arms=" << total.arms << " done=" << total.done << " retire=" << total.retire
                  << " cta_events=" << total.cta_events << " aggregates=" << total.aggregates
                  << " source_requests=" << total.src_requests << " source_results=" << total.src_responses
                  << " payload_reads=" << total.guard_reads << " payload_returns=" << total.guard_returns
                  << " native_req=" << total.native_req << " native_ret=" << total.native_ret
                  << " phy_reads=" << total.phy_reads << " phy_returns=" << total.phy_returns
                  << " phy_errors=" << total.phy_errors << " lane0=" << total.phy_channels[0] << " lane1=" << total.phy_channels[1]
                  << " ingress=" << total.ingress << " bank_writes=" << total.bank_writes
                  << " bank_strobes=" << total.bank_strobes << " commits=" << total.commits << " byte_lanes=" << total.lanes
                  << " cta0_written=" << total.bank_by_cta[0] << " cta2_written=" << total.bank_by_cta[2]
                  << " stock_seed=" << total.seed_stores << " stock_readback=" << total.readbacks
                  << " stock_held_readback=" << total.held_readbacks << " cta_hold=" << total.cta_hold
                  << " aggregate_hold=" << total.agg_hold << '\n';
    }
private:
    Vtb_dxa_v2_guarded_descriptor_top dut;
    const std::array<Case,6> cases = workload();
    const Case* front = nullptr;
    const Case* active = nullptr;
    bool admitted = false, fetch_paid = false, child_admitted = false;
    bool cmd_held = false, fetch_held = false;
    unsigned meta_issued = 0, meta_retired = 0, meta_good = 0;
    Progress progress{};
    Totals total{};
    std::array<std::optional<PendingRead>,2> phy{};
    std::optional<ReadDebt> debt;
    std::optional<PendingRow> row_op;
    std::array<std::array<Row,rows>,ctas> image{};
    std::array<std::array<std::optional<unsigned>,8>,2> opened{};
    unsigned checks = 0, cycles = 0, next_lsu_tag = 0;

    void check(bool predicate, const char* why) {
        ++checks;
        if (!predicate) throw std::runtime_error(std::string(front ? front->name : "unowned")+
            ": "+why+" at cycle "+std::to_string(cycles)+" / meta, guard, commit "+
            std::to_string(meta_retired)+"/"+std::to_string(progress.guard_returns)+"/"+std::to_string(progress.commits));
    }
    template<class Predicate> void wait(Predicate predicate, const char* why, unsigned limit=900) {
        for (unsigned i = 0; i < limit && !predicate(); ++i) tick();
        check(predicate(),why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool holding_upper() const { return debt && debt->meta && debt->ordinal == 1 && phy[1] && !phy[1]->due; }
    void start(const Case& c) {
        check(!front && !active && !debt && !dut.fetch_valid,"new descriptor overlapped older real job");
        front = &c; admitted = fetch_paid = child_admitted = false;
        meta_issued = meta_retired = meta_good = 0;
        dut.fetch_tag = c.tag; dut.fetch_desc_addr = c.desc;
        dut.fetch_desc_window_base = c.desc_lo; dut.fetch_desc_window_end = c.desc_end;
        dut.fetch_payload_window_base = payload_begin; dut.fetch_payload_window_end = payload_end;
        dut.fetch_lmem_base = c.destination; dut.fetch_lmem_window_base = 0; dut.fetch_lmem_window_end = c.lmem_end;
        dut.fetch_cta_mask = selected;
        dut.child_allow = !c.success();
        dut.fetch_valid = 1;
        wait([&]{ return admitted; },"actual descriptor context not admitted");
    }
    void take_fetch() {
        wait([&]{ return bool(dut.fetch_rsp_valid); },"actual typed descriptor receipt not offered");
        hold(7);
        dut.fetch_rsp_ready = 1; tick(); dut.fetch_rsp_ready = 0;
        check(fetch_paid,"held descriptor receipt did not transfer exactly once");
    }
    void finish_child(const Case& c) {
        wait([&]{ return progress.done == 1; },"actual DXA result did not cover native/banked work",4096);
        wait([&]{ return dut.cta_valid == selected; },"sparse CTA record offers not delivered");
        hold(6);
        held_read(0,c.destination/32);
        held_read(2,(c.destination+c.expected-1)/32);
        held_read(1,c.destination/32);
        dut.cta_ready = cta_canary | 4;
        tick();
        hold(6);
        check(progress.recipients == 4 && !dut.agg_valid,"held sparse sibling was bypassed by aggregate");
        dut.cta_ready = cta_canary | selected;
        tick(); dut.cta_ready = cta_canary;
        wait([&]{ return bool(dut.agg_valid); },"actual aggregate not offered after both sparse receipts");
        hold(7);
        dut.agg_ready = 1; tick(); dut.agg_ready = 0;
        check(!active && progress.agg == 1,"actual aggregate did not close exactly one real transfer");
    }

    unsigned committed(unsigned cta) const {
        return (selected & (1u << cta)) ? active->expected : 0;
    }

    PendingRow expected_row(unsigned ordinal) const {
        const auto& c = *active;
        const unsigned elem = ordinal / 2;
        const unsigned addr = c.destination + (elem * c.elem_bytes());
        const unsigned off = addr % 32;
        PendingRow row{(ordinal % 2) * 2, addr / 32, false, 0, {}};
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
                check(dut.cta_tag[q] == active->tag && dut.cta_outcome[q] == 0 &&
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
                  dut.agg_notified_mask == selected && dut.agg_outcome == 0 &&
                  dut.agg_status == 0 && dut.agg_codec_status == 0,
                  "held aggregate identity/delivery masks or typed diagnostics differ");
            for (unsigned q = 0; q < ctas; ++q)
                check(dut.agg_bytes[q] == committed(q), "held aggregate committed count differs");
            if (dut.agg_ready) {
                ++progress.agg;
                ++total.aggregates;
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
                  dut.retire_outcome == 0 && dut.retire_status == 0 &&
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
                  dut.done_status == 0 && dut.done_codec_status == 0,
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
            check(!dut.commit_error && row_op->landed,
                  "row commit lacked an earlier genuine selected stock bank edge");
            if (dut.commit_ready) {
                ++progress.commits;
                ++total.commits;
                progress.committed[row_op->cta] += active->elem_bytes();
                row_op.reset();
            }
        }
        if (dut.bank_valid) {
            check(active && row_op && !row_op->landed,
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
                    if (expected_banks & (1u << b)) ++total.bank_strobes;
                ++progress.writes;
                ++total.bank_writes;
                ++total.bank_by_cta[q];
                row.landed = true;
            }
        }
        if (dut.ingress_valid) {
            check(active && progress.arms == 1 && !row_op && progress.ingress < active->row_requests() &&
                  progress.source_returns > progress.ingress / 2,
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

    bool observe_fetch() {
        if (cmd_held) check(dut.dxa_cmd_valid,"held assembled child command withdrew");
        if (fetch_held) check(dut.fetch_rsp_valid,"held typed fetch receipt withdrew");
        cmd_held = dut.dxa_cmd_valid && !dut.dxa_cmd_ready;
        fetch_held = dut.fetch_rsp_valid && !dut.fetch_rsp_ready;
        if (!child_admitted)
            check(!dut.src_valid && !dut.guard_req_valid && !dut.expect_valid &&
                  !dut.ingress_valid && !dut.bank_valid && !dut.commit_valid &&
                  !dut.done_valid && !dut.retire_valid && !dut.cta_valid && !dut.agg_valid,
                  "real payload, arm, DMA or CTA work escaped accepted validated descriptor");
        if (admitted && !fetch_paid) check(!dut.fetch_ready,"front offered replacement before held result retired");
        if (dut.fetch_valid)
            check(front && !admitted && dut.fetch_tag == front->tag && dut.fetch_desc_addr == front->desc &&
                  dut.fetch_desc_window_base == front->desc_lo && dut.fetch_desc_window_end == front->desc_end &&
                  dut.fetch_payload_window_base == payload_begin && dut.fetch_payload_window_end == payload_end &&
                  dut.fetch_lmem_base == front->destination && !dut.fetch_lmem_window_base &&
                  dut.fetch_lmem_window_end == front->lmem_end && dut.fetch_cta_mask == selected,
                  "actual upstream transport changed held trusted context");
        if (dut.dxa_cmd_valid) {
            check(front && admitted && front->success() && !child_admitted &&
                  meta_issued == 2 && meta_retired == 2 && meta_good == 2 && !debt,
                  "invalid or not-yet-complete metadata offered an actual child command");
            std::uint64_t axes = 0;
            for (unsigned i = 0; i < front->extent.size(); ++i) {
                axes |= std::uint64_t(front->extent[i]) << (8*i);
                check(dut.dxa_cmd_strides[i] == front->stride[i],"actual child stride changed decoded little-endian record");
            }
            check(dut.dxa_cmd_tag == front->tag && dut.dxa_cmd_rank == front->rank &&
                  dut.dxa_cmd_elem_log2 == 2 && dut.dxa_cmd_source_base == normal_src &&
                  dut.dxa_cmd_lmem_base == front->destination && dut.dxa_cmd_shape == axes &&
                  dut.dxa_cmd_extent == axes && !dut.dxa_cmd_origin && dut.dxa_cmd_cta_mask == selected &&
                  dut.dxa_cmd_expected_bytes == front->expected && !dut.dxa_cmd_oob_fill && !dut.dxa_cmd_swizzle &&
                  !dut.dxa_cmd_im2col && !dut.dxa_cmd_batch && !dut.dxa_cmd_step && !dut.dxa_cmd_dilation &&
                  !dut.dxa_cmd_pad && !dut.dxa_cmd_decompress && !dut.dxa_cmd_codec && !dut.dxa_cmd_input_bytes,
                  "true held child fields did not match literal LE descriptor and independently trusted context");
            if (!dut.dxa_cmd_ready) ++total.launch_hold;
        }
        const bool launch = dut.dxa_cmd_valid && dut.dxa_cmd_ready;
        check(bool(dut.launch_fire) == launch && bool(dut.engine_launch_fire) == launch,
              "p0 descriptor/real guarded service/engine did not share exact command transfer");
        if (dut.fetch_rsp_valid) {
            check(front && admitted && !fetch_paid && meta_issued == front->meta_size() &&
                  meta_retired == front->meta_size() && meta_good == front->meta_clean() &&
                  child_admitted == front->success() && dut.fetch_rsp_tag == front->tag &&
                  dut.fetch_rsp_status == front->fetch_status && dut.fetch_rsp_meta_beats == meta_good &&
                  !dut.fetch_rsp_corrected,
                  "held frontend receipt changed true child accept, typed failure or acknowledged metadata prefix");
            if (dut.fetch_rsp_ready) {
                fetch_paid = true; ++total.fetch_rsp;
                total.accepted += unsigned(front->success());
                total.bad_context += unsigned(front->fetch_status == context_bad);
                total.bad_media += unsigned(front->fetch_status == media_bad);
                total.bad_record += unsigned(front->fetch_status == schema_bad);
                total.bad_span += unsigned(front->fetch_status == span_bad);
            } else ++total.rsp_hold;
        }
        return launch;
    }
    template<class Wide>
    void full_readback(const Wide& d, unsigned beat, bool error) {
        for (unsigned w = 0; w < 16; ++w) {
            Word expected = 0;
            if (!error)
                for (unsigned b = 0; b < 4; ++b)
                    expected |= Word(memory_byte(beat*64+w*4+b)) << (8*b);
            check(d[w] == expected,"full true native/guard data differed from independent media image or error zero");
        }
    }
    template<class Wide>
    void no_write_data(const Wide& d) {
        for (unsigned w = 0; w < 16; ++w) check(d[w] == 0,"read-only route offered unexpected write payload");
    }
    void observe_paths() {
        check(bool(dut.service_read_pending) == (progress.guard_reads != progress.guard_returns),
              "unchanged payload service lost true guard debt");
        if (dut.src_rsp_valid) {
            const unsigned i = progress.source_returns;
            check(active && i < progress.source && i < active->source.size() && progress.guard_returns > 0 &&
                  active->beats[progress.guard_returns-1].source == i &&
                  (progress.guard_returns == active->beats.size() || active->beats[progress.guard_returns].source != i),
                  "byte result bypassed actual payload guard completions/old split beat");
            const auto s = active->source[i];
            Word word = 0;
            for (unsigned b = 0; b < (1u<<s.size_log2); ++b) word |= Word(memory_byte(s.address+b))<<(8*b);
            check(!dut.src_rsp_error && !dut.src_rsp_corrected && dut.src_rsp_data == word,
                  "actual postlaunch DXA byte data changed independently checked payload words");
            if (dut.src_rsp_ready) { ++progress.source_returns; ++total.src_responses; }
        }
        if (dut.meta_rsp_valid || dut.guard_rsp_valid) {
            const bool meta = dut.meta_rsp_valid;
            check(debt && meta != bool(dut.guard_rsp_valid) && meta == debt->meta && debt->returned,
                  "p0/p1 guard terminal escaped matching actual native/PHY debt");
            const auto& q = *debt;
            if (meta) {
                check(dut.meta_rsp_op == 0 && dut.meta_rsp_tag == q.tag &&
                      bool(dut.meta_rsp_error) == q.error && !dut.meta_rsp_corrected && meta_retired == q.ordinal,
                      "actual metadata guard return changed saved wire tag or true PHY error");
                full_readback(dut.meta_rsp_data,q.beat,q.error);
                if (dut.meta_rsp_ready) {
                    ++meta_retired; ++total.meta_returns;
                    if (!q.error) { ++meta_good; ++total.meta_clean; }
                    else ++total.meta_errors;
                    debt.reset();
                }
            } else {
                check(active && !q.error && dut.guard_rsp_op == 0 && !dut.guard_rsp_write &&
                      dut.guard_rsp_tag == read_tag && !dut.guard_rsp_error && !dut.guard_rsp_corrected &&
                      progress.guard_returns == q.ordinal,"actual payload guard return changed prior byte/port ownership");
                full_readback(dut.guard_rsp_data,q.beat,false);
                if (dut.guard_rsp_ready) {
                    ++progress.guard_returns; ++total.guard_returns; debt.reset();
                }
            }
        }
        if (dut.meta_req_valid || dut.guard_req_valid) {
            const bool meta = dut.meta_req_valid;
            check(!debt && meta != bool(dut.guard_req_valid),"another guard offer bypassed exact active physical debt");
            if (meta) {
                check(front && admitted && !child_admitted && meta_issued < front->meta_size() &&
                      meta_issued == meta_retired && dut.meta_req_op == 0 &&
                      dut.meta_req_beat == front->desc/64+meta_issued && dut.meta_req_tag == total.meta_reads &&
                      !dut.meta_req_strobe,"descriptor p0 guard READ before preflight or wrong normalized beat/local token");
                no_write_data(dut.meta_req_data);
                if (dut.meta_req_ready) {
                    debt = ReadDebt{true,meta_issued,dut.meta_req_beat,dut.meta_req_tag,
                                    front->mode == UpperMedia && meta_issued == 1};
                    ++meta_issued; ++total.meta_reads;
                }
            } else {
                const unsigned i = progress.guard_reads;
                check(active && progress.arms == 1 && i < active->beats.size() &&
                      active->beats[i].source < progress.source && dut.guard_req_beat == active->beats[i].number &&
                      dut.guard_req_tag == read_tag && !dut.guard_req_op && !dut.guard_req_strobe,
                      "actual p1 READ lost valid source element or exact aligned beat");
                no_write_data(dut.guard_req_data);
                if (dut.guard_req_ready) {
                    debt = ReadDebt{false,i,dut.guard_req_beat,dut.guard_req_tag,false};
                    ++progress.guard_reads; ++total.guard_reads;
                }
            }
        }
        if (dut.src_valid) {
            const unsigned i = progress.source;
            check(active && progress.arms == 1 && i < active->source.size() &&
                  dut.src_addr == active->source[i].address && dut.src_size == active->source[i].size_log2,
                  "actual DXA post-launch strided byte request was wrong or extra");
            if (dut.src_ready) { ++progress.source; ++total.src_requests; }
        }
    }
    void observe_native() {
        if (dut.native_rsp_valid) {
            check(debt && debt->native && debt->paid && !debt->returned && !dut.native_rsp_write &&
                  dut.native_rsp_tag == debt->native_tag && bool(dut.native_rsp_error) == debt->error &&
                  !dut.native_rsp_corrected,"native return lost actual matched PHY token, identity or status");
            full_readback(dut.native_rsp_data,debt->beat,debt->error);
            if (dut.native_rsp_ready) {
                debt->returned = true;
                ++total.native_ret;
            }
        }
        if (dut.native_req_valid) {
            check(debt && !debt->native && !dut.native_req_write && dut.native_req_beat == debt->beat,
                  "true read-only native offer lacked actual admitted p0/p1 guard ownership");
            no_write_data(dut.native_req_data);
            if (dut.native_req_ready) {
                debt->native = true; debt->native_tag = dut.native_req_tag;
                ++total.native_req;
            }
        }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u<<ch;
            if (!phy[ch] && (cycles+ch*2)%5 != 1) dut.phy_cmd_ready |= bit;
            if (!phy[ch] || !phy[ch]->due || phy[ch]->due > cycles) continue;
            dut.phy_cpl_valid |= bit;
            if (debt->error) dut.phy_cpl_error |= bit;
            dut.phy_cpl_token[ch] = phy[ch]->token;
            for (unsigned i = 0; i < phy[ch]->code.size(); ++i) dut.phy_cpl_rcode[ch][i] = phy[ch]->code[i];
        }
    }
    void observe_phy() {
        if (holding_upper()) {
            check(!dut.dxa_cmd_valid && !dut.fetch_rsp_valid && !dut.src_valid && !dut.bank_valid &&
                  meta_retired == 1 && !debt->paid,"valid or failed upper READ debt was bypassed by any child/receipt");
            if (debt->error) ++total.upper_error_hold;
            else ++total.upper_hold;
        }
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u<<ch;
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                check(debt && phy[ch] && debt->issued && !debt->paid && (debt->beat&1u) == ch &&
                      dut.phy_cpl_token[ch] == phy[ch]->token && bool(dut.phy_cpl_error&bit) == debt->error,
                      "actual physical RX did not match accepted dual-lane read token and media status");
                debt->paid = true;
                if (!debt->meta) ++progress.phy_returns;
                ++total.phy_returns; total.phy_errors += unsigned(debt->error);
                phy[ch].reset();
            }
            if (!(dut.phy_cmd_valid & bit)) continue;
            const unsigned op = dut.phy_cmd_op[ch], bank = dut.phy_cmd_bank[ch], row = dut.phy_cmd_row[ch];
            if (op == 0 || op == 1 || op == 4) {
                if (dut.phy_cmd_ready & bit) {
                    auto& open = opened[ch][bank];
                    if (op == 0) { check(!open,"ACT over real open row"); open = row; }
                    else if (op == 1) { check(open.has_value(),"PRE with no real open row"); open.reset(); }
                    else check(!open,"REF over open bank");
                }
                continue;
            }
            const unsigned beat = (((row*8+bank)*64+dut.phy_cmd_col[ch])*2)+ch;
            check(op == 2 && debt && debt->native && !debt->issued && debt->beat == beat &&
                  opened[ch][bank] == row,
                  "real PHY CAS not eligible read-only p0/p1 route or not in activated row");
            if (!(dut.phy_cmd_ready & bit)) continue;
            check(!phy[ch],"one channel overwrote pending accepted PHY read");
            const bool upper = debt->meta && debt->ordinal == 1 &&
                               (front->mode == Good || front->mode == UpperMedia);
            phy[ch] = PendingRead{upper ? 0u : cycles+4+(debt->ordinal%3),dut.phy_cmd_token[ch],encode(beat)};
            debt->issued = true;
            if (!debt->meta) ++progress.phy_reads;
            ++total.phy_reads; ++total.phy_channels[ch];
        }
    }
    LsuSample tick() {
        check(cycles < max_cycles,"fixed descriptor/CTA watchdog expired");
        dut.clk = 0; drive_phy(); dut.eval();
        check(!dut.fetch_protocol_fault && !dut.service_read_poison && !dut.guard_protocol_fault &&
              !dut.service_guard_protocol_fault && !dut.receiver_protocol_fault && !dut.dispatch_protocol_fault &&
              !dut.phy_protocol_fault && !dut.refresh_overdue && !dut.hbm_corrected_pulse,
              "clean or typed failed fetch caused unrelated native/PHY protocol diagnostics");
        const bool fetched = dut.fetch_valid && dut.fetch_ready;
        const bool launch = observe_fetch();
        observe_cta_and_aggregate(); observe_terminal(); observe_lmem();
        observe_paths(); observe_native(); observe_phy();

        LsuSample sample{unsigned(dut.lsu_valid & dut.lsu_ready), unsigned(dut.lsu_rsp_valid & dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < ctas; ++q) if (sample.replied & (1u<<q)) {
            check(sample.replied == (1u<<q),"unexpected parallel stock LSU responses");
            sample.tag = dut.lsu_rsp_tag[q]; sample.mask = dut.lsu_rsp_mask[q];
            sample.data = unpack_row(dut.lsu_rsp_data[q]);
        }
        dut.clk = 1; dut.eval(); ++cycles;
        if (active && progress.agg) active = nullptr;
        if (launch) {
            active = front; child_admitted = true; progress = {};
            ++total.launches;
        }
        if (fetched) {
            check(front && !admitted,"duplicate true fetch admission");
            admitted = true; dut.fetch_valid = 0;
            ++total.fetch;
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
        check(!front && !active && !debt && !row_op && !phy[0] && !phy[1] &&
              total.fetch == 6 && total.fetch_rsp == 6 && total.accepted == 2 && total.bad_context == 1 &&
              total.bad_media == 1 && total.bad_record == 1 && total.bad_span == 1 &&
              total.launch_hold >= 20 && total.rsp_hold >= 42 && total.upper_hold >= 12 && total.upper_error_hold >= 12,
              "real distinct descriptor acceptance, media, canonical/range negative or holds changed");
        check(total.meta_reads == 10 && total.meta_returns == 10 && total.meta_clean == 9 &&
              total.meta_errors == 1 && total.guard_reads == 41 && total.guard_returns == 41 &&
              total.src_requests == 37 && total.src_responses == 37 && total.native_req == 51 &&
              total.native_ret == 51 && total.phy_reads == 51 && total.phy_returns == 51 &&
              total.phy_errors == 1 && total.phy_channels == std::array<unsigned,2>{23,28},
              "actual p0/p1 guard/native/physical workload diverged from literal descriptor/source plan");
        check(total.launches == 2 && total.arms == 2 && total.done == 2 && total.retire == 2 &&
              total.cta_events == 4 && total.aggregates == 2 && total.cta_by_id == std::array<unsigned,ctas>{2,0,2} &&
              total.ingress == 74 && total.bank_writes == 74 && total.commits == 74 &&
              total.bank_strobes == 74 && total.lanes == 296 && total.bank_by_cta == std::array<unsigned,ctas>{37,0,37} &&
              total.seed_stores == 384 && total.readbacks == 390 && total.held_readbacks == 6,
              "actual bank, CTA/mailbox/aggregate, or full sentinel/readback evidence disagreed");
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {
        Bench bench;
        bench.run();
        bench.print();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_dxa_v2_guarded_descriptor: " << e.what() << '\n';
        return 1;
    }
}
