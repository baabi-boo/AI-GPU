// SPDX-License-Identifier: Apache-2.0
//
// Hold the one actual native slot on lane 0 with an accepted PHY read.
// Offer a second lane-0 READ before any peers and observe native VALID
// without READY, not just a late PHY reply. The shared-guard control gets
// the same sequence without any fake clock, request, or result.
#include "Vtb_hbm3e_banked_guard_capacity_top.h"
#include "verilated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr unsigned channels = 4, all = 15, peer_mask = 14;
constexpr unsigned wait_budget = 300, cycle_budget = 1200, minimum_hold = 9;
constexpr unsigned row = 0x4a1f, bank = 3, column = 0x31;
constexpr unsigned common = (row * 8 + bank) * 64 + column, blocked_local = common + 1;
constexpr unsigned old_tag = 0x93, second_tag = 0x6c;
constexpr unsigned global(unsigned local, unsigned lane) { return (local << 2) | lane; }
static_assert((common >> 23) == 1 && column + 1 < 64 && global(common, 3) < (1u << 26));
enum JobId { Old, Blocker, Peer1, Peer2, Peer3, Count };
enum PhyOp { Act, Pre, Rd, Wr, Ref };
bool bit(unsigned bits, unsigned n) { return (bits >> n) & 1u; }

Beat pattern(unsigned seed) {
    Beat data{};
    for (unsigned i = 0; i < data.size(); ++i)
        data[i] = Byte((seed * 83 + 61 * i) ^ (i * i + 3 * (i >> 2)));
    return data;
}

// Independent extended-Hamming parity checks over the modeled codeword.
Code encode(const Beat& data) {
    Code code{};
    for (unsigned w = 0; w < 8; ++w) {
        std::array<bool, 73> h{};
        unsigned j = 0;
        for (unsigned p = 1; p <= 71; ++p) if (p & (p - 1)) {
            h[p] = bit(data[8 * w + j / 8], j % 8);
            ++j;
        }
        for (unsigned mask = 1; mask <= 64; mask <<= 1)
            for (unsigned p = 1; p <= 71; ++p)
                if (p != mask && (mask & p)) h[mask] ^= h[p];
        for (unsigned p = 1; p <= 71; ++p) h[72] ^= h[p];
        for (unsigned p = 0; p < 72; ++p)
            if (h[p + 1]) code[9 * w + p / 8] |= Byte(1u << (p % 8));
    }
    return code;
}

template <std::size_t N, typename Wide>
std::array<Byte, N> bytes(const Wide& in) {
    std::array<Byte, N> out{};
    for (std::size_t i = 0; i < N; ++i) out[i] = Byte(in[i / 4] >> (8 * (i % 4)));
    return out;
}
template <std::size_t N, typename Wide>
void pack(Wide& out, const std::array<Byte, N>& in) {
    static_assert(N % 4 == 0);
    for (std::size_t i = 0; i < N; i += 4)
        out[i / 4] = Word(in[i]) | Word(in[i + 1]) << 8 | Word(in[i + 2]) << 16 | Word(in[i + 3]) << 24;
}

struct Job { unsigned client, lane, local, tag; Beat expected; };
std::array<Job, Count> plan() {
    return {{
        {0, 0, common, old_tag, pattern(0x17)}, {0, 0, blocked_local, second_tag, pattern(0x38)},
        {1, 1, common, old_tag, pattern(0x52)}, {2, 2, common, old_tag, pattern(0x73)},
        {3, 3, common, old_tag, pattern(0xb6)},
    }};
}
struct JobState {
    bool host_admitted = false, native_admitted = false, cas = false;
    bool phy_return = false, native_return = false, host_return = false;
    unsigned native_tag = 0, phy_token = 0;
};
struct NativeOffer {
    bool write;
    unsigned local, tag;
    Beat data;
    bool operator==(const NativeOffer& q) const {
        return write == q.write && local == q.local && tag == q.tag && data == q.data;
    }
};
struct MediaDebt { unsigned id, token, due; };
struct Counts {
    unsigned host_admit = 0, native_admit = 0, phy_reads = 0;
    unsigned host_return = 0, native_return = 0, phy_return = 0;
    unsigned blocked_edges = 0, capacity_edges = 0, host0_held_edges = 0;
    unsigned peer_admit = 0, peer_native = 0, peer_phy = 0, peer_host = 0, peer_ref = 0;
};

class Bench {
    VerilatedContext ctx_;
    Vtb_hbm3e_banked_guard_capacity_top d_{&ctx_};
    const std::array<Job, Count> jobs_ = plan();
    std::array<Code, Count> backing_{};
    std::array<JobState, Count> state_{};
    std::array<std::optional<unsigned>, channels> offer_{}, held_host_{};
    std::array<std::optional<NativeOffer>, channels> held_native_{};
    std::array<std::optional<MediaDebt>, channels> media_{};
    std::array<std::array<std::optional<unsigned>, 8>, channels> open_{};
    Counts n_{};
    unsigned cycles_ = 0, checks_ = 0, host_ready_ = peer_mask;
    bool release_old_ = false, capacity_ = false;
    bool sampled_block_ = false, shared_ = false;

    void check(bool pass, const char* reason) {
        ++checks_;
        if (!pass) throw std::runtime_error("cycle " + std::to_string(cycles_) + ": " + reason);
    }
    unsigned address_owner(unsigned lane, unsigned local) {
        for (unsigned i = 0; i < Count; ++i)
            if (jobs_[i].lane == lane && jobs_[i].local == local) return i;
        throw std::runtime_error("cycle " + std::to_string(cycles_) + ": escaped initialized physical address");
    }
    void offer(unsigned id) {
        const unsigned c = jobs_.at(id).client;
        check(!offer_[c] && !state_[id].host_admitted, "fixture overwrote a real held client offer");
        offer_[c] = id;
    }

    void drive() {
        d_.clk = 0;
        d_.req_valid = d_.phy_cpl_valid = d_.phy_cpl_error = 0;
        d_.rsp_ready = host_ready_;
        d_.phy_cmd_ready = all;  // No artificial command/ready gate in either mode.
        for (unsigned c = 0; c < channels; ++c) {
            d_.req_op[c] = 0; d_.req_beat[c] = 0; d_.req_tag[c] = 0; d_.req_strobe[c] = 0;
            pack(d_.req_data[c], Beat{});
            if (!offer_[c]) continue;
            const auto& j = jobs_[*offer_[c]];
            d_.req_valid |= 1u << c;
            d_.req_tag[c] = j.tag;
            d_.req_beat[c] = global(j.local, j.lane);
        }
        for (unsigned l = 0; l < channels; ++l) {
            d_.phy_cpl_token[l] = 0;
            pack(d_.phy_cpl_rcode[l], Code{});
            if (!media_[l]) continue;
            const auto& p = *media_[l];
            if (p.due > cycles_ || (p.id == Old && !release_old_)) continue;
            d_.phy_cpl_valid |= 1u << l;
            d_.phy_cpl_token[l] = p.token;
            pack(d_.phy_cpl_rcode[l], backing_[p.id]);
        }
        d_.eval();
    }

    void audit_native_requests() {
        if (shared_)
            check((d_.native_req_valid & (unsigned(d_.native_req_valid) - 1u)) == 0,
                  "shared guard projected more than one actual native offer");
        for (unsigned l = 0; l < channels; ++l) {
            if (!bit(d_.native_req_valid, l)) {
                check(!held_native_[l], "real held native offer withdrew");
                continue;
            }
            NativeOffer q{bit(d_.native_req_write, l), d_.native_req_local[l],
                          d_.native_req_tag[l], bytes<64>(d_.native_req_data[l])};
            const auto id = address_owner(l, q.local);
            check(state_[id].host_admitted && !state_[id].native_admitted && !q.write && q.data == Beat{},
                  "native READ lacked accepted ownership or carried write data");
            if (held_native_[l])
                check(*held_native_[l] == q, "stalled native operation, local address, tag or data changed");
            if (!bit(d_.native_req_ready, l)) {
                held_native_[l] = q;
                if (l == 0) {
                    check(id == Blocker && state_[Old].native_admitted && !state_[Old].native_return,
                          "lane-zero stall was not the second operation behind the occupied slot");
                    ++n_.blocked_edges;
                }
                continue;
            }
            held_native_[l].reset();
            if (id == Blocker)
                check(state_[Old].native_return, "second native accept preceded actual old native response acceptance");
            if (capacity_ && l != 0) n_.peer_native |= 1u << l;
            state_[id].native_admitted = true;
            state_[id].native_tag = q.tag;
            ++n_.native_admit;
        }
    }

    void audit_phy_commands() {
        for (unsigned l = 0; l < channels; ++l) {
            if (!bit(d_.phy_cmd_valid & d_.phy_cmd_ready, l)) continue;
            const unsigned op = d_.phy_cmd_op[l], b = d_.phy_cmd_bank[l], r = d_.phy_cmd_row[l];
            check(b < open_[l].size() && op <= Ref && op != Wr
                  && bytes<72>(d_.phy_cmd_wcode[l]) == Code{}, "unexpected PHY command, bank or write code");
            auto& opened = open_[l][b];
            if (op == Act) {
                check(!opened, "ACT without closing the previous row");
                opened = r;
            } else if (op == Pre) {
                check(opened.has_value(), "PRE without open row");
                opened.reset();
            } else if (op == Ref) {
                check(!opened, "REF on an open bank");
                if (capacity_ && l != 0) n_.peer_ref |= 1u << l;
            } else {
                check(opened && *opened == r && !media_[l], "RD lacked its active row or exceeded one native slot");
                const auto id = address_owner(l, (r * 8 + b) * 64 + d_.phy_cmd_col[l]);
                auto& x = state_[id];
                check(x.native_admitted && !x.cas, "PHY RD did not match exactly one admitted native READ");
                const unsigned token = d_.phy_cmd_token[l];
                if (id == Blocker)
                    check(token != state_[Old].phy_token, "lane-local token did not advance at slot reuse");
                x.cas = true;
                x.phy_token = token;
                media_[l] = MediaDebt{id, token, cycles_ + 4};
                ++n_.phy_reads;
            }
        }
    }

    void audit_native_results() {
        for (unsigned l = 0; l < channels; ++l) {
            if (!bit(d_.native_rsp_valid, l)) continue;
            std::optional<unsigned> found;
            for (unsigned i = 0; i < Count; ++i) {
                const auto& x = state_[i];
                if (jobs_[i].lane == l && x.native_admitted && !x.native_return
                    && x.native_tag == d_.native_rsp_tag[l]) {
                    check(!found, "ambiguous live same-lane native response identity");
                    found = i;
                }
            }
            check(found.has_value(), "native response did not name an actually accepted owner");
            auto& x = state_[*found];
            check(x.phy_return && !bit(d_.native_rsp_write | d_.native_rsp_error | d_.native_rsp_corrected, l)
                  && bytes<64>(d_.native_rsp_data[l]) == jobs_[*found].expected,
                  "native result preceded exact PHY completion or changed status/full data");
            if (bit(d_.native_rsp_ready, l)) {
                x.native_return = true;
                ++n_.native_return;
            }
        }
    }

    void audit_phy_returns() {
        for (unsigned l = 0; l < channels; ++l) {
            if (!bit(d_.phy_cpl_valid, l)) continue;
            check(media_[l].has_value() && bit(d_.phy_cpl_ready, l), "owed physical result did not handshake");
            const auto p = *media_[l];
            auto& x = state_[p.id];
            check(x.cas && !x.phy_return && x.phy_token == p.token && p.token == d_.phy_cpl_token[l]
                  && bytes<72>(d_.phy_cpl_rcode[l]) == backing_[p.id] && !bit(d_.phy_cpl_error, l),
                  "returned codeword/token was not its exact established physical debt");
            if (capacity_ && l != 0) n_.peer_phy |= 1u << l;
            x.phy_return = true;
            media_[l].reset();
            ++n_.phy_return;
        }
    }

    void audit_host_results() {
        for (unsigned c = 0; c < channels; ++c) {
            if (!bit(d_.rsp_valid, c)) {
                check(!held_host_[c], "proved outward result withdrew while host READY was low");
                continue;
            }
            std::optional<unsigned> found;
            for (unsigned i = 0; i < Count; ++i) {
                const auto& j = jobs_[i];
                if (j.client == c && j.tag == d_.rsp_tag[c] && state_[i].host_admitted && !state_[i].host_return)
                    found = i;
            }
            check(found.has_value(), "public result did not name its actual original admitted client/tag");
            const auto id = *found;
            check(state_[id].native_return && d_.rsp_op[c] == 0 && !bit(d_.rsp_error | d_.rsp_corrected, c)
                  && bytes<64>(d_.rsp_data[c]) == jobs_[id].expected,
                  "public result was not the full matched data from a completed native READ");
            if (held_host_[c]) check(*held_host_[c] == id, "held host receipt changed owner");
            if (!bit(d_.rsp_ready, c)) {
                held_host_[c] = id;
                if (c == 0) {
                    check(id == Old && !release_client0_, "held first lane-zero receipt was substituted by the second");
                    ++n_.host0_held_edges;
                }
                continue;
            }
            held_host_[c].reset();
            if (capacity_ && c != 0) n_.peer_host |= 1u << c;
            if (id == Blocker) check(state_[Old].host_return, "second client-zero result overtook its already held predecessor");
            state_[id].host_return = true;
            ++n_.host_return;
        }
    }

    void audit_host_requests() {
        for (unsigned c = 0; c < channels; ++c) {
            if (!bit(d_.req_valid & d_.req_ready, c)) continue;
            check(offer_[c].has_value(), "unoffered client request appeared to handshake");
            const auto id = *offer_[c];
            const auto& j = jobs_[id];
            check(!state_[id].host_admitted && j.client == c && d_.req_tag[c] == j.tag
                  && d_.req_beat[c] == global(j.local, j.lane) && d_.req_op[c] == 0
                  && !d_.req_strobe[c] && bytes<64>(d_.req_data[c]) == Beat{},
                  "accepted client tuple differed from its held exact request");
            if (capacity_ && c != 0) n_.peer_admit |= 1u << c;
            state_[id].host_admitted = true;
            offer_[c].reset();
            ++n_.host_admit;
        }
    }

    void tick() {
        check(cycles_ < cycle_budget, "bounded top never drained");
        drive();
        if (!d_.reset) {
            check(!d_.guard_protocol_fault && !d_.phy_protocol_fault && !d_.refresh_overdue,
                  "legal hold, native capacity or peer refresh raised a transport/timing fault");
            sampled_block_ = bit(d_.native_req_valid, 0) && !bit(d_.native_req_ready, 0)
                           && d_.native_req_local[0] == blocked_local;
            if (capacity_) {
                check(sampled_block_ && media_[0] && media_[0]->id == Old && !state_[Old].phy_return
                      && state_[Blocker].host_admitted && !state_[Blocker].native_admitted
                      && !bit(d_.phy_cpl_valid, 0),
                      "comparison interval lacked the real blocked native offer and separately owed older PHY token");
                ++n_.capacity_edges;
            }
            audit_native_requests();
            audit_phy_commands();
            audit_native_results();  // Look at pre-edge native output before paying the current PHY edge.
            audit_phy_returns();
            audit_host_results();
            audit_host_requests();
            if (capacity_ && shared_)
                check(!n_.peer_native && !n_.peer_phy && !n_.peer_host,
                      "control retired peer data while the shared native offer was actually blocked");
        }
        ctx_.timeInc(1);
        d_.clk = 1;
        d_.eval();
        ctx_.timeInc(1);
        ++cycles_;
    }

    template <typename Condition>
    void until(Condition done, const char* reason) {
        for (unsigned i = 0; i < wait_budget && !done(); ++i) tick();
        check(done(), reason);
    }

    bool release_client0_ = false;

public:
    void run() {
        for (unsigned i = 0; i < Count; ++i) {
            backing_[i] = encode(jobs_[i].expected);
            for (unsigned k = 0; k < i; ++k)
                check(backing_[i] != backing_[k], "independent full-beat fixture patterns alias");
        }

        d_.reset = 1;
        tick();
        tick();
        shared_ = d_.shared_control;
        d_.reset = 0;

        offer(Old);
        until([&] { return state_[Old].cas; }, "first actual lane-zero PHY CAS did not handshake");
        check(media_[0] && media_[0]->id == Old && !state_[Old].phy_return && !n_.phy_return,
              "first real CAS did not reserve its withheld slot/return");

        offer(Blocker);
        until([&] { return sampled_block_; }, "did not observe real second native VALID with READY low");
        check(state_[Blocker].host_admitted && !state_[Blocker].native_admitted && held_native_[0].has_value(),
              "second client-zero request did not make a real native offer behind the occupied slot");

        capacity_ = true;
        for (unsigned i = Peer1; i <= Peer3; ++i) offer(i);
        until([&] {
            return n_.peer_admit == peer_mask && n_.peer_ref == peer_mask && n_.capacity_edges >= minimum_hold
                && (shared_ || n_.peer_host == peer_mask);
        }, "no complete peer data/admission/refresh witness under the genuine native block");
        const unsigned expected_hold_progress = shared_ ? 0u : peer_mask;
        check(n_.peer_native == expected_hold_progress && n_.peer_phy == expected_hold_progress
              && n_.peer_host == expected_hold_progress && !state_[Old].host_return
              && !state_[Blocker].cas && !state_[Blocker].native_return,
              "true peer native/PHY/host progress did not match the selected topology under capacity stress");

        capacity_ = false;
        release_old_ = true;
        until([&] { return state_[Blocker].native_return && held_host_[0].has_value(); },
              "paying the exact old PHY token did not release the real second native request with old public debt held");
        check(state_[Old].phy_return && state_[Old].native_return && !state_[Old].host_return
              && state_[Blocker].cas && !state_[Blocker].host_return && held_host_[0] == Old,
              "physical, native and public credit were not separately observable");
        for (unsigned i = 0; i < minimum_hold; ++i) tick();
        check(n_.host0_held_edges >= minimum_hold && !state_[Old].host_return && !state_[Blocker].host_return,
              "real lane-zero host result was not independently held after both native returns");

        release_client0_ = true;
        host_ready_ = all;
        until([&] { return n_.host_return == Count; }, "exact older and younger public debts did not retire");
        for (unsigned i = 0; i < 4; ++i) tick();
        for (unsigned l = 0; l < channels; ++l)
            check(!offer_[l] && !media_[l] && !held_host_[l] && !held_native_[l], "test left actual transport debt");
        check(n_.host_admit == Count && n_.native_admit == Count && n_.phy_reads == Count
              && n_.phy_return == Count && n_.native_return == Count && n_.host_return == Count,
              "end-to-end physical, native and outward counts did not independently balance");
        d_.final();
        std::cout << "PASS hbm3e_banked_guard_capacity control=" << shared_
                  << " checks=" << checks_ << " cycles=" << cycles_
                  << " held_native=" << n_.blocked_edges << " capacity_edges=" << n_.capacity_edges
                  << " peer_admit=" << n_.peer_admit << " peer_native=" << n_.peer_native
                  << " peer_phy=" << n_.peer_phy << " peer_host=" << n_.peer_host
                  << " peer_refresh=" << n_.peer_ref << " held_host0=" << n_.host0_held_edges
                  << " phy_reads=" << n_.phy_reads << " native_returns=" << n_.native_return
                  << " host_returns=" << n_.host_return << "\n";
    }
};
} // namespace

int main() {
    try {
        Bench{}.run();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL hbm3e_banked_guard_capacity " << e.what() << "\n";
        return 1;
    }
}
