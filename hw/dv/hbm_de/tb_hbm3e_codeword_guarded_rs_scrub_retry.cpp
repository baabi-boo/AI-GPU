// SPDX-License-Identifier: Apache-2.0
#include "Vtb_hbm3e_codeword_guarded_rs_scrub_retry_top.h"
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
using Data = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr Word beat_a = 0x1448eca; // lane 0, row 0x5123, bank 5, column 0x25
constexpr unsigned read = 0, scrub = 2, client_count = 3, max_cycles = 4096, wait_cycles = 900;
constexpr unsigned native_phase = 4; // GUARD_DEPTH=4: two low slot bits, then the phase bit.
constexpr unsigned phy_rd = 2, phy_wr = 3;
constexpr char original_raw[] =
    "13385d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e";
constexpr char original_rs[] =
    "13385d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e8509d3cf4034d7e0";
static_assert(sizeof(original_raw) == 129 && sizeof(original_rs) == 145);

enum Job : unsigned { FailScrub, QueuedRead, RetryScrub, FinalRead, Jobs };
enum Cas : unsigned { FirstEvaluate, FailWrite, ReadCorrupt, RetryEvaluate, GoodWrite, ReadClean, Cases };
struct ClientPlan {
    unsigned client, tag, op;
    Cas terminal;
    bool corrected, error;
};
constexpr std::array<ClientPlan, Jobs> client_plan{{
    {1, 0xa1, scrub, FailWrite, false, true},
    {0, 0x42, read, ReadCorrupt, true, false},
    {1, 0xd3, scrub, GoodWrite, true, false},
    {0, 0x64, read, ReadClean, false, false}
}};
struct CasPlan { Job owner; bool write, corrected, error; };
constexpr std::array<CasPlan, Cases> cas_plan{{
    {FailScrub, false, true, false}, {FailScrub, true, false, true},
    {QueuedRead, false, true, false},
    {RetryScrub, false, true, false}, {RetryScrub, true, false, false},
    {FinalRead, false, false, false}
}};

unsigned digit(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
    throw std::runtime_error("invalid exact reference hex digit");
}

template <unsigned N>
std::array<Byte, N> literal(const char* s) {
    std::array<Byte, N> data{};
    for (unsigned b = 0; b < N; ++b)
        data[b] = static_cast<Byte>((digit(s[2*b]) << 4) | digit(s[2*b+1]));
    if (s[2*N] != '\0')
        throw std::runtime_error("overlong encoded fixture");
    return data;
}

template <unsigned N, typename Wide>
std::array<Byte, N> unpack(const Wide& wide) {
    std::array<Byte, N> data{};
    for (unsigned b = 0; b < N; ++b)
        data[b] = static_cast<Byte>(wide[b/4] >> (8*(b%4)));
    return data;
}

template <unsigned N, typename Wide>
void pack(Wide& wide, const std::array<Byte, N>& data) {
    static_assert(N % 4 == 0);
    for (unsigned w = 0; w < N / 4; ++w) {
        wide[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            wide[w] |= Word(data[4*w + b]) << (8*b);
    }
}

struct Client {
    std::optional<Job> offer, live;
    bool held = false;
};
struct Flight {
    Cas step;
    unsigned token, due;
    Code exact;
};
struct Totals {
    unsigned accepted = 0, retired = 0, scrubs = 0, foreground = 0;
    unsigned native_req = 0, native_rsp = 0, native_write = 0, native_corrected = 0, native_errors = 0;
    unsigned phy_req = 0, phy_rsp = 0, phy_write = 0, phy_errors = 0, model_commits = 0;
    unsigned hold_old = 0, hold_failed_write = 0, hold_good_write = 0, hold_failure = 0, quiet_no_retry = 0;
    unsigned before_old_ack = 0, before_retry_ack = 0, read_after_error = 0, read_after_repair = 0;
};

class Bench {
public:
    Bench() : raw(literal<64>(original_raw)), clean(literal<72>(original_rs)), corrupt(clean), media(clean) {
        // Persist exactly one changed bit in each alternating RS symbol stream.
        // No read-response bit flip is performed by the PHY transactor.
        corrupt[0] ^= 0x04; // Packed bit 2, byte 0, even stream.
        corrupt[1] ^= 0x10; // Packed bit 12, byte 1, odd stream.
        media = corrupt;
        for (unsigned i = 0; i < raw.size(); ++i)
            verify(raw[i] == clean[i], "independent raw reference differs from systematic RS code");
        for (unsigned i = 0; i < corrupt.size(); ++i)
            verify((corrupt[i] ^ clean[i]) == (i == 0 ? 4u : i == 1 ? 16u : 0u),
                   "stored fault is not exactly one bit in each of two interleaved symbols");

        dut.clk = 0;
        dut.reset = 1;
        dut.req_valid = dut.rsp_ready = 0;
        for (unsigned q = 0; q < clients.size(); ++q) {
            dut.req_op[q] = dut.req_beat[q] = dut.req_tag[q] = 0;
            dut.req_strobe[q] = 0;
            pack<64>(dut.req_data[q], Data{});
        }
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_write = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            pack<72>(dut.phy_cpl_rcode[lane], Code{});
        }
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0; dut.eval();
            dut.clk = 1; dut.eval();
        }
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
        verify(dut.storage_format == 1 && !dut.rsp_valid && !dut.native_req_valid && !dut.native_rsp_valid,
               "expected quiet released guard in actual RS format");
    }

    void run() {
        offer(FailScrub);
        wait([&] { return has_pending(FirstEvaluate); }, "real first corrective READ token not owed");
        offer(QueuedRead);
        wait([&] { return accepted[QueuedRead]; }, "younger same-beat READ not accepted by actual guard");
        verify(has_pending(FirstEvaluate) && !phy_paid[FirstEvaluate] && !native_paid[FirstEvaluate],
               "younger requester was not registered before actual old READ returned");
        ++total.before_old_ack;
        hold(8);
        unstall[FirstEvaluate] = true;

        wait([&] { return has_pending(FailWrite); }, "initial corrected read did not cause its real repair WRITE");
        hold(16);
        verify(has_pending(FailWrite) && !phy_paid[FailWrite] && !native_paid[FailWrite] &&
               !visible(FailScrub) && !visible(QueuedRead) && media == corrupt,
               "owned matching WRITE token failed to hold client/native work");
        unstall[FailWrite] = true;

        wait([&] { return visible(FailScrub); }, "matching write error did not become a real held SCRUB failure");
        wait([&] { return visible(QueuedRead); }, "queued read did not resume after matching native write error");
        verify(visible(FailScrub) && native_paid[FailWrite] && phy_paid[FailWrite] &&
               media == corrupt && total.model_commits == 0, "post-error read did not retain the persistent corrupt model");
        hold(5);
        take(QueuedRead);
        hold(8);
        take(FailScrub);

        // A guard failure must not start any automatic write or hidden retry.
        // The test model declines to commit the error ACK; real hardware
        // storage after a failed WRITE is not assumed by this regression.
        for (unsigned n = 0; n < 8; ++n) {
            tick();
            verify(total.native_req == 3 && total.phy_req == 3 && !pending &&
                   !dut.native_req_valid && !dut.rsp_valid && media == corrupt,
                   "no explicit retry had been accepted, but the guard made further work or mutated backing");
            ++total.quiet_no_retry;
        }

        offer(RetryScrub);
        wait([&] { return has_pending(GoodWrite); }, "fresh explicit SCRUB did not read corruption and issue exact rewrite");
        offer(FinalRead);
        wait([&] { return accepted[FinalRead]; }, "post-retry same-beat read was not truly queued");
        verify(has_pending(GoodWrite) && !native_paid[GoodWrite] && media == corrupt && total.model_commits == 0,
               "newer read was not admitted while retry WRITE genuinely owed");
        ++total.before_retry_ack;
        hold(8);
        unstall[GoodWrite] = true;
        wait([&] { return visible(RetryScrub); }, "matching good WRITE ACK did not retire the actual retry");
        wait([&] { return visible(FinalRead); }, "actual post-repair read did not return clean data");
        verify(visible(RetryScrub) && native_paid[GoodWrite] && phy_paid[GoodWrite] &&
               media == clean && total.model_commits == 1, "final clean read preceded the only true model commit");
        take(FinalRead);
        take(RetryScrub);
        hold(4);
        verify_totals();
    }

    void report() const {
        std::cout << "PASS hbm3e_codeword_rs_scrub_retry checks=" << checks << " cycles=" << cycles
                  << " format=" << unsigned(dut.storage_format) << " accepted=" << total.accepted << " retired=" << total.retired
                  << " scrub_requests=" << total.scrubs << " foreground_requests=" << total.foreground
                  << " native_requests=" << total.native_req << " native_returns=" << total.native_rsp
                  << " native_reads=" << total.native_req - total.native_write << " native_writes=" << total.native_write
                  << " native_corrected_reads=" << total.native_corrected << " native_write_errors=" << total.native_errors
                  << " phy_reads=" << total.phy_req - total.phy_write << " phy_writes=" << total.phy_write
                  << " phy_returns=" << total.phy_rsp << " phy_write_errors=" << total.phy_errors
                  << " lane0=" << total.phy_req << " lane1=0" << " model_commits=" << total.model_commits
                  << " failed_scrub=" << unsigned(consumed[FailScrub]) << " corrected_read=" << unsigned(consumed[QueuedRead])
                  << " corrected_retry=" << unsigned(consumed[RetryScrub]) << " clean_read=" << unsigned(consumed[FinalRead])
                  << " queued_before_old_ack=" << total.before_old_ack << " queued_before_retry_ack=" << total.before_retry_ack
                  << " old_read_hold=" << total.hold_old << " failed_write_hold=" << total.hold_failed_write
                  << " retry_write_hold=" << total.hold_good_write << " failed_response_hold=" << total.hold_failure
                  << " quiet_without_retry=" << total.quiet_no_retry << " read_after_native_fail=" << total.read_after_error
                  << " read_after_native_retry=" << total.read_after_repair << '\n';
    }

private:
    Vtb_hbm3e_codeword_guarded_rs_scrub_retry_top dut;
    const Data raw;
    const Code clean;
    Code corrupt, media;
    std::array<Client, client_count> clients{};
    std::array<bool, Jobs> accepted{}, consumed{};
    std::array<bool, Cases> native_paid{}, phy_paid{}, unstall{};
    std::array<unsigned, Cases> native_tag{}, phy_token{};
    std::optional<Flight> pending;
    Totals total{};
    unsigned checks = 0, cycles = 0;

    void verify(bool good, const char* why) {
        ++checks;
        if (!good)
            throw std::runtime_error(std::string(why) + " at cycle " + std::to_string(cycles) +
                ", native " + std::to_string(total.native_req) + "/" + std::to_string(total.native_rsp) +
                ", PHY " + std::to_string(total.phy_req) + "/" + std::to_string(total.phy_rsp));
    }
    template <typename Ready>
    void wait(Ready is_ready, const char* why) {
        for (unsigned n = 0; n < wait_cycles && !is_ready(); ++n) tick();
        verify(is_ready(), why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool has_pending(Cas step) const { return pending && pending->step == step; }
    bool visible(Job j) const {
        const unsigned c = client_plan[j].client;
        return clients[c].live == j && (dut.rsp_valid & (1u << c));
    }
    bool allow(Cas step) const {
        return (step != FirstEvaluate && step != FailWrite && step != GoodWrite) || unstall[step];
    }
    void offer(Job j) {
        const auto& p = client_plan[j];
        auto& q = clients[p.client];
        verify(!q.offer && !q.live && !accepted[j], "test tried to replace a held client's request");
        q.offer = j;
        dut.req_valid |= 1u << p.client;
        dut.req_tag[p.client] = p.tag;
        dut.req_beat[p.client] = beat_a;
        dut.req_op[p.client] = p.op;
    }
    void take(Job j) {
        const unsigned c = client_plan[j].client;
        verify(visible(j) && !consumed[j], "attempted to take an absent or unrelated client result");
        dut.rsp_ready = 1u << c;
        tick();
        dut.rsp_ready = 0;
        verify(consumed[j] && !clients[c].live, "true client transfer did not retire exactly the held owner");
    }

    void observe_client_results() {
        for (unsigned c = 0; c < clients.size(); ++c) {
            auto& s = clients[c];
            const unsigned bit = 1u << c;
            const bool valid = dut.rsp_valid & bit;
            if (s.held) verify(valid, "held guard receipt withdrew without a true client acceptance");
            s.held = valid && !(dut.rsp_ready & bit);
            if (!valid) continue;
            verify(s.live.has_value(), "guard offered an unowned typed result");
            const Job j = *s.live;
            const auto& p = client_plan[j];
            verify(phy_paid[p.terminal] && native_paid[p.terminal] && !consumed[j],
                   "guard receipt escaped prior to its actual matched native and physical terminal");
            verify(dut.rsp_tag[c] == p.tag && dut.rsp_op[c] == p.op &&
                   bool(dut.rsp_corrected & bit) == p.corrected && bool(dut.rsp_error & bit) == p.error &&
                   unpack<64>(dut.rsp_data[c]) == (p.op == read ? raw : Data{}),
                   "guard lost typed write-error/correction, public owner or exact data");
            if (s.held && j == FailScrub) ++total.hold_failure;
            if (dut.rsp_ready & bit) {
                consumed[j] = true;
                s.live.reset();
                ++total.retired;
            }
        }
    }
    unsigned observe_client_requests() {
        const unsigned admitted = dut.req_valid & dut.req_ready;
        verify(!(admitted & (admitted - 1)), "physical shared guard took multiple client requests on one edge");
        for (unsigned c = 0; c < clients.size(); ++c) {
            const unsigned bit = 1u << c;
            auto& s = clients[c];
            verify(bool(dut.req_valid & bit) == s.offer.has_value(), "held logical command was not stable");
            if (!s.offer) continue;
            const Job j = *s.offer;
            const auto& p = client_plan[j];
            verify(dut.req_tag[c] == p.tag && dut.req_op[c] == p.op && dut.req_beat[c] == beat_a &&
                   dut.req_strobe[c] == 0 && unpack<64>(dut.req_data[c]) == Data{},
                   "client offered nonfixture command/byte strobe");
            if (!(admitted & bit)) continue;
            verify(!s.live && !accepted[j], "client request duplicated live ownership");
            accepted[j] = true;
            s.live = j;
            ++total.accepted;
            total.scrubs += unsigned(p.op == scrub);
            total.foreground += unsigned(p.op == read);
        }
        return admitted;
    }

    void observe_native_offer() {
        if (!dut.native_req_valid) return;
        const unsigned ordinal = total.native_req;
        const bool write = dut.native_req_write;
        // Valid alone is checked: the real lane may remain !ready while WR
        // is owed. A physical CAS scoreboard cannot observe this condition.
        if (!write && dut.native_req_beat == beat_a && ordinal > FirstEvaluate && ordinal <= ReadCorrupt)
            verify(native_paid[FailWrite], "younger same-beat native READ offered before matched failed repair WRITE retirement");
        if (!write && dut.native_req_beat == beat_a && ordinal > RetryEvaluate && ordinal <= ReadClean)
            verify(native_paid[GoodWrite], "younger same-beat native READ offered before matched successful retry WRITE retirement");

        verify(ordinal < Cases && ordinal == total.native_rsp, "unowned, early or extra native offer while a true native debt remained");
        const auto& p = cas_plan[ordinal];
        const unsigned tag = dut.native_req_tag;
        verify(clients[client_plan[p.owner].client].live == p.owner && write == p.write &&
               dut.native_req_beat == beat_a && bool(tag & native_phase) == write,
               "native offer did not carry exact live owner, address and direction/phase");
        if (write)
            verify(ordinal > 0 && native_paid[ordinal - 1] && tag == (native_tag[ordinal - 1] ^ native_phase),
                   "repair phase changed the accepted reader's slot/generation instead of its phase only");
        if (!dut.native_req_ready) return;
        for (unsigned i = 0; i < ordinal; ++i)
            verify(native_tag[i] != tag, "distinct six-transaction fixture reused a live/recent native phase identifier");
        if (ordinal == ReadCorrupt) {
            verify(native_paid[FailWrite] && phy_paid[FailWrite] && !consumed[FailScrub],
                   "queued native READ was not after genuine failed WRITE but before client receipt");
            ++total.read_after_error;
        }
        if (ordinal == ReadClean) {
            verify(native_paid[GoodWrite] && phy_paid[GoodWrite] && !consumed[RetryScrub],
                   "queued native READ did not observe the real successful rewrite independently of its client receipt");
            ++total.read_after_repair;
        }
        native_tag[ordinal] = tag;
        ++total.native_req;
        total.native_write += unsigned(write);
    }
    void observe_native_return() {
        if (!dut.native_rsp_valid) return;
        const unsigned ordinal = total.native_rsp;
        verify(ordinal < Cases && ordinal < total.native_req && !native_paid[ordinal] && phy_paid[ordinal],
               "native response had no qualified associated physical token terminal");
        const auto& p = cas_plan[ordinal];
        verify(dut.native_rsp_tag == native_tag[ordinal] && bool(dut.native_rsp_write) == p.write,
               "native result changed its recorded phase/direction or owner tag");
        if (ordinal == FailWrite)
            verify(dut.native_rsp_error && !dut.native_rsp_corrected,
                   "matched failed physical repair WRITE lost its native error or kept a correction credit");
        verify(bool(dut.native_rsp_corrected) == p.corrected && bool(dut.native_rsp_error) == p.error,
               "native returned clean/corrected/error status does not match actual model transaction");
        if (dut.native_rsp_ready) {
            native_paid[ordinal] = true;
            ++total.native_rsp;
            total.native_corrected += unsigned(p.corrected);
            total.native_errors += unsigned(p.write && p.error);
        }
    }

    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_write = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane)
            if ((cycles + 2*lane) % 5 != 1) dut.phy_cmd_ready |= 1u << lane;
        if (!pending || !allow(pending->step) || cycles < pending->due) return;
        const auto& p = cas_plan[pending->step];
        dut.phy_cpl_valid = 1;
        dut.phy_cpl_write = p.write;
        dut.phy_cpl_error = p.error;
        dut.phy_cpl_token[0] = pending->token;
        pack<72>(dut.phy_cpl_rcode[0], p.write ? Code{} : pending->exact);
    }
    void observe_phy() {
        if (pending && !allow(pending->step)) {
            verify(!dut.phy_cpl_valid && media == corrupt && total.model_commits == 0,
                   "persistent modeled backing changed without any successful matched write ACK");
            if (has_pending(FirstEvaluate)) ++total.hold_old;
            if (has_pending(FailWrite)) {
                verify(accepted[QueuedRead] && !visible(FailScrub) && !visible(QueuedRead),
                       "true delayed failed-WRITE token allowed premature SCRUB/read publication");
                ++total.hold_failed_write;
            }
            if (has_pending(GoodWrite)) {
                verify(!visible(RetryScrub) && !visible(FinalRead),
                       "true delayed good-WRITE token allowed premature SCRUB/read publication");
                ++total.hold_good_write;
            }
        }
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned bit = 1u << lane;
            if (!(dut.phy_cmd_valid & bit)) continue;
            const unsigned op = dut.phy_cmd_op[lane];
            if (op != phy_rd && op != phy_wr) continue; // No CAS debt on maintenance.
            const Word address = (((Word(dut.phy_cmd_row[lane]) * 8 + dut.phy_cmd_bank[lane]) * 64 +
                                    dut.phy_cmd_col[lane]) * 2) + lane;
            const unsigned ordinal = total.phy_req;
            const bool write = op == phy_wr;
            verify(lane == 0 && address == beat_a && ordinal < Cases && ordinal < total.native_req &&
                   ordinal == total.phy_rsp && !pending && write == cas_plan[ordinal].write,
                   "actual PHY CAS offer was early, extra, reversed or on a wrong lane/beat");
            const Code exact = write ? unpack<72>(dut.phy_cmd_wcode[lane]) : media;
            if (write)
                verify(media == corrupt && exact == clean && native_paid[ordinal - 1],
                       "actual repair WRITE was not the complete independent original RS codeword");
            else
                verify(unpack<72>(dut.phy_cmd_wcode[lane]) == Code{} &&
                       exact == (ordinal == ReadClean ? clean : corrupt),
                       "physical READ used other than exact persistent encoded backing");
            if (dut.phy_cmd_ready & bit) {
                const unsigned token = dut.phy_cmd_token[lane];
                for (unsigned i = 0; i < ordinal; ++i)
                    verify(phy_token[i] != token, "unexpected lane token reuse within six genuine operations");
                phy_token[ordinal] = token;
                pending = Flight{static_cast<Cas>(ordinal), token, cycles + 5, exact};
                ++total.phy_req;
                total.phy_write += unsigned(write);
            }
        }
        const unsigned completed = dut.phy_cpl_valid & dut.phy_cpl_ready;
        if (!completed) return;
        verify(completed == 1 && pending && pending->step == total.phy_rsp &&
               dut.phy_cpl_token[0] == pending->token && !phy_paid[pending->step],
               "PHY transfer did not echo the true accepted lane-local CAS token");
        const Cas step = pending->step;
        const auto& p = cas_plan[step];
        verify(bool(dut.phy_cpl_write & 1) == p.write && bool(dut.phy_cpl_error & 1) == p.error,
               "owned PHY terminal changed exact accepted direction or modeled media outcome");
        if (p.write) {
            verify(pending->exact == clean && media == corrupt && allow(step), "repair completion lacked exact full data/ownership");
            if (p.error) {
                verify(step == FailWrite && total.hold_failed_write >= 16 && total.model_commits == 0,
                       "error did not causally follow held WRITE without prior model commit");
                ++total.phy_errors; // The model declines to commit this genuine error response.
            } else {
                verify(step == GoodWrite && total.hold_good_write >= 8 && accepted[FinalRead],
                       "successful retry did not wait for the deliberately held real WRITE ACK");
                media = pending->exact;
                ++total.model_commits;
            }
        } else {
            verify(pending->exact == media && unpack<72>(dut.phy_cpl_rcode[0]) == media,
                   "accepted PHY READ did not return the persistent stored codeword");
        }
        phy_paid[step] = true;
        ++total.phy_rsp;
        pending.reset();
    }

    void tick() {
        verify(cycles < max_cycles, "bounded directed RS retry exceeded model watchdog");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        verify(dut.storage_format == 1 && !dut.guard_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue,
               "ordinary matched media error raised format/PHY/guard protocol or refresh diagnostics");
        observe_client_results();
        const unsigned admitted = observe_client_requests();
        observe_native_offer();
        observe_native_return();
        observe_phy();
        dut.clk = 1;
        dut.eval();
        for (unsigned c = 0; c < clients.size(); ++c)
            if (admitted & (1u << c)) clients[c].offer.reset();
        dut.req_valid &= ~admitted;
        ++cycles;
    }
    void verify_totals() {
        for (const auto& s : clients) verify(!s.offer && !s.live && !s.held, "client debt remained after directed test");
        verify(accepted == std::array<bool, Jobs>{true,true,true,true} && accepted == consumed &&
               total.accepted == 4 && total.retired == 4 && total.scrubs == 2 && total.foreground == 2,
               "published typed job count differs from four real clients' operations");
        verify(!pending && media == clean && phy_paid == std::array<bool, Cases>{true,true,true,true,true,true} &&
               native_paid == phy_paid && total.native_req == 6 && total.native_rsp == 6 && total.native_write == 2 &&
               total.native_errors == 1 && total.native_corrected == 3 && total.phy_req == 6 && total.phy_rsp == 6 &&
               total.phy_write == 2 && total.phy_errors == 1 && total.model_commits == 1,
               "actual native/PHY acceptance and completion workload differs");
        verify(total.before_old_ack == 1 && total.before_retry_ack == 1 && total.hold_old >= 8 &&
               total.hold_failed_write >= 16 && total.hold_good_write >= 8 && total.hold_failure >= 13 &&
               total.quiet_no_retry == 8 && total.read_after_error == 1 && total.read_after_repair == 1,
               "causal coverage lost held failed/native debt, explicit retry, or independent reads");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench bench;
        bench.run();
        bench.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_hbm3e_codeword_rs_scrub_retry: " << e.what() << '\n';
        return 1;
    }
}
