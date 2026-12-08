// SPDX-License-Identifier: Apache-2.0
// P130 isolated core guard. All modeled return records originate in this
// driver. No directory, NoC, storage, or actual ECC work is claimed.
#include "VVX_p2_upper_clean_release_core_guard.h"
#include "p2_golden_ref.h"
#include "verilated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
using namespace p2_ref;
using U64 = std::uint64_t;
constexpr std::size_t req_bits = 659, rsp_bits = 592;
constexpr std::size_t req_words = (2 * req_bits + 31) / 32;
constexpr std::size_t rsp_words = (2 * rsp_bits + 31) / 32;
constexpr unsigned left = 1, right = 2;
constexpr U64 low = 0x2040, low_neighbor = 0x20c0, high = 0xffffffc0;
constexpr U64 high_alias = 0x1'0000'2040;
constexpr std::uint8_t same_id = 0xad;
constexpr auto gets = CohReqOp::COH_REQ_GETS, puts = CohReqOp::COH_REQ_PUTS;
constexpr auto wb = CohRspOp::COH_RSP_WB_ACK, data = CohRspOp::COH_RSP_DATA_S;
constexpr auto nack = CohRspOp::COH_RSP_NACK, err = CohRspOp::COH_RSP_ERR;

constexpr unsigned home(U64 addr) {
    const U64 granule = addr >> 8;
    return unsigned((granule ^ (granule >> 4) ^ (granule >> 9)) & 1);
}
static_assert(req_words == 42 && rsp_words == 37);
static_assert(home(low) == 0 && home(low_neighbor) == 0 && home(high) == 1);
static_assert(home(high_alias) == home(low) && (high_alias & 0xffff'ffff) == low);
static_assert(high + 64 == 0x1'0000'0000);

CohReq request(unsigned port, CohReqOp op, U64 addr) {
    CohReq q{};
    q.valid = true;
    q.txn_id = same_id;
    q.src_node = std::uint8_t(port);
    q.op = op;
    q.addr = addr;
    q.sector_mask = 2;
    q.qos = std::uint8_t(3 - port);
    q.mig_part_id = std::uint8_t(home(addr) ? 6 : 1);
    return q;
}

CohRsp reply(const CohReq& q, CohRspOp op, bool ce = false) {
    CohRsp r{};
    r.valid = true;
    r.txn_id = q.txn_id;
    r.src_node = std::uint8_t(home(q.addr));
    r.dst_node = q.src_node;
    r.rsp_op = op;
    r.addr = q.addr;
    r.sector_mask = q.sector_mask;
    r.ecc_ce = ce;
    if (op == data) {
        r.grant_state = MoesiStable::MOESI_S;
        for (std::size_t i = 0; i < r.data.size(); ++i)
            r.data[i] = 0x815e20d3ac049b70ULL ^ q.addr
                ^ ((i + 1) * 0x93a8c154e6be9025ULL) ^ q.src_node;
    } else if (op == err) {
        r.poison = r.ecc_ue = true;
    }
    return r;
}

struct Stats {
    unsigned cases = 0, clocks = 0, checks = 0;
    unsigned captured = 0, issued = 0, lower_paid = 0, public_paid = 0;
    unsigned wb_paid = 0, data_paid = 0, nack_paid = 0, ue_paid = 0, ce_paid = 0;
    unsigned refused_cycles = 0, held_req_cycles = 0, held_result_cycles = 0;
};

struct Seat {
    std::optional<CohReq> request;
    bool issued = false;
    std::optional<CohRsp> result;
};

class Trial {
    VerilatedContext ctx_;
    VVX_p2_upper_clean_release_core_guard d_{&ctx_};
    Stats& stats_;
    const std::string_view name_;
    unsigned cycle_ = 0;
    unsigned expected_fault_ = 0;
    std::array<CohReq, 2> front_{};
    std::array<CohRsp, 2> back_{};
    std::array<Seat, 2> seats_{};

    void check(bool v, std::string_view why, std::string_view detail) {
        ++stats_.checks;
        if (!v)
            throw std::runtime_error(std::string(name_) + " cycle " + std::to_string(cycle_)
                + " [" + std::string(why) + "] " + std::string(detail));
    }

    static bool has(unsigned mask, unsigned p) { return (mask & (1u << p)) != 0; }

    void drive() {
        wide_zero<req_words>(d_.core_req_in.data());
        wide_zero<rsp_words>(d_.soc_rsp_in.data());
        for (unsigned p = 0; p < 2; ++p) {
            if (front_[p].valid)
                pack_coh_req(d_.core_req_in.data(), req_words, p * req_bits, front_[p]);
            if (back_[p].valid)
                pack_coh_rsp(d_.soc_rsp_in.data(), rsp_words, p * rsp_bits, back_[p]);
        }
    }

    void low_eval() {
        d_.clk = 0;
        ctx_.timeInc(1);
        d_.eval();
    }

    void rising_edge() {
        d_.clk = 1;
        ctx_.timeInc(1);
        d_.eval();
    }

    template<std::size_t Bits, std::size_t Words>
    void exact_port(const std::array<std::uint32_t, Words>& expected, const std::uint32_t* actual,
                    unsigned p, std::string_view why, std::string_view detail) {
        for (std::size_t off = 0; off < Bits; off += 32) {
            const std::size_t n = Bits - off < 32 ? Bits - off : 32;
            const auto bit = p * Bits + off;
            check(wide_get_bits(expected.data(), Words, bit, n)
                  == wide_get_bits(actual, Words, bit, n), why, detail);
        }
    }

public:
    explicit Trial(Stats& stats, std::string_view name) : stats_(stats), name_(name) {
        ++stats_.cases;
        d_.clk = 0;
        d_.reset = 1;
        d_.media_open = 0;
        d_.slice_parked = 0;
        d_.soc_req_ready = d_.core_rsp_ready = 0;
        drive();
        low_eval();
        rising_edge();
        low_eval();
        rising_edge();
        d_.reset = 0;
        d_.media_open = 1;
        d_.soc_req_ready = 3;
    }

    ~Trial() { d_.final(); }

    void offer(unsigned p, const CohReq& q) {
        check(q.valid && !front_.at(p).valid, "offer", "test attempted to change an unaccepted request");
        front_.at(p) = q;
    }

    void put(unsigned p, const CohRsp& r) {
        check(r.valid && !back_.at(p).valid, "return", "test attempted to change an unaccepted return");
        back_.at(p) = r;
    }

    void mesh_ready(unsigned mask) { d_.soc_req_ready = mask; }
    void host_ready(unsigned mask) { d_.core_rsp_ready = mask; }
    void media_open(bool opened) { d_.media_open = opened; }

    // These four masks are directed independent expectations, not requests
    // to modify the DUT: admit, actual mesh issue, accepted mesh response,
    // and public response acceptance, all measured before the rising edge.
    void edge(std::string_view why, unsigned admit = 0, unsigned issue = 0,
              unsigned lower_pay = 0, unsigned public_pay = 0) {
        drive();
        low_eval();
        check(d_.configuration_ok, why, "invalid guarded physical test profile");
        check(d_.core_protocol_fault == expected_fault_, why, "unexpected sticky refusal mask");
        const auto got_admit = unsigned(d_.core_req_ready) &
            (unsigned(front_[0].valid) | (unsigned(front_[1].valid) << 1));
        const auto got_issue = unsigned(d_.soc_req_ready) &
            (unsigned(wide_get_bits(d_.soc_req_out.data(), req_words, req_bits - 1, 1))
            | (unsigned(wide_get_bits(d_.soc_req_out.data(), req_words, 2 * req_bits - 1, 1)) << 1));
        const auto got_lower = unsigned(d_.soc_rsp_ready) &
            (unsigned(back_[0].valid) | (unsigned(back_[1].valid) << 1));
        const auto got_public = unsigned(d_.core_rsp_ready) &
            (unsigned(wide_get_bits(d_.core_rsp_out.data(), rsp_words, rsp_bits - 1, 1))
            | (unsigned(wide_get_bits(d_.core_rsp_out.data(), rsp_words, 2 * rsp_bits - 1, 1)) << 1));
        check(got_admit == admit, why, "wrong public request acceptance");
        check(got_issue == issue, why, "wrong mesh request acceptance");
        check(got_lower == lower_pay && d_.soc_rsp_ready == got_lower,
              why, "wrong lower receipt acceptance (or spurious ready)");
        check(got_public == public_pay, why, "wrong public result acceptance");
        std::array<std::uint32_t, req_words> outq{};
        std::array<std::uint32_t, rsp_words> outr{};
        unsigned expect_busy = 0;
        for (unsigned p = 0; p < 2; ++p) {
            const auto& s = seats_[p];
            if (s.request) {
                expect_busy |= 1u << p;
                if (!s.issued) {
                    pack_coh_req(outq.data(), req_words, p * req_bits, *s.request);
                    stats_.held_req_cycles += !has(got_issue, p);
                }
                if (s.result) {
                    pack_coh_rsp(outr.data(), rsp_words, p * rsp_bits, *s.result);
                    stats_.held_result_cycles += !has(got_public, p);
                }
            }
            exact_port<req_bits>(outq, d_.soc_req_out.data(), p, why, "full mesh request changed/misrouted");
            exact_port<rsp_bits>(outr, d_.core_rsp_out.data(), p, why, "full public result changed/misrouted");
        }
        check(d_.core_busy == expect_busy, why, "busy did not follow full public ownership");
        rising_edge();
        for (unsigned p = 0; p < 2; ++p) {
            auto& s = seats_[p];
            if (has(got_public, p)) {
                check(s.result.has_value(), why, "test paid without an accepted previous lower result");
                switch (s.result->rsp_op) {
                case wb: ++stats_.wb_paid; break;
                case data: ++stats_.data_paid; break;
                case nack: ++stats_.nack_paid; break;
                case err: ++stats_.ue_paid; break;
                default: check(false, why, "unexpected public response vocabulary"); break;
                }
                stats_.ce_paid += s.result->ecc_ce;
                ++stats_.public_paid;
                s = {};
            }
            if (has(got_lower, p)) {
                check(back_[p].valid && s.issued && !s.result, why, "test assumed unowned lower pay");
                s.result = back_[p];
                back_[p] = {};
                ++stats_.lower_paid;
            } else if (back_[p].valid) {
                expected_fault_ |= 1u << p;
                ++stats_.refused_cycles;
            }
            if (has(got_issue, p)) {
                check(s.request.has_value() && !s.issued, why, "test assumed unowned mesh issue");
                s.issued = true;
                ++stats_.issued;
            }
            if (has(got_admit, p)) {
                check(!s.request.has_value(), why, "test assumed capture on busy physical core");
                s.request = front_[p];
                front_[p] = {};
                ++stats_.captured;
            }
        }
        ++cycle_;
        ++stats_.clocks;
    }
};

void typed(Stats& stats) {
    // Both qualified operations pay their own success and common typed
    // failures. Alternate physical requester/home and keep the same ID.
    struct Case { CohReqOp op; CohRspOp result; bool ce; };
    constexpr std::array<Case, 8> cases{{
        {puts, wb, false}, {puts, nack, false}, {puts, err, false}, {puts, err, true},
        {gets, data, false}, {gets, data, true}, {gets, nack, false}, {gets, err, true},
    }};
    for (std::size_t i = 0; i < cases.size(); ++i) {
        Trial t(stats, "typed");
        const auto& c = cases[i];
        const unsigned p = i % 2, own = 1u << p;
        // Put requests on either physical core with the opposite actual
        // home in both directions; copying the requester into src fails.
        const auto q = request(p, c.op, p ? low : high);
        t.offer(p, q);
        t.edge("public accepted exactly one request", own);
        t.mesh_ready(3 ^ own);
        t.edge("old offer holds id/upper address/op through downstream stall");
        t.edge("continued immutable issue");
        t.mesh_ready(3);
        t.edge("actual old operation issues at mesh", 0, own);
        t.edge("no success inferred before real returned head");
        t.put(p, reply(q, c.result, c.ce));
        t.edge("exact typed return accepted independent of blocked public result", 0, 0, own);
        t.media_open(false);
        t.edge("held result remains exact if future admission closes");
        t.edge("second immutable public hold");
        t.host_ready(own);
        t.edge("actual public typed retirement", 0, 0, 0, own);
        t.edge("busy and valid clear only after retirement");
    }
}

void same_line(Stats& stats) {
    for (bool original_puts : {true, false}) {
        Trial t(stats, original_puts ? "release-first" : "read-first");
        const auto a = request(0, original_puts ? puts : gets, low);
        const auto b = request(1, original_puts ? gets : puts, low);
        t.offer(0, a);
        t.edge("older starts", left);
        t.offer(1, b);
        t.edge("same-line peer held; only older transport issues", 0, left);
        t.put(0, reply(a, original_puts ? wb : data));
        t.edge("same-line peer still held when true older home receipt pays", 0, 0, left);
        t.edge("younger same-line remains blocked after real home pay with public result held");
        t.edge("no early same-line reuse during extended public hold");
        t.host_ready(left);
        t.edge("no same-edge same-line reuse at older actual public pay", 0, 0, 0, left);
        t.edge("later edge accepts previously held exact younger operation", right);
        t.edge("younger real mesh issue after older public pay", 0, right);
        t.put(1, reply(b, original_puts ? data : wb));
        t.edge("younger exact typed home return", 0, 0, right);
        t.host_ready(3);
        t.edge("younger true public pay", 0, 0, 0, right);
        t.edge("both obligations released through actual public acceptance");
    }

    Trial t(stats, "other-line-same-home");
    const auto a = request(0, puts, low);
    const auto b = request(1, gets, low_neighbor);
    t.offer(0, a);
    t.edge("older release starts", left);
    t.offer(1, b);
    t.edge("distinct line same home blocked during older issue", 0, left);
    t.edge("distinct line same home also blocked during genuine lower debt");
    t.put(0, reply(a, wb));
    t.edge("no same-edge same-home ownership reuse", 0, 0, left);
    t.edge("different line same home accepts after older home receipt even with old public hold", right);
    t.edge("different line independent real issue", 0, right);
    t.put(1, reply(b, data));
    t.edge("peer home receipt pays while older public WB_ACK stays held", 0, 0, right);
    t.host_ready(3);
    t.edge("both independent exact public receipts retire", 0, 0, 0, 3);
    t.edge("both original obligations clear");
}

void peer_progress(Trial& t, unsigned bad_p) {
    const unsigned p = 1 - bad_p, own = 1u << p;
    const auto peer = request(p, gets, high);
    t.offer(p, peer);
    t.edge("other-home same-numeric-ID peer still accepts", own);
    t.edge("actual independent peer GETS issue", 0, own);
    t.put(p, reply(peer, data, true));
    t.edge("only legitimate peer lower data pays", 0, 0, own);
    t.host_ready(3);
    t.edge("only peer public data pays with bad original head still held", 0, 0, 0, own);
    t.edge("bad old result does not gain eligibility or clear debt");
}

void refused(Stats& stats) {
    enum class Bad { DataForRelease, AckForRead, Id, Address, LowAlias, Requester, Home, Sector,
                     AckCe, AckData, AckDirty, AckPoison, NackCe, UeMissingPoison };
    struct Case { std::string_view name; Bad kind; };
    constexpr std::array<Case, 14> cases{{
        {"data-on-puts", Bad::DataForRelease}, {"wb-on-gets", Bad::AckForRead},
        {"wrong-full-id", Bad::Id}, {"wrong-address-same-home", Bad::Address},
        {"high-alias", Bad::LowAlias}, {"wrong-requester", Bad::Requester}, {"wrong-home", Bad::Home},
        {"wrong-sector", Bad::Sector}, {"ce-wb", Bad::AckCe}, {"data-wb", Bad::AckData},
        {"dirty-wb", Bad::AckDirty}, {"poison-wb", Bad::AckPoison},
        {"ce-nack", Bad::NackCe}, {"noncanonical-ue", Bad::UeMissingPoison},
    }};
    for (std::size_t i = 0; i < cases.size(); ++i) {
        const auto& c = cases[i];
        Trial t(stats, c.name);
        const unsigned p = i % 2, own = 1u << p;
        const auto q = request(p, c.kind == Bad::AckForRead ? gets : puts, low);
        auto r = reply(q, wb);
        switch (c.kind) {
        case Bad::DataForRelease: r = reply(q, data, true); break;
        case Bad::AckForRead: break;
        case Bad::Id: r.txn_id ^= 0x80; break;
        case Bad::Address: r.addr = low_neighbor; break;
        case Bad::LowAlias: r.addr = high_alias; break;
        case Bad::Requester: r.dst_node ^= 1; break;
        case Bad::Home: r.src_node = 1; break;
        case Bad::Sector: r.sector_mask = 1; break;
        case Bad::AckCe: r.ecc_ce = true; break;
        case Bad::AckData: r.data[7] = 0x8081'0273'7485'96a7ULL; break;
        case Bad::AckDirty: r.dirty = true; break;
        case Bad::AckPoison: r.poison = true; break;
        case Bad::NackCe: r = reply(q, nack, true); break;
        case Bad::UeMissingPoison: r = reply(q, err, true); r.poison = false; break;
        }
        t.offer(p, q);
        t.edge("old request captured before supplying malformed terminal", own);
        t.edge("actual old request issued and waiting", 0, own);
        t.put(p, r);
        t.host_ready(3);
        t.edge("bad return rejected before any lower or public transfer");
        t.edge("unchanged malformed head remains unaccepted");
        peer_progress(t, p);
    }
}

void early(Stats& stats) {
    Trial t(stats, "early-wb");
    const auto q = request(0, puts, low);
    t.offer(0, q);
    t.edge("accepted release only at original core boundary", left);
    t.mesh_ready(right);
    t.edge("offered old mesh PUTS still unaccepted");
    t.put(0, reply(q, wb));
    t.edge("otherwise exact WB_ACK before debt refused, old offered request immutable");
    t.mesh_ready(3);
    t.edge("original held PUTS actually issues despite observed early return fault", 0, left);
    t.edge("same held early WB_ACK cannot retrospectively qualify via new WAIT debt");
    peer_progress(t, 0);
}
} // namespace

int main(int argc, char** argv) {
    try {
        if (argc > 2)
            throw std::invalid_argument("usage: [--same-line|--wrong|--early]");
        const std::string_view mode = argc == 1 ? "typed" : argv[1];
        Stats s{};
        std::string_view suffix;
        if (mode == "typed") { typed(s); suffix = "typed"; }
        else if (mode == "--same-line") { same_line(s); suffix = "same_line"; }
        else if (mode == "--wrong") { refused(s); suffix = "wrong"; }
        else if (mode == "--early") { early(s); suffix = "early"; }
        else throw std::invalid_argument("unknown isolated mode");
        std::cout << "PASS p2_upper_clean_release_core_guard_" << suffix
            << " checks=" << s.checks << " cycles=" << s.clocks << " cases=" << s.cases
            << " captured=" << s.captured << " issued=" << s.issued
            << " lower_paid=" << s.lower_paid << " public_paid=" << s.public_paid
            << " wb=" << s.wb_paid << " data=" << s.data_paid << " nack=" << s.nack_paid
            << " ue=" << s.ue_paid << " ce=" << s.ce_paid
            << " refused_cycles=" << s.refused_cycles
            << " held_req_cycles=" << s.held_req_cycles
            << " held_result_cycles=" << s.held_result_cycles << '\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL p2_upper_clean_release_core_guard: " << e.what() << '\n';
        return 1;
    }
}
