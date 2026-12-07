// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_codeword_guarded_top.h"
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
constexpr Word addr_a = 0x1448eca, addr_b = 0x1448ecb, addr_c = 0x1448ec8;
constexpr unsigned read = 0, scrub = 2, max_cycles = 4096;
constexpr std::array<Word, 3> beats{addr_a, addr_b, addr_c};
// Independently generated systematic RS reference, low packed byte first.
// Constant expected WRITE bytes are distinct from mutable modeled media.
constexpr std::array<const char*, 3> raw_hex{
    "13385d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e",
    "e1c4a78a6d503316f9dcbfa285684b2e11f4d7ba9d806346290cefd2b5987b5e412407ea"
    "cdb09376593c1f02e5c8ab8e7154371afde0c3a6896c4f3215f8dbbe",
    "9d380782a7ccf110456085aacff4833e6322add2f71c416095b0d5fa1f446908b3d8fd22"
    "116c91b6db004f4a6f94b9588d284d7297bce1003550759abfe409a8"
};
constexpr std::array<const char*, 3> code_hex{
    "13385d82a7ccf1163b6085aacff4193e6388add2f71c41668bb0d5fa1f44698eb3d8fd22"
    "476c91b6db00254a6f94b9de03284d7297bce1062b50759abfe4092e8509d3cf4034d7e0",
    "e1c4a78a6d503316f9dcbfa285684b2e11f4d7ba9d806346290cefd2b5987b5e412407ea"
    "cdb09376593c1f02e5c8ab8e7154371afde0c3a6896c4f3215f8dbbeb87faed168a8597b",
    "9d380782a7ccf110456085aacff4833e6322add2f71c416095b0d5fa1f446908b3d8fd22"
    "116c91b6db004f4a6f94b9588d284d7297bce1003550759abfe409a84b354c50b3e816a2"
};


enum Job : unsigned { Repair, RepairedRead, PeerRead, CleanScrub, BadScrub, JobCount };
struct Request {
    unsigned client, tag, op, image;
    bool corrected, error;
};
constexpr std::array<Request, JobCount> requests{{
    {1, 0xa1, scrub, 0, true, false},
    {0, 0x42, read, 0, false, false},
    {2, 0x57, read, 1, false, false},
    {1, 0x82, scrub, 1, false, false},
    {1, 0x94, scrub, 2, false, true}
}};
enum Cas : unsigned { OldA, WriteA, NewA, PeerB, CleanB, BadC, CasCount };
struct Transfer {
    Job owner;
    unsigned image;
    bool write;
};
constexpr std::array<Transfer, CasCount> media{{
    {Repair, 0, false}, {Repair, 0, true}, {RepairedRead, 0, false},
    {PeerRead, 1, false}, {CleanScrub, 1, false}, {BadScrub, 2, false}
}};
constexpr std::array<Cas, 4> lane0_order{OldA, WriteA, NewA, BadC};
constexpr std::array<Cas, 2> lane1_order{PeerB, CleanB};
constexpr std::array<unsigned, 2> lane_limits{lane0_order.size(), lane1_order.size()};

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

void flip(Code& code, unsigned bit) { code[bit / 8] ^= static_cast<Byte>(1u << (bit % 8)); }

struct Pending {
    Cas event;
    unsigned token, earliest;
    Code bytes;
};

struct Slot {
    std::optional<Job> offer, live;
    bool was_held = false;
};

struct Totals {
    unsigned accepted = 0, retired = 0, reads = 0, writes = 0, phy_returns = 0;
    unsigned scrub_requests = 0, foreground_requests = 0, repairs = 0, clean = 0, ue = 0, clean_reads = 0;
    unsigned old_read_hold = 0, write_hold = 0, response_hold = 0, scrub_busy = 0;
    unsigned queued_before_read = 0, peer_progress = 0, clean_after_ack = 0;
};
class Bench {
public:
    Bench() {
        for (unsigned i = 0; i < beats.size(); ++i) {
            reference[i] = literal<72>(code_hex[i]);
            plain[i] = literal<64>(raw_hex[i]);
            for (unsigned b = 0; b < plain[i].size(); ++b)
                verify(reference[i][b] == plain[i][b], "systematic code does not carry the known clean fixture");
        }
        backing = reference;
        // Persist faults in modeled media before the DUT runs. A READ
        // returns what is stored; no special backdoor modifies replies.
        flip(backing[0], 2);
        flip(backing[0], 12); // Different alternating byte interleaves, both repairable.
        flip(backing[2], 2);
        flip(backing[2], 80); // Two distinct symbols in one interleave, uncorrectable.
        initial = backing;
        verify(initial[0] != reference[0] && initial[2] != reference[2] &&
               initial[1] == reference[1], "fault and clean images must differ exactly as seeded");

        dut.clk = 0;
        dut.reset = 1;
        dut.req_valid = dut.rsp_ready = 0;
        for (unsigned c = 0; c < slots.size(); ++c) {
            dut.req_op[c] = dut.req_beat[c] = dut.req_tag[c] = 0;
            dut.req_strobe[c] = 0;
            pack<64>(dut.req_data[c], Data{});
        }
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_write = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            dut.phy_cpl_token[ch] = 0;
            pack<72>(dut.phy_cpl_rcode[ch], Code{});
        }
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0;
            dut.eval();
            dut.clk = 1;
            dut.eval();
        }
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
        verify(dut.storage_format == 1 && !dut.rsp_valid, "must run the unchanged true RS-mode guarded top");
    }

    void run() {
        offer(Repair);
        wait([&] { return is_pending(0, OldA); }, "actual SCRUB media READ did not appear");
        offer(RepairedRead);
        wait([&] { return slots[0].live == RepairedRead; }, "newer same-beat READ was not truly admitted");
        verify(is_pending(0, OldA) && !returned[OldA], "same-beat read was not queued before the corrective READ returned");
        ++total.queued_before_read;
        for (unsigned n = 0; n < 8; ++n)
            tick();
        release_old = true;
        wait([&] { return is_pending(0, WriteA); }, "corrected old image did not produce its genuine full repair WRITE");
        verify(!returned[WriteA] && backing[0] == initial[0] && !visible(Repair),
               "repair published or changed media before matching physical WRITE acknowledgement");

        offer(PeerRead);
        wait([&] { return visible(PeerRead); }, "other lane did not complete real foreground work while repair WRITE owed");
        verify(is_pending(0, WriteA) && !returned[WriteA] && !visible(Repair) && !visible(RepairedRead),
               "actual peer progress did not overlap a held same-beat repair");
        ++total.peer_progress;
        take(PeerRead);
        for (unsigned n = 0; n < 8; ++n)
            tick();
        release_write = true;
        wait([&] { return visible(Repair); }, "genuine matching WRITE acknowledgment did not retire corrected SCRUB");
        verify(returned[WriteA] && backing[0] == reference[0],
               "corrected receipt did not follow actual stored complete original codeword");

        // While that corrected SCRUB is still held, issue a second manual
        // SCRUB with a fresh tag. The shared guard limits scrub occupancy,
        // but must not block the already queued ordinary same-beat reader.
        offer(CleanScrub);
        wait([&] { return visible(RepairedRead); }, "real read after repair was not clean");
        verify(visible(Repair) && slots[1].offer == CleanScrub && !accepted[CleanScrub],
               "new scrub refilled before older receipt or foreground READ waited for client receipt");
        ++total.clean_after_ack;
        take(RepairedRead);
        for (unsigned n = 0; n < 8; ++n)
            tick();
        take(Repair);
        verify(!accepted[CleanScrub], "second scrub admitted on older receipt consume edge");
        wait([&] { return visible(CleanScrub); }, "ordinary clean SCRUB did not complete without rewrite");
        for (unsigned n = 0; n < 6; ++n)
            tick();
        take(CleanScrub);

        offer(BadScrub);
        wait([&] { return visible(BadScrub); }, "uncorrectable same-interleave SCRUB had no typed failure");
        for (unsigned n = 0; n < 6; ++n)
            tick();
        take(BadScrub);
        for (unsigned n = 0; n < 4; ++n)
            tick();
        verify_totals();
    }

    void report() const {
        std::cout << "PASS hbm3e_codeword_rs_scrub checks=" << checks << " cycles=" << cycles
                  << " format=" << unsigned(dut.storage_format)
                  << " accepted=" << total.accepted << " retired=" << total.retired
                  << " scrub_requests=" << total.scrub_requests << " foreground_requests=" << total.foreground_requests
                  << " phy_reads=" << total.reads << " phy_writes=" << total.writes
                  << " phy_returns=" << total.phy_returns
                  << " lane0=" << next_cas[0] << " lane1=" << next_cas[1]
                  << " corrected_scrub=" << total.repairs << " clean_scrub=" << total.clean
                  << " ue_scrub=" << total.ue << " clean_reads=" << total.clean_reads
                  << " old_read_hold=" << total.old_read_hold << " write_hold=" << total.write_hold
                  << " response_hold=" << total.response_hold << " scrub_busy=" << total.scrub_busy
                  << " queued_before_read=" << total.queued_before_read
                  << " peer_progress=" << total.peer_progress << " clean_after_ack=" << total.clean_after_ack << '\n';
    }

private:
    VVX_hbm3e_codeword_guarded_top dut;
    std::array<Code, 3> reference{}, backing{}, initial{};
    std::array<Data, 3> plain{};
    std::array<Slot, 3> slots{};
    std::array<std::optional<Pending>, 2> pending{};
    std::array<bool, JobCount> accepted{}, consumed{};
    std::array<bool, CasCount> returned{};
    std::array<unsigned, 2> next_cas{};
    Totals total;
    unsigned cycles = 0, checks = 0;
    bool release_old = false, release_write = false;

    void verify(bool condition, const char* why) {
        ++checks;
        if (!condition)
            throw std::runtime_error(std::string(why) + " at cycle " + std::to_string(cycles) +
                                     ", lane 0/1 CAS " + std::to_string(next_cas[0]) + "/" + std::to_string(next_cas[1]));
    }

    template <typename Ready>
    void wait(Ready ready, const char* why) {
        for (unsigned n = 0; n < 900 && !ready(); ++n)
            tick();
        verify(ready(), why);
    }

    bool visible(Job job) const {
        const unsigned client = requests[job].client;
        return slots[client].live == job && (dut.rsp_valid & (1u << client));
    }

    bool is_pending(unsigned lane, Cas event) const {
        return pending[lane] && pending[lane]->event == event;
    }

    bool completion_allowed(Cas event) const {
        if (event == OldA) return release_old;
        if (event == WriteA) return release_write;
        return true;
    }

    static Cas final_cas(Job j) {
        constexpr std::array<Cas, JobCount> term{WriteA, NewA, PeerB, CleanB, BadC};
        return term[j];
    }

    void offer(Job job) {
        const auto& req = requests[job];
        const unsigned c = req.client;
        verify(!accepted[job] && !slots[c].offer && !(dut.req_valid & (1u << c)),
               "test attempted to replace a held command");
        slots[c].offer = job;
        dut.req_op[c] = req.op;
        dut.req_beat[c] = beats[req.image];
        dut.req_tag[c] = req.tag;
        dut.req_valid |= 1u << c;
    }

    void take(Job job) {
        const unsigned c = requests[job].client;
        verify(visible(job) && !consumed[job], "no correctly owned visible result to accept");
        dut.rsp_ready = 1u << c;
        tick();
        dut.rsp_ready = 0;
        verify(consumed[job] && !slots[c].live, "actual response transfer did not release its client slot");
    }
    void observe_replies() {
        for (unsigned c = 0; c < slots.size(); ++c) {
            auto& slot = slots[c];
            const unsigned bit = 1u << c;
            const bool valid = dut.rsp_valid & bit;
            if (slot.was_held)
                verify(valid, "held scrub/foreground response was withdrawn");
            slot.was_held = valid && !(dut.rsp_ready & bit);
            if (!valid)
                continue;
            verify(slot.live.has_value(), "unowned guard response");
            const Job job = *slot.live;
            const auto& req = requests[job];
            verify(returned[final_cas(job)] && !consumed[job],
                   "scrub/foreground response published before genuine matched physical terminal");
            verify(dut.rsp_tag[c] == req.tag && dut.rsp_op[c] == req.op &&
                   bool(dut.rsp_corrected & bit) == req.corrected && bool(dut.rsp_error & bit) == req.error &&
                   unpack<64>(dut.rsp_data[c]) == (req.op == read ? plain[req.image] : Data{}),
                   "guard changed owner, status or zero-payload/clean-data semantics");
            if (slot.was_held)
                ++total.response_hold;
        }
        if (slots[1].live == Repair && slots[1].offer == CleanScrub) {
            verify(!(dut.req_ready & 2), "second manual scrub admitted while older scrub still occupied the guard");
            ++total.scrub_busy;
        }
    }

    void check_client_offers() {
        const unsigned ready = dut.req_ready;
        verify(!(ready & (ready - 1)), "shared guard offered more than one logical grant");
        for (unsigned c = 0; c < slots.size(); ++c) {
            const unsigned bit = 1u << c;
            verify(bool(dut.req_valid & bit) == slots[c].offer.has_value(),
                   "client OFFER did not retain its exact logical command");
            if (!slots[c].offer)
                continue;
            const auto& req = requests[*slots[c].offer];
            verify(dut.req_op[c] == req.op && dut.req_beat[c] == beats[req.image] &&
                   dut.req_tag[c] == req.tag && dut.req_strobe[c] == 0 &&
                   unpack<64>(dut.req_data[c]) == Data{},
                   "manual scrub/read request used inconsistent opcode/tag/zero data strobes");
        }
    }

    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_write = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned line = 1u << ch;
            if ((cycles + 2*ch) % 5 != 1)
                dut.phy_cmd_ready |= line;
            if (pending[ch] && completion_allowed(pending[ch]->event) && cycles >= pending[ch]->earliest) {
                dut.phy_cpl_valid |= line;
                if (media[pending[ch]->event].write)
                    dut.phy_cpl_write |= line;
                dut.phy_cpl_token[ch] = pending[ch]->token;
                pack<72>(dut.phy_cpl_rcode[ch], media[pending[ch]->event].write ? Code{} : pending[ch]->bytes);
            }
        }
    }

    void observe_phy_offers() {
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned line = 1u << ch;
            if (is_pending(ch, OldA) && !release_old) {
                verify(!visible(Repair) && backing[0] == initial[0],
                       "old persistent corrupted READ changed storage or produced a premature scrub receipt");
                ++total.old_read_hold;
            }
            if (is_pending(ch, WriteA) && !release_write) {
                verify(!visible(Repair) && !visible(RepairedRead) && backing[0] == initial[0],
                       "repair/queued read published before real WRITE acknowledgment");
                ++total.write_hold;
            }
            if (!(dut.phy_cmd_valid & line))
                continue;
            const unsigned op = dut.phy_cmd_op[ch];
            if (op != 2 && op != 3)
                continue;  // Maintenance is not a memory data transaction in this model.
            const bool write = op == 3;
            const Word beat = (((Word(dut.phy_cmd_row[ch]) * 8 + dut.phy_cmd_bank[ch]) * 64 +
                                dut.phy_cmd_col[ch]) * 2) + ch;
            if (beat == addr_a && !write && next_cas[0] != 0)
                verify(returned[WriteA], "younger actual same-beat READ offered before matched repair WRITE ACK");
            verify(next_cas[ch] < lane_limits[ch], "extra READ/WRITE or unexpected scrub rewrite offered");
            const Cas e = ch ? lane1_order[next_cas[ch]] : lane0_order[next_cas[ch]];
            const auto& op_ref = media[e];
            const auto& owner = requests[op_ref.owner];
            verify(beat == beats[op_ref.image] && write == op_ref.write && slots[owner.client].live == op_ref.owner,
                   "physical CAS order, lane address or live guard ownership differ");
            if (write)
                verify(e == WriteA && returned[OldA] && !returned[WriteA] && backing[0] == initial[0] &&
                       unpack<72>(dut.phy_cmd_wcode[ch]) == reference[0],
                       "real repair WRITE did not carry independently known complete original RS codeword");
            if (e == PeerB)
                verify(is_pending(0, WriteA) && !returned[WriteA] && accepted[RepairedRead],
                       "peer-lane physical READ did not overlap actual same-beat repair fence");
            if (e == NewA)
                verify(returned[WriteA] && backing[0] == reference[0] && !consumed[Repair],
                       "post-repair READ did not observe actual new media with old client receipt still held");
            if (dut.phy_cmd_ready & line) {
                verify(!pending[ch], "new physical CAS replaced a real outstanding lane token");
                const Code bytes = write ? unpack<72>(dut.phy_cmd_wcode[ch]) : backing[op_ref.image];
                pending[ch] = Pending{e, dut.phy_cmd_token[ch], cycles + 5, bytes};
                ++next_cas[ch];
                if (write) ++total.writes;
                else ++total.reads;
            }
        }
    }

    void observe_phy_returns() {
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned line = 1u << ch;
            if (!(dut.phy_cpl_valid & dut.phy_cpl_ready & line))
                continue;
            verify(pending[ch] && dut.phy_cpl_token[ch] == pending[ch]->token &&
                   !returned[pending[ch]->event] && !(dut.phy_cpl_error & line),
                   "physical return failed exact same-lane token/receipt");
            const auto p = *pending[ch];
            const auto& op_ref = media[p.event];
            verify(bool(dut.phy_cpl_write & line) == op_ref.write,
                   "physical acknowledgment lost accepted READ/WRITE direction");
            if (op_ref.write) {
                verify(p.event == WriteA && release_write && total.peer_progress == 1 &&
                       total.write_hold >= 8 && backing[0] == initial[0] &&
                       p.bytes == reference[0], "model attempted repair commit without matching real WRITE ACK");
                backing[0] = p.bytes; // The observed command data, only after the true matching transfer.
            } else {
                verify(unpack<72>(dut.phy_cpl_rcode[ch]) == backing[op_ref.image],
                       "physical READ returned a patched copy instead of the persistent encoded backing");
                if (p.event == OldA || p.event == BadC)
                    verify(backing[op_ref.image] == initial[op_ref.image] &&
                           backing[op_ref.image] != reference[op_ref.image],
                           "simulation did not actually read stored corruption");
            }
            returned[p.event] = true;
            ++total.phy_returns;
            pending[ch].reset();
        }
    }

    void tick() {
        verify(cycles < max_cycles, "fixed manual scrub sequence exceeded cycle bound");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        verify(dut.storage_format == 1 && !dut.guard_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue,
               "exact RS format, protocol or modeled timer health differs");
        const unsigned requests_taken = dut.req_valid & dut.req_ready;
        const unsigned replies_taken = dut.rsp_valid & dut.rsp_ready;
        verify(!(requests_taken & replies_taken), "client refilled an independent held receipt on the same edge");
        check_client_offers();
        observe_replies();
        observe_phy_offers();
        observe_phy_returns();
        dut.clk = 1;
        dut.eval();
        ++cycles;
        for (unsigned c = 0; c < slots.size(); ++c) {
            auto& s = slots[c];
            const unsigned bit = 1u << c;
            if (requests_taken & bit) {
                verify(s.offer && !s.live && !accepted[*s.offer], "logical grant lacks an unowned offered request");
                const Job job = *s.offer;
                accepted[job] = true;
                s.live = job;
                s.offer.reset();
                dut.req_valid &= ~bit;
                ++total.accepted;
                if (requests[job].op == scrub) ++total.scrub_requests;
                else ++total.foreground_requests;
            }
            if (replies_taken & bit) {
                verify(s.live && !consumed[*s.live], "guard receipt lacks a distinct accepted owner's work");
                const Job job = *s.live;
                consumed[job] = true;
                s.live.reset();
                s.was_held = false;
                ++total.retired;
                if (job == Repair) ++total.repairs;
                else if (job == CleanScrub) ++total.clean;
                else if (job == BadScrub) ++total.ue;
                else ++total.clean_reads;
            }
        }
    }

    void verify_totals() {
        verify(total.accepted == 5 && total.retired == 5 && total.scrub_requests == 3 &&
               total.foreground_requests == 2 && total.repairs == 1 && total.clean == 1 &&
               total.ue == 1 && total.clean_reads == 2 && !dut.rsp_valid &&
               !pending[0] && !pending[1], "bounded typed SCRUB and foreground result totals differ");
        verify(total.reads == 5 && total.writes == 1 && total.phy_returns == 6 &&
               next_cas == lane_limits && backing[0] == reference[0] &&
               backing[1] == initial[1] && backing[2] == initial[2],
               "actual data commands or persistent repair/clean/UE backing differ");
        verify(total.queued_before_read == 1 && total.peer_progress == 1 && total.clean_after_ack == 1 &&
               total.old_read_hold >= 8 && total.write_hold >= 8 && total.scrub_busy >= 8,
               "queued read, true held write, peer progress, or retained maintenance ownership not witnessed");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench b;
        b.run();
        b.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_hbm3e_codeword_rs_scrub: " << e.what() << '\n';
        return 1;
    }
}
