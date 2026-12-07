// SPDX-License-Identifier: Apache-2.0
#include "Vtb_hbm3e_guard_owner_handoff_top.h"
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
constexpr unsigned clients = 3, lanes = 2, cap = 4096;
constexpr unsigned A = 0, Peer = 1, Fail = 2;
constexpr Addr addr_a = 0x5123b2b0ULL, addr_peer = 0x7ffffff8ULL, addr_fail = 0x5123b378ULL;
constexpr std::array<unsigned,3> beats{0x1448eca,0x1ffffff,0x1448ecd};
constexpr std::array<Byte,8> patch_a{0xde,0x27,0xb4,0x19,0x5a,0xc8,0xe3,0x6f};
constexpr std::array<Byte,8> patch_fail{0x58,0xed,0x2c,0x61,0x9a,0xbe,0x03,0x7f};
constexpr std::array<const char*,5> codewords{
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c072e650e6f81d3a570cf226e174193e53794",
    "53df1bf8a8611a539793d11efbae6720d923da52017eb46d26dfaf13d404e1ba732ce5bb"
    "515507648079326bc712570ae7867f387153d3580dea8c453e77df13da106d924b04fd6b",
    "d4663218fb85509bcc1dec3d03d19b663178d761280ee7b17c07241ce73319fd87521d50"
    "5e6c3e84d39d68b3fc1462290fe9b37e09285fe7349aff89549f5497ed3f85d59f6a3580",
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c70ad85166f01f2e537cf226e174193e53794",
    "d4663218fb85509bcc1dec3d03d19b663178d761280ee7b17c07241ce73319fd87521d50"
    "5e6c3e84d39d68b3fc1462290fe9b37e09285fe7349aff89549f54cbd53d8595a6ea0080"
};

constexpr bool bit(uint64_t bits, unsigned i) { return (bits >> i)&1u; }
constexpr Beat original(unsigned image) {
    Beat bytes{};
    for (unsigned i = 0; i < bytes.size(); ++i)
        bytes[i] = Byte(image == A ? 0x31u+73u*i : image == Peer ? 0xfau-29u*i : 0x6bu+43u*i);
    return bytes;
}

enum OpId { OldWrite, FirstRead, PeerRead, FailingWrite, ReverseRead, NumOps };
struct Op {
    unsigned requester, image, tag, id;
    Addr addr, strobe;
    bool write, error;
};
constexpr std::array<Op,NumOps> ops{{
    {0,A,   0,0xa5,addr_a,    Addr{0xa5}<<48,true,false},
    {1,A,   0,0xc1,addr_a,    0,             false,false},
    {2,Peer,0,0x4d,addr_peer, 0,             false,false},
    {1,Fail,1,0xf4,addr_fail, Addr{0x53}<<56,true,true},
    {0,A,   1,0x91,addr_a,    0,             false,false},
}};
Beat w_payload(const Op& op) {
    Beat out{};
    for (unsigned i = 0; i < out.size(); ++i) out[i] = Byte(0x9du+17u*i+op.id);
    const auto& patch = op.image == A ? patch_a : patch_fail;
    for (unsigned i = 0; i < patch.size(); ++i) out[(op.addr&63u)+i] = patch[i];
    return out;
}
Beat merge(Beat old, const Op& op) {
    const auto p = w_payload(op);
    for (unsigned i = 0; i < old.size(); ++i) if (bit(op.strobe,i)) old[i] = p[i];
    return old;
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

enum StepId { ReadOld, PutGood, ReadNew, ReadPeer, ReadForFail, PutFail, ReadReverse, Steps };
struct Step {
    OpId op;
    bool write, fail;
};
constexpr std::array<Step,Steps> layout{{
    {OldWrite,false,false}, {OldWrite,true,false}, {FirstRead,false,false}, {PeerRead,false,false},
    {FailingWrite,false,false}, {FailingWrite,true,true}, {ReverseRead,false,false}
}};
constexpr std::array<unsigned,NumOps> terminal{PutGood,ReadNew,ReadPeer,PutFail,ReadReverse};

struct Flight {
    bool aw = false, w = false, ar = false, front = false, guard = false;
    bool guard_paid = false, front_paid = false, axi_paid = false;
};
struct Native {
    bool admitted = false, phy_issued = false, phy_paid = false, returned = false;
    unsigned tag = 0;
    Beat data{};
};
struct Token {
    unsigned step, tag, due;
    Code code;
};
struct Switch {
    OpId old_op, new_op;
    unsigned from, to, tag;
    bool admitted = false, consumed = false;
};
struct Counts {
    unsigned aw = 0, w = 0, b = 0, ar = 0, r = 0, b_hold = 0, r_hold = 0;
    unsigned switches = 0, switched = 0, switch_hold = 0, switch_overlap = 0, same_tag_beat = 0;
    unsigned old_hold = 0, old_error_hold = 0, phy_ack_hold = 0, error_ack_hold = 0;
    unsigned peer_before_old_ack = 0, new_r_while_old_b = 0, old_mux_consumed = 0;
    unsigned native_req = 0, native_rsp = 0, phy_rd = 0, phy_wr = 0, phy_rsp = 0, phy_error = 0, model_commits = 0;
    std::array<unsigned,clients> front_req{}, front_rsp{};
    std::array<unsigned,2> guard_req{}, guard_rsp{}, lane{};
};
class Bench {
public:
    Bench() {
        for (unsigned n = 0; n < refs.size(); ++n) refs[n] = code_from_hex(codewords[n]);
        for (unsigned n = 0; n < backing.size(); ++n) {
            backing[n] = refs[n];
            image[n] = original(n);
        }
        verify((addr_a>>6) == beats[A] && (addr_peer>>6) == beats[Peer] && (addr_fail>>6) == beats[Fail] &&
               (beats[A]&1) == 0 && (beats[Peer]&1) == 1 && (beats[Fail]&1) == 1,
               "independent channel/address fixture changed");
        dut.clk = 0; dut.reset = 1;
        dut.s_awvalid = dut.s_wvalid = dut.s_arvalid = dut.s_bready = dut.s_rready = 0;
        dut.switch_valid = dut.switch_target_owner = dut.switch_tag = dut.switch_rsp_ready = 0;
        dut.owner_rsp_allow = 3;
        dut.s_awlock = dut.s_arlock = dut.s_wlast = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < clients; ++c) {
            dut.s_awaddr[c] = 0; dut.s_awid[c] = 0; dut.s_awlen[c] = 0;
            dut.s_araddr[c] = 0; dut.s_arid[c] = 0; dut.s_arlen[c] = 0;
            dut.s_awsize[c] = dut.s_arsize[c] = 3; dut.s_awburst[c] = dut.s_arburst[c] = INCR;
            dut.s_wstrb[c] = 0;
            pack<64>(dut.s_wdata[c],Beat{});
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
        transfer(Switch{OldWrite,FirstRead,0,1,0x5a},PutGood,true);
        verify(backing[A] == refs[3] && image[A] == merge(original(A),ops[OldWrite]),
               "actual persistent whole beat disagreed with the independent masked WRITE merge");
        transfer(Switch{FailingWrite,ReverseRead,1,0,0xa6},PutFail,false);
        hold(5);
        totals();
    }
    void print() const {
        std::cout << "PASS hbm3e_guard_owner_handoff checks=" << checks << " cycles=" << cycles
                  << " aw=" << total.aw << " w=" << total.w << " b=" << total.b << " ar=" << total.ar << " r=" << total.r
                  << " b_hold=" << total.b_hold << " r_hold=" << total.r_hold << " switch_commands=" << total.switches
                  << " switch_receipts=" << total.switched << " switch_hold=" << total.switch_hold
                  << " switch_while_new_offer=" << total.switch_overlap << " identical_tag_beat=" << total.same_tag_beat
                  << " old_owner_hold=" << total.old_hold << " old_error_hold=" << total.old_error_hold
                  << " write_ack_hold=" << total.phy_ack_hold << " error_ack_hold=" << total.error_ack_hold
                  << " peer_before_old_ack=" << total.peer_before_old_ack << " new_r_while_old_b=" << total.new_r_while_old_b
                  << " original_owner_accepts=" << total.old_mux_consumed;
        for (unsigned c = 0; c < clients; ++c)
            std::cout << " front_req" << c << "=" << total.front_req[c] << " front_rsp" << c << "=" << total.front_rsp[c];
        std::cout << " guard_req0=" << total.guard_req[0] << " guard_rsp0=" << total.guard_rsp[0]
                  << " guard_req1=" << total.guard_req[1] << " guard_rsp1=" << total.guard_rsp[1]
                  << " native_req=" << total.native_req << " native_rsp=" << total.native_rsp
                  << " phy_reads=" << total.phy_rd << " phy_writes=" << total.phy_wr << " phy_returns=" << total.phy_rsp
                  << " phy_errors=" << total.phy_error << " model_commits=" << total.model_commits
                  << " lane0=" << total.lane[0] << " lane1=" << total.lane[1] << '\n';
    }
private:
    Vtb_hbm3e_guard_owner_handoff_top dut;
    std::array<Code,5> refs{};
    std::array<Code,3> backing{};
    std::array<Beat,3> image{};
    std::array<std::optional<OpId>,clients> active{};
    std::array<Flight,NumOps> flights{};
    std::array<Native,Steps> media{};
    std::array<std::optional<Token>,lanes> pending{};
    std::array<std::array<std::optional<unsigned>,8>,lanes> bank_rows{};
    std::optional<Switch> transfer_in;
    Counts total{};
    unsigned checks = 0, cycles = 0, expected_owner = 0;
    unsigned b_held = 0, r_held = 0, front_held = 0, req_held = 0;
    bool switch_held = false;

    void verify(bool ok, const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)+
            " / owner, switch, PHY "+std::to_string(expected_owner)+"/"+
            std::to_string(total.switched)+"/"+std::to_string(total.phy_rsp));
    }
    template<class Ready> void wait(Ready f, const char* why) {
        for (unsigned n = 0; n < 900 && !f(); ++n) tick();
        verify(f(),why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool owing(unsigned step) const {
        const unsigned lane = beats[ops[layout.at(step).op].image]&1u;
        return pending[lane] && pending[lane]->step == step && !pending[lane]->due;
    }
    void begin(OpId id) {
        const auto& op = ops[id];
        const unsigned c = op.requester;
        verify(!active[c] && !flights[id].aw && !flights[id].ar &&
               !bit(dut.s_awvalid|dut.s_wvalid|dut.s_arvalid,c),"test replaced outstanding AXI context");
        active[c] = id;
        if (op.write) {
            // Exercise real independent W before offering the AW for either producer.
            pack<64>(dut.s_wdata[c],w_payload(op));
            dut.s_wstrb[c] = op.strobe; dut.s_wlast |= 1u<<c;
            dut.s_wvalid |= 1u<<c;
            wait([&]{ return flights[id].w; },"actual independent W didn't accept");
            dut.s_awaddr[c] = op.addr; dut.s_awid[c] = op.id;
            dut.s_awvalid |= 1u<<c;
            wait([&]{ return flights[id].aw; },"actual owned AW didn't accept");
        } else {
            dut.s_araddr[c] = op.addr; dut.s_arid[c] = op.id;
            dut.s_arvalid |= 1u<<c;
            wait([&]{ return flights[id].ar; },"actual owned AR didn't accept");
        }
    }
    void result(OpId id, unsigned stalls) {
        const auto& op = ops[id];
        const unsigned c = op.requester;
        wait([&]{ return bit(op.write ? dut.s_bvalid : dut.s_rvalid,c); },"actual typed AXI result not offered");
        hold(stalls);
        if (op.write) dut.s_bready |= 1u<<c;
        else dut.s_rready |= 1u<<c;
        tick();
        dut.s_bready &= ~(1u<<c);
        dut.s_rready &= ~(1u<<c);
        verify(flights[id].axi_paid && !active[c],"actual AXI result failed to pay exact original context");
    }
    void transfer(const Switch& step, unsigned phy_step, bool with_peer) {
        verify(!transfer_in && dut.active_owner == step.from,"handoff setup did not retain currently committed owner");
        transfer_in = step;
        dut.owner_rsp_allow &= ~(1u<<step.from);
        begin(step.old_op);
        wait([&]{ return owing(phy_step); },"actual old masked-RMW final WRITE not accepted by PHY");
        begin(step.new_op);
        wait([&]{ return bit(dut.front_req_valid,step.to); },"inactive actual adapter did not queue real request");
        verify(dut.front_req_tag[step.to] == ops[step.old_op].tag && !bit(dut.front_req_ready,step.to),
               "same local tag was not physically pending at the inactive AXI adapter");

        dut.switch_target_owner = step.to; dut.switch_tag = step.tag; dut.switch_valid = 1;
        wait([&]{ return transfer_in->admitted; },"actual switch command not admitted alongside waiting consumer");
        dut.switch_valid = 0;
        if (with_peer) {
            begin(PeerRead);
            result(PeerRead,6);
            verify(owing(phy_step) && flights[PeerRead].guard_paid && !flights[step.old_op].guard_paid,
                   "independent real guard client did not complete before old WRITE ACK");
            ++total.peer_before_old_ack;
        }

        hold(12);
        const unsigned lane = beats[ops[step.old_op].image]&1u;
        verify(owing(phy_step) && !flights[step.old_op].guard_paid && !flights[step.new_op].front &&
               !dut.switch_rsp_valid && !bit(dut.s_bvalid,step.from),
               "held genuine physical WRITE allowed old, switch or new result to escape");
        pending[lane]->due = cycles+2;
        wait([&]{ return bit(dut.front_rsp_valid,step.from); },"old mux result did not follow actual guard terminal");
        hold(11);
        verify(flights[step.old_op].guard_paid && !flights[step.old_op].front_paid &&
               !bit(dut.adapter_rsp_valid,step.from) && !dut.switch_rsp_valid && !flights[step.new_op].front,
               "switch used lower guard completion instead of actual original requester consumption");
        dut.owner_rsp_allow |= 1u<<step.from;
        wait([&]{ return flights[step.old_op].front_paid && bool(dut.switch_rsp_valid); },
             "actual old consumption did not expose true held switch receipt");
        hold(10);
        verify(bit(dut.s_bvalid,step.from) && !flights[step.old_op].axi_paid &&
               !bit(dut.guard_req_valid,0) && dut.active_owner == step.from,
               "active owner/guard reopened before explicit receipt acceptance");
        dut.switch_rsp_ready = 1;
        tick();
        dut.switch_rsp_ready = 0;
        verify(transfer_in->consumed && dut.active_owner == step.to,
               "active owner did not change only on accepted switch receipt");
        result(step.new_op,7);
        verify(bit(dut.s_bvalid,step.from) && !flights[step.old_op].axi_paid,
               "outer AXI B buffering unexpectedly became the mux drain boundary");
        ++total.new_r_while_old_b;
        result(step.old_op,4);
        transfer_in.reset();
    }
    bool observe_switch() {
        verify(dut.active_owner == expected_owner,"mux active owner changed without the exact accepted switch receipt");
        if (switch_held) verify(dut.switch_rsp_valid,"held explicit switch receipt withdrew");
        switch_held = dut.switch_rsp_valid && !dut.switch_rsp_ready;
        if (dut.switch_valid && dut.switch_ready) {
            verify(transfer_in && !transfer_in->admitted,"unexpected or repeated switch admission");
            auto& x = *transfer_in;
            verify(dut.switch_target_owner == x.to && dut.switch_tag == x.tag && x.from == expected_owner &&
                   flights[x.old_op].guard && !flights[x.old_op].guard_paid &&
                   bit(dut.front_req_valid,x.to) && dut.front_req_tag[x.to] == ops[x.old_op].tag,
                   "switch did not overlap the real old media debt and waiting new equal local tag");
            ++total.switches; ++total.switch_overlap;
            total.same_tag_beat += unsigned(dut.front_req_beat[x.to] == beats[ops[x.old_op].image]);
            x.admitted = true;
        }
        if (transfer_in && transfer_in->admitted && !transfer_in->consumed) {
            const auto& x = *transfer_in;
            verify(!bit(dut.guard_req_valid,0) && !(dut.front_req_ready&3u) && !flights[x.new_op].front,
                   "foreground guard offer/ingress reopened before actual switch receipt acceptance");
            verify(bit(dut.front_req_valid,x.to),"real queued inactive adapter did not hold its offered request");
        }
        if (!dut.switch_rsp_valid) return false;
        verify(transfer_in && transfer_in->admitted && !transfer_in->consumed,
               "unsolicited control receipt");
        const auto& x = *transfer_in;
        verify(flights[x.old_op].front_paid && dut.switch_rsp_from_owner == x.from &&
               dut.switch_rsp_to_owner == x.to && dut.switch_rsp_tag == x.tag,
               "switch receipt offered before actual old mux response consumption or with wrong identity");
        if (!dut.switch_rsp_ready) ++total.switch_hold;
        return dut.switch_rsp_ready;
    }

    void observe_axi(unsigned aw, unsigned w, unsigned ar, unsigned b, unsigned r) {
        verify(!(b_held & ~dut.s_bvalid) && !(r_held & ~dut.s_rvalid),"buffered actual AXI result withdrew");
        b_held = dut.s_bvalid & ~dut.s_bready;
        r_held = dut.s_rvalid & ~dut.s_rready;
        for (unsigned c = 0; c < clients; ++c) {
            if (!active[c]) {
                verify(!bit(aw|w|ar|dut.s_bvalid|dut.s_rvalid,c),"unowned AXI handshake/result");
                continue;
            }
            const auto id = *active[c];
            auto& q = flights[id];
            const auto& op = ops[id];
            if (bit(aw,c)) {
                verify(op.write && q.w && !q.aw && dut.s_awaddr[c] == op.addr && dut.s_awid[c] == op.id &&
                       dut.s_awsize[c] == 3 && dut.s_awburst[c] == INCR &&
                       !dut.s_awlen[c] && !bit(dut.s_awlock,c),"actual AXI AW changed independent W-first lane/ID");
                q.aw = true; ++total.aw;
            }
            if (bit(w,c)) {
                verify(op.write && !q.w && !q.aw && bit(dut.s_wlast,c) && dut.s_wstrb[c] == op.strobe &&
                       unpack<64>(dut.s_wdata[c]) == w_payload(op),"actual early AXI W changed on acceptance");
                q.w = true; ++total.w;
            }
            if (bit(ar,c)) {
                verify(!op.write && !q.ar && dut.s_araddr[c] == op.addr && dut.s_arid[c] == op.id &&
                       dut.s_arsize[c] == 3 && dut.s_arburst[c] == INCR &&
                       !dut.s_arlen[c] && !bit(dut.s_arlock,c),"actual AXI AR changed aperture/lane/owner");
                q.ar = true; ++total.ar;
            }
            if (bit(dut.s_bvalid,c)) {
                verify(op.write && q.aw && q.w && q.front_paid && !q.axi_paid && dut.s_bid[c] == op.id &&
                       dut.s_bresp[c] == (op.error ? SLVERR : OKAY),
                       "actual AXI B escaped original mux receipt or lost owned media error/ID");
                if (bit(b,c)) { q.axi_paid = true; ++total.b; }
                else ++total.b_hold;
            }
            if (bit(dut.s_rvalid,c)) {
                verify(!op.write && q.ar && q.front_paid && !q.axi_paid && dut.s_rid[c] == op.id &&
                       dut.s_rresp[c] == OKAY && bit(dut.s_rlast,c) &&
                       unpack<64>(dut.s_rdata[c]) == narrow(image[op.image],op.addr),
                       "actual new AXI readback had wrong ID/last/lane or did not reflect persisted selected bytes");
                if (bit(r,c)) { q.axi_paid = true; ++total.r; }
                else ++total.r_hold;
            }
        }
    }
    void verify_req(const Op& op, unsigned dir, unsigned beat, unsigned tag, const Beat& data, uint64_t strb) {
        verify(dir == unsigned(op.write) && beat == beats[op.image] && tag == op.tag &&
               strb == op.strobe && data == (op.write ? w_payload(op) : Beat{}),
               "real settled request lost original op/address/tag or exact owned bytes");
    }
    void observe_front_requests() {
        verify(!(req_held & ~dut.front_req_valid),"actual AXI-side offered request withdrew while backpressured");
        req_held = dut.front_req_valid & ~dut.front_req_ready;
        for (unsigned c = 0; c < clients; ++c) if (bit(dut.front_req_valid,c)) {
            verify(active[c].has_value(),"unowned real requester offer");
            const auto id = *active[c];
            const auto& op = ops[id];
            auto& q = flights[id];
            verify(!q.front && (op.write ? q.aw && q.w : q.ar),"request offer escaped AXI input debt");
            verify_req(op,dut.front_req_op[c],dut.front_req_beat[c],dut.front_req_tag[c],
                       unpack<64>(dut.front_req_data[c]),dut.front_req_strobe[c]);
            if (!bit(dut.front_req_ready,c)) continue;
            verify(c == 2 || c == expected_owner,"mux admitted inactive producer");
            if (transfer_in && id == transfer_in->new_op)
                verify(transfer_in->consumed,"new AXI requester admitted before the real switch receipt");
            q.front = true; ++total.front_req[c];
        }
    }
    void observe_guards() {
        for (unsigned port = 0; port < 2; ++port) {
            if (bit(dut.guard_req_valid,port)) {
                unsigned id = NumOps;
                for (unsigned i = 0; i < NumOps; ++i)
                    if (flights[i].front && !flights[i].guard && unsigned(ops[i].requester == 2) == port) {
                        verify(id == NumOps,"guard offer ambiguous across retained original contexts");
                        id = i;
                    }
                verify(id < NumOps,"real guard offered without accepting a genuine requester");
                const auto& op = ops[id];
                verify_req(op,dut.guard_req_op[port],dut.guard_req_beat[port],dut.guard_req_tag[port],
                           unpack<64>(dut.guard_req_data[port]),dut.guard_req_strobe[port]);
                if (bit(dut.guard_req_ready,port)) { flights[id].guard = true; ++total.guard_req[port]; }
            }
            if (bit(dut.guard_rsp_valid,port)) {
                unsigned id = NumOps;
                for (unsigned i = 0; i < NumOps; ++i)
                    if (flights[i].guard && !flights[i].guard_paid && unsigned(ops[i].requester == 2) == port) {
                        verify(id == NumOps,"ambiguous actual guard terminal");
                        id = i;
                    }
                verify(id < NumOps && media[terminal[id]].returned,"guard terminal offered before actual native completion");
                const auto& op = ops[id];
                verify(dut.guard_rsp_op[port] == unsigned(op.write) && dut.guard_rsp_tag[port] == op.tag &&
                       bit(dut.guard_rsp_error,port) == op.error && !bit(dut.guard_rsp_corrected,port) &&
                       unpack<64>(dut.guard_rsp_data[port]) == (op.write ? Beat{} : image[op.image]),
                       "real guard terminal did not carry accepted tag/status and independently checked data");
                if (bit(dut.guard_rsp_ready,port)) { flights[id].guard_paid = true; ++total.guard_rsp[port]; }
            }
        }
    }
    void observe_front_results() {
        verify(!(front_held & ~dut.front_rsp_valid),"genuinely held original mux response withdrew");
        front_held = dut.front_rsp_valid & ~dut.front_rsp_ready;
        for (unsigned c = 0; c < clients; ++c) {
            const bool pass = c == 2 || bit(dut.owner_rsp_allow,c);
            verify(bit(dut.adapter_rsp_valid,c) == (pass && bit(dut.front_rsp_valid,c)) &&
                   bit(dut.front_rsp_ready,c) == (pass && bit(dut.adapter_rsp_ready,c)),
                   "test backpressure did not preserve the exact two-ended owner channel");
            if (!bit(dut.front_rsp_valid,c)) continue;
            verify(active[c].has_value(),"retired through a foreign requester");
            const auto id = *active[c];
            auto& q = flights[id];
            const auto& op = ops[id];
            verify(q.guard_paid && !q.front_paid && dut.front_rsp_op[c] == unsigned(op.write) &&
                   dut.front_rsp_tag[c] == op.tag && bit(dut.front_rsp_error,c) == op.error &&
                   !bit(dut.front_rsp_corrected,c) &&
                   unpack<64>(dut.front_rsp_data[c]) == (op.write ? Beat{} : image[op.image]),
                   "actual retained response left its previously accepted requester, tag or data");
            if (!bit(dut.front_rsp_ready,c)) {
                if (transfer_in && id == transfer_in->old_op) {
                    verify(!dut.switch_rsp_valid && !dut.switch_rsp_ready && !bit(dut.s_bvalid,c),
                           "switch or AXI B was produced before actual original mux response consumption");
                    if (op.error) ++total.old_error_hold;
                    else ++total.old_hold;
                }
                continue;
            }
            q.front_paid = true; ++total.front_rsp[c];
            if (transfer_in && id == transfer_in->old_op) ++total.old_mux_consumed;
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
            verify(found < Steps && media[found].phy_paid,"native return preceded exact true PHY token");
            const auto& st = layout[found];
            verify(bool(dut.native_rsp_write) == st.write && bool(dut.native_rsp_error) == st.fail &&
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
            const auto& st = layout[s];
            if (!media[s].admitted && flights[st.op].guard && beats[ops[st.op].image] == beat &&
                st.write == write && (!write || (s > 0 && media[s-1].returned))) {
                verify(match == Steps,"native offer matched multiple fixture debts");
                match = s;
            }
            verify(!media[s].admitted || media[s].returned || media[s].tag != tag,"native offer reused a live tag");
        }
        verify(match < Steps,"native offer lacked eligible actual guard/RMW ownership");
        const auto& st = layout[match];
        const auto& op = ops[st.op];
        const Beat bytes = write ? merge(image[op.image],op) : image[op.image];
        verify(unpack<64>(dut.native_req_data) == (write ? bytes : Beat{}),
               "native RMW merge/unaltered sentinel differed from independent bytes");
        if (write) verify(tag == (media[match-1].tag^8u),"real guard changed generation/slot across RMW");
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
            const auto& st = layout[pending[c]->step];
            dut.phy_cpl_valid |= 1u<<c;
            if (st.fail) dut.phy_cpl_error |= 1u<<c;
            dut.phy_cpl_token[c] = pending[c]->tag;
            pack<72>(dut.phy_cpl_rcode[c],st.write ? Code{} : pending[c]->code);
        }
    }
    void observe_phy() {
        for (unsigned lane = 0; lane < lanes; ++lane) {
            if (pending[lane] && !pending[lane]->due) {
                const auto& st = layout[pending[lane]->step];
                const auto& op = ops[st.op];
                verify(st.write && transfer_in && st.op == transfer_in->old_op &&
                       !dut.switch_rsp_valid && !flights[st.op].guard_paid &&
                       !bit(dut.front_rsp_valid|dut.s_bvalid,op.requester),
                       "old or switch result escaped a true matched final WRITE ACK hold");
                if (st.fail) ++total.error_ack_hold;
                else ++total.phy_ack_hold;
            }
            if (bit(dut.phy_cpl_valid & dut.phy_cpl_ready,lane)) {
                verify(pending[lane] && dut.phy_cpl_token[lane] == pending[lane]->tag,"PHY completion lost channel/token ownership");
                const unsigned s = pending[lane]->step;
                const auto& st = layout[s];
                const auto& op = ops[st.op];
                verify(media[s].phy_issued && !media[s].phy_paid && bit(dut.phy_cpl_error,lane) == st.fail,
                       "actual physical ACK changed error status or paid twice");
                media[s].phy_paid = true;
                if (st.write && !st.fail) {
                    // The later owner reads the actual saved/transmitted
                    // encoded command, not fixture data or a shortcut.
                    backing[op.image] = pending[lane]->code;
                    image[op.image] = media[s].data;
                    ++total.model_commits;
                }
                // A modeled errored WRITE has no model commit. No probe or
                // rollback assertion is made about that failed address.
                ++total.phy_rsp; total.phy_error += unsigned(st.fail);
                pending[lane].reset();
            }
            if (!bit(dut.phy_cmd_valid,lane)) continue;
            const unsigned op = dut.phy_cmd_op[lane], bank = dut.phy_cmd_bank[lane], row = dut.phy_cmd_row[lane];
            if (op == 0 || op == 1 || op == 4) {
                if (bit(dut.phy_cmd_ready,lane)) {
                    auto& open = bank_rows[lane][bank];
                    if (op == 0) { verify(!open,"ACT over actual open row"); open = row; }
                    else if (op == 1) { verify(open.has_value(),"PRE without open row"); open.reset(); }
                    else verify(!open,"REF over an open row");
                }
                continue;
            }
            verify(op == RD || op == WR,"reserved physical request");
            const bool write = op == WR;
            const unsigned beat = ((row*8+bank)*64+dut.phy_cmd_col[lane])*2+lane;
            unsigned found = Steps;
            for (unsigned s = 0; s < Steps; ++s)
                if (media[s].admitted && !media[s].phy_issued && layout[s].write == write &&
                    beats[ops[layout[s].op].image] == beat) {
                    verify(found == Steps,"physical CAS ambiguous");
                    found = s;
                }
            verify(found < Steps && bank_rows[lane][bank] == row,"unowned CAS or CAS on nonactivated row");
            const auto& st = layout[found];
            const unsigned i = ops[st.op].image;
            Code req = backing[i];
            if (write) {
                req = unpack<72>(dut.phy_cmd_wcode[lane]);
                verify(req == refs[st.fail ? 4 : 3],"full accepted physical SECDED write changed exact independent merge codeword");
            } else if (st.op == FirstRead || st.op == ReverseRead)
                verify(req == refs[3] && media[PutGood].phy_paid && flights[OldWrite].front_paid,
                       "new owner CAS did not source prior acknowledged actual transmitted backing");
            if (bit(dut.phy_cmd_ready,lane)) {
                verify(!pending[lane],"multiple PHY tokens on model lane");
                pending[lane] = Token{found,dut.phy_cmd_token[lane],write ? 0u : cycles+4+lane,req};
                media[found].phy_issued = true;
                ++total.lane[lane];
                if (write) ++total.phy_wr; else ++total.phy_rd;
            }
        }
    }
    void tick() {
        verify(cycles < cap,"fixed handoff watchdog expired");
        dut.clk = 0; drive_phy(); dut.eval();
        verify(!dut.protocol_fault && !dut.axi_protocol_fault && !dut.guard_protocol_fault &&
               !dut.phy_protocol_fault && !dut.refresh_overdue,
               "ordinary foreground handoff or real matched WRITE error raised unrelated diagnostics");
        const unsigned aw = dut.s_awvalid&dut.s_awready, w = dut.s_wvalid&dut.s_wready;
        const unsigned ar = dut.s_arvalid&dut.s_arready, b = dut.s_bvalid&dut.s_bready, r = dut.s_rvalid&dut.s_rready;
        const bool sw = observe_switch();
        observe_axi(aw,w,ar,b,r);
        observe_front_requests(); observe_guards(); observe_front_results();
        observe_native(); observe_phy();
        dut.clk = 1; dut.eval(); ++cycles;
        dut.s_awvalid &= ~aw; dut.s_wvalid &= ~w; dut.s_arvalid &= ~ar;
        for (unsigned c = 0; c < clients; ++c) if (bit(b|r,c)) active[c].reset();
        if (sw) {
            transfer_in->consumed = true;
            expected_owner = transfer_in->to; ++total.switched;
        }
    }
    void totals() {
        for (unsigned s = 0; s < Steps; ++s) verify(media[s].returned,"model retained actual native/PHY debt");
        for (unsigned j = 0; j < NumOps; ++j) verify(flights[j].axi_paid,"model retained actual AXI debt");
        verify(!transfer_in && !pending[0] && !pending[1] && expected_owner == 0 &&
               dut.active_owner == 0 && !dut.switch_rsp_valid && !(dut.front_rsp_valid|dut.front_req_valid),
               "composition did not close both leases or exposed extra requester work");
        verify(total.aw == 2 && total.w == 2 && total.b == 2 && total.ar == 3 && total.r == 3 &&
               total.switches == 2 && total.switched == 2 && total.switch_overlap == 2 && total.same_tag_beat == 1 &&
               total.peer_before_old_ack == 1 && total.new_r_while_old_b == 2 && total.old_mux_consumed == 2,
               "actual independent progress, same-tag/beat or old-B handoff boundary was not exercised");
        verify(total.old_hold >= 11 && total.old_error_hold >= 11 && total.switch_hold >= 20 &&
               total.phy_ack_hold >= 12 && total.error_ack_hold >= 12,
               "physical, original response, or explicit control receipt holds missing");
        verify(total.front_req == std::array<unsigned,clients>{2,2,1} && total.front_rsp == total.front_req &&
               total.guard_req == std::array<unsigned,2>{4,1} && total.guard_rsp == total.guard_req &&
               total.native_req == 7 && total.native_rsp == 7 && total.phy_rd == 5 && total.phy_wr == 2 &&
               total.phy_rsp == 7 && total.phy_error == 1 && total.model_commits == 1 &&
               total.lane == std::array<unsigned,2>{4,3},
               "real two-client media and exact held handoff workload changed");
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
        std::cerr << "test_hbm3e_guard_owner_handoff: " << e.what() << '\n';
        return 1;
    }
}
