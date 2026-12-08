// SPDX-License-Identifier: Apache-2.0
//
// Isolated upper-sector core guard. This drives the actual RTL guard ports;
// the coherent replies at the far boundary are explicit model inputs, not
// evidence of NoC transport, cache hits, actual ECC, or physical memory.
#include "VVX_p2_upper_clean_core_guard.h"
#include "p2_golden_ref.h"
#include "verilated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <tuple>
#include <vector>

namespace {

using namespace p2_ref;
using Word = std::uint64_t;
constexpr std::size_t kReqBits = 659, kRspBits = 592;
constexpr std::size_t kReqWords = (2 * kReqBits + 31) / 32;
constexpr std::size_t kRspWords = (2 * kRspBits + 31) / 32;
constexpr unsigned kNever = std::numeric_limits<unsigned>::max();
constexpr Word kLow = 0x2040, kLowPeer = 0x20c0;
constexpr Word kHigh = 0xffffffc0, kHighPeer = 0xffffff40;
constexpr Word kEnd = 0x100000000, kAlias = kEnd + kLow;
constexpr unsigned kEqualId = 0xad;
constexpr auto kGets = CohReqOp::COH_REQ_GETS;
constexpr auto kDataS = CohRspOp::COH_RSP_DATA_S;
constexpr auto kNack = CohRspOp::COH_RSP_NACK;
constexpr auto kErr = CohRspOp::COH_RSP_ERR;
constexpr auto kI = MoesiStable::MOESI_I;
constexpr auto kS = MoesiStable::MOESI_S;

constexpr unsigned home(Word addr) {
    const Word granule = addr / 256;
    return unsigned((granule ^ (granule >> 4) ^ (granule >> 9)) & 1);
}
constexpr unsigned partition(Word addr) { return home(addr) ? 6u : 1u; }
constexpr bool bit(unsigned value, unsigned n) { return ((value >> n) & 1u) != 0; }
constexpr bool same_line(Word x, Word y) { return x / 128 == y / 128; }
static_assert(kReqWords == 42 && kRspWords == 37);
static_assert(home(kLow) == 0 && home(kLowPeer) == 0 &&
              home(kHigh) == 1 && home(kHighPeer) == 1);
static_assert(!same_line(kLow, kLowPeer) && !same_line(kHigh, kHighPeer));
static_assert(home(kAlias) == home(kLow) && (kAlias & 0xffffffffu) == kLow);
static_assert(kHigh + 64 == kEnd);

bool equal_to(const CohReq& a, const CohReq& b) {
    return std::tie(a.valid, a.txn_id, a.src_node, a.src_die, a.op, a.amo_op,
                    a.dtype, a.addr, a.sector_mask, a.wdata, a.cmp_data, a.mig_part_id, a.qos, a.poison)
        == std::tie(b.valid, b.txn_id, b.src_node, b.src_die, b.op, b.amo_op,
                    b.dtype, b.addr, b.sector_mask, b.wdata, b.cmp_data, b.mig_part_id, b.qos, b.poison);
}

bool equal_to(const CohRsp& a, const CohRsp& b) {
    return std::tie(a.valid, a.txn_id, a.src_node, a.dst_node, a.rsp_op, a.grant_state,
                    a.addr, a.data, a.sector_mask, a.dirty, a.ecc_ce, a.ecc_ue, a.poison)
        == std::tie(b.valid, b.txn_id, b.src_node, b.dst_node, b.rsp_op, b.grant_state,
                    b.addr, b.data, b.sector_mask, b.dirty, b.ecc_ce, b.ecc_ue, b.poison);
}

Sector512 data_for(unsigned seed) {
    Sector512 data{};
    for (unsigned i = 0; i < data.size(); ++i)
        data[i] = (0x561a9800ef52bc78ULL ^ (Word(seed) * 0x731258a90df10247ULL))
                  + ((i + 1) * 0xae1863fb911c087dULL);
    return data;
}

CohReq get(unsigned port, Word addr, unsigned id = kEqualId) {
    CohReq q{};
    q.valid = true;
    q.txn_id = std::uint8_t(id);
    q.src_node = std::uint8_t(port);
    q.src_die = 0;
    q.op = kGets;
    q.amo_op = L2AmoOp::L2_AMO_NONE;
    q.dtype = L2Dtype::L2_DTYPE_INT32;
    q.addr = addr;
    q.sector_mask = 2;
    q.mig_part_id = std::uint8_t(partition(addr));
    q.qos = std::uint8_t(3 - port);
    return q;
}

CohRsp result(const CohReq& q, unsigned physical_core, CohRspOp kind,
              unsigned seed = 0, bool ce = false) {
    CohRsp r{};
    r.valid = true;
    r.txn_id = q.txn_id;
    r.src_node = std::uint8_t(home(q.addr));
    r.dst_node = std::uint8_t(physical_core);
    r.rsp_op = kind;
    r.grant_state = kind == kDataS ? kS : kI;
    r.addr = q.addr;
    r.sector_mask = q.sector_mask;
    r.ecc_ce = ce;
    if (kind == kDataS)
        r.data = data_for(seed);
    if (kind == kErr)
        r.poison = r.ecc_ue = true;
    return r;
}

CohRsp local_reject(const CohReq& q, unsigned physical_core) {
    auto r = result(q, physical_core, kErr);
    r.src_node = 0; // local guard origin, not a claimed reply from the selected home
    r.ecc_ue = false;
    return r;
}

enum class State { Idle, Offer, Wait, HeldStock, HeldLocal };
struct Job {
    CohReq q;
    bool stock;
    unsigned port;
    unsigned captured = kNever, issued = kNever, ejected = kNever, paid = kNever;
};
struct Seat {
    State state = State::Idle;
    std::optional<unsigned> j;
    CohRsp rsp{};
    bool fault = false;
};
struct Counts {
    unsigned cases = 0, checks = 0, cycles = 0;
    unsigned captures = 0, issues = 0, ejections = 0, public_paid = 0;
    unsigned local_captures = 0, local_paid = 0, returned_data = 0, returned_ce = 0;
    unsigned returned_nack = 0, returned_ue = 0, req_hold = 0, rsp_hold = 0, local_hold = 0;
    unsigned same_home_block = 0, same_line_after_eject = 0, same_core_block = 0;
    unsigned both_captured = 0, both_issued = 0, both_ejected = 0, both_paid = 0;
    unsigned first_refused = 0, refused_cycles = 0, peer_after_fault = 0;

    void merge(const Counts& n) {
        cases += n.cases; checks += n.checks; cycles += n.cycles;
        captures += n.captures; issues += n.issues; ejections += n.ejections; public_paid += n.public_paid;
        local_captures += n.local_captures; local_paid += n.local_paid;
        returned_data += n.returned_data; returned_ce += n.returned_ce;
        returned_nack += n.returned_nack; returned_ue += n.returned_ue;
        req_hold += n.req_hold; rsp_hold += n.rsp_hold; local_hold += n.local_hold;
        same_home_block += n.same_home_block; same_line_after_eject += n.same_line_after_eject;
        same_core_block += n.same_core_block;
        both_captured += n.both_captured; both_issued += n.both_issued;
        both_ejected += n.both_ejected; both_paid += n.both_paid;
        first_refused += n.first_refused; refused_cycles += n.refused_cycles;
        peer_after_fault += n.peer_after_fault;
    }
};

struct Edge {
    std::array<bool, 2> capture{}, issue{}, eject{}, pay{}, refused{};
    std::array<CohRsp, 2> reply{};
};

class Bench {
    VerilatedContext context_;
    VVX_p2_upper_clean_core_guard d_{&context_};
    const std::string_view name_;
    std::array<Seat, 2> seats_{};
    std::array<std::optional<unsigned>, 2> front_{};
    std::array<std::optional<CohRsp>, 2> lower_{};
    std::vector<Job> jobs_;
    unsigned fabric_ready_ = 0, public_ready_ = 0, parks_ = 0;
    bool media_ = true;

    static bool transport(const Seat& s) {
        return s.state == State::Offer || s.state == State::Wait;
    }
    static bool has_line(const Seat& s) { return transport(s) || s.state == State::HeldStock; }

    Job& current(unsigned p) {
        require(seats_[p].j.has_value(), "sampled event lost its real physical-core request owner");
        return jobs_.at(*seats_[p].j);
    }

    void drive() {
        wide_zero<kReqWords>(d_.core_req_in.data());
        wide_zero<kRspWords>(d_.soc_rsp_in.data());
        for (unsigned p = 0; p < 2; ++p) {
            if (front_[p])
                pack_coh_req(d_.core_req_in.data(), kReqWords, p * kReqBits, jobs_.at(*front_[p]).q);
            if (lower_[p])
                pack_coh_rsp(d_.soc_rsp_in.data(), kRspWords, p * kRspBits, *lower_[p]);
        }
        d_.media_open = media_;
        d_.slice_parked = parks_;
        d_.soc_req_ready = fabric_ready_;
        d_.core_rsp_ready = public_ready_;
    }

    bool payable(unsigned p, const CohRsp& r) {
        if (!r.valid || seats_[p].state != State::Wait || seats_[p].fault)
            return false;
        const auto& q = current(p).q;
        if (r.dst_node != p || r.src_node != home(q.addr) || r.addr != q.addr ||
            r.txn_id != q.txn_id || r.sector_mask != q.sector_mask || r.dirty)
            return false;
        if (r.rsp_op == kDataS)
            return r.grant_state == kS && !r.poison && !r.ecc_ue;
        if (r.data != Sector512{} || r.grant_state != kI)
            return false;
        if (r.rsp_op == kNack)
            return !r.ecc_ce && !r.ecc_ue && !r.poison;
        return r.rsp_op == kErr && r.poison && r.ecc_ue;
    }

    Edge sample() {
        Edge e;
        require(d_.configuration_ok, "exact default or narrower mounted geometry is not configured");
        for (unsigned p = 0; p < 2; ++p) {
            auto& s = seats_[p];
            auto& peer = seats_[p ^ 1u];
            const auto qi = unpack_coh_req(d_.core_req_in.data(), kReqWords, p * kReqBits);
            const auto sr = unpack_coh_rsp(d_.soc_rsp_in.data(), kRspWords, p * kRspBits);
            const auto qo = unpack_coh_req(d_.soc_req_out.data(), kReqWords, p * kReqBits);
            const auto po = unpack_coh_rsp(d_.core_rsp_out.data(), kRspWords, p * kRspBits);
            const bool ingress = bit(d_.core_req_ready, p);
            require(qi.valid == front_[p].has_value() && (!front_[p] || equal_to(qi, jobs_.at(*front_[p]).q))
                    && sr.valid == lower_[p].has_value() && (!lower_[p] || equal_to(sr, *lower_[p])),
                    "test record changed across exact tracked packed field representation");
            require(bit(d_.core_busy, p) == (s.state != State::Idle) &&
                    bit(d_.core_protocol_fault, p) == s.fault,
                    "actual busy/fault was lost or leaked to peer");
            if (s.state != State::Idle || s.fault || sr.valid) {
                require(!ingress, "fresh ingress could steal already occupied or faulted physical core");
                if (qi.valid && s.state != State::Idle)
                    ++n.same_core_block;
            }
            e.capture[p] = qi.valid && ingress;
            if (qi.valid && jobs_.at(*front_[p]).stock) {
                if (!media_ || bit(parks_, home(qi.addr)))
                    require(!e.capture[p], "closed medium or selected parked slice accepted a real legal offer");
                if (has_line(peer)) {
                    const auto& old = current(p ^ 1u).q;
                    if (transport(peer) && home(qi.addr) == home(old.addr)) {
                        require(!e.capture[p], "same home spent new core credit before true old ejection");
                        ++n.same_home_block;
                    }
                    if (peer.state == State::HeldStock && same_line(old.addr, qi.addr)) {
                        require(!e.capture[p], "same line spent new core credit before real old public pay");
                        ++n.same_line_after_eject;
                    }
                }
            }
            require(qo.valid == (s.state == State::Offer),
                    "already accepted stock offer withdrew or unowned/malformed offer escaped");
            if (qo.valid) {
                const auto& j = current(p);
                require(j.stock && j.captured < n.cycles && j.issued == kNever && equal_to(qo, j.q),
                        "actual held stock request changed full key/control/payload");
                e.issue[p] = bit(d_.soc_req_ready, p);
                if (!e.issue[p]) ++n.req_hold;
            }
            const bool match = payable(p, sr);
            require(bit(d_.soc_rsp_ready, p) == match,
                    "modeled ejection matched the wrong home/destination/full key, wrong shape, or wrong age");
            e.eject[p] = sr.valid && bit(d_.soc_rsp_ready, p);
            e.refused[p] = sr.valid && !e.eject[p];
            if (e.eject[p]) e.reply[p] = sr;
            const bool local = s.state == State::HeldLocal;
            require(po.valid == (local || s.state == State::HeldStock),
                    "unpaid or previously owned output was synthesized, withdrawn or duplicated");
            if (po.valid) {
                const auto& j = current(p);
                require(j.paid == kNever && equal_to(po, s.rsp) &&
                        (local ? (!j.stock && j.issued == kNever && j.ejected == kNever && j.captured < n.cycles) :
                         (j.stock && j.captured < j.issued && j.issued < j.ejected && j.ejected < n.cycles)),
                        "held public response did not preserve all exact owned fields or count prior edges");
                e.pay[p] = bit(d_.core_rsp_ready, p);
                if (!e.pay[p]) {
                    if (local) ++n.local_hold;
                    else ++n.rsp_hold;
                }
                if (e.pay[p] && !local && peer.fault)
                    ++n.peer_after_fault;
            }
            require(unsigned(e.capture[p]) + unsigned(e.issue[p]) + unsigned(e.eject[p]) +
                    unsigned(e.pay[p]) <= 1, "public payment/fresh owner advanced on one edge");
        }
        if (e.capture[0] && e.capture[1]) {
            const auto& a = jobs_.at(*front_[0]);
            const auto& b = jobs_.at(*front_[1]);
            require(!a.stock || !b.stock || home(a.q.addr) != home(b.q.addr),
                    "simultaneous capture cannot create two transport owners for one home");
        }
        return e;
    }

    void advance(const Edge& e) {
        n.both_captured += e.capture[0] && e.capture[1];
        n.both_issued += e.issue[0] && e.issue[1];
        n.both_ejected += e.eject[0] && e.eject[1];
        n.both_paid += e.pay[0] && e.pay[1];
        for (unsigned p = 0; p < 2; ++p) {
            auto& s = seats_[p];
            if (e.refused[p]) {
                ++n.refused_cycles;
                if (!s.fault) ++n.first_refused;
                s.fault = true;
            }
            if (e.capture[p]) {
                require(s.state == State::Idle && !s.j && front_[p] && !s.fault,
                        "bad fresh ownership edge");
                s.j = front_[p];
                front_[p].reset();
                auto& j = current(p);
                j.captured = n.cycles;
                ++n.captures;
                if (j.stock) s.state = State::Offer;
                else {
                    ++n.local_captures;
                    s.state = State::HeldLocal;
                    s.rsp = local_reject(j.q, p);
                }
            }
            if (e.issue[p]) {
                auto& j = current(p);
                j.issued = n.cycles;
                ++n.issues;
                s.state = State::Wait;
            }
            if (e.eject[p]) {
                auto& j = current(p);
                j.ejected = n.cycles;
                ++n.ejections;
                s.state = State::HeldStock;
                s.rsp = e.reply[p];
                lower_[p].reset();
                n.returned_data += s.rsp.rsp_op == kDataS;
                n.returned_ce += s.rsp.ecc_ce;
                n.returned_nack += s.rsp.rsp_op == kNack;
                n.returned_ue += s.rsp.rsp_op == kErr;
            }
            if (e.pay[p]) {
                auto& j = current(p);
                require(j.paid == kNever, "duplicate accepted outcome");
                j.paid = n.cycles;
                ++n.public_paid;
                n.local_paid += s.state == State::HeldLocal;
                s.state = State::Idle;
                s.j.reset();
                s.rsp = CohRsp{};
            }
        }
    }

public:
    Counts n{};

    explicit Bench(std::string_view name) : name_(name) {
        n.cases = 1;
        d_.reset = 1;
        d_.clk = 0;
        media_ = false;
        drive();
        d_.eval();
        d_.clk = 1;
        d_.eval();
        ++n.cycles;
        d_.clk = 0;
        d_.eval();
        require(!d_.core_busy && !d_.core_protocol_fault && !d_.core_req_ready && !d_.soc_rsp_ready,
                "reset exposed a new capture or past debt");
        d_.reset = 0;
        media_ = true;
        eval();
    }

    ~Bench() { d_.final(); }

    void require(bool ok, std::string_view msg) {
        ++n.checks;
        if (!ok)
            throw std::runtime_error(std::string(name_) + " cycle " +
                                     std::to_string(n.cycles) + ": " + std::string(msg));
    }

    void eval() {
        d_.clk = 0;
        drive();
        d_.eval();
    }
    void step(unsigned count = 1) {
        while (count--) {
            require(n.cycles < 400, "directed test exceeded bounded clock budget");
            eval();
            const auto e = sample();
            d_.clk = 1;
            d_.eval();
            advance(e);
            ++n.cycles;
            eval();
        }
    }

    unsigned offer(const CohReq& q, unsigned p, bool stock = true) {
        require(p < 2 && q.valid && !front_[p], "test replaced a true original public request offer");
        const unsigned j = unsigned(jobs_.size());
        jobs_.push_back(Job{q, stock, p});
        front_[p] = j;
        eval();
        return j;
    }
    void lower(unsigned p, const CohRsp& r) {
        require(p < 2 && r.valid && !lower_[p], "test replaced an unaccepted downstream response");
        lower_[p] = r;
        eval();
    }
    const Job& j(unsigned i) const { return jobs_.at(i); }
    State state(unsigned p) const { return seats_.at(p).state; }
    unsigned busy() const { return d_.core_busy; }
    unsigned faults() const { return d_.core_protocol_fault; }

    void req_ready(unsigned bits) { fabric_ready_ = bits; eval(); }
    void rsp_ready(unsigned bits) { public_ready_ = bits; eval(); }
    void media(bool open, unsigned parks = 0) { media_ = open; parks_ = parks; eval(); }

    void eject(unsigned i, CohRspOp op, unsigned seed = 0, bool ce = false) {
        const auto& x = j(i);
        const unsigned p = x.port;
        require(x.issued != kNever && x.ejected == kNever && state(p) == State::Wait,
                "no frozen earlier accepted stock request before model returned");
        lower(p, result(x.q, p, op, seed, ce));
        step();
        require(j(i).ejected != kNever && state(p) == State::HeldStock,
                "good modeled reply was not actually accepted");
    }
    void pay(unsigned i, unsigned delay = 0) {
        const bool legal = j(i).stock;
        const unsigned p = j(i).port;
        require(state(p) == (legal ? State::HeldStock : State::HeldLocal) && j(i).paid == kNever &&
                seats_[p].j == i, "test tried to pay without original registered public result");
        step(delay);
        rsp_ready(1u << p);
        step();
        rsp_ready(0);
        require(j(i).paid != kNever && state(p) == State::Idle,
                "original public result was not exactly paid");
    }
    void issue(unsigned i, unsigned hold = 0) {
        const unsigned p = j(i).port;
        require(j(i).captured != kNever && j(i).issued == kNever && state(p) == State::Offer,
                "request never truly booked its original registered offer");
        if (hold) {
            req_ready(0);
            step(hold);
        }
        req_ready(1u << p);
        step();
        req_ready(0);
        require(j(i).issued != kNever && state(p) == State::Wait,
                "earlier offer could not eventually pay real modeled downstream");
    }
    void transact(unsigned jx, CohRspOp op, unsigned seed = 0, bool ce = false) {
        step();
        issue(jx);
        eject(jx, op, seed, ce);
        pay(jx, 2);
    }
    void reject(unsigned p, const CohReq& q, unsigned delay) {
        const unsigned before = n.issues;
        const unsigned k = offer(q, p, false);
        step();
        pay(k, delay);
        require(n.issues == before && j(k).ejected == kNever && j(k).issued == kNever,
                "locally refused packet touched downstream transport");
    }
    void close(unsigned unresolved = 0, unsigned terminal_faults = 0) {
        require(!front_[0] && !front_[1], "case withdrew a real source offer rather than completing or keeping it");
        require(busy() == unresolved && faults() == terminal_faults,
                "wrong terminal physical-owner or fault mask");
        for (unsigned p = 0; p < 2; ++p) {
            require(lower_[p].has_value() == bit(terminal_faults, p),
                    "rejected head was consumed or silently dropped in fixture");
            require(state(p) == (bit(unresolved, p) ? State::Wait : State::Idle),
                    "negative needs actual retained old lower debt when unresolved");
        }
        for (const auto& job : jobs_) {
            require(job.captured != kNever, "expected fixture owner was never actually accepted");
            if (job.stock && job.paid == kNever) {
                require(bit(unresolved, job.port) && job.issued != kNever && job.ejected == kNever,
                        "unresolved case fabricated closure or omitted genuine older issue");
            } else if (job.stock) {
                require(job.captured < job.issued && job.issued < job.ejected && job.ejected < job.paid,
                        "normal stock result did not follow independently paid edges");
            } else {
                require(job.issued == kNever && job.ejected == kNever && job.captured < job.paid &&
                        job.paid != kNever, "unexpected local result provenance");
            }
        }
    }
};

template <class Body>
void run(Counts& total, std::string_view label, Body body) {
    Bench b(label);
    body(b);
    total.merge(b.n);
}

void crossed(Counts& total) {
    run(total, "crossed equal IDs, old public hold and later reuse", [](Bench& b) {
        const auto high = b.offer(get(0, kHigh), 0);
        const auto low = b.offer(get(1, kLow), 1);
        b.step();
        b.require(b.j(high).captured == b.j(low).captured && b.n.both_captured == 1,
                  "disjoint homes were not allowed to acquire together with equal numeric ID");
        b.step(6);
        b.req_ready(3);
        b.step();
        b.req_ready(0);
        b.require(b.j(high).issued == b.j(low).issued && b.n.both_issued == 1,
                  "actual independent lower issue edges did not overlap");
        b.eject(high, kDataS, 0xe2, true);
        b.step(5);
        b.require(b.j(low).ejected == kNever && b.j(high).paid == kNever &&
                  b.state(1) == State::Wait && b.state(0) == State::HeldStock,
                  "ejection of one equal ID spent or unlocked the other");
        const auto warm = b.offer(get(0, kHigh), 0);
        b.eject(low, kDataS, 0x31);
        b.pay(low, 3);
        b.require(b.j(warm).captured == kNever && b.j(high).paid == kNever,
                  "peer retirement spent held older identity or opened the old core");
        b.pay(high, 3);
        b.require(b.j(warm).captured == kNever, "same-edge own public payment reused core slot");
        b.transact(warm, kDataS, 0xe2);
        b.require(b.j(warm).captured > b.j(high).paid,
                  "equal-ID same-address successor was not a genuinely fresh legal request");
        // The returned bytes model a warm source, not a real cache hit here.
        const auto c = b.offer(get(0, kLowPeer, 0xf1), 0);
        const auto d = b.offer(get(1, kHighPeer, 0xf1), 1);
        b.step();
        b.req_ready(3);
        b.step();
        b.req_ready(0);
        b.lower(0, result(b.j(c).q, 0, kDataS, 0x91));
        b.lower(1, result(b.j(d).q, 1, kDataS, 0x76, true));
        b.step();
        b.step(5);
        b.rsp_ready(3);
        b.step();
        b.rsp_ready(0);
        b.require(b.n.captures == 5 && b.n.issues == 5 && b.n.ejections == 5 &&
                  b.n.public_paid == 5 && b.n.both_captured == 2 && b.n.both_issued == 2 &&
                  b.n.both_ejected == 1 && b.n.both_paid == 1 &&
                  b.n.same_core_block >= 6 && b.n.req_hold >= 12 && b.n.rsp_hold >= 10,
                  "the oracle missed simultaneous exact streams or earlier irrevocable holds");
        b.close();
    });
}

void home_round(Bench& b, Word addr0, Word addr1, unsigned winner, unsigned id) {
    b.require(home(addr0) == home(addr1) && !same_line(addr0, addr1),
              "test did not choose two different directory lines on the same home");
    const std::array jobs{b.offer(get(0, addr0, id), 0), b.offer(get(1, addr1, id), 1)};
    const auto first = jobs[winner], other = jobs[winner ^ 1u];
    b.step();
    b.require(b.j(first).captured == b.n.cycles - 1 && b.j(other).captured == kNever,
              "initial same-home tie did not produce the expected single actual winner");
    b.issue(first, 4);
    b.step(5);
    b.require(b.j(other).captured == kNever, "a merely issued old request released home transport");
    b.eject(first, kDataS, 0x183 + winner);
    b.require(b.j(other).captured == kNever, "home reused on the same old ejection edge");
    b.step();
    b.require(b.j(other).captured > b.j(first).ejected && b.j(other).captured != kNever &&
              b.j(first).paid == kNever && b.state(winner) == State::HeldStock,
              "different same-home line could not start through a separate paid transport");
    b.issue(other);
    b.eject(other, kDataS, 0x42 + winner);
    b.pay(other, 4);
    b.require(b.j(first).paid == kNever && b.state(winner) == State::HeldStock,
              "second accepted home transaction replaced the earlier physical core hold");
    b.pay(first, 3);
    b.require(b.j(other).paid < b.j(first).paid, "second public result paid only after unnecessary global release");
}

void same_home(Counts& total) {
    run(total, "different-line same-home arbitration, both actual priority turns", [](Bench& b) {
        home_round(b, kLow, kLowPeer, 0, 0xc3);
        b.transact(b.offer(get(0, kHigh, 0x9d), 0), kDataS, 0x77);
        home_round(b, kHigh, kHighPeer, 1, 0xa4);
        b.require(b.n.captures == 5 && b.n.issues == 5 && b.n.ejections == 5 &&
                  b.n.public_paid == 5 && b.n.same_home_block >= 18 &&
                  b.n.same_line_after_eject == 0 && b.n.both_captured == 0,
                  "same-home proof missed transport lifetime or falsely claimed a line dependency");
        b.close();
    });
}

void same_line(Counts& total) {
    run(total, "same full 128-byte line remains held beyond ejection", [](Bench& b) {
        for (unsigned winner = 0; winner < 2; ++winner) {
            const Word addr = winner ? kHigh : kLow;
            const unsigned old_id = 0xd8 + winner;
            const std::array jobs{b.offer(get(0, addr, old_id), 0), b.offer(get(1, addr, old_id), 1)};
            const unsigned first = jobs[winner], later = jobs[winner ^ 1u];
            b.step();
            b.require(b.j(first).captured == b.n.cycles - 1 && b.j(later).captured == kNever,
                      "one same-line request did not actually win");
            b.issue(first, 2);
            b.eject(first, kDataS, 0x987 + winner);
            b.step(8);
            b.require(b.j(later).captured == kNever && b.j(first).paid == kNever,
                      "true old ejection was confused with the last public line owner");
            b.pay(first, 1);
            b.require(b.j(later).captured == kNever,
                      "same-line peer reused capacity during old public payment");
            b.transact(later, kDataS, 0x987 + winner);
            b.require(b.j(later).captured > b.j(first).paid && b.j(later).captured != kNever,
                      "line did not reopen at a distinct later legal clock");
        }
        b.require(b.n.captures == 4 && b.n.issues == 4 && b.n.ejections == 4 &&
                  b.n.public_paid == 4 && b.n.same_line_after_eject >= 20,
                  "same-line proof never held both legitimate peer turns");
        b.close();
    });
}

struct ReqBad {
    std::string_view name;
    void (*mutate)(CohReq&);
};

constexpr std::array<ReqBad, 23> kBadRequest{{
    {"lower aligned address with upper mask", [](CohReq& q) { q.addr ^= 0x40; }},
    {"unaligned upper with upper mask", [](CohReq& q) { q.addr |= 1; }},
    {"upper with lower sector mask", [](CohReq& q) { q.sector_mask = 1; }},
    {"upper with both sectors", [](CohReq& q) { q.sector_mask = 3; }},
    {"zero sector mask", [](CohReq& q) { q.sector_mask = 0; }},
    {"GETM", [](CohReq& q) { q.op = CohReqOp::COH_REQ_GETM; }},
    {"PUTS", [](CohReq& q) { q.op = CohReqOp::COH_REQ_PUTS; }},
    {"PUTM", [](CohReq& q) { q.op = CohReqOp::COH_REQ_PUTM; }},
    {"UPGRADE", [](CohReq& q) { q.op = CohReqOp::COH_REQ_UPGRADE; }},
    {"ATOMIC", [](CohReq& q) { q.op = CohReqOp::COH_REQ_ATOMIC; }},
    {"FLUSH", [](CohReq& q) { q.op = CohReqOp::COH_REQ_FLUSH_INV; }},
    {"remote D2D forward", [](CohReq& q) { q.op = CohReqOp::COH_REQ_D2D_FWD; }},
    {"wrong trusted partition", [](CohReq& q) { q.mig_part_id = 6; }},
    {"wrong immutable source core", [](CohReq& q) { q.src_node ^= 1; }},
    {"upper bits alias if source narrowed", [](CohReq& q) { q.src_node |= 16; }},
    {"wrong immutable source die", [](CohReq& q) { q.src_die = 1; }},
    {"poisoned original GETS", [](CohReq& q) { q.poison = true; }},
    {"GETS with nonzero write tail", [](CohReq& q) { q.wdata[7] = 0x100000000; }},
    {"GETS with nonzero compare payload", [](CohReq& q) { q.cmp_data = 0x8000000000000010ULL; }},
    {"GETS with nonzero AMO", [](CohReq& q) { q.amo_op = L2AmoOp::L2_AMO_ADD; }},
    {"unsupported dtype", [](CohReq& q) { q.dtype = L2Dtype::L2_DTYPE_INT64; }},
    {"high above aperture and aliases actual low beat", [](CohReq& q) { q.addr = kAlias; }},
    {"fully aligned outside configured grants", [](CohReq& q) { q.addr = 0x2840; }}
}};

void admission(Counts& total) {
    run(total, "cold legal vs local malformed and late park of already paid offer", [](Bench& b) {
        b.media(false);
        const auto cold = b.offer(get(1, kLow, 0x9b), 1);
        auto req = get(0, kHigh, 0x9b);
        req.op = CohReqOp::COH_REQ_GETM;
        const auto local = b.offer(req, 0, false);
        b.step();
        b.require(b.j(cold).captured == kNever && b.j(local).captured != kNever,
                  "legal cold guard crossed mount or the inert local correction was not independent");
        b.pay(local, 6);
        b.require(b.j(cold).captured == kNever && b.n.issues == 0 &&
                  b.n.local_paid == 1, "cold local denial leaked real lower transport");
        b.media(true, 1); // home 0 actually parked, not a global fabric stop
        b.step(4);
        const auto high = b.offer(get(0, kHigh, 0x9b), 0);
        b.transact(high, kDataS, 0x431);
        b.require(b.j(cold).captured == kNever && b.j(high).paid != kNever,
                  "healthy physical other home could not pass a parked peer");
        b.media(true, 0);
        b.step();
        b.require(b.j(cold).captured != kNever, "same original legal held offer never opened");
        // As a boundary adversary, lose both admission predicates after the
        // old accepted request. No claim that mounted RS can cold-unmount.
        b.media(false, 3);
        b.issue(cold, 6);
        b.eject(cold, kNack);
        b.pay(cold, 4);
        b.require(b.n.captures == 3 && b.n.issues == 2 && b.n.ejections == 2 &&
                  b.n.public_paid == 3 && b.n.local_paid == 1 &&
                  b.n.returned_nack == 1 && b.n.req_hold >= 6,
                  "old irrevocable offer or matching receipt was gated by fresh media/park");
        b.close();
    });
    for (unsigned i = 0; i < kBadRequest.size(); ++i) {
        const auto bad = kBadRequest[i];
        run(total, bad.name, [i, bad](Bench& b) {
            const unsigned p = i & 1;
            auto q = get(p, kLow, 0x80 + i);
            bad.mutate(q);
            b.reject(p, q, 3);
            b.require(b.n.captures == 1 && b.n.local_paid == 1 &&
                      b.n.issues == 0 && b.n.ejections == 0 &&
                      b.n.public_paid == 1 && b.n.local_hold == 3,
                      "single malformed request either failed typed local rejection or reached the fabric");
            b.close();
        });
    }
}

void typed(Counts& total) {
    run(total, "shared DATA, modeled clean NACK and genuine-typed UE distinct", [](Bench& b) {
        b.transact(b.offer(get(0, kHigh, 0xa1), 0), kDataS, 0x629);
        b.transact(b.offer(get(1, kLow, 0xa1), 1), kDataS, 0x392, true);
        b.transact(b.offer(get(0, kHighPeer, 0xa1), 0), kNack);
        b.transact(b.offer(get(1, kLow, 0xa1), 1), kErr);
        b.transact(b.offer(get(0, kHigh, 0xa1), 0), kErr, 0, true);
        b.require(b.n.captures == 5 && b.n.issues == 5 && b.n.ejections == 5 &&
                  b.n.public_paid == 5 && b.n.returned_data == 2 && b.n.returned_ce == 2 &&
                  b.n.returned_nack == 1 && b.n.returned_ue == 2 && b.n.local_paid == 0,
                  "accepted canonical typed schema was collapsed or reinterpreted");
        b.close();
    });
}

struct RspBad {
    std::string_view name;
    CohRspOp base;
    void (*mutate)(CohRsp&);
};
constexpr std::array<RspBad, 22> kBadResponse{{
    {"same ID, wrong actual home", kDataS, [](CohRsp& r) { r.src_node ^= 1; }},
    {"same ID, high bits of source", kDataS, [](CohRsp& r) { r.src_node |= 16; }},
    {"same ID, wrong core destination", kDataS, [](CohRsp& r) { r.dst_node ^= 1; }},
    {"same ID, high bits of destination", kDataS, [](CohRsp& r) { r.dst_node |= 16; }},
    {"same address, wrong full numeric ID", kDataS, [](CohRsp& r) { r.txn_id ^= 0x80; }},
    {"same ID, untruncated high full address alias", kDataS, [](CohRsp& r) { r.addr |= kEnd; }},
    {"same ID and whole line, wrong actual address bit6", kDataS, [](CohRsp& r) { r.addr ^= 0x40; }},
    {"same ID and address, wrong sector mask", kDataS, [](CohRsp& r) { r.sector_mask = 1; }},
    {"same ID, DATA_E is not Shared", kDataS, [](CohRsp& r) {
        r.rsp_op = CohRspOp::COH_RSP_DATA_E; r.grant_state = MoesiStable::MOESI_E;
    }},
    {"DATA_S with wrong grant", kDataS, [](CohRsp& r) { r.grant_state = kI; }},
    {"DATA_S dirty", kDataS, [](CohRsp& r) { r.dirty = true; }},
    {"DATA_S poisoned", kDataS, [](CohRsp& r) { r.poison = true; }},
    {"DATA_S UE", kDataS, [](CohRsp& r) { r.ecc_ue = true; }},
    {"NACK poisoned as if actual NoC sent a bad schema", kNack, [](CohRsp& r) { r.poison = r.ecc_ue = true; }},
    {"NACK claims CE", kNack, [](CohRsp& r) { r.ecc_ce = true; }},
    {"NACK claims dirty", kNack, [](CohRsp& r) { r.dirty = true; }},
    {"NACK carries data", kNack, [](CohRsp& r) { r.data[7] = 1; }},
    {"ERR missing UE", kErr, [](CohRsp& r) { r.ecc_ue = false; }},
    {"ERR missing poison", kErr, [](CohRsp& r) { r.poison = false; }},
    {"ERR dirty", kErr, [](CohRsp& r) { r.dirty = true; }},
    {"ERR carries data", kErr, [](CohRsp& r) { r.data[0] = 1; }},
    {"original write ACK cannot pay a GETS", kNack, [](CohRsp& r) { r.rsp_op = CohRspOp::COH_RSP_WB_ACK; }}
}};

void wrong_head(Counts& total) {
    for (unsigned i = 0; i < kBadResponse.size(); ++i) {
        const auto bad = kBadResponse[i];
        run(total, bad.name, [i, bad](Bench& b) {
            const unsigned p = i & 1, other = p ^ 1u;
            const auto old = b.offer(get(p, kHigh), p);
            b.step();
            b.issue(old);
            auto r = result(b.j(old).q, p, bad.base, 0x28c);
            bad.mutate(r);
            b.lower(p, r);
            b.step(4);
            b.require(b.faults() == (1u << p) && b.j(old).ejected == kNever,
                      "bad reply stole or globally quarantined owned transport");
            b.transact(b.offer(get(other, kLow), other), kDataS, 0xff);
            b.step(3);
            b.require(b.j(old).paid == kNever && b.n.issues == 2 &&
                      b.n.ejections == 1 && b.n.public_paid == 1 &&
                      b.n.first_refused == 1 && b.n.peer_after_fault == 1,
                      "a held malformed reply was upgraded or prevented a healthy physical peer");
            b.close(1u << p, 1u << p);
        });
    }
}

void early_head(Counts& total) {
    run(total, "unsolicited exact-looking return while idle", [](Bench& b) {
        b.lower(1, result(get(1, kLow), 1, kDataS, 0x19d));
        b.step(4);
        b.require(b.busy() == 0 && b.faults() == 2 && b.n.captures == 0 &&
                  b.n.issues == 0 && b.n.ejections == 0,
                  "unsolicited lower request was interpreted as owned public data");
        b.transact(b.offer(get(0, kHigh), 0), kDataS, 0x515);
        b.require(b.n.peer_after_fault == 1 && b.n.public_paid == 1,
                  "unsolicited head quarantined healthy peer");
        b.close(0, 2);
    });
    for (const bool first_issue_edge : {false, true}) {
        run(total, first_issue_edge ? "early exact head on first SOC issue edge" :
                                      "old offered request and unchanged premature head",
            [first_issue_edge](Bench& b) {
                const auto i = b.offer(get(1, kLow), 1);
                b.step();
                b.step(4); // stock offer actually stalls before lower ready
                b.lower(1, result(b.j(i).q, 1, kDataS, 0x181));
                if (!first_issue_edge) {
                    b.step(4);
                    b.require(b.j(i).issued == kNever && b.faults() == 2 && b.state(1) == State::Offer,
                              "pre-issue refusal removed old irreplaceable request");
                }
                b.issue(i);
                b.require(b.faults() == 2 && b.state(1) == State::Wait &&
                          b.j(i).ejected == kNever && b.j(i).paid == kNever,
                          "same-edge/previously refused head was paid when true old issue came");
                b.step(6);
                b.transact(b.offer(get(0, kHigh), 0), kDataS, 0x3cc);
                b.require(b.n.captures == 2 && b.n.issues == 2 && b.n.ejections == 1 &&
                          b.n.public_paid == 1 && b.n.first_refused == 1 &&
                          b.n.refused_cycles >= 8 && b.n.peer_after_fault == 1,
                          "early matched head was reconsidered or alias-blocked unrelated core");
                b.close(2, 2);
            });
    }
}

void held_result(Counts& total) {
    for (const bool stock : {true, false}) {
        run(total, stock ? "late duplicate cannot retract paid stock ejection" :
                          "late unexpected stock type cannot retract inert local rejection",
            [stock](Bench& b) {
                auto q = get(0, kHigh, 0x33);
                if (!stock) q.op = CohReqOp::COH_REQ_GETM;
                const auto old = b.offer(q, 0, stock);
                b.step();
                if (stock) {
                    b.issue(old);
                    b.eject(old, kDataS, 0xa91, true);
                }
                b.step(6);
                b.lower(0, result(q, 0, kDataS, stock ? 0xa91 : 0xc52, stock));
                b.step(4);
                b.require(b.faults() == 1 && b.j(old).paid == kNever &&
                          b.state(0) == (stock ? State::HeldStock : State::HeldLocal),
                          "late raw refusal withdrew or replaced held original public result");
                b.transact(b.offer(get(1, kLow, 0x33), 1), kDataS, 0xf3);
                b.require(b.n.peer_after_fault == 1 && b.j(old).paid == kNever,
                          "healthy peer and held old original could not progress independently");
                b.pay(old, 4);
                b.step(3);
                b.require(b.n.public_paid == 2 && b.n.ejections == (stock ? 2u : 1u) &&
                          b.n.local_paid == (stock ? 0u : 1u) && b.n.first_refused == 1,
                          "late duplicate was counted as an extra real ejection/public response");
                b.close(0, 1);
            });
    }
    run(total, "inert local lower sibling does not reserve a peer's live upper line", [](Bench& b) {
        const auto old = b.offer(get(1, kLow, 0x5f), 1);
        b.step();
        b.step(3);
        auto sibling = get(0, kLow, 0x5f);
        sibling.addr ^= 0x40;
        sibling.sector_mask = 1;
        const auto local = b.offer(sibling, 0, false);
        b.step();
        b.require(b.j(local).captured != kNever && b.state(1) == State::Offer &&
                  b.j(old).issued == kNever && b.n.issues == 0,
                  "local denial consumed or waited on unrelated upper-owner transport");
        b.issue(old, 3);
        b.eject(old, kDataS, 0xbc1);
        b.pay(old, 4);
        b.require(b.j(local).paid == kNever && b.n.ejections == 1,
                  "healthy upper payment overwrote original held local ERR");
        b.pay(local, 4);
        b.close();
    });
}

using Exercise = void (*)(Counts&);
struct Mode { std::string_view argv, suffix; unsigned cases; Exercise test; };

constexpr std::array<Mode, 8> kModes{{
    {"", "crossed", 1, crossed},
    {"--same-home", "same_home", 1, same_home},
    {"--same-line", "same_line", 1, same_line},
    {"--admission", "admission", 24, admission},
    {"--typed", "typed", 1, typed},
    {"--wrong-head", "wrong_head", 22, wrong_head},
    {"--early-head", "early_head", 3, early_head},
    {"--held-result", "held_result", 3, held_result}
}};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc > 2) {
        std::cerr << "expected zero or one upper guard test option\n";
        return 2;
    }
    const std::string_view arg = argc == 2 ? argv[1] : "";
    for (const auto& mode : kModes) {
        if (arg != mode.argv) continue;
        try {
            Counts n;
            mode.test(n);
            if (n.cases != mode.cases) throw std::runtime_error("directed case inventory changed");
            std::cout << "PASS p2_upper_clean_core_guard_" << mode.suffix
                      << " checks=" << n.checks << " cycles=" << n.cycles << " cases=" << n.cases
                      << " captures=" << n.captures << " issues=" << n.issues << " ejections=" << n.ejections
                      << " public_paid=" << n.public_paid << " local_captures=" << n.local_captures
                      << " local_paid=" << n.local_paid << " returned_data=" << n.returned_data
                      << " returned_ce=" << n.returned_ce << " returned_nack=" << n.returned_nack
                      << " returned_ue=" << n.returned_ue << " request_hold=" << n.req_hold
                      << " response_hold=" << n.rsp_hold << " local_hold=" << n.local_hold
                      << " same_home_block=" << n.same_home_block << " same_line_after_eject=" << n.same_line_after_eject
                      << " same_core_block=" << n.same_core_block << " both_captured=" << n.both_captured
                      << " both_issued=" << n.both_issued << " both_ejected=" << n.both_ejected
                      << " both_paid=" << n.both_paid << " first_refused=" << n.first_refused
                      << " refused_cycles=" << n.refused_cycles << " peer_after_fault=" << n.peer_after_fault << '\n';
            return 0;
        } catch (const std::exception& e) {
            std::cerr << "FAIL p2_upper_clean_core_guard_" << mode.suffix << " " << e.what() << '\n';
            return 1;
        }
    }
    std::cerr << "unknown P129 unit mode: " << arg << '\n';
    return 2;
}
