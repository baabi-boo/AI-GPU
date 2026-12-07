// SPDX-License-Identifier: Apache-2.0
#include "Vtb_hbm3e_guarded_scrub_port_top.h"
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
constexpr unsigned cap = 4096, ports = 4;
constexpr unsigned CLEAN = 0, REPAIRED = 1, BAD_ADDR = 2, BAD_PERMIT = 3, MEDIA_ERROR = 4;
constexpr unsigned A = 0, B = 1, C = 2, D = 3;
constexpr unsigned SCRUB = 2;
constexpr std::array<unsigned,4> beats{0x1448eca,0x1448ecb,0x1448ecd,0x1448ece};
constexpr unsigned byte_addr(unsigned i) { return beats[i]*64; }
constexpr std::array<const char*,4> codewords{
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c072e650e6f81d3a570cf226e174193e53794",
    "53df1bf8a8611a539793d11efbae6720d923da52017eb46d26dfaf13d404e1ba732ce5bb"
    "515507648079326bc712570ae7867f387153d3580dea8c453e77df13da106d924b04fd6b",
    "d4663218fb85509bcc1dec3d03d19b663178d761280ee7b17c07241ce73319fd87521d50"
    "5e6c3e84d39d68b3fc1462290fe9b37e09285fe7349aff89549f5497ed3f85d59f6a3580",
    "4ce16a927483d2a1e20f60678f6ebdcc1bd647ee640c68b7c695ca8d6d618962b1c08f3e"
    "44eb7e865cabfa8932046a7b8356a5f483a644687880509feebd9a0de7751d4a99e8b70e"
};
constexpr bool bit(std::uint64_t bits, unsigned i) { return (bits >> i)&1u; }
constexpr Beat original(unsigned i) {
    Beat out{};
    for (unsigned b = 0; b < out.size(); ++b)
        out[b] = Byte(i == A ? 0x31u+73u*b : i == B ? 0xfau-29u*b :
                      i == C ? 0x6bu+43u*b : 0x19u+61u*b);
    return out;
}

enum GuardId { GRepair, GContend, GFailure, GSame, GPeer, Guards };
enum StepId { ARead, AWrite, CRead, DRead, DWrite, SameRead, PeerRead, Steps };
struct GuardSpec {
    unsigned port, image, tag, op, terminal;
    bool corrected, error;
};
constexpr std::array<GuardSpec,Guards> guards{{
    {0,A,0,SCRUB,AWrite,true,false},
    {1,C,0,SCRUB,CRead,false,false},
    {0,D,1,SCRUB,DWrite,false,true},
    {2,A,0,0,SameRead,false,false},
    {3,B,0,0,PeerRead,false,false},
}};
struct Step { GuardId id; bool write, corrected, error; };
constexpr std::array<Step,Steps> spec{{
    {GRepair,false,true,false}, {GRepair,true,false,false}, {GContend,false,false,false},
    {GFailure,false,true,false}, {GFailure,true,false,true}, {GSame,false,false,false}, {GPeer,false,false,false}
}};
enum JobId { WrongTicket, WrongBeat, Unaligned, Repair, Contend, Replay, Failure, Jobs };
struct Job {
    unsigned client, ticket, tag, addr, status;
    GuardId guard;
};
constexpr std::array<Job,Jobs> jobs{{
    {0,0x12,0x41,byte_addr(A),BAD_PERMIT,Guards},
    {0,0x11,0x42,byte_addr(B),BAD_PERMIT,Guards},
    {0,0x11,0x43,byte_addr(A)+8,BAD_ADDR,Guards},
    {0,0x11,0x44,byte_addr(A),REPAIRED,GRepair},
    {1,0x74,0x62,byte_addr(C),CLEAN,GContend},
    {0,0x11,0x45,byte_addr(A),BAD_PERMIT,Guards},
    {0,0x23,0x7a,byte_addr(D),MEDIA_ERROR,GFailure},
}};
constexpr std::array<unsigned,2> ar_ids{0xe4,0x9b};
enum PermitId { ToA, ToC, ToD, Permits };
struct Permit { unsigned client, ticket, beat; };
constexpr std::array<Permit,Permits> permits{{
    {0,0x11,beats[A]},{1,0x74,beats[C]},{0,0x23,beats[D]}
}};
unsigned nibble(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
    throw std::runtime_error("invalid literal codeword");
}

Code code_from_hex(const char* hex) {
    Code out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = static_cast<Byte>((nibble(hex[2*i]) << 4) | nibble(hex[2*i+1]));
    if (hex[2*out.size()] != '\0')
        throw std::runtime_error("extra media code bytes");
    return out;
}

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

struct Flight {
    bool guard = false, paid = false;
};
struct Native {
    bool admitted = false, issued = false, acknowledged = false, returned = false;
    unsigned tag = 0;
};
struct Token { unsigned step, tag, due; Code code; };
struct Counts {
    unsigned permits = 0, commands = 0, results = 0, repaired = 0, clean = 0;
    unsigned bad_addr = 0, bad_permit = 0, media_error = 0, result_hold = 0, guard_result_hold = 0;
    unsigned contender_pending = 0, contender_done_hold = 0, same_pending = 0, same_native_while_held = 0;
    unsigned peer_while_held = 0, same_axi_while_held = 0, repair_ack_hold = 0, fail_ack_hold = 0;
    unsigned axi_ar = 0, axi_r = 0, axi_hold = 0, native_req = 0, native_rsp = 0, native_corrected = 0;
    unsigned phy_rd = 0, phy_wr = 0, phy_rsp = 0, phy_error = 0, model_commit = 0;
    std::array<unsigned,ports> guard_req{}, guard_rsp{};
    std::array<unsigned,2> lane{};
};

class Bench {
public:
    Bench() {
        for (unsigned i = 0; i < refs.size(); ++i) backing[i] = refs[i] = code_from_hex(codewords[i]);
        // Persist two SECDED data-bit corruptions in distinct modeled beats.
        // Hamming position3 is the first data bit of its 72-bit word.
        backing[A][0] ^= 0x04;
        backing[D][54] ^= 0x04;
        check(backing[A] != refs[A] && backing[D] != refs[D] && byte_addr(A) == 0x5123b280u &&
              byte_addr(B) == 0x5123b2c0u && byte_addr(C) == 0x5123b340u && byte_addr(D) == 0x5123b380u,
              "independent physical address/single-bit seed changed");
        dut.clk = 0; dut.reset = 1;
        dut.permit_valid = dut.permit_enable = dut.cmd_valid = dut.rsp_ready = dut.arvalid = dut.rready = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned i = 0; i < 2; ++i) {
            dut.permit_ticket[i] = dut.permit_beat[i] = dut.cmd_ticket[i] = dut.cmd_tag[i] = dut.cmd_addr[i] = 0;
            dut.araddr[i] = dut.arid[i] = dut.phy_cpl_token[i] = 0;
            pack<72>(dut.phy_cpl_rcode[i],Code{});
        }
        for (unsigned i = 0; i < 4; ++i) { dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval(); }
        dut.clk = 0; dut.reset = 0; dut.eval();
    }

    void run() {
        install(ToA);
        begin(WrongTicket); take(WrongTicket,3);
        begin(WrongBeat); take(WrongBeat,3);
        begin(Unaligned); take(Unaligned,3);
        check(allowed[0] == ToA && bit(dut.permit_live,0),"wrong ticket/address silently spent real permit");

        begin(Repair);
        wait([&]{ return holding(AWrite); },"positive corrected scrub did not issue genuine repair-WRITE CAS");
        install(ToC); begin(Contend);
        queue_read(0);
        wait([&]{ return flights[GSame].guard && bit(dut.guard_req_valid,1); },
             "ordinary same-beat and competing real authorized scrub did not arrive");
        queue_read(1);
        take_read(1,5);
        check(holding(AWrite) && !native[SameRead].admitted && !native[AWrite].returned,
              "independent different-beat AXI R did not complete while real repair ACK held");
        ++total.peer_while_held;
        hold(14);
        pending[0]->due = cycles+2;

        wait([&]{ return bit(dut.rsp_valid,0) && bit(dut.guard_rsp_valid,0); },
             "clean exact native repair ACK did not expose real guard and scrub receipt");
        take_read(0,6);
        check(native[AWrite].returned && !flights[GRepair].paid && bit(dut.rsp_valid,0) &&
              bit(dut.guard_rsp_valid,0) && bit(dut.guard_req_valid,1) && !flights[GContend].guard &&
              backing[A] == refs[A],
              "same-beat clean AXI read did not finish during genuine DONE hold or second scrub bypassed capacity");
        ++total.same_axi_while_held;
        take(Repair,8);
        wait([&]{ return flights[GContend].guard; },"real waiting authorized contender did not enter freed SCRUB capacity");
        take(Contend,5);

        begin(Replay); take(Replay,3);
        install(ToD); begin(Failure);
        wait([&]{ return holding(DWrite); },"fresh permitted error case did not issue real final repair-WRITE CAS");
        hold(10);
        check(holding(DWrite) && !dut.rsp_valid && !native[DWrite].acknowledged,
              "matched repair WRITE error was bypassed by an early outcome");
        pending[0]->due = cycles+2;
        take(Failure,6);
        hold(4);
        verify_totals();
    }
    void print() const {
        std::cout << "PASS hbm3e_guarded_scrub_port checks=" << checks << " cycles=" << cycles
                  << " permits=" << total.permits << " commands=" << total.commands << " results=" << total.results
                  << " repaired=" << total.repaired << " clean=" << total.clean << " bad_addr=" << total.bad_addr
                  << " bad_permit=" << total.bad_permit << " media_error=" << total.media_error
                  << " result_hold=" << total.result_hold << " guard_result_hold=" << total.guard_result_hold
                  << " contender_pending=" << total.contender_pending << " contender_done_hold=" << total.contender_done_hold
                  << " same_pending=" << total.same_pending << " same_native_while_held=" << total.same_native_while_held
                  << " peer_while_held=" << total.peer_while_held << " same_axi_while_held=" << total.same_axi_while_held
                  << " repair_ack_hold=" << total.repair_ack_hold << " fail_ack_hold=" << total.fail_ack_hold
                  << " axi_ar=" << total.axi_ar << " axi_r=" << total.axi_r << " axi_hold=" << total.axi_hold;
        for (unsigned p = 0; p < ports; ++p)
            std::cout << " guard_req" << p << "=" << total.guard_req[p] << " guard_rsp" << p << "=" << total.guard_rsp[p];
        std::cout << " native_req=" << total.native_req << " native_rsp=" << total.native_rsp
                  << " native_corrected=" << total.native_corrected << " phy_reads=" << total.phy_rd
                  << " phy_writes=" << total.phy_wr << " phy_returns=" << total.phy_rsp
                  << " phy_errors=" << total.phy_error << " model_commit=" << total.model_commit
                  << " lane0=" << total.lane[0] << " lane1=" << total.lane[1] << '\n';
    }

private:
    Vtb_hbm3e_guarded_scrub_port_top dut;
    std::array<Code,4> refs{}, backing{};
    std::array<Flight,Guards> flights{};
    std::array<Native,Steps> native{};
    std::array<std::optional<Token>,2> pending{};
    std::array<std::array<std::optional<unsigned>,8>,2> opened{};
    std::array<std::optional<PermitId>,2> allowed{}, requesting_permit{};
    std::array<std::optional<JobId>,2> queued{}, active{};
    std::array<bool,2> peer_pending{}, peer_ar{};
    Counts total{};
    unsigned checks = 0, cycles = 0, request_hold = 0, guard_hold = 0, rsp_hold = 0, axi_hold = 0;
    void check(bool predicate,const char* why) {
        ++checks;
        if (!predicate) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)+
            " / result, native, PHY "+std::to_string(total.results)+"/"+
            std::to_string(total.native_rsp)+"/"+std::to_string(total.phy_rsp));
    }
    template<class Predicate> void wait(Predicate p,const char* why) {
        for (unsigned i = 0; i < 900 && !p(); ++i) tick();
        check(p(),why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool holding(unsigned s) const {
        const unsigned ch = beats[guards[spec[s].id].image]&1u;
        return pending[ch] && pending[ch]->step == s && !pending[ch]->due;
    }
    void install(PermitId i) {
        const auto& p = permits[i];
        check(!requesting_permit[p.client] && !active[p.client] && !queued[p.client],"new trusted permit replaced a live operation");
        requesting_permit[p.client] = i;
        dut.permit_ticket[p.client] = p.ticket; dut.permit_beat[p.client] = p.beat;
        dut.permit_enable |= 1u<<p.client; dut.permit_valid |= 1u<<p.client;
        wait([&]{ return allowed[p.client] == i; },"actual trusted permit not installed");
    }
    void begin(JobId i) {
        const auto& j = jobs[i];
        check(!queued[j.client] && !active[j.client],"command overlapped an actual local owner");
        queued[j.client] = i;
        dut.cmd_ticket[j.client] = j.ticket; dut.cmd_tag[j.client] = j.tag; dut.cmd_addr[j.client] = j.addr;
        dut.cmd_valid |= 1u<<j.client;
        wait([&]{ return active[j.client] == i; },"genuine scrub command did not admit");
    }
    void take(JobId i,unsigned stall) {
        const auto& j = jobs[i];
        wait([&]{ return bit(dut.rsp_valid,j.client); },"scrub typed response not offered");
        hold(stall);
        dut.rsp_ready |= 1u<<j.client; tick(); dut.rsp_ready &= ~(1u<<j.client);
        check(!active[j.client],"scrub typed response didn't consume one real owner");
    }
    void queue_read(unsigned peer) {
        check(!peer_pending[peer] && !peer_ar[peer],"new whole 64-byte peer read replaced live owner");
        peer_pending[peer] = true;
        dut.araddr[peer] = byte_addr(peer ? B : A); dut.arid[peer] = ar_ids[peer]; dut.arvalid |= 1u<<peer;
        wait([&]{ return peer_ar[peer]; },"actual full-beat AXI AR not accepted");
    }
    void take_read(unsigned peer,unsigned stall) {
        wait([&]{ return bit(dut.rvalid,peer); },"actual whole-beat AXI peer data not offered");
        hold(stall);
        dut.rready |= 1u<<peer; tick(); dut.rready &= ~(1u<<peer);
        check(!peer_pending[peer],"actual peer AXI result was not accepted");
    }

    void observe_input(unsigned permit_hs,unsigned cmd_hs,unsigned ar_hs) {
        for (unsigned c = 0; c < 2; ++c) {
            check(bit(dut.permit_live,c) == allowed[c].has_value(),
                  "single-use permit was not retained/consumed exactly on the qualified accepted command");
            if (bit(dut.permit_valid,c)) {
                check(requesting_permit[c].has_value(),"unowned trusted permit offer");
                const auto& p = permits[*requesting_permit[c]];
                check(bit(dut.permit_enable,c) && dut.permit_ticket[c] == p.ticket && dut.permit_beat[c] == p.beat,
                      "actual authorized permit changed address or ticket");
            }
            if (bit(permit_hs,c)) check(!bit(cmd_hs,c) && !active[c],"permit replaced genuine owned debt");
            if (bit(dut.cmd_valid,c)) {
                check(queued[c].has_value(),"unowned offered scrub command");
                const auto& j = jobs[*queued[c]];
                check(dut.cmd_addr[c] == j.addr && dut.cmd_tag[c] == j.tag && dut.cmd_ticket[c] == j.ticket,
                      "real offered scrub intent changed captured byte address/ticket/tag");
            }
            if (bit(cmd_hs,c)) {
                check(!active[c] && queued[c].has_value(),"genuine busy intake/owner was overwritten");
                const auto& j = jobs[*queued[c]];
                const bool addr_ok = (j.addr&63u) == 0 && std::uint64_t(j.addr)+64 <= 0x80000000ULL;
                const bool permit_ok = allowed[c] && permits[*allowed[c]].ticket == j.ticket &&
                                       permits[*allowed[c]].beat == j.addr/64;
                if (!addr_ok) check(j.guard == Guards && j.status == BAD_ADDR,"bad legal-geometry oracle");
                else if (!permit_ok) check(j.guard == Guards && j.status == BAD_PERMIT,"missing actual permit oracle");
                else check(j.guard < Guards,"valid matching permit should produce one actual guarded operation");
            }
            if (bit(ar_hs,c)) {
                check(peer_pending[c] && !peer_ar[c] && dut.arid[c] == ar_ids[c] &&
                      dut.araddr[c] == byte_addr(c ? B : A),"actual aligned full-beat AXI command changed");
                peer_ar[c] = true; ++total.axi_ar;
            }
        }
    }
    void compare_guard(const GuardSpec& g,unsigned port) {
        check(dut.guard_req_op[port] == g.op && dut.guard_req_beat[port] == beats[g.image] &&
              dut.guard_req_tag[port] == g.tag && !dut.guard_req_strobe[port] &&
              unpack<64>(dut.guard_req_data[port]) == Beat{},
              "actual raw authorized operation tag/beat/op or canonical no-WDATA changed");
    }
    void observe_guard() {
        check(!(request_hold & ~dut.guard_req_valid) && !(guard_hold & ~dut.guard_rsp_valid),
              "held real guard request/terminal withdrew");
        request_hold = dut.guard_req_valid & ~dut.guard_req_ready;
        guard_hold = dut.guard_rsp_valid & ~dut.guard_rsp_ready;
        if (flights[GRepair].guard && !flights[GRepair].paid && bit(dut.guard_req_valid,1)) {
            check(!bit(dut.guard_req_ready,1),
                  "competing actual SCRUB admitted while original raw slot remained allocated");
            ++total.contender_pending;
            if (bit(dut.guard_rsp_valid,0)) {
                check(native[AWrite].returned && bit(dut.rsp_valid,0) &&
                      bit(dut.guard_rsp_ready,0) == bit(dut.rsp_ready,0),
                      "actual original SCRUB terminal lost native or caller ownership");
                // On the acceptance edge VALID is still real and the old
                // slot is still allocated. Count only earlier stalled cycles.
                if (!bit(dut.guard_rsp_ready,0)) ++total.contender_done_hold;
            }
        }
        for (unsigned p = 0; p < ports; ++p) {
            if (bit(dut.guard_req_valid,p)) {
                unsigned gid = Guards;
                if (p < 2) {
                    check(active[p].has_value(),"unowned scrub presented actual raw guard VALID");
                    gid = jobs[*active[p]].guard;
                    check(gid < Guards,"invalid ticket/address or consumed permit presented actual guard VALID");
                } else {
                    const unsigned peer = p-2;
                    check(peer_pending[peer] && peer_ar[peer],"unowned full AXI peer guard request");
                    gid = peer ? GPeer : GSame;
                }
                const auto& g = guards[gid];
                check(!flights[gid].guard && g.port == p,"duplicate actual guard use or changed requester");
                compare_guard(g,p);
                if (bit(dut.guard_req_ready,p)) {
                    if (gid == GContend)
                        check(flights[GRepair].paid,"second real scrub admitted before original raw response transfer");
                    flights[gid].guard = true; ++total.guard_req[p];
                }
            }
            if (bit(dut.guard_rsp_valid,p)) {
                unsigned gid = Guards;
                for (unsigned i = 0; i < Guards; ++i)
                    if (guards[i].port == p && flights[i].guard && !flights[i].paid) {
                        check(gid == Guards,"actual raw guard result had multiple alleged owners");
                        gid = i;
                    }
                check(gid < Guards && native[guards[gid].terminal].returned,
                      "raw guard completion escaped its actual final native terminal");
                const auto& g = guards[gid];
                check(dut.guard_rsp_op[p] == g.op && dut.guard_rsp_tag[p] == g.tag &&
                      bit(dut.guard_rsp_error,p) == g.error && bit(dut.guard_rsp_corrected,p) == g.corrected &&
                      unpack<64>(dut.guard_rsp_data[p]) == (g.op == SCRUB ? Beat{} : original(g.image)),
                      "true guarded read/repair result changed exact identity, corrected/error or full decoded bytes");
                if (p < 2) {
                    check(bit(dut.rsp_valid,p) && bit(dut.guard_rsp_ready,p) == bit(dut.rsp_ready,p),
                          "genuine scrub terminal not directly owned by actual caller READY");
                    if (!bit(dut.guard_rsp_ready,p)) ++total.guard_result_hold;
                }
                if (bit(dut.guard_rsp_ready,p)) {
                    flights[gid].paid = true;
                    ++total.guard_rsp[p];
                }
            }
        }
    }
    void observe_result(unsigned rsp_hs,unsigned r_hs) {
        check(!(rsp_hold & ~dut.rsp_valid) && !(axi_hold & ~dut.rvalid),"held user or AXI result withdrew");
        rsp_hold = dut.rsp_valid & ~dut.rsp_ready;
        axi_hold = dut.rvalid & ~dut.rready;
        for (unsigned c = 0; c < 2; ++c) {
            if (bit(dut.rsp_valid,c)) {
                check(active[c].has_value(),"unsolicited user scrub result");
                const auto& j = jobs[*active[c]];
                check(dut.rsp_status[c] == j.status && dut.rsp_ticket[c] == j.ticket &&
                      dut.rsp_tag[c] == j.tag && dut.rsp_addr[c] == j.addr,
                      "held scrub response changed original ticket/byte address/status/tag or leaked repair success");
                if (j.guard == Guards)
                    check(!bit(dut.guard_rsp_valid,c) && !bit(dut.guard_req_valid,c),
                          "local reject acquired physical guard debt");
                else check(native[guards[j.guard].terminal].returned && bit(dut.guard_rsp_valid,c),
                           "ordinary typed scrub result preceded true matching final native completion");
                if (bit(rsp_hs,c)) {
                    if (j.guard < Guards) check(flights[j.guard].paid,"caller accepted without paying actual guard");
                    ++total.results;
                    total.repaired += unsigned(j.status == REPAIRED);
                    total.clean += unsigned(j.status == CLEAN);
                    total.bad_addr += unsigned(j.status == BAD_ADDR);
                    total.bad_permit += unsigned(j.status == BAD_PERMIT);
                    total.media_error += unsigned(j.status == MEDIA_ERROR);
                } else ++total.result_hold;
            }
            if (bit(dut.rvalid,c)) {
                const unsigned image = c ? B : A;
                check(peer_pending[c] && peer_ar[c] && flights[c ? GPeer : GSame].paid &&
                      dut.rid[c] == ar_ids[c] && bit(dut.rlast,c) && dut.rresp[c] == 0 &&
                      unpack<64>(dut.rdata[c]) == original(image),
                      "real full-beat AXI peer did not return all exact stored data and ID/last");
                if (bit(r_hs,c)) ++total.axi_r;
                else ++total.axi_hold;
            }
        }
    }
    void observe_native() {
        if (dut.native_rsp_valid && dut.native_rsp_ready) {
            unsigned found = Steps;
            for (unsigned i = 0; i < Steps; ++i)
                if (native[i].admitted && !native[i].returned && native[i].tag == dut.native_rsp_tag) {
                    check(found == Steps,"duplicate outstanding native tag");
                    found = i;
                }
            check(found < Steps && native[found].acknowledged,"native result preceded matching actual modeled PHY completion");
            const auto& s = spec[found];
            const auto& g = guards[s.id];
            check(bool(dut.native_rsp_write) == s.write && bool(dut.native_rsp_error) == s.error &&
                  bool(dut.native_rsp_corrected) == s.corrected &&
                  unpack<64>(dut.native_rsp_data) == (s.write ? Beat{} : original(g.image)),
                  "native result changed genuine error/correction/decoded data or channel identity");
            native[found].returned = true;
            ++total.native_rsp; total.native_corrected += unsigned(s.corrected);
        }
        if (!dut.native_req_valid) return;
        const bool write = dut.native_req_write;
        const unsigned tag = dut.native_req_tag, beat = dut.native_req_beat;
        if (!write && beat == beats[A] && native[ARead].returned && flights[GSame].guard)
            check(native[AWrite].returned,"same-beat native READ VALID bypassed true final repair-WRITE return");
        unsigned found = Steps;
        for (unsigned i = 0; i < Steps; ++i) {
            const auto& s = spec[i];
            const auto& g = guards[s.id];
            if (!native[i].admitted && flights[s.id].guard && s.write == write && beats[g.image] == beat &&
                (!write || (i > 0 && native[i-1].returned))) {
                check(found == Steps,"native scrub/peer offer matched multiple true guard debts");
                found = i;
            }
            check(!native[i].admitted || native[i].returned || native[i].tag != tag,
                  "native offer reused a live tag");
        }
        check(found < Steps,"unowned native request or autonomous extra scrub retry");
        const auto& s = spec[found];
        const auto& g = guards[s.id];
        check(unpack<64>(dut.native_req_data) == (s.write ? original(g.image) : Beat{}),
              "true repaired native WRITE payload is not the independently decoded complete beat");
        if (write) check(tag == (native[found-1].tag^8u),"READ to repair WRITE lost actual native slot/generation");
        if (dut.native_req_ready) {
            native[found].admitted = true; native[found].tag = tag;
            ++total.native_req;
            if (found == SameRead) {
                check(native[AWrite].returned && !flights[GRepair].paid && bit(dut.guard_rsp_valid,0) &&
                      !bit(dut.rsp_ready,0),"same-beat ordinary traffic did not independently pass a still-held scrub DONE");
                ++total.same_native_while_held;
            }
        }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < 2; ++c) {
            if (!pending[c]) dut.phy_cmd_ready |= 1u<<c;
            if (!pending[c] || !pending[c]->due || pending[c]->due > cycles) continue;
            const auto& s = spec[pending[c]->step];
            dut.phy_cpl_valid |= 1u<<c;
            if (s.error) dut.phy_cpl_error |= 1u<<c;
            dut.phy_cpl_token[c] = pending[c]->tag;
            pack<72>(dut.phy_cpl_rcode[c],s.write ? Code{} : pending[c]->code);
        }
    }
    void observe_phy() {
        if (holding(AWrite)) {
            check(!bit(dut.rsp_valid,0) && !native[AWrite].returned && backing[A] != refs[A],
                  "true scrub success or persisted repair escaped actual PHY WRITE ACK");
            ++total.repair_ack_hold;
            total.same_pending += unsigned(flights[GSame].guard && !native[SameRead].admitted);
        }
        if (holding(DWrite)) {
            check(!bit(dut.rsp_valid,0) && !native[DWrite].returned,
                  "failing repair published typed results before actual matched WRITE ACK/error");
            ++total.fail_ack_hold;
        }
        for (unsigned c = 0; c < 2; ++c) {
            if (bit(dut.phy_cpl_valid&dut.phy_cpl_ready,c)) {
                check(pending[c] && dut.phy_cpl_token[c] == pending[c]->tag,
                      "matching real modeled PHY ACK lost channel/token debt");
                const unsigned i = pending[c]->step;
                const auto& s = spec[i];
                const auto& g = guards[s.id];
                check(native[i].issued && !native[i].acknowledged && bit(dut.phy_cpl_error,c) == s.error,
                      "true PHY ACK duplicated or changed real accepted media error");
                native[i].acknowledged = true;
                if (s.write && !s.error) {
                    // Store precisely the transmitted codeword on the real
                    // matching successful ACK, not fixture data or guessed correction.
                    backing[g.image] = pending[c]->code;
                    ++total.model_commit;
                }
                // Failure is a modeled decline to commit, not physical rollback.
                ++total.phy_rsp; total.phy_error += unsigned(s.error);
                pending[c].reset();
            }
            if (!bit(dut.phy_cmd_valid,c)) continue;
            const unsigned op = dut.phy_cmd_op[c], bank = dut.phy_cmd_bank[c], row = dut.phy_cmd_row[c];
            if (op == 0 || op == 1 || op == 4) {
                if (bit(dut.phy_cmd_ready,c)) {
                    auto& open = opened[c][bank];
                    if (op == 0) { check(!open,"ACT over actual open row"); open = row; }
                    else if (op == 1) { check(open.has_value(),"PRE without activation"); open.reset(); }
                    else check(!open,"REF over actual open row");
                }
                continue;
            }
            const bool write = op == 3;
            const unsigned beat = ((row*8+bank)*64+dut.phy_cmd_col[c])*2+c;
            unsigned found = Steps;
            for (unsigned i = 0; i < Steps; ++i)
                if (native[i].admitted && !native[i].issued && spec[i].write == write &&
                    beats[guards[spec[i].id].image] == beat) {
                    check(found == Steps,"real CAS matched multiple native debts");
                    found = i;
                }
            check((op == 2 || op == 3) && found < Steps && opened[c][bank] == row,
                  "unowned real PHY CAS or inactive row");
            const auto& s = spec[found];
            const auto& g = guards[s.id];
            Code data = backing[g.image];
            if (write) {
                data = unpack<72>(dut.phy_cmd_wcode[c]);
                check(data == refs[g.image],"actual transmitted 576-bit scrub repair is not the pristine SECDED codeword");
            } else if (found == ARead || found == DRead) {
                check(data != refs[g.image],"repair input was not genuinely persistently corrupted at modeled PHY");
            } else {
                check(data == refs[g.image],"ordinary peer or clean scrub readback differed from real backing");
            }
            if (bit(dut.phy_cmd_ready,c)) {
                check(!pending[c],"actual modeled PHY lane replaced held token");
                pending[c] = Token{found,dut.phy_cmd_token[c],write ? 0u : cycles+4+c,data};
                native[found].issued = true;
                ++total.lane[c];
                if (write) ++total.phy_wr; else ++total.phy_rd;
            }
        }
    }
    void tick() {
        check(cycles < cap,"fixed scrub permit watchdog expired");
        dut.clk = 0; drive_phy(); dut.eval();
        check(!dut.scrub_protocol_fault && !dut.guard_protocol_fault && !dut.axi_protocol_fault &&
              !dut.phy_protocol_fault && !dut.refresh_overdue && !dut.bvalid,
              "ordinary trusted permit input or genuine modeled media error raised unrelated faults");
        const unsigned p = dut.permit_valid&dut.permit_ready, cmd = dut.cmd_valid&dut.cmd_ready;
        const unsigned ar = dut.arvalid&dut.arready, rsp = dut.rsp_valid&dut.rsp_ready, r = dut.rvalid&dut.rready;
        observe_input(p,cmd,ar);
        observe_guard(); observe_result(rsp,r);
        observe_native(); observe_phy();
        dut.clk = 1; dut.eval(); ++cycles;
        dut.permit_valid &= ~p; dut.cmd_valid &= ~cmd; dut.arvalid &= ~ar;
        for (unsigned c = 0; c < 2; ++c) {
            if (bit(p,c)) {
                allowed[c] = requesting_permit[c]; requesting_permit[c].reset();
                ++total.permits;
            }
            if (bit(cmd,c)) {
                active[c] = queued[c]; queued[c].reset();
                if (jobs[*active[c]].guard < Guards) allowed[c].reset();
                ++total.commands;
            }
            if (bit(rsp,c)) active[c].reset();
            if (bit(r,c)) peer_pending[c] = false;
        }
    }
    void verify_totals() {
        for (unsigned p = 0; p < Guards; ++p) check(flights[p].paid,"actual guard debt did not drain");
        for (unsigned s = 0; s < Steps; ++s) check(native[s].returned,"actual native/PHY debt did not drain");
        check(!active[0] && !active[1] && !queued[0] && !queued[1] && !pending[0] && !pending[1] &&
              !peer_pending[0] && !peer_pending[1] && !dut.permit_live && !dut.guard_rsp_valid,
              "permit and actual data/receipt ownership not fully retired");
        check(total.permits == 3 && total.commands == 7 && total.results == 7 &&
              total.repaired == 1 && total.clean == 1 && total.bad_addr == 1 && total.bad_permit == 3 &&
              total.media_error == 1 && total.result_hold >= 31,
              "typed single-use/invalid/clean/failure command counts changed");
        check(total.contender_done_hold >= 8 && total.contender_pending >= 14 && total.guard_result_hold >= 8 &&
              total.same_pending >= 14 && total.same_native_while_held == 1 && total.same_axi_while_held == 1 &&
              total.peer_while_held == 1 && total.repair_ack_hold >= 14 && total.fail_ack_hold >= 10,
              "concurrent real SCRUB capacity, same-beat native fence or independent other-beat proof missing");
        check(total.guard_req == std::array<unsigned,ports>{2,1,1,1} && total.guard_rsp == total.guard_req &&
              total.native_req == 7 && total.native_rsp == 7 && total.native_corrected == 2 &&
              total.phy_rd == 5 && total.phy_wr == 2 && total.phy_rsp == 7 &&
              total.phy_error == 1 && total.model_commit == 1 && total.lane == std::array<unsigned,2>{5,2} &&
              total.axi_ar == 2 && total.axi_r == 2,
              "real guard/AXI/native/PHY fixture workload changed or emitted unpermitted repair");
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
        std::cerr << "test_hbm3e_guarded_scrub_port: " << e.what() << '\n';
        return 1;
    }
}
