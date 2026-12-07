// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_completion_receiver.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
constexpr unsigned CTAs = 3, FullMask = 0b101, CountWidth = 19, HostHold = 8;
constexpr unsigned Capacity = 1u << 18, CountMask = (1u << CountWidth) - 1;
constexpr uint64_t CycleLimit = 12000;
using Counts = std::array<unsigned, CTAs>;
constexpr Counts None{0, 0, 0}, Full{12, 0, 12}, Partial{8, 0, 4};

enum Status : unsigned { Ok, BadDesc, SourceOverflow, GmemError, LmemError, DeError, DeLength };
enum Outcome : unsigned { Success, PreflightFail, TransferFail, ProtocolFail };

struct Launch {
    unsigned tag, mask, bytes;
};

struct Done {
    unsigned tag, mask, status, codec;
    Counts counts;
    bool operator==(const Done&) const = default;
};

struct Retire {
    unsigned outcome;
    Done payload;
    bool operator==(const Retire&) const = default;
};

struct EngineCase {
    unsigned tag, rank;
    uint64_t source;
    unsigned lmem, status, outcome, reads, puts, commits;
    Counts counts;
};
constexpr std::array<EngineCase, 4> Cases{{
    {0x44, 1, 0x120, 0x100, Ok,        Success,       3, 6, 6, Full},
    {0x62, 0, 0x180, 0x140, BadDesc,   PreflightFail, 0, 0, 0, None},
    {0x73, 1, 0x200, 0x180, LmemError, TransferFail,  2, 4, 3, Partial},
    {0x94, 1, 0x280, 0x1c0, GmemError, TransferFail,  1, 0, 0, None},
}};

uint64_t pack(const Counts& counts) {
    uint64_t value = 0;
    for (unsigned i = 0; i < CTAs; ++i) value |= uint64_t(counts[i]) << (i * CountWidth);
    return value;
}

Counts unpack(uint64_t value) {
    Counts result{};
    for (unsigned i = 0; i < CTAs; ++i) result[i] = unsigned(value >> (i * CountWidth)) & CountMask;
    return result;
}

uint32_t word_at(uint64_t address) { return 0xa47bc5d2u ^ (uint32_t(address) * 0x11335u); }
uint32_t sentinel(unsigned cta, unsigned index) { return 0xd58b7a31u ^ (cta << 16) ^ index; }

struct ReadRequest {
    uint64_t address;
    unsigned size;
    bool operator==(const ReadRequest&) const = default;
};

struct PutRequest {
    unsigned cta, address, size;
    uint64_t data;
    bool operator==(const PutRequest&) const = default;
};

struct GmemAck {
    uint64_t due;
    uint32_t data;
    bool error;
};

struct LmemAck {
    uint64_t due;
    PutRequest request;
    bool error;
};

struct Booking {
    const EngineCase* job = nullptr;
    unsigned arms = 0, reads = 0, read_acks = 0, puts = 0, put_acks = 0, commits = 0, raw_done = 0;
    unsigned raw_holds = 0, retire_holds = 0;
    Counts committed{};
    std::array<std::array<uint32_t, 3>, CTAs> image{};
    std::optional<Done> held_done;
    std::optional<Retire> held_retire;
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
        dut.e_forward_done = 0;
        dut.e_retire_ready = 0;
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
        dut.i_expect_valid = 0;
        dut.i_expect_tag = 0;
        dut.i_expect_mask = 0;
        dut.i_expect_bytes = 0;
        dut.i_done_valid = 0;
        dut.i_done_tag = 0;
        dut.i_done_mask = 0;
        dut.i_done_status = 0;
        dut.i_done_codec = 0;
        dut.i_done_bytes = 0;
        dut.i_retire_ready = 0;
        reset_idle();
    }

    void run() {
        exercise_injected();
        reset_idle();
        exercise_engine();
        dut.final();
        require(engine_jobs == 4 && engine_arms == 3 && gmem_reads == 6 && lmem_requests == 10 && lmem_commits == 9
                && engine_done == 4 && engine_retires == 4 && engine_done_held == 32 && engine_retire_held == 32
                && injected_jobs == 16 && injected_results == std::array<unsigned, 4>{2, 1, 2, 11}
                && stale_drains == 6 && injected_retire_held == 128, "directed proof has incomplete coverage");
    }

    void report() const {
        std::cout << "PASS dxa_v2_completion_receiver checks=" << checks << " cycles=" << cycles
                  << " engine_jobs=" << engine_jobs << " engine_arms=" << engine_arms << " gmem_reads=" << gmem_reads
                  << " lmem_requests=" << lmem_requests << " lmem_commits=" << lmem_commits
                  << " engine_done=" << engine_done << " engine_retires=" << engine_retires
                  << " engine_done_held=" << engine_done_held << " engine_retire_held=" << engine_retire_held
                  << " injected_jobs=" << injected_jobs << " injected_success=" << injected_results[Success]
                  << " injected_preflight=" << injected_results[PreflightFail]
                  << " injected_transfer=" << injected_results[TransferFail]
                  << " injected_protocol=" << injected_results[ProtocolFail] << " stale_drains=" << stale_drains
                  << " injected_retire_held=" << injected_retire_held << '\n';
    }

private:
    Vtb_dxa_v2_completion_receiver dut;
    uint64_t cycles = 0, checks = 0;
    unsigned engine_jobs = 0, engine_arms = 0, gmem_reads = 0, lmem_requests = 0, lmem_commits = 0;
    unsigned engine_done = 0, engine_retires = 0, engine_done_held = 0, engine_retire_held = 0;
    unsigned injected_jobs = 0, stale_drains = 0, injected_retire_held = 0;
    std::array<unsigned, 4> injected_results{};
    std::optional<Booking> active;
    std::optional<GmemAck> gmem;
    std::optional<LmemAck> lmem;
    std::optional<ReadRequest> held_read;
    std::optional<PutRequest> held_put;
    bool allow_engine_launch = false;

    void require(bool ok, const char* why) {
        if (!ok) throw std::runtime_error(std::string(why) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    void edge() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void reset_idle() {
        require(!active && !gmem && !lmem && !dut.e_cmd_valid && !dut.i_launch_fire,
                "test would reset an outstanding transfer");
        dut.reset = 1;
        dut.eval();
        edge();
        edge();
        dut.reset = 0;
        dut.eval();
        require(dut.i_launch_ready && !dut.i_fault && !dut.i_retire_valid
                && dut.e_cmd_ready && !dut.e_fault && !dut.e_retire_valid, "coordinated reset did not clear both owners");
    }

    template <class Predicate>
    void wait(Predicate until, const char* why) {
        while (!until() && cycles < CycleLimit) step();
        require(until(), why);
    }

    void step() {
        require(cycles < CycleLimit, "cycle budget exhausted");
        dut.e_gmem_req_ready = !gmem && cycles % 5 != 2;
        dut.e_gmem_rsp_valid = gmem && gmem->due <= cycles;
        dut.e_gmem_rsp_data = gmem ? gmem->data : 0;
        dut.e_gmem_rsp_error = gmem && gmem->error;
        dut.e_lmem_req_ready = !lmem && cycles % 7 != 3;
        dut.e_lmem_rsp_valid = lmem && lmem->due <= cycles;
        dut.e_lmem_rsp_error = lmem && lmem->error;
        dut.eval();
        require(!dut.e_fault && !dut.e_codec_activity, "raw integration emitted a protocol fault or codec traffic");
        engine_handshakes();
        memory_handshakes();
        edge();
    }

    Done engine_done_fields() const {
        return {dut.e_done_tag, dut.e_done_mask, dut.e_done_status, dut.e_done_codec, unpack(dut.e_done_bytes)};
    }

    Retire engine_retire_fields() const {
        return {dut.e_retire_outcome,
                {dut.e_retire_tag, dut.e_retire_mask, dut.e_retire_status, dut.e_retire_codec, unpack(dut.e_retire_bytes)}};
    }

    Retire injected_retire_fields() const {
        return {dut.i_retire_outcome,
                {dut.i_retire_tag, dut.i_retire_mask, dut.i_retire_status, dut.i_retire_codec, unpack(dut.i_retire_bytes)}};
    }

    void check_engine_memory(const Booking& b) {
        const auto& expected = *b.job;
        require(b.arms == unsigned(expected.status != BadDesc) && b.reads == expected.reads
                && b.read_acks == expected.reads && b.puts == expected.puts && b.put_acks == expected.puts
                && b.commits == expected.commits && b.committed == expected.counts && !gmem && !lmem,
                "engine completion does not match the observed memory acknowledgments");
        for (unsigned cta = 0; cta < CTAs; ++cta) {
            for (unsigned i = 0; i < 3; ++i) {
                const uint32_t golden = i * 4u < expected.counts[cta]
                    ? word_at(expected.source + i * 4u) : sentinel(cta, i);
                require(b.image[cta][i] == golden, "wrong committed LMEM word or modified unselected/failed sentinel");
            }
        }
    }

    void engine_handshakes() {
        if (dut.e_cmd_valid && dut.e_cmd_ready) {
            require(allow_engine_launch && !active && engine_jobs < Cases.size(), "next command accepted before prior retirement");
            const auto& j = Cases.at(engine_jobs++);
            require(dut.e_cmd_tag == j.tag && dut.e_cmd_rank == j.rank && dut.e_cmd_source == j.source
                    && dut.e_cmd_lmem == j.lmem, "queued command shape or address changed");
            active.emplace();
            active->job = &j;
            for (unsigned cta = 0; cta < CTAs; ++cta)
                for (unsigned i = 0; i < 3; ++i) active->image[cta][i] = sentinel(cta, i);
        }
        if (dut.e_expect_valid) {
            require(active && dut.e_expect_ready && !active->arms && active->job->status != BadDesc
                    && dut.e_expect_tag == active->job->tag && dut.e_expect_mask == FullMask && dut.e_expect_bytes == 12,
                    "missing or malformed real engine reservation");
            ++active->arms;
            ++engine_arms;
        }
        if (!active) {
            require(!dut.e_done_valid && !dut.e_retire_valid, "completion without a live engine booking");
            return;
        }

        auto& b = *active;
        const auto& job = *b.job;
        const Done expected{job.tag, FullMask, job.status, 0, job.counts};
        if (b.held_done)
            require(dut.e_done_valid && engine_done_fields() == *b.held_done, "engine DONE changed during stall");
        if (dut.e_done_valid) {
            require(engine_done_fields() == expected && !dut.e_cmd_ready && !dut.e_retire_valid,
                    "wrong engine DONE or retirement before its accepted transfer");
            check_engine_memory(b);
            if (dut.e_done_ready) {
                require(!b.raw_done && b.raw_holds == HostHold && dut.e_cmd_valid, "unheld or duplicate real engine DONE");
                b.held_done.reset();
                ++b.raw_done;
                ++engine_done;
            } else {
                require(dut.e_cmd_valid, "no next command offered while engine DONE was held");
                b.held_done = engine_done_fields();
                ++b.raw_holds;
                ++engine_done_held;
            }
        }
        if (b.held_retire)
            require(dut.e_retire_valid && engine_retire_fields() == *b.held_retire, "engine-retire record changed under stall");
        if (dut.e_retire_valid) {
            require(b.raw_done == 1 && !dut.e_done_valid && !dut.e_cmd_ready
                    && engine_retire_fields() == Retire{job.outcome, expected},
                    "wrong typed retirement, early ownership release or lost raw fields");
            if (dut.e_retire_ready) {
                require(b.retire_holds == HostHold && dut.e_cmd_valid, "unheld real retirement");
                ++engine_retires;
                active.reset();
            } else {
                require(dut.e_cmd_valid, "no next command offered under retirement backpressure");
                b.held_retire = engine_retire_fields();
                ++b.retire_holds;
                ++engine_retire_held;
            }
        }
    }

    void memory_handshakes() {
        if (dut.e_gmem_rsp_valid) {
            require(active && gmem && dut.e_gmem_rsp_ready, "modeled GMEM completion lost its accepted request");
            ++active->read_acks;
            gmem.reset();
        }
        const ReadRequest read{dut.e_gmem_req_addr, dut.e_gmem_req_size};
        if (held_read)
            require(dut.e_gmem_req_valid && read == *held_read, "real GMEM request changed while held");
        if (dut.e_gmem_req_valid) {
            require(active && active->arms && active->reads < active->job->reads && read.size == 2
                    && read.address == active->job->source + active->reads * 4u, "unexpected raw GMEM read or address");
            if (dut.e_gmem_req_ready) {
                require(!gmem, "extra GMEM request while another was pending");
                gmem = GmemAck{cycles + 2, word_at(read.address), active->job->status == GmemError};
                ++active->reads;
                ++gmem_reads;
                held_read.reset();
            } else {
                held_read = read;
            }
        }

        if (dut.e_lmem_rsp_valid) {
            require(active && lmem && dut.e_lmem_rsp_ready, "modeled LMEM completion lost its accepted write");
            if (!lmem->error) {
                const auto [cta, addr, size, data] = lmem->request;
                require(cta < CTAs && addr >= active->job->lmem && size == 2, "write commit outside owned LMEM span");
                active->image.at(cta).at((addr - active->job->lmem) / 4) = uint32_t(data);
                active->committed.at(cta) += 4;
                ++active->commits;
                ++lmem_commits;
            }
            ++active->put_acks;
            lmem.reset();
        }
        const PutRequest put{dut.e_lmem_req_cta, dut.e_lmem_req_addr, dut.e_lmem_req_size, dut.e_lmem_req_data};
        if (held_put)
            require(dut.e_lmem_req_valid && put == *held_put, "real LMEM request changed while held");
        if (dut.e_lmem_req_valid) {
            require(active && active->arms && active->puts < active->job->puts,
                    "unarmed or excessive LMEM write");
            const unsigned index = active->puts / 2;
            require(active->read_acks == index + 1 && put.cta == (active->puts % 2 ? 2u : 0u)
                    && put.address == active->job->lmem + 4 * index && put.size == 2
                    && put.data == word_at(active->job->source + 4 * index),
                    "wrong multicast CTA, address, size or word");
            if (dut.e_lmem_req_ready) {
                require(!lmem, "extra LMEM write while another was pending");
                const bool fail = active->job->status == LmemError && active->puts == 3;
                lmem = LmemAck{cycles + 3, put, fail};
                ++active->puts;
                ++lmem_requests;
                held_put.reset();
            } else {
                held_put = put;
            }
        }
    }

    void offer_engine(const EngineCase& j) {
        dut.e_cmd_tag = j.tag;
        dut.e_cmd_rank = j.rank;
        dut.e_cmd_source = j.source;
        dut.e_cmd_lmem = j.lmem;
        dut.e_cmd_valid = 1;
        dut.eval();
    }

    void exercise_engine() {
        const EngineCase next_unaccepted{0xbd, 1, 0x320, 0x200, Ok, Success, 3, 6, 6, Full};
        offer_engine(Cases.front());
        for (unsigned index = 0; index < Cases.size(); ++index) {
            require(dut.e_cmd_ready, "ready gate did not reopen after accepted retirement");
            allow_engine_launch = true;
            step();
            allow_engine_launch = false;
            require(active && active->job == &Cases[index], "engine launch failed to establish its receiver owner");
            offer_engine(index + 1 < Cases.size() ? Cases[index + 1] : next_unaccepted);
            wait([&] { return dut.e_done_valid; }, "real DXA engine did not produce a completion");
            for (unsigned i = 0; i < HostHold; ++i) step();
            dut.e_forward_done = 1;
            step();
            dut.e_forward_done = 0;
            dut.eval();
            require(dut.e_retire_valid, "matching engine DONE did not produce a retirement");
            for (unsigned i = 0; i < HostHold; ++i) step();
            dut.e_retire_ready = 1;
            step();
            dut.e_retire_ready = 0;
            dut.eval();
            require(!active && !dut.e_retire_valid && dut.e_cmd_ready, "one-shot retirement failed to release the gate");
        }
        // The last queued offer stays valid and stable; the finite trace stops
        // before another active edge. It is not withdrawn or counted as accepted.
    }

    void launch_injected(const Launch& event) {
        require(dut.i_launch_ready && !dut.i_retire_valid, "attempted to overlap injected owners");
        dut.i_launch_tag = event.tag;
        dut.i_launch_mask = event.mask;
        dut.i_launch_bytes = event.bytes;
        dut.i_launch_fire = 1;
        step();
        dut.i_launch_fire = 0;
        dut.eval();
        ++injected_jobs;
        awaiting_done();
    }

    void inject(const std::optional<Launch>& expect, const std::optional<Done>& done, unsigned stale = 0) {
        dut.i_expect_valid = expect.has_value();
        dut.i_done_valid = done.has_value();
        if (expect) {
            dut.i_expect_tag = expect->tag;
            dut.i_expect_mask = expect->mask;
            dut.i_expect_bytes = expect->bytes;
        }
        if (done) {
            dut.i_done_tag = done->tag;
            dut.i_done_mask = done->mask;
            dut.i_done_status = done->status;
            dut.i_done_codec = done->codec;
            dut.i_done_bytes = pack(done->counts);
        }
        dut.eval();
        require((!expect || dut.i_expect_ready) && (!done || dut.i_done_ready),
                "injected pending input was not drained");
        step();
        stale_drains += stale;
        dut.i_expect_valid = 0;
        dut.i_done_valid = 0;
        dut.eval();
    }

    void awaiting_done() {
        require(!dut.i_launch_ready && !dut.i_retire_valid, "arm/foreign event prematurely retired the owner");
    }

    void arm(const Launch& event) {
        inject(event, std::nullopt);
        awaiting_done();
    }

    static Done terminal(const Launch& owner, unsigned status, const Counts& counts, unsigned codec = 0) {
        return {owner.tag, owner.mask, status, codec, counts};
    }

    void take_injected(const Launch& owner, const Done& d, unsigned outcome, bool stale_while_held = false) {
        const Retire expected{outcome, {owner.tag, owner.mask, d.status, d.codec,
                                      outcome == Success || outcome == TransferFail ? d.counts : None}};
        if (outcome == ProtocolFail) require(dut.i_fault, "malformed owned message was not diagnosed");
        for (unsigned i = 0; i < HostHold; ++i) {
            require(dut.i_retire_valid && !dut.i_retire_ready && !dut.i_launch_ready
                    && injected_retire_fields() == expected, "injected terminal record mismatch or unstable held payload");
            if (stale_while_held && !i) inject(std::nullopt, d, 1);
            else step();
            ++injected_retire_held;
        }
        require(dut.i_retire_valid && injected_retire_fields() == expected, "last held payload changed before transfer");
        dut.i_retire_ready = 1;
        step();
        dut.i_retire_ready = 0;
        dut.eval();
        require(dut.i_launch_ready && !dut.i_retire_valid, "injected retirement repeated or owner stayed busy");
        ++injected_results.at(outcome);
    }

    void complete(const Launch& owner, const Done& d, unsigned outcome, bool stale_while_held = false) {
        inject(std::nullopt, d);
        take_injected(owner, d, outcome, stale_while_held);
    }

    void exercise_injected() {
        constexpr Launch foreign{0xef, FullMask, 12};
        const Done alien = terminal(foreign, Ok, Full);
        inject(foreign, alien, 2);
        require(dut.i_fault && dut.i_launch_ready && !dut.i_retire_valid, "unowned echoes were not drained");
        reset_idle();

        const Launch live{0x37, FullMask, 12};
        launch_injected(live);
        inject(foreign, alien, 2);
        require(dut.i_fault, "foreign tag was not diagnosed");
        awaiting_done();
        inject(live, alien, 1); // A foreign DONE cannot poison a coincident valid arm.
        awaiting_done();
        complete(live, terminal(live, Ok, Full), Success, true);
        require(dut.i_fault, "fault did not remain sticky through a later valid completion");
        reset_idle();

        const Launch malformed{0x40, FullMask, 12};
        launch_injected(malformed);
        arm(Launch{malformed.tag, 0b011, malformed.bytes});
        require(dut.i_fault, "malformed arm was not diagnosed before terminal transfer");
        complete(malformed, terminal(malformed, Ok, Full), ProtocolFail);

        const Launch duplicate{0x41, FullMask, 12};
        launch_injected(duplicate);
        arm(duplicate);
        arm(duplicate);
        complete(duplicate, terminal(duplicate, Ok, Full), ProtocolFail);

        const Launch same_edge{0x42, FullMask, 12};
        launch_injected(same_edge);
        const Done pair = terminal(same_edge, Ok, Full);
        inject(same_edge, pair);
        take_injected(same_edge, pair, ProtocolFail);

        const auto armed = [&](unsigned tag, unsigned status, unsigned codec, unsigned mask, Counts counts,
                               unsigned expected_result) {
            const Launch l{tag, FullMask, 12};
            launch_injected(l);
            arm(l);
            complete(l, {tag, mask, status, codec, counts}, expected_result);
        };
        armed(0x43, Ok, 0, FullMask, Partial, ProtocolFail);             // selected count short
        armed(0x44, Ok, 0, FullMask, {12, 1, 12}, ProtocolFail);        // unselected nonzero
        armed(0x45, Ok, 0, 0b111, Full, ProtocolFail);                 // wrong returned mask
        armed(0x46, Ok, 3, FullMask, Full, ProtocolFail);               // codec error on raw OK
        armed(0x47, 7, 0, FullMask, Full, ProtocolFail);                // unknown status

        const Launch bad_preflight{0x48, FullMask, 12};
        launch_injected(bad_preflight);
        complete(bad_preflight, terminal(bad_preflight, BadDesc, {1, 0, 0}), ProtocolFail);
        const Launch unarmed{0x49, FullMask, 12};
        launch_injected(unarmed);
        complete(unarmed, terminal(unarmed, Ok, Full), ProtocolFail);
        const Launch oversized{0x4a, FullMask, Capacity + 1};
        launch_injected(oversized);
        arm(oversized);
        complete(oversized, terminal(oversized, SourceOverflow, None), ProtocolFail);

        armed(0x4b, GmemError, 0, FullMask, None, TransferFail);
        armed(0x4c, DeError, 3, FullMask, Full, TransferFail);
        const Launch zero_desc{0x4d, 0, 0};
        launch_injected(zero_desc);
        complete(zero_desc, terminal(zero_desc, BadDesc, None), PreflightFail);

        // Clean tag reuse after the old job drained is supported. An old reply
        // with the exact same tag arriving after reuse is not identifiable;
        // the caller must exclude that case or provide generation ownership.
        const Launch reuse{live.tag, 0b010, 7};
        launch_injected(reuse);
        arm(reuse);
        complete(reuse, terminal(reuse, Ok, {0, 7, 0}), Success);
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench t;
        t.run();
        t.report();
    } catch (const std::exception& error) {
        std::cerr << "FAIL dxa_v2_completion_receiver " << error.what() << '\n';
        return 1;
    }
    return 0;
}
