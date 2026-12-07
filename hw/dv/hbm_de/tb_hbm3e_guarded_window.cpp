// SPDX-License-Identifier: Apache-2.0
#include "Vtb_hbm3e_guarded_window_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Addr = std::uint64_t;
using Word = std::uint32_t;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
constexpr unsigned OKAY = 0, SLVERR = 2, INCR = 1, RD = 2, WR = 3;
constexpr unsigned clients = 2, lanes = 2, cap = 4096;
constexpr unsigned A = 0, B = 1, High = 2;
constexpr unsigned INSTALLED = 0, REVOKED = 1, BAD_WINDOW = 2;
constexpr unsigned PASS = 0, CLOSED = 1, OUTSIDE = 2, PERMISSION = 3;
constexpr uint32_t a_begin = 0x5123b240u, a_end = 0x5123b2c0u;
constexpr uint32_t b_begin = a_end, b_end = 0x5123b300u;
constexpr uint32_t h_begin = 0x7fffffc0u, h_end = 0x80000000u;
constexpr Addr addr_a = 0x5123b2b8ULL, addr_b = 0x5123b2c0ULL, addr_high = 0x7ffffff8ULL;
constexpr std::array<unsigned,3> beats{0x1448eca,0x1448ecb,0x1ffffff};
constexpr std::array<Byte,8> patch_a{0xde,0x27,0xb4,0x19,0x5a,0xc8,0xe3,0x6f};
constexpr std::array<Byte,8> patch_b{0x58,0xed,0x2c,0x61,0x9a,0xbe,0x03,0x7f};
// Independent extended Hamming placement: three initial codewords and
// the exact merged payload that must be physically accepted for A.
constexpr std::array<const char*,4> codewords{
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c072e650e6f81d3a570cf226e174193e53794",
    "53df1bf8a8611a539793d11efbae6720d923da52017eb46d26dfaf13d404e1ba732ce5bb"
    "515507648079326bc712570ae7867f387153d3580dea8c453e77df13da106d924b04fd6b",
    "d4663218fb85509bcc1dec3d03d19b663178d761280ee7b17c07241ce73319fd87521d50"
    "5e6c3e84d39d68b3fc1462290fe9b37e09285fe7349aff89549f5497ed3f85d59f6a3580",
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c072e650e6f81d3a570782d8e164113f2f7b7"
};

constexpr bool bit(uint64_t bits, unsigned i) { return (bits >> i)&1u; }
constexpr Beat original(unsigned image) {
    Beat bytes{};
    for (unsigned i = 0; i < bytes.size(); ++i)
        bytes[i] = Byte(image == A ? 0x31u+73u*i : image == B ? 0xfau-29u*i : 0x6bu+43u*i);
    return bytes;
}
enum ConfigId { InstallA, InstallB, RevokeA, RegrantA, GrantHigh, AboveEnd, RestoreHigh, WrapEnd, Configs };
struct Config {
    unsigned requester, tag, result;
    uint32_t base, end;
    bool enabled, rd, wr;
};
constexpr std::array<Config,Configs> configs{{
    {A,0x31,INSTALLED,a_begin,a_end,true,true,true},
    {B,0x41,INSTALLED,b_begin,b_end,true,true,false},
    {A,0x32,REVOKED,  0xf1230021u,0x00001235u,false,true,true},
    {A,0x33,INSTALLED,a_begin,a_end,true,true,true},
    {A,0x34,INSTALLED,h_begin,h_end,true,true,false},
    {A,0x35,BAD_WINDOW,h_begin,0x80000040u,true,true,false},
    {A,0x36,INSTALLED,h_begin,h_end,true,true,false},
    {A,0x37,BAD_WINDOW,0xffffffc0u,0,true,true,false},
}};
enum OpId { DeniedA, DeniedB, WriteA, ClosedA, ReadA, ReadB, ReadHigh, NoHighAbove, NoHighWrap, NumOps };
struct Op {
    unsigned requester, image, tag, id, policy;
    Addr addr, strobe;
    bool write;
};
constexpr std::array<Op,NumOps> ops{{
    {A,B,   0,0x61,OUTSIDE,addr_b,0,false},
    {B,B,   0,0x74,PERMISSION,addr_b,0x69,true},
    {A,A,   1,0xa5,PASS,addr_a,Addr{0xa5}<<56,true},
    {A,A,   2,0x52,CLOSED,addr_a,0,false},
    {A,A,   3,0xc0,PASS,addr_a,0,false},
    {B,B,   1,0x4d,PASS,addr_b,0,false},
    {A,High,4,0xe8,PASS,addr_high,0,false},
    {A,High,5,0xa6,CLOSED,addr_high,0,false},
    {A,High,6,0xa7,CLOSED,addr_high,0,false},
}};
Beat w_payload(const Op& op) {
    Beat out{};
    for (unsigned i = 0; i < out.size(); ++i) out[i] = Byte(0x9du+17u*i+op.id);
    const auto& patch = op.image == A ? patch_a : patch_b;
    for (unsigned i = 0; i < patch.size(); ++i) out[(op.addr&63u)+i] = patch[i];
    return out;
}
Beat merge(Beat before, const Op& op) {
    const auto data = w_payload(op);
    for (unsigned i = 0; i < before.size(); ++i) if (bit(op.strobe,i)) before[i] = data[i];
    return before;
}
constexpr Beat narrow(const Beat& full, Addr addr) {
    Beat data{};
    const unsigned off = addr&63;
    for (unsigned i = 0; i < 8; ++i) data[off+i] = full[off+i];
    return data;
}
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

enum StepId { OldRead, PutA, NewA, PeerB, LastRead, Steps };
struct Step { OpId op; bool write; };
constexpr std::array<Step,Steps> media_spec{{
    {WriteA,false}, {WriteA,true}, {ReadA,false}, {ReadB,false}, {ReadHigh,false}
}};
constexpr std::array<unsigned,NumOps> terminal{Steps,Steps,PutA,Steps,NewA,PeerB,LastRead,Steps,Steps};

struct Flight {
    bool aw = false, w = false, ar = false, front = false, guard = false;
    bool guard_paid = false, front_paid = false, axi_paid = false;
    unsigned guard_tag = 0;
};
struct Meta { bool admitted = false, paid = false; };
struct Native {
    bool admitted = false, issued = false, acknowledged = false, returned = false;
    unsigned tag = 0;
    Beat data{};
};
struct Token { unsigned step, tag, due; Code code; };
struct Counts {
    unsigned aw = 0, w = 0, b = 0, ar = 0, r = 0, b_hold = 0, r_hold = 0;
    unsigned cfg_commands = 0, cfg_results = 0, granted = 0, revoked = 0, bad = 0, cfg_hold = 0;
    unsigned cfg_wait_phy = 0, cfg_wait_previous = 0, old_response_hold = 0, cfg_held_with_ar = 0;
    unsigned denied_closed = 0, denied_outside = 0, denied_permission = 0, peer_before_a = 0, read_while_b = 0;
    unsigned native_req = 0, native_rsp = 0, phy_rd = 0, phy_wr = 0, phy_rsp = 0, model_commit = 0;
    std::array<unsigned,clients> front_req{}, front_rsp{}, guard_req{}, guard_rsp{};
    std::array<unsigned,lanes> lane{};
};

class Bench {
public:
    Bench() {
        for (unsigned n = 0; n < refs.size(); ++n) refs[n] = code_from_hex(codewords[n]);
        for (unsigned n = 0; n < backing.size(); ++n) {
            backing[n] = refs[n];
            image[n] = original(n);
        }
        verify((addr_a>>6) == beats[A] && (addr_b>>6) == beats[B] && (addr_high>>6) == beats[High] &&
               (addr_a&63) == 56 && (addr_b&63) == 0 && a_begin+128 == a_end &&
               a_end == addr_b && addr_high+8 == h_end,
               "adjacent byte windows or exact last aperture extent changed");
        dut.clk = 0; dut.reset = 1;
        dut.s_awvalid = dut.s_wvalid = dut.s_arvalid = dut.s_bready = dut.s_rready = 0;
        dut.s_awlock = dut.s_arlock = dut.s_wlast = 0;
        dut.cfg_valid = dut.cfg_enable = dut.cfg_allow_read = dut.cfg_allow_write = dut.cfg_rsp_ready = 0;
        dut.owner_rsp_allow = 3;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < clients; ++c) {
            dut.s_awaddr[c] = dut.s_awid[c] = dut.s_awlen[c] = 0;
            dut.s_araddr[c] = dut.s_arid[c] = dut.s_arlen[c] = 0;
            dut.s_awsize[c] = dut.s_arsize[c] = 3; dut.s_awburst[c] = dut.s_arburst[c] = INCR;
            dut.s_wstrb[c] = 0;
            pack<64>(dut.s_wdata[c],Beat{});
            dut.cfg_window_base[c] = dut.cfg_window_end[c] = dut.cfg_tag[c] = 0;
        }
        for (unsigned lane = 0; lane < lanes; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            pack<72>(dut.phy_cpl_rcode[lane],Code{});
        }
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval();
        }
        dut.clk = 0; dut.reset = 0; dut.eval();
    }

    void run() {
        verify(!dut.grant_active,"real window did not reset closed");
        start_cfg(InstallA); take_cfg(InstallA,4);
        start_cfg(InstallB); take_cfg(InstallB,4);
        begin(DeniedA); take_axi(DeniedA,4);
        begin(DeniedB); take_axi(DeniedB,4);

        dut.owner_rsp_allow &= ~1u;
        begin(WriteA);
        wait([&]{ return held_write(); },"old real A masked RMW WRITE token never became owed");
        start_cfg(RevokeA);
        begin(ClosedA);
        begin(ReadB); take_axi(ReadB,7);
        verify(held_write() && !flight[WriteA].guard_paid &&
               !config[RevokeA].admitted && bit(dut.cfg_valid,A),
               "real independent B sentinel R did not finish while A WRITE ACK and revoke offer were pending");
        ++total.peer_before_a;
        hold(12);
        pending[0]->due = cycles+2;
        wait([&]{ return bit(dut.front_rsp_valid,A); },"guard terminal did not produce original held window result");
        hold(12);
        verify(flight[WriteA].guard_paid && !flight[WriteA].front_paid &&
               !config[RevokeA].admitted && !bit(dut.cfg_rsp_valid,A) && !bit(dut.adapter_rsp_valid,A),
               "A cfg retired or accepted before original native result consumption at the adapter");
        dut.owner_rsp_allow |= 1u;
        wait([&]{ return flight[WriteA].front_paid && config[RevokeA].admitted; },
             "queued revoke did not accept after old native result consumption");
        wait([&]{ return bit(dut.front_req_valid,A); },"actual queued AXI AR did not reach held revoke boundary");
        take_cfg(RevokeA,10);
        take_axi(ClosedA,5);

        start_cfg(RegrantA);
        begin(ReadA);
        wait([&]{ return bit(dut.front_req_valid,A); },"actual queued AXI AR did not reach held regrant boundary");
        take_cfg(RegrantA,10);
        take_axi(ReadA,7);
        verify(bit(dut.s_bvalid,A) && !flight[WriteA].axi_paid &&
               backing[A] == refs[3] && image[A] == merge(original(A),ops[WriteA]),
               "real last-word readback did not retain old B independently or lost actual encoded whole-beat commit");
        ++total.read_while_b;
        take_axi(WriteA,4);

        start_cfg(GrantHigh);
        begin(ReadHigh); take_cfg(GrantHigh,4); take_axi(ReadHigh,4);
        start_cfg(AboveEnd);
        begin(NoHighAbove); take_cfg(AboveEnd,6); take_axi(NoHighAbove,4);
        start_cfg(RestoreHigh); take_cfg(RestoreHigh,4);
        start_cfg(WrapEnd);
        begin(NoHighWrap); take_cfg(WrapEnd,6); take_axi(NoHighWrap,4);
        hold(5);
        totals();
    }
    void print() const {
        std::cout << "PASS hbm3e_guarded_window checks=" << checks << " cycles=" << cycles
                  << " aw=" << total.aw << " w=" << total.w << " b=" << total.b << " ar=" << total.ar << " r=" << total.r
                  << " b_hold=" << total.b_hold << " r_hold=" << total.r_hold
                  << " cfg_commands=" << total.cfg_commands << " cfg_results=" << total.cfg_results
                  << " cfg_installed=" << total.granted << " cfg_revoked=" << total.revoked
                  << " cfg_bad_window=" << total.bad << " cfg_hold=" << total.cfg_hold
                  << " cfg_wait_phy=" << total.cfg_wait_phy << " cfg_wait_previous=" << total.cfg_wait_previous
                  << " old_response_hold=" << total.old_response_hold << " cfg_held_with_ar=" << total.cfg_held_with_ar
                  << " denied_closed=" << total.denied_closed << " denied_outside=" << total.denied_outside
                  << " denied_permission=" << total.denied_permission << " peer_before_a=" << total.peer_before_a
                  << " read_while_b=" << total.read_while_b;
        for (unsigned c = 0; c < clients; ++c)
            std::cout << " front_req" << c << "=" << total.front_req[c] << " front_rsp" << c << "=" << total.front_rsp[c]
                      << " guard_req" << c << "=" << total.guard_req[c] << " guard_rsp" << c << "=" << total.guard_rsp[c];
        std::cout << " native_req=" << total.native_req << " native_rsp=" << total.native_rsp
                  << " phy_reads=" << total.phy_rd << " phy_writes=" << total.phy_wr << " phy_returns=" << total.phy_rsp
                  << " model_commits=" << total.model_commit << " lane0=" << total.lane[0] << " lane1=" << total.lane[1] << '\n';
    }
private:
    Vtb_hbm3e_guarded_window_top dut;
    std::array<Code,4> refs{};
    std::array<Code,3> backing{};
    std::array<Beat,3> image{};
    std::array<std::optional<OpId>,clients> writers{}, readers{};
    std::array<std::optional<ConfigId>,clients> cfg_live{}, grant{};
    std::array<Flight,NumOps> flight{};
    std::array<Meta,Configs> config{};
    std::array<Native,Steps> media{};
    std::array<std::optional<Token>,lanes> pending{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> bank_rows{};
    Counts total{};
    unsigned checks = 0, cycles = 0;
    unsigned b_held = 0, r_held = 0, front_held = 0, req_held = 0, cfg_held = 0;

    void verify(bool ok, const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)+
            " / config, native, PHY "+std::to_string(total.cfg_results)+"/"+
            std::to_string(total.native_rsp)+"/"+std::to_string(total.phy_rsp));
    }
    template<class Ready> void wait(Ready f, const char* why) {
        for (unsigned n = 0; n < 900 && !f(); ++n) tick();
        verify(f(),why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool held_write() const { return pending[0] && pending[0]->step == PutA && !pending[0]->due; }
    void start_cfg(ConfigId id) {
        const auto& g = configs[id];
        const unsigned c = g.requester;
        verify(!cfg_live[c] && !config[id].admitted && !bit(dut.cfg_valid,c),"replacement config while old offer/receipt owned");
        cfg_live[c] = id;
        dut.cfg_window_base[c] = g.base; dut.cfg_window_end[c] = g.end; dut.cfg_tag[c] = g.tag;
        const auto set = [c](unsigned old,bool v){ return (old&~(1u<<c)) | (unsigned(v)<<c); };
        dut.cfg_enable = set(dut.cfg_enable,g.enabled);
        dut.cfg_allow_read = set(dut.cfg_allow_read,g.rd);
        dut.cfg_allow_write = set(dut.cfg_allow_write,g.wr);
        dut.cfg_valid |= 1u<<c;
    }
    void take_cfg(ConfigId id, unsigned stalls) {
        const unsigned c = configs[id].requester;
        wait([&]{ return bit(dut.cfg_rsp_valid,c); },"actual typed config receipt never offered");
        hold(stalls);
        dut.cfg_rsp_ready |= 1u<<c; tick(); dut.cfg_rsp_ready &= ~(1u<<c);
        verify(config[id].paid && !cfg_live[c],"typed config did not retire exactly once");
    }
    void begin(OpId id) {
        const auto& op = ops[id];
        const unsigned c = op.requester;
        if (op.write) {
            verify(!writers[c] && !flight[id].w && !bit(dut.s_awvalid|dut.s_wvalid,c),"test replaced live write");
            writers[c] = id;
            pack<64>(dut.s_wdata[c],w_payload(op));
            dut.s_wstrb[c] = op.strobe; dut.s_wlast |= 1u<<c; dut.s_wvalid |= 1u<<c;
            wait([&]{ return flight[id].w; },"actual independent W did not accept");
            dut.s_awaddr[c] = op.addr; dut.s_awid[c] = op.id; dut.s_awvalid |= 1u<<c;
            wait([&]{ return flight[id].aw; },"actual independent AW did not accept");
        } else {
            verify(!readers[c] && !flight[id].ar && !bit(dut.s_arvalid,c),"test replaced live read");
            readers[c] = id;
            dut.s_araddr[c] = op.addr; dut.s_arid[c] = op.id; dut.s_arvalid |= 1u<<c;
            wait([&]{ return flight[id].ar; },"actual independent AR did not accept");
        }
    }
    void take_axi(OpId id, unsigned stalls) {
        const auto& op = ops[id];
        const unsigned c = op.requester;
        wait([&]{ return bit(op.write ? dut.s_bvalid : dut.s_rvalid,c); },"actual typed AXI result not offered");
        hold(stalls);
        if (op.write) dut.s_bready |= 1u<<c;
        else dut.s_rready |= 1u<<c;
        tick();
        dut.s_bready &= ~(1u<<c); dut.s_rready &= ~(1u<<c);
        verify(flight[id].axi_paid && !(op.write ? writers[c] : readers[c]),"typed AXI result did not consume exact owner");
    }
    void observe_cfg(unsigned admit, unsigned retire) {
        verify(!(cfg_held & ~dut.cfg_rsp_valid),"held typed config receipt withdrew");
        cfg_held = dut.cfg_rsp_valid & ~dut.cfg_rsp_ready;
        for (unsigned c = 0; c < clients; ++c) {
            verify(bit(dut.grant_active,c) == grant[c].has_value(),
                   "committed grant changed before actual config receipt acceptance");
            if (grant[c]) {
                const auto& g = configs[*grant[c]];
                verify(dut.grant_base[c] == g.base && dut.grant_end[c] == g.end &&
                       bit(dut.grant_read,c) == g.rd && bit(dut.grant_write,c) == g.wr,
                       "committed byte geometry/rights changed before held receipt transferred");
            }
            if (!cfg_live[c]) {
                verify(!bit(dut.cfg_rsp_valid|admit,c),"unsolicited actual config accept/receipt");
                continue;
            }
            const auto i = *cfg_live[c];
            const auto& g = configs[i];
            auto& q = config[i];
            if (bit(dut.cfg_valid,c))
                verify(!q.admitted && dut.cfg_tag[c] == g.tag &&
                       dut.cfg_window_base[c] == g.base && dut.cfg_window_end[c] == g.end &&
                       bit(dut.cfg_enable,c) == g.enabled && bit(dut.cfg_allow_read,c) == g.rd &&
                       bit(dut.cfg_allow_write,c) == g.wr,"actual config offer changed audited extent/rights/tag");
            // All config offers in this fixture either start truly idle
            // or already have the old data request in the shared guard.
            // AXI AR buffering is intentionally allowed on the outside.
            verify(!bit(dut.guard_req_valid,c) && !bit(dut.front_req_ready,c),
                   "ordinary downstream guard offer/ingress escaped pending config or held config receipt");
            if (i == RevokeA && !flight[WriteA].front_paid) {
                verify(!bit(dut.cfg_ready|dut.cfg_rsp_valid|admit,c),
                       "cfg accepted while actual old native result still owed to original AXI adapter");
                if (held_write()) ++total.cfg_wait_phy;
                if (bit(dut.front_rsp_valid,c)) ++total.cfg_wait_previous;
            }
            if (bit(admit,c)) {
                verify(!q.admitted,"config duplicated its accepted edge");
                q.admitted = true; ++total.cfg_commands;
            }
            if (bit(dut.cfg_rsp_valid,c)) {
                verify(q.admitted && !q.paid && dut.cfg_rsp_tag[c] == g.tag &&
                       dut.cfg_rsp_status[c] == g.result,"held config had wrong tag/type or paid unaccepted offer");
                if (bit(retire,c)) {
                    q.paid = true; ++total.cfg_results;
                    total.granted += unsigned(g.result == INSTALLED);
                    total.revoked += unsigned(g.result == REVOKED);
                    total.bad += unsigned(g.result == BAD_WINDOW);
                } else {
                    ++total.cfg_hold;
                    if (bit(dut.front_req_valid,c)) ++total.cfg_held_with_ar;
                }
            }
        }
    }
    void observe_axi(unsigned aw, unsigned w, unsigned ar, unsigned b, unsigned r) {
        verify(!(b_held & ~dut.s_bvalid) && !(r_held & ~dut.s_rvalid),"held external AXI result withdrew");
        b_held = dut.s_bvalid & ~dut.s_bready;
        r_held = dut.s_rvalid & ~dut.s_rready;
        for (unsigned c = 0; c < clients; ++c) {
            if (writers[c]) {
                const auto id = *writers[c];
                const auto& op = ops[id];
                auto& q = flight[id];
                if (bit(aw,c)) {
                    verify(q.w && !q.aw && dut.s_awaddr[c] == op.addr && dut.s_awid[c] == op.id &&
                           dut.s_awsize[c] == 3 && dut.s_awburst[c] == INCR && !dut.s_awlen[c] && !bit(dut.s_awlock,c),
                           "genuine AXI AW changed held address/ID or preceded the independent W");
                    q.aw = true; ++total.aw;
                }
                if (bit(w,c)) {
                    verify(!q.w && !q.aw && bit(dut.s_wlast,c) && dut.s_wstrb[c] == op.strobe &&
                           unpack<64>(dut.s_wdata[c]) == w_payload(op),"actual accepted W changed or was not nonzero");
                    q.w = true; ++total.w;
                }
                if (bit(dut.s_bvalid,c)) {
                    verify(q.aw && q.w && q.front_paid && !q.axi_paid && dut.s_bid[c] == op.id &&
                           dut.s_bresp[c] == (op.policy ? SLVERR : OKAY),
                           "typed native nonzero WRITE outcome did not preserve AXI BID/error or was early");
                    if (bit(b,c)) { q.axi_paid = true; ++total.b; }
                    else ++total.b_hold;
                }
            } else verify(!bit(aw|w|dut.s_bvalid,c),"unowned AXI AW/W/B");
            if (readers[c]) {
                const auto id = *readers[c];
                const auto& op = ops[id];
                auto& q = flight[id];
                if (bit(ar,c)) {
                    verify(!q.ar && dut.s_araddr[c] == op.addr && dut.s_arid[c] == op.id &&
                           dut.s_arsize[c] == 3 && dut.s_arburst[c] == INCR && !dut.s_arlen[c] && !bit(dut.s_arlock,c),
                           "actual AR changed captured address/ID/last aperture word");
                    q.ar = true; ++total.ar;
                }
                if (bit(dut.s_rvalid,c)) {
                    verify(q.ar && q.front_paid && !q.axi_paid && dut.s_rid[c] == op.id && bit(dut.s_rlast,c) &&
                           dut.s_rresp[c] == (op.policy ? SLVERR : OKAY) &&
                           unpack<64>(dut.s_rdata[c]) == (op.policy ? Beat{} : narrow(image[op.image],op.addr)),
                           "actual AXI R did not preserve RID/last/denied zero or real exact selected backing bytes");
                    if (bit(r,c)) { q.axi_paid = true; ++total.r; }
                    else ++total.r_hold;
                }
            } else verify(!bit(ar|dut.s_rvalid,c),"unowned AXI AR/R");
        }
    }
    unsigned classify(const Op& op) const {
        if (!grant[op.requester]) return CLOSED;
        const auto& g = configs[*grant[op.requester]];
        const Addr lo = Addr{beats[op.image]}*64;
        if (lo < g.base || lo+64 > g.end) return OUTSIDE;
        return (op.write ? !g.wr : !g.rd) ? PERMISSION : PASS;
    }
    void req_matches(const Op& op, unsigned dir, unsigned beat, unsigned token, const Beat& data, uint64_t strobe) {
        verify(dir == unsigned(op.write) && beat == beats[op.image] && token == op.tag &&
               strobe == op.strobe && data == (op.write ? w_payload(op) : Beat{}),
               "actual native request changed captured address/op/tag or selected bytes/strobe");
    }
    void observe_front_requests() {
        verify(!(req_held & ~dut.front_req_valid),"real queued AXI-to-native VALID withdrew while frozen");
        req_held = dut.front_req_valid & ~dut.front_req_ready;
        for (unsigned c = 0; c < clients; ++c) if (bit(dut.front_req_valid,c)) {
            const auto current = dut.front_req_op[c] ? writers[c] : readers[c];
            verify(current.has_value(),"unowned real AXI-to-native offer");
            const auto& op = ops[*current];
            auto& q = flight[*current];
            verify(!q.front && (op.write ? q.aw && q.w : q.ar),"native offer escaped its real host channel ownership");
            req_matches(op,dut.front_req_op[c],dut.front_req_beat[c],dut.front_req_tag[c],
                        unpack<64>(dut.front_req_data[c]),dut.front_req_strobe[c]);
            if (bit(dut.front_req_ready,c)) {
                verify(!cfg_live[c] && classify(op) == op.policy,
                       "new data admission ignored actual installed geometry or pending config");
                q.front = true; ++total.front_req[c];
            }
        }
    }
    void observe_guard() {
        for (unsigned c = 0; c < clients; ++c) {
            if (bit(dut.guard_req_valid,c)) {
                unsigned id = NumOps;
                for (unsigned i = 0; i < NumOps; ++i)
                    if (ops[i].requester == c && flight[i].front && !flight[i].front_paid && !flight[i].guard) {
                        verify(id == NumOps,"ambiguous guard offer across originals");
                        id = i;
                    }
                verify(id < NumOps && ops[id].policy == PASS,
                       "locally denied request presented forbidden downstream guard VALID");
                // Local denials consume only the incoming AXI adapter ticket.
                // The native window has its own token counted on true admissions.
                auto forwarded = ops[id];
                forwarded.tag = total.guard_req[c] & 0xffu;
                req_matches(forwarded,dut.guard_req_op[c],dut.guard_req_beat[c],dut.guard_req_tag[c],
                            unpack<64>(dut.guard_req_data[c]),dut.guard_req_strobe[c]);
                if (bit(dut.guard_req_ready,c)) {
                    flight[id].guard = true;
                    flight[id].guard_tag = forwarded.tag;
                    ++total.guard_req[c];
                }
            }
            if (bit(dut.guard_rsp_valid,c)) {
                unsigned id = NumOps;
                for (unsigned i = 0; i < NumOps; ++i)
                    if (ops[i].requester == c && flight[i].guard && !flight[i].guard_paid) {
                        verify(id == NumOps,"ambiguous actual guard terminal");
                        id = i;
                    }
                verify(id < NumOps && terminal[id] < Steps && media[terminal[id]].returned,
                       "guard response offered before actual matching native completion");
                const auto& op = ops[id];
                verify(dut.guard_rsp_op[c] == unsigned(op.write) && dut.guard_rsp_tag[c] == flight[id].guard_tag &&
                       !bit(dut.guard_rsp_error|dut.guard_rsp_corrected,c) &&
                       unpack<64>(dut.guard_rsp_data[c]) == (op.write ? Beat{} : image[op.image]),
                       "typed actual guard terminal lost native data/address ownership");
                if (bit(dut.guard_rsp_ready,c)) { flight[id].guard_paid = true; ++total.guard_rsp[c]; }
            }
        }
    }
    void observe_front_results() {
        verify(!(front_held & ~dut.front_rsp_valid),"retained actual window result withdrew");
        front_held = dut.front_rsp_valid & ~dut.front_rsp_ready;
        for (unsigned c = 0; c < clients; ++c) {
            const bool pass = bit(dut.owner_rsp_allow,c);
            verify(bit(dut.adapter_rsp_valid,c) == (pass && bit(dut.front_rsp_valid,c)) &&
                   bit(dut.front_rsp_ready,c) == (pass && bit(dut.adapter_rsp_ready,c)),
                   "test old response hold was not transparent and symmetric");
            if (!bit(dut.front_rsp_valid,c)) continue;
            const auto current = dut.front_rsp_op[c] ? writers[c] : readers[c];
            verify(current.has_value(),"unowned response entered the scalar AXI adapter");
            const auto id = *current;
            const auto& op = ops[id];
            auto& q = flight[id];
            const bool denied = op.policy != PASS;
            const Beat want = denied || op.write ? Beat{} : image[op.image];
            verify(q.front && !q.front_paid && dut.front_rsp_tag[c] == op.tag &&
                   dut.front_rsp_op[c] == unsigned(op.write) && dut.front_rsp_status[c] == op.policy &&
                   bit(dut.front_rsp_error,c) == denied && !bit(dut.front_rsp_corrected,c) &&
                   unpack<64>(dut.front_rsp_data[c]) == want && (denied ? !q.guard : q.guard_paid),
                   "window result lost original tag/status/proof of guarded admission or local rejection");
            if (bit(dut.front_rsp_ready,c)) {
                q.front_paid = true; ++total.front_rsp[c];
                total.denied_closed += unsigned(op.policy == CLOSED);
                total.denied_outside += unsigned(op.policy == OUTSIDE);
                total.denied_permission += unsigned(op.policy == PERMISSION);
            } else if (id == WriteA) {
                verify(!config[RevokeA].admitted && !bit(dut.s_bvalid,c),
                       "original actual window result was bypassed by config or host B");
                ++total.old_response_hold;
            }
        }
    }
    void observe_native() {
        if (dut.native_rsp_valid && dut.native_rsp_ready) {
            unsigned found = Steps;
            for (unsigned s = 0; s < Steps; ++s)
                if (media[s].admitted && media[s].tag == dut.native_rsp_tag && !media[s].returned) {
                    verify(found == Steps,"duplicate active native return tag");
                    found = s;
                }
            verify(found < Steps && media[found].acknowledged,"native return preceded exact true PHY token");
            const auto& st = media_spec[found];
            verify(bool(dut.native_rsp_write) == st.write && !dut.native_rsp_error &&
                   !dut.native_rsp_corrected &&
                   unpack<64>(dut.native_rsp_data) == (st.write ? Beat{} : media[found].data),
                   "native completion lost accepted phase, physical media error or decoded beat");
            media[found].returned = true;
            ++total.native_rsp;
        }
        if (!dut.native_req_valid) return;
        const unsigned beat = dut.native_req_beat, tag = dut.native_req_tag;
        const bool write = dut.native_req_write;
        unsigned match = Steps;
        for (unsigned s = 0; s < Steps; ++s) {
            const auto& st = media_spec[s];
            if (!media[s].admitted && flight[st.op].guard && beats[ops[st.op].image] == beat &&
                st.write == write && (!write || (s > 0 && media[s-1].returned))) {
                verify(match == Steps,"native offer matched multiple fixture debts");
                match = s;
            }
            verify(!media[s].admitted || media[s].returned || media[s].tag != tag,"native offer reused a live tag");
        }
        verify(match < Steps,"native offer lacked eligible actual guard/RMW ownership");
        const auto& st = media_spec[match];
        const auto& op = ops[st.op];
        const Beat bytes = write ? merge(image[op.image],op) : image[op.image];
        verify(unpack<64>(dut.native_req_data) == (write ? bytes : Beat{}),
               "native RMW merge/unaltered sentinel differed from independent bytes");
        if (write) verify(tag == (media[OldRead].tag^8u),"real guard changed generation/slot across RMW");
        if (dut.native_req_ready) {
            media[match].admitted = true; media[match].tag = tag; media[match].data = bytes;
            ++total.native_req;
        }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < lanes; ++c) {
            if (!pending[c]) dut.phy_cmd_ready |= 1u<<c;
            if (!pending[c] || !pending[c]->due || pending[c]->due > cycles) continue;
            const auto& st = media_spec[pending[c]->step];
            dut.phy_cpl_valid |= 1u<<c;
            dut.phy_cpl_token[c] = pending[c]->tag;
            pack<72>(dut.phy_cpl_rcode[c],st.write ? Code{} : pending[c]->code);
        }
    }
    void observe_phy() {
        if (held_write())
            verify(!flight[WriteA].guard_paid && !bit(dut.front_rsp_valid|dut.s_bvalid,A),
                   "old A positive escaped its genuinely held matched PHY WRITE ACK");
        for (unsigned lane = 0; lane < lanes; ++lane) {
            if (bit(dut.phy_cpl_valid & dut.phy_cpl_ready,lane)) {
                verify(pending[lane] && dut.phy_cpl_token[lane] == pending[lane]->tag,
                       "PHY completion did not pay the exact accepted channel/token");
                const unsigned s = pending[lane]->step;
                const auto& st = media_spec[s];
                const auto& op = ops[st.op];
                verify(media[s].issued && !media[s].acknowledged && !bit(dut.phy_cpl_error,lane),
                       "duplicate or failed completion for a clean true PHY transaction");
                media[s].acknowledged = true;
                if (st.write) {
                    // Persist observed encoded WRITE only on its exact ACK;
                    // the later qualified A READ must return this backing.
                    backing[op.image] = pending[lane]->code;
                    image[op.image] = media[s].data;
                    ++total.model_commit;
                }
                ++total.phy_rsp;
                pending[lane].reset();
            }
            if (!bit(dut.phy_cmd_valid,lane)) continue;
            const unsigned op = dut.phy_cmd_op[lane], bank = dut.phy_cmd_bank[lane], row = dut.phy_cmd_row[lane];
            if (op == 0 || op == 1 || op == 4) {
                if (bit(dut.phy_cmd_ready,lane)) {
                    auto& open = bank_rows[lane][bank];
                    if (op == 0) { verify(!open,"ACT over real open row"); open = row; }
                    else if (op == 1) { verify(open.has_value(),"PRE without real open row"); open.reset(); }
                    else verify(!open,"REF over real open row");
                }
                continue;
            }
            verify(op == RD || op == WR,"reserved PHY command");
            const bool write = op == WR;
            const unsigned beat = ((row*8+bank)*64+dut.phy_cmd_col[lane])*2+lane;
            unsigned found = Steps;
            for (unsigned s = 0; s < Steps; ++s)
                if (media[s].admitted && !media[s].issued && media_spec[s].write == write &&
                    beats[ops[media_spec[s].op].image] == beat) {
                    verify(found == Steps,"physical CAS matched multiple known debts");
                    found = s;
                }
            verify(found < Steps && bank_rows[lane][bank] == row,"unowned actual CAS or inactive physical row");
            const unsigned i = ops[media_spec[found].op].image;
            Code word = backing[i];
            if (write) {
                word = unpack<72>(dut.phy_cmd_wcode[lane]);
                verify(found == PutA && word == refs[3],"actual SECDED masked WRITE did not preserve exact sentinel bytes");
            } else if (found == NewA) {
                verify(word == refs[3] && media[PutA].acknowledged && config[RegrantA].paid,
                       "A readback did not originate from actual prior physical codeword and accepted regrant");
            } else if (found == LastRead) {
                verify(word == refs[High] && config[GrantHigh].paid && i == High,
                       "highest legal word was aliased or issued before the true high grant");
            }
            if (bit(dut.phy_cmd_ready,lane)) {
                verify(!pending[lane],"multiple real PHY tokens on model lane");
                pending[lane] = Token{found,dut.phy_cmd_token[lane],write ? 0u : cycles+4+lane,word};
                media[found].issued = true; ++total.lane[lane];
                if (write) ++total.phy_wr; else ++total.phy_rd;
            }
        }
    }
    void tick() {
        verify(cycles < cap,"fixed window integration watchdog expired");
        dut.clk = 0; drive_phy(); dut.eval();
        verify(!dut.window_protocol_fault && !dut.axi_protocol_fault && !dut.guard_protocol_fault &&
               !dut.phy_protocol_fault && !dut.refresh_overdue,
               "ordinary cfg/semantic rejection or clean traffic raised unrelated diagnostics");
        const unsigned aw = dut.s_awvalid&dut.s_awready, w = dut.s_wvalid&dut.s_wready;
        const unsigned ar = dut.s_arvalid&dut.s_arready, b = dut.s_bvalid&dut.s_bready, r = dut.s_rvalid&dut.s_rready;
        const unsigned admit = dut.cfg_valid&dut.cfg_ready, retire = dut.cfg_rsp_valid&dut.cfg_rsp_ready;
        observe_cfg(admit,retire); observe_axi(aw,w,ar,b,r);
        observe_front_requests(); observe_guard(); observe_front_results();
        observe_native(); observe_phy();
        dut.clk = 1; dut.eval(); ++cycles;
        dut.cfg_valid &= ~admit; dut.s_awvalid &= ~aw; dut.s_wvalid &= ~w; dut.s_arvalid &= ~ar;
        for (unsigned c = 0; c < clients; ++c) {
            if (bit(b,c)) writers[c].reset();
            if (bit(r,c)) readers[c].reset();
            if (bit(retire,c)) {
                const auto id = *cfg_live[c];
                if (configs[id].result == INSTALLED) grant[c] = id;
                else grant[c].reset();
                cfg_live[c].reset();
            }
        }
    }
    void totals() {
        for (const auto& s : media) verify(s.returned,"actual native/PHY debt did not drain");
        for (const auto& j : flight) verify(j.axi_paid,"actual AXI debt did not drain");
        for (const auto& c : config) verify(c.admitted && c.paid,"actual config debt did not drain");
        verify(!pending[0] && !pending[1] && !writers[A] && !writers[B] && !readers[A] && !readers[B] &&
               !(dut.cfg_rsp_valid|dut.front_req_valid|dut.front_rsp_valid) &&
               !grant[A] && grant[B] == InstallB,"exact independent final grants/debt did not settle");
        verify(total.aw == 2 && total.w == 2 && total.b == 2 && total.ar == 7 && total.r == 7 &&
               total.cfg_commands == 8 && total.cfg_results == 8 && total.granted == 5 &&
               total.revoked == 1 && total.bad == 2 && total.denied_closed == 3 &&
               total.denied_outside == 1 && total.denied_permission == 1,
               "configuration/real AXI and typed local denial counts changed");
        verify(total.cfg_wait_phy >= 12 && total.cfg_wait_previous >= 12 && total.old_response_hold >= 12 &&
               total.cfg_held_with_ar >= 20 && total.peer_before_a == 1 && total.read_while_b == 1,
               "genuine old media/old owner/control receipt holds or independent progress not exercised");
        verify(total.front_req == std::array<unsigned,2>{7,2} && total.front_rsp == total.front_req &&
               total.guard_req == std::array<unsigned,2>{3,1} && total.guard_rsp == total.guard_req &&
               total.native_req == 5 && total.native_rsp == 5 && total.phy_rd == 4 && total.phy_wr == 1 &&
               total.phy_rsp == 5 && total.model_commit == 1 && total.lane == std::array<unsigned,2>{3,2},
               "restricted valid-only requests imposed unexpected shared guard/native/PHY traffic");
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
        std::cerr << "test_hbm3e_guarded_window: " << e.what() << '\n';
        return 1;
    }
}
