// SPDX-License-Identifier: Apache-2.0
// Optional resident-dirty drain over the actual local coherent-slice stack.
// Reuses the P118 driver mechanics (Git 802b78bde54b78bf87fcfc8d1b7a003620aeac06)
// for stocks, packed transports, and the independent RS oracle; this workload
// exercises only the new same-address resident path. No typed response or SRAM
// handshake is simulated: only original requesters and the external PHY peer.
#include "Vtb_p2_typed_coherent_rs_resident_drain_top.h"
#include "p2_golden_ref.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using Byte = uint8_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
using Wide = uint64_t;
#include "p102_rs_codeword_ref.hpp"

constexpr unsigned Slices = 2, Lanes = 4, Hold = 8;
constexpr unsigned Never = std::numeric_limits<unsigned>::max();
constexpr Wide A = 0x2000, B = 0x2200, F = 0x2080;
constexpr Wide Full = std::numeric_limits<Wide>::max();
constexpr unsigned Way = 2, Part = 1, Writer = 1, Reader = 0;
constexpr unsigned ProfileRS = 1, PayCommitted = 0, PayBackingError = 2;
constexpr unsigned MemAct = 0, MemPre = 1, MemRead = 2, MemWrite = 3, MemRef = 4;
enum Op : unsigned { GetS = 1, GetM = 2, PutM = 7 };
enum Status : unsigned { Hit = 0, Filled = 1, DirtyResident = 2, ReadCleaned = 14, DrainFailed = 15 };
enum Dir : unsigned { I = 0, S = 1, M = 4, IS_D = 5, IM_D = 9, SM_AD = 10, MI_A = 14 };
enum Reason : unsigned { Okay = 0, NeedsRecall = 4, StorageError = 5, DirtyRead = 6 };
enum Leaf : unsigned { LeafRead = 0, LeafInstall = 1, LeafWrite = 2, LeafDrain = 3 };
constexpr unsigned DataS = 1, DataM = 4, WriteAck = 11, Nack = 6;

constexpr bool bit(Wide n, unsigned pos) { return ((n >> pos) & 1u) != 0; }
constexpr unsigned home(Wide a) {
    const Wide g = a >> 8;
    return (g ^ (g >> 4) ^ (g >> 9)) & 1u;
}
constexpr unsigned stripe(Wide a) { return (a >> 6) & 3u; }
constexpr unsigned row_set(Wide a) { return (a >> 7) & 3u; }
constexpr Wide physical(unsigned lane, unsigned bank, unsigned row, unsigned col) {
    return ((Wide(row) * 8 + bank) * 64 + col) * 256 + 64 * lane;
}
static_assert(home(A) == 0 && home(B) == 0 && home(F) == 0);
static_assert(row_set(A) == 0 && row_set(B) == 0 && row_set(F) == 1);
static_assert(stripe(A) == 0 && stripe(B) == 0 && stripe(F) == 2);
constexpr unsigned sf_set(Wide a) { return (a >> 7) & 7; }
static_assert(sf_set(A) == 0 && sf_set(B) == 4 && sf_set(F) == 1);

const Beat a0 = pattern(0x17), a1 = pattern(0xaa);

Code encode_sram(const Beat& data) {
    Code c{};
    for (unsigned w = 0; w < 8; ++w) {
        Wide x = 0;
        for (unsigned i = 0; i < 8; ++i) {
            const Byte b = data[8 * w + i];
            c[9 * w + i] = b;
            x |= Wide(b) << (8 * i);
        }
        c[9 * w + 8] = p2_ref::hsiao_parity(x);
    }
    return c;
}

template <size_t N, class V> unsigned field(const V& value, unsigned off, unsigned width) {
    std::array<uint32_t, N> words{};
    for (unsigned i = 0; i < N; ++i)
        words[i] = value[i];
    return unsigned(p2_ref::wide_get_bits(words.data(), N, off, width));
}
template <size_t N, class V> Wide wide_field(const V& value, unsigned off, unsigned width) {
    std::array<uint32_t, N> words{};
    for (unsigned i = 0; i < N; ++i)
        words[i] = value[i];
    return p2_ref::wide_get_bits(words.data(), N, off, width);
}
template <size_t N, class V> Beat data_field(const V& value, unsigned off) {
    std::array<uint32_t, N> words{};
    for (unsigned i = 0; i < N; ++i)
        words[i] = value[i];
    Beat out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = Byte(p2_ref::wide_get_bits(words.data(), N, off + i * 8, 8));
    return out;
}

struct Record {
    bool valid, write, poison;
    unsigned id, partition;
    Wide addr, strobe;
    Beat data;
    bool operator==(const Record& b) const {
        return valid == b.valid && write == b.write && poison == b.poison && id == b.id
            && partition == b.partition && addr == b.addr && strobe == b.strobe && data == b.data;
    }
};
template <class V> Record request(const V& v) {
    return Record{bool(field<20>(v, 637, 1)), bool(field<20>(v, 636, 1)), bool(field<20>(v, 0, 1)),
        field<20>(v, 628, 8), field<20>(v, 1, 3), wide_field<20>(v, 580, 48),
        wide_field<20>(v, 4, 64), data_field<20>(v, 68)};
}

struct Reply {
    bool valid, error, poison;
    unsigned id;
    Wide addr;
    Beat data;
    bool operator==(const Reply& b) const {
        return valid == b.valid && error == b.error && poison == b.poison && id == b.id
            && addr == b.addr && data == b.data;
    }
};
template <class V> Reply reply(const V& v) {
    return Reply{bool(field<18>(v, 570, 1)), bool(field<18>(v, 1, 1)), bool(field<18>(v, 0, 1)),
        field<18>(v, 562, 8), wide_field<18>(v, 514, 48), data_field<18>(v, 2)};
}

template <size_t N, typename V>
std::array<uint32_t, N> words(const V& v) {
    std::array<uint32_t, N> r{};
    for (unsigned i = 0; i < N; ++i)
        r[i] = v[i];
    return r;
}
template <size_t N, typename W>
void put_words(W& w, const std::array<uint32_t, N>& arr) {
    for (unsigned i = 0; i < N; ++i)
        w[i] = arr[i];
}
p2_ref::Sector512 sector(const Beat& d) {
    p2_ref::Sector512 w{};
    for (unsigned i = 0; i < 64; ++i)
        w[i / 8] |= Wide(d[i]) << (8 * (i % 8));
    return w;
}
Beat data(const p2_ref::Sector512& w) {
    Beat d{};
    for (unsigned i = 0; i < 64; ++i)
        d[i] = Byte(w[i / 8] >> (8 * (i % 8)));
    return d;
}

struct DirEntry {
    Wide tag = 0;
    unsigned state = I, owner = 0, sharers = 0, rrpv = 0;
    bool valid = false, dirty = false, tracked = false, poison = false;
    bool operator==(const DirEntry& b) const {
        return tag == b.tag && state == b.state && owner == b.owner && sharers == b.sharers
            && rrpv == b.rrpv && valid == b.valid && dirty == b.dirty && tracked == b.tracked && poison == b.poison;
    }
    bool same_authority(const DirEntry& b) const {
        return tag == b.tag && state == b.state && owner == b.owner && sharers == b.sharers
            && valid == b.valid && dirty == b.dirty && tracked == b.tracked && poison == b.poison;
    }
    Wide payload() const {
        return (tag << 23) | (Wide(owner) << 18) | (Wide(sharers) << 2)
            | (Wide(dirty) << 1) | Wide(tracked);
    }
};
template <class V> DirEntry directory(const V& v) {
    return DirEntry{wide_field<3>(v, 26, 41), field<3>(v, 67, 5), field<3>(v, 21, 5),
                    field<3>(v, 5, 16), field<3>(v, 1, 2), bool(field<3>(v, 72, 1)),
                    bool(field<3>(v, 4, 1)), bool(field<3>(v, 3, 1)), bool(field<3>(v, 0, 1))};
}
struct Slot {
    Wide key;
    unsigned id, state;
    bool valid;
};
Slot decode_slot(Wide x) {
    return Slot{(x >> 13) & ((Wide(1) << 41) - 1), unsigned((x >> 5) & 255), unsigned(x & 31), bit(x, 54)};
}

struct Meta {
    Wide tag = 0;
    unsigned part = 0, valid = 0, dirty = 0, parity = 0;
    bool operator==(const Meta& b) const {
        return tag == b.tag && part == b.part && valid == b.valid && dirty == b.dirty && parity == b.parity;
    }
};
Meta entry(Wide addr, unsigned dirty = 0) {
    const Wide tag = addr >> 9;
    Wide bits = (tag << 7) | (Part << 4) | (1u << 2) | dirty;
    unsigned parity = 0;
    for (unsigned i = 0; bits; bits >>= 1, ++i)
        parity ^= unsigned(bits & 1u) << (i & 1u);
    return Meta{tag, Part, 1, dirty, parity};
}
unsigned site(Wide address) { return address == A ? 0u : address == B ? 1u : 2u; }

enum Stage : unsigned { Owner, BackReq, FgReq, Cas, PhyPay, FgPay, BackPay, TypedPay, Stages };
struct Transport {
    Wide addr;
    unsigned part = Part;
    bool write, error, release;
    Beat data;
    std::array<unsigned, Stages> time;
    bool seen(Stage s) const { return time[s] != Never; }
    bool prior(Stage s, unsigned cycle) const { return seen(s) && time[s] < cycle; }
};
Transport memory(Wide addr, bool wr, const Beat& data, bool err = false, bool hold = false) {
    Transport t{addr, Part, wr, err, !hold, data, {}};
    t.time.fill(Never);
    return t;
}
struct BankOp { bool write; Beat data; };
struct Test {
    Wide addr;
    unsigned id, op, src, pre, interim, final, reason, result, grant;
    std::optional<unsigned> storage, child_status;
    Beat payload, wanted;
    std::optional<Transport> memory;
    std::optional<BankOp> bank;
    bool drain_authorized = false;
};
struct Live {
    explicit Live(Test t) : test(std::move(t)) {}
    Test test;
    unsigned intake = Never, order_issue = Never, eval = Never, alloc = Never, retire = Never;
    unsigned storage_cmd = Never, storage_rsp = Never, child_rsp = Never;
    unsigned transient = Never, final_update = Never, public_pay = Never;
    unsigned leaf_cmds = 0, last_leaf = Never;
    unsigned bank_req = Never, bank_ack = Never, dir_way = Never, order_slot = Never, order_state = Never;
    DirEntry prior{};
    std::optional<std::array<uint32_t, 19>> held_public;
};
struct Flight {
    unsigned token, due;
    Code snapshot;
};
struct Count {
    unsigned cycles = 0, checks = 0, formats = 0, request = 0, result = 0, result_hold = 0;
    unsigned order_issue = 0, order_alloc = 0, order_retire = 0, sf_eval = 0, sf_hit = 0;
    unsigned dir_transient = 0, dir_commit = 0, ownerless_cancel = 0, dir_invalid = 0;
    unsigned storage_cmd = 0, storage_rsp = 0, resident_putm = 0;
    unsigned drain_authorized = 0, leaf_cmds = 0, leaf_drain = 0, leaf_install = 0, leaf_write = 0;
    unsigned resident_write = 0, resident_cleanup = 0;
    unsigned bank_read = 0, bank_write = 0, bank_ack = 0, owner = 0, back = 0, foreground = 0;
    unsigned phy_read = 0, phy_write = 0, phy_pay = 0, typed_rd = 0, typed_wr = 0;
    unsigned phy_write_error = 0, held_wr = 0;
    unsigned hold_active_dir = 0, recall_denied = 0, dirty_getm_denied = 0, warm_hit = 0;
    unsigned refresh_mask = 0;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx) : d_(&ctx) {
        d_.clk = 0; d_.reset = 1;
        d_.rsp_out_ready = 0;
        d_.media_format_valid = d_.media_format = 0;
        d_.phy_cmd_ready = 0xf;
        put_words(d_.req_in[0], std::array<uint32_t, 21>{});
        put_words(d_.req_in[1], std::array<uint32_t, 21>{});
        Beat a{};
        for (unsigned i = 0; i < 64; ++i)
            a[i] = Byte(i);
        const auto c = encode(a);
        const std::array<Byte, 8> rs{0xa9, 0xdc, 0x83, 0xc2, 0x20, 0x87, 0x5d, 0x8b};
        need(std::equal(rs.begin(), rs.end(), c.begin() + 64), "independent RS parity reference changed");
        media_.emplace(A, encode(a0));
        for (unsigned i = 0; i < 6; ++i)
            tick();
        d_.reset = 0;
        tick();
        d_.media_format = ProfileRS;
        d_.media_format_valid = 1;
        tick();
        d_.media_format_valid = 0;
        eval();
        need(d_.media_open && !d_.media_format_fault && n_.formats == 1,
             "mounted actual P97 RS-format authority did not open normally");
    }

    void need(bool pass, const char* why) {
        ++n_.checks;
        if (!pass)
            throw std::runtime_error(std::string(phase_) + " c" + std::to_string(n_.cycles) + ": " + why);
    }
    void phase(const char* p) { phase_ = p; }
    void begin(Test t);
    void take(unsigned hold = 0);
    void run(Test t, unsigned hold = 0) { begin(std::move(t)); take(hold); }
    void physical_hold();
    void allow_physical();
    void check_media(Wide addr, const Beat& value);
    void check_dir(Wide addr, unsigned state, unsigned owner, unsigned sharer);
    void check_cache(Wide addr, const Beat& value, unsigned dirty = 0);
    void cover(unsigned flags) { coverage_ |= flags; }
    void final(const char* mode, unsigned mask, bool error);
    const Count& counts() const { return n_; }

private:
    void eval() { d_.eval(); }
    void tick();
    void decode_front();
    void decode_directory();
    void decode_storage();
    void decode_bank();
    void decode_transport();
    void phy_sample();
    void drive_completions();
    void observe();
    void order_snapshot();
    void check_stored(unsigned site_index, unsigned way, const DirEntry& entry);
    void mark(Transport& t, Stage next, std::optional<Stage> prev);
    Transport& trans();
    unsigned raw_dir_way(unsigned s, Wide tag) const;
    bool physical_owed() const;
    template<class Test> void wait(Test ready, const char* why) {
        for (unsigned i = 0; i < 900 && !ready(); ++i)
            tick();
        need(ready(), why);
    }
    std::array<uint32_t, 21> request_bits(const Test& t) const;

    Vtb_p2_typed_coherent_rs_resident_drain_top d_;
    Count n_{};
    const char* phase_ = "reset";
    unsigned coverage_ = 0;
    std::optional<Live> cur_;
    std::array<std::array<DirEntry, 4>, 3> directories_{};
    std::array<std::array<bool, 4>, 3> dir_written_{};
    std::array<Code, 2> raw_cache_{};
    Meta cache_meta_{};
    std::optional<BankOp> waiting_bank_;
    std::optional<Flight> flight_;
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> active_rows_{};
    std::map<Wide, Code> media_;
    bool expect_park_ = false, expect_pin_ = false;
};
std::array<uint32_t, 21> Bench::request_bits(const Test& t) const {
    p2_ref::CohReq r;
    r.valid = true;
    r.txn_id = uint8_t(t.id);
    r.src_node = uint8_t(t.src);
    r.op = static_cast<p2_ref::CohReqOp>(t.op);
    r.addr = t.addr;
    r.sector_mask = 1;
    r.wdata = sector(t.payload);
    r.mig_part_id = Part;
    std::array<uint32_t, 21> out{};
    p2_ref::pack_coh_req(out.data(), out.size(), 0, r);
    return out;
}

void Bench::check_stored(unsigned s, unsigned w, const DirEntry& e) {
    need(bool(d_.dir_site_valid[s][w]) == (e.valid && e.state != I)
         && d_.dir_site_state[s][w] == (e.valid ? e.state : unsigned(I))
         && bool(d_.dir_site_poison[s][w]) == e.poison,
         "real directory valid, state or poison differs from accepted way update");
    if (dir_written_[s][w]) {
        const auto& cw = d_.dir_site_codeword[s][w];
        const Wide payload = wide_field<3>(cw, 0, 64);
        need(payload == e.payload() && field<3>(cw, 64, 8) == p2_ref::hsiao_parity(payload),
             "actual selected directory SRAM payload/parity did not contain exact accepted authority");
    }
}

void Bench::order_snapshot() {
    unsigned present = 0;
    for (unsigned s = 0; s < Slices; ++s) {
        for (unsigned w = 0; w < 2; ++w) {
            const auto a = decode_slot(d_.ord_active[s][w]);
            if (!a.valid)
                continue;
            ++present;
            need(s == 0 && cur_ && cur_->alloc < n_.cycles && !(cur_->retire < n_.cycles)
                 && a.key == (cur_->test.addr >> 7) && a.id == cur_->test.id && a.state == cur_->order_state,
                 "real active order table contains an unowned/wrong original line+ID");
            if (cur_->order_slot == Never)
                cur_->order_slot = w;
            else
                need(cur_->order_slot == w, "owned real active table entry moved to a different row");
        }
    }
    const bool expect = cur_ && cur_->alloc < n_.cycles && !(cur_->retire < n_.cycles);
    need(present == unsigned(expect), "real order table changed before issue of exact original retirement");
}

void Bench::observe() {
    order_snapshot();
    for (unsigned s = 0; s < 3; ++s)
        for (unsigned w = 0; w < 4; ++w)
            check_stored(s, w, directories_[s][w]);
    for (unsigned s = 0; s < 2; ++s)
        need(unpack<72>(d_.raw_codeword[0][s]) == raw_cache_[s]
             && unpack<72>(d_.raw_codeword[1][s]) == Code{},
             "real paired cache SRAM row changed without its exact bank operation");
    const auto actual = Meta{d_.meta_tag[0], d_.meta_partition[0], d_.meta_valid[0],
                             d_.meta_dirty[0], d_.meta_parity[0]};
    need(actual == cache_meta_ && !d_.meta_valid[1] && !d_.meta_dirty[1],
         "actual stock SRAM metadata changed outside its real bank write or paid resident cleanup");
    need(bool(d_.resident_drain_pinned & 1) == expect_pin_ && !(d_.resident_drain_pinned & 2),
         "actual resident pin disappeared or appeared without the exact lower drain owner");
    need(bool(d_.slice_parked & 1) == expect_park_ && !(d_.slice_parked & 2),
         "modeled WRITE failure was not distinguished from an unexpected or wider park");
}

void Bench::decode_front() {
    const auto hi = words<19>(d_.rsp_out[1]);
    need(!p2_ref::unpack_coh_rsp(hi.data(), hi.size(), 0).valid && !(d_.rsp_storage_valid & 2),
         "unexercised peer emitted unrelated coherent output");
    const auto out = words<19>(d_.rsp_out[0]);
    const auto rsp = p2_ref::unpack_coh_rsp(out.data(), out.size(), 0);
    if (cur_ && cur_->held_public)
        need(rsp.valid && out == *cur_->held_public, "held exact original coherent terminal changed or withdrew");
    const auto offered = words<21>(d_.req_in[0]);
    if (p2_ref::unpack_coh_req(offered.data(), offered.size(), 0).valid && (d_.req_ready & 1)) {
        need(cur_ && cur_->intake == Never && offered == request_bits(cur_->test),
             "actual original slice intake changed or duplicated the offered request");
        cur_->intake = n_.cycles;
        ++n_.request;
    }
    if (!rsp.valid)
        return;
    need(cur_ && cur_->intake < n_.cycles && cur_->eval < n_.cycles
         && cur_->order_slot != Never && cur_->retire == Never && cur_->public_pay == Never,
         "coherent output had no exact actual dequeued/evaluated and still-owned prior transaction");
    auto& c = *cur_;
    const auto& t = c.test;
    const bool store = t.storage.has_value();
    need(!store || (c.storage_rsp < n_.cycles && c.final_update < n_.cycles),
         "coherent published result preceded actual typed take or accepted final directory update");
    need(store || (c.storage_cmd == Never && c.final_update == Never && c.transient == Never),
         "preflight/recall denial entered typed storage or modified directory authority");
    need(rsp.txn_id == t.id && rsp.dst_node == t.src && rsp.src_node == 0
         && unsigned(rsp.rsp_op) == t.result && unsigned(rsp.grant_state) == t.grant
         && rsp.addr == t.addr && rsp.sector_mask == 1 && data(rsp.data) == t.wanted
         && !rsp.poison && !rsp.ecc_ce && !rsp.ecc_ue && !rsp.dirty
         && d_.rsp_reason[0] == t.reason && bool(d_.rsp_storage_valid & 1) == store
         && d_.rsp_storage_status[0] == t.storage.value_or(0),
         "original coherence response reason, typed status, whole identity/grant/data or honest ECC flags wrong");
    if (d_.rsp_out_ready & 1) {
        c.public_pay = n_.cycles;
        c.held_public.reset();
        ++n_.result;
        if (t.reason == NeedsRecall)
            ++n_.recall_denied;
        else if (t.reason == DirtyRead)
            ++n_.dirty_getm_denied;
        else if (t.op == GetS && t.pre == S && t.storage == Hit)
            ++n_.warm_hit;
    } else {
        c.held_public = out;
        ++n_.result_hold;
    }
}

void Bench::decode_directory() {
    need(!((d_.ord_issue_valid | d_.sf_eval_valid | d_.ord_alloc_valid | d_.ord_retire_valid
            | d_.dir_commit_valid) & 2) && !d_.dir_way_wr_mask[1],
         "inactive peer exercised unintended directory/order authority");
    if ((d_.ord_issue_valid & d_.ord_issue_ready & 1) != 0) {
        need(cur_ && cur_->intake < n_.cycles && cur_->order_issue == Never
             && words<21>(d_.ord_issue_req[0]) == request_bits(cur_->test),
             "stock order queue issued unowned original or changed its packed request");
        cur_->order_issue = n_.cycles;
        ++n_.order_issue;
    }
    if ((d_.sf_eval_valid & d_.sf_eval_ready & 1) != 0) {
        need(cur_ && cur_->order_issue < n_.cycles && cur_->eval == Never,
             "snoop-filter evaluation was not preceded by original real queued issue");
        auto& c = *cur_;
        const auto& t = c.test;
        const bool hit = t.pre != I;
        const auto pre = directory(d_.sf_eval_dir_entry[0]);
        const unsigned w = hit ? d_.sf_eval_dir_way[0] : d_.sf_eval_alloc_way[0];
        need(w < 4 && bool(d_.sf_eval_dir_hit & 1) == hit
             && bool(d_.sf_eval_need_alloc & 1) == !hit && !(d_.sf_eval_need_back_inv & 1)
             && pre.valid == hit && pre.state == t.pre && pre.tag == (t.addr >> 7) && !pre.poison,
             "actual SF prior state, line, allocation/free route or no-snoop profile changed");
        const auto stored = directories_[site(t.addr)][w];
        if (hit) {
            need(stored.same_authority(pre) && pre.owner == (t.pre == M ? Writer : 0)
                 && pre.sharers == (1u << t.src) && !pre.dirty,
                 "actual directory prior live owner/share/clean authority was not the genuinely stored record");
            ++n_.sf_hit;
        } else {
            need(!stored.valid && !pre.owner && !pre.dirty && !pre.sharers,
                 "fresh transient would evict a pre-existing actual directory owner");
        }
        c.eval = n_.cycles;
        c.dir_way = w;
        c.prior = pre;
        ++n_.sf_eval;
    }
    if (d_.ord_alloc_valid & 1) {
        need(cur_ && cur_->eval <= n_.cycles && cur_->alloc == Never
             && d_.ord_alloc_addr[0] == cur_->test.addr && d_.ord_alloc_id[0] == cur_->test.id,
             "actual allocation did not retain original exact line+transaction candidate");
        cur_->alloc = n_.cycles;
        cur_->order_state = d_.ord_alloc_state[0];
        ++n_.order_alloc;
    }
    if (d_.ord_retire_valid & 1) {
        need(cur_ && cur_->public_pay < n_.cycles && cur_->order_slot != Never && cur_->retire == Never
             && d_.ord_retire_addr[0] == cur_->test.addr && d_.ord_retire_id[0] == cur_->test.id,
             "stock order retire did not follow exact held public result payment for genuine active slot");
        const auto old = decode_slot(d_.ord_active[0][cur_->order_slot]);
        need(old.valid && old.key == (cur_->test.addr >> 7) && old.id == cur_->test.id
             && old.state == cur_->order_state && !(d_.req_ready & 1),
             "mere retired pulse without the exact still-live actual stock order row");
        cur_->retire = n_.cycles;
        ++n_.order_retire;
    }

    const bool update = (d_.dir_commit_valid & d_.dir_commit_ready & 1) != 0;
    if (!update) {
        need(!d_.dir_way_wr_mask[0], "actual physical directory row wrote without accepted commit");
        return;
    }
    need(cur_ && cur_->test.storage && cur_->eval < n_.cycles && cur_->final_update == Never
         && cur_->dir_way == d_.dir_commit_way[0] && d_.dir_commit_addr[0] == cur_->test.addr
         && d_.dir_way_wr_mask[0] == (1u << cur_->dir_way),
         "actual directory update rewrote an unowned row or wrong captured physical way");
    auto& c = *cur_;
    const auto& t = c.test;
    const auto ent = directory(d_.dir_commit_entry[0]);
    const bool cancel_fresh = c.storage_rsp != Never && !c.prior.valid
        && (t.storage == DrainFailed || t.reason == DirtyRead);
    need(cancel_fresh ? ent == DirEntry{} : (ent.tag == (t.addr >> 7) && !ent.poison && ent.tracked),
         "committed physical directory row changed captured line namespace or failed canonical fresh invalidation");
    if (c.storage_rsp == Never) {
        need(t.interim != Never && c.transient == Never && ent.valid && ent.state == t.interim
             && ent.owner == c.prior.owner && ent.sharers == c.prior.sharers && ent.dirty == c.prior.dirty,
             "actual transient did not retain exact accepted prior owner's authority before storage settlement");
        c.transient = n_.cycles;
        ++n_.dir_transient;
    } else {
        need(c.storage_rsp < n_.cycles && ent.valid == (t.final != I) && ent.state == t.final
             && (t.interim == Never || c.transient < n_.cycles),
             "actual final directory authority changed before matched typed response or selected wrong state");
        if (t.final == I) {
            need(!ent.owner && !ent.sharers && ent.dirty == (t.storage == DirtyResident),
                 "resident PUTM or a canceled fresh grant left incorrect old ownership or LLC dirty marker");
            ++n_.dir_invalid;
            if (cancel_fresh)
                ++n_.ownerless_cancel;
        } else {
            need(ent.owner == (t.final == M ? t.src : 0) && ent.sharers == (1u << t.src) && !ent.dirty,
                 "genuine forced-shared or sole-sharer Modified record granted the wrong owner/share");
        }
        c.final_update = n_.cycles;
        ++n_.dir_commit;
    }
    directories_[site(t.addr)][c.dir_way] = ent;
    dir_written_[site(t.addr)][c.dir_way] = true;
}

void Bench::decode_storage() {
    need(!((d_.storage_cmd_valid | d_.storage_rsp_valid | d_.endpoint_cmd_valid | d_.endpoint_rsp_valid
            | d_.stock_leaf_cmd_valid | d_.resident_cleanup_fire | d_.commit_fire) & 2),
         "inactive peer drove unrelated typed or stock storage");
    need(!(d_.direct_offer | d_.direct_owed | d_.direct_issue | d_.direct_pay),
         "resident path borrowed unexercised exclusive direct-PUTM transport");
    if (d_.storage_cmd_valid & 1) {
        need(cur_ && cur_->test.storage && cur_->eval < n_.cycles && cur_->storage_cmd == Never,
             "active-M denial or duplicate original reached actual typed storage");
        auto& c = *cur_;
        const auto& t = c.test;
        const bool saved_no_owner = !c.prior.valid && c.prior.state == I && !c.prior.owner
            && !c.prior.sharers && !c.prior.dirty;
        const bool authorizes = t.op == GetS && saved_no_owner;
        need(t.drain_authorized == authorizes
             && bool(d_.storage_cmd_resident_drain_authorized & 1) == authorizes,
             "actual typed drain permit did not derive from captured ownerless lower GETS");
        need((t.interim == Never || c.transient < n_.cycles) && d_.storage_cmd_op[0] == t.op
             && d_.storage_cmd_id[0] == t.id && d_.storage_cmd_src_node[0] == t.src
             && !(d_.storage_cmd_src_die & 1) && d_.storage_cmd_addr[0] == t.addr
             && d_.storage_cmd_partition[0] == Part && d_.storage_cmd_sector_mask[0] == 1
             && d_.storage_cmd_repl_way[0] == Way
             && bool(d_.storage_cmd_putm_authorized & 1) == (t.op == PutM)
             && unpack<64>(d_.storage_cmd_data[0]) == t.payload,
             "actual projected front changed typed operation, owner identity or full operand");
        if (d_.storage_cmd_ready & 1) {
            c.storage_cmd = n_.cycles;
            ++n_.storage_cmd;
            n_.drain_authorized += unsigned(authorizes);
        }
    }
    if (d_.stock_leaf_cmd_valid & 1) {
        need(cur_ && cur_->test.storage && cur_->storage_cmd < n_.cycles && cur_->child_rsp == Never,
             "unowned actual stock leaf command");
        auto& c = *cur_;
        const auto& t = c.test;
        const bool install_after_read = c.leaf_cmds == 1 && t.storage == Filled && t.memory
            && t.memory->prior(TypedPay, n_.cycles);
        const unsigned first = t.op == PutM ? LeafWrite : t.drain_authorized ? LeafDrain : LeafRead;
        need((c.leaf_cmds == 0 || install_after_read)
             && d_.stock_leaf_cmd_op[0] == (install_after_read ? unsigned(LeafInstall) : first),
             "actual new leaf read/drain was mis-authorized or installed without genuine READ payment");
        if (d_.stock_leaf_cmd_ready & 1) {
            ++c.leaf_cmds;
            c.last_leaf = n_.cycles;
            ++n_.leaf_cmds;
            if (install_after_read)
                ++n_.leaf_install;
            else if (first == LeafDrain) {
                ++n_.leaf_drain;
                if (t.storage == ReadCleaned || t.storage == DrainFailed) {
                    need(t.memory && t.memory->write && cache_meta_ == entry(A, 1) && !expect_pin_,
                         "test did not actually present a lower dirty hit for its real drain owner");
                    expect_pin_ = true;
                }
            } else if (first == LeafWrite) {
                ++n_.leaf_write;
            }
        }
    }
    if ((d_.endpoint_rsp_valid & d_.endpoint_rsp_ready & 1) != 0) {
        need(cur_ && cur_->test.child_status && cur_->last_leaf < n_.cycles && cur_->child_rsp == Never
             && cur_->leaf_cmds == (cur_->test.storage == Filled ? 2u : 1u)
             && d_.endpoint_rsp_status[0] == *cur_->test.child_status,
             "actual endpoint result lost exact resident, backed fill/hit or drain/error status");
        cur_->child_rsp = n_.cycles;
    }
    if (d_.storage_rsp_valid & 1) {
        need(cur_ && cur_->test.storage && cur_->storage_cmd < n_.cycles && cur_->child_rsp < n_.cycles
             && cur_->storage_rsp == Never,
             "actual typed storage result preceded earlier real endpoint or spent duplicate debt");
        auto& c = *cur_;
        const auto& t = c.test;
        const bool dirty = t.storage == DirtyResident || t.reason == DirtyRead;
        const auto& typed_data = t.reason == DirtyRead ? a1 : t.wanted;
        need((!t.bank || c.bank_ack < n_.cycles) && (!t.memory || t.memory->prior(TypedPay, n_.cycles))
             && d_.storage_rsp_status[0] == *t.storage && d_.storage_rsp_op[0] == t.op
             && d_.storage_rsp_id[0] == t.id && d_.storage_rsp_src_node[0] == t.src
             && !(d_.storage_rsp_src_die & 1) && d_.storage_rsp_addr[0] == t.addr
             && d_.storage_rsp_partition[0] == Part && d_.storage_rsp_sector_mask[0] == 1
             && d_.storage_rsp_way[0] == Way && bool(d_.storage_rsp_dirty & 1) == dirty
             && !((d_.storage_rsp_ecc_ce | d_.storage_rsp_ecc_ue) & 1)
             && unpack<64>(d_.storage_rsp_data[0]) == typed_data,
             "typed result lost real lower data/status or exposed false clean/dirty/early data or ECC");
        if (d_.storage_rsp_ready & 1) {
            c.storage_rsp = n_.cycles;
            ++n_.storage_rsp;
            n_.resident_putm += unsigned(t.storage == DirtyResident);
        }
    }
}

void Bench::decode_bank() {
    need(!d_.bank_req_valid[1] && !d_.bank_rsp_valid[1], "inactive physical stock SRAM bank saw unrelated work");
    need(d_.bank_rsp_valid[0] == (waiting_bank_ ? 1u : 0u), "real stock registered bank ACK missing or unsolicited");
    if (waiting_bank_) {
        const auto b = *waiting_bank_;
        need(cur_ && cur_->bank_req + 1 == n_.cycles && cur_->bank_ack == Never
             && bool(d_.bank_rsp_was_write[0] & 1) == b.write && !d_.bank_rsp_was_scrub[0]
             && d_.bank_rsp_set[0][0] == 0 && d_.bank_rsp_way[0][0] == 2 * Way
             && (b.write || unpack<72>(d_.bank_rsp_rdata_cw[0][0]) == encode_sram(b.data)),
             "true stock SRAM's selected physical ACK changed exact way/type or read codeword");
        cur_->bank_ack = n_.cycles;
        waiting_bank_.reset();
        ++n_.bank_ack;
    }
    if (!d_.bank_req_valid[0]) {
        need(!(d_.commit_fire & 1), "cache commit without an actual stock-bank write");
        return;
    }
    need(cur_ && cur_->test.bank && cur_->last_leaf < n_.cycles && cur_->bank_req == Never,
         "actual stock data-bank operation was unowned, duplicated or manufactured");
    auto& c = *cur_;
    const auto b = *c.test.bank;
    need(d_.bank_req_valid[0] == 1 && bool(d_.bank_req_write[0] & 1) == b.write
         && !d_.bank_req_is_scrub[0] && bool(d_.commit_fire & 1) == b.write
         && d_.bank_req_set[0][0] == 0 && d_.bank_req_way[0][0] == 2 * Way
         && d_.bank_req_row[0][0] == 2 * Way,
         "physical stock request changed exact set/bank/widened way, lower row or op");
    if (b.write) {
        const bool install = c.test.storage == Filled && c.test.memory
            && c.test.memory->prior(TypedPay, n_.cycles) && !c.test.memory->error && !c.test.memory->write;
        const bool owned_putm = c.test.op == PutM && c.test.storage == DirtyResident
            && c.prior.valid && c.prior.state == M && c.prior.owner == c.test.src
            && c.prior.sharers == (1u << c.test.src) && cache_meta_ == entry(c.test.addr) && !c.test.memory;
        need((install || owned_putm) && !expect_pin_,
             "stock bank write was not from paid actual cold READ or genuine resident M-owner PUTM");
        raw_cache_[0] = encode_sram(b.data);
        cache_meta_ = entry(c.test.addr, unsigned(owned_putm));
        need(d_.bank_req_word_en[0][0] == 0xff && unpack<72>(d_.bank_req_wdata_cw[0][0]) == raw_cache_[0],
             "true physical cache bank write lost full corrected data/codeword or lane enables");
        ++n_.bank_write;
    } else {
        ++n_.bank_read;
    }
    c.bank_req = n_.cycles;
    waiting_bank_ = b;
}
Transport& Bench::trans() {
    need(cur_ && cur_->intake < n_.cycles && cur_->test.memory.has_value(),
         "actual native memory signal lacked a previously accepted original/expected owned operation");
    return *cur_->test.memory;
}

void Bench::mark(Transport& t, Stage next, std::optional<Stage> prev) {
    need(!t.seen(next) && (!prev || t.prior(*prev, n_.cycles)),
         "actual projected owner/foreground/PHY stage skipped earlier acceptance or paid twice");
    t.time[next] = n_.cycles;
}

void Bench::drive_completions() {
    d_.phy_cpl_valid = d_.phy_cpl_write = d_.phy_cpl_error = 0;
    for (unsigned l = 0; l < Lanes; ++l) {
        d_.phy_cpl_token[l] = 0;
        pack(d_.phy_cpl_rcode[l], Code{});
    }
    if (!flight_)
        return;
    auto& t = trans();
    if (n_.cycles < flight_->due || !t.release)
        return;
    const unsigned lane = stripe(t.addr);
    d_.phy_cpl_valid = 1u << lane;
    if (t.write)
        d_.phy_cpl_write = 1u << lane;
    if (t.error)
        d_.phy_cpl_error = 1u << lane;
    d_.phy_cpl_token[lane] = flight_->token;
    if (!t.write && !t.error)
        pack(d_.phy_cpl_rcode[lane], flight_->snapshot);
}

void Bench::phy_sample() {
    for (unsigned l = 0; l < Lanes; ++l) {
        if (bit(d_.phy_cpl_valid, l)) {
            need(flight_.has_value(), "model offered an unowned completion");
            auto& t = trans();
            const auto f = *flight_;
            need(l == stripe(t.addr) && f.due <= n_.cycles && t.release && d_.phy_cpl_token[l] == f.token
                 && bit(d_.phy_cpl_write, l) == t.write && bit(d_.phy_cpl_error, l) == t.error
                 && unpack<72>(d_.phy_cpl_rcode[l]) == (t.write || t.error ? Code{} : f.snapshot),
                 "modeled completion did not echo its exact admitted lane/token/op/codeword or error");
            if (bit(d_.phy_cpl_ready, l)) {
                mark(t, PhyPay, Cas);
                if (t.write && !t.error)
                    media_.at(t.addr) = f.snapshot;
                if (t.error) {
                    need(t.write, "directed external model never supplies an unrelated READ error");
                    ++n_.phy_write_error;
                }
                flight_.reset();
                ++n_.phy_pay;
            }
        }

        if (!bit(d_.phy_cmd_valid & d_.phy_cmd_ready, l))
            continue;
        const unsigned op = d_.phy_cmd_op[l], b = d_.phy_cmd_bank[l];
        const unsigned row = d_.phy_cmd_row[l], col = d_.phy_cmd_col[l], id = d_.phy_cmd_token[l];
        const auto data_code = unpack<72>(d_.phy_cmd_wcode[l]);
        need(b < 8 && op <= MemRef, "real controller supplied unknown PHY op/bank");
        auto& active = active_rows_[l][b];
        if (op == MemAct || op == MemPre || op == MemRef) {
            need(id == 0 && data_code == Code{}, "maintenance operation carried a data opcode transaction");
            if (op == MemAct) {
                need(!active, "ACT on an already open modeled bank");
                active = row;
            } else if (op == MemPre) {
                need(active.has_value(), "PRE on a closed modeled bank");
                active.reset();
            } else {
                need(!active, "REF before closing its modeled bank");
                n_.refresh_mask |= 1u << l;
            }
            continue;
        }
        auto& t = trans();
        const bool write = op == MemWrite;
        const Wide addr = physical(l, b, row, col);
        need(!flight_ && active && *active == row && l == stripe(t.addr) && home(addr) == 0
             && addr == t.addr && write == t.write && d_.media_open && media_.count(addr)
             && data_code == (write ? encode(t.data) : Code{}),
             "actual admitted PHY lost full physical stripe/bank/row/col/op or independent complete RS word");
        const auto old = media_.at(addr);
        if (!write)
            need(old == encode(t.data), "actual modeled READ did not select exact expected current media");
        mark(t, Cas, FgReq);
        flight_ = Flight{id, n_.cycles + 4, write ? data_code : old};
        if (write)
            ++n_.phy_write;
        else
            ++n_.phy_read;
    }
}

void Bench::decode_transport() {
    const auto oq = request(d_.p2_req[0]), bq = request(d_.backing_req[0]);
    const auto br = reply(d_.backing_rsp[0]), rr = reply(d_.p2_read_rsp[0]);
    const bool fq = d_.fg_req_valid & 1, fr = d_.fg_rsp_valid & 1, wr = d_.write_receipt_valid & 1;
    need(!request(d_.p2_req[1]).valid && !request(d_.backing_req[1]).valid
         && !reply(d_.backing_rsp[1]).valid && !reply(d_.p2_read_rsp[1]).valid
         && !((d_.fg_req_valid | d_.fg_rsp_valid | d_.write_receipt_valid) & 2),
         "nonparticipating real slice issued or paid unintended backing demand");
    if (!wr)
        need(!(d_.resident_cleanup_fire & 1),
             "resident dirty cleared before the exact original typed receipt was even presented");
    if (!(oq.valid || bq.valid || br.valid || rr.valid || fq || fr || wr))
        return;
    auto& t = trans();
    auto& c = *cur_;
    const auto& job = c.test;
    const Record want{true, t.write, false, job.id, t.part, t.addr, t.write ? Full : 0, t.write ? t.data : Beat{}};
    const Reply answer{true, t.error, t.error, job.id, t.addr, t.error || t.write ? Beat{} : t.data};
    if (oq.valid) {
        need(oq == want && c.last_leaf < n_.cycles && !t.seen(Owner) && !(d_.owner_busy & 1)
             && (d_.endpoint_busy & 1) && c.child_rsp == Never
             && (!t.write || (c.test.drain_authorized && c.bank_ack < n_.cycles && expect_pin_
                              && (d_.resident_drain_pinned & 1) && cache_meta_ == entry(A, 1))),
             "real endpoint READ or resident drain WRITE lost original ID/address/part/full data or SRAM owner");
        if (d_.p2_req_ready & 1) {
            mark(t, Owner, {});
            n_.resident_write += unsigned(t.write);
            ++n_.owner;
        }
    }
    if (bq.valid) {
        need(bq == want && t.prior(Owner, n_.cycles) && !t.seen(BackReq),
             "real projected owner's held backing record lost exact captured identity/data");
        if (d_.backing_req_ready & 1) {
            mark(t, BackReq, Owner);
            ++n_.back;
        }
    }
    if (fq) {
        need(t.prior(BackReq, n_.cycles) && !t.seen(FgReq)
             && bit(d_.fg_req_write, 0) == t.write && d_.fg_req_beat[0] == (t.addr >> 6)
             && d_.fg_req_tag[0] == job.id && d_.fg_req_strobe[0] == want.strobe
             && unpack<64>(d_.fg_req_data[0]) == want.data,
             "real P97 foreground did not offer exactly one lower original full address/strobe/data");
        if (d_.fg_req_ready & 1) {
            mark(t, FgReq, BackReq);
            ++n_.foreground;
        }
    }
    if (fr) {
        need(t.prior(PhyPay, n_.cycles) && !t.seen(FgPay)
             && bit(d_.fg_rsp_write, 0) == t.write && bit(d_.fg_rsp_error, 0) == t.error
             && !(d_.fg_rsp_corrected & 1) && d_.fg_rsp_tag[0] == job.id
             && unpack<64>(d_.fg_rsp_data[0]) == answer.data,
             "real guarded terminal mismatched modeled accepted completion, status or original data");
        if (d_.fg_rsp_ready & 1)
            mark(t, FgPay, PhyPay);
    }
    if (br.valid) {
        need(br == answer && t.prior(FgPay, n_.cycles) && !t.seen(BackPay),
             "actual packed P97 result lost canonical error/poison, whole data or original ID/address");
        if (d_.backing_rsp_ready & 1) {
            mark(t, BackPay, FgPay);
            if (t.write && t.error)
                expect_park_ = true;
        }
    }
    need(!(rr.valid && wr), "read and separately owned write receipt became aliased");
    if (rr.valid) {
        need(!t.write && rr == answer && t.prior(BackPay, n_.cycles) && !t.seen(TypedPay),
             "projected READ terminal borrowed WRITE credit or altered canonical data/err");
        if (d_.p2_read_rsp_ready & 1) {
            mark(t, TypedPay, BackPay);
            ++n_.typed_rd;
        }
    }
    if (wr) {
        const bool accepted = d_.write_receipt_ready & 1;
        need(t.write && t.prior(BackPay, n_.cycles) && !t.seen(TypedPay)
             && expect_pin_ && (d_.resident_drain_pinned & 1) && (d_.endpoint_busy & 1)
             && d_.write_receipt_status[0] == (t.error ? PayBackingError : PayCommitted)
             && d_.write_receipt_addr[0] == t.addr && d_.write_receipt_id[0] == job.id
             && d_.write_receipt_strobe[0] == Full && d_.write_receipt_partition[0] == t.part,
             "separate original resident WRITE receipt lost its earned exact address/ID/strobe/status");
        need(bool(d_.resident_cleanup_fire & 1) == (accepted && !t.error)
             && !(d_.commit_fire & 1) && !d_.bank_req_valid[0],
             "resident cleanup preceded exact successful typed pay or performed a new physical SRAM write");
        if (accepted) {
            mark(t, TypedPay, BackPay);
            ++n_.typed_wr;
            if (!t.error) {
                need(cache_meta_ == entry(A, 1), "selected dirty metadata was not live at the actual pay edge");
                cache_meta_ = entry(A);
                expect_pin_ = false;
                ++n_.resident_cleanup;
            }
        }
    }
}

void Bench::tick() {
    d_.clk = 0;
    drive_completions();
    eval();
    if (!d_.reset) {
        need(n_.cycles < 3200 && d_.configuration_ok && d_.backing_windows_ok && d_.storage_format == ProfileRS
             && !d_.coherent_protocol_fault && !d_.lane_protocol_fault && !d_.owner_protocol_fault
             && !d_.backing_protocol_fault && !d_.phy_protocol_fault && !d_.guard_protocol_fault
             && !d_.lane_guard_protocol_fault && !d_.router_protocol_fault && !d_.span_protocol_fault
             && !d_.patrol_protocol_fault && !d_.refresh_overdue,
             "combined real mounted typed slice/owner/PHY protocol or bounded progress failed");
        need(bool(d_.media_open) == bool(n_.formats) && !d_.media_format_fault,
             "actual registered RS-format mount authority changed unexpectedly");
        need(!(d_.legacy_slc_fill | d_.legacy_mshr_alloc | d_.legacy_mem_fill_valid),
             "actual legacy fill or MSHR was offered in addition to typed storage settlement");
        need(!(d_.snp_cmd_valid | d_.race_bypass_valid | d_.race_rsp_valid),
             "bounded local typed profile generated unexpected real snoop or synthetic race result");
        if (d_.media_format_valid && d_.media_format_ready) {
            need(!n_.formats && d_.media_format == ProfileRS && !d_.media_open,
                 "fresh modeled storage lease was mounted twice or without exact declaration");
            ++n_.formats;
        }
        decode_front();
        decode_directory();
        decode_storage();
        decode_bank();
        decode_transport();
        phy_sample();
    }
    d_.clk = 1;
    eval();
    ++n_.cycles;
    d_.clk = 0;
    eval();
    if (!d_.reset)
        observe();
}
void Bench::begin(Test t) {
    need(!cur_ && !flight_ && !waiting_bank_ && !(d_.slice_parked & 1),
         "fixture attempted new original traffic over owned or parked slice");
    put_words(d_.req_in[0], request_bits(t));
    cur_.emplace(std::move(t));
    wait([&] { return cur_ && cur_->intake != Never; }, "real queued request did not accept its original record");
    put_words(d_.req_in[0], std::array<uint32_t, 21>{});
    eval();
}

void Bench::take(unsigned hold) {
    wait([&] { return cur_ && cur_->held_public.has_value(); }, "bare original coherent result never became visible and stable");
    for (unsigned n = 0; n < hold; ++n) {
        need(cur_->public_pay == Never && cur_->retire == Never && cur_->order_slot != Never
             && (d_.rsp_out_ready & 1) == 0 && !(d_.ord_retire_valid & 1),
             "presenting a held public result retired the actual active order row early");
        tick();
    }
    d_.rsp_out_ready = 1;
    tick();
    d_.rsp_out_ready = 0;
    eval();
    need(cur_->public_pay != Never, "owned original public result failed genuine ready/valid transfer");
    wait([&] { return cur_->retire != Never && cur_->retire < n_.cycles; },
         "genuine stock active order row did not retire after accepted public result");
    need(cur_->alloc < cur_->retire && cur_->order_slot != Never && !flight_ && !waiting_bank_,
         "actual active retire did not close precise lower/cache work");
    observe();
    cur_.reset();
}

bool Bench::physical_owed() const {
    return flight_ && cur_ && cur_->test.memory && cur_->test.memory->seen(Cas) && !cur_->test.memory->seen(PhyPay);
}

void Bench::physical_hold() {
    wait([&] { return physical_owed(); }, "actual resident WRITE never became physically owed");
    auto& c = *cur_;
    const auto& t = *c.test.memory;
    need(t.write && !t.release && c.dir_way < 4 && c.transient != Never && c.order_slot != Never
         && c.bank_ack < n_.cycles && expect_pin_,
         "did not hold a real original lower WRITE backed by resident row and actual active order");
    const auto old_media = media_.at(t.addr);
    const auto old_dir = directories_[site(t.addr)][c.dir_way];
    const auto retained = raw_cache_[0];
    need(old_media == encode(a0) && retained == encode_sram(a1) && cache_meta_ == entry(A, 1)
         && old_dir.valid && old_dir.state == IS_D && !old_dir.owner && !old_dir.sharers,
         "physical hold was not between older backing a0 and actual no-owner dirty a1");
    for (unsigned n = 0; n < Hold; ++n) {
        const auto out = words<19>(d_.rsp_out[0]);
        need(physical_owed() && c.storage_rsp == Never && c.final_update == Never && c.public_pay == Never
             && c.retire == Never && !(d_.phy_cpl_valid & (1u << stripe(t.addr)))
             && !(d_.commit_fire & 1) && !(d_.write_receipt_valid & 1) && !(d_.resident_cleanup_fire & 1)
             && (d_.owner_busy & d_.owner_backing_owed & d_.resident_drain_pinned & 1)
             && !p2_ref::unpack_coh_rsp(out.data(), out.size(), 0).valid
             && directories_[site(t.addr)][c.dir_way] == old_dir && cache_meta_ == entry(A, 1)
             && unpack<72>(d_.raw_codeword[0][0]) == retained && media_.at(t.addr) == old_media,
             "resident cleanup/data/authority escaped before matched WRITE while true order was held");
        ++n_.held_wr;
        ++n_.hold_active_dir;
        tick();
    }
}

void Bench::allow_physical() {
    need(physical_owed() && !cur_->test.memory->release, "fixture released an absent/already paid native operation");
    cur_->test.memory->release = true;
}

void Bench::check_media(Wide addr, const Beat& value) {
    need(media_.at(addr) == encode(value), "external modeled media did not reflect exact accepted clean writes only");
}

unsigned Bench::raw_dir_way(unsigned s, Wide tag) const {
    for (unsigned w = 0; w < 4; ++w)
        if (directories_[s][w].valid && directories_[s][w].tag == tag)
            return w;
    return Never;
}

void Bench::check_dir(Wide addr, unsigned state, unsigned owner, unsigned sharer) {
    const unsigned s = site(addr), w = raw_dir_way(s, addr >> 7);
    if (state == I) {
        need(w == Never, "actual same-site transient directory way remained valid after invalidation");
        return;
    }
    need(w != Never && directories_[s][w].state == state && directories_[s][w].owner == owner
         && directories_[s][w].sharers == (1u << sharer) && !directories_[s][w].poison,
         "true lower directory prior state/owner/share was not retained");
    check_stored(s, w, directories_[s][w]);
}

void Bench::check_cache(Wide addr, const Beat& value, unsigned dirty) {
    need(cache_meta_ == entry(addr, dirty) && d_.meta_dirty[0] == dirty
         && raw_cache_[0] == encode_sram(value) && raw_cache_[1] == Code{}
         && unpack<72>(d_.raw_codeword[0][0]) == raw_cache_[0],
         "fixed preferred-way lower data/code/tag/dirt not retained independently of directory authority");
}

void Bench::final(const char* mode, unsigned mask, bool error) {
    for (unsigned i = 0; i < Hold; ++i)
        tick();
    const unsigned asks = error ? 6 : 7;
    need(!cur_ && !flight_ && !waiting_bank_ && n_.formats == 1 && coverage_ == mask
         && n_.request == asks && n_.request == n_.result && n_.request == n_.order_issue
         && n_.request == n_.sf_eval && n_.request == n_.order_alloc && n_.request == n_.order_retire
         && n_.sf_hit == (error ? 3u : 4u)
         && n_.dir_transient == 5 && n_.dir_commit == asks - 1 && n_.dir_invalid == (error ? 3u : 2u)
         && n_.ownerless_cancel == 1u + unsigned(error) && n_.storage_cmd == asks - 1
         && n_.storage_cmd == n_.storage_rsp && n_.resident_putm == 1 && n_.drain_authorized == 2
         && n_.leaf_cmds == asks && n_.leaf_drain == 2 && n_.leaf_install == 1 && n_.leaf_write == 1
         && n_.bank_read == (error ? 3u : 4u) && n_.bank_write == 2
         && n_.bank_read + n_.bank_write == n_.bank_ack
         && n_.phy_read == 1 && n_.phy_write == 1 && n_.phy_pay == 2
         && n_.owner == n_.phy_pay && n_.back == n_.phy_pay && n_.foreground == n_.phy_pay
         && n_.typed_rd == 1 && n_.typed_wr == 1 && n_.resident_write == 1
         && n_.resident_cleanup == unsigned(!error) && n_.phy_write_error == unsigned(error)
         && n_.held_wr == Hold && n_.hold_active_dir == Hold && n_.recall_denied == 1
         && n_.dirty_getm_denied == 1 && n_.warm_hit == unsigned(!error)
         && expect_park_ == error && expect_pin_ == error,
         "distinct directory/order, leaf bank, original PHY and resident typed-result ledgers diverged");
    std::cout << "PASS p2_typed_coherent_rs_resident_drain_" << mode
        << " checks=" << n_.checks << " cycles=" << n_.cycles << " coverage=" << coverage_
        << " formats=" << n_.formats << " requests=" << n_.request << " results=" << n_.result
        << " result_hold=" << n_.result_hold << " order_issue=" << n_.order_issue
        << " order_alloc=" << n_.order_alloc << " order_retire=" << n_.order_retire
        << " sf_eval=" << n_.sf_eval << " sf_hit=" << n_.sf_hit
        << " dir_transient=" << n_.dir_transient << " dir_commit=" << n_.dir_commit
        << " dir_invalid=" << n_.dir_invalid << " ownerless_cancel=" << n_.ownerless_cancel
        << " storage_cmd=" << n_.storage_cmd << " storage_rsp=" << n_.storage_rsp
        << " resident_putm=" << n_.resident_putm << " drain_authorized=" << n_.drain_authorized
        << " leaf_cmds=" << n_.leaf_cmds << " leaf_drain=" << n_.leaf_drain
        << " leaf_install=" << n_.leaf_install << " leaf_write=" << n_.leaf_write
        << " bank_reads=" << n_.bank_read << " bank_writes=" << n_.bank_write << " bank_ack=" << n_.bank_ack
        << " owner=" << n_.owner << " backing=" << n_.back << " foreground=" << n_.foreground
        << " phy_reads=" << n_.phy_read << " phy_writes=" << n_.phy_write << " phy_paid=" << n_.phy_pay
        << " typed_reads=" << n_.typed_rd << " typed_writes=" << n_.typed_wr
        << " resident_write=" << n_.resident_write << " resident_cleanup=" << n_.resident_cleanup
        << " phy_write_error=" << n_.phy_write_error << " held_wr=" << n_.held_wr
        << " held_active_directory=" << n_.hold_active_dir << " recall_denied=" << n_.recall_denied
        << " dirty_getm_denied=" << n_.dirty_getm_denied << " warm_hit=" << n_.warm_hit
        << " refresh_mask=" << n_.refresh_mask << " final_dirty=" << cache_meta_.dirty
        << " parked=" << expect_park_ << '\n';
    d_.final();
}

void run(Bench& b, bool fail) {
    b.phase("verified_lower_I_to_S_one_backed_read_and_install");
    b.run(Test{A, 0x51, GetS, Writer, I, IS_D, S, Okay, DataS, S, Filled, 3u, {}, a0,
               memory(A, false, a0), BankOp{true, a0}, true}, Hold);
    b.check_dir(A, S, 0, Writer);
    b.check_cache(A, a0);
    b.cover(0x01);

    b.phase("lawful_sole_sharer_GETM_local_hit");
    b.run(Test{A, 0x53, GetM, Writer, S, SM_AD, M, Okay, DataM, M, Hit, 0u,
               {}, a0, {}, BankOp{false, a0}}, Hold);
    b.check_dir(A, M, Writer, Writer);
    b.cover(0x02);

    b.phase("even_same_owner_M_GETS_stays_behind_real_recall_fence");
    b.run(Test{A, 0x68, GetS, Writer, M, Never, M, NeedsRecall, Nack, I,
               {}, {}, {}, {}, {}, {}}, Hold);
    b.check_dir(A, M, Writer, Writer);
    b.check_cache(A, a0);
    b.cover(0x04);

    b.phase("genuine_M_owner_resident_PUTM_writes_SRAM_only_then_retires");
    b.run(Test{A, 0xa4, PutM, Writer, M, MI_A, I, Okay, WriteAck, I, DirtyResident, 4u,
               a1, {}, {}, BankOp{true, a1}}, Hold);
    b.check_dir(A, I, 0, Writer);
    b.check_cache(A, a1, 1);
    b.check_media(A, a0);
    b.cover(0x08);

    b.phase("no_owner_dirty_GETM_must_not_drain_or_grant");
    b.run(Test{A, 0xb2, GetM, Reader, I, IM_D, I, DirtyRead, Nack, I, Hit, 0u,
               {}, {}, {}, BankOp{false, a1}}, Hold);
    b.check_dir(A, I, 0, Reader);
    b.check_cache(A, a1, 1);
    b.check_media(A, a0);
    b.cover(0x10);

    b.phase("no_owner_GETS_genuine_later_resident_WRITE_debt");
    b.begin(Test{A, 0xd6, GetS, Reader, I, IS_D, fail ? I : S, fail ? StorageError : Okay,
                 fail ? Nack : DataS, fail ? I : S, fail ? DrainFailed : ReadCleaned,
                 fail ? unsigned(DrainFailed) : unsigned(ReadCleaned), {}, fail ? Beat{} : a1,
                 memory(A, true, a1, fail, true), BankOp{false, a1}, true});
    b.physical_hold();
    b.check_media(A, a0);
    b.check_cache(A, a1, 1);
    b.cover(0x20);
    b.allow_physical();
    b.phase(fail ? "matching_write_media_error_cancel_fresh_I_and_retain_dirty"
                 : "matching_write_clean_receipt_then_one_actual_shared_grant");
    b.take(Hold);
    if (fail) {
        b.check_dir(A, I, 0, Reader);
        b.check_cache(A, a1, 1);
        b.check_media(A, a0);
        b.cover(0x100);
    } else {
        b.check_dir(A, S, 0, Reader);
        b.check_cache(A, a1);
        b.check_media(A, a1);
        b.cover(0x40);
        b.phase("genuine_warm_S_hit_status0_no_new_drain_or_media");
        b.run(Test{A, 0xe7, GetS, Reader, S, Never, S, Okay, DataS, S, Hit, 0u,
                   {}, a1, {}, BankOp{false, a1}}, Hold);
        b.check_dir(A, S, 0, Reader);
        b.check_cache(A, a1);
        b.check_media(A, a1);
        b.cover(0x80);
    }
    b.final(fail ? "write_failure" : "mounted", fail ? 0x13f : 0xff, fail);
}

} // namespace

int main(int argc, char** argv) {
    const std::string mode = argc == 2 ? argv[1] : "";
    if (argc > 2 || (argc == 2 && mode != "--write-failure")) {
        std::cerr << "usage: " << argv[0] << " [--write-failure]\n";
        return EXIT_FAILURE;
    }
    try {
        VerilatedContext ctx;
        ctx.commandArgs(argc, argv);
        ctx.assertOn(true);
        Bench b(ctx);
        run(b, mode == "--write-failure");
    } catch (const std::exception& e) {
        std::cerr << "FAIL p2_typed_coherent_rs_resident_drain " << e.what() << '\n';
        return EXIT_FAILURE;
    }
    return EXIT_SUCCESS;
}
