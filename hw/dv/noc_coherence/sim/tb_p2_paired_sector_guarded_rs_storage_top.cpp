// SPDX-License-Identifier: Apache-2.0
// Optional sector cache against real paired SRAM, typed response ownership and
// banked guard RTL. Only the external PHY medium is modeled. No coherent NoC,
// default integration, device persistence or recovery is under test.
#include "Vtb_p2_paired_sector_guarded_rs_storage_top.h"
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
constexpr Wide A = 0x2000, U = A + 64, B = 0x2200;
constexpr Wide H = 0xffffffc0ULL, Full = std::numeric_limits<Wide>::max();
constexpr unsigned Way = 2, PartLo = 1, PartHi = 6;
constexpr unsigned ProfileRS = 1, PayCommitted = 0, PayBackingError = 2;
constexpr unsigned MemAct = 0, MemPre = 1, MemRead = 2, MemWrite = 3, MemRef = 4;
enum Op : unsigned { Read = 0, Install = 1, Write = 2 };
enum Status : unsigned { Hit = 0, LineMiss = 1, SiblingMiss = 2, Filled = 3,
    Dirty = 4, BadCmd = 5, PartRejected = 6, WbFailed = 10, ReadError = 11, AddrRejected = 12 };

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
static_assert(home(A) == 0 && home(U) == 0 && home(B) == 0 && home(H) == 1);
static_assert(row_set(A) == 0 && row_set(U) == 0 && row_set(B) == 0 && row_set(H) == 3);
static_assert(stripe(A) == 0 && stripe(U) == 1 && stripe(B) == 0 && stripe(H) == 3
              && U / 256 == A / 256 && H + 64 == 0x100000000ULL);

const Beat a0 = pattern(0x17), u0 = pattern(0x42), b0 = pattern(0x63), h0 = pattern(0xc7);
const Beat a1 = pattern(0xaa), u1 = pattern(0xfa);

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

struct Meta {
    Wide tag = 0;
    unsigned part = 0, valid = 0, dirty = 0, parity = 0;
    bool operator==(const Meta& b) const {
        return tag == b.tag && part == b.part && valid == b.valid && dirty == b.dirty && parity == b.parity;
    }
};
Meta entry(Wide addr, unsigned part, unsigned valid, unsigned dirty) {
    const Wide tag = addr >> 9;
    Wide bits = (tag << 7) | (part << 4) | (valid << 2) | dirty;
    unsigned parity = 0;
    for (unsigned i = 0; bits; bits >>= 1, ++i)
        parity ^= unsigned(bits & 1u) << (i & 1u);
    return Meta{tag, part, valid, dirty, parity};
}

struct CacheReply {
    unsigned id, part, status, way;
    Wide addr;
    Beat data;
    bool dirty, ce, ue;
    bool operator==(const CacheReply& b) const {
        return id == b.id && part == b.part && status == b.status && way == b.way && addr == b.addr
            && data == b.data && dirty == b.dirty && ce == b.ce && ue == b.ue;
    }
};

enum Stage : unsigned { Owner, BackReq, FgReq, Cas, PhyPay, FgPay, BackPay, TypedPay, Stages };

struct Transport {
    Wide addr;
    unsigned part;
    bool write, error, release;
    Beat data;
    std::array<unsigned, Stages> time;
    bool seen(Stage s) const { return time[s] != Never; }
    bool prior(Stage s, unsigned cycle) const { return seen(s) && time[s] < cycle; }
};
Transport memory(Wide addr, unsigned part, bool write, const Beat& data,
                 bool error = false, bool is_held = false) {
    Transport t{addr, part, write, error, !is_held, data, {}};
    t.time.fill(Never);
    return t;
}

struct LeafOp {
    unsigned op, status, way, bank_acks;
    Beat input, output;
};
struct BankOp {
    bool write, victim;
    Wide addr;
    Beat data;
    std::optional<Meta> new_meta;
};
struct Plan {
    unsigned slice, op, id, part, elect;
    Wide addr;
    Beat input;
    Status status;
    unsigned way;
    bool dirty;
    Beat data;
    std::vector<LeafOp> leaf;
    std::vector<Transport> memory;
    std::vector<BankOp> bank;
};
struct Progress {
    explicit Progress(Plan p) : plan(std::move(p)) {}
    Plan plan;
    unsigned captured = Never, leaf_in = Never, next_leaf = 0, next_mem = 0, next_bank = 0, acked = 0;
    unsigned wb_ingress = Never, last_leaf = Never;
    std::optional<CacheReply> held_result;
    std::optional<Record> held_owner, held_back_req, held_wb;
    std::optional<Reply> held_back_rsp, held_read_rsp;
};
struct PendingBank { BankOp op; unsigned set, bank, way, cycle; };
struct Flight {
    unsigned slice, index, token, due;
    Code snapshot;
    bool presented = false;
};
struct Counts {
    unsigned checks = 0, cycles = 0, formats = 0;
    unsigned commands = 0, results = 0, result_holds = 0, fills = 0, hits = 0, local_rejects = 0;
    unsigned leaf_commands = 0, leaf_results = 0, bank_reads = 0, bank_writes = 0, bank_acks = 0;
    unsigned owner = 0, backing = 0, foreground = 0, phy_reads = 0, phy_writes = 0, phy_paid = 0;
    unsigned fg_paid = 0, backing_paid = 0, read_typed = 0, write_typed = 0;
    unsigned phy_read_error = 0, phy_write_error = 0, read_error = 0, write_error = 0;
    unsigned wb_lower = 0, wb_upper = 0, write_hold = 0, read_hold = 0, peer_during_read = 0;
    unsigned refresh_mask = 0;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx) : d_(&ctx) {
        d_.clk = 0;
        d_.reset = 1;
        d_.cmd_valid = 0;
        d_.rsp_ready = 0;
        d_.media_format_valid = 0;
        d_.media_format = 0;
        d_.phy_cmd_ready = 0xf;
        for (unsigned s = 0; s < Slices; ++s) {
            d_.cmd_op[s] = d_.cmd_id[s] = d_.cmd_partition[s] = d_.cmd_repl_way[s] = 0;
            d_.cmd_addr[s] = 0;
            pack(d_.cmd_data[s], Beat{});
        }
        Beat anchor{};
        for (unsigned i = 0; i < 64; ++i)
            anchor[i] = Byte(i);
        const auto rs = encode(anchor);
        const std::array<Byte, 8> parity{0xa9, 0xdc, 0x83, 0xc2, 0x20, 0x87, 0x5d, 0x8b};
        need(std::equal(parity.begin(), parity.end(), rs.begin() + 64),
             "frozen independent RS-mode parity anchor changed");
        media_.emplace(A, encode(a0));
        media_.emplace(U, encode(u0));
        media_.emplace(B, encode(b0));
        media_.emplace(H, encode(h0));
    }
    void start_media(bool wrong = false);
    void begin(Plan p);
    void pay(unsigned s, unsigned hold = 0);
    void run(Plan p, unsigned hold = 0);
    void phase(const char* label) { phase_ = label; }
    void expect_phy_held(unsigned s, unsigned index);
    void allow_phy(unsigned s, unsigned index);
    void hold_phy(unsigned s, unsigned index, unsigned cycles);
    void no_spawn_after_park(unsigned s);
    void check_media(Wide addr, const Beat& expected);
    void check_meta(unsigned s, const Meta& expected);
    void finish(const char* name, unsigned reads, unsigned writes);
    void closed_probe();
    void count_peer_during_read() { ++n_.peer_during_read; }
    void need(bool ok, const char* why) {
        ++n_.checks;
        if (!ok)
            throw std::runtime_error(std::string(phase_) + " c" + std::to_string(n_.cycles)
                                     + ": " + why);
    }
    const Counts& counts() const { return n_; }

private:
    void eval() { d_.eval(); }
    void tick();
    void drive_completions();
    void phy_sample();
    void bank_sample(unsigned s);
    void leaf_sample(unsigned s);
    void transport_sample(unsigned s);
    void host_sample(unsigned s);
    void storage_snapshot();
    void mark(Transport& t, Stage after, std::optional<Stage> prev);
    Progress& job(unsigned s);
    Transport& trans(unsigned s);
    Transport& by_flight(const Flight& f);
    CacheReply response(unsigned s) const;
    Meta metadata(unsigned s) const;
    bool outstanding(unsigned s, unsigned index) const;
    template<class Test> void wait(Test ready, const char* why) {
        for (unsigned i = 0; i < 1000 && !ready(); ++i)
            tick();
        need(ready(), why);
    }

    Vtb_p2_paired_sector_guarded_rs_storage_top d_;
    Counts n_{};
    const char* phase_ = "reset";
    bool wrong_format_ = false;
    std::array<std::optional<Progress>, Slices> active_{};
    std::array<std::optional<PendingBank>, Slices> bank_ack_{};
    std::array<std::array<Code, 2>, Slices> raw_{};
    std::array<Meta, Slices> meta_{};
    std::array<unsigned, Slices> victim_paid_{};
    std::array<bool, Slices> parked_{};
    std::array<std::optional<Flight>, Lanes> flight_{};
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> rows_{};
    std::map<Wide, Code> media_;
};
Progress& Bench::job(unsigned s) {
    need(active_[s].has_value(), "unowned actual cache or backing activity");
    return *active_[s];
}

Transport& Bench::trans(unsigned s) {
    auto& j = job(s);
    need(j.captured < n_.cycles && j.next_mem < j.plan.memory.size(),
         "actual backing path advanced without an earlier admitted original demand and a planned owner");
    return j.plan.memory[j.next_mem];
}

Transport& Bench::by_flight(const Flight& f) {
    auto& j = job(f.slice);
    need(j.next_mem == f.index && f.index < j.plan.memory.size(),
         "modeled physical token crossed a separately accepted typed retirement");
    return j.plan.memory[f.index];
}

void Bench::mark(Transport& t, Stage after, std::optional<Stage> prev) {
    need(!t.seen(after) && (!prev || t.prior(*prev, n_.cycles)),
         "actual owner/foreground/PHY/typed acceptance skipped an earlier debt or paid twice");
    t.time[after] = n_.cycles;
}

void Bench::drive_completions() {
    d_.phy_cpl_valid = d_.phy_cpl_write = d_.phy_cpl_error = 0;
    for (unsigned l = 0; l < Lanes; ++l) {
        d_.phy_cpl_token[l] = 0;
        pack(d_.phy_cpl_rcode[l], Code{});
        if (!flight_[l])
            continue;
        auto& f = *flight_[l];
        auto& t = by_flight(f);
        if (n_.cycles < f.due || !t.release)
            continue;
        d_.phy_cpl_valid |= 1u << l;
        if (t.write)
            d_.phy_cpl_write |= 1u << l;
        if (t.error)
            d_.phy_cpl_error |= 1u << l;
        d_.phy_cpl_token[l] = f.token;
        if (!t.write && !t.error)
            pack(d_.phy_cpl_rcode[l], f.snapshot);
        f.presented = true;
    }
}

void Bench::phy_sample() {
    for (unsigned lane = 0; lane < Lanes; ++lane) {
        if (bit(d_.phy_cpl_valid, lane)) {
            need(flight_[lane].has_value(), "model presented a completion without an accepted real PHY command");
            const auto f = *flight_[lane];
            auto& t = by_flight(f);
            need(f.presented && f.due <= n_.cycles && t.release
                 && d_.phy_cpl_token[lane] == f.token && bit(d_.phy_cpl_write, lane) == t.write
                 && bit(d_.phy_cpl_error, lane) == t.error
                 && unpack<72>(d_.phy_cpl_rcode[lane]) == (t.write || t.error ? Code{} : f.snapshot),
                 "completion lost actual same-lane token/op/status or complete independent RS codeword");
            if (bit(d_.phy_cpl_ready, lane)) {
                mark(t, PhyPay, Cas);
                if (t.write && !t.error)
                    media_.at(t.addr) = f.snapshot;
                if (t.error) {
                    if (t.write)
                        ++n_.phy_write_error;
                    else
                        ++n_.phy_read_error;
                }
                flight_[lane].reset();
                ++n_.phy_paid;
            }
        }
        if (!bit(d_.phy_cmd_valid & d_.phy_cmd_ready, lane))
            continue;
        const unsigned op = d_.phy_cmd_op[lane], bank = d_.phy_cmd_bank[lane];
        const unsigned row = d_.phy_cmd_row[lane], col = d_.phy_cmd_col[lane];
        const unsigned tok = d_.phy_cmd_token[lane];
        const auto code = unpack<72>(d_.phy_cmd_wcode[lane]);
        need(bank < 8 && op <= MemRef, "unknown real PHY opcode or bank");
        auto& act = rows_[lane][bank];
        if (op == MemAct || op == MemPre || op == MemRef) {
            need(tok == 0 && code == Code{}, "autonomous maintenance carried a demand token or data");
            if (op == MemAct) {
                need(!act, "ACT addressed an already active modeled bank");
                act = row;
            } else if (op == MemPre) {
                need(act.has_value(), "PRE addressed a closed modeled bank");
                act.reset();
            } else {
                need(!act, "REF addressed an active modeled bank");
                if (n_.formats)
                    n_.refresh_mask |= 1u << lane;
            }
            continue;
        }
        need(d_.media_open && !wrong_format_ && !flight_[lane] && act && *act == row,
             "unowned physical demand while closed or before an exact ACT");
        const Wide addr = physical(lane, bank, row, col);
        const unsigned s = home(addr);
        auto& p = job(s);
        auto& t = trans(s);
        const bool write = op == MemWrite;
        need(t.addr == addr && t.write == write && stripe(t.addr) == lane
             && (write ? (code == encode(t.data)) : (code == Code{}))
             && media_.count(addr) == 1,
             "real accepted PHY demand substituted full address/stripe/op or independently encoded complete word");
        const auto old_code = media_.at(addr);
        if (!write)
            need(old_code == encode(t.data), "modeled read did not fetch the exact current independent backing image");
        mark(t, Cas, FgReq);
        flight_[lane] = Flight{s, p.next_mem, tok, n_.cycles + 4, write ? code : old_code};
        if (write)
            ++n_.phy_writes;
        else
            ++n_.phy_reads;
    }
}

void Bench::transport_sample(unsigned s) {
    const auto wb = request(d_.residency_wb_req[s]);
    const auto oq = request(d_.p2_req[s]);
    const auto bq = request(d_.backing_req[s]);
    const auto br = reply(d_.backing_rsp[s]);
    const auto rr = reply(d_.p2_read_rsp[s]);
    const bool fr = bit(d_.fg_req_valid, s), fp = bit(d_.fg_rsp_valid, s);
    const bool wr = bit(d_.write_receipt_valid, s);
    const auto& previous = active_[s];
    if (previous) {
        if (previous->held_wb)
            need(wb == *previous->held_wb, "real held P116 victim WRITE changed or withdrew");
        if (previous->held_owner)
            need(oq == *previous->held_owner, "held endpoint typed request changed or withdrew");
        if (previous->held_back_req)
            need(bq == *previous->held_back_req, "registered owner request changed under backing pressure");
        if (previous->held_back_rsp)
            need(br == *previous->held_back_rsp, "held P97 canonical raw return changed or withdrew");
        if (previous->held_read_rsp)
            need(rr == *previous->held_read_rsp, "held projected owner's READ terminal changed or withdrew");
    }
    if (!(wb.valid || oq.valid || bq.valid || br.valid || rr.valid || fr || fp || wr))
        return;

    auto& p = job(s);
    auto& t = trans(s);
    const unsigned id = p.plan.id;
    const Record wanted{true, t.write, false, id, t.part, t.addr, t.write ? Full : 0,
                        t.write ? t.data : Beat{}};
    const Reply answer{true, t.error, t.error, id, t.addr, t.write || t.error ? Beat{} : t.data};
    if (wb.valid) {
        need(t.write && wb == wanted && p.acked > 0 && p.wb_ingress == Never
             && p.plan.memory[0].prior(TypedPay, n_.cycles),
             "P116 WRITE lost old address bit6/partition/full data or preceded prior new READ terminal");
        if (bit(d_.residency_wb_req_ready, s)) {
            p.wb_ingress = n_.cycles;
            p.held_wb.reset();
            if (t.addr & 64)
                ++n_.wb_upper;
            else
                ++n_.wb_lower;
        } else {
            p.held_wb = wb;
        }
    }
    if (oq.valid) {
        need(oq == wanted && !t.seen(Owner)
             && (t.write || (p.next_leaf == 1 && p.last_leaf < n_.cycles)),
             "endpoint did not offer exactly one original typed READ or old full-beat WRITE");
        if (bit(d_.p2_req_ready, s)) {
            need(!t.write || p.wb_ingress != Never,
                 "owner accepted a write before a real P116 victim head");
            mark(t, Owner, {});
            p.held_owner.reset();
            ++n_.owner;
        } else {
            p.held_owner = oq;
        }
    }
    if (bq.valid) {
        need(bq == wanted && t.prior(Owner, n_.cycles) && !t.seen(BackReq),
             "registered projected owner retagged, realigned or fabricated its accepted old request");
        if (bit(d_.backing_req_ready, s)) {
            mark(t, BackReq, Owner);
            p.held_back_req.reset();
            ++n_.backing;
        } else {
            p.held_back_req = bq;
        }
    }
    if (fr) {
        need(t.prior(BackReq, n_.cycles) && !t.seen(FgReq)
             && d_.fg_req_beat[s] == (t.addr >> 6) && d_.fg_req_tag[s] == id
             && bit(d_.fg_req_write, s) == t.write && d_.fg_req_strobe[s] == wanted.strobe
             && unpack<64>(d_.fg_req_data[s]) == wanted.data,
             "actual P97 foreground client lost the original full beat, ID, op, strobe or data");
        if (bit(d_.fg_req_ready, s)) {
            mark(t, FgReq, BackReq);
            ++n_.foreground;
        }
    }
    if (fp) {
        need(t.prior(PhyPay, n_.cycles) && !t.seen(FgPay)
             && d_.fg_rsp_tag[s] == id && bit(d_.fg_rsp_write, s) == t.write
             && !bit(d_.fg_rsp_corrected, s) && bit(d_.fg_rsp_error, s) == t.error
             && unpack<64>(d_.fg_rsp_data[s]) == answer.data,
             "actual P97 guard returned before matching modeled completion or corrupted precise status");
        if (bit(d_.fg_rsp_ready, s)) {
            mark(t, FgPay, PhyPay);
            ++n_.fg_paid;
        }
    }
    if (br.valid) {
        need(br == answer && t.prior(FgPay, n_.cycles) && !t.seen(BackPay),
             "real P97 canonical packed answer lost exact ID/full addr, data or err/poison");
        if (bit(d_.backing_rsp_ready, s)) {
            mark(t, BackPay, FgPay);
            p.held_back_rsp.reset();
            if (t.write && t.error)
                parked_[s] = true;
            ++n_.backing_paid;
        } else {
            p.held_back_rsp = br;
        }
    }
    need(!(rr.valid && wr), "projected response owner duplicated one terminal as both READ and WRITE");
    if (rr.valid) {
        need(!t.write && rr == answer && t.prior(BackPay, n_.cycles) && !t.seen(TypedPay),
             "projected READ path substituted a WRITE, changed original identity or bypassed acceptance");
        if (bit(d_.p2_read_rsp_ready, s)) {
            mark(t, TypedPay, BackPay);
            p.held_read_rsp.reset();
            ++p.next_mem;
            ++n_.read_typed;
        } else {
            p.held_read_rsp = rr;
        }
    }
    if (wr) {
        const unsigned status = t.error ? PayBackingError : PayCommitted;
        need(t.write && t.prior(BackPay, n_.cycles) && !t.seen(TypedPay)
             && d_.write_receipt_addr[s] == t.addr && d_.write_receipt_id[s] == id
             && d_.write_receipt_partition[s] == t.part && d_.write_receipt_strobe[s] == Full
             && d_.write_receipt_status[s] == status,
             "separate projected WRITE receipt forged, relabeled or omitted genuine full-beat error/commit");
        if (bit(d_.write_receipt_ready, s)) {
            mark(t, TypedPay, BackPay);
            ++p.next_mem;
            ++n_.write_typed;
            p.wb_ingress = Never;
            if (t.error)
                ++n_.write_error;
            else
                victim_paid_[s] |= (t.addr & 64) ? 2u : 1u;
        }
    }
}
Meta Bench::metadata(unsigned s) const {
    return Meta{d_.meta_tag[s], d_.meta_partition[s], d_.meta_valid[s], d_.meta_dirty[s], d_.meta_parity[s]};
}

CacheReply Bench::response(unsigned s) const {
    return CacheReply{d_.rsp_id[s], d_.rsp_partition[s], d_.rsp_status[s], d_.rsp_way[s], d_.rsp_addr[s],
                      unpack<64>(d_.rsp_data[s]), bit(d_.rsp_dirty, s), bit(d_.rsp_ecc_ce, s), bit(d_.rsp_ecc_ue, s)};
}

void Bench::storage_snapshot() {
    for (unsigned s = 0; s < Slices; ++s) {
        for (unsigned sector = 0; sector < 2; ++sector)
            need(unpack<72>(d_.raw_codeword[s][sector]) == raw_[s][sector],
                 "actual stock SRAM row changed outside the expected bank commit");
        need(metadata(s) == meta_[s], "actual line tag/partition, both sector masks or paired parity changed unexpectedly");
        need(d_.victim_paid_mask[s] == victim_paid_[s],
             "P116 victim accounting advanced without the separately accepted exact typed commit");
        need(bit(d_.slice_parked, s) == parked_[s],
             "real slice parked without matching WRITE failure or lost sticky matched failure");
    }
}

void Bench::leaf_sample(unsigned s) {
    const bool in = bit(d_.leaf_cmd_valid, s), out = bit(d_.leaf_rsp_valid, s);
    if (!(in || out))
        return;
    auto& j = job(s);
    const auto& p = j.plan;
    need(j.captured < n_.cycles && j.next_leaf < p.leaf.size(),
         "non-qualified or unrelated command entered real resident storage");
    const auto& step = p.leaf[j.next_leaf];
    if (in) {
        need(j.leaf_in == Never && d_.leaf_cmd_op[s] == step.op
             && d_.leaf_cmd_id[s] == p.id && d_.leaf_cmd_addr[s] == p.addr
             && d_.leaf_cmd_partition[s] == p.part && d_.leaf_cmd_repl_way[s] == p.elect
             && unpack<64>(d_.leaf_cmd_data[s]) == step.input,
             "accepted original endpoint command lost exact local leaf op/address/partition/data or candidate way");
        if (step.op == Install) {
            need(!p.memory.empty() && p.memory[0].prior(TypedPay, n_.cycles)
                 && !p.memory[0].write && !p.memory[0].error,
                 "real INSTALL_CLEAN offered before a matching non-error typed READ paid its P97 slot");
        }
        if (bit(d_.leaf_cmd_ready, s)) {
            j.leaf_in = n_.cycles;
            victim_paid_[s] = 0;
            ++n_.leaf_commands;
        }
    }
    if (out) {
        need(j.leaf_in < n_.cycles && j.acked == step.bank_acks
             && d_.leaf_rsp_status[s] == step.status && d_.leaf_rsp_id[s] == p.id
             && d_.leaf_rsp_addr[s] == p.addr && d_.leaf_rsp_partition[s] == p.part
             && d_.leaf_rsp_way[s] == step.way && unpack<64>(d_.leaf_rsp_data[s]) == step.output,
             "actual P116 terminal changed selected own identity or preceded its registered bank evidence");
        if (bit(d_.leaf_rsp_ready, s)) {
            j.last_leaf = n_.cycles;
            j.leaf_in = Never;
            ++j.next_leaf;
            ++n_.leaf_results;
        }
    }
}

void Bench::bank_sample(unsigned s) {
    const unsigned ack_mask = d_.bank_rsp_valid[s];
    need(ack_mask == (bank_ack_[s] ? (1u << bank_ack_[s]->bank) : 0u),
         "real registered P116 stock bank ACK missing, unsolicited, duplicated, or on wrong bank");
    if (bank_ack_[s]) {
        const auto a = *bank_ack_[s];
        const unsigned b = a.bank;
        need(a.cycle + 1 == n_.cycles && bit(d_.bank_rsp_was_write[s], b) == a.op.write
             && !bit(d_.bank_rsp_was_scrub[s], b) && d_.bank_rsp_set[s][b] == a.set
             && d_.bank_rsp_way[s][b] == a.way
             && (a.op.write || unpack<72>(d_.bank_rsp_rdata_cw[s][b]) == encode_sram(a.op.data)),
             "real registered stock SRAM read/ACK lost precise row, op or full 576-bit Hsiao codeword");
        ++job(s).acked;
        ++n_.bank_acks;
        bank_ack_[s].reset();
    }
    const unsigned rq = d_.bank_req_valid[s];
    if (!rq) {
        need(!bit(d_.commit_fire, s), "logical cache commit without physical stock bank write");
        return;
    }

    auto& j = job(s);
    const auto& p = j.plan;
    need(j.leaf_in < n_.cycles && j.next_bank < p.bank.size() && !bank_ack_[s],
         "unowned, early or extra real paired storage-bank operation");
    const auto op = p.bank[j.next_bank];
    const unsigned set = row_set(op.addr), bank = set & 1u;
    const unsigned sector = (op.addr >> 6) & 1u, way = 2 * Way + sector;
    const unsigned row = (set >> 1) * 8 + way;
    need(rq == (1u << bank) && bit(d_.bank_req_write[s], bank) == op.write
         && !bit(d_.bank_req_is_scrub[s], bank) && bit(d_.commit_fire, s) == op.write
         && d_.bank_req_set[s][bank] == set && d_.bank_req_way[s][bank] == way
         && d_.bank_req_row[s][bank] == row,
         "real P116 stock SRAM bank/set/way bit6 or exact physical row does not match oracle");

    if (op.victim) {
        auto& x = trans(s);
        need(x.write && x.addr == op.addr && x.data == op.data
             && j.next_mem > 0 && p.memory[j.next_mem - 1].prior(TypedPay, n_.cycles)
             && !x.seen(Owner),
             "old dirty row was read before actual prior ordered backing receipt or as replacement row");
    }
    if (op.write) {
        const auto offered_cw = encode_sram(op.data);
        need(op.new_meta.has_value() && d_.bank_req_word_en[s][bank] == 0xff
             && unpack<72>(d_.bank_req_wdata_cw[s][bank]) == offered_cw,
             "stock SRAM write dropped selected exact data/parity or word-enable shard");
        need(j.next_mem == p.memory.size()
             && (p.memory.empty() || p.memory.back().prior(TypedPay, n_.cycles)),
             "new line became physically resident before exact settled old WRITE debts");
        raw_[s][sector] = offered_cw;
        meta_[s] = *op.new_meta;
        ++n_.bank_writes;
    } else {
        ++n_.bank_reads;
    }
    bank_ack_[s] = PendingBank{op, set, bank, way, n_.cycles};
    ++j.next_bank;
}

void Bench::host_sample(unsigned s) {
    const bool cmd = bit(d_.cmd_ready & d_.cmd_valid, s), val = bit(d_.rsp_valid, s);
    if (active_[s] && active_[s]->held_result)
        need(val && response(s) == *active_[s]->held_result, "held original result changed or was withdrawn");
    if (cmd) {
        auto& a = job(s);
        const auto& p = a.plan;
        need(a.captured == Never && !val && d_.cmd_op[s] == p.op && d_.cmd_addr[s] == p.addr
             && d_.cmd_id[s] == p.id && d_.cmd_partition[s] == p.part && d_.cmd_repl_way[s] == p.elect
             && unpack<64>(d_.cmd_data[s]) == p.input,
             "actual capture struck an occupied slot or lost complete offered request");
        a.captured = n_.cycles;
        ++n_.commands;
    }
    if (!val)
        return;
    auto& a = job(s);
    const auto& p = a.plan;
    need(a.captured < n_.cycles && a.next_leaf == p.leaf.size() && a.next_mem == p.memory.size()
         && a.next_bank == p.bank.size() && a.acked == p.bank.size() && !bank_ack_[s]
         && (p.leaf.empty() || a.last_leaf < n_.cycles)
         && (p.memory.empty() || p.memory.back().prior(TypedPay, n_.cycles))
         && !bit(d_.cmd_ready, s),
         "outer result appeared before exact older stock/storage/typed debt or reopened original one-slot admission");
    const CacheReply want{p.id, p.part, p.status, p.way, p.addr, p.data, p.dirty, false, false};
    need(response(s) == want, "original status, full address, owner, way, data/dirty or real ECC flags wrong");
    if (!bit(d_.rsp_ready, s)) {
        a.held_result = want;
        ++n_.result_holds;
        return;
    }
    ++n_.results;
    if (p.status == Filled)
        ++n_.fills;
    else if (p.status == Hit)
        ++n_.hits;
    else if (p.status == ReadError)
        ++n_.read_error;
    else if (p.status == PartRejected || p.status == AddrRejected || p.status == BadCmd)
        ++n_.local_rejects;
    active_[s].reset();
}

void Bench::tick() {
    d_.clk = 0;
    drive_completions();
    eval();
    if (!d_.reset) {
        need(n_.cycles < 4500 && d_.configuration_ok && d_.backing_windows_ok && d_.storage_format == ProfileRS
             && !d_.endpoint_protocol_fault && !d_.owner_protocol_fault && !d_.backing_protocol_fault
             && !d_.phy_protocol_fault && !d_.guard_protocol_fault && !d_.lane_guard_protocol_fault
             && !d_.router_protocol_fault && !d_.span_protocol_fault && !d_.patrol_protocol_fault
             && !d_.refresh_overdue,
             "exact model geometry, bounded progress or genuine protocol status changed");
        need(bool(d_.media_open) == (n_.formats && !wrong_format_)
             && bool(d_.media_format_fault) == (n_.formats && wrong_format_),
             "actual P97 registered one-shot format/mount status was forged");
        if (d_.media_format_valid && d_.media_format_ready) {
            need(!n_.formats && !d_.media_open
                 && d_.media_format == (wrong_format_ ? 0u : ProfileRS),
                 "storage mount accepted wrong bytes or granted an immediate certification");
            ++n_.formats;
        }
        for (unsigned s = 0; s < Slices; ++s) {
            leaf_sample(s);
            bank_sample(s);
            transport_sample(s);
            host_sample(s);
        }
        phy_sample();
    }
    d_.clk = 1;
    eval();
    ++n_.cycles;
    d_.clk = 0;
    eval();
    if (!d_.reset)
        storage_snapshot();
}

void Bench::start_media(bool wrong) {
    for (unsigned i = 0; i < 6; ++i)
        tick();
    wrong_format_ = wrong;
    d_.reset = 0;
    tick();
    d_.media_format = wrong ? 0 : ProfileRS;
    d_.media_format_valid = 1;
    tick();
    d_.media_format_valid = 0;
    eval();
    need(n_.formats == 1 && bool(d_.media_open) != wrong && bool(d_.media_format_fault) == wrong,
         "actual registered RS mount did not establish requested closed/open test epoch");
}

void Bench::begin(Plan p) {
    const unsigned s = p.slice;
    need(!active_[s] && !bit(d_.cmd_valid, s) && !bit(d_.rsp_valid, s) && !bit(d_.slice_parked, s),
         "fixture attempted to reuse an actually live or parked slice");
    d_.cmd_op[s] = p.op;
    d_.cmd_id[s] = p.id;
    d_.cmd_partition[s] = p.part;
    d_.cmd_addr[s] = p.addr;
    d_.cmd_repl_way[s] = p.elect;
    pack(d_.cmd_data[s], p.input);
    active_[s].emplace(std::move(p));
    d_.cmd_valid |= 1u << s;
    wait([&] { return active_[s] && active_[s]->captured != Never; },
         "original held command never received actual endpoint acceptance");
    d_.cmd_valid &= ~(1u << s);
    d_.cmd_addr[s] = 0x123400004140ULL;
    d_.cmd_id[s] ^= 0xff;
    d_.cmd_partition[s] ^= 7;
    d_.cmd_repl_way[s] ^= 3;
    pack(d_.cmd_data[s], pattern(0xee));
    eval();
}

void Bench::pay(unsigned s, unsigned hold) {
    wait([&] { return bit(d_.rsp_valid, s); }, "actual original result never became visible");
    for (unsigned n = 0; n < hold; ++n) {
        need(bit(d_.rsp_valid, s) && !bit(d_.rsp_ready, s) && !bit(d_.cmd_ready, s),
             "public result hold did not preserve one-slot backpressure");
        tick();
    }
    d_.rsp_ready |= 1u << s;
    tick();
    d_.rsp_ready &= ~(1u << s);
    eval();
    need(!active_[s] && !bit(d_.rsp_valid, s), "actual original result handshake did not retire exactly once");
}

void Bench::run(Plan p, unsigned hold) {
    const unsigned s = p.slice;
    begin(std::move(p));
    pay(s, hold);
}

bool Bench::outstanding(unsigned s, unsigned index) const {
    if (!active_[s] || index >= active_[s]->plan.memory.size())
        return false;
    const auto& t = active_[s]->plan.memory[index];
    const auto& f = flight_[stripe(t.addr)];
    return f && f->slice == s && f->index == index && t.seen(Cas) && !t.seen(PhyPay);
}

void Bench::expect_phy_held(unsigned s, unsigned index) {
    wait([&] { return outstanding(s, index); }, "intended exact real modeled PHY data command never became owed");
    const auto& t = job(s).plan.memory[index];
    need(!t.release && !bit(d_.rsp_valid, s), "held physical debt opened original public result");
}

void Bench::allow_phy(unsigned s, unsigned index) {
    need(outstanding(s, index) && !job(s).plan.memory[index].release,
         "fixture tried to release a nonexistent or previously released actual token");
    job(s).plan.memory[index].release = true;
}

void Bench::hold_phy(unsigned s, unsigned index, unsigned cycles) {
    expect_phy_held(s, index);
    const auto status = metadata(s);
    const auto row = raw_[s];
    for (unsigned n = 0; n < cycles; ++n) {
        const auto& t = job(s).plan.memory[index];
        need(outstanding(s, index) && !bit(d_.phy_cpl_valid, stripe(t.addr))
             && !bit(d_.rsp_valid, s) && !bit(d_.write_receipt_valid, s)
             && bit(d_.owner_busy, s) && bit(d_.owner_backing_owed, s) && !bit(d_.commit_fire, s) && metadata(s) == status && raw_[s] == row,
             "held physical READ/WRITE allowed early typed payment, replacement, or altered retained rows");
        if (t.write)
            ++n_.write_hold;
        else
            ++n_.read_hold;
        tick();
    }
}

void Bench::no_spawn_after_park(unsigned s) {
    need(!active_[s] && bit(d_.slice_parked, s), "matching second-write error did not leave owned slice parked");
    d_.cmd_op[s] = Read;
    d_.cmd_id[s] = 0xee;
    d_.cmd_addr[s] = U;
    d_.cmd_partition[s] = PartLo;
    d_.cmd_repl_way[s] = Way;
    pack(d_.cmd_data[s], Beat{});
    d_.cmd_valid |= 1u << s;
    for (unsigned n = 0; n < Hold; ++n) {
        eval();
        need(bit(d_.slice_parked, s) && !bit(d_.cmd_ready, s) && !bit(d_.rsp_valid, s),
             "failed accepted dirty replacement was treated as success or recovery");
        tick();
    }
}

void Bench::check_media(Wide addr, const Beat& expected) {
    need(media_.at(addr) == encode(expected),
         "modeled media updated before accepted clean exact WRITE or reverted an earlier accepted beat");
}

void Bench::check_meta(unsigned s, const Meta& expected) {
    need(metadata(s) == expected, "old paired dirty way, partition, row validity and parity diverged");
}

void Bench::closed_probe() {
    need(wrong_format_ && d_.media_format_fault && !d_.media_open,
         "wrong-first pending phase did not close the actual RS media");
    d_.cmd_valid = 3;
    for (unsigned s = 0; s < Slices; ++s) {
        d_.cmd_op[s] = Read;
        d_.cmd_id[s] = 0xab;
        d_.cmd_addr[s] = s ? H : U;
        d_.cmd_partition[s] = s ? PartHi : PartLo;
        d_.cmd_repl_way[s] = Way;
    }
    wait([&] { return n_.refresh_mask == 0xf; }, "four genuine autonomous modeled REF commands were not seen while closed");
    need(!n_.commands && !n_.owner && !n_.backing && !n_.foreground && !n_.phy_paid,
         "wrong-format epoch fabricated cache or physical demand");
}
Plan fill(unsigned s, unsigned id, Wide addr, unsigned part, unsigned elect, Status miss,
          const Beat& data, const Meta& installed) {
    return Plan{s, Read, id, part, elect, addr, {}, Filled, Way, false, data,
        {{Read, miss, miss == LineMiss ? 0u : Way, 0, {}, {}},
         {Install, Filled, Way, 1, data, {}}},
        {memory(addr, part, false, data)},
        {{true, false, addr, data, installed}}};
}

Plan hit(unsigned s, unsigned id, Wide addr, unsigned part, const Beat& data, bool dirty) {
    return Plan{s, Read, id, part, 3, addr, {}, Hit, Way, dirty, data,
        {{Read, Hit, Way, 1, {}, data}}, {}, {{false, false, addr, data, {}}}};
}

Plan store(unsigned id, Wide addr, const Beat& value, const Meta& after) {
    return Plan{0, Write, id, PartLo, 3, addr, value, Dirty, Way, true, {},
        {{Write, Dirty, Way, 1, value, {}}}, {}, {{true, false, addr, value, after}}};
}

Plan reject(unsigned id, Wide addr, unsigned part, Status status, unsigned op = Read) {
    return Plan{0, op, id, part, 1, addr, {}, status, 0, false, {}, {}, {}, {}};
}

Plan replacement(bool fail_second) {
    constexpr unsigned ID = 0xa4;
    std::vector<Transport> debt{memory(B, PartLo, false, b0)};
    std::vector<BankOp> bank;
    if (fail_second) {
        debt.push_back(memory(A, PartLo, true, a1));
        bank.push_back(BankOp{false, true, A, a1, {}});
    }
    debt.push_back(memory(U, PartLo, true, u1, fail_second, true));
    bank.push_back(BankOp{false, true, U, u1, {}});
    if (!fail_second)
        bank.push_back(BankOp{true, false, B, b0, entry(B, PartLo, 1, 0)});
    const auto status = fail_second ? WbFailed : Filled;
    return Plan{0, Read, ID, PartLo, Way, B, {}, status, Way, false, fail_second ? Beat{} : b0,
        {{Read, LineMiss, 0, 0, {}, {}},
         {Install, status, Way, unsigned(bank.size()), b0, {}}},
        std::move(debt), std::move(bank)};
}

void lower_and_upper(Bench& b) {
    b.phase("cold_lower_then_real_upper_sibling_fill");
    b.run(fill(0, 0x51, A, PartLo, Way, LineMiss, a0, entry(A, PartLo, 1, 0)));
    b.run(fill(0, 0x52, U, PartLo, 3, SiblingMiss, u0, entry(A, PartLo, 3, 0)), Hold);
    b.check_meta(0, entry(A, PartLo, 3, 0));
}

void mounted(Bench& b) {
    b.start_media();
    lower_and_upper(b);
    b.phase("independent_warm_rows_with_no_backing");
    b.run(hit(0, 0x53, U, PartLo, u0, false));
    b.run(hit(0, 0x54, A, PartLo, a0, false));
    b.phase("fixed_grant_before_actual_warm_cache");
    b.run(reject(0x55, U, PartHi, PartRejected), Hold);
    b.run(reject(0x56, A + 8, PartLo, AddrRejected));
    b.run(reject(0x57, A + 0x100000000ULL, PartLo, AddrRejected));
    b.run(reject(0x58, 0x2100, PartLo, AddrRejected));
    b.run(reject(0x59, U, PartLo, BadCmd, Install));
    b.run(hit(0, 0x5a, U, PartLo, u0, false));

    b.phase("true_upper_dirty_store_not_physical_persistence");
    b.run(store(0x5b, U, u1, entry(A, PartLo, 3, 2)), Hold);
    b.run(hit(0, 0x5c, A, PartLo, a0, false));
    b.run(hit(0, 0x5d, U, PartLo, u1, true));
    b.check_media(A, a0);
    b.check_media(U, u0);
    b.phase("real_upper_only_victim_held_at_accepted_PHY_token");
    b.begin(replacement(false));
    b.hold_phy(0, 1, Hold);
    b.check_meta(0, entry(A, PartLo, 3, 2));
    b.check_media(A, a0);
    b.check_media(U, u0);
    b.allow_phy(0, 1);
    b.pay(0, Hold);
    b.check_meta(0, entry(B, PartLo, 1, 0));
    b.check_media(A, a0);
    b.check_media(U, u1);

    b.phase("true_old_upper_refetch_and_distinct_clean_lower_refetch");
    b.run(fill(0, 0xa4, U, PartLo, Way, LineMiss, u1, entry(A, PartLo, 2, 0)));
    b.run(fill(0, 0xa5, A, PartLo, 1, SiblingMiss, a0, entry(A, PartLo, 3, 0)));
    b.check_meta(0, entry(A, PartLo, 3, 0));
    b.check_media(A, a0);
    b.check_media(U, u1);
    b.check_media(B, b0);
    const auto& n = b.counts();
    b.need(n.wb_lower == 0 && n.wb_upper == 1 && n.write_hold >= Hold && n.local_rejects == 5
           && n.fills == 5 && n.hits == 5 && !n.phy_read_error && !n.phy_write_error,
           "measured upper-only dirty victim, warmed checks or no-bypass grants did not close");
    b.finish("mounted", 5, 1);
}

void upper_read_error(Bench& b) {
    b.start_media();
    b.phase("cold_lower_valid_before_separate_upper_miss_error");
    b.run(fill(0, 0x61, A, PartLo, Way, LineMiss, a0, entry(A, PartLo, 1, 0)));
    b.phase("true_high_peer_same_id_while_real_upper_READ_is_owed");
    constexpr unsigned ID = 0xbd;
    b.begin(Plan{0, Read, ID, PartLo, 1, U, {}, ReadError, 0, false, {},
        {{Read, SiblingMiss, Way, 0, {}, {}}},
        {memory(U, PartLo, false, u0, true, true)}, {}});
    b.hold_phy(0, 0, Hold);
    b.begin(fill(1, ID, H, PartHi, Way, LineMiss, h0, entry(H, PartHi, 2, 0)));
    b.pay(1, Hold);
    b.expect_phy_held(0, 0);
    b.count_peer_during_read();
    b.check_meta(0, entry(A, PartLo, 1, 0));
    b.phase("real_matching_upper_PHY_READ_error_never_installs");
    b.allow_phy(0, 0);
    b.pay(0, Hold);
    b.check_meta(0, entry(A, PartLo, 1, 0));
    b.check_meta(1, entry(H, PartHi, 2, 0));
    b.check_media(A, a0);
    b.check_media(U, u0);
    b.check_media(H, h0);
    const auto& n = b.counts();
    b.need(n.phy_read_error == 1 && n.read_error == 1 && !n.phy_write_error && !n.write_error
           && n.peer_during_read == 1 && n.read_hold >= Hold && n.bank_writes == 2 && n.fills == 2,
           "matching real READ error or independent actual high peer did not close exact scope");
    b.finish("upper_read_error", 3, 0);
}

void second_write_failure(Bench& b) {
    b.start_media();
    lower_and_upper(b);
    b.phase("both_original_real_SRAM_rows_dirty");
    b.run(store(0x75, U, u1, entry(A, PartLo, 3, 2)));
    b.run(store(0x76, A, a1, entry(A, PartLo, 3, 3)));
    b.check_meta(0, entry(A, PartLo, 3, 3));
    b.phase("paid_real_lower_through_P97_then_hold_matching_upper_WRITE_error");
    b.begin(replacement(true));
    b.hold_phy(0, 2, Hold);
    b.check_media(A, a1);
    b.check_media(U, u0);
    b.check_meta(0, entry(A, PartLo, 3, 3));
    b.allow_phy(0, 2);
    b.pay(0, Hold);
    b.check_meta(0, entry(A, PartLo, 3, 3));
    b.check_media(A, a1);
    b.check_media(U, u0);
    b.check_media(B, b0);
    b.no_spawn_after_park(0);
    const auto& n = b.counts();
    b.need(n.wb_lower == 1 && n.wb_upper == 1 && n.write_typed == 2 && n.write_hold >= Hold
           && n.phy_write_error == 1 && n.write_error == 1 && !n.phy_read_error && !n.read_error
           && n.bank_writes == 4 && n.fills == 2,
           "second genuine write failure altered old dirty rows, committed a new row or lost first accepted modeled result");
    b.finish("second_write_failure", 3, 2);
}

void Bench::finish(const char* name, unsigned reads, unsigned writes) {
    for (unsigned i = 0; i < Hold; ++i)
        tick();
    for (unsigned s = 0; s < Slices; ++s)
        need(!active_[s] && !bank_ack_[s] && !bit(d_.rsp_valid, s),
             "unclosed original cache or stock bank debt at final witness");
    for (const auto& p : flight_)
        need(!p, "modeled physical token remained owed at final witness");
    need(n_.formats == 1 && n_.commands == n_.results && n_.leaf_commands == n_.leaf_results
         && n_.bank_reads + n_.bank_writes == n_.bank_acks
         && n_.phy_reads == reads && n_.phy_writes == writes && n_.phy_paid == reads + writes
         && n_.phy_paid == n_.owner && n_.phy_paid == n_.backing && n_.phy_paid == n_.foreground
         && n_.phy_paid == n_.fg_paid && n_.phy_paid == n_.backing_paid
         && n_.read_typed == reads && n_.write_typed == writes && n_.wb_lower + n_.wb_upper == writes,
         "real endpoint, stock bank, guarded physical and typed record acceptances did not balance");
    std::cout << "PASS p2_paired_sector_guarded_rs_storage_" << name
        << " checks=" << n_.checks << " cycles=" << n_.cycles
        << " formats=" << n_.formats << " commands=" << n_.commands << " results=" << n_.results
        << " result_holds=" << n_.result_holds << " fills=" << n_.fills << " hits=" << n_.hits
        << " local_rejects=" << n_.local_rejects
        << " leaf_commands=" << n_.leaf_commands << " leaf_results=" << n_.leaf_results
        << " bank_reads=" << n_.bank_reads << " bank_writes=" << n_.bank_writes << " bank_acks=" << n_.bank_acks
        << " owner=" << n_.owner << " backing=" << n_.backing << " foreground=" << n_.foreground
        << " phy_reads=" << n_.phy_reads << " phy_writes=" << n_.phy_writes << " phy_paid=" << n_.phy_paid
        << " fg_paid=" << n_.fg_paid << " backing_paid=" << n_.backing_paid
        << " read_typed=" << n_.read_typed << " write_typed=" << n_.write_typed
        << " phy_read_error=" << n_.phy_read_error << " phy_write_error=" << n_.phy_write_error
        << " read_error=" << n_.read_error << " write_error=" << n_.write_error
        << " wb_lower=" << n_.wb_lower << " wb_upper=" << n_.wb_upper
        << " read_hold=" << n_.read_hold << " write_hold=" << n_.write_hold
        << " peer_during_read=" << n_.peer_during_read << " refresh_mask=" << n_.refresh_mask << '\n';
    d_.final();
}

} // namespace

int main(int argc, char** argv) {
    const std::string mode = argc == 2 ? argv[1] : "";
    if (argc > 2 || (argc == 2 && mode != "--upper-read-error" && mode != "--second-write-failure"
                    && mode != "--wrong-first")) {
        std::cerr << "usage: " << argv[0] << " [--upper-read-error|--second-write-failure|--wrong-first]\n";
        return EXIT_FAILURE;
    }
    try {
        VerilatedContext ctx;
        ctx.commandArgs(argc, argv);
        ctx.assertOn(true);
        Bench b(ctx);
        if (mode == "--upper-read-error")
            upper_read_error(b);
        else if (mode == "--second-write-failure")
            second_write_failure(b);
        else if (mode == "--wrong-first") {
            b.start_media(true);
            b.closed_probe();
            b.finish("wrong_first", 0, 0);
        } else {
            mounted(b);
        }
    } catch (const std::exception& e) {
        std::cerr << "FAIL p2_paired_sector_guarded_rs_storage " << e.what() << '\n';
        return EXIT_FAILURE;
    }
    return EXIT_SUCCESS;
}
