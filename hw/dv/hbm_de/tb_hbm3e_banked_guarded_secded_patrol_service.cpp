// SPDX-License-Identifier: Apache-2.0
//
// The same high local beat has four independent physical codewords. Repairs
// and uncorrectable status come from the real controller and beat guard; the
// PHY model returns only codewords for its matching paid physical actions.
#include "Vtb_hbm3e_banked_guarded_secded_patrol_service_top.h"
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
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr unsigned lanes = 4, fg_clients = 2, all_lanes = 15, run_mask = 11;
constexpr unsigned row = 0x4a1f, bank = 3, col = 0x31;
constexpr unsigned local_beat = (row * 8 + bank) * 64 + col;
constexpr unsigned start_addr = local_beat * 64, end_addr = start_addr + 64;
constexpr unsigned patrol_tag = 0xa6, wait_budget = 240, model_budget = 900, hold_edges = 9;
constexpr unsigned next_deadline = 320;
static_assert(local_beat < (1u << 24) && local_beat >= (1u << 23));
static_assert(end_addr <= 0x40000000u);
constexpr unsigned global(unsigned l) { return (local_beat << 2) | l; }
constexpr bool bit(unsigned flags, unsigned i) { return (flags & (1u << i)) != 0; }
enum Phy { ACT, PRE, RD, WR, REF };
enum Kind { ScrubRead, RepairWrite, ForegroundRead };
enum FgId { Fg0, Witness2, Fg1, FgCount };
constexpr std::array<unsigned, lanes> total_native{3, 3, 1, 1};
constexpr std::array<unsigned, lanes> total_reads{2, 2, 1, 1};
constexpr std::array<unsigned, lanes> total_writes{1, 1, 0, 0};

struct Fg {
    unsigned client, lane, tag;
};
constexpr std::array<Fg, FgCount> foreground{{{0, 0, 0x45}, {1, 2, 0x45}, {1, 1, 0x77}}};
constexpr std::array<unsigned, lanes> foreground_for{Fg0, Fg1, Witness2, FgCount};

Beat pattern(unsigned lane) {
    Beat data{};
    for (unsigned i = 0; i < data.size(); ++i)
        data[i] = Byte((0x7d * (lane + 1)) ^ (0xab * (i + 13)) ^ (i >> 2));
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

struct Flight {
    Kind kind;
    unsigned tag, accepted_at;
    bool cas = false, phy_paid = false;
    unsigned token = 0, due = 0;
    Code code{};
};
struct ForegroundState {
    bool admitted = false, lower = false, native_paid = false, accepted = false;
};
struct RunState {
    bool accepted = false, reserved = false, escrowed = false, lower = false;
    bool corrected_read = false, failed_read = false, rewrite = false, raw = false;
    bool visible = false, retired = false;
    unsigned guard_tag = 0, escrowed_at = 0, held = 0;
};
struct Receipt {
    unsigned tag, status, next, attempts, clean, repaired, failed_addr, port, elapsed;
    bool failed;
    bool operator==(const Receipt& other) const {
        return tag == other.tag && status == other.status && next == other.next
            && attempts == other.attempts && clean == other.clean && repaired == other.repaired
            && failed_addr == other.failed_addr && port == other.port
            && elapsed == other.elapsed && failed == other.failed;
    }
};

class Bench {
    VerilatedContext ctx_;
    Vtb_hbm3e_banked_guarded_secded_patrol_service_top d_{&ctx_};
    std::array<Beat, lanes> payload_{};
    std::array<Code, lanes> original_{}, clean_{}, backing_{};
    std::array<std::optional<Flight>, lanes> in_flight_{};
    std::array<std::array<std::optional<unsigned>, 8>, lanes> open_rows_{};
    std::array<RunState, lanes> runs_{};
    std::array<ForegroundState, FgCount> fg_{};
    std::array<std::optional<Receipt>, lanes> held_rsp_{};
    std::array<std::optional<unsigned>, fg_clients> offered_fg_{};
    std::array<unsigned, lanes> native_admits_{}, native_returns_{}, phy_reads_{}, phy_writes_{}, phy_returns_{}, ref_{};

    unsigned checks_ = 0, cycles_ = 0, offered_runs_ = run_mask, run_credits_ = 0;
    unsigned hints_ = 2, hint_edges_ = 0, raw_pressure_edges_ = 0, rewrite_hold_edges_ = 0;
    unsigned queued_hold_edges_ = 0, guard_rtn_mask_ = 0, run_retire_mask_ = 0, fg_accepted_mask_ = 0;
    unsigned pure_ecc_corrected_ = 0, pure_ecc_error_ = 0, guard_write_acks_ = 0;
    unsigned peer_repair_while_held_ = 0, peer_readback_while_held_ = 0;
    bool hold_older_rewrite_ = true;
    std::string phase_ = "reset";

    void need(bool predicate, const char* reason) {
        ++checks_;
        if (!predicate)
            throw std::runtime_error("cycle " + std::to_string(cycles_) + " " + phase_ + ": " + reason);
    }

    template<class F>
    void until(F finished, const char* reason) {
        for (unsigned i = 0; i < wait_budget && !finished(); ++i) tick();
        need(finished(), reason);
    }

    void offer(unsigned id) {
        const auto c = foreground[id].client;
        need(!offered_fg_[c] && !fg_[id].admitted && !fg_[id].accepted,
             "fixture replaced a genuine unaccepted foreground offer");
        offered_fg_[c] = id;
    }

    void seed() {
        for (unsigned l = 0; l < lanes; ++l) {
            payload_[l] = pattern(l);
            clean_[l] = encode(payload_[l]);
            original_[l] = clean_[l];
            for (unsigned p = 0; p < l; ++p)
                need(clean_[l] != clean_[p] && (global(l) >> 2) == (global(p) >> 2)
                     && (global(l) & 3u) == l, "physical lanes do not have independent patterns at one normalized beat");
        }
        original_[0][0] ^= 0x10; // One real code bit in lane 0's first codeword.
        original_[1][9] ^= 0x20; // One real code bit in lane 1's second codeword.
        original_[3][0] ^= 0x30; // Two bits in the SAME 72-bit codeword.
        backing_ = original_;
    }

    bool older_rewrite_owed() const {
        const auto& f = in_flight_[0];
        return f && f->kind == RepairWrite && f->cas && !f->phy_paid;
    }

    bool native_result_expected(unsigned l) const {
        return native_admits_[l] != native_returns_[l];
    }

    Kind next_kind(unsigned l) {
        const auto n = native_admits_[l];
        need(n < total_native[l], "unplanned native traffic on this lane");
        if (l == 2 || n == 2) return ForegroundRead;
        return n == 1 ? RepairWrite : ScrubRead;
    }

    void drive() {
        d_.clk = 0;
        d_.foreground_busy_hint = hints_;
        d_.patrol_run_valid = offered_runs_;
        d_.patrol_rsp_ready = run_credits_;
        d_.patrol_ctrl_valid = 0;
        d_.fg_req_valid = 0;
        d_.fg_req_write = 0;
        d_.fg_rsp_ready = 3;
        d_.phy_cmd_ready = all_lanes;
        d_.phy_cpl_valid = 0;
        d_.phy_cpl_error = 0; // ECC outcomes must come from raw codeword bits.
        for (unsigned c = 0; c < fg_clients; ++c) {
            d_.fg_req_beat[c] = 0;
            d_.fg_req_tag[c] = 0;
            d_.fg_req_strobe[c] = 0;
            pack(d_.fg_req_data[c], Beat{});
            if (offered_fg_[c]) {
                const auto& q = foreground[*offered_fg_[c]];
                d_.fg_req_valid |= 1u << c;
                d_.fg_req_beat[c] = global(q.lane);
                d_.fg_req_tag[c] = q.tag;
            }
        }
        for (unsigned l = 0; l < lanes; ++l) {
            d_.patrol_run_tag[l] = patrol_tag;
            d_.patrol_run_start_addr[l] = start_addr;
            d_.patrol_run_end_addr[l] = end_addr;
            d_.patrol_run_max_attempts[l] = 1;
            d_.patrol_run_max_cycles[l] = next_deadline;
            d_.patrol_run_gap_cycles[l] = 1;
            d_.patrol_ctrl_tag[l] = 0;
            d_.patrol_ctrl_op[l] = 0;
            d_.phy_cpl_token[l] = 0;
            Code code{};
            const auto& f = in_flight_[l];
            if (f && f->cas && !f->phy_paid && f->due <= cycles_
                    && !(l == 0 && f->kind == RepairWrite && hold_older_rewrite_)) {
                d_.phy_cpl_valid |= 1u << l;
                d_.phy_cpl_token[l] = f->token;
                if (f->kind != RepairWrite) code = f->code;
            }
            pack(d_.phy_cpl_rcode[l], code);
        }
        d_.eval();
    }

    void pressure_and_holds() {
        unsigned busy = hints_;
        for (unsigned c = 0; c < fg_clients; ++c)
            if (bit(d_.fg_req_valid, c)) busy |= 1u << (d_.fg_req_beat[c] & 3u);
        need(d_.observed_foreground_busy == busy,
             "foreground pressure was not the union of this lane's raw offers and its own hint");
        if (d_.fg_req_valid) ++raw_pressure_edges_;
        if (bit(hints_, 1) && runs_[1].accepted) {
            ++hint_edges_;
            need(bit(d_.patrol_busy, 1) && !bit(d_.patrol_paused | d_.observed_reserve_fire
                     | d_.scrub_req_valid | d_.patrol_rsp_valid, 1)
                 && !runs_[1].reserved && !runs_[1].lower && native_admits_[1] == 0,
                 "a locally deferred run reserved, completed, moved or mislabeled the hint as a control pause");
        }
        if (hold_older_rewrite_ && older_rewrite_owed()) {
            ++rewrite_hold_edges_;
            need(!bit(d_.phy_cpl_valid | d_.patrol_rsp_valid, 0) && !runs_[0].rewrite
                 && !runs_[0].raw && backing_[0] == original_[0] && !fg_[Fg0].native_paid,
                 "held physical repair was paid, published or changed backing before its true return");
            if (fg_[Fg0].lower) {
                ++queued_hold_edges_;
                need(native_admits_[0] == 2 && !bit(d_.native_req_valid, 0)
                     && !bit(d_.fg_rsp_valid, 0),
                     "same-beat foreground escaped an older held real write reservation");
            }
        }
    }

    void patrol_offers() {
        for (unsigned l = 0; l < lanes; ++l) {
            auto& run = runs_[l];
            if (bit(d_.observed_reserve_fire, l)) {
                need(bit(run_mask, l) && run.accepted && !run.reserved && !run.escrowed
                     && !bit(d_.observed_foreground_busy, l), "wrong lane or busy run took a new patrol reservation");
                run.reserved = true;
            }
            if (!bit(d_.scrub_req_valid, l)) continue;
            need(run.reserved && !run.escrowed && d_.scrub_req_op[l] == 2
                 && d_.scrub_req_beat[l] == global(l) && bit(d_.scrub_req_zero, l),
                 "scrub escrow lost its exact lane address, operation or unused payload");
            if (bit(d_.scrub_req_ready, l)) {
                run.escrowed = true;
                run.guard_tag = d_.scrub_req_tag[l];
                run.escrowed_at = cycles_;
            }
        }
    }

    void stock_guard_offers() {
        for (unsigned l = 0; l < lanes; ++l) {
            const auto take = unsigned(d_.lane_req_valid[l] & d_.lane_req_ready[l]);
            need(!take || !(take & (take - 1)), "one true lane guard accepted multiple clients on one edge");
            for (unsigned c = 0; c < fg_clients + lanes; ++c) {
                if (!bit(d_.lane_req_valid[l], c)) continue;
                need(d_.lane_req_local[l][c] == local_beat, "guard offer lost address bits beyond the two lane bits");
                if (c >= fg_clients) {
                    auto& run = runs_[l];
                    need(c == fg_clients + l && run.escrowed && run.escrowed_at < cycles_ && !run.lower
                         && d_.lane_req_op[l][c] == 2 && d_.lane_req_tag[l][c] == run.guard_tag,
                         "an actual lane's SCRUB client, op or escrow tag was not preserved");
                    if (bit(take, c)) run.lower = true;
                } else {
                    const auto id = foreground_for[l];
                    need(id < FgCount, "a foreground request reached the uncorrectable scrub's lane");
                    auto& f = fg_[id];
                    need(c == foreground[id].client && f.admitted && !f.lower
                         && d_.lane_req_op[l][c] == 0 && d_.lane_req_tag[l][c] == foreground[id].tag,
                         "real guard foreground admission was misrouted, retagged or duplicated");
                    if (bit(take, c)) {
                        if (id == Fg0)
                            need(runs_[0].lower && older_rewrite_owed() && hold_older_rewrite_,
                                 "same-beat foreground was not queued behind a genuine accepted older repair");
                        f.lower = true;
                    }
                }
            }
        }
    }

    void native_offers() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.native_req_valid, l)) continue;
            need(!in_flight_[l] && !native_result_expected(l), "overlapping or mismatched real native debt");
            const auto kind = next_kind(l);
            const bool write = kind == RepairWrite;
            if (kind == ForegroundRead) {
                const auto id = foreground_for[l];
                need(id < FgCount && fg_[id].lower && !fg_[id].native_paid
                     && (l == 2 || runs_[l].rewrite) && backing_[l] == clean_[l],
                     "foreground offered before the actual matching repair WRITE settled");
            } else {
                need(runs_[l].lower && !runs_[l].raw, "native patrol use lacked a real stock guard admission");
                if (write)
                    need(runs_[l].corrected_read && !runs_[l].failed_read && !runs_[l].rewrite,
                         "guard attempted a repair before a genuine corrected read or after failure");
            }
            need(bit(d_.native_req_write, l) == write && d_.native_req_beat[l] == local_beat
                 && unpack<64>(d_.native_req_data[l]) == (write ? payload_[l] : Beat{}),
                 "native request lost the normalized local beat, exact repaired bytes or operation");
            if (bit(d_.native_req_ready, l)) {
                in_flight_[l] = Flight{kind, unsigned(d_.native_req_tag[l]), cycles_};
                ++native_admits_[l];
            }
        }
    }

    void physical_commands() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.phy_cmd_valid & d_.phy_cmd_ready, l)) continue;
            const unsigned op = d_.phy_cmd_op[l], b = d_.phy_cmd_bank[l], r = d_.phy_cmd_row[l];
            const unsigned c = d_.phy_cmd_col[l], token = d_.phy_cmd_token[l];
            const auto code = unpack<72>(d_.phy_cmd_wcode[l]);
            need(b < 8 && op <= REF, "unknown physical command shape");
            auto& open = open_rows_[l][b];
            if (op == RD || op == WR) {
                auto& debt = in_flight_[l];
                need(debt && !debt->cas && debt->accepted_at < cycles_ && open && *open == r
                     && (r * 8 + b) * 64 + c == local_beat, "physical CAS lacked its true earlier native owner and row");
                auto& f = *debt;
                const bool write = f.kind == RepairWrite;
                need(op == (write ? WR : RD) && token < 64
                     && code == (write ? clean_[l] : Code{}),
                     "PHY direction, full exact SECDED repair code, or token width changed");
                f.cas = true;
                f.token = token;
                f.due = cycles_ + 4;
                f.code = write ? code : backing_[l];
                if (write) ++phy_writes_[l];
                else ++phy_reads_[l];
            } else {
                need(code == Code{} && token == 0, "non-CAS physical command carried a data token");
                if (op == ACT) {
                    need(!open, "ACT accepted into an open bank");
                    open = r;
                } else if (op == PRE) {
                    need(bool(open), "PRE accepted with no active row");
                    open.reset();
                } else {
                    need(!open, "real refresh arrived before its bank closed");
                    ++ref_[l];
                }
            }
        }
    }

    void native_results() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.native_rsp_valid, l)) continue;
            auto& debt = in_flight_[l];
            need(debt && debt->cas && debt->phy_paid && native_result_expected(l)
                 && d_.native_rsp_tag[l] == debt->tag, "native terminal did not match its genuinely paid lower token/tag");
            const auto kind = debt->kind;
            const bool write = kind == RepairWrite;
            const bool corrected = kind == ScrubRead && l < 2;
            const bool error = kind == ScrubRead && l == 3;
            need(bit(d_.native_rsp_write, l) == write && bit(d_.native_rsp_corrected, l) == corrected
                 && bit(d_.native_rsp_error, l) == error
                 && unpack<64>(d_.native_rsp_data[l]) == ((write || error) ? Beat{} : payload_[l]),
                 "native return failed exact modeled SECDED data, correction or true uncorrectable classification");
            if (!bit(d_.native_rsp_ready, l)) continue;
            auto& run = runs_[l];
            if (corrected) {
                need(!run.corrected_read, "duplicate corrected read");
                run.corrected_read = true;
                ++pure_ecc_corrected_;
            } else if (error) {
                need(!run.failed_read, "duplicate uncorrectable read");
                run.failed_read = true;
                ++pure_ecc_error_;
            } else if (write) {
                need(!run.rewrite && backing_[l] == clean_[l], "actual WRITE terminal lacked the exact committed repair");
                run.rewrite = true;
                ++guard_write_acks_;
                if (l == 1 && older_rewrite_owed() && hold_older_rewrite_) ++peer_repair_while_held_;
            } else {
                auto& fg = fg_[foreground_for[l]];
                need(!fg.native_paid && backing_[l] == clean_[l], "foreground did not see clean exact physical codeword");
                fg.native_paid = true;
            }
            ++native_returns_[l];
            debt.reset();
        }
    }

    void physical_returns() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.phy_cpl_valid, l)) continue;
            auto& debt = in_flight_[l];
            need(debt && debt->cas && !debt->phy_paid && debt->due <= cycles_
                 && d_.phy_cpl_token[l] == debt->token && !bit(d_.phy_cpl_error, l),
                 "a modeled PHY completion did not pay its exact actual accepted CAS");
            const bool write = debt->kind == RepairWrite;
            need(unpack<72>(d_.phy_cpl_rcode[l]) == (write ? Code{} : debt->code),
                 "true physical return differed from the codeword latched at CAS");
            if (!bit(d_.phy_cpl_ready, l)) continue;
            if (write) {
                need(backing_[l] == original_[l] && debt->code == clean_[l] && original_[l] != clean_[l],
                     "modeled WRITE changed physical bytes before its real completion or wrote a wrong codeword");
                backing_[l] = debt->code;
            }
            debt->phy_paid = true;
            ++phy_returns_[l];
        }
    }

    void raw_patrol_results() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.scrub_rsp_valid, l)) continue;
            auto& run = runs_[l];
            const bool failed = l == 3;
            need(run.lower && !run.raw && (failed ? run.failed_read : run.rewrite)
                 && d_.scrub_rsp_op[l] == 2 && d_.scrub_rsp_tag[l] == run.guard_tag
                 && bit(d_.scrub_rsp_zero, l) && bit(d_.scrub_rsp_error, l) == failed
                 && bit(d_.scrub_rsp_corrected, l) == !failed,
                 "true SCRUB guard terminal lacked its paid repair/failure and exact tag/shape");
            if (bit(d_.scrub_rsp_ready, l)) {
                run.raw = true;
                guard_rtn_mask_ |= 1u << l;
            }
        }
    }

    void run_results() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (held_rsp_[l]) need(bit(d_.patrol_rsp_valid, l), "held typed patrol receipt withdrew VALID");
            if (!bit(d_.patrol_rsp_valid, l)) continue;
            auto& run = runs_[l];
            const Receipt q{
                d_.patrol_rsp_tag[l], d_.patrol_rsp_status[l], d_.patrol_rsp_next_addr[l],
                d_.patrol_rsp_attempted[l], d_.patrol_rsp_clean[l], d_.patrol_rsp_repaired[l],
                d_.patrol_rsp_failed_addr[l], d_.patrol_rsp_port_status[l], d_.patrol_rsp_elapsed_cycles[l],
                bit(d_.patrol_rsp_failed_valid, l),
            };
            const bool failed = l == 3;
            need(run.raw && !run.retired && bit(d_.patrol_busy, l) && !bit(d_.patrol_run_ready, l)
                 && q.tag == patrol_tag && q.attempts == 1 && q.clean == 0
                 && q.elapsed > 0 && q.elapsed < next_deadline,
                 "typed terminal lacked true debt, actual run identity or exact one-attempt counts");
            need(q.status == (failed ? 5u : 0u) && q.port == (failed ? 4u : 0u)
                 && q.next == (failed ? start_addr : end_addr) && q.repaired == (failed ? 0u : 1u)
                 && q.failed == failed && q.failed_addr == (failed ? start_addr : 0u),
                 "typed SECDED patrol result lost the exact failure, repaired count or local cursor");
            run.visible = true;
            if (held_rsp_[l]) need(*held_rsp_[l] == q, "held typed patrol tuple mutated, including elapsed or first-failure address");
            if (bit(d_.patrol_rsp_ready, l)) {
                run.retired = true;
                run_retire_mask_ |= 1u << l;
                held_rsp_[l].reset();
            } else {
                held_rsp_[l] = q;
                ++run.held;
            }
        }
    }

    void foreground_results() {
        for (unsigned c = 0; c < fg_clients; ++c) {
            if (!bit(d_.fg_rsp_valid, c)) continue;
            unsigned id = FgCount;
            for (unsigned i = 0; i < FgCount; ++i)
                if (foreground[i].client == c && foreground[i].tag == d_.fg_rsp_tag[c]
                        && fg_[i].admitted && !fg_[i].accepted) {
                    need(id == FgCount, "foreground receipt had ambiguous client ownership");
                    id = i;
                }
            need(id < FgCount, "unowned foreground result");
            const unsigned l = foreground[id].lane;
            need(fg_[id].lower && fg_[id].native_paid && backing_[l] == clean_[l]
                 && !bit(d_.fg_rsp_write | d_.fg_rsp_corrected | d_.fg_rsp_error, c)
                 && unpack<64>(d_.fg_rsp_data[c]) == payload_[l],
                 "real foreground READ did not return clean full data and exact owner");
            if (!bit(d_.fg_rsp_ready, c)) continue;
            if (id == Fg1) {
                need(older_rewrite_owed() && hold_older_rewrite_ && runs_[1].visible && !runs_[1].retired,
                     "peer clean readback did not progress while other physical/own public debt remained");
                ++peer_readback_while_held_;
            }
            if (id == Witness2)
                need(bit(hints_, 1) && older_rewrite_owed() && hold_older_rewrite_ && !runs_[2].accepted,
                     "clean sentinel did not progress separately from held repair and deferred run");
            fg_[id].accepted = true;
            fg_accepted_mask_ |= 1u << id;
        }
    }

    void host_requests() {
        for (unsigned l = 0; l < lanes; ++l) {
            if (!bit(d_.patrol_run_valid & d_.patrol_run_ready, l)) continue;
            need(bit(offered_runs_, l) && !runs_[l].accepted && d_.patrol_run_tag[l] == patrol_tag
                 && d_.patrol_run_start_addr[l] == start_addr && d_.patrol_run_end_addr[l] == end_addr
                 && d_.patrol_run_max_attempts[l] == 1 && d_.patrol_run_gap_cycles[l] == 1
                 && d_.patrol_run_max_cycles[l] == next_deadline,
                 "actual patrol run admission did not match exact full local window and budget");
            runs_[l].accepted = true;
            offered_runs_ &= ~(1u << l);
        }
        for (unsigned c = 0; c < fg_clients; ++c) {
            if (!bit(d_.fg_req_valid & d_.fg_req_ready, c)) continue;
            need(offered_fg_[c].has_value(), "foreground accepted without a true offered tuple");
            const auto id = *offered_fg_[c];
            const auto& q = foreground[id];
            need(q.client == c && !fg_[id].admitted && d_.fg_req_beat[c] == global(q.lane)
                 && d_.fg_req_tag[c] == q.tag && !bit(d_.fg_req_write, c)
                 && d_.fg_req_strobe[c] == 0 && unpack<64>(d_.fg_req_data[c]) == Beat{},
                 "foreground accept did not carry original role, full beat, tag and READ shape");
            fg_[id].admitted = true;
            offered_fg_[c].reset();
        }
    }

    void tick() {
        need(cycles_ < model_budget, "bounded four-lane patrol run did not finish");
        drive();
        if (!d_.reset) {
            need(!(d_.guard_protocol_fault || d_.lane_guard_protocol_fault || d_.router_protocol_fault
                 || d_.phy_protocol_fault || d_.refresh_overdue || d_.patrol_protocol_fault
                 || d_.patrol_control_fault), "legitimate scrub or modeled ECC created an unexpected protocol/timing fault");
            need(!bit(d_.patrol_busy | d_.patrol_rsp_valid | d_.observed_reserve_fire, 2),
                 "a lane without a run authorization started or completed a patrol");
            pressure_and_holds();
            native_offers();
            physical_commands();
            native_results(); // Compare pre-edge native return before paying this edge's PHY return.
            physical_returns();
            raw_patrol_results();
            run_results();
            foreground_results();
            patrol_offers();
            stock_guard_offers();
            host_requests();
        }
        ctx_.timeInc(1);
        d_.clk = 1;
        d_.eval();
        ctx_.timeInc(1);
        ++cycles_;
    }

public:
    Bench(int argc, char** argv) { ctx_.commandArgs(argc, argv); }

    void run() {
        seed();
        d_.reset = 1;
        for (unsigned i = 0; i < 4; ++i) tick();
        d_.reset = 0;

        phase_ = "hint holds lane 1; lane 0 correction and lane 3 decode";
        until([&] { return older_rewrite_owed() && runs_[3].visible; },
              "did not see true accepted older repair and independently typed uncorrectable SECDED");
        need(!offered_runs_ && hint_edges_ >= hold_edges && runs_[0].corrected_read
             && !runs_[0].rewrite && runs_[3].failed_read && !runs_[3].retired
             && native_admits_[1] == 0 && phy_writes_[3] == 0,
             "initial simultaneous run credit, selected hint, genuine correction or no-write failure was missing");

        phase_ = "same-beat foreground enters old guard; clean lane 2 witness";
        offer(Fg0);
        offer(Witness2);
        until([&] { return fg_[Fg0].lower && fg_[Witness2].accepted; },
              "younger same-beat guard input or independent clean sentinel did not actually progress");
        need(older_rewrite_owed() && !fg_[Fg0].native_paid && !fg_[Fg0].accepted,
             "same-beat foreground passed the unpaid old write");
        hints_ = 0;

        phase_ = "peer lane 1 genuinely repairs and reads back under old WRITE debt";
        until([&] { return runs_[1].visible; }, "released peer never produced its genuine repaired run result");
        need(!runs_[1].retired && peer_repair_while_held_ == 1 && older_rewrite_owed(),
             "peer repair needed the other lane's old completion or public receipt release");
        offer(Fg1);
        until([&] { return fg_[Fg1].accepted; }, "clean peer foreground readback did not retire while its patrol receipt was held");
        need(queued_hold_edges_ >= hold_edges && peer_readback_while_held_ == 1
             && fg_[Fg0].lower && !fg_[Fg0].native_paid && !fg_[Fg0].accepted
             && older_rewrite_owed() && (d_.patrol_rsp_valid & 10) == 10,
             "repair/foreground overlap was not held on independent real channels/owners");

        phase_ = "real lane 0 WRITE credit unlocks younger clean foreground";
        hold_older_rewrite_ = false;
        until([&] { return runs_[0].visible && fg_[Fg0].accepted; },
              "exact old WRITE settlement did not release original run and true younger clean readback");
        for (unsigned i = 0; i < hold_edges; ++i) tick();
        need((d_.patrol_rsp_valid & run_mask) == run_mask && !run_retire_mask_
             && runs_[0].held >= hold_edges && runs_[1].held >= hold_edges && runs_[3].held >= hold_edges,
             "did not hold all three actual independent typed receipts without consumer credit");

        phase_ = "independent held result retirement";
        run_credits_ = 10;
        until([&] { return run_retire_mask_ == 10; }, "peer repair and media-failure receipts did not retire with lane 0 held");
        need(held_rsp_[0].has_value() && !runs_[0].retired, "peer credit released the original lane's held typed result");
        run_credits_ = 1;
        until([&] { return run_retire_mask_ == run_mask; }, "last matching typed patrol result did not actually retire");
        for (unsigned i = 0; i < hold_edges; ++i) tick();

        for (unsigned l = 0; l < lanes; ++l) {
            need(!in_flight_[l] && native_admits_[l] == total_native[l] && native_returns_[l] == total_native[l]
                 && phy_reads_[l] == total_reads[l] && phy_writes_[l] == total_writes[l]
                 && phy_returns_[l] == total_native[l] && ref_[l] > 0,
                 "true per-lane native/physical debt, read/write counts or scheduler refresh did not reconcile");
            need(backing_[l] == (l < 2 ? clean_[l] : original_[l]) && !held_rsp_[l]
                 && runs_[l].retired == bit(run_mask, l)
                 && runs_[l].failed_read == (l == 3) && runs_[l].rewrite == (l < 2),
                 "repair wrote another lane or an uncorrectable lane rewrote or lost its typed owner");
        }
        need(guard_rtn_mask_ == run_mask && fg_accepted_mask_ == 7 && !offered_fg_[0] && !offered_fg_[1]
             && !d_.patrol_busy && d_.patrol_run_ready == all_lanes && !d_.patrol_rsp_valid && !d_.fg_rsp_valid
             && pure_ecc_corrected_ == 2 && pure_ecc_error_ == 1 && guard_write_acks_ == 2,
             "complete exact outward read, scrub and typed retirement evidence did not balance");
        d_.final();
        std::cout << "PASS hbm3e_banked_guarded_secded_patrol_service checks=" << checks_
                  << " cycles=" << cycles_ << " run_mask=" << run_retire_mask_ << " guard_mask=" << guard_rtn_mask_
                  << " foreground_mask=" << fg_accepted_mask_ << " hinted_edges=" << hint_edges_
                  << " raw_pressure_edges=" << raw_pressure_edges_ << " rewrite_hold=" << rewrite_hold_edges_
                  << " same_beat_hold=" << queued_hold_edges_ << " corrected_reads=" << pure_ecc_corrected_
                  << " uncorrectable_reads=" << pure_ecc_error_ << " repair_acks=" << guard_write_acks_
                  << " peer_repair=" << peer_repair_while_held_ << " peer_readback=" << peer_readback_while_held_
                  << " phy0_reads=" << phy_reads_[0] << " phy1_reads=" << phy_reads_[1]
                  << " phy2_reads=" << phy_reads_[2] << " phy3_reads=" << phy_reads_[3]
                  << " phy0_writes=" << phy_writes_[0] << " phy1_writes=" << phy_writes_[1]
                  << " held0=" << runs_[0].held << " held1=" << runs_[1].held << " held3=" << runs_[3].held
                  << " failed_addr=" << start_addr << " refresh_total=" << (ref_[0]+ref_[1]+ref_[2]+ref_[3])
                  << '\n';
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        Bench(argc, argv).run();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL hbm3e_banked_guarded_secded_patrol_service " << error.what() << '\n';
        return 1;
    }
}
