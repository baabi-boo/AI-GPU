// SPDX-License-Identifier: Apache-2.0
//
// Isolated P133 core guard. The typed mesh-side results are model inputs.
// This does not test a real directory owner, cache, ECC, or PHY.
#include "VVX_p2_clean_paired_sector_core_guard.h"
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
constexpr std::size_t req_bits = 659, rsp_bits = 592;
constexpr std::size_t req_words = (2 * req_bits + 31) / 32;
constexpr std::size_t rsp_words = (2 * rsp_bits + 31) / 32;
constexpr unsigned p0 = 1, p1 = 2;
constexpr std::uint64_t lower = 0x2000, upper = 0x2040, remote_home = 0xffffffc0;
constexpr std::uint8_t id = 0xad;
constexpr unsigned home(std::uint64_t addr) {
    const auto g = addr >> 8;
    return unsigned((g ^ (g >> 4) ^ (g >> 9)) & 1);
}
static_assert(req_words == 42 && rsp_words == 37);
static_assert((lower >> 7) == (upper >> 7) && home(lower) == 0 && home(upper) == 0);
static_assert(home(remote_home) == 1);

CohReq gets(unsigned core, std::uint64_t addr) {
    CohReq q{};
    q.valid = true;
    q.txn_id = id;
    q.src_node = std::uint8_t(core);
    q.op = CohReqOp::COH_REQ_GETS;
    q.addr = addr;
    q.sector_mask = std::uint8_t(1u << ((addr >> 6) & 1));
    q.mig_part_id = std::uint8_t(home(addr) ? 6 : 1);
    q.qos = std::uint8_t(3 - core);
    return q;
}

CohRsp answer(const CohReq& q, bool ce = false) {
    CohRsp r{};
    r.valid = true;
    r.txn_id = q.txn_id;
    r.src_node = std::uint8_t(home(q.addr));
    r.dst_node = q.src_node;
    r.rsp_op = CohRspOp::COH_RSP_DATA_S;
    r.grant_state = MoesiStable::MOESI_S;
    r.addr = q.addr;
    r.sector_mask = q.sector_mask;
    r.ecc_ce = ce;
    for (std::size_t i = 0; i < r.data.size(); ++i)
        r.data[i] = ((i + 1) * 0x72afc58a3c180ddfULL) ^ (q.addr << 12) ^ q.src_node;
    return r;
}

struct Counts {
    unsigned cases = 0, cycles = 0, checks = 0, admitted = 0, issued = 0;
    unsigned lower_paid = 0, public_paid = 0, refused_cycles = 0;
    unsigned held_requests = 0, held_results = 0;
};

struct Seat {
    std::optional<CohReq> captured;
    bool issued = false;
    std::optional<CohRsp> received;
};

class Trial {
    VerilatedContext context_;
    VVX_p2_clean_paired_sector_core_guard dut_{&context_};
    Counts& counts_;
    const std::string_view name_;
    std::array<CohReq, 2> in_{};
    std::array<CohRsp, 2> back_{};
    std::array<Seat, 2> seat_{};
    unsigned cycle_ = 0, fault_ = 0;

    void require(bool ok, std::string_view phase, std::string_view why) {
        ++counts_.checks;
        if (!ok)
            throw std::runtime_error(std::string(name_) + " cycle " + std::to_string(cycle_)
                + " [" + std::string(phase) + "] " + std::string(why));
    }

    static bool has(unsigned mask, unsigned p) { return (mask & (1u << p)) != 0; }

    template<std::size_t Bits, std::size_t Words>
    static unsigned valid_mask(const std::uint32_t* packed) {
        return unsigned(wide_get_bits(packed, Words, Bits - 1, 1))
            | (unsigned(wide_get_bits(packed, Words, 2 * Bits - 1, 1)) << 1);
    }

    template<std::size_t Bits, std::size_t Words>
    bool full_equal(const std::array<std::uint32_t, Words>& expect, const std::uint32_t* actual) {
        for (std::size_t i = 0; i < 2 * Bits; i += 32) {
            const auto n = 2 * Bits - i < 32 ? 2 * Bits - i : 32;
            if (wide_get_bits(expect.data(), Words, i, n) != wide_get_bits(actual, Words, i, n))
                return false;
        }
        return true;
    }

    void drive_inputs() {
        wide_zero<req_words>(dut_.core_req_in.data());
        wide_zero<rsp_words>(dut_.soc_rsp_in.data());
        for (unsigned p = 0; p < 2; ++p) {
            if (in_[p].valid)
                pack_coh_req(dut_.core_req_in.data(), req_words, p * req_bits, in_[p]);
            if (back_[p].valid)
                pack_coh_rsp(dut_.soc_rsp_in.data(), rsp_words, p * rsp_bits, back_[p]);
        }
    }

    void eval(unsigned clk) {
        dut_.clk = clk;
        context_.timeInc(1);
        dut_.eval();
    }

public:
    Trial(Counts& counts, std::string_view name) : counts_(counts), name_(name) {
        ++counts_.cases;
        dut_.reset = 1;
        dut_.media_open = 0;
        dut_.slice_parked = 0;
        dut_.soc_req_ready = dut_.core_rsp_ready = 0;
        drive_inputs();
        eval(0);
        eval(1);
        eval(0);
        eval(1);
        dut_.reset = 0;
        dut_.media_open = 1;
        dut_.soc_req_ready = 3;
    }

    ~Trial() { dut_.final(); }

    void front(unsigned p, const CohReq& q) {
        require(q.valid && !in_.at(p).valid, "source", "test replaced an unaccepted request");
        in_.at(p) = q;
    }

    void back(unsigned p, const CohRsp& r) {
        require(r.valid && !back_.at(p).valid, "source", "test replaced an unaccepted terminal");
        back_.at(p) = r;
    }

    void fabric_ready(unsigned mask) { dut_.soc_req_ready = mask; }
    void host_ready(unsigned mask) { dut_.core_rsp_ready = mask; }

    // Directed expectations, all compared with real pre-edge handshakes.
    void edge(std::string_view phase, unsigned admit = 0, unsigned issue = 0,
              unsigned receive = 0, unsigned pay = 0) {
        drive_inputs();
        eval(0);
        const unsigned captured = dut_.core_req_ready & valid_mask<req_bits, req_words>(dut_.core_req_in.data());
        const unsigned sent = dut_.soc_req_ready & valid_mask<req_bits, req_words>(dut_.soc_req_out.data());
        const unsigned from_fabric = dut_.soc_rsp_ready & valid_mask<rsp_bits, rsp_words>(dut_.soc_rsp_in.data());
        const unsigned paid = dut_.core_rsp_ready & valid_mask<rsp_bits, rsp_words>(dut_.core_rsp_out.data());
        require(dut_.configuration_ok && dut_.core_protocol_fault == fault_, phase, "wrong config or per-core sticky fault");
        require(captured == admit, phase, "wrong original core request capture");
        require(sent == issue, phase, "wrong actual mesh-side request take");
        require(from_fabric == receive && dut_.soc_rsp_ready == from_fabric,
                phase, "wrong actual mesh-side terminal take");
        require(paid == pay, phase, "wrong public acceptance");
        std::array<std::uint32_t, req_words> expect_q{};
        std::array<std::uint32_t, rsp_words> expect_r{};
        unsigned busy = 0;
        for (unsigned p = 0; p < 2; ++p) {
            const auto& seat = seat_[p];
            if (seat.captured)
                busy |= 1u << p;
            if (seat.captured && !seat.issued) {
                pack_coh_req(expect_q.data(), req_words, p * req_bits, *seat.captured);
                counts_.held_requests += !has(sent, p);
            }
            if (seat.received) {
                pack_coh_rsp(expect_r.data(), rsp_words, p * rsp_bits, *seat.received);
                counts_.held_results += !has(paid, p);
            }
        }
        require(dut_.core_busy == busy, phase, "core busy not retained through exact public pay");
        require(full_equal<req_bits>(expect_q, dut_.soc_req_out.data()), phase, "original full request did not hold or route");
        require(full_equal<rsp_bits>(expect_r, dut_.core_rsp_out.data()), phase, "original full terminal did not hold or route");
        eval(1);
        for (unsigned p = 0; p < 2; ++p) {
            auto& seat = seat_[p];
            if (has(paid, p)) {
                ++counts_.public_paid;
                seat = {};
            }
            if (has(from_fabric, p)) {
                ++counts_.lower_paid;
                seat.received = back_[p];
                back_[p] = {};
            } else if (back_[p].valid) {
                fault_ |= 1u << p;
                ++counts_.refused_cycles;
            }
            if (has(sent, p)) {
                ++counts_.issued;
                seat.issued = true;
            }
            if (has(captured, p)) {
                ++counts_.admitted;
                seat.captured = in_[p];
                in_[p] = {};
            }
        }
        ++cycle_;
        ++counts_.cycles;
    }
};

void same_line(Counts& c) {
    Trial t(c, "same-line-two-halves");
    const auto a = gets(1, lower), b = gets(0, upper);
    t.fabric_ready(0);
    t.front(1, a);
    t.edge("first lower core1 job accepted", p1);
    t.front(0, b);
    t.edge("could not replace held lower offer with same ID upper peer");
    t.fabric_ready(3);
    t.edge("only true original lower mesh request can issue", 0, p1);
    t.back(1, answer(a));
    t.edge("upper blocked on exact original lower terminal take", 0, 0, p1);
    t.edge("upper still blocked after mesh-side debt paid while original result held");
    t.edge("original public result and upper request remain unchanged");
    t.host_ready(3);
    t.edge("no same-edge upper capture on older actual public pay", 0, 0, 0, p1);
    t.edge("upper same-ID exact request can capture on following edge", p0);
    t.edge("actual original upper issue is not a normalized lower request", 0, p0);
    t.back(0, answer(b, true));
    t.host_ready(0);
    t.edge("exact upper receipt accepted into independent public hold", 0, 0, p0);
    t.edge("upper address/mask/data holds with public READY low");
    t.host_ready(3);
    t.edge("only genuine upper public result pays", 0, 0, 0, p0);
    t.edge("both debts clear after their exact public payments");
}

void wrong_sibling(Counts& c) {
    for (unsigned variant : {1u, 2u, 3u}) {
        Trial t(c, variant == 1 ? "wrong-sibling-address"
                              : (variant == 2 ? "wrong-sibling-mask" : "wrong-sibling-address-and-mask"));
        const auto a = gets(1, lower), other = gets(0, remote_home);
        t.front(1, a);
        t.edge("owned lower job captures before any return", p1);
        t.edge("lower mesh request genuinely accepted", 0, p1);
        auto wrong = answer(a);
        if (variant & 1)
            wrong.addr = upper;
        if (variant & 2)
            wrong.sector_mask = 2;
        t.back(1, wrong);
        t.host_ready(3);
        t.edge("same core/home/ID cannot let wrong sibling identity pay old lower debt");
        t.front(0, other);
        t.edge("healthy other-home equal-ID requester captures with bad old head still held", p0);
        t.edge("other home truly issues while lower debt remains", 0, p0);
        t.back(0, answer(other));
        t.edge("only the exact healthy other-home terminal pays", 0, 0, p0);
        t.edge("only the exact other-home public data pays", 0, 0, 0, p0);
        t.edge("older bad head still held, no release or synthesized local result");
    }
}
} // namespace

int main(int argc, char** argv) {
    try {
        Counts c{};
        std::string_view suffix;
        if (argc == 1) {
            same_line(c);
            suffix = "same_line";
        } else if (argc == 2 && std::string_view(argv[1]) == "--wrong-sibling") {
            wrong_sibling(c);
            suffix = "wrong_sibling";
        } else {
            throw std::invalid_argument("usage: [--wrong-sibling]");
        }
        std::cout << "PASS p2_clean_paired_sector_core_guard_" << suffix
            << " checks=" << c.checks << " cycles=" << c.cycles << " cases=" << c.cases
            << " admitted=" << c.admitted << " issued=" << c.issued
            << " lower_paid=" << c.lower_paid << " public_paid=" << c.public_paid
            << " refused_cycles=" << c.refused_cycles << " held_requests=" << c.held_requests
            << " held_results=" << c.held_results << '\n';
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL p2_clean_paired_sector_core_guard: " << e.what() << '\n';
        return 1;
    }
}
