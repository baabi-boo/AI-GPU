// SPDX-License-Identifier: Apache-2.0
// Directed upper-only clean GETS through real NoC, directory, paired stock SRAM,
// registered P2 owner and guarded RS backing. Only the requesters/PHY are modeled.
#include "Vtb_p2_upper_clean_guarded_rs_soc_top.h"
#include "p2_golden_ref.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Wide = std::uint64_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
using ReqBits = std::array<std::uint32_t, 21>;
using RspBits = std::array<std::uint32_t, 19>;
using Op = p2_ref::CohReqOp;
using Rsp = p2_ref::CohRspOp;
using Grant = p2_ref::MoesiStable;
#include "p102_rs_codeword_ref.hpp"

constexpr unsigned Ports = 2, Lanes = 4, Hold = 8, PrefWay = 2;
constexpr unsigned Upper = 2, Rs = 1, None = std::numeric_limits<unsigned>::max();
constexpr unsigned ReadHit = 0, ReadFilled = 1, ReadError = 8;
constexpr unsigned EndpointHit = 0, EndpointFilled = 3, EndpointReadError = 11;
constexpr unsigned DirI = 0, DirS = 1, DirIS = 5, ReasonStorage = 5;
constexpr unsigned Act = 0, Pre = 1, Read = 2, Write = 3, Ref = 4;
constexpr Wide A = UINT64_C(0x2040), H = UINT64_C(0xffffffc0), Failed = UINT64_C(0xffffff40);
constexpr Wide FourGiB = UINT64_C(0x100000000);
constexpr unsigned CrossId = 0x52;
constexpr Op GetS = Op::COH_REQ_GETS;

constexpr bool bit(Wide value, unsigned pos) { return (value >> pos) & 1u; }
constexpr unsigned home(Wide addr) {
    const Wide group = addr >> 8;
    return unsigned((group ^ (group >> 4) ^ (group >> 9)) & 1u);
}
constexpr unsigned part(unsigned h) { return h == 0 ? 1 : 6; }
constexpr unsigned stripe(Wide addr) { return unsigned((addr >> 6) & 3u); }
constexpr unsigned set(Wide addr) { return unsigned((addr >> 7) & 3u); }
constexpr unsigned bank(Wide addr) { return set(addr) & 1u; }
constexpr unsigned upper_way = 2 * PrefWay + 1;
constexpr unsigned bank_row(Wide addr) { return (set(addr) / 2) * 8 + upper_way; }
constexpr Wide physical(unsigned lane, unsigned b, unsigned row, unsigned col) {
    return ((Wide(row) * 8 + b) * 64 + col) * 256 + 64 * lane;
}
static_assert(home(A) == 0 && home(H) == 1 && home(Failed) == 1 && H + 64 == FourGiB);
static_assert(stripe(A) == 1 && stripe(H) == 3 && stripe(Failed) == 1);
static_assert(bank(A) == 0 && bank_row(A) == 5 && bank(H) == 1 && bank_row(H) == 13);
static_assert(home(FourGiB + A) == home(A));

const Beat data_a = pattern(0x29), data_h = pattern(0xc1), data_f = pattern(0x74);

Code sram_code(const Beat& data) {
    Code result{};
    for (unsigned w = 0; w < 8; ++w) {
        Wide input = 0;
        for (unsigned b = 0; b < 8; ++b) {
            result[9*w+b] = data[8*w+b];
            input |= Wide(data[8*w+b]) << (8*b);
        }
        result[9*w+8] = p2_ref::hsiao_parity(input);
    }
    return result;
}

template <size_t N, class V> std::array<std::uint32_t, N> words(const V& v) {
    std::array<std::uint32_t, N> result{};
    for (unsigned i = 0; i < N; ++i) result[i] = v[i];
    return result;
}
template <size_t N, class V> void put_words(V& dst, const std::array<std::uint32_t, N>& values) {
    for (unsigned i = 0; i < N; ++i) dst[i] = values[i];
}
template <size_t N, class V> Wide field(const V& value, unsigned off, unsigned width) {
    const auto a = words<N>(value);
    return p2_ref::wide_get_bits(a.data(), a.size(), off, width);
}
template <size_t N, class V> Beat bytes_at(const V& value, unsigned off) {
    const auto a = words<N>(value);
    Beat result{};
    for (unsigned i = 0; i < result.size(); ++i)
        result[i] = Byte(p2_ref::wide_get_bits(a.data(), a.size(), off + 8*i, 8));
    return result;
}
p2_ref::Sector512 sector(const Beat& data) {
    p2_ref::Sector512 result{};
    for (unsigned i = 0; i < data.size(); ++i) result[i/8] |= Wide(data[i]) << (8*(i%8));
    return result;
}
Beat bytes(const p2_ref::Sector512& data) {
    Beat result{};
    for (unsigned i = 0; i < result.size(); ++i) result[i] = Byte(data[i/8] >> (8*(i%8)));
    return result;
}

enum class Scenario { Mounted, MediaError, WrongFirst };
enum class Kind { Fill, Hit, MediaError, Reject };
enum Stage : unsigned {
    Intake, Guard, MeshIn, MeshOut, SliceIn, OrderIssue, Lookup, OrderAlloc, Transient,
    StorageCmd, EndpointCmd, P2Req, BackReq, FgReq, Cas, PhyPay, FgPay, BackPay, TypedPay,
    BankReq, BankAck, EndpointRsp, StorageRsp, FinalDir, SliceRsp, OrderRetire, Eject, PublicPay, Steps
};

struct Trial {
    unsigned core, h, partition, packet_id, sector_mask;
    Wide addr;
    Op op;
    Kind kind;
    Beat input, backing;
    ReqBits offer{};
    bool release;
    std::array<unsigned, Steps> time{};
    std::optional<RspBits> held{};
    unsigned public_hold = 0, refused_hold = 0, dir_way = None, ord_slot = None;
    bool seen(Stage s) const { return time[s] != None; }
    bool prior(Stage s, unsigned cycle) const { return seen(s) && time[s] < cycle; }
    bool external_read() const { return kind == Kind::Fill || kind == Kind::MediaError; }
    bool real_bank() const { return kind == Kind::Fill || kind == Kind::Hit; }
    bool legal() const { return kind != Kind::Reject; }
    bool err() const { return kind == Kind::MediaError; }
    unsigned storage_status() const { return err() ? ReadError : kind == Kind::Hit ? ReadHit : ReadFilled; }
    unsigned endpoint_status() const { return err() ? EndpointReadError : kind == Kind::Hit ? EndpointHit : EndpointFilled; }
    Beat expected_data() const { return real_bank() ? backing : Beat{}; }
};
struct Flight { Trial* owner; unsigned token, due; Code code; };
struct DirEntry {
    Wide tag = 0;
    unsigned state = 0, owner = 0, sharers = 0, rrpv = 0;
    bool valid = false, dirty = false, tracked = false, poison = false;
    Wide payload() const {
        return (tag << 23) | (Wide(owner) << 18) | (Wide(sharers) << 2)
             | (Wide(dirty) << 1) | Wide(tracked);
    }
    bool canonical_invalid() const {
        return !tag && state == DirI && !owner && !sharers && !rrpv && !valid && !dirty && !tracked && !poison;
    }
};
template <class V> DirEntry dir_entry(const V& v) {
    return {field<3>(v,26,41),unsigned(field<3>(v,67,5)),unsigned(field<3>(v,21,5)),
        unsigned(field<3>(v,5,16)),unsigned(field<3>(v,1,2)),bool(field<3>(v,72,1)),
        bool(field<3>(v,4,1)),bool(field<3>(v,3,1)),bool(field<3>(v,0,1))};
}
struct ActiveOrder { Wide line; unsigned id, state; bool valid; };
ActiveOrder order_slot(Wide v) {
    return {(v>>13) & ((Wide(1)<<41)-1),unsigned((v>>5)&255),unsigned(v&31),bit(v,54)};
}
struct Meta {
    Wide tag;
    unsigned part, valid, dirty, parity;
    bool operator==(const Meta& other) const {
        return tag == other.tag && part == other.part && valid == other.valid &&
               dirty == other.dirty && parity == other.parity;
    }
};
Meta upper_meta(Wide addr, unsigned partition) {
    const auto tag = addr >> 9;
    auto bits = (tag<<7) | (partition<<4) | (Upper<<2);
    unsigned parity = 0;
    for (unsigned b = 0; bits; ++b, bits >>= 1) parity ^= unsigned(bits&1) << (b&1);
    return {tag, partition, Upper, 0, parity};
}

struct Counters {
    unsigned cycles = 0, checks = 0, declarations = 0, core_in = 0, core_out = 0, legal = 0, rejected = 0;
    unsigned public_hold = 0, guard = 0, mesh_in = 0, mesh_out = 0, slice_in = 0, slice_out = 0, eject = 0;
    unsigned sf_eval = 0, sf_hit = 0, order_issue = 0, order_alloc = 0, order_retire = 0;
    unsigned transient = 0, publish = 0, invalidate = 0, storage = 0, storage_results = 0;
    unsigned p2 = 0, backing = 0, foreground = 0, typed_read = 0;
    unsigned phy_reads = 0, phy_pay = 0, phy_errors = 0, read_lane_mask = 0;
    unsigned bank_write = 0, bank_read = 0, bank_ack = 0, refresh_mask = 0;
    unsigned closed_hold = 0, held_a_phy = 0, hold_a_after_retire = 0, warm_owner_denied = 0;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx, Scenario scenario)
        : d_(&ctx), scenario_(scenario), backing_code_{encode(data_a),encode(data_h),encode(data_f)} {
        d_.clk = 0; d_.reset = 1; d_.media_format_valid = 0; d_.media_format = 0;
        d_.rsp_out_ready = 0; d_.phy_cmd_ready = 15;
        // The frozen two-node requester fixture's original QoS program.
        d_.qos_cfg = (Wide(1)<<21) | (Wide(2)<<25) | (Wide(4)<<29) | (Wide(8)<<33)
                   | (Wide(16)<<13) | (Wide(128)<<1) | 1;
        Beat serial{};
        for (unsigned i = 0; i < serial.size(); ++i) serial[i] = Byte(i);
        const auto actual = encode(serial);
        const std::array<Byte,8> known{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        need(std::equal(known.begin(),known.end(),actual.begin()+64) && data_a != data_h,
             "independent RS reference or distinctive resident fixtures changed");
        step(6);
        for (unsigned s = 0; s < Ports; ++s) {
            meta_shadow_[s] = actual_meta(s);
            need(!meta_shadow_[s].valid && !meta_shadow_[s].dirty, "reset left resident sector metadata");
            for (unsigned sec = 0; sec < 2; ++sec)
                rows_[s][sec] = unpack<72>(d_.raw_codeword[s][sec]);
        }
        d_.reset = 0;
        step(1);
    }

    void run();

private:
    Vtb_p2_upper_clean_guarded_rs_soc_top d_;
    Scenario scenario_;
    const std::array<Code,3> backing_code_;
    Counters n_{};
    const char* phase_ = "reset";
    std::deque<Trial> jobs_;
    std::array<Trial*,Ports> offers_{}, core_owned_{}, slice_owned_{}, awaiting_bank_{};
    std::array<std::optional<Flight>,Lanes> flights_{};
    std::array<std::array<std::optional<unsigned>,8>,Lanes> open_rows_{};
    std::array<std::array<Code,2>,Ports> rows_{};
    std::array<Meta,Ports> meta_shadow_{};
    std::array<std::optional<DirEntry>,4> low_way_{};
    unsigned mount_write_ = 0, peer_paid_a_owed_ = 0, boundary_checks_ = 0;

    void need(bool okay, const char* message) {
        ++n_.checks;
        if (!okay) throw std::runtime_error(std::string(phase_)+" c"+std::to_string(n_.cycles)+": "+message);
    }
    void mark(Trial& t, Stage s) {
        need(!t.seen(s),"actual edge charged one transaction stage twice");
        t.time[s] = n_.cycles;
    }
    bool prior(const Trial& t, Stage s) const { return t.prior(s,n_.cycles); }
    void later(Trial& t, Stage next, Stage earlier, const char* message) {
        need(prior(t,earlier),message); mark(t,next);
    }
    Trial& slice(unsigned s) {
        auto* t = slice_owned_[s];
        need(t && t->legal() && t->h == s,"home slice activity lacked actual owner");
        return *t;
    }
    const Code& backing(const Trial& t) {
        need(t.external_read() && (t.addr == A || t.addr == H || t.addr == Failed),
             "unexpected real media demand outside modeled backing fixture");
        return backing_code_[t.addr == A ? 0u : t.addr == H ? 1u : 2u];
    }
    bool owed(const Trial& t) const {
        const auto& f = flights_[stripe(t.addr)];
        return f && f->owner == &t && t.seen(Cas) && !t.seen(PhyPay);
    }
    Meta actual_meta(unsigned s) const {
        return {d_.meta_tag[s],d_.meta_partition[s],d_.meta_valid[s],d_.meta_dirty[s],d_.meta_parity[s]};
    }
    void step(unsigned n) { while(n--) tick(); }
    template <class F> void until(F f, const char* message) {
        for (unsigned i=0;i<1500 && !f();++i) tick();
        need(f(),message);
    }

    void drive();
    void tick();
    void inspect_before_edges();
    void core_intake();
    void mesh_and_slice();
    void directory();
    void storage();
    void bank_edges();
    void physical_edges();
    void backing_edges();
    void core_output();
    Trial& offer(unsigned core, Wide addr, unsigned id, Kind kind, const Beat& backing_data,
                 bool hold = false, unsigned mask = Upper, Op op = GetS,
                 unsigned partition = None, const Beat& operand = {});
    void choose_format(unsigned format);
    void check_closed_offer(Trial& t);
    void take(Trial& t,bool hold=true);
    void mounted();
    void media_error();
    void wrong_first();
    void finish();
};

void Bench::drive() {
    for (unsigned c=0;c<Ports;++c)
        put_words(d_.req_in[c],offers_[c]?offers_[c]->offer:ReqBits{});
    d_.phy_cpl_valid=d_.phy_cpl_write=d_.phy_cpl_error=0;
    for (unsigned l=0;l<Lanes;++l) {
        d_.phy_cpl_token[l]=0;
        pack(d_.phy_cpl_rcode[l],Code{});
        const auto& f=flights_[l];
        if(!f || !f->owner->release || n_.cycles<f->due) continue;
        d_.phy_cpl_valid|=1u<<l;
        if(f->owner->err()) d_.phy_cpl_error|=1u<<l;
        d_.phy_cpl_token[l]=f->token;
        if(!f->owner->err()) pack(d_.phy_cpl_rcode[l],f->code);
    }
}
void Bench::inspect_before_edges() {
    need(n_.cycles<5000 && d_.configuration_ok && d_.backing_windows_ok && d_.storage_format==Rs &&
         !d_.core_protocol_fault&&!d_.mesh_deadlock&&!d_.mesh_ecc_ue&&!d_.unsupported_traffic&&!d_.forwarded_remote&&
         !d_.coherent_protocol_fault&&!d_.slice_parked&&!d_.lane_protocol_fault&&!d_.owner_protocol_fault&&
         !d_.backing_protocol_fault&&!d_.phy_protocol_fault&&!d_.guard_protocol_fault&&!d_.lane_guard_protocol_fault&&
         !d_.router_protocol_fault&&!d_.span_protocol_fault&&!d_.patrol_protocol_fault&&!d_.refresh_overdue,
         "real P2 mesh/storage/owner faults or unexpected wider transport");
    need(!(d_.legacy_slc_fill|d_.legacy_mshr_alloc|d_.legacy_mem_fill_valid|d_.snp_cmd_valid|
           d_.race_bypass_valid|d_.race_rsp_valid|d_.write_receipt_valid|
           d_.direct_issue|d_.direct_pay|d_.direct_offer|d_.direct_owed),
         "clean upper GETS generated legacy fill, snoop, race or write transport");
    need(bool(d_.media_open)==(mount_write_==Rs+1)&&bool(d_.media_format_fault)==(mount_write_==1),
         "actual registered format open/fault diverged from single modeled declaration");
    if(d_.media_format_valid&&d_.media_format_ready) {
        need(!mount_write_&&d_.media_format==(scenario_==Scenario::WrongFirst?0u:Rs),
             "accepted wrong or repeated media declaration");
        mount_write_=unsigned(d_.media_format)+1;
        ++n_.declarations;
    }

    unsigned occupied_cores=0;
    for(unsigned c=0;c<Ports;++c)if(const auto* t=core_owned_[c]) {
        occupied_cores|=1u<<c;
        need(!bit(d_.req_ready,c)&&prior(*t,Intake)&&!t->seen(PublicPay),
             "registered requester owner released or accepted a second request before real public pay");
        if(t->legal())need(bit(d_.actual_saved_home,c)==bool(t->h),"recorded home changed before core payment");
    }
    need(d_.core_busy==occupied_cores&&d_.accepted_local_hits==n_.guard,
         "public core owner or real mesh accounting disagrees with actual earlier edge");
    for(unsigned s=0;s<Ports;++s) {
        need(actual_meta(s)==meta_shadow_[s],"paired stock metadata changed outside its true full install");
        for(unsigned sec=0;sec<2;++sec)
            need(unpack<72>(d_.raw_codeword[s][sec])==rows_[s][sec],
                 "actual lower sibling or physical upper SRAM row changed outside expected write");
        auto* t=slice_owned_[s];
        const bool active=t&&prior(*t,OrderAlloc)&&!prior(*t,OrderRetire);
        unsigned present=0;
        for(unsigned q=0;q<2;++q) {
            const auto item=order_slot(d_.ord_active[s][q]);
            if(!item.valid)continue;
            ++present;
            need(active&&item.line==(t->addr>>7)&&item.id==t->packet_id&&
                 item.state==(t->kind==Kind::Hit?DirS:DirIS),
                 "actual order SRAM had unrelated/wrong line, ID or state");
            if(t->ord_slot==None)t->ord_slot=q;
            else need(t->ord_slot==q,"actual active order row moved");
        }
        need(present==unsigned(active),"real active order row did not follow actual alloc/retire");
    }

    // The passive named directory RAM views are the original slice0 sites.
    // Slice1 is checked at real write-enable, exact readback hit and bank rows.
    for(unsigned way=0;way<4;++way)if(low_way_[way]) {
        const auto& expected=*low_way_[way];
        need(bool(d_.dir_site_valid[0][way])==expected.valid&&
             d_.dir_site_state[0][way]==expected.state&&bool(d_.dir_site_poison[0][way])==expected.poison&&
             field<3>(d_.dir_site_codeword[0][way],0,64)==expected.payload()&&
             field<3>(d_.dir_site_codeword[0][way],64,8)==p2_ref::hsiao_parity(expected.payload()),
             "actual low directory SRAM data/state/parity disagreed with the captured way's update");
    }
}
void Bench::core_intake() {
    for(unsigned c=0;c<Ports;++c) {
        auto* t=offers_[c];
        if(!t)continue;
        need(words<21>(d_.req_in[c])==t->offer,"outstanding original typed core offer changed");
        if(!bit(d_.req_ready,c)) {
            ++t->refused_hold;
            continue;
        }
        need(!core_owned_[c]&&!bit(d_.core_busy,c)&&!bit(d_.actual_public_payment,c)&&
             (!t->legal()||d_.media_open),
             "actual core accepted same-edge reuse or crossed the closed fresh mount");
        mark(*t,Intake);
        core_owned_[c]=t;
        offers_[c]=nullptr; // d_.req_in remains unchanged until after the real edge.
        if(t->legal()) {
            need(!slice_owned_[t->h],"fixture's legal request collided with another actual home owner");
            slice_owned_[t->h]=t;
            ++n_.legal;
        } else ++n_.rejected;
        ++n_.core_in;
    }
}
void Bench::mesh_and_slice() {
    need(d_.actual_guarded_issue==d_.actual_mesh_req_in&&d_.actual_mesh_req_out==d_.actual_slice_accept,
         "actual guard/NIU request transfer lost the original real adapter edge");
    for(unsigned c=0;c<Ports;++c) {
        if(bit(d_.actual_guarded_issue,c)) {
            auto* t=core_owned_[c];
            need(t&&t->legal()&&t->h!=c&&bit(d_.actual_saved_home,c)==bool(t->h),
                 "local reject or incorrect physical requester/home reached real guard-to-NIU");
            later(*t,Guard,Intake,"guard issued before real original request intake");
            mark(*t,MeshIn);
            ++n_.guard; ++n_.mesh_in;
        }
        if(bit(d_.actual_core_ejection,c)) {
            auto* t=core_owned_[c];
            need(t&&t->legal()&&t->h!=c&&bit(d_.actual_saved_home,c)==bool(t->h),
                 "actual core ejection changed its registered requester/home or consumed an unowned record");
            later(*t,Eject,SliceRsp,"actual core ejection preceded original slice response");
            ++n_.eject;
        }
    }
    for(unsigned s=0;s<Ports;++s) {
        if(bit(d_.actual_slice_accept,s)) {
            auto& t=slice(s);
            later(t,MeshOut,MeshIn,"mesh destination consumed an unlaunched request");
            mark(t,SliceIn);
            ++n_.mesh_out; ++n_.slice_in;
        }
        if(bit(d_.actual_slice_response,s)) {
            auto& t=slice(s);
            need(d_.rsp_reason[s]==(t.err()?ReasonStorage:0)&&bit(d_.rsp_storage_valid,s)&&
                 d_.rsp_storage_status[s]==t.storage_status(),
                 "actual home slice lost distinct typed READ_FILLED/HIT/error status before NIU");
            later(t,SliceRsp,FinalDir,"slice response preceded accepted shared or invalidated directory update");
            ++n_.slice_out;
        }
    }
}
void Bench::directory() {
    for(unsigned s=0;s<Ports;++s) {
        if(bit(d_.ord_issue_valid&d_.ord_issue_ready,s)) {
            auto& t=slice(s);
            need(words<21>(d_.ord_issue_req[s])==t.offer,
                 "real queued post-hash record lost original full request, owner, data or partition");
            later(t,OrderIssue,SliceIn,"stock order issued an unaccepted NoC request");
            ++n_.order_issue;
        }
        if(bit(d_.sf_eval_valid&d_.sf_eval_ready,s)) {
            auto& t=slice(s);
            const bool hit=t.kind==Kind::Hit;
            const auto pre=dir_entry(d_.sf_eval_dir_entry[s]);
            t.dir_way=hit?d_.sf_eval_dir_way[s]:d_.sf_eval_alloc_way[s];
            need(t.dir_way<4&&bit(d_.sf_eval_dir_hit,s)==hit&&bit(d_.sf_eval_need_alloc,s)==!hit&&
                 !bit(d_.sf_eval_need_back_inv,s)&&pre.valid==hit&&pre.state==(hit?DirS:DirI)&&
                 !pre.owner&&!pre.dirty&&!pre.poison&&pre.sharers==(hit?(1u<<t.core):0u)&&
                 (!hit||pre.tag==(t.addr>>7)),
                 "original real directory did not select expected vacant or shared hit way");
            later(t,Lookup,OrderIssue,"snoop-filter evaluation was not from actual queued issue");
            ++n_.sf_eval; n_.sf_hit+=hit;
        }
        if(bit(d_.ord_alloc_valid,s)) {
            auto& t=slice(s);
            need(d_.ord_alloc_addr[s]==t.addr&&d_.ord_alloc_id[s]==t.packet_id&&
                 d_.ord_alloc_state[s]==(t.kind==Kind::Hit?DirS:DirIS),
                 "real order allocation changed address/ID/transient identity");
            later(t,OrderAlloc,Lookup,"allocated original order entry before actual lookup");
            ++n_.order_alloc;
        }
        if(bit(d_.ord_retire_valid,s)) {
            auto& t=slice(s);
            need(t.ord_slot<2&&order_slot(d_.ord_active[s][t.ord_slot]).valid&&
                 d_.ord_retire_addr[s]==t.addr&&d_.ord_retire_id[s]==t.packet_id,
                 "local order retire did not name its still-live actual row");
            later(t,OrderRetire,SliceRsp,"real order retired before slice-to-NIU response acceptance");
            ++n_.order_retire;
        }
        if(!bit(d_.dir_commit_valid&d_.dir_commit_ready,s)) {
            need(!d_.dir_way_wr_mask[s],"physical directory write without actual update handshake");
            continue;
        }
        auto& t=slice(s);
        const auto ent=dir_entry(d_.dir_commit_entry[s]);
        need(t.dir_way<4&&d_.dir_commit_way[s]==t.dir_way&&d_.dir_commit_addr[s]==t.addr&&
             d_.dir_way_wr_mask[s]==(1u<<t.dir_way),
             "actual directory update selected the wrong original full address or physical SRAM way");
        if(!t.seen(StorageRsp)) {
            need(t.external_read()&&ent.valid&&ent.state==DirIS&&ent.tag==(t.addr>>7)&&!ent.owner&&
                 !ent.sharers&&!ent.dirty&&!ent.poison&&ent.tracked,
                 "actual cold upper miss did not reserve a clean empty transient directory authority");
            later(t,Transient,Lookup,"directory transient before accepted actual prior lookup");
            ++n_.transient;
        } else {
            need(!t.external_read()||prior(t,Transient),"no true tentative directory authority to finish");
            if(t.err()) {
                need(ent.canonical_invalid(),"matched upper media failure left a valid/shared/poisoned directory authority");
                ++n_.invalidate;
            } else {
                need(ent.valid&&ent.state==DirS&&ent.tag==(t.addr>>7)&&!ent.owner&&ent.sharers==(1u<<t.core)&&
                     !ent.dirty&&!ent.poison&&ent.tracked&&!ent.rrpv,
                     "clean upper grant did not commit true forced-shared requester authority");
                ++n_.publish;
            }
            later(t,FinalDir,StorageRsp,"directory published success/error before paid typed storage");
        }
        if(s==0) {
            need((t.addr>>7)==(A>>7),"unexpected low directory site in bounded oracle");
            low_way_[t.dir_way]=ent;
        }
    }
}

void Bench::storage() {
    for(unsigned s=0;s<Ports;++s) {
        if(bit(d_.storage_cmd_valid,s)) {
            auto& t=slice(s);
            need(prior(t,Lookup)&&(!t.external_read()||prior(t,Transient))&&!t.seen(StorageCmd)&&
                 d_.storage_cmd_op[s]==unsigned(GetS)&&d_.storage_cmd_id[s]==t.packet_id&&
                 d_.storage_cmd_src_node[s]==t.core&&!bit(d_.storage_cmd_src_die,s)&&
                 d_.storage_cmd_addr[s]==t.addr&&d_.storage_cmd_partition[s]==t.partition&&
                 d_.storage_cmd_sector_mask[s]==Upper&&d_.storage_cmd_repl_way[s]==PrefWay&&
                 !bit(d_.storage_cmd_putm_authorized,s)&&unpack<64>(d_.storage_cmd_data[s])==Beat{},
                 "typed storage offer lost exact real read op, source, upper address/mask or trusted way");
            if(bit(d_.storage_cmd_ready,s)) { mark(t,StorageCmd); ++n_.storage; }
        }
        if(bit(d_.endpoint_cmd_valid&d_.endpoint_cmd_ready,s)) {
            auto& t=slice(s);
            later(t,EndpointCmd,StorageCmd,"actual paired-storage endpoint begun before typed owner acceptance");
        }
        if(bit(d_.endpoint_rsp_valid&d_.endpoint_rsp_ready,s)) {
            auto& t=slice(s);
            need(d_.endpoint_rsp_status[s]==t.endpoint_status()&&
                 (!t.real_bank()||prior(t,BankAck))&&(!t.external_read()||prior(t,TypedPay)),
                 "actual paired endpoint responded without its genuine storage/PHY prerequisite");
            later(t,EndpointRsp,EndpointCmd,"actual endpoint result without prior original command");
        }
        if(bit(d_.storage_rsp_valid,s)) {
            auto& t=slice(s);
            need(prior(t,EndpointRsp)&&!t.seen(StorageRsp)&&
                 d_.storage_rsp_status[s]==t.storage_status()&&d_.storage_rsp_op[s]==unsigned(GetS)&&
                 d_.storage_rsp_id[s]==t.packet_id&&d_.storage_rsp_src_node[s]==t.core&&
                 !bit(d_.storage_rsp_src_die,s)&&d_.storage_rsp_addr[s]==t.addr&&
                 d_.storage_rsp_partition[s]==t.partition&&d_.storage_rsp_sector_mask[s]==Upper&&
                 d_.storage_rsp_way[s]==(t.err()?0u:PrefWay)&&
                 !bit(d_.storage_rsp_dirty|d_.storage_rsp_ecc_ce|d_.storage_rsp_ecc_ue,s)&&
                 unpack<64>(d_.storage_rsp_data[s])==t.expected_data(),
                 "typed storage returned wrong original identity/status or fabricated SRAM ECC");
            if(bit(d_.storage_rsp_ready,s)) { mark(t,StorageRsp); ++n_.storage_results; }
        }
    }
}
void Bench::bank_edges() {
    for(unsigned s=0;s<Ports;++s) {
        auto* t=awaiting_bank_[s];
        need(d_.bank_rsp_valid[s]==(t?(1u<<bank(t->addr)):0u),
             "actual stock bank response did not acknowledge precisely the earlier bank");
        if(t) {
            const unsigned b=bank(t->addr);
            need(t->time[BankReq]+1==n_.cycles&&bool(bit(d_.bank_rsp_was_write[s],b))==(t->kind==Kind::Fill)&&
                 !d_.bank_rsp_was_scrub[s]&&d_.bank_rsp_set[s][b]==set(t->addr)&&
                 d_.bank_rsp_way[s][b]==upper_way&&
                 (t->kind==Kind::Fill||unpack<72>(d_.bank_rsp_rdata_cw[s][b])==sram_code(t->backing)),
                 "actual widened bank response changed selected upper physical way/type or clean read codeword");
            mark(*t,BankAck);
            awaiting_bank_[s]=nullptr;
            ++n_.bank_ack;
        }
        if(!d_.bank_req_valid[s]) {
            need(!bit(d_.commit_fire,s),"typed installation without an actual stock-bank write");
            continue;
        }
        auto& current=slice(s);
        const unsigned b=bank(current.addr);
        const bool write=current.kind==Kind::Fill;
        need(current.real_bank()&&!awaiting_bank_[s]&&prior(current,EndpointCmd)&&
             d_.bank_req_valid[s]==(1u<<b)&&d_.bank_req_write[s]==(write?(1u<<b):0u)&&
             !d_.bank_req_is_scrub[s]&&bit(d_.commit_fire,s)==write&&
             d_.bank_req_set[s][b]==set(current.addr)&&d_.bank_req_way[s][b]==upper_way&&
             d_.bank_req_row[s][b]==bank_row(current.addr),
             "cache accessed an unowned, duplicated, lower, or incorrect widened physical bank row");
        if(write) {
            const auto code=sram_code(current.backing);
            need(prior(current,TypedPay)&&!current.err()&&d_.bank_req_word_en[s][b]==255&&
                 unpack<72>(d_.bank_req_wdata_cw[s][b])==code,
                 "upper SRAM install was before actual matched media result or used the wrong complete codeword");
            rows_[s][1]=code;
            meta_shadow_[s]=upper_meta(current.addr,current.partition);
            ++n_.bank_write;
        } else {
            need(!current.seen(P2Req)&&actual_meta(s)==upper_meta(current.addr,current.partition),
                 "warm accepted upper SRAM read was not on exact existing shared line");
            ++n_.bank_read;
        }
        mark(current,BankReq);
        awaiting_bank_[s]=&current;
    }
}
void Bench::physical_edges() {
    for(unsigned l=0;l<Lanes;++l) {
        auto& f=flights_[l];
        if(bit(d_.phy_cpl_valid,l)) {
            need(f && f->owner && stripe(f->owner->addr)==l &&
                 f->owner->release && f->due<=n_.cycles && !f->owner->seen(PhyPay)&&
                 d_.phy_cpl_token[l]==f->token&&!bit(d_.phy_cpl_write,l)&&
                 bit(d_.phy_cpl_error,l)==f->owner->err()&&
                 unpack<72>(d_.phy_cpl_rcode[l])==(f->owner->err()?Code{}:f->code),
                 "modeled READ return did not carry actual accepted physical lane/token, type and data/error");
            if(bit(d_.phy_cpl_ready,l)) {
                later(*f->owner,PhyPay,Cas,"modeled completion without an earlier actual physical CAS");
                n_.phy_errors+=f->owner->err();
                ++n_.phy_pay;
                f.reset();
            }
        }
        if(!bit(d_.phy_cmd_valid&d_.phy_cmd_ready,l))continue;
        const unsigned op=d_.phy_cmd_op[l], b=d_.phy_cmd_bank[l], row=d_.phy_cmd_row[l], col=d_.phy_cmd_col[l];
        const unsigned token=d_.phy_cmd_token[l];
        const auto code=unpack<72>(d_.phy_cmd_wcode[l]);
        need(op<=Ref&&b<8&&op!=Write&&code==Code{},"upper-only modeled PHY observed a WRITE or unknown/data opcode");
        auto& open=open_rows_[l][b];
        if(op!=Read) {
            need(!token,"autonomous/timing PHY operation carried a data completion token");
            if(op==Act) {
                need(!open,"actual ACT on an already open modeled bank");
                open=row;
            } else if(op==Pre) {
                need(open.has_value(),"actual PRE on a closed modeled bank");
                open.reset();
            } else {
                need(!open,"actual per-bank REF without a closed selected modeled bank");
                n_.refresh_mask|=1u<<l;
            }
            continue;
        }
        const auto addr=physical(l,b,row,col);
        auto& t=slice(home(addr));
        need(!f&&open&&*open==row&&t.external_read()&&t.addr==addr&&stripe(t.addr)==l&&
             d_.media_open&&backing(t)==encode(t.backing),
             "genuine modeled CACHE READ lost full byte/stripe/bank/row/column or selected codeword");
        later(t,Cas,FgReq,"data CAS preceded actual guarded foreground READ");
        f=Flight{&t,token,n_.cycles+4,backing(t)};
        ++n_.phy_reads;n_.read_lane_mask|=1u<<l;
    }
}
void Bench::backing_edges() {
    for(unsigned s=0;s<Ports;++s) {
        const auto& oq=d_.p2_req[s];
        const auto& bq=d_.backing_req[s];
        const auto& br=d_.backing_rsp[s];
        const auto& rr=d_.p2_read_rsp[s];
        const bool p2=field<20>(oq,637,1), req=field<20>(bq,637,1), rsp=field<18>(br,570,1);
        const bool ret=field<18>(rr,570,1), fg=bit(d_.fg_req_valid,s), fr=bit(d_.fg_rsp_valid,s);
        if(!(p2||req||rsp||ret||fg||fr))continue;
        auto& t=slice(s);
        need(t.external_read()&&d_.media_open,"warm hit/local reject generated actual modeled backing traffic");
        const auto exact_request=[&](const auto& v) {
            return !field<20>(v,636,1)&&!field<20>(v,0,1)&&field<20>(v,628,8)==t.packet_id&&
                   field<20>(v,1,3)==t.partition&&field<20>(v,580,48)==t.addr&&
                   !field<20>(v,4,64)&&bytes_at<20>(v,68)==Beat{};
        };
        const auto exact_return=[&](const auto& v) {
            return field<18>(v,1,1)==unsigned(t.err())&&field<18>(v,0,1)==unsigned(t.err())&&
                   field<18>(v,562,8)==t.packet_id&&field<18>(v,514,48)==t.addr&&
                   bytes_at<18>(v,2)==t.expected_data();
        };
        if(p2) {
            need(exact_request(oq)&&prior(t,EndpointCmd)&&!t.seen(P2Req),
                 "original typed READ changed owner/full byte address, partition or payload");
            if(bit(d_.p2_req_ready,s)){mark(t,P2Req);++n_.p2;}
        }
        if(req) {
            need(exact_request(bq)&&prior(t,P2Req)&&!t.seen(BackReq),
                 "registered P2 owner changed its actual captured READ");
            if(bit(d_.backing_req_ready,s)){mark(t,BackReq);++n_.backing;}
        }
        if(fg) {
            need(prior(t,BackReq)&&!t.seen(FgReq)&&!bit(d_.fg_req_write,s)&&
                 d_.fg_req_beat[s]==(t.addr>>6)&&d_.fg_req_tag[s]==t.packet_id&&
                 !d_.fg_req_strobe[s]&&unpack<64>(d_.fg_req_data[s])==Beat{},
                 "actual P97 foreground request aliased upper beat, operation, tag or partition source");
            if(bit(d_.fg_req_ready,s)){mark(t,FgReq);++n_.foreground;}
        }
        if(fr) {
            need(prior(t,PhyPay)&&!t.seen(FgPay)&&!bit(d_.fg_rsp_write,s)&&
                 bit(d_.fg_rsp_error,s)==t.err()&&!bit(d_.fg_rsp_corrected,s)&&
                 d_.fg_rsp_tag[s]==t.packet_id&&unpack<64>(d_.fg_rsp_data[s])==t.expected_data(),
                 "real guarded result reused wrong PHY credit or fabricated correction/error");
            if(bit(d_.fg_rsp_ready,s))mark(t,FgPay);
        }
        if(rsp) {
            need(exact_return(br)&&prior(t,FgPay)&&!t.seen(BackPay),
                 "backing packed READ lost exact data or ordinary modeled error");
            if(bit(d_.backing_rsp_ready,s))mark(t,BackPay);
        }
        if(ret) {
            need(exact_return(rr)&&prior(t,BackPay)&&!t.seen(TypedPay),
                 "registered typed READ disagreed with paid original backing record");
            if(bit(d_.p2_read_rsp_ready,s)){mark(t,TypedPay);++n_.typed_read;}
        }
    }
}
void Bench::core_output() {
    for(unsigned c=0;c<Ports;++c) {
        auto* t=core_owned_[c];
        const auto packed=words<19>(d_.rsp_out[c]);
        const auto r=p2_ref::unpack_coh_rsp(packed.data(),packed.size(),0);
        const bool paid=r.valid&&bit(d_.rsp_out_ready,c);
        need(bit(d_.actual_public_payment,c)==paid,
             "public core result observation disagreed with actual handshaking");
        if(t&&t->held)need(r.valid&&packed==*t->held,"held exact whole public core result changed or withdrew");
        if(!r.valid)continue;
        need(t&&prior(*t,Intake)&&!t->seen(PublicPay)&&
             (t->legal()?(prior(*t,SliceRsp)&&prior(*t,Eject)&&prior(*t,OrderRetire)):!t->seen(Guard)),
             "core result had no exact old owner or preceded actual typed ejection/local order retire");
        const auto expected_op=!t->legal()?Rsp::COH_RSP_ERR:t->err()?Rsp::COH_RSP_NACK:Rsp::COH_RSP_DATA_S;
        need(r.dst_node==c&&r.src_node==(t->legal()?t->h:0u)&&r.txn_id==t->packet_id&&
             r.addr==t->addr&&r.sector_mask==t->sector_mask&&r.rsp_op==expected_op&&
             r.grant_state==(t->real_bank()?Grant::MOESI_S:Grant::MOESI_I)&&
             bytes(r.data)==t->expected_data()&&!r.dirty&&!r.ecc_ce&&!r.ecc_ue&&r.poison==!t->legal(),
             "core result lost whole address/ID/physical source or conflated local poison, media NACK, and clean DATA_S");
        if(paid) {
            mark(*t,PublicPay);t->held.reset();++n_.core_out;
            if(t->legal()) {need(slice_owned_[t->h]==t,"public completion consumed the wrong home owner");slice_owned_[t->h]=nullptr;}
            core_owned_[c]=nullptr;
        } else { t->held=packed;++t->public_hold;++n_.public_hold; }
    }
}
void Bench::tick() {
    d_.clk=0;drive();d_.eval();
    if(!d_.reset) {
        inspect_before_edges();
        core_intake();
        mesh_and_slice();
        directory();
        physical_edges();
        backing_edges();
        bank_edges();
        storage();
        core_output();
    }
    d_.clk=1;d_.eval();++n_.cycles;
    d_.clk=0;drive();d_.eval();
}

Trial& Bench::offer(unsigned c, Wide addr, unsigned id, Kind kind, const Beat& backing_data,
                    bool hold, unsigned mask, Op op, unsigned partition, const Beat& operand) {
    need(c<Ports&&!offers_[c]&&id<256,"test tried to replace actual pending public request");
    const unsigned h=home(addr);
    Trial t{};
    t.core=c;t.h=h;t.partition=partition==None?part(h):partition;t.packet_id=id;
    t.sector_mask=mask;t.addr=addr;t.op=op;t.kind=kind;t.input=operand;t.backing=backing_data;t.release=!hold;
    t.time.fill(None);
    p2_ref::CohReq r;
    r.valid=true;r.txn_id=Byte(t.packet_id);r.src_node=Byte(t.core);r.src_die=0;r.op=t.op;
    r.addr=t.addr;r.sector_mask=Byte(t.sector_mask);r.mig_part_id=Byte(t.partition);
    r.amo_op=p2_ref::L2AmoOp::L2_AMO_NONE;r.dtype=p2_ref::L2Dtype::L2_DTYPE_INT32;
    r.wdata=sector(t.input);r.qos=1;
    p2_ref::pack_coh_req(t.offer.data(),t.offer.size(),0,r);
    jobs_.push_back(t);
    offers_[c]=&jobs_.back();
    drive();d_.eval();
    return jobs_.back();
}
void Bench::choose_format(unsigned format) {
    d_.media_format=format;d_.media_format_valid=1;d_.eval();
    until([&]{return n_.declarations==1;},"actual selected declaration never accepted");
    d_.media_format_valid=0;d_.eval();
    need(bool(d_.media_open)==(format==Rs)&&bool(d_.media_format_fault)==(format!=Rs)&&!d_.media_format_ready,
         "RS mount declaration did not establish the exact one-shot profile");
}
void Bench::check_closed_offer(Trial& t) {
    need(t.legal()&&offers_[t.core]==&t&&!t.seen(Intake)&&!bit(d_.req_ready,t.core)&&
         words<21>(d_.req_in[t.core])==t.offer&&!d_.media_open&&!d_.actual_guarded_issue&&
         !d_.actual_mesh_req_in&&!d_.actual_mesh_req_out&&!d_.actual_slice_accept&&
         !d_.actual_slice_response&&!d_.actual_core_ejection&&!d_.storage_cmd_valid&&!d_.endpoint_cmd_valid&&
         !d_.fg_req_valid&&!d_.commit_fire&&!n_.phy_reads&&!n_.phy_pay&&!d_.core_protocol_fault,
         "closed mount admitted exact clean upper input or generated downstream demand");
    ++n_.closed_hold;
}
void Bench::take(Trial& t,bool hold) {
    until([&]{return t.held.has_value();},"expected actual public core result never reached hold");
    const auto head=*t.held;
    if(hold)for(unsigned i=0;i<Hold;++i) {
        need(t.held&&*t.held==head&&core_owned_[t.core]==&t&&!t.seen(PublicPay)&&
             !bit(d_.rsp_out_ready,t.core)&&!bit(d_.req_ready,t.core),
             "actual held core result was revoked before public acceptance");
        tick();
    }
    need(!bit(d_.rsp_out_ready,t.core)&&!t.seen(PublicPay),"fixture tried to pay a non-owned core result");
    d_.rsp_out_ready|=1u<<t.core;d_.eval();
    tick();
    d_.rsp_out_ready&=~(1u<<t.core); d_.eval();
    need(t.seen(PublicPay)&&!core_owned_[t.core]&&!t.held,"true held public result failed to pay");
}
void Bench::mounted() {
    phase_="immutable true crossed core1/A upper GETS stays denied before real RS mount";
    auto& a=offer(1,A,CrossId,Kind::Fill,data_a,true);
    for(unsigned i=0;i<Hold;++i){check_closed_offer(a);tick();}
    choose_format(Rs);
    phase_="hold actual older A stripe1 READ token while core0/high-home1 same-ID peer progresses";
    until([&]{return owed(a);},"older A physical token never became actually owed");
    const auto a_token=flights_[stripe(A)]->token;
    const auto a_capture=a.time[Cas];
    for(unsigned i=0;i<Hold;++i) {
        need(owed(a)&&flights_[stripe(A)]->token==a_token&&!bit(d_.phy_cpl_valid,stripe(A))&&
             a.ord_slot<2&&!a.seen(StorageRsp)&&!a.seen(BankReq)&&
             bit(d_.owner_busy&d_.owner_backing_owed,home(A))&&core_owned_[1]==&a,
             "genuine unpaid older A READ lost actual bank/route/order debt or made early storage progress");
        ++n_.held_a_phy;
        tick();
    }
    auto& h=offer(0,H,CrossId,Kind::Fill,data_h);
    until([&]{return h.held.has_value();},"younger actual high peer could not return while A remained owed");
    need(H+64==FourGiB&&h.time[PhyPay]<n_.cycles&&owed(a)&&flights_[stripe(A)]->token==a_token&&
         !a.seen(PhyPay)&&!a.seen(StorageRsp)&&!a.seen(PublicPay)&&core_owned_[1]==&a&&
         h.packet_id==a.packet_id&&h.h!=a.h&&h.core!=a.core&&d_.core_busy==3&&
         !bit(d_.actual_public_payment,1)&&actual_meta(1)==upper_meta(H,6)&&
         unpack<72>(d_.raw_codeword[1][1])==sram_code(data_h),
         "younger equal-ID peer did not own an independent real high upper install and result");
    for(unsigned i=0;i<Hold;++i) {
        need(owed(a)&&flights_[stripe(A)]->token==a_token&&!a.release&&core_owned_[0]==&h&&h.held&&
             !a.seen(StorageRsp)&&!a.seen(PublicPay),"younger public result hold spent/replaced the older physical debt");
        ++n_.held_a_phy;
        tick();
    }
    take(h,false);
    need(owed(a)&&flights_[stripe(A)]->token==a_token&&a.time[Cas]==a_capture&&
         h.time[PublicPay]<n_.cycles&&!a.seen(PhyPay)&&core_owned_[1]==&a,
         "actual high peer public payment preceded neither older true physical return nor original A payment");
    ++peer_paid_a_owed_;
    a.release=true;

    phase_="keep original core1 ownership after local order retire, while later same-upper A warms only after pay";
    until([&]{return a.held.has_value();},"older A actual filled shared terminal missing");
    need(a.time[OrderRetire]<n_.cycles&&order_slot(d_.ord_active[0][a.ord_slot]).valid==false&&
         !a.seen(PublicPay)&&core_owned_[1]==&a&&bit(d_.core_busy,1),
         "bench did not separate earlier real local order retirement from current public requester owner");
    auto& near=offer(1,A,0x71,Kind::Hit,data_a);
    for(unsigned i=0;i<Hold;++i) {
        need(offers_[1]==&near&&words<21>(d_.req_in[1])==near.offer&&!bit(d_.req_ready,1)&&
             !near.seen(Intake)&&a.held&&!a.seen(PublicPay)&&bit(d_.core_busy,1)&&
             !order_slot(d_.ord_active[0][a.ord_slot]).valid,
             "same-core prospective warm upper request escaped held original public owner");
        ++n_.hold_a_after_retire;
        tick();
    }
    take(a,false);
    n_.warm_owner_denied=near.refused_hold;
    need(!near.seen(Intake)&&offers_[1]==&near&&!order_slot(d_.ord_active[0][a.ord_slot]).valid,
         "same-edge warm admission reused old held owner");
    until([&]{return near.seen(Intake);},"warm exact A never accepted after old actual core payment");
    need(a.time[PublicPay]<near.time[Intake]&&n_.phy_reads==2&&n_.typed_read==2,
         "warm A did not start strictly later or earlier real physical reads did not settle");
    take(near);
    phase_="same high upper row also serves genuine shared warm hit without external PHY";
    auto& h_warm=offer(0,H,0x72,Kind::Hit,data_h);
    take(h_warm);
    need(!near.seen(Cas)&&!h_warm.seen(Cas)&&near.seen(BankAck)&&h_warm.seen(BankAck)&&
         n_.phy_reads==2&&n_.phy_pay==2&&n_.typed_read==2&&
         actual_meta(0)==upper_meta(A,1)&&actual_meta(1)==upper_meta(H,6),
         "true upper warm SRAM hit did not preserve independent upper row/metadata and bypass modeled PHY");

    phase_="refuse lower and unsupported fields before all actual NoC/slice/data ownership";
    auto& lower=offer(1,0x2000,0x80,Kind::Reject,{},false,1);
    take(lower);
    auto& both=offer(1,A,0x81,Kind::Reject,{},false,3);
    take(both,false);
    auto& puts=offer(1,A,0x82,Kind::Reject,{},false,Upper,Op::COH_REQ_PUTS);
    take(puts,false);
    auto& putm=offer(1,A,0x83,Kind::Reject,{},false,Upper,Op::COH_REQ_PUTM);
    take(putm,false);
    auto& getm=offer(1,A,0x84,Kind::Reject,{},false,Upper,Op::COH_REQ_GETM);
    take(getm,false);
    auto& wrong_part=offer(0,H,0x85,Kind::Reject,{},false,Upper,GetS,1);
    take(wrong_part,false);
    auto& nonzero=offer(1,A,0x86,Kind::Reject,{},false,Upper,GetS,1,pattern(0x96));
    take(nonzero,false);
    auto& at_end=offer(1,0x2840,0x87,Kind::Reject,{});
    take(at_end,false);++boundary_checks_;
    auto& alias=offer(1,FourGiB+A,0x88,Kind::Reject,{});
    take(alias,false);++boundary_checks_;
}
void Bench::media_error() {
    phase_="mounted real high-upper media READ error, not a manufactured SRAM UE";
    choose_format(Rs);
    auto& f=offer(0,Failed,0x63,Kind::MediaError,data_f,true);
    until([&]{return owed(f);},"actual high-upper failing READ never incurred a real PHY token");
    const unsigned token=flights_[stripe(Failed)]->token;
    for(unsigned i=0;i<Hold;++i) {
        need(owed(f)&&flights_[stripe(Failed)]->token==token&&!bit(d_.phy_cpl_valid,stripe(Failed))&&
             f.seen(Transient)&&f.ord_slot<2&&!f.seen(StorageRsp)&&!f.seen(BankReq)&&!f.held,
             "modeled unpaid matching upper media token installed SRAM or sent an early result");
        tick();
    }
    f.release=true;
    take(f);
    need(f.seen(PhyPay)&&f.seen(TypedPay)&&f.seen(FinalDir)&&f.seen(OrderRetire)&&
         !f.seen(BankReq)&&!f.seen(BankAck)&&n_.bank_write==0&&n_.bank_read==0&&n_.invalidate==1&&
         !d_.meta_valid[0]&&!d_.meta_valid[1]&&!d_.slice_parked,
         "matched upper read failed to retain no-install/real directory invalidation and typed NACK distinctions");
}
void Bench::wrong_first() {
    phase_="closed legal upper request immutably denied while malformed local ERR is independently accepted";
    auto& a=offer(1,A,CrossId,Kind::Fill,data_a,true);
    for(unsigned i=0;i<Hold;++i){check_closed_offer(a);tick();}
    auto& rejected=offer(0,0xffffff80,0x69,Kind::Reject,{},false,1);
    until([&]{return rejected.held.has_value();},"malformed cold lower offer never earned a local ERR");
    for(unsigned i=0;i<Hold;++i){check_closed_offer(a);tick();}
    take(rejected,false);
    check_closed_offer(a);
    choose_format(0);
    n_.refresh_mask=0; // Count actual refreshes after the invalid declaration locks.
    d_.media_format=Rs;d_.media_format_valid=1;d_.eval();
    phase_="wrong-first lock prevents actual demand on all positive interfaces, keeps autonomous refresh";
    for(unsigned i=0;i<Hold||n_.refresh_mask!=15;++i) {
        need(i<1200&&!d_.media_format_ready&&d_.media_format_fault&&n_.declarations==1,
             "wrong first was retried or lacked bounded autonomous real REF on all lanes");
        check_closed_offer(a);tick();
    }
    need(!a.seen(Intake)&&!a.seen(Guard)&&n_.rejected==1&&n_.core_out==1&&n_.core_in==1&&
         !d_.actual_public_payment&&n_.refresh_mask==15&&offers_[1]==&a,
         "cold result or legal stable denied packet reached nonlocal demand");
}
void Bench::finish() {
    step(Hold);
    const bool good=scenario_==Scenario::Mounted,cold=scenario_==Scenario::WrongFirst;
    const unsigned expected_legal=good?4:cold?0:1, expected_local=good?9:cold?1:0;
    const unsigned expected_rd=good?2:cold?0:1;
    need(!core_owned_[0]&&!core_owned_[1]&&!offers_[0]&&(cold?offers_[1]!=nullptr:!offers_[1])&&
         !slice_owned_[0]&&!slice_owned_[1]&&!awaiting_bank_[0]&&!awaiting_bank_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();})&&
         n_.declarations==1&&n_.core_in==n_.core_out&&n_.core_in==expected_legal+expected_local&&
         n_.legal==expected_legal&&n_.rejected==expected_local&&n_.guard==expected_legal&&
         n_.guard==n_.mesh_in&&n_.mesh_in==n_.mesh_out&&n_.mesh_out==n_.slice_in&&n_.slice_in==n_.slice_out&&
         n_.slice_out==n_.eject&&n_.order_issue==expected_legal&&n_.order_alloc==n_.order_issue&&
         n_.order_retire==n_.order_issue&&n_.sf_eval==n_.order_issue&&n_.storage==n_.storage_results&&
         n_.storage==expected_legal&&n_.phy_reads==expected_rd&&n_.phy_pay==expected_rd&&
         n_.p2==expected_rd&&n_.backing==expected_rd&&n_.foreground==expected_rd&&n_.typed_read==expected_rd&&
         n_.bank_ack==n_.bank_read+n_.bank_write&&n_.bank_write==(good?2u:0u)&&n_.bank_read==(good?2u:0u)&&
         n_.sf_hit==(good?2u:0u)&&n_.transient==expected_rd&&n_.publish==(good?4u:0u)&&
         n_.invalidate==unsigned(!cold&&!good)&&n_.phy_errors==unsigned(!cold&&!good)&&
         n_.read_lane_mask==(good?10u:cold?0u:2u)&&peer_paid_a_owed_==unsigned(good)&&
         n_.hold_a_after_retire==(good?Hold:0u)&&n_.held_a_phy==(good?2u*Hold:0u)&&
         n_.warm_owner_denied==(good?Hold+1:0u)&&boundary_checks_==(good?2u:0u)&&
         n_.closed_hold>=(good||cold?Hold:0u),
         "actual crossed/core/order/bank/backing and closed/local-only scenario ledger did not reconcile");
    std::cout<<"PASS p2_upper_clean_guarded_rs_soc_"
             <<(good?"mounted":cold?"wrong_first":"upper_media_error")
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" declarations="<<n_.declarations
             <<" core_accept="<<n_.core_in<<" core_pay="<<n_.core_out<<" legal="<<n_.legal
             <<" local_err="<<n_.rejected<<" public_hold="<<n_.public_hold<<" guard_issue="<<n_.guard
             <<" mesh_req_in="<<n_.mesh_in<<" mesh_req_out="<<n_.mesh_out<<" slice_accept="<<n_.slice_in
             <<" slice_response="<<n_.slice_out<<" core_eject="<<n_.eject
             <<" order_issue="<<n_.order_issue<<" order_alloc="<<n_.order_alloc<<" order_retire="<<n_.order_retire
             <<" sf_eval="<<n_.sf_eval<<" sf_hit="<<n_.sf_hit<<" transient="<<n_.transient
             <<" shared_commit="<<n_.publish<<" media_invalidate="<<n_.invalidate
             <<" storage_issue="<<n_.storage<<" storage_result="<<n_.storage_results
             <<" p2_read="<<n_.p2<<" backing_read="<<n_.backing<<" foreground_read="<<n_.foreground
             <<" typed_read="<<n_.typed_read<<" phy_read="<<n_.phy_reads<<" phy_pay="<<n_.phy_pay
             <<" phy_error="<<n_.phy_errors<<" phy_read_lanes="<<n_.read_lane_mask
             <<" bank_write="<<n_.bank_write<<" bank_read="<<n_.bank_read<<" bank_ack="<<n_.bank_ack
             <<" refresh_mask="<<n_.refresh_mask<<" closed_hold="<<n_.closed_hold
             <<" older_phy_hold="<<n_.held_a_phy<<" peer_public_paid_older_phy_owed="<<peer_paid_a_owed_
             <<" old_public_hold_after_order_retire="<<n_.hold_a_after_retire
             <<" warm_pending_denied="<<n_.warm_owner_denied<<" exact_window_denials="<<boundary_checks_
             <<" high_exclusive_end="<<(good?H+64:0)<<'\n';
    d_.final();
}
void Bench::run() {
    if(scenario_==Scenario::Mounted)mounted();
    else if(scenario_==Scenario::MediaError)media_error();
    else wrong_first();
    finish();
}
} // namespace

int main(int argc,char** argv) {
    Scenario mode=Scenario::Mounted;
    if(argc==2) {
        const std::string flag(argv[1]);
        if(flag=="--upper-media-error")mode=Scenario::MediaError;
        else if(flag=="--wrong-first")mode=Scenario::WrongFirst;
        else {std::cerr<<"unknown P129 fixture mode "<<flag<<'\n';return 2;}
    } else if(argc!=1)return 2;
    try {
        VerilatedContext ctx;ctx.commandArgs(argc,argv);
        Bench b(ctx,mode);b.run();return 0;
    } catch(const std::exception& e) {
        std::cerr<<"FAIL p2_upper_clean_guarded_rs_soc "<<e.what()<<'\n';
        return 1;
    }
}
