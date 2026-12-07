// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_cta_completion_dispatch.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
constexpr unsigned CTAs = 3, Selected = 0b101, Unrelated = 0b010, All = 0b111;
constexpr unsigned CountWidth = 19, CountMask = (1u << CountWidth) - 1, Hold = 8;
constexpr uint64_t CycleLimit = 12000;
using Counts = std::array<unsigned, CTAs>;
constexpr Counts None{0, 0, 0}, Full{12, 0, 12}, Partial{8, 0, 4};
enum EngineStatus : unsigned { Ok, BadDesc, SourceOverflow, GmemError, LmemError, DeError };
enum Outcome : unsigned { Success, PreflightFail, TransferFail, ProtocolFail };

struct Key {
    unsigned tag, mask, bytes;
};

struct Record {
    unsigned tag, mask, outcome, status, codec;
    Counts bytes;
    bool operator==(const Record&) const = default;
};

struct EngineCase {
    unsigned tag, rank;
    uint64_t source;
    unsigned lmem, status, outcome, reads, puts, commits, first_cta;
    Counts bytes;
};
constexpr std::array<EngineCase, 4> Cases{{
    {0x44, 1, 0x120, 0x100, Ok,        Success,       3, 6, 6, 2, Full},
    {0x62, 0, 0x180, 0x140, BadDesc,   PreflightFail, 0, 0, 0, 0, None},
    {0x73, 1, 0x200, 0x180, LmemError, TransferFail,  2, 4, 3, 0, Partial},
    {0x94, 1, 0x280, 0x1c0, GmemError, TransferFail,  1, 0, 0, 2, None},
}};

bool bit(unsigned mask, unsigned cta) { return (mask >> cta) & 1u; }
uint64_t pack(const Counts& bytes) {
    uint64_t bits = 0;
    for (unsigned cta = 0; cta < CTAs; ++cta) bits |= uint64_t(bytes[cta]) << (CountWidth * cta);
    return bits;
}
Counts unpack(uint64_t bits) {
    Counts bytes{};
    for (unsigned cta = 0; cta < CTAs; ++cta) bytes[cta] = unsigned(bits >> (CountWidth * cta)) & CountMask;
    return bytes;
}
uint32_t word_at(uint64_t address) { return 0xa47bc5d2u ^ (uint32_t(address) * 0x11335u); }
uint32_t sentinel(unsigned cta, unsigned index) { return 0xd58b7a31u ^ (cta << 16) ^ index; }

struct Read {
    uint64_t address;
    unsigned size;
    bool operator==(const Read&) const = default;
};
struct Write {
    unsigned cta, address, size;
    uint64_t data;
    bool operator==(const Write&) const = default;
};
struct ReadReply {
    uint64_t due;
    uint32_t data;
    bool error;
};
struct WriteReply {
    uint64_t due;
    Write request;
    bool error;
};
struct EngineRun {
    const EngineCase* job = nullptr;
    unsigned arms = 0, reads = 0, read_acks = 0, puts = 0, put_acks = 0, commits = 0;
    Counts committed{};
    std::array<std::array<uint32_t, 3>, CTAs> memory{};
};
struct Fanout {
    Record expected;
    unsigned recipients, delivered = 0;
    bool admitted_terminal = false, started_delivery = false, aggregate_accepted = false;
};

class Bench {
public:
    Bench() {
        dut.clk = 0;
        dut.e_cmd_valid = 0;
        dut.e_cmd_tag = 0;
        dut.e_cmd_rank = 0;
        dut.e_cmd_source = 0;
        dut.e_cmd_lmem = 0;
        dut.e_retire_permit = 0;
        dut.e_cta_ready = Unrelated;
        dut.e_agg_ready = 0;
        dut.e_gmem_req_ready = 0;
        dut.e_gmem_rsp_valid = 0;
        dut.e_gmem_rsp_data = 0;
        dut.e_gmem_rsp_error = 0;
        dut.e_lmem_req_ready = 0;
        dut.e_lmem_rsp_valid = 0;
        dut.e_lmem_rsp_error = 0;
        dut.i_launch_fire = 0;
        dut.i_launch_tag = 0;
        dut.i_launch_mask = 0;
        dut.i_launch_bytes = 0;
        dut.i_expect_fire = 0;
        dut.i_expect_tag = 0;
        dut.i_expect_mask = 0;
        dut.i_expect_bytes = 0;
        dut.i_retire_valid = 0;
        dut.i_retire_tag = 0;
        dut.i_retire_mask = 0;
        dut.i_retire_outcome = 0;
        dut.i_retire_status = 0;
        dut.i_retire_codec = 0;
        dut.i_retire_bytes = 0;
        dut.i_cta_ready = 0;
        dut.i_agg_ready = 0;
        reset_empty();
    }

    void run() {
        injected();
        reset_empty();
        engine();
        require(engine_jobs == 4 && engine_arms == 3 && gmem_reads == 6 && lmem_requests == 10
                && lmem_commits == 9 && receiver_retires == 4 && receiver_holds == 32
                && engine_events == Counts{3, 0, 3} && first2 == 2 && first0 == 1 && cta_holds == 24
                && engine_aggregates == 4 && engine_agg_holds == 32
                && injected_jobs == 9 && injected_outcomes == std::array<unsigned, 4>{2, 1, 1, 5}
                && injected_events == Counts{5, 1, 5} && injected_agg_holds == 72
                && stale_inputs == 5 && busy_launches == 1 && !run_e && !book_e && !book_i && !gmem && !lmem,
                "missing complete dispatcher witnesses");
        dut.final();
    }

    void report() const {
        std::cout << "PASS dxa_v2_cta_completion_dispatch checks=" << checks << " cycles=" << cycles
                  << " engine_jobs=" << engine_jobs << " engine_arms=" << engine_arms
                  << " gmem_reads=" << gmem_reads << " lmem_requests=" << lmem_requests << " lmem_commits=" << lmem_commits
                  << " receiver_retires=" << receiver_retires << " receiver_holds=" << receiver_holds
                  << " cta0_events=" << engine_events[0] << " cta1_events=" << engine_events[1]
                  << " cta2_events=" << engine_events[2] << " cta2_first=" << first2 << " cta0_first=" << first0
                  << " cta_holds=" << cta_holds << " engine_aggregates=" << engine_aggregates
                  << " engine_agg_holds=" << engine_agg_holds << " injected_jobs=" << injected_jobs
                  << " injected_success=" << injected_outcomes[Success] << " injected_preflight=" << injected_outcomes[PreflightFail]
                  << " injected_transfer=" << injected_outcomes[TransferFail] << " injected_protocol=" << injected_outcomes[ProtocolFail]
                  << " injected_cta0=" << injected_events[0] << " injected_cta1=" << injected_events[1]
                  << " injected_cta2=" << injected_events[2] << " injected_agg_holds=" << injected_agg_holds
                  << " stale_inputs=" << stale_inputs << " busy_launches=" << busy_launches << '\n';
    }

private:
    Vtb_dxa_v2_cta_completion_dispatch dut;
    uint64_t cycles = 0, checks = 0;
    std::optional<EngineRun> run_e;
    std::optional<Fanout> book_e, book_i;
    std::optional<ReadReply> gmem;
    std::optional<WriteReply> lmem;
    std::optional<Read> held_read;
    std::optional<Write> held_write;
    std::optional<Record> held_retire;
    Counts engine_events{}, injected_events{};
    std::array<unsigned, 4> injected_outcomes{};
    unsigned engine_jobs = 0, engine_arms = 0, gmem_reads = 0, lmem_requests = 0, lmem_commits = 0;
    unsigned receiver_retires = 0, receiver_holds = 0, first2 = 0, first0 = 0, cta_holds = 0;
    unsigned engine_aggregates = 0, engine_agg_holds = 0, injected_jobs = 0, injected_agg_holds = 0;
    unsigned stale_inputs = 0, busy_launches = 0;
    bool allow_engine_launch = false;

    void require(bool yes, const char* why) {
        if (!yes) throw std::runtime_error(std::string(why) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    void edge() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void reset_empty() {
        require(!book_i && !book_e && !run_e && !gmem && !lmem, "test reset would abandon live work");
        dut.reset = 1;
        dut.eval();
        edge();
        edge();
        dut.reset = 0;
        dut.eval();
        require(dut.e_cmd_ready && dut.i_launch_ready && dut.i_retire_ready && !dut.e_receiver_fault
                && !dut.e_dispatch_fault && !dut.i_fault && !dut.e_agg_valid && !dut.i_agg_valid
                && !dut.e_cta_valid && !dut.i_cta_valid, "coordinated reset left an event or owner behind");
    }

    template <class Pred>
    void wait(Pred ready, const char* why) {
        while (!ready() && cycles < CycleLimit) step();
        require(ready(), why);
    }

    static Record typed(const Key& key, unsigned outcome, unsigned status, Counts bytes, unsigned codec = 0) {
        return {key.tag, key.mask, outcome, status, codec, bytes};
    }

    Record engine_record() const {
        return {dut.e_retire_tag, dut.e_retire_mask, dut.e_retire_outcome, dut.e_retire_status, dut.e_retire_codec,
                unpack(dut.e_retire_bytes)};
    }

    void observe_mailboxes(bool engine_side) {
        auto& slot = engine_side ? book_e : book_i;
        auto& counted = engine_side ? engine_events : injected_events;
        const unsigned ready = engine_side ? dut.e_cta_ready : dut.i_cta_ready;
        const unsigned valid = engine_side ? dut.e_cta_valid : dut.i_cta_valid;
        const bool agg_valid = engine_side ? dut.e_agg_valid : dut.i_agg_valid;
        const bool agg_ready = engine_side ? dut.e_agg_ready : dut.i_agg_ready;
        if (!slot || !slot->admitted_terminal || slot->aggregate_accepted) {
            require(!valid && !agg_valid, "event or aggregate without an accepted owner terminal");
            return;
        }
        auto& q = *slot;
        const unsigned pending = q.recipients & ~q.delivered;
        // Aggregate is checked from PRE-edge obligations, before recording
        // any current mailbox acknowledgments.
        if (agg_valid) {
            const Record got = engine_side
                ? Record{dut.e_agg_tag, dut.e_agg_mask, dut.e_agg_outcome, dut.e_agg_status, dut.e_agg_codec,
                         unpack(dut.e_agg_bytes)}
                : Record{dut.i_agg_tag, dut.i_agg_mask, dut.i_agg_outcome, dut.i_agg_status, dut.i_agg_codec,
                         unpack(dut.i_agg_bytes)};
            const unsigned notified = engine_side ? dut.e_agg_notified : dut.i_agg_notified;
            require(!pending && !valid && got == q.expected && notified == q.delivered
                    && notified == q.recipients, "aggregate began early or lost exact typed/notification fields");
            if (agg_ready) {
                q.aggregate_accepted = true;
                if (engine_side) ++engine_aggregates;
                else ++injected_outcomes.at(q.expected.outcome);
            }
        }
        require((valid & ~pending) == 0, "unselected, duplicate or post-terminal CTA event");
        if (valid) q.started_delivery = true;
        if (q.started_delivery) require(valid == pending, "stalled lane lost a pending notification");
        const uint32_t tags = engine_side ? dut.e_cta_tag : dut.i_cta_tag;
        const unsigned outcomes = engine_side ? dut.e_cta_outcome : dut.i_cta_outcome;
        const Counts bytes = unpack(engine_side ? dut.e_cta_bytes : dut.i_cta_bytes);
        for (unsigned cta = 0; cta < CTAs; ++cta) {
            const unsigned tag = (tags >> (8 * cta)) & 255u;
            const unsigned outcome = (outcomes >> (2 * cta)) & 3u;
            if (!bit(valid, cta)) {
                require(!tag && !outcome && !bytes[cta], "invalid CTA lane exposed payload");
                continue;
            }
            require(tag == q.expected.tag && outcome == q.expected.outcome && bytes[cta] == q.expected.bytes[cta],
                    "CTA mailbox held the wrong tag, result type or owned byte count");
            if (bit(ready, cta)) {
                q.delivered |= 1u << cta;
                ++counted[cta];
            }
        }
    }

    void observe_engine() {
        if (run_e) {
            require(!dut.e_cmd_ready && dut.e_cmd_valid, "next engine launch did not stay blocked/offered through dispatch");
        }
        if (dut.e_cmd_valid && dut.e_cmd_ready) {
            require(allow_engine_launch && !run_e && !book_e && engine_jobs < Cases.size(),
                    "extra or early engine command acceptance");
            const auto& e = Cases.at(engine_jobs++);
            require(dut.e_cmd_tag == e.tag && dut.e_cmd_rank == e.rank && dut.e_cmd_source == e.source
                    && dut.e_cmd_lmem == e.lmem, "next engine descriptor changed under backpressure");
            run_e.emplace();
            run_e->job = &e;
            const Record expected = typed({e.tag, Selected, 12}, e.outcome, e.status, e.bytes);
            book_e = Fanout{expected, e.status == BadDesc ? 0u : Selected};
            for (unsigned cta = 0; cta < CTAs; ++cta)
                for (unsigned i = 0; i < 3; ++i) run_e->memory[cta][i] = sentinel(cta, i);
        }

        if (dut.e_expect_fire) {
            require(run_e && !run_e->arms && run_e->job->status != BadDesc
                    && dut.e_expect_tag == run_e->job->tag && dut.e_expect_mask == Selected && dut.e_expect_bytes == 12,
                    "wrong accepted passive engine arm");
            ++run_e->arms;
            ++engine_arms;
        }
        if (held_retire)
            require(dut.e_retire_valid && engine_record() == *held_retire, "actual receiver terminal changed while stalled");
        if (!dut.e_retire_valid) return;
        require(run_e && book_e && !book_e->admitted_terminal && engine_record() == book_e->expected,
                "actual receiver retirement disagreed with the engine booking");
        const auto& q = *run_e;
        const auto& e = *q.job;
        require(q.arms == unsigned(e.status != BadDesc) && q.reads == e.reads && q.read_acks == e.reads
                && q.puts == e.puts && q.put_acks == e.puts && q.commits == e.commits && q.committed == e.bytes
                && !gmem && !lmem, "receiver retirement was not backed by actual modeled acknowledgments");
        for (unsigned cta = 0; cta < CTAs; ++cta) {
            for (unsigned i = 0; i < 3; ++i)
                require(q.memory[cta][i] == (4 * i < e.bytes[cta] ? word_at(e.source + 4 * i) : sentinel(cta, i)),
                        "committed CTA image/untouched sentinel disagrees with ACKs");
        }
        if (dut.e_retire_ready) {
            ++receiver_retires;
            held_retire.reset();
            book_e->admitted_terminal = true;
        } else {
            ++receiver_holds;
            held_retire = engine_record();
        }
    }

    void modeled_memory() {
        if (dut.e_gmem_rsp_valid) {
            require(run_e && gmem && dut.e_gmem_rsp_ready, "GMEM completion has no accepted request");
            ++run_e->read_acks;
            gmem.reset();
        }
        const Read read{dut.e_gmem_req_addr, dut.e_gmem_req_size};
        if (held_read) require(dut.e_gmem_req_valid && read == *held_read, "held GMEM request changed");
        if (dut.e_gmem_req_valid) {
            require(run_e && run_e->arms && run_e->reads < run_e->job->reads
                    && read.size == 2 && read.address == run_e->job->source + 4 * run_e->reads,
                    "GMEM read before accepted arm or wrong rank-one address");
            if (dut.e_gmem_req_ready) {
                require(!gmem, "GMEM request replaced a pending request");
                gmem = ReadReply{cycles + 2, word_at(read.address), run_e->job->status == GmemError};
                ++run_e->reads;
                ++gmem_reads;
                held_read.reset();
            } else {
                held_read = read;
            }
        }
        if (dut.e_lmem_rsp_valid) {
            require(run_e && lmem && dut.e_lmem_rsp_ready, "LMEM completion has no accepted request");
            if (!lmem->error) {
                const auto& req = lmem->request;
                run_e->memory.at(req.cta).at((req.address - run_e->job->lmem) / 4) = uint32_t(req.data);
                run_e->committed.at(req.cta) += 4;
                ++run_e->commits;
                ++lmem_commits;
            }
            ++run_e->put_acks;
            lmem.reset();
        }
        const Write put{dut.e_lmem_req_cta, dut.e_lmem_req_addr, dut.e_lmem_req_size, dut.e_lmem_req_data};
        if (held_write) require(dut.e_lmem_req_valid && put == *held_write, "held LMEM installation changed");
        if (!dut.e_lmem_req_valid) return;
        require(run_e && run_e->arms && run_e->puts < run_e->job->puts, "unexpected or unarmed LMEM request");
        const unsigned ordinal = run_e->puts / 2;
        require(run_e->read_acks == ordinal + 1 && put.cta == (run_e->puts % 2 ? 2u : 0u)
                && put.address == run_e->job->lmem + 4 * ordinal && put.size == 2
                && put.data == word_at(run_e->job->source + 4 * ordinal), "wrong CTA, size, address or committed word");
        if (dut.e_lmem_req_ready) {
            require(!lmem, "LMEM request replaced a pending request");
            const bool fail = run_e->job->status == LmemError && run_e->puts == 3;
            lmem = WriteReply{cycles + 3, put, fail};
            ++run_e->puts;
            ++lmem_requests;
            held_write.reset();
        } else {
            held_write = put;
        }
    }

    void step() {
        require(cycles < CycleLimit, "dispatcher cycle budget exhausted");
        dut.e_gmem_req_ready = !gmem && cycles % 5 != 2;
        dut.e_gmem_rsp_valid = gmem && gmem->due <= cycles;
        dut.e_gmem_rsp_data = gmem ? gmem->data : 0;
        dut.e_gmem_rsp_error = gmem && gmem->error;
        dut.e_lmem_req_ready = !lmem && cycles % 7 != 3;
        dut.e_lmem_rsp_valid = lmem && lmem->due <= cycles;
        dut.e_lmem_rsp_error = lmem && lmem->error;
        dut.eval();
        require(!dut.e_receiver_fault && !dut.e_dispatch_fault && !dut.e_codec_activity,
                "ordinary raw engine path signaled a fault or codec activity");
        observe_mailboxes(true);
        observe_mailboxes(false);
        observe_engine();
        modeled_memory();
        edge();
    }

    void offer_engine(const EngineCase& job) {
        dut.e_cmd_tag = job.tag;
        dut.e_cmd_rank = job.rank;
        dut.e_cmd_source = job.source;
        dut.e_cmd_lmem = job.lmem;
        dut.e_cmd_valid = 1;
        dut.eval();
    }

    void engine() {
        const EngineCase later{0xbd, 1, 0x320, 0x200, Ok, Success, 3, 6, 6, 0, Full};
        offer_engine(Cases.front());
        for (unsigned i = 0; i < Cases.size(); ++i) {
            require(dut.e_cmd_ready, "shared command gate did not reopen");
            allow_engine_launch = true;
            step();
            allow_engine_launch = false;
            require(run_e && run_e->job == &Cases[i] && book_e, "accepted engine launch did not establish ownership");
            offer_engine(i + 1 < Cases.size() ? Cases[i + 1] : later);
            wait([&] { return dut.e_retire_valid; }, "real receiver did not offer its terminal");
            for (unsigned tick = 0; tick < Hold; ++tick) {
                require(dut.e_retire_valid && !dut.e_retire_ready && !dut.e_cta_valid && !dut.e_agg_valid,
                        "dispatcher used a receiver terminal before acceptance");
                step();
            }
            dut.e_retire_permit = 1;
            dut.eval();
            require(dut.e_retire_valid && dut.e_retire_ready, "real receiver terminal not accepted");
            step();
            dut.e_retire_permit = 0;
            dut.eval();
            require(book_e->admitted_terminal, "engine receipt lost its dispatcher admission");
            if (book_e->recipients) {
                wait([&] { return dut.e_cta_valid == Selected; }, "missing initial sparse mailbox fanout");
                const unsigned first = run_e->job->first_cta;
                const unsigned early = 1u << first, late = Selected ^ early;
                dut.e_cta_ready = early | Unrelated;
                step();
                require(book_e->delivered == early && dut.e_cta_valid == late && !dut.e_agg_valid,
                        "one independent mailbox did not accept while the other stayed pending");
                first2 += first == 2;
                first0 += first == 0;
                for (unsigned tick = 0; tick < Hold; ++tick) {
                    require(dut.e_cta_valid == late && !dut.e_agg_valid, "held lane lost, repeated, or bypassed aggregate gate");
                    step();
                    ++cta_holds;
                }
                dut.e_cta_ready = All;
                step();
                dut.e_cta_ready = Unrelated;
                dut.eval();
                require(book_e->delivered == Selected && !dut.e_cta_valid, "last sparse event was lost or repeated");
            }
            wait([&] { return dut.e_agg_valid; }, "missing aggregate after all owed mailboxes accepted");
            for (unsigned tick = 0; tick < Hold; ++tick) {
                require(dut.e_agg_valid && !dut.e_cmd_ready && dut.e_cmd_valid, "held aggregate released ownership early");
                step();
                ++engine_agg_holds;
            }
            dut.e_agg_ready = 1;
            step();
            dut.e_agg_ready = 0;
            dut.eval();
            require(book_e->aggregate_accepted && !dut.e_agg_valid && dut.e_cmd_ready, "aggregate did not retire exactly once");
            book_e.reset();
            run_e.reset();
        }
        // The finite trace ends with a stable fifth offer and no edge that
        // could accept it. All four actual aggregates were fully transferred.
    }

    void pulse_i(const std::optional<Key>& arm, const std::optional<Record>& terminal, unsigned stale = 0,
                 bool matching = false) {
        dut.i_expect_fire = arm.has_value();
        dut.i_retire_valid = terminal.has_value();
        if (arm) {
            dut.i_expect_tag = arm->tag;
            dut.i_expect_mask = arm->mask;
            dut.i_expect_bytes = arm->bytes;
        }
        if (terminal) {
            dut.i_retire_tag = terminal->tag;
            dut.i_retire_mask = terminal->mask;
            dut.i_retire_outcome = terminal->outcome;
            dut.i_retire_status = terminal->status;
            dut.i_retire_codec = terminal->codec;
            dut.i_retire_bytes = pack(terminal->bytes);
        }
        dut.eval();
        require(!terminal || dut.i_retire_ready, "injected retirement did not drain");
        step();
        stale_inputs += stale;
        if (matching) {
            require(book_i && terminal && !book_i->admitted_terminal && terminal->tag == book_i->expected.tag,
                    "matching injection does not belong to current owner");
            book_i->admitted_terminal = true;
        }
        dut.i_expect_fire = 0;
        dut.i_retire_valid = 0;
        dut.eval();
    }

    void begin_i(const Key& key, const Record& expected, unsigned notify) {
        require(!book_i && dut.i_launch_ready && !dut.i_cta_valid && !dut.i_agg_valid, "injected launch attempted overlap");
        book_i = Fanout{expected, notify};
        dut.i_launch_tag = key.tag;
        dut.i_launch_mask = key.mask;
        dut.i_launch_bytes = key.bytes;
        dut.i_launch_fire = 1;
        step();
        ++injected_jobs;
        dut.i_launch_fire = 0;
        dut.eval();
        require(!dut.i_launch_ready, "injected launch did not lock dispatch");
    }

    void finish_i(const Record& terminal, const std::optional<Record>& duplicate = std::nullopt,
                  const std::optional<Key>& same_cycle_arm = std::nullopt, unsigned stale = 0) {
        pulse_i(same_cycle_arm, terminal, stale, true);
        require(book_i && !dut.i_launch_ready, "one-shot injected retirement escaped ownership");
        if (book_i->recipients) {
            wait([&] { return dut.i_cta_valid == book_i->recipients; }, "missing injected mailbox events");
            require(!dut.i_agg_valid, "aggregate eligible before typed injected events accepted");
            dut.i_cta_ready = All;
            step();
            dut.i_cta_ready = 0;
            dut.eval();
            require(book_i->delivered == book_i->recipients && !dut.i_cta_valid,
                    "injected mailbox bank unexpectedly serialized or duplicated");
        }
        wait([&] { return dut.i_agg_valid; }, "missing injected aggregate");
        for (unsigned tick = 0; tick < Hold; ++tick) {
            require(dut.i_agg_valid && !dut.i_launch_ready && !dut.i_cta_valid, "injected aggregate lost ownership while held");
            if (tick == 0 && duplicate) pulse_i(std::nullopt, duplicate, 1);
            else step();
            ++injected_agg_holds;
        }
        if (book_i->expected.outcome == ProtocolFail)
            require(dut.i_fault, "protocol failure did not set sticky diagnosis");
        dut.i_agg_ready = 1;
        step();
        dut.i_agg_ready = 0;
        dut.eval();
        require(book_i->aggregate_accepted && dut.i_launch_ready && !dut.i_agg_valid,
                "injected aggregate repeated or did not release slot");
        book_i.reset();
    }

    void injected() {
        constexpr Key alien{0xe9, Selected, 12};
        const Record alien_retire = typed(alien, Success, Ok, Full);
        pulse_i(alien, alien_retire, 2);
        require(dut.i_fault && dut.i_launch_ready && !dut.i_agg_valid && !dut.i_cta_valid,
                "idle foreign input was not drained with diagnosis");
        reset_empty();

        const Key live{0x35, Selected, 12};
        const Record good = typed(live, Success, Ok, Full);
        begin_i(live, good, Selected);
        pulse_i(std::nullopt, alien_retire, 1);
        require(dut.i_fault && !dut.i_launch_ready && !dut.i_cta_valid && !dut.i_agg_valid,
                "foreign matching attempt advanced a live owner");
        pulse_i(live, std::nullopt);
        dut.i_launch_tag = alien.tag;
        dut.i_launch_mask = Unrelated;
        dut.i_launch_bytes = 1;
        dut.i_launch_fire = 1;
        step(); // Intentional misuse of the passive fire tap; no accepted refill.
        ++busy_launches;
        dut.i_launch_fire = 0;
        dut.eval();
        finish_i(good, good, alien, 1); // Foreign arm with valid owned terminal; duplicate while aggregate held.

        // No same-tag freshness claim: reuse starts only after the prior owner
        // and all its notifications are completely transferred.
        const Key reuse{live.tag, Unrelated, 7};
        const Record solo = typed(reuse, Success, Ok, {0, 7, 0});
        begin_i(reuse, solo, Unrelated);
        pulse_i(reuse, std::nullopt);
        finish_i(solo);
        reset_empty();

        const Key bad_first{0x48, Selected, 12};
        begin_i(bad_first, typed(bad_first, ProtocolFail, Ok, None), 0);
        pulse_i(Key{bad_first.tag, All, 12}, std::nullopt);
        require(dut.i_fault && !dut.i_cta_valid && !dut.i_agg_valid, "bad first arm created a notification prematurely");
        pulse_i(bad_first, std::nullopt); // A later correct-looking arm cannot create any recipients.
        finish_i(typed(bad_first, Success, Ok, Full));

        const Key duplicate{0x49, Selected, 12};
        begin_i(duplicate, typed(duplicate, ProtocolFail, Ok, None), Selected);
        pulse_i(duplicate, std::nullopt);
        pulse_i(duplicate, std::nullopt);
        finish_i(typed(duplicate, Success, Ok, Full));

        const Key coincident{0x4a, Selected, 12};
        begin_i(coincident, typed(coincident, ProtocolFail, Ok, None), 0);
        finish_i(typed(coincident, Success, Ok, Full), std::nullopt, coincident);

        const Key contradiction{0x4b, Selected, 12};
        begin_i(contradiction, typed(contradiction, ProtocolFail, Ok, None), Selected);
        pulse_i(contradiction, std::nullopt);
        finish_i(typed(contradiction, Success, Ok, Partial));

        const Key upstream_protocol{0x4c, Selected, 12};
        const Record upstream = typed(upstream_protocol, ProtocolFail, DeError, None, 2);
        begin_i(upstream_protocol, upstream, Selected);
        pulse_i(upstream_protocol, std::nullopt);
        finish_i(upstream);

        const Key full_error{0x4d, Selected, 12};
        const Record full_failure = typed(full_error, TransferFail, DeError, Full, 3);
        begin_i(full_error, full_failure, Selected);
        pulse_i(full_error, std::nullopt);
        finish_i(full_failure);

        const Key before_arm{0x4e, 0, 0};
        const Record rejected = typed(before_arm, PreflightFail, BadDesc, None);
        begin_i(before_arm, rejected, 0);
        finish_i(rejected);
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench proof;
        proof.run();
        proof.report();
    } catch (const std::exception& error) {
        std::cerr << "FAIL dxa_v2_cta_completion_dispatch " << error.what() << '\n';
        return 1;
    }
    return 0;
}
