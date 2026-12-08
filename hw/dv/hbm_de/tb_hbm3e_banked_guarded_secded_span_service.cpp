// SPDX-License-Identifier: Apache-2.0
//
// Explicit physical beat lists, independent modeled codewords, actual native
// and PHY payment, and bit-exact P35 receipt projection. Only public pins
// are actuated; the subtests share one unchanged live memory/controller.
#include "Vtb_hbm3e_banked_guarded_secded_span_service_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Addr = std::uint64_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr unsigned lanes = 4, all = 15, fg_clients = 2;
constexpr unsigned gap = 2, lane_budget = 350, wait_budget = 260, model_budget = 1250;
constexpr unsigned hold_receipt = 9, hold_join = 12;
constexpr Addr full_end = 0x100000000ULL;
enum CaseId {TopEdge, Capped, Media, Invalid, Cases};
enum Fault {Clean, Single, Double};
enum Phy {ACT, PRE, RD, WR, REF};
struct Work { Addr addr; Fault fault; };
constexpr std::array<Work, 9> work{{
    {0xfffffec0ULL, Clean}, {0xffffff00ULL, Clean}, {0xffffff40ULL, Clean},
    {0xffffff80ULL, Clean}, {0xffffffc0ULL, Clean},
    {0x800040c0ULL, Clean}, {0x80004100ULL, Clean},
    {0x90005240ULL, Single}, {0x90005280ULL, Double},
}};
struct Plan {
    Addr start, end, plan_end;
    unsigned cap, tag, first, count, target, dispatched, status;
};
constexpr std::array<Plan, Cases> plans{{
    {0xfffffec0ULL, full_end, full_end, 0x7ffffff, 0x31, 0, 5, 15, 15, 0},
    {0x800040c0ULL, 0x80004180ULL, 0x80004140ULL, 2, 0x87, 5, 2, 11, 9, 3},
    {0x90005240ULL, 0x900052c0ULL, 0x900052c0ULL, 2, 0xc9, 7, 2, 6, 6, 5},
    {0xffffffc0ULL, 0x100000040ULL, 0, 1, 0xf6, 9, 0, 0, 0, 4},
}};
constexpr unsigned repair_id = 7, failure_id = 8;
constexpr unsigned stripe(Addr a) { return unsigned(a >> 6) & 3u; }
constexpr unsigned native_beat(Addr a) { return unsigned(a >> 8); }
constexpr unsigned local_addr(Addr a) { return native_beat(a) << 6; }
constexpr bool bit(unsigned flags, unsigned n) { return (flags & (1u << n)) != 0; }
static_assert(work[4].addr + 64 == full_end && local_addr(work[4].addr) + 64 == 0x40000000u);
static_assert(stripe(work[repair_id].addr) == 1 && stripe(work[failure_id].addr) == 2);

Beat pattern(unsigned seed) {
    Beat data{};
    for (unsigned i = 0; i < data.size(); ++i)
        data[i] = Byte((0x7d * (seed + 1)) ^ (0xab * (i + 13)) ^ (i >> 2));
    return data;
}

// Independent systematic Hamming SECDED construction: seven inner
// parity positions plus the overall parity at bit 72 for each 64-bit word.
Code encode(const Beat& data) {
    Code result{};
    for (unsigned word = 0; word < 8; ++word) {
        std::array<unsigned, 73> part{};
        unsigned data_bit = 0;
        for (unsigned pos = 1; pos <= 71; ++pos) if (pos & (pos - 1)) {
            part[pos] = (data[word * 8 + data_bit / 8] >> (data_bit % 8)) & 1u;
            ++data_bit;
        }
        for (unsigned p = 1; p <= 64; p <<= 1)
            for (unsigned pos = 1; pos <= 71; ++pos)
                if (pos != p && (pos & p)) part[p] ^= part[pos];
        for (unsigned pos = 1; pos <= 71; ++pos) part[72] ^= part[pos];
        for (unsigned pos = 0; pos < 72; ++pos)
            result[word * 9 + pos / 8] |= Byte(part[pos + 1] << (pos % 8));
    }
    return result;
}

template<std::size_t N, class Wide>
void pack(Wide& out, const std::array<Byte, N>& data) {
    static_assert(N % 4 == 0);
    for (unsigned i = 0; i < N; i += 4)
        out[i / 4] = Word(data[i]) | (Word(data[i + 1]) << 8)
                   | (Word(data[i + 2]) << 16) | (Word(data[i + 3]) << 24);
}
template<std::size_t N, class Wide>
std::array<Byte, N> unpack(const Wide& in) {
    std::array<Byte, N> data{};
    for (unsigned i = 0; i < N; ++i) data[i] = Byte(in[i / 4] >> (8 * (i % 4)));
    return data;
}

struct RawReceipt {
    unsigned status = 0, next = 0, attempted = 0, clean = 0, repaired = 0;
    bool failed = false;
    unsigned failed_addr = 0, port = 0, elapsed = 0;

    bool operator==(const RawReceipt& r) const {
        return status == r.status && next == r.next && attempted == r.attempted
            && clean == r.clean && repaired == r.repaired && failed == r.failed
            && failed_addr == r.failed_addr && port == r.port && elapsed == r.elapsed;
    }
};
struct OuterReceipt {
    unsigned tag, status;
    Addr start, end, plan_end;
    unsigned target, launch, received, attempted, clean, repaired;
    std::array<RawReceipt, lanes> lane{};

    bool operator==(const OuterReceipt& r) const {
        return tag == r.tag && status == r.status && start == r.start && end == r.end
            && plan_end == r.plan_end && target == r.target && launch == r.launch
            && received == r.received && attempted == r.attempted && clean == r.clean
            && repaired == r.repaired && lane == r.lane;
    }
};
struct LocalPlan {
    unsigned first = 0, end = 0, count = 0, clean = 0, repaired = 0;
    std::optional<unsigned> failed{};
};
struct JobState {
    bool escrow = false, guard = false;
    bool read_started = false, read_done = false, write_started = false, write_done = false;
    bool phy_read_paid = false, phy_write_paid = false;
    unsigned escrow_cycle = 0, tag = 0;
};
struct CaseState {
    bool admitted = false, retired = false;
    unsigned launched = 0, received = 0, last_child_cycle = 0, held = 0;
    std::array<RawReceipt, lanes> receipt{};
    unsigned phy_reads = 0, phy_writes = 0;
};
struct Flight {
    unsigned job, native_tag, started;
    bool write;
    bool cas = false, paid = false;
    unsigned token = 0, due = 0;
    Code bytes{};
};

class Bench {
    VerilatedContext context_;
    Vtb_hbm3e_banked_guarded_secded_span_service_top d_{&context_};
    std::array<Beat, work.size()> data_{};
    std::array<Code, work.size()> clean_{}, seed_{}, media_{};
    std::array<JobState, work.size()> state_{};
    std::array<CaseState, Cases> case_{};
    std::array<std::optional<Flight>, lanes> flight_{};
    std::array<std::array<std::optional<unsigned>, 8>, lanes> open_rows_{};
    std::array<unsigned, lanes> reads_{}, writes_{}, physical_returns_{}, refs_{};
    std::array<unsigned, lanes> native_started_{}, native_returned_{};
    std::optional<unsigned> active_, offer_;
    std::optional<OuterReceipt> held_;
    bool host_credit_ = false, withhold_write_ = true, watch_join_ = false;
    unsigned cycles_ = 0, checks_ = 0, reported_ = 0, owed_samples_ = 0, overlap_edges_ = 0;
    unsigned total_launch_ = 0, total_child_ = 0, total_scrub_ = 0, total_guard_ = 0;
    unsigned corrected_ = 0, uncorrectable_ = 0, write_acks_ = 0;
    unsigned top_quota3_ = 0, cap_target_ = 0, cap_launch_ = 0, media_mask_ = 0;
    Addr top_end_seen_ = 0, cap_plan_seen_ = 0, failed_span_end_ = 0;
    std::string phase_ = "reset";

    void need(bool condition, const char* what) {
        ++checks_;
        if (!condition)
            throw std::runtime_error("cycle " + std::to_string(cycles_) + " " + phase_ + ": " + what);
    }
    template<class Test>
    void until(Test predicate, const char* what) {
        for (unsigned i = 0; i < wait_budget && !predicate(); ++i) tick();
        need(predicate(), what);
    }

    LocalPlan expected(unsigned id, unsigned l) {
        LocalPlan result;
        const auto& p = plans[id];
        for (unsigned j = p.first; j < p.first + p.count; ++j) {
            if (stripe(work[j].addr) != l) continue;
            const unsigned lo = local_addr(work[j].addr);
            if (result.count == 0) result.first = lo;
            else need(result.end == lo, "independent oracle's exact local stride is not contiguous");
            result.end = lo + 64;
            ++result.count;
            if (work[j].fault == Clean) ++result.clean;
            else if (work[j].fault == Single) ++result.repaired;
            else result.failed = lo;
        }
        return result;
    }

    unsigned work_for(unsigned l, unsigned lo) {
        need(active_.has_value(), "native/guard work outside a true accepted span");
        const auto& p = plans[*active_];
        unsigned found = work.size();
        for (unsigned j = p.first; j < p.first + p.count; ++j)
            if (stripe(work[j].addr) == l && native_beat(work[j].addr) == lo) {
                need(found == work.size(), "ambiguous fixture work map");
                found = j;
            }
        need(found < work.size(), "unplanned native/guard access including a possible truncated or capped-away beat");
        return found;
    }

    void prepare() {
        for (unsigned j = 0; j < work.size(); ++j) {
            data_[j] = pattern(j);
            clean_[j] = encode(data_[j]);
            seed_[j] = clean_[j];
            for (unsigned i = 0; i < j; ++i)
                need(clean_[i] != clean_[j], "distinct physical addresses must have distinct codewords");
            if (work[j].fault == Single) seed_[j][0] ^= 0x10;
            if (work[j].fault == Double) seed_[j][0] ^= 0x30; // Same 72-bit chunk, two flips.
        }
        media_ = seed_;
        for (unsigned id = 0; id < Cases; ++id) {
            const auto& q = plans[id];
            unsigned wanted_lanes = 0;
            for (unsigned j = 0; j < q.count; ++j) {
                need(work[q.first + j].addr == q.start + j * 64 && work[q.first + j].addr + 64 <= q.plan_end,
                     "independent literal address oracle disagrees with its bounded authorization");
                wanted_lanes |= 1u << stripe(work[q.first + j].addr);
            }
            if (id != Invalid)
                need(wanted_lanes == q.dispatched && q.plan_end == q.start + q.count * 64,
                     "planned physical request lengths do not match selected stripes");
        }
    }

    void present(unsigned id) {
        need(!offer_ && !case_[id].admitted && !case_[id].retired,
             "overwrote an unaccepted span or re-presented a completed job");
        offer_ = id;
    }

    bool repair_is_owed() const {
        const auto& f = flight_[stripe(work[repair_id].addr)];
        return f && f->job == repair_id && f->write && f->cas && !f->paid;
    }

    void drive() {
        d_.clk = 0;
        d_.fg_req_valid = 0;
        d_.fg_req_write = 0;
        d_.fg_rsp_ready = 3;
        d_.foreground_busy_hint = 0;
        for (unsigned c = 0; c < fg_clients; ++c) {
            d_.fg_req_beat[c] = 0;
            d_.fg_req_tag[c] = 0;
            d_.fg_req_strobe[c] = 0;
            pack(d_.fg_req_data[c], Beat{});
        }
        d_.span_run_valid = offer_.has_value();
        const auto& next = plans[offer_.value_or(Invalid)];
        d_.span_run_start_addr = next.start;
        d_.span_run_end_addr = next.end;
        d_.span_run_max_attempts = next.cap;
        d_.span_run_tag = next.tag;
        d_.span_run_max_lane_cycles = lane_budget;
        d_.span_run_gap_cycles = gap;
        d_.span_rsp_ready = host_credit_;

        d_.phy_cmd_ready = all;
        d_.phy_cpl_valid = 0;
        d_.phy_cpl_error = 0;
        for (unsigned l = 0; l < lanes; ++l) {
            d_.phy_cpl_token[l] = 0;
            Code code{};
            const auto& f = flight_[l];
            if (f && f->cas && !f->paid && f->due <= cycles_ && !(f->write && withhold_write_)) {
                d_.phy_cpl_valid |= 1u << l;
                d_.phy_cpl_token[l] = f->token;
                if (!f->write) code = f->bytes;
            }
            pack(d_.phy_cpl_rcode[l], code);
        }
        d_.eval();
    }

    void launch_children() {
        need((d_.child_run_fire & ~d_.child_run_valid) == 0, "a child launched without a real offer");
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.child_run_valid, l)) continue;
            need(active_.has_value(), "a child was prepared without an accepted span");
            const auto id = *active_;
            const auto& p = plans[id];
            auto& st = case_[id];
            const auto q = expected(id, l);
            need(bit(p.dispatched, l) && !bit(st.launched, l) && q.count != 0
                 && d_.child_run_tag[l] == p.tag && d_.child_run_start[l] == q.first
                 && d_.child_run_end[l] == q.end && d_.child_run_cap[l] == q.count
                 && d_.child_run_cycles[l] == lane_budget && d_.child_run_gap[l] == gap,
                 "real child launch lost exact local start, end, quota, identity or scope");
            if (bit(d_.child_run_fire, l)) {
                st.launched |= 1u << l;
                ++total_launch_;
                if (id == TopEdge && l == 3) top_quota3_ = d_.child_run_cap[l];
            }
        }
    }

    void scrub_escrow() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.scrub_req_valid, l)) continue;
            need(active_ && bit(case_[*active_].launched, l), "scrub escrow had no real launched child");
            const unsigned global = d_.scrub_req_beat[l], j = work_for(l, global >> 2);
            auto& st = state_[j];
            need(!st.escrow && (global & 3u) == l && global == (work[j].addr >> 6)
                 && d_.scrub_req_op[l] == 2 && bit(d_.scrub_req_zero, l),
                 "full scrub aperture address lost stripe/upper bits or had wrong operation/payload");
            if (bit(d_.scrub_req_ready, l)) {
                st.escrow = true;
                st.escrow_cycle = cycles_;
                st.tag = d_.scrub_req_tag[l];
                ++total_scrub_;
            }
        }
    }

    void guard_admission() {
        for (unsigned l = 0; l < lanes; ++l) {
            const unsigned v = d_.lane_req_valid[l], taken = v & d_.lane_req_ready[l];
            need(!(v & ~(1u << (fg_clients + l))), "foreign, capped-away or foreground client drove the actual lane guard");
            if (!v) continue;
            const unsigned c = fg_clients + l, j = work_for(l, d_.lane_req_local[l][c]);
            auto& st = state_[j];
            need(st.escrow && !st.guard && st.escrow_cycle < cycles_ && d_.lane_req_op[l][c] == 2
                 && d_.lane_req_tag[l][c] == st.tag,
                 "true lane guard did not honor its exact earlier SCRUB escrow tuple");
            if (taken) {
                st.guard = true;
                ++total_guard_;
            }
        }
    }

    void native_requests() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.native_req_valid, l)) continue;
            const unsigned j = work_for(l, d_.native_req_beat[l]);
            const bool write = bit(d_.native_req_write, l);
            auto& st = state_[j];
            need(!flight_[l] && st.guard, "native request lacked a unique unpaid guard-owned job");
            need(write ? (work[j].fault == Single && st.read_done && !st.write_started && media_[j] == seed_[j])
                       : !st.read_started,
                 "unexpected native write before a correctable READ or duplicate media request");
            need(unpack<64>(d_.native_req_data[l]) == (write ? data_[j] : Beat{}),
                 "native request changed exact full corrected bytes or clean READ shape");
            if (bit(d_.native_req_ready, l)) {
                flight_[l] = Flight{j, unsigned(d_.native_req_tag[l]), cycles_, write};
                if (write) st.write_started = true;
                else st.read_started = true;
                ++native_started_[l];
            }
        }
    }

    void commands() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.phy_cmd_valid & d_.phy_cmd_ready, l)) continue;
            const unsigned op = d_.phy_cmd_op[l], b = d_.phy_cmd_bank[l], r = d_.phy_cmd_row[l];
            const unsigned c = d_.phy_cmd_col[l], token = d_.phy_cmd_token[l];
            const auto code = unpack<72>(d_.phy_cmd_wcode[l]);
            need(b < 8 && op <= REF, "invalid actual PHY bank/operation");
            auto& open = open_rows_[l][b];
            if (op == RD || op == WR) {
                auto& f = flight_[l];
                need(f && !f->cas && f->started < cycles_ && active_ && open && *open == r,
                     "actual physical CAS lacked a previously accepted native owner and open row");
                need(stripe(work[f->job].addr) == l && native_beat(work[f->job].addr) == (r * 8 + b) * 64 + c
                     && token < 64 && op == (f->write ? WR : RD)
                     && code == (f->write ? clean_[f->job] : Code{}),
                     "physical CAS changed stripe, high row/bank/column, repair codeword or operation");
                f->cas = true;
                f->token = token;
                f->due = cycles_ + 4;
                f->bytes = f->write ? code : media_[f->job];
                auto& st = case_[*active_];
                if (f->write) {
                    ++writes_[l];
                    ++st.phy_writes;
                } else {
                    ++reads_[l];
                    ++st.phy_reads;
                }
            } else {
                need(token == 0 && code == Code{}, "non-CAS physical command carried a data token");
                if (op == ACT) {
                    need(!open, "physical ACT targeted an open bank");
                    open = r;
                } else if (op == PRE) {
                    need(bool(open), "physical PRE targeted a closed bank");
                    open.reset();
                } else {
                    need(!open, "physical REF occurred before the bank closed");
                    ++refs_[l];
                }
            }
        }
    }

    void native_results() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.native_rsp_valid, l)) continue;
            auto& f = flight_[l];
            need(f && f->cas && f->paid && d_.native_rsp_tag[l] == f->native_tag
                 && bit(d_.native_rsp_write, l) == f->write, "native terminal failed actual paid physical tag/direction causality");
            const unsigned j = f->job;
            const bool corrected = !f->write && work[j].fault == Single;
            const bool error = !f->write && work[j].fault == Double;
            need(bit(d_.native_rsp_corrected, l) == corrected && bit(d_.native_rsp_error, l) == error
                 && unpack<64>(d_.native_rsp_data[l]) == ((f->write || error) ? Beat{} : data_[j]),
                 "actual native data or real modeled SECDED result differs");
            if (!bit(d_.native_rsp_ready, l)) continue;
            auto& st = state_[j];
            if (f->write) {
                need(!st.write_done && media_[j] == clean_[j], "duplicate repair or native ACK without real media settlement");
                st.write_done = true;
                ++write_acks_;
            } else {
                need(!st.read_done, "repeat native read result");
                st.read_done = true;
                corrected_ += corrected;
                uncorrectable_ += error;
            }
            ++native_returned_[l];
            f.reset();
        }
    }

    void physical_payments() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.phy_cpl_valid, l)) continue;
            auto& f = flight_[l];
            need(f && f->cas && !f->paid && cycles_ >= f->due && d_.phy_cpl_token[l] == f->token
                 && !bit(d_.phy_cpl_error, l), "actual modeled PHY edge lacks matching accepted full CAS token");
            need(unpack<72>(d_.phy_cpl_rcode[l]) == (f->write ? Code{} : f->bytes),
                 "modeled PHY read changed the captured independent codeword");
            if (!bit(d_.phy_cpl_ready, l)) continue;
            auto& st = state_[f->job];
            if (f->write) {
                need(!st.phy_write_paid && !withhold_write_ && f->job == repair_id
                     && media_[f->job] == seed_[f->job] && f->bytes == clean_[f->job],
                     "physical repair changed backing before its one accepted legitimate WRITE terminal");
                media_[f->job] = f->bytes;
                st.phy_write_paid = true;
            } else {
                need(!st.phy_read_paid, "same physical READ credited more than once");
                st.phy_read_paid = true;
            }
            f->paid = true;
            ++physical_returns_[l];
        }
    }

    RawReceipt raw_child(unsigned l) const {
        return {d_.child_rsp_status[l], d_.child_rsp_next[l], d_.child_rsp_attempted[l],
                d_.child_rsp_clean[l], d_.child_rsp_repaired[l], bit(d_.child_rsp_failed, l),
                d_.child_rsp_failed_addr[l], d_.child_rsp_port[l], d_.child_rsp_elapsed[l]};
    }

    RawReceipt projected_lane(unsigned l) const {
        return {d_.span_rsp_lane_status[l], d_.span_rsp_lane_next_addr[l], d_.span_rsp_lane_attempted[l],
                d_.span_rsp_lane_clean[l], d_.span_rsp_lane_repaired[l], bit(d_.span_rsp_lane_failed_valid, l),
                d_.span_rsp_lane_failed_addr[l], d_.span_rsp_lane_port_status[l], d_.span_rsp_lane_elapsed_cycles[l]};
    }

    void child_receipts() {
        need(d_.child_rsp_fire == d_.child_rsp_valid, "actual native child receipt was refused, fabricated or unowned");
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.child_rsp_fire, l)) continue;
            need(active_.has_value(), "unsolicited child receipt");
            const auto id = *active_;
            const auto& p = plans[id];
            auto& st = case_[id];
            const auto q = expected(id, l);
            const auto observed = raw_child(l);
            need(d_.child_rsp_tag[l] == p.tag && bit(st.launched, l) && !bit(st.received, l)
                 && observed.elapsed > 0 && observed.elapsed < lane_budget,
                 "child receipt lacked exact held true owner or bounded elapsed");
            const RawReceipt wanted{q.failed ? 5u : 0u, q.failed.value_or(q.end), q.count, q.clean,
                                    q.repaired, q.failed.has_value(), q.failed.value_or(0u),
                                    q.failed ? 4u : 0u, observed.elapsed};
            need(observed == wanted, "true raw child status, local cursor or attempt/failure accounting differed");
            for (unsigned j = p.first; j < p.first + p.count; ++j) {
                if (stripe(work[j].addr) != l) continue;
                const auto& w = state_[j];
                need(w.guard && w.read_done && w.phy_read_paid && w.write_done == (work[j].fault == Single)
                     && w.phy_write_paid == w.write_done,
                     "real child finished before every independently booked native/physical debt paid");
            }
            st.last_child_cycle = cycles_;
            st.received |= 1u << l;
            st.receipt[l] = observed;
            ++total_child_;
        }
    }

    void observe_holds() {
        if (offer_ && active_) {
            need(!d_.span_run_ready, "a new full span could overwrite an active/held result");
            if (!host_credit_) ++overlap_edges_;
        }
        if (!watch_join_) return;
        const auto& mid = case_[Media];
        need(active_ && *active_ == Media && mid.received == 4 && d_.span_rsp_receipt_mask == 4
             && projected_lane(2) == mid.receipt[2] && projected_lane(1) == RawReceipt{}
             && repair_is_owed() && !bit(d_.phy_cpl_valid, 1)
             && !state_[repair_id].write_done && media_[repair_id] == seed_[repair_id]
             && !d_.span_rsp_valid,
             "group notified early, lost the captured media error or changed an actually unpaid peer repair");
        ++owed_samples_;
    }

    void host_response() {
        if (held_) need(d_.span_rsp_valid, "held exact aggregate withdrew");
        if (!d_.span_rsp_valid) return;
        need(active_.has_value() && d_.span_busy && !d_.span_run_ready, "unsolicited/unowned joined parent response");
        const unsigned id = *active_;
        const auto& p = plans[id];
        auto& st = case_[id];
        const OuterReceipt raw{
            d_.span_rsp_tag, d_.span_rsp_status, d_.span_rsp_start_addr, d_.span_rsp_end_addr,
            d_.span_rsp_plan_end_addr, d_.span_rsp_target_mask, d_.span_rsp_launch_mask,
            d_.span_rsp_receipt_mask, d_.span_rsp_total_attempted, d_.span_rsp_total_clean,
            d_.span_rsp_total_repaired,
            {projected_lane(0), projected_lane(1), projected_lane(2), projected_lane(3)},
        };
        need(!st.retired && raw.tag == p.tag && raw.status == p.status
             && raw.start == p.start && raw.end == p.end && raw.plan_end == p.plan_end
             && raw.target == p.target && raw.launch == p.dispatched && raw.received == p.dispatched
             && st.launched == p.dispatched && st.received == p.dispatched
             && (p.dispatched == 0 || st.last_child_cycle < cycles_),
             "joined receipt lost 33-bit aperture/plan/masks or preceded an actual owed lane receipt");
        unsigned attempts = 0, clean = 0, repaired = 0;
        for (unsigned l = 0; l < lanes; ++l) {
            need(raw.lane[l] == st.receipt[l], "parent lost a raw child field or invented a result on an absent lane");
            attempts += raw.lane[l].attempted;
            clean += raw.lane[l].clean;
            repaired += raw.lane[l].repaired;
        }
        need(raw.attempted == attempts && raw.clean == clean && raw.repaired == repaired
             && raw.attempted == p.count && raw.repaired == (id == Media ? 1u : 0u)
             && raw.clean == (id == Media ? 0u : p.count)
             && st.phy_reads == p.count && st.phy_writes == (id == Media ? 1u : 0u),
             "joined counts did not reconcile the actual typed children and exact physical actions");

        if (held_) need(*held_ == raw, "held aggregate mutated under a stalled public consumer");
        if (!d_.span_rsp_ready) {
            held_ = raw;
            ++st.held;
            return;
        }
        if (id == TopEdge) top_end_seen_ = raw.end;
        if (id == Capped) {
            cap_target_ = raw.target;
            cap_launch_ = raw.launch;
            cap_plan_seen_ = raw.plan_end;
        }
        if (id == Media) media_mask_ = raw.received;
        if (id == Invalid) failed_span_end_ = raw.end;
        st.retired = true;
        ++reported_;
        held_.reset();
        active_.reset();
    }

    void host_request() {
        if (!d_.span_run_valid || !d_.span_run_ready) return;
        need(offer_.has_value() && !active_ && !held_, "unoffered or overlapping span accepted");
        const unsigned id = *offer_;
        const auto& p = plans[id];
        need(!case_[id].admitted && d_.span_run_start_addr == p.start && d_.span_run_end_addr == p.end
             && d_.span_run_max_attempts == p.cap && d_.span_run_tag == p.tag
             && d_.span_run_max_lane_cycles == lane_budget && d_.span_run_gap_cycles == gap,
             "external admission did not own the exact full request");
        case_[id].admitted = true;
        active_ = id;
        offer_.reset();
    }

    void tick() {
        need(cycles_ < model_budget, "finite native span fixture exceeded cycle budget");
        drive();
        if (!d_.reset) {
            need(!(d_.span_protocol_fault || d_.patrol_protocol_fault || d_.router_protocol_fault
                   || d_.guard_protocol_fault || d_.lane_guard_protocol_fault || d_.refresh_overdue
                   || d_.phy_protocol_fault || d_.fg_rsp_valid),
                 "valid directed span/physical transactions raised an unrelated protocol, refresh or FG result");
            observe_holds();
            native_requests();
            commands();
            native_results(); // Native preedge compared before this edge's physical payment.
            physical_payments();
            guard_admission();
            scrub_escrow();
            child_receipts();
            launch_children();
            host_response();
            host_request();
        }
        context_.timeInc(1);
        d_.clk = 1;
        d_.eval();
        context_.timeInc(1);
        ++cycles_;
    }

    void held_then_retire(unsigned id) {
        until([&] { return active_ && *active_ == id && held_.has_value(); },
              "did not get a true owned and stalled aggregate");
        for (unsigned t = 0; t < hold_receipt; ++t) tick();
        need(held_ && case_[id].held >= hold_receipt && !case_[id].retired,
             "did not exercise stable unaccepted aggregate at public valid/no credit");
        host_credit_ = true;
        until([&] { return case_[id].retired; }, "true aggregate was not accepted under restored credit");
        host_credit_ = false;
    }

public:
    Bench(int argc, char** argv) { context_.commandArgs(argc, argv); }

    void run() {
        prepare();
        d_.reset = 1;
        for (unsigned t = 0; t < 4; ++t) tick();
        d_.reset = 0;

        phase_ = "exact top-of-aperture five-beat span";
        present(TopEdge);
        held_then_retire(TopEdge);
        need(top_quota3_ == 2 && top_end_seen_ == full_end && case_[TopEdge].phy_reads == 5,
             "top stripe did not observe 5 actual media reads with exact exclusive 33-bit end");

        phase_ = "high nonuniform capped sparse-stripe plan";
        present(Capped);
        held_then_retire(Capped);
        need(cap_target_ == 11 && cap_launch_ == 9 && cap_plan_seen_ == 0x80004140ULL
             && case_[Capped].phy_reads == 2 && case_[Capped].received == 9,
             "capped target and actual receipt mask or exact physically paid span diverged");

        phase_ = "actual uncorrectable lane plus independently owed peer repair";
        present(Media);
        until([&] { return repair_is_owed() && case_[Media].received == 4; },
              "genuine failed lane did not settle independently of an actual physical peer WRITE debt");
        need(!held_ && !case_[Media].retired && state_[failure_id].read_done && !state_[failure_id].write_started
             && state_[repair_id].read_done && state_[repair_id].write_started,
             "uncorrectable and correctable lower transactions were not genuine and distinct");
        watch_join_ = true;
        for (unsigned n = 0; n < hold_join; ++n) tick();
        watch_join_ = false;
        need(owed_samples_ == hold_join && repair_is_owed(), "the true earlier physical WRITE was not still owed");
        withhold_write_ = false;

        phase_ = "paid repair and stable full joined media receipt";
        until([&] { return held_.has_value(); }, "exact repair token settlement did not allow real group result");
        need(state_[repair_id].write_done && state_[repair_id].phy_write_paid
             && case_[Media].received == 6 && case_[Media].phy_reads == 2 && case_[Media].phy_writes == 1,
             "group result did not await both actual typed children or lost true physical count");
        present(Invalid);
        for (unsigned i = 0; i < hold_receipt; ++i) tick();
        need(overlap_edges_ == hold_receipt && offer_ && *offer_ == Invalid && held_.has_value() && !case_[Invalid].admitted,
             "held full joined result did not safely reject change of owner");
        host_credit_ = true;
        until([&] { return case_[Media].retired; }, "true media group result did not retire");
        host_credit_ = false;

        phase_ = "already queued aligned malformed upper overrun with zero dispatch";
        held_then_retire(Invalid);
        need(failed_span_end_ == 0x100000040ULL && case_[Invalid].phy_reads == 0
             && case_[Invalid].phy_writes == 0 && !case_[Invalid].launched && !case_[Invalid].received,
             "invalid upper requested address was narrowed, wrapped or performed live work");
        for (unsigned t = 0; t < hold_receipt; ++t) tick();

        unsigned native = 0, physical = 0, refresh = 0;
        for (unsigned l = 0; l < lanes; ++l) {
            need(!flight_[l] && native_started_[l] == native_returned_[l]
                 && physical_returns_[l] == reads_[l] + writes_[l]
                 && physical_returns_[l] == native_returned_[l] && refs_[l] != 0,
                 "per-lane exact transport credit did not reconcile, or no real PHY REF");
            native += native_returned_[l];
            physical += physical_returns_[l];
            refresh += refs_[l];
        }
        for (unsigned i = 0; i < work.size(); ++i)
            need(state_[i].guard && state_[i].read_done && state_[i].phy_read_paid
                 && state_[i].write_done == (i == repair_id)
                 && media_[i] == (i == repair_id ? clean_[i] : seed_[i]),
                 "ordinary physical media model did not retain requested byte identities and genuine repair-only writes");
        need(reads_ == std::array<unsigned, lanes>{2, 2, 2, 3} && writes_ == std::array<unsigned, lanes>{0, 1, 0, 0}
             && native == 10 && physical == 10 && reported_ == Cases && d_.span_run_ready
             && !active_ && !offer_ && !held_ && !d_.span_rsp_valid && !d_.span_busy
             && total_launch_ == 8 && total_child_ == 8 && total_scrub_ == 9 && total_guard_ == 9
             && corrected_ == 1 && uncorrectable_ == 1 && write_acks_ == 1,
             "exact combined planned/native/physical/child/group counts failed");
        d_.final();
        std::cout << "PASS hbm3e_banked_guarded_secded_span_service checks=" << checks_
                  << " cycles=" << cycles_ << " cases=" << reported_ << " child_launches=" << total_launch_
                  << " child_receipts=" << total_child_ << " scrub_escrow=" << total_scrub_
                  << " guard_admit=" << total_guard_ << " top_reads=" << case_[TopEdge].phy_reads
                  << " top_quota3=" << top_quota3_ << " top_end=" << top_end_seen_
                  << " capped_reads=" << case_[Capped].phy_reads << " capped_target=" << cap_target_
                  << " capped_dispatched=" << cap_launch_ << " capped_plan=" << cap_plan_seen_
                  << " media_reads=" << case_[Media].phy_reads << " media_writes=" << case_[Media].phy_writes
                  << " media_mask=" << media_mask_ << " join_hold=" << owed_samples_
                  << " overlap_hold=" << overlap_edges_ << " corrected_reads=" << corrected_
                  << " uncorrectable_reads=" << uncorrectable_ << " repair_acks=" << write_acks_
                  << " held_top=" << case_[TopEdge].held << " held_capped=" << case_[Capped].held
                  << " held_media=" << case_[Media].held << " held_bad=" << case_[Invalid].held
                  << " bad_end=" << failed_span_end_ << " phy_returns=" << physical
                  << " native_returns=" << native << " refresh_total=" << refresh << '\n';
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        Bench(argc, argv).run();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL hbm3e_banked_guarded_secded_span_service " << error.what() << '\n';
        return 1;
    }
}
