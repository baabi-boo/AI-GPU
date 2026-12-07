// SPDX-License-Identifier: Apache-2.0
#include "Vtb_hbm3e_guarded_scrub_patrol_top.h"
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
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
constexpr unsigned cap = 4096, SCRUB = 2;
constexpr unsigned DONE = 0, STOPPED = 1, TIME_LIMIT = 2, ATTEMPT_LIMIT = 3, BAD_RUN = 4, ECC_FAILED = 5;
constexpr unsigned CLEAN = 0, REPAIRED = 1, MEDIA_ERROR = 4;
constexpr unsigned PAUSE = 0, RESUME = 1, STOP = 2;
constexpr unsigned a = 0x1448eca, b = 0x1448ecb, c = 0x1448ecd, d = 0x1448ece;
constexpr unsigned e = 0x1448ed0, h = 0x1448ed2, f = 0x1448ed6, ue = 0x1448ed7;
constexpr unsigned byte_addr(unsigned beat) { return beat*64; }
constexpr unsigned peer_id = 0xa9;
constexpr bool bit(unsigned mask,unsigned i) { return (mask>>i)&1u; }

enum RunId { Pacing, Stopping, Timer, Attempt, Media, Bad, Runs };
struct Run {
    const char* name;
    unsigned tag, start, end, max_attempt, max_cycles, gap, asked_status;
    unsigned tried, clean, repaired, next, failed;
};
constexpr std::array<Run,Runs> runs{{
    {"paused-ce-clean",0x35,byte_addr(a),byte_addr(b+1),3,1200,16,DONE,2,1,1,byte_addr(b+1),0},
    {"stop-owns-repair",0x4b,byte_addr(d),byte_addr(d+2),2,1200,1,STOPPED,1,0,1,byte_addr(d+1),0},
    {"timer-revokes-unused",0x62,byte_addr(e),byte_addr(e+2),2,3,1,TIME_LIMIT,0,0,0,byte_addr(e),0},
    {"attempt-cap",0x78,byte_addr(h),byte_addr(h+2),1,1200,1,ATTEMPT_LIMIT,1,1,0,byte_addr(h+1),0},
    {"clean-prefix-ue",0x83,byte_addr(f),byte_addr(ue+2),3,1200,1,ECC_FAILED,2,1,0,byte_addr(ue),byte_addr(ue)},
    {"invalid-unaligned-run",0x96,byte_addr(a)+8,byte_addr(b+1),3,1200,1,BAD_RUN,0,0,0,byte_addr(a)+8,0},
}};

enum GuardId { GA, GB, GD, GH, GF, GUe, GP, Guards };
enum StepId { Ar, Aw, Br, Dr, Dw, Hr, Fr, Uer, PeerR, Steps };
struct Guard {
    unsigned port, beat, tag, op, terminal, outcome;
    bool corrected, error;
};
constexpr std::array<Guard,Guards> guard_plan{{
    {0,a,0,SCRUB,Aw,REPAIRED,true,false}, {0,b,1,SCRUB,Br,CLEAN,false,false},
    {0,d,2,SCRUB,Dw,REPAIRED,true,false}, {0,h,3,SCRUB,Hr,CLEAN,false,false},
    {0,f,4,SCRUB,Fr,CLEAN,false,false}, {0,ue,5,SCRUB,Uer,MEDIA_ERROR,false,true},
    {1,c,0,0,PeerR,CLEAN,false,false},
}};
struct Step { GuardId owner; bool write, corrected, error; };
constexpr std::array<Step,Steps> native_plan{{
    {GA,false,true,false},{GA,true,false,false},{GB,false,false,false},
    {GD,false,true,false},{GD,true,false,false},{GH,false,false,false},
    {GF,false,false,false},{GUe,false,false,true},{GP,false,false,false},
}};
constexpr std::array<unsigned,7> backing_beats{a,b,c,d,h,f,ue};
constexpr unsigned bad_bit_a = 2, bad_bit_d = 434, ue_bit_0 = 2, ue_bit_1 = 4;
Beat initial(unsigned beat) {
    Beat data{};
    for (unsigned i = 0; i < data.size(); ++i)
        data[i] = Byte(0x31u+73u*i+17u*(beat-a) + ((beat&3u)*i));
    return data;
}
Code systematic(const Beat& bytes) {
    Code code{};
    const auto set=[&](unsigned n){ code[n/8] |= Byte(1u<<(n%8)); };
    for (unsigned word = 0; word < 8; ++word) {
        unsigned data_bit = 0, syndrome = 0, parity = 0;
        for (unsigned p = 1; p < 72; ++p) {
            if (!(p&(p-1))) continue;
            if (bit(bytes[word*8+data_bit/8],data_bit%8)) {
                set(word*72+p-1); syndrome ^= p; parity ^= 1;
            }
            ++data_bit;
        }
        for (unsigned p = 1; p < 72; p <<= 1)
            if (syndrome&p) { set(word*72+p-1); parity ^= 1; }
        if (parity) set(word*72+71);
    }
    return code;
}
void invert(Code& c,unsigned bit_index) { c[bit_index/8] ^= Byte(1u<<(bit_index%8)); }

template <unsigned N, typename Wide>
std::array<Byte, N> unpack(const Wide& wide) {
    std::array<Byte, N> bytes{};
    for (unsigned b = 0; b < N; ++b)
        bytes[b] = static_cast<Byte>(wide[b / 4] >> (8*(b % 4)));
    return bytes;
}

template <unsigned N, typename Wide>
void pack(Wide& wide, const std::array<Byte, N>& bytes) {
    static_assert(N % 4 == 0);
    for (unsigned w = 0; w < N / 4; ++w) {
        wide[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            wide[w] |= Word(bytes[4*w + b]) << (8*b);
    }
}
struct GState { bool accepted = false, returned = false; };
struct NState {
    bool admitted = false, issued = false, acknowledged = false, returned = false;
    unsigned tag = 0;
};
struct Token { unsigned step, tag, due; Code code; };
struct Counts {
    unsigned runs = 0, results = 0, done = 0, stopped = 0, time = 0, attempt = 0, invalid = 0, media = 0;
    unsigned pauses = 0, resumes = 0, stops = 0, permit = 0, revoke = 0, cmd = 0, port_result = 0;
    unsigned result_hold = 0, pause_after_pay = 0, residual_gap = 0, busy_yield = 0;
    unsigned repair_hold = 0, stop_repair_hold = 0, ue_priority_hold = 0, peer_before_ack = 0, ar = 0, r = 0, r_hold = 0;
    unsigned native_req = 0, native_rsp = 0, native_correct = 0, native_error = 0, phy_reads = 0, phy_writes = 0;
    unsigned phy_returns = 0, phy_error = 0, commits = 0;
    std::array<unsigned,2> guard_req{}, guard_rsp{}, lanes{};
};
struct Progress {
    unsigned issued = 0, completed = 0, clean = 0, repaired = 0, failed = 0;
    unsigned permit = 0, revoke = 0, span_next = 0, last_done = 0;
    bool observed_first_result = false;
    unsigned held_elapsed = 0;
};

class Bench {
public:
    Bench() {
        for (unsigned i = 0; i < backing.size(); ++i) backing[i] = systematic(initial(backing_beats[i]));
        invert(memory(a),bad_bit_a); invert(memory(d),bad_bit_d);
        invert(memory(ue),ue_bit_0); invert(memory(ue),ue_bit_1);
        check(memory(a) != systematic(initial(a)) && memory(d) != systematic(initial(d)) &&
              memory(ue) != systematic(initial(ue)) && byte_addr(ue) == 0x5123b5c0u,
              "independent SECDED one-bit/two-bit stored fixture changed");

        dut.clk = 0; dut.reset = 1;
        dut.run_valid = dut.run_tag = dut.run_start_addr = dut.run_end_addr = 0;
        dut.run_max_attempts = dut.run_max_cycles = dut.run_gap_cycles = 0;
        dut.foreground_busy = dut.ctrl_valid = dut.ctrl_tag = dut.ctrl_op = dut.rsp_ready = 0;
        dut.arvalid = dut.rready = dut.araddr = dut.arid = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            pack<72>(dut.phy_cpl_rcode[lane],Code{});
        }
        for (unsigned n = 0; n < 4; ++n) { dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval(); }
        dut.clk = 0; dut.reset = 0; dut.eval();
    }
    void run() {
        start(Pacing);
        wait([&]{ return held(Aw); },"real corrected native READ did not issue held repair WRITE");
        control(PAUSE);
        check(pause_latched && !dut.paused && held(Aw),"tagged PAUSE did not accept while old real scrub still owed");
        ordinary_peer();
        check(held(Aw) && !native[Aw].returned && !dut.rsp_valid,
              "ordinary peer did not complete while genuine repair PHY ACK held");
        ++total.peer_before_ack;
        hold(8);
        pending[0]->due = cycles+2;
        wait([&]{ return progress.completed == 1; },"old acknowledged repair did not drain under PAUSE");
        check(dut.paused && dut.gap_left > 4 && memory(a) == systematic(initial(a)),
              "PAUSE did not remain in force or repair/gap was not real");
        hold(4);
        control(RESUME);
        check(!dut.paused && dut.gap_left > 3 && !dut.foreground_busy,
              "test did not resume with genuine residual pacing gap still open");
        hold(3);
        dut.foreground_busy = 1;
        wait([&]{ return dut.gap_left == 0; },"actual ACK-based gap did not expire independently");
        hold(8);
        check(progress.issued == 1 && !dut.reserve_fire && !dut.port_permit_valid && !dut.port_cmd_valid,
              "zero-gap foreground occupancy still allowed a fresh scrub candidate");
        dut.foreground_busy = 0;
        take(7);

        start(Stopping);
        wait([&]{ return held(Dw); },"stop case did not issue real repair WRITE");
        control(STOP);
        hold(10);
        check(held(Dw) && !dut.rsp_valid && progress.issued == 1 && !native[Dw].returned,
              "STOP retired or opened a new beat while actual repair WRITE remained owed");
        pending[0]->due = cycles+2;
        take(6);
        check(memory(d) == systematic(initial(d)),"STOP did not let the already issued exact repair finish");

        start(Timer);
        wait([&]{ return progress.permit == 1; },"tiny time budget never truly admitted a permit");
        check(dut.permit_live && !dut.port_cmd_valid && !dut.cmd_fire,"expiry case already offered a child command");
        wait([&]{ return progress.revoke == 1; },"time budget did not revoke a genuinely armed unused permit");
        check(!dut.permit_live && !progress.issued,"expiry revocation invented a scrub operation");
        take(5);

        start(Attempt); take(5);
        start(Media);
        wait([&]{ return held(Uer); },"true persisted UE input not pinned at matched physical READ token");
        control(STOP);
        hold(6);
        check(held(Uer) && stop_latched && !dut.rsp_valid,
              "STOP bypassed an already owed UE read before real error status");
        pending[1]->due = cycles+2;
        take(6);
        start(Bad); take(4);
        hold(4);
        totals();
    }
    void print() const {
        std::cout << "PASS hbm3e_guarded_scrub_patrol checks=" << checks << " cycles=" << cycles
                  << " runs=" << total.runs << " results=" << total.results
                  << " done=" << total.done << " stopped=" << total.stopped << " time=" << total.time
                  << " attempt=" << total.attempt << " invalid=" << total.invalid << " media=" << total.media
                  << " pauses=" << total.pauses << " resumes=" << total.resumes << " stops=" << total.stops
                  << " permit=" << total.permit << " revoke=" << total.revoke << " cmd=" << total.cmd
                  << " port_result=" << total.port_result << " result_hold=" << total.result_hold
                  << " pause_after_pay=" << total.pause_after_pay << " residual_gap=" << total.residual_gap
                  << " busy_yield=" << total.busy_yield << " repair_hold=" << total.repair_hold
                  << " stop_repair_hold=" << total.stop_repair_hold << " ue_priority_hold=" << total.ue_priority_hold
                  << " peer_before_ack=" << total.peer_before_ack
                  << " axi_ar=" << total.ar << " axi_r=" << total.r << " axi_hold=" << total.r_hold;
        for (unsigned p = 0; p < 2; ++p)
            std::cout << " guard_req" << p << "=" << total.guard_req[p] << " guard_rsp" << p << "=" << total.guard_rsp[p];
        std::cout << " native_req=" << total.native_req << " native_rsp=" << total.native_rsp
                  << " native_correct=" << total.native_correct << " native_error=" << total.native_error
                  << " phy_reads=" << total.phy_reads << " phy_writes=" << total.phy_writes
                  << " phy_returns=" << total.phy_returns << " phy_error=" << total.phy_error << " commits=" << total.commits
                  << " lane0=" << total.lanes[0] << " lane1=" << total.lanes[1] << '\n';
    }
private:
    Vtb_hbm3e_guarded_scrub_patrol_top dut;
    std::array<Code,backing_beats.size()> backing{};
    std::array<GState,Guards> guard{};
    std::array<NState,Steps> native{};
    std::array<std::optional<Token>,2> pending{};
    std::array<std::array<std::optional<unsigned>,8>,2> opened{};
    std::optional<RunId> queued, active;
    std::optional<unsigned> ctrl_sent;
    std::optional<GuardId> wanted;
    bool live_permit = false, r_held = false, rsp_held = false, ar_owned = false, peer_done = false;
    bool stop_latched = false, pause_latched = false;
    unsigned accepted_cycle = 0;
    Progress progress{};
    Counts total{};
    unsigned checks = 0, cycles = 0;

    Code& memory(unsigned beat) {
        for (unsigned i = 0; i < backing_beats.size(); ++i) if (backing_beats[i] == beat) return backing[i];
        throw std::runtime_error("unowned physical fixture address");
    }
    void check(bool predicate,const char* why) {
        ++checks;
        if (!predicate) throw std::runtime_error(std::string(active ? runs[*active].name : "unowned") +
            ": "+why+" at cycle "+std::to_string(cycles)+" / native, PHY "+
            std::to_string(total.native_rsp)+"/"+std::to_string(total.phy_returns));
    }
    template<class Predicate> void wait(Predicate p,const char* why) {
        for (unsigned i = 0; i < 900 && !p(); ++i) tick();
        check(p(),why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool held(unsigned i) const {
        const unsigned lane = guard_plan[native_plan[i].owner].beat&1u;
        return pending[lane] && pending[lane]->step == i && !pending[lane]->due;
    }
    void start(RunId id) {
        const auto& c = runs[id];
        check(!active && !queued && !dut.run_valid,"new run overwrote an existing or held receipt");
        queued = id;
        dut.run_tag = c.tag; dut.run_start_addr = c.start; dut.run_end_addr = c.end;
        dut.run_max_attempts = c.max_attempt; dut.run_max_cycles = c.max_cycles; dut.run_gap_cycles = c.gap;
        dut.run_valid = 1;
        wait([&]{ return active == id; },"actual run command was not accepted");
    }
    void control(unsigned op) {
        check(active && !ctrl_sent && !dut.ctrl_valid,"control replaced owner");
        ctrl_sent = op;
        dut.ctrl_tag = runs[*active].tag; dut.ctrl_op = op; dut.ctrl_valid = 1;
        wait([&]{ return !ctrl_sent; },"actual tagged patrol control did not accept");
    }
    void ordinary_peer() {
        check(!ar_owned && !peer_done,"peer was already issued");
        dut.arid = peer_id; dut.araddr = byte_addr(c); dut.arvalid = 1;
        wait([&]{ return ar_owned; },"real ordinary AXI peer AR not accepted");
        wait([&]{ return bool(dut.rvalid); },"real full-beat ordinary AXI R not offered");
        hold(5);
        dut.rready = 1; tick(); dut.rready = 0;
        check(peer_done,"ordinary AXI peer result not actually accepted");
    }
    void take(unsigned delay) {
        wait([&]{ return bool(dut.rsp_valid); },"actual held run receipt did not appear");
        hold(delay);
        dut.rsp_ready = 1; tick(); dut.rsp_ready = 0;
        check(!active,"actual held run receipt did not retire exactly once");
    }
    GuardId expected() {
        check(active.has_value(),"child candidate lacked real admitted run");
        switch (*active) {
            case Pacing: if (progress.issued < 2) return progress.issued ? GB : GA; break;
            case Stopping: if (!progress.issued) return GD; break;
            case Attempt: if (!progress.issued) return GH; break;
            case Media: if (progress.issued < 2) return progress.issued ? GUe : GF; break;
            default: break;
        }
        check(false,"actual candidate was outside the admitted native fixture/range/budget");
        return Guards;
    }
    void observe_control() {
        check(bool(dut.busy) == active.has_value(),"actual run state/held terminal ownership differs");
        if (dut.run_valid) {
            check(queued.has_value(),"unowned run intent");
            const auto& q = runs[*queued];
            check(dut.run_tag == q.tag && dut.run_start_addr == q.start && dut.run_end_addr == q.end &&
                  dut.run_max_attempts == q.max_attempt && dut.run_max_cycles == q.max_cycles &&
                  dut.run_gap_cycles == q.gap,"actual accepted run captured different range, tag or budget");
        }
        if (dut.ctrl_valid)
            check(active && ctrl_sent && dut.ctrl_op == *ctrl_sent && dut.ctrl_tag == runs[*active].tag,
                  "actual tagged control changed active owner or type");
        if (dut.paused)
            check(active && pause_latched && !wanted && !stop_latched && !dut.reserve_fire,
                  "safe PAUSE plateau exposed new reservation or still-owned child");
        if (active && !dut.rsp_valid)
            check(dut.elapsed_cycles == cycles-accepted_cycle,
                  "actual elapsed did not include genuine owned intervals/controls/debt");
        check(bool(dut.permit_fire) == bool(dut.port_permit_valid && dut.port_permit_ready && dut.port_permit_enable) &&
              bool(dut.revoke_fire) == bool(dut.port_permit_valid && dut.port_permit_ready && !dut.port_permit_enable) &&
              bool(dut.cmd_fire) == bool(dut.port_cmd_valid && dut.port_cmd_ready) &&
              bool(dut.port_rsp_fire) == bool(dut.port_rsp_valid && dut.port_rsp_ready),
              "passive P34 accepted events did not match actual nested child pins");
        check(bool(dut.permit_live) == live_permit,"P34 trusted unused permit lifecycle disagreed with actual grants/revokes");
        if (dut.reserve_fire) {
            check(active && !wanted && !live_permit && !dut.foreground_busy && !dut.gap_left &&
                  !pause_latched && !stop_latched && !dut.rsp_valid && dut.elapsed_cycles+1 < runs[*active].max_cycles,
                  "new actual reservation escaped pause/stop, min gap, foreground busy or deadline");
            if (progress.completed) check(cycles > progress.last_done+runs[*active].gap,
                                          "gap was not anchored to actual matching P34 terminal");
            if (*active != Timer) (void)expected();
        }
        if (active == Timer)
            check(!dut.port_cmd_valid && !bit(dut.guard_req_valid,0),
                  "expired armed permit leaked an actual unoffered command/guard VALID");
        if (active == Bad)
            check(!dut.port_permit_valid && !dut.port_cmd_valid && !bit(dut.guard_req_valid,0),
                  "invalid byte range presented a trusted permit, command or guard VALID");
        if (dut.port_permit_valid) {
            check(active && !wanted,"P34 permit offer replaced a genuine outstanding command");
            const unsigned expected_beat = *active == Timer ? e : guard_plan[expected()].beat;
            check(dut.port_permit_beat == expected_beat,"trusted P34 permit targeted a different authorized beat");
            if (dut.permit_fire) {
                check(!live_permit,"unused permit was overwritten before its use/revoke");
                if (*active == Timer)
                    check(dut.elapsed_cycles+1 == 2 && !progress.permit,"time fixture grant not on actual second owned edge");
                ++progress.permit; ++total.permit;
            }
            if (dut.revoke_fire) {
                check(*active == Timer && live_permit && !progress.issued && progress.permit == 1 &&
                      dut.elapsed_cycles+1 == 4 && !progress.revoke,
                      "expected actual revoked unused permit and exact no-command expiry edge");
                ++progress.revoke; ++total.revoke;
            }
        }
        if (dut.port_cmd_valid) {
            const auto id = expected();
            check(active && live_permit && !wanted && !pause_latched && !stop_latched &&
                  !dut.foreground_busy && dut.port_cmd_addr == byte_addr(guard_plan[id].beat),
                  "fresh child opportunity ignored exact authority, paused/foreground policy, or address");
            if (dut.cmd_fire) {
                wanted = id; ++progress.issued; ++total.cmd;
            }
        }
        if (dut.port_rsp_valid) {
            check(active && wanted && guard[*wanted].returned,"child result offered before actual correlated raw guard terminal");
            const auto& g = guard_plan[*wanted];
            check(dut.port_rsp_addr == byte_addr(g.beat) && dut.port_rsp_status == g.outcome,
                  "actual P34 typed terminal changed address or clean/repaired/media classification");
            if (dut.port_rsp_fire) {
                progress.clean += unsigned(g.outcome == CLEAN);
                progress.repaired += unsigned(g.outcome == REPAIRED);
                if (g.error) progress.failed = byte_addr(g.beat);
                else progress.span_next = byte_addr(g.beat+1);
                progress.last_done = cycles;
                ++progress.completed; ++total.port_result;
                wanted.reset();
            }
        }
        if (active == Pacing && progress.completed == 1 && !wanted && !dut.rsp_valid) {
            if (pause_latched) {
                check(!dut.reserve_fire && !dut.port_permit_valid && !dut.port_cmd_valid,
                      "pause after native drain allowed speculative next beat");
                if (dut.paused) ++total.pause_after_pay;
            } else if (!dut.foreground_busy && dut.gap_left) {
                check(!dut.reserve_fire && !dut.port_permit_valid && !dut.port_cmd_valid,
                      "RESUME skipped residual gap even though foreground was not busy");
                ++total.residual_gap;
            } else if (dut.foreground_busy && !dut.gap_left) {
                check(!dut.reserve_fire && !dut.port_permit_valid && !dut.port_cmd_valid && !bit(dut.guard_req_valid,0),
                      "fresh guard/permit after gap ignored independent foreground occupancy");
                ++total.busy_yield;
            }
        }
    }

    void observe_result() {
        if (rsp_held) check(dut.rsp_valid,"held run receipt withdrew");
        rsp_held = dut.rsp_valid && !dut.rsp_ready;
        if (!dut.rsp_valid) return;
        check(active && !wanted && !live_permit && !dut.run_ready && !dut.ctrl_ready && !dut.port_cmd_valid &&
              !bit(dut.guard_req_valid,0),"public terminal escaped actual issued scrub or unused permit debt");
        const auto& q = runs[*active];
        check(dut.rsp_tag == q.tag && dut.rsp_status == q.asked_status && dut.rsp_next_addr == q.next &&
              dut.rsp_attempted == q.tried && dut.rsp_clean == q.clean && dut.rsp_repaired == q.repaired &&
              bool(dut.rsp_failed_valid) == bool(q.failed) && dut.rsp_failed_addr == q.failed &&
              dut.rsp_port_status == (q.failed ? MEDIA_ERROR : 0) &&
              progress.issued == q.tried && progress.completed == q.tried &&
              progress.clean == q.clean && progress.repaired == q.repaired &&
              (progress.failed ? progress.failed : progress.span_next) == q.next,
              "held run receipt disagreed with actual typed native prefix, cursor, status or identity");
        if (!progress.observed_first_result) {
            progress.held_elapsed = cycles-accepted_cycle;
            progress.observed_first_result = true;
        }
        check(dut.rsp_elapsed_cycles == progress.held_elapsed && dut.elapsed_cycles == progress.held_elapsed &&
              (*active != Timer || progress.held_elapsed == 5),"run elapsed did not freeze after actual active/drain/revoke clocks");
        if (dut.rsp_ready) {
            ++total.results;
            total.done += unsigned(*active == Pacing); total.stopped += unsigned(*active == Stopping);
            total.time += unsigned(*active == Timer); total.attempt += unsigned(*active == Attempt);
            total.media += unsigned(*active == Media); total.invalid += unsigned(*active == Bad);
        } else ++total.result_hold;
    }
    void observe_guard() {
        for (unsigned p = 0; p < 2; ++p) {
            if (bit(dut.guard_req_valid,p)) {
                check(p ? ar_owned && !peer_done : wanted.has_value(),
                      "actual raw guard VALID had no accepted child or peer");
                const auto id = p ? GP : *wanted;
                const auto& g = guard_plan[id];
                check(!guard[id].accepted && g.port == p && dut.guard_req_op[p] == g.op &&
                      dut.guard_req_beat[p] == g.beat && dut.guard_req_tag[p] == g.tag &&
                      !dut.guard_req_strobe[p] && unpack<64>(dut.guard_req_data[p]) == Beat{},
                      "actual scrub or ordinary read offer changed beat/tag/direction or was repeated");
                if (bit(dut.guard_req_ready,p)) { guard[id].accepted = true; ++total.guard_req[p]; }
            }
            if (bit(dut.guard_rsp_valid,p)) {
                unsigned id = Guards;
                for (unsigned i = 0; i < Guards; ++i)
                    if (guard_plan[i].port == p && guard[i].accepted && !guard[i].returned) {
                        check(id == Guards,"ambiguous raw guard result owner");
                        id = i;
                    }
                check(id < Guards && native[guard_plan[id].terminal].returned,
                      "actual raw guard terminal preceded native/PHY completion");
                const auto& g = guard_plan[id];
                check(dut.guard_rsp_op[p] == g.op && dut.guard_rsp_tag[p] == g.tag &&
                      bit(dut.guard_rsp_error,p) == g.error && bit(dut.guard_rsp_corrected,p) == g.corrected &&
                      unpack<64>(dut.guard_rsp_data[p]) == (p ? initial(g.beat) : Beat{}),
                      "raw guard return changed final actual typed native status/data/correction or ownership");
                if (bit(dut.guard_rsp_ready,p)) {
                    check(p || dut.port_rsp_fire,"raw scrub guard retirement bypassed matching P34 result");
                    guard[id].returned = true;
                    ++total.guard_rsp[p];
                }
            }
        }
    }
    void observe_axi() {
        if (r_held) check(dut.rvalid,"ordinary held peer R withdrew");
        r_held = dut.rvalid && !dut.rready;
        if (dut.arvalid && dut.arready) {
            check(!ar_owned && dut.araddr == byte_addr(c) && dut.arid == peer_id,
                  "actual ordinary peer AXI AR identity drift");
            ar_owned = true; ++total.ar;
        }
        if (dut.rvalid) {
            check(ar_owned && !peer_done && guard[GP].returned && dut.rid == peer_id &&
                  dut.rlast && !dut.rresp && unpack<64>(dut.rdata) == initial(c),
                  "actual full-64-byte peer AXI R changed original word/id or had no true media completion");
            if (dut.rready) { peer_done = true; ++total.r; }
            else ++total.r_hold;
        }
    }
    void observe_native() {
        if (dut.native_rsp_valid && dut.native_rsp_ready) {
            unsigned id = Steps;
            for (unsigned i = 0; i < Steps; ++i)
                if (native[i].admitted && !native[i].returned && native[i].tag == dut.native_rsp_tag) {
                    check(id == Steps,"duplicate active native tag");
                    id = i;
                }
            check(id < Steps && native[id].acknowledged,"native result before actually matched PHY response");
            const auto& s = native_plan[id];
            const auto g = guard_plan[s.owner];
            check(bool(dut.native_rsp_write) == s.write && bool(dut.native_rsp_error) == s.error &&
                  bool(dut.native_rsp_corrected) == s.corrected &&
                  unpack<64>(dut.native_rsp_data) == (s.write || s.error ? Beat{} : initial(g.beat)),
                  "actual ECC/read/write native result changed typed error, correction or full decoded payload");
            native[id].returned = true;
            ++total.native_rsp;
            total.native_correct += unsigned(s.corrected);
            total.native_error += unsigned(s.error);
        }
        if (!dut.native_req_valid) return;
        const bool write = dut.native_req_write;
        const unsigned beat = dut.native_req_beat, tag = dut.native_req_tag;
        unsigned found = Steps;
        for (unsigned i = 0; i < Steps; ++i) {
            const auto& s = native_plan[i];
            const auto& g = guard_plan[s.owner];
            if (!native[i].admitted && guard[s.owner].accepted && beat == g.beat &&
                write == s.write && (!write || (i > 0 && native[i-1].returned))) {
                check(found == Steps,"multiple eligible native debts");
                found = i;
            }
            check(!native[i].admitted || native[i].returned || native[i].tag != tag,
                  "native offered duplicate live tag");
        }
        check(found < Steps,"native extra request/retry, skipped owned guard, or illegal beat");
        const auto& s = native_plan[found];
        check(unpack<64>(dut.native_req_data) == (s.write ? initial(beat) : Beat{}),
              "native complete beat repair data or zero READ payload changed");
        if (write) check(tag == (native[found-1].tag^8u),"native repair changed exact RMW tag/generation");
        if (dut.native_req_ready) {
            native[found].admitted = true; native[found].tag = tag; ++total.native_req;
        }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            if (!pending[ch]) dut.phy_cmd_ready |= 1u<<ch;
            if (!pending[ch] || !pending[ch]->due || pending[ch]->due > cycles) continue;
            const auto& s = native_plan[pending[ch]->step];
            dut.phy_cpl_valid |= 1u<<ch;
            dut.phy_cpl_token[ch] = pending[ch]->tag;
            // All genuine media tokens succeed; Uer is diagnosed by SECDED
            // from stored two-bit corruption, not injected PHY cpl_error.
            pack<72>(dut.phy_cpl_rcode[ch],s.write ? Code{} : pending[ch]->code);
        }
    }
    void observe_phy() {
        if (held(Aw)) {
            check(!native[Aw].returned && !dut.rsp_valid && memory(a) != systematic(initial(a)),
                  "paused real repair escaped actual clean PHY WRITE ACK");
            ++total.repair_hold;
        }
        if (held(Dw)) {
            check(!native[Dw].returned && !dut.rsp_valid && memory(d) != systematic(initial(d)),
                  "STOP skipped an already issued repair and actual WRITE ACK");
            if (stop_latched) ++total.stop_repair_hold;
        }
        if (held(Uer) && stop_latched) {
            check(!native[Uer].returned && !dut.rsp_valid && progress.completed == 1,
                  "stop consumed a persisted ECC failure before the actual matched PHY and native results");
            ++total.ue_priority_hold;
        }
        for (unsigned ch = 0; ch < 2; ++ch) {
            if (bit(dut.phy_cpl_valid & dut.phy_cpl_ready,ch)) {
                check(pending[ch] && dut.phy_cpl_token[ch] == pending[ch]->tag,"actual PHY completion changed accepted token/lane");
                const unsigned i = pending[ch]->step;
                const auto& s = native_plan[i];
                check(native[i].issued && !native[i].acknowledged && !bit(dut.phy_cpl_error,ch),
                      "physical completion duplicated or changed the clean PHY status");
                native[i].acknowledged = true;
                if (s.write) {
                    // Subsequent memory state is the actual transmitted
                    // codeword, stored only on real matched successful ACK.
                    memory(guard_plan[s.owner].beat) = pending[ch]->code;
                    ++total.commits;
                }
                pending[ch].reset();
                ++total.phy_returns; total.phy_error += unsigned(bit(dut.phy_cpl_error,ch));
            }
            if (!bit(dut.phy_cmd_valid,ch)) continue;
            const unsigned op = dut.phy_cmd_op[ch], bank = dut.phy_cmd_bank[ch], row = dut.phy_cmd_row[ch];
            if (op == 0 || op == 1 || op == 4) {
                if (bit(dut.phy_cmd_ready,ch)) {
                    auto& open = opened[ch][bank];
                    if (op == 0) { check(!open,"ACT over real open row"); open = row; }
                    else if (op == 1) { check(open.has_value(),"PRE with no real row"); open.reset(); }
                    else check(!open,"REF with an open row");
                }
                continue;
            }
            const bool write = op == 3;
            const unsigned beat = ((row*8+bank)*64+dut.phy_cmd_col[ch])*2+ch;
            unsigned found = Steps;
            for (unsigned i = 0; i < Steps; ++i)
                if (native[i].admitted && !native[i].issued && native_plan[i].write == write &&
                    guard_plan[native_plan[i].owner].beat == beat) {
                    check(found == Steps,"physical CAS matched multiple expected native requests");
                    found = i;
                }
            check((op == 2 || op == 3) && found < Steps && opened[ch][bank] == row,
                  "actual unowned media CAS or wrong physical bank/row");
            Code code = memory(beat);
            auto expected = systematic(initial(beat));
            if (write) {
                code = unpack<72>(dut.phy_cmd_wcode[ch]);
                check(code == expected,"actual whole repair WRITE did not transmit pristine SECDED form");
            } else {
                if (found == Ar) invert(expected,bad_bit_a);
                if (found == Dr) invert(expected,bad_bit_d);
                if (found == Uer) { invert(expected,ue_bit_0); invert(expected,ue_bit_1); }
                check(code == expected,"actual physical read did not consume originally persisted exact code/fault");
            }
            if (bit(dut.phy_cmd_ready,ch)) {
                check(!pending[ch],"one modeled PHY lane replaced its actual pending token");
                pending[ch] = Token{found,dut.phy_cmd_token[ch],write || found == Uer ? 0u : cycles+4+ch,code};
                native[found].issued = true;
                ++total.lanes[ch];
                if (write) ++total.phy_writes; else ++total.phy_reads;
            }
        }
    }
    void tick() {
        check(cycles < cap,"native scrub patrol watchdog expired");
        dut.clk = 0; drive_phy(); dut.eval();
        check(!dut.control_fault && !dut.protocol_fault && !dut.guard_protocol_fault && !dut.axi_protocol_fault &&
              !dut.phy_protocol_fault && !dut.refresh_overdue && !dut.bvalid,
              "ordinary patrol/configure/P34 error or normal peer raised unrelated fault");
        const bool run_hs = dut.run_valid && dut.run_ready;
        const bool ctrl_hs = dut.ctrl_valid && dut.ctrl_ready;
        const bool permit_hs = dut.permit_fire, revoke_hs = dut.revoke_fire, cmd_hs = dut.cmd_fire;
        const bool result_hs = dut.rsp_valid && dut.rsp_ready;
        const bool ar_hs = dut.arvalid && dut.arready;
        observe_axi(); observe_guard(); observe_control(); observe_result();
        observe_native(); observe_phy();
        dut.clk = 1; dut.eval(); ++cycles;
        if (ar_hs) dut.arvalid = 0;
        if (permit_hs) live_permit = true;
        if (revoke_hs || cmd_hs) live_permit = false;
        if (ctrl_hs) {
            if (*ctrl_sent == PAUSE) { pause_latched = true; ++total.pauses; }
            if (*ctrl_sent == RESUME) { pause_latched = false; ++total.resumes; }
            if (*ctrl_sent == STOP) { stop_latched = true; ++total.stops; }
            ctrl_sent.reset(); dut.ctrl_valid = 0;
        }
        if (result_hs) active.reset();
        if (run_hs) {
            check(queued && !active && !result_hs,"run refilled before actual older receipt consumption");
            active = queued; queued.reset(); dut.run_valid = 0;
            pause_latched = stop_latched = false;
            progress = {}; progress.span_next = runs[*active].start;
            accepted_cycle = cycles; ++total.runs;
        }
    }
    void totals() {
        for (const auto& s : native) check(s.returned,"an actual native result was not consumed");
        for (const auto& g : guard) check(g.returned,"an actual guard result was not consumed");
        check(!active && !queued && !ctrl_sent && !wanted && !live_permit && !pending[0] && !pending[1],
              "work remained live after genuine run/command/permit closure");
        check(total.runs == 6 && total.results == 6 && total.done == 1 && total.stopped == 1 &&
              total.time == 1 && total.attempt == 1 && total.media == 1 && total.invalid == 1 && total.result_hold >= 33 &&
              total.pauses == 1 && total.resumes == 1 && total.stops == 2 &&
              total.permit == 7 && total.revoke == 1 && total.cmd == 6 && total.port_result == 6,
              "typed true permit, six bounded run outcomes or genuine control work changed");
        check(total.pause_after_pay >= 4 && total.residual_gap >= 3 && total.busy_yield >= 8 &&
              total.repair_hold >= 8 && total.stop_repair_hold >= 10 && total.ue_priority_hold >= 6 &&
              total.peer_before_ack == 1 && total.ar == 1 && total.r == 1 && total.r_hold >= 5,
              "actual pause/defer, ACK/STOP/late ECC priority, independent peer or held targets were not exercised");
        check(total.guard_req == std::array<unsigned,2>{6,1} && total.guard_rsp == total.guard_req &&
              total.native_req == 9 && total.native_rsp == 9 && total.native_correct == 2 && total.native_error == 1 &&
              total.phy_reads == 7 && total.phy_writes == 2 && total.phy_returns == 9 && !total.phy_error &&
              total.commits == 2 && total.lanes == std::array<unsigned,2>{6,3},
              "measured true guard/native/PHY count changed or media failure retried or repaired erroneously");
    }
};
} // namespace

int main(int argc,char** argv) {
    Verilated::commandArgs(argc,argv);
    try {
        Bench bench;
        bench.run();
        bench.print();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_hbm3e_guarded_scrub_patrol: " << e.what() << '\n';
        return 1;
    }
}
