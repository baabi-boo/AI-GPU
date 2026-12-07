// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_guarded_descriptor_publish_top.h"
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
enum Mode { UpperWriteError, LateSpan, Good, Overlap, SignedReuse };
constexpr unsigned no_tag = 256;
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
constexpr Record stride_frame = record_hex(
    "44584132010502003d0200000000000002000200020002000200020002000200"
    "0200020000000000000000000000000000000000000000000400000000000800"
    "000000001000000000002c000000000000010000000000000000000000008000"
    "0000000000000000000000000000000000000000000000000000000000000000");
constexpr Record signed_frame = record_hex(
    "44584132010102003d0200000000000005000000000000000000050000000000"
    "00000000ffffffff000000000000000000000000000000000400000000000000"
    "00000000000000000000000000000000000000000000d4c3b2a1556677881400"
    "0000000000000000000000000000000000000000000000000000000000000000");
constexpr unsigned accepted = 0, bad_context = 1, write_error = 3, fetch_rejected = 4;
constexpr unsigned write_port = 0, meta_port = 1, payload_port = 2;
constexpr std::uint64_t fill = 0x88776655a1b2c3d4ULL;
using Whole = std::array<Byte,64>;
struct Slice { Word address; unsigned size_log2; };
struct BeatAt { unsigned number, source; };
struct Case {
    Mode mode;
    const char* name;
    unsigned tag, desc, destination, lmem_end, rank, expected, rsp_status;
    std::array<Byte,5> extent;
    std::array<Word,5> stride;
    const Record* wire;
    std::vector<Slice> source;
    std::vector<BeatAt> beats;
    std::vector<Word> output;
    bool success() const { return rsp_status == accepted; }
    bool fetches() const { return success() || mode == LateSpan; }
    unsigned writes() const { return mode == Overlap ? 0 : 2; }
    unsigned commit_bytes() const { return mode == Overlap ? 0 : mode == UpperWriteError ? 64 : 128; }
    unsigned elem_bytes() const { return 4; }
    unsigned row_writes() const { return expected/2; }
    unsigned row_requests() const { return row_writes(); }
};
std::array<Case,5> workload() {
    std::array<Case,5> out{{
        {UpperWriteError,"upper-write-error",0x6e,0x480,0x11c,0x240,5,128,write_error,
         {2,2,2,2,2},{4,8,16,44,197},&rank5_frame,{},{},{}},
        {LateSpan,"fetched-span-rejection",0xd3,0x500,0x13c,0x240,5,128,fetch_rejected,
         {2,2,2,2,2},{4,8,16,44,256},&stride_frame,{},{},{}},
        {Good,"rank5",0xa7,0x180,0x03c,0x100,5,128,accepted,
         {2,2,2,2,2},{4,8,16,44,197},&rank5_frame,{},{},{}},
        {Overlap,"overlap-context",0x76,0x280,0x15c,0x240,5,128,bad_context,
         {2,2,2,2,2},{4,8,16,44,197},nullptr,{},{},{}},
        {SignedReuse,"signed-rank1",0xe7,0x600,0x19c,0x240,1,20,accepted,
         {5,0,0,0,0},{4,0,0,0,0},&signed_frame,{},{},{}},
    }};
    for (auto& c : out) if (c.success()) {
        const bool signed_first = c.mode == SignedReuse;
        if (signed_first) c.output.push_back(Word(fill));
        for (unsigned i = 0; i < c.expected/4-unsigned(signed_first); ++i) {
            const unsigned a = rank5_addresses[i];
            c.source.push_back({a,2});
            c.output.push_back(rank5_words[i]);
            for (unsigned b = a/64; b <= (a+3)/64; ++b) c.beats.push_back({b,i});
        }
    }
    return out;
}

Byte source_byte(Word addr) {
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
static_assert(signed_frame[36] == 0xff && signed_frame[39] == 0xff &&
              signed_frame[86] == 0xd4 && signed_frame[93] == 0x88);
HbmCode encode(const Whole& bytes) {
    HbmCode out{};
    const auto set = [&](unsigned bit) { out[bit / 32] |= Word{1} << (bit % 32); };
    // Independent extended Hamming (72,64), eight native lanes.
    for (unsigned lane = 0; lane < 8; ++lane) {
        unsigned bit = 0, syndrome = 0, parity = 0;
        for (unsigned pos = 1; pos <= 71; ++pos) {
            if ((pos & (pos - 1)) == 0)
                continue;
            if ((bytes[lane*8+bit/8] >> (bit % 8)) & 1u) {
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

struct Media {
    Whole bytes{};
    HbmCode code{};
    bool written = false;
};
struct Token {
    unsigned due, token;
    HbmCode code;
};
struct Debt {
    unsigned port, ordinal, beat, tag;
    bool error, native = false, issued = false, paid = false, returned = false;
    unsigned native_tag = no_tag;
    Whole bytes{};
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
    unsigned publishes = 0, pub_result = 0, accepted = 0, bad_context = 0, write_error = 0, fetch_rejected = 0;
    unsigned write_req = 0, write_ret = 0, clean_write = 0, model_commits = 0;
    unsigned fetch_launch = 0, fetch_result = 0, meta_req = 0, meta_ret = 0, meta_backing_reads = 0;
    unsigned upper_hold = 0, upper_error_hold = 0, fetch_hold = 0, pub_hold = 0, queued_fence = 0, older_dma = 0;
    unsigned launches = 0, arms = 0, done = 0, retire = 0, cta_events = 0, aggregates = 0;
    unsigned src_requests = 0, src_responses = 0, guard_reads = 0, guard_returns = 0;
    unsigned native_req = 0, native_ret = 0, phy_reads = 0, phy_writes = 0, phy_returns = 0, phy_errors = 0;
    unsigned ingress = 0, bank_writes = 0, bank_strobes = 0, commits = 0, lanes = 0, actual_oob_writes = 0;
    unsigned seed_stores = 0, readbacks = 0, held_readbacks = 0, cta_hold = 0, agg_hold = 0;
    std::array<unsigned,2> phy_channels{};
    std::array<unsigned,ctas> bank_by_cta{}, cta_by_id{};
};
class Bench {
public:
    Bench() {
        for (unsigned j = 0; j < store.size(); ++j)
            for (unsigned half = 0; half < 2; ++half) {
                auto& m = store[j][half];
                for (unsigned i = 0; i < m.bytes.size(); ++i) m.bytes[i] = Byte(0xe7+13*j+37*half+19*i);
                m.code = encode(m.bytes);
            }
        dut.clk = 0; dut.reset = 1;
        dut.publish_valid = dut.publish_tag = dut.publish_rsp_ready = 0;
        dut.publish_desc_addr = dut.publish_desc_window_base = dut.publish_desc_window_end = 0;
        dut.publish_payload_window_base = dut.publish_payload_window_end = 0;
        dut.publish_lmem_base = dut.publish_lmem_window_base = dut.publish_lmem_window_end = dut.publish_cta_mask = 0;
        dut.publish_rank = dut.publish_elem_log2 = dut.publish_source_base = 0;
        dut.publish_shape = dut.publish_extent = dut.publish_origin = dut.publish_expected_bytes = 0;
        dut.publish_oob_fill = dut.publish_swizzle = dut.publish_im2col = dut.publish_batch = 0;
        dut.publish_step = dut.publish_dilation = dut.publish_pad = dut.publish_decompress = dut.publish_codec = 0;
        dut.publish_input_bytes = 0; dut.fetch_rsp_allow = 1;
        for (unsigned i = 0; i < 5; ++i) dut.publish_strides[i] = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < 2; ++c) {
            dut.phy_cpl_token[c] = 0;
            for (unsigned i = 0; i < 18; ++i) dut.phy_cpl_rcode[c][i] = 0;
        }
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        pack_row(dut.lsu_wdata,Row{}); dut.cta_ready = cta_canary; dut.agg_ready = 0;
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval();
        }
        dut.clk = 0; dut.reset = 0; dut.eval();
    }

    void run() {
        check(cases[2].beats.size() == 35 && cases[4].beats.size() == 5,"independently counted physical payload slices changed");
        seed_all();
        start(cases[0]); hold_upper(12); take_pub();
        check(!active && store[0][0].written && total.fetch_launch == 0,
              "upper error may claim only acknowledged lower modeled write and no P32 offer");
        start(cases[1]); take_pub();
        check(!active && store[1][0].written && store[1][1].written && total.fetch_result == 1 &&
              !total.launches,"two clean descriptor writes did not expose actual P32 span rejection/no child");

        dut.fetch_rsp_allow = 0;
        start(cases[2]); hold_upper(14);
        wait([&]{ return bool(dut.fetch_rsp_valid) && active == &cases[2]; },
             "actual old P32 acceptance receipt not held after guarded child launch");
        queue(cases[3]); // genuine next publish request: no test clamp on the DUT ready.
        wait([&]{ return progress.commits > 0; },"older true child did not progress to stock DMA with its P32 receipt held");
        hold(8);
        check(pub == &cases[2] && queued == &cases[3] && !dut.publish_ready && !dut.publish_rsp_valid &&
              dut.fetch_rsp_valid && !dut.fetch_rsp_ready && progress.commits > 0,
              "wrong held P32/publisher ownership or absence of independent old CTA work");
        ++total.older_dma;
        dut.fetch_rsp_allow = 1;
        take_pub();
        wait([&]{ return pub == &cases[3]; },"held queued next publish never admitted after true previous retire");
        take_pub();
        finish_child(cases[2]);

        start(cases[4]);
        take_pub();
        finish_child(cases[4]);
        for (unsigned q = 0; q < ctas; ++q)
            for (unsigned row = 0; row < rows; ++row)
                read_stock(q,row);
        hold(4);
        verify_totals();
    }
    void print() const {
        std::cout << "PASS dxa_v2_guarded_descriptor_publish checks=" << checks << " cycles=" << cycles
                  << " publishes=" << total.publishes << " publish_results=" << total.pub_result
                  << " accepted=" << total.accepted << " bad_context=" << total.bad_context
                  << " write_error=" << total.write_error << " fetch_rejected=" << total.fetch_rejected
                  << " write_req=" << total.write_req << " write_ret=" << total.write_ret
                  << " clean_write=" << total.clean_write << " model_commits=" << total.model_commits
                  << " fetch_launch=" << total.fetch_launch << " fetch_result=" << total.fetch_result
                  << " meta_req=" << total.meta_req << " meta_ret=" << total.meta_ret << " meta_backing_reads=" << total.meta_backing_reads
                  << " upper_hold=" << total.upper_hold << " upper_error_hold=" << total.upper_error_hold
                  << " p32_hold=" << total.fetch_hold << " publish_hold=" << total.pub_hold
                  << " queued_fence=" << total.queued_fence << " older_dma=" << total.older_dma
                  << " child_launches=" << total.launches << " arms=" << total.arms
                  << " done=" << total.done << " retire=" << total.retire << " cta_events=" << total.cta_events
                  << " aggregates=" << total.aggregates << " byte_requests=" << total.src_requests
                  << " byte_results=" << total.src_responses << " payload_req=" << total.guard_reads
                  << " payload_ret=" << total.guard_returns << " native_req=" << total.native_req
                  << " native_ret=" << total.native_ret << " phy_reads=" << total.phy_reads
                  << " phy_writes=" << total.phy_writes << " phy_returns=" << total.phy_returns
                  << " phy_errors=" << total.phy_errors << " lane0=" << total.phy_channels[0]
                  << " lane1=" << total.phy_channels[1] << " ingress=" << total.ingress
                  << " dma_writes=" << total.bank_writes << " bank_strobes=" << total.bank_strobes
                  << " row_commits=" << total.commits << " byte_lanes=" << total.lanes
                  << " actual_oob_writes=" << total.actual_oob_writes << " stock_seed=" << total.seed_stores
                  << " stock_readback=" << total.readbacks << " stock_held_readback=" << total.held_readbacks
                  << " cta_hold=" << total.cta_hold << " aggregate_hold=" << total.agg_hold << '\n';
    }
private:
    Vtb_dxa_v2_guarded_descriptor_publish_top dut;
    const std::array<Case,5> cases = workload();
    std::array<std::array<Media,2>,5> store{};
    const Case* pub = nullptr;
    const Case* queued = nullptr;
    const Case* active = nullptr;
    bool fetched = false, fetch_paid = false, got_child = false;
    bool fetch_held = false, publisher_held = false, queued_held = false;
    unsigned wr_issued = 0, wr_retired = 0, clean = 0, meta_issued = 0, meta_retired = 0;
    Progress progress{};
    Totals total{};
    std::array<std::optional<Token>,2> phy{};
    std::optional<Debt> debt;
    std::optional<PendingRow> row_op;
    std::array<std::array<Row,rows>,ctas> image{};
    std::array<std::array<std::optional<unsigned>,8>,2> opened{};
    unsigned checks = 0, cycles = 0, next_lsu_tag = 0;

    void check(bool predicate, const char* why) {
        ++checks;
        if (!predicate) throw std::runtime_error(std::string(pub ? pub->name : active ? active->name : "unowned")+
            ": "+why+" at cycle "+std::to_string(cycles)+" / writes, meta, row "+
            std::to_string(wr_retired)+"/"+std::to_string(meta_retired)+"/"+std::to_string(progress.commits));
    }
    template<class Predicate> void wait(Predicate predicate, const char* why, unsigned limit=900) {
        for (unsigned i = 0; i < limit && !predicate(); ++i) tick();
        check(predicate(),why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool upper_held() const {
        return debt && debt->port == write_port && debt->ordinal == 1 && phy[1] && !phy[1]->due;
    }
    void hold_upper(unsigned clocks) {
        wait([&]{ return upper_held(); },"actual upper full-strobe WRITE token not retained");
        hold(clocks);
        check(upper_held() && clean == 1 && wr_retired == 1 && !dut.fetch_valid && !dut.publish_rsp_valid,
              "new P32 fetch or public result bypassed the real upper WRITE ACK");
        phy[1]->due = cycles+2;
    }
    void queue(const Case& c) {
        check(!queued && !dut.publish_valid,"new publisher unexpectedly replaced real queued descriptor");
        queued = &c;
        std::uint64_t axes = 0;
        for (unsigned i = 0; i < c.extent.size(); ++i) {
            axes |= std::uint64_t(c.extent[i])<<(8*i);
            dut.publish_strides[i] = c.stride[i];
        }
        dut.publish_tag = c.tag; dut.publish_desc_addr = c.desc;
        dut.publish_desc_window_base = c.desc; dut.publish_desc_window_end = c.desc+128;
        dut.publish_payload_window_base = payload_begin; dut.publish_payload_window_end = payload_end;
        dut.publish_lmem_base = c.destination; dut.publish_lmem_window_base = 0;
        dut.publish_lmem_window_end = c.lmem_end; dut.publish_cta_mask = selected;
        dut.publish_rank = c.rank; dut.publish_elem_log2 = 2; dut.publish_source_base = normal_src;
        dut.publish_shape = axes; dut.publish_extent = axes;
        dut.publish_origin = c.mode == SignedReuse ? 0x1ffu : 0;
        dut.publish_expected_bytes = c.expected;
        dut.publish_oob_fill = c.mode == SignedReuse ? fill : 0;
        dut.publish_valid = 1;
    }
    void start(const Case& c) {
        check(!pub && !active && !debt,"new fixture publisher overlapped existing real owner");
        queue(c);
        wait([&]{ return pub == &c; },"actual publisher command never admitted");
    }
    void take_pub() {
        wait([&]{ return bool(dut.publish_rsp_valid); },"actual typed publish receipt not offered");
        hold(7);
        dut.publish_rsp_ready = 1; tick(); dut.publish_rsp_ready = 0;
        check(!pub,"held genuine publisher receipt did not transfer exactly once");
    }
    void finish_child(const Case& c) {
        wait([&]{ return progress.done == 1; },"actual DXA result did not cover native/banked work",4096);
        wait([&]{ return dut.cta_valid == selected; },"sparse CTA record offers not delivered");
        hold(6);
        held_read(0,c.destination/32); held_read(2,(c.destination+c.expected-1)/32); held_read(1,c.destination/32);
        dut.cta_ready = cta_canary | 4; tick(); hold(6);
        check(progress.recipients == 4 && !dut.agg_valid,"held sparse sibling was bypassed by aggregate");
        dut.cta_ready = cta_canary | selected; tick(); dut.cta_ready = cta_canary;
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
                if (active->mode == SignedReuse && progress.writes < 2) {
                    check(progress.source == 0 && progress.guard_reads == 0,
                          "first signed-origin filled element did not bypass actual HBM while writing each CTA");
                    ++total.actual_oob_writes;
                }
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
                  progress.source_returns >= progress.ingress/2+1-unsigned(active->mode == SignedReuse),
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

    std::uint64_t shape(const Case& c) const {
        std::uint64_t out = 0;
        for (unsigned i = 0; i < c.extent.size(); ++i) out |= std::uint64_t(c.extent[i])<<(8*i);
        return out;
    }
    void observe_pub_cmd() {
        if (queued_held) check(dut.publish_valid,"queued real publisher valid withdrew under held receipt");
        queued_held = dut.publish_valid && !dut.publish_ready;
        if (dut.publish_valid) {
            check(queued && dut.publish_tag == queued->tag && dut.publish_desc_addr == queued->desc &&
                  dut.publish_desc_window_base == queued->desc && dut.publish_desc_window_end == queued->desc+128 &&
                  dut.publish_payload_window_base == payload_begin && dut.publish_payload_window_end == payload_end &&
                  dut.publish_lmem_base == queued->destination && !dut.publish_lmem_window_base &&
                  dut.publish_lmem_window_end == queued->lmem_end && dut.publish_cta_mask == selected &&
                  dut.publish_rank == queued->rank && dut.publish_elem_log2 == 2 &&
                  dut.publish_source_base == normal_src && dut.publish_shape == shape(*queued) &&
                  dut.publish_extent == shape(*queued) && dut.publish_expected_bytes == queued->expected &&
                  dut.publish_origin == (queued->mode == SignedReuse ? 0x1ffu : 0u) &&
                  dut.publish_oob_fill == (queued->mode == SignedReuse ? fill : 0) &&
                  !dut.publish_swizzle && !dut.publish_im2col && !dut.publish_batch &&
                  !dut.publish_step && !dut.publish_dilation && !dut.publish_pad &&
                  !dut.publish_decompress && !dut.publish_codec && !dut.publish_input_bytes,
                  "actual held trusted publish acceptance fields changed");
            for (unsigned i = 0; i < queued->stride.size(); ++i)
                check(dut.publish_strides[i] == queued->stride[i],"actual publish stride drift");
        }
        if (pub) {
            check(!dut.publish_ready,"publisher reopened before genuine matched P32 and held public receipt");
            if (queued) ++total.queued_fence;
        }
    }

    bool observe_control() {
        observe_pub_cmd();
        if (fetch_held) check(dut.fetch_rsp_valid,"actual held P32 receipt withdrew");
        if (publisher_held) check(dut.publish_rsp_valid,"actual held final publisher receipt withdrew");
        fetch_held = dut.fetch_rsp_valid && !dut.fetch_rsp_ready;
        publisher_held = dut.publish_rsp_valid && !dut.publish_rsp_ready;
        if (!active) {
            check(!dut.src_valid && !dut.guard_req_valid && !dut.expect_valid && !dut.ingress_valid &&
                  !dut.bank_valid && !dut.commit_valid && !dut.done_valid && !dut.retire_valid &&
                  !dut.cta_valid && !dut.agg_valid,"payload/stock/CTA work escaped actual validated P32 child admission");
        }
        if (dut.fetch_valid) {
            check(pub && pub->fetches() && !fetched && clean == 2 && wr_retired == 2 && !debt &&
                  dut.fetch_tag == pub->tag && dut.fetch_desc_addr == pub->desc &&
                  dut.fetch_desc_window_base == pub->desc && dut.fetch_desc_window_end == pub->desc+128 &&
                  dut.fetch_payload_window_base == payload_begin && dut.fetch_payload_window_end == payload_end &&
                  dut.fetch_lmem_base == pub->destination && !dut.fetch_lmem_window_base &&
                  dut.fetch_lmem_window_end == pub->lmem_end && dut.fetch_cta_mask == selected,
                  "P32 fetch offered before both actual encoded WRITE acknowledgments or lost trusted context");
            if (dut.fetch_ready) { fetched = true; ++total.fetch_launch; }
        }
        if (dut.dxa_cmd_valid) {
            check(pub && !active && pub->success() && fetched && !got_child &&
                  meta_issued == 2 && meta_retired == 2 && !debt,
                  "invalid or incomplete true stored descriptor offered a real CTA command");
            check(dut.dxa_cmd_tag == pub->tag && dut.dxa_cmd_rank == pub->rank &&
                  dut.dxa_cmd_elem_log2 == 2 && dut.dxa_cmd_source_base == normal_src &&
                  dut.dxa_cmd_lmem_base == pub->destination && dut.dxa_cmd_shape == shape(*pub) &&
                  dut.dxa_cmd_extent == shape(*pub) && dut.dxa_cmd_cta_mask == selected &&
                  dut.dxa_cmd_expected_bytes == pub->expected &&
                  dut.dxa_cmd_origin == (pub->mode == SignedReuse ? 0x1ffu : 0u) &&
                  dut.dxa_cmd_oob_fill == (pub->mode == SignedReuse ? fill : 0u) &&
                  !dut.dxa_cmd_swizzle && !dut.dxa_cmd_im2col && !dut.dxa_cmd_batch &&
                  !dut.dxa_cmd_step && !dut.dxa_cmd_dilation && !dut.dxa_cmd_pad &&
                  !dut.dxa_cmd_decompress && !dut.dxa_cmd_codec && !dut.dxa_cmd_input_bytes,
                  "real child decoded wrong signed/origin, fill, shape, payload or trusted fields");
            for (unsigned i = 0; i < pub->stride.size(); ++i)
                check(dut.dxa_cmd_strides[i] == pub->stride[i],"actual child changed encoded stride");
        }
        const bool launch = dut.dxa_cmd_valid && dut.dxa_cmd_ready;
        check(bool(dut.launch_fire) == launch && bool(dut.engine_launch_fire) == launch,
              "actual descriptor/CTA/engine accepted edges disagreed");
        if (dut.fetch_rsp_valid) {
            check(pub && pub->fetches() && fetched && !fetch_paid && meta_issued == 2 && meta_retired == 2 &&
                  got_child == pub->success() && dut.fetch_rsp_tag == pub->tag &&
                  dut.fetch_rsp_status == (pub->mode == LateSpan ? 4 : 0) &&
                  dut.fetch_rsp_meta_beats == 2 && !dut.fetch_rsp_corrected,
                  "actual P32 receipt changed typed late source validation or true child handoff");
            if (dut.fetch_rsp_ready) {
                check(dut.fetch_rsp_allow,"test gate fabricated payment on closed P32 receipt");
                fetch_paid = true; ++total.fetch_result;
            } else {
                ++total.fetch_hold;
                check(!dut.publish_rsp_valid && !dut.write_req_valid,
                      "held real P32 receipt was skipped by public completion or new write offer");
            }
        }
        if (dut.publish_rsp_valid) {
            check(pub && wr_issued == pub->writes() && wr_retired == pub->writes() &&
                  clean*64 == pub->commit_bytes() && fetched == pub->fetches() &&
                  fetch_paid == pub->fetches() && got_child == pub->success() &&
                  dut.publish_rsp_tag == pub->tag && dut.publish_rsp_status == pub->rsp_status &&
                  dut.publish_rsp_committed_bytes == pub->commit_bytes() &&
                  bool(dut.publish_rsp_fetch_valid) == pub->fetches() &&
                  dut.publish_rsp_fetch_status == (pub->mode == LateSpan ? 4 : 0) &&
                  dut.publish_rsp_fetch_meta_beats == (pub->fetches() ? 2 : 0) && !dut.publish_rsp_fetch_corrected,
                  "held publisher outcome miscredited real prefix/actual P32 result or changed tag/typed status");
            if (dut.publish_rsp_ready) {
                ++total.pub_result;
                total.accepted += unsigned(pub->success());
                total.bad_context += unsigned(pub->mode == Overlap);
                total.write_error += unsigned(pub->mode == UpperWriteError);
                total.fetch_rejected += unsigned(pub->mode == LateSpan);
            } else ++total.pub_hold;
        }
        return launch;
    }
    Media& slot(unsigned beat) {
        for (unsigned i = 0; i < cases.size(); ++i)
            if (cases[i].wire && beat >= cases[i].desc/64 && beat < cases[i].desc/64+2)
                return store[i][beat-cases[i].desc/64];
        check(false,"actual metadata port addressed no dedicated nonoverlapping slot");
        throw std::runtime_error("unowned descriptor slot");
    }
    Whole expected_half(const Case& c, unsigned ordinal) const {
        Whole out{};
        for (unsigned i = 0; i < out.size(); ++i) out[i] = (*c.wire)[64*ordinal+i];
        return out;
    }
    Whole payload_word(unsigned beat) const {
        Whole out{};
        for (unsigned i = 0; i < out.size(); ++i) out[i] = source_byte(beat*64+i);
        return out;
    }
    template<class Wide>
    void checked_full(const Wide& d, const Whole& bytes, const char* why) {
        for (unsigned w = 0; w < 16; ++w) {
            Word expected = 0;
            for (unsigned b = 0; b < 4; ++b) expected |= Word(bytes[w*4+b])<<(8*b);
            check(d[w] == expected,why);
        }
    }
    void observe_paths() {
        check(bool(dut.service_read_pending) == (progress.guard_reads != progress.guard_returns),
              "unchanged payload service lost true accepted raw guard debt");
        if (dut.src_rsp_valid) {
            const unsigned i = progress.source_returns;
            check(active && i < progress.source && i < active->source.size() && progress.guard_returns > 0 &&
                  active->beats[progress.guard_returns-1].source == i &&
                  (progress.guard_returns == active->beats.size() || active->beats[progress.guard_returns].source != i),
                  "byte result bypassed true payload guard completions/split");
            const auto s = active->source[i];
            Word word = 0;
            for (unsigned b = 0; b < (1u<<s.size_log2); ++b) word |= Word(source_byte(s.address+b))<<(8*b);
            check(!dut.src_rsp_error && !dut.src_rsp_corrected && dut.src_rsp_data == word,
                  "actual DXA byte stream changed independent payload bytes");
            if (dut.src_rsp_ready) { ++progress.source_returns; ++total.src_responses; }
        }

        const unsigned responses = unsigned(dut.write_rsp_valid)+unsigned(dut.meta_rsp_valid)+unsigned(dut.guard_rsp_valid);
        if (responses) {
            const unsigned port = dut.write_rsp_valid ? write_port : dut.meta_rsp_valid ? meta_port : payload_port;
            check(responses == 1 && debt && debt->port == port && debt->returned,
                  "p0/p1/p2 logical return escaped matching actual native and PHY debt");
            const auto& q = *debt;
            if (port == write_port) {
                check(pub && wr_retired == q.ordinal && dut.write_rsp_op == 1 &&
                      dut.write_rsp_tag == q.tag && bool(dut.write_rsp_error) == q.error && !dut.write_rsp_corrected,
                      "real p0 result lost original op/token or actual matched PHY error");
                checked_full(dut.write_rsp_data,Whole{},"full-strobe guard WRITE terminal was not zero");
                if (dut.write_rsp_ready) {
                    ++wr_retired; ++total.write_ret;
                    if (!q.error) { ++clean; ++total.clean_write; }
                    debt.reset();
                }
            } else if (port == meta_port) {
                check(pub && fetched && meta_retired == q.ordinal && !q.error && dut.meta_rsp_op == 0 &&
                      dut.meta_rsp_tag == q.tag && !dut.meta_rsp_error && !dut.meta_rsp_corrected,
                      "real p1 metadata guard return changed accepted identity or clean media");
                checked_full(dut.meta_rsp_data,q.bytes,"P32 metadata was not the stored full encoded descriptor beat");
                if (dut.meta_rsp_ready) { ++meta_retired; ++total.meta_ret; debt.reset(); }
            } else {
                check(active && !q.error && dut.guard_rsp_op == 0 && !dut.guard_rsp_write &&
                      dut.guard_rsp_tag == read_tag && !dut.guard_rsp_error && !dut.guard_rsp_corrected &&
                      progress.guard_returns == q.ordinal,"actual p2 guard return changed byte/port ownership");
                checked_full(dut.guard_rsp_data,q.bytes,"raw DXA payload differed from independently seeded memory");
                if (dut.guard_rsp_ready) { ++progress.guard_returns; ++total.guard_returns; debt.reset(); }
            }
        }

        const unsigned requests = unsigned(dut.write_req_valid)+unsigned(dut.meta_req_valid)+unsigned(dut.guard_req_valid);
        if (requests) {
            check(requests == 1 && !debt,"another guard offer bypassed existing real guard/native debt");
            if (dut.write_req_valid) {
                check(pub && pub->wire && wr_issued < pub->writes() && wr_issued == wr_retired &&
                      clean == wr_issued && dut.write_req_op == 1 && dut.write_req_beat == pub->desc/64+wr_issued &&
                      dut.write_req_tag == total.write_req && dut.write_req_strobe == UINT64_MAX,
                      "bad context or unacknowledged lower WRITE permitted real upper/p0 guard offer");
                const auto want = expected_half(*pub,wr_issued);
                checked_full(dut.write_req_data,want,"typed publisher emitted wrong canonical LE record or strobe on p0");
                if (dut.write_req_ready) {
                    debt = Debt{write_port,wr_issued,dut.write_req_beat,dut.write_req_tag,
                                pub->mode == UpperWriteError && wr_issued == 1};
                    debt->bytes = want;
                    ++wr_issued; ++total.write_req;
                }
            } else if (dut.meta_req_valid) {
                check(pub && pub->fetches() && fetched && wr_retired == 2 && clean == 2 &&
                      meta_issued < 2 && meta_retired == meta_issued &&
                      dut.meta_req_beat == pub->desc/64+meta_issued && dut.meta_req_tag == total.meta_req &&
                      !dut.meta_req_op && !dut.meta_req_strobe,"P32 real metadata READ lacked both genuine p0 WRITE ACKs");
                checked_full(dut.meta_req_data,Whole{},"P32 READ offered unexpected WDATA");
                if (dut.meta_req_ready) {
                    debt = Debt{meta_port,meta_issued,dut.meta_req_beat,dut.meta_req_tag,false};
                    debt->bytes = expected_half(*pub,meta_issued);
                    ++meta_issued; ++total.meta_req;
                }
            } else {
                const unsigned i = progress.guard_reads;
                check(active && progress.arms == 1 && i < active->beats.size() &&
                      active->beats[i].source < progress.source && dut.guard_req_beat == active->beats[i].number &&
                      dut.guard_req_tag == read_tag && !dut.guard_req_op && !dut.guard_req_strobe,
                      "actual p2 READ lost accepted byte element or exact aligned source beat");
                checked_full(dut.guard_req_data,Whole{},"p2 READ carried unexpected WDATA");
                if (dut.guard_req_ready) {
                    debt = Debt{payload_port,i,dut.guard_req_beat,dut.guard_req_tag,false};
                    debt->bytes = payload_word(debt->beat);
                    ++progress.guard_reads; ++total.guard_reads;
                }
            }
        }
        if (dut.src_valid) {
            const unsigned i = progress.source;
            check(active && progress.arms == 1 && i < active->source.size() &&
                  dut.src_addr == active->source[i].address && dut.src_size == active->source[i].size_log2,
                  "postlaunch DXA source request was wrong or speculative");
            if (dut.src_ready) { ++progress.source; ++total.src_requests; }
        }
    }
    void observe_native() {
        if (dut.native_rsp_valid) {
            check(debt && debt->native && debt->paid && !debt->returned &&
                  bool(dut.native_rsp_write) == (debt->port == write_port) && dut.native_rsp_tag == debt->native_tag &&
                  bool(dut.native_rsp_error) == debt->error && !dut.native_rsp_corrected,
                  "native return lost genuine matched PHY token, direction or media error");
            checked_full(dut.native_rsp_data,debt->port == write_port ? Whole{} : debt->bytes,
                         "true native read data or full-strobe write ACK did not match exact owned beat");
            if (dut.native_rsp_ready) { debt->returned = true; ++total.native_ret; }
        }
        if (dut.native_req_valid) {
            check(debt && !debt->native && dut.native_req_beat == debt->beat &&
                  bool(dut.native_req_write) == (debt->port == write_port),
                  "native offer lacked exact port request or inserted an unauthorized p0 RMW READ");
            checked_full(dut.native_req_data,debt->port == write_port ? debt->bytes : Whole{},
                         "native write payload or canonical read data mismatch");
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
            if (!phy[ch] && (cycles+2*ch)%5 != 1) dut.phy_cmd_ready |= bit;
            if (!phy[ch] || !phy[ch]->due || phy[ch]->due > cycles) continue;
            dut.phy_cpl_valid |= bit;
            if (debt->error) dut.phy_cpl_error |= bit;
            dut.phy_cpl_token[ch] = phy[ch]->token;
            for (unsigned i = 0; i < phy[ch]->code.size(); ++i)
                dut.phy_cpl_rcode[ch][i] = debt->port == write_port ? 0u : phy[ch]->code[i];
        }
    }
    void observe_phy() {
        if (upper_held()) {
            check(!dut.fetch_valid && !dut.publish_rsp_valid && !dut.meta_req_valid && !debt->paid && clean == 1,
                  "P32/publication escaped actual held second full-strobe PHY WRITE token");
            if (debt->error) ++total.upper_error_hold;
            else ++total.upper_hold;
        }
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u<<ch;
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                check(debt && phy[ch] && debt->issued && !debt->paid && (debt->beat&1u) == ch &&
                      dut.phy_cpl_token[ch] == phy[ch]->token && bool(dut.phy_cpl_error&bit) == debt->error,
                      "actual modeled PHY completion did not match an accepted original WRITE/READ token");
                debt->paid = true;
                if (debt->port == write_port && !debt->error) {
                    auto& m = slot(debt->beat);
                    // Model persistence only on accepted genuine clean ACK.
                    // Later p1 READ will use this received encoded command.
                    m.code = phy[ch]->code;
                    m.bytes = debt->bytes;
                    m.written = true;
                    ++total.model_commits;
                }
                if (debt->port == payload_port) ++progress.phy_returns;
                ++total.phy_returns; total.phy_errors += unsigned(debt->error);
                phy[ch].reset();
            }
            if (!(dut.phy_cmd_valid & bit)) continue;
            const unsigned op = dut.phy_cmd_op[ch], bank = dut.phy_cmd_bank[ch], row = dut.phy_cmd_row[ch];
            if (op == 0 || op == 1 || op == 4) {
                if (dut.phy_cmd_ready & bit) {
                    auto& open = opened[ch][bank];
                    if (op == 0) { check(!open,"actual ACT over physically open row"); open = row; }
                    else if (op == 1) { check(open.has_value(),"actual PRE without row activation"); open.reset(); }
                    else check(!open,"REF over activated bank");
                }
                continue;
            }
            const unsigned beat = (((row*8+bank)*64+dut.phy_cmd_col[ch])*2)+ch;
            check((op == 2 || op == 3) && debt && debt->native && !debt->issued && debt->beat == beat &&
                  (op == 3) == (debt->port == write_port) && opened[ch][bank] == row,
                  "actual CAS direction/address lacked tagged eligible p0, p1 or p2 operation");
            HbmCode wire{};
            if (debt->port == write_port) {
                for (unsigned w = 0; w < wire.size(); ++w) wire[w] = dut.phy_cmd_wcode[ch][w];
                check(wire == encode(debt->bytes),"full SECDED physical descriptor WRITE changed literal LE bytes");
            } else if (debt->port == meta_port) {
                const auto& m = slot(debt->beat);
                check(m.written && m.bytes == debt->bytes && m.code == encode(debt->bytes),
                      "p1 physical READ failed to originate in actually acknowledged p0 encoded backing");
                wire = m.code;
            } else {
                wire = encode(debt->bytes);
            }
            if (!(dut.phy_cmd_ready&bit)) continue;
            check(!phy[ch],"one channel overwrote outstanding modeled PHY token");
            const bool upper = debt->port == write_port && debt->ordinal == 1 &&
                               (pub->mode == Good || pub->mode == UpperWriteError);
            phy[ch] = Token{upper ? 0u : cycles+4+(debt->ordinal%3),dut.phy_cmd_token[ch],wire};
            debt->issued = true;
            if (debt->port == write_port) ++total.phy_writes;
            else {
                ++total.phy_reads;
                if (debt->port == meta_port) ++total.meta_backing_reads;
                if (debt->port == payload_port) ++progress.phy_reads;
            }
            ++total.phy_channels[ch];
        }
    }
    LsuSample tick() {
        check(cycles < max_cycles,"fixed descriptor publish/watchdog expired");
        dut.clk = 0; drive_phy(); dut.eval();
        check(!dut.publish_protocol_fault && !dut.fetch_protocol_fault && !dut.service_read_poison &&
              !dut.guard_protocol_fault && !dut.service_guard_protocol_fault && !dut.receiver_protocol_fault &&
              !dut.dispatch_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue && !dut.hbm_corrected_pulse,
              "ordinary publisher error/typed FETCH rejection unexpectedly raised protocol faults");
        const bool admit = dut.publish_valid && dut.publish_ready;
        const bool finish = dut.publish_rsp_valid && dut.publish_rsp_ready;
        const bool launch = observe_control();
        observe_cta_and_aggregate(); observe_terminal(); observe_lmem();
        observe_paths(); observe_native(); observe_phy();

        LsuSample sample{unsigned(dut.lsu_valid&dut.lsu_ready), unsigned(dut.lsu_rsp_valid&dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < ctas; ++q)
            if (sample.replied & (1u<<q)) {
                check(sample.replied == (1u<<q),"parallel unexpected stock LSU result");
                sample.tag = dut.lsu_rsp_tag[q]; sample.mask = dut.lsu_rsp_mask[q];
                sample.data = unpack_row(dut.lsu_rsp_data[q]);
            }
        dut.clk = 1; dut.eval(); ++cycles;
        if (active && progress.agg) active = nullptr;
        if (launch) {
            check(pub && !active && !got_child,"actual child acceptance replaced another CTA job");
            active = pub; got_child = true; progress = {};
            ++total.launches;
        }
        if (finish) pub = nullptr;
        if (admit) {
            check(queued && !pub && !finish,"publisher refilled before prior real result transfer");
            pub = queued; queued = nullptr; dut.publish_valid = 0;
            fetched = fetch_paid = got_child = false;
            wr_issued = wr_retired = clean = meta_issued = meta_retired = 0;
            ++total.publishes;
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
        check(!pub && !queued && !active && !debt && !row_op && !phy[0] && !phy[1] &&
              total.publishes == 5 && total.pub_result == 5 && total.accepted == 2 && total.bad_context == 1 &&
              total.write_error == 1 && total.fetch_rejected == 1,
              "independently typed publisher outcomes or final real debt changed");
        check(total.upper_hold >= 14 && total.upper_error_hold >= 12 && total.fetch_hold >= 8 &&
              total.pub_hold >= 35 && total.queued_fence >= 8 && total.older_dma == 1,
              "genuine p0 ACK/P32/final receipt backpressure or old real DMA progress did not occur");
        check(total.write_req == 8 && total.write_ret == 8 && total.clean_write == 7 && total.model_commits == 7 &&
              total.fetch_launch == 3 && total.fetch_result == 3 && total.meta_req == 6 && total.meta_ret == 6 &&
              total.meta_backing_reads == 6 && total.guard_reads == 40 && total.guard_returns == 40 &&
              total.src_requests == 36 && total.src_responses == 36 &&
              total.native_req == 54 && total.native_ret == 54 && total.phy_reads == 46 &&
              total.phy_writes == 8 && total.phy_returns == 54 && total.phy_errors == 1 &&
              total.phy_channels == std::array<unsigned,2>{25,29},
              "actual fully stored descriptor/p0/p1/p2/native/PHY traffic diverged from the independent plan");
        check(total.launches == 2 && total.arms == 2 && total.done == 2 && total.retire == 2 &&
              total.cta_events == 4 && total.aggregates == 2 && total.cta_by_id == std::array<unsigned,ctas>{2,0,2} &&
              total.ingress == 74 && total.bank_writes == 74 && total.commits == 74 && total.bank_strobes == 74 &&
              total.lanes == 296 && total.actual_oob_writes == 2 && total.bank_by_cta == std::array<unsigned,ctas>{37,0,37} &&
              total.seed_stores == 384 && total.readbacks == 390 && total.held_readbacks == 6,
              "actual CTA stock units/calculated signed-origin fills or protected sentinels disagreed");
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
        std::cerr << "test_dxa_v2_guarded_descriptor_publish: " << e.what() << '\n';
        return 1;
    }
}
