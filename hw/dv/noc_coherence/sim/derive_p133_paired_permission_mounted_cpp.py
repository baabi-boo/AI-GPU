#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the pinned P131 real mesh/PHY oracle onto the exact P133 mounted ABI."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

SOURCE = "tb_p2_disjoint_clean_guarded_rs_soc_top.cpp"
SOURCE_SHA256 = "a9e382d207bd138d36fceb9637dd3fcddc8340852e5722f6decd8799280e0add"
TARGET = "tb_p2_clean_paired_permission_guarded_rs_soc_top.cpp"
LITERALS = (
    ("active P133 header and scoped output",
     r'''// Disjoint lower/upper clean GETS and PUTS through real NoC and directory,
// paired stock SRAM, registered P2 owner and modeled guarded RS backing.
#include "Vtb_p2_disjoint_clean_guarded_rs_soc_top.h"''',
     r'''// The same physical line holds two clean permissions through real P2 mesh,
// stock order, paired data SRAM, P132 ECC directory and modeled RS backing.
#include "Vtb_p2_clean_paired_permission_guarded_rs_soc_top.h"'''),
    ("real paid P132 and storage status, not old SF coherence reason",
     r'''            need(d_.rsp_reason[s]==t.slice_reason()&&bit(d_.rsp_storage_valid,s)==t.storage_read()&&
                 d_.rsp_storage_status[s]==(t.storage_read()?t.storage_status():0u)&&
                 (!t.releasing()||(!t.seen(StorageCmd)&&!t.seen(EndpointCmd)&&!t.seen(P2Req)&&
                  !t.seen(BankReq)&&!t.seen(Cas)&&(!t.release_denied()||!t.seen(FinalDir)))),
                 "home response conflated directory-only release/denial with typed storage or skipped real provenance");
            later(t,SliceRsp,t.release_denied()?Lookup:FinalDir,
                  "slice response preceded required real directory commit or denied lookup");''',
     r'''            need(bit(d_.rsp_dir_paid,s)&&d_.rsp_dir_status[s]==t.dir_status()&&bit(d_.rsp_storage_paid,s)==t.real_bank()&&
                 d_.rsp_storage_status[s]==(t.real_bank()?t.storage_status():0u)&&
                 (!t.releasing()||(!t.seen(StorageCmd)&&!t.seen(EndpointCmd)&&!t.seen(P2Req)&&
                                  !t.seen(BankReq)&&!t.seen(Cas)))&&
                 (t.dir_status()==DirNotReader||t.time[DirectoryPay]+1<n_.cycles),
                 "slice result skipped paid storage+directory authority, separate FINALIZE or metadata-only PUTS");
            later(t,SliceRsp,DirectoryPay,"actual slice result preceded accepted original typed directory terminal");'''),
    ("actual coordinator storage boundary equals observed stable CHILD ready/valid",
     r'''void Bench::storage() {
    for(unsigned s=0;s<Ports;++s) {''',
     r'''void Bench::storage() {
    need((d_.storage_cmd_valid&d_.storage_cmd_ready)==d_.coordinator_storage_take&&
         (d_.storage_rsp_valid&d_.storage_rsp_ready)==d_.coordinator_storage_pay,
         "real storage and coordinator accepted different typed boundary edges");
    for(unsigned s=0;s<Ports;++s) {'''),
    ("paid command after actual order stage instead of removed SF",
     r'''            need(t.storage_read()&&prior(t,Lookup)&&(!t.cold_dir()||prior(t,Transient))&&!t.seen(StorageCmd)&&''',
     r'''            need(t.real_bank()&&prior(t,OrderIssue)&&!t.seen(StorageCmd)&&!t.seen(DirCmd)&&'''),
    ("storage accepts actual selected bit6 on either home",
     r'''                 d_.storage_cmd_sector_mask[s]==t.sector_mask&&t.sector_mask==clean_mask(s)&&''',
     r'''                 d_.storage_cmd_sector_mask[s]==t.sector_mask&&t.sector_mask==(1u<<sector_index(t.addr))&&'''),
    ("actual storage return old ownership precedes real directory acquire",
     r'''            need(t.storage_read()&&prior(t,EndpointRsp)&&!t.seen(StorageRsp)&&''',
     r'''            need(t.real_bank()&&prior(t,EndpointRsp)&&!t.seen(StorageRsp)&&!t.seen(DirCmd)&&'''),
    ("storage result exact bit6 and match independent storage logical way",
     r'''                 t.sector_mask==clean_mask(s)&&
                 d_.storage_rsp_way[s]==(t.err()?0u:PrefWay)&&''',
     r'''                 t.sector_mask==(1u<<sector_index(t.addr))&&d_.storage_rsp_way[s]==PrefWay&&'''),
    ("actual bank selected half follows true bit6 on this physical home",
     r'''             sector_index(current.addr)==s&&current.sector_mask==clean_mask(s)&&''',
     r'''             current.sector_mask==(1u<<sector_index(current.addr))&&'''),
    ("only selected stock data row is physically written while live sibling survives",
     r'''            rows_[s][sector_index(current.addr)]=code;
            meta_shadow_[s]=selected_meta(current.addr,current.partition);''',
     r'''            const auto old=actual_meta(s);
            need(!(old.valid&current.sector_mask)&&(!old.valid||(old.tag==current.addr>>9&&old.part==current.partition)),
                 "clean paired install replaced a live or foreign data sector instead of extending the actual line");
            rows_[s][sector_index(current.addr)]=code;
            meta_shadow_[s]=expected_meta(current.addr,current.partition,old.valid|current.sector_mask);'''),
    ("warm actual bank reads require selected valid bit without dropping retained sibling",
     r'''            need(!current.seen(P2Req)&&actual_meta(s)==selected_meta(current.addr,current.partition),
                 "warm accepted SRAM read was not on the exact existing shared sector/partition");''',
     r'''            const auto old=actual_meta(s);
            need(!current.seen(P2Req)&&(old.valid&current.sector_mask)&&
                 old==expected_meta(current.addr,current.partition,old.valid),
                 "warm paired data read did not address an actual retained selected bit of the original line");'''),
    ("count actual accepted DATA_S separately from metadata-only pay",
     r'''            n_.release_ack+=t->release_ok(); n_.release_nack+=t->release_denied();''',
     r'''            n_.shared+=unsigned(t->real_bank());n_.release_ack+=t->release_ok();n_.release_nack+=t->release_denied();'''),
    ("actual stock order and real permission stage replace old SF work",
     r'''        directory();
        physical_edges();''',
     r'''        order_edges();
        permission_edges();
        physical_edges();'''),
    ("closed media+initialization cannot transfer real metadata or storage",
     r'''         !d_.fg_req_valid&&!d_.commit_fire&&!n_.phy_reads&&!n_.phy_pay&&!d_.core_protocol_fault,''',
     r'''         !d_.fg_req_valid&&!d_.commit_fire&&!d_.ord_req_take&&!d_.ord_issue_take&&!d_.dir_cmd_valid&&
         !n_.phy_reads&&!n_.phy_pay&&!d_.core_protocol_fault,'''),
)

SPANS = (
    ("independent mounted geometry", r'''constexpr unsigned Ports = 2''', r'''Code sram_code(''',
     r'''constexpr unsigned Ports = 2, Lanes = 4, Hold = 8, PrefWay = 2;
constexpr unsigned Rs = 1, None = std::numeric_limits<unsigned>::max();
constexpr unsigned ReadHit = 0, ReadFilled = 1;
constexpr unsigned EndpointHit = 0, EndpointFilled = 3;
constexpr unsigned DirIS = 5, DirSI = 17;
constexpr unsigned DirApplied = 0, DirAlready = 1, DirNotReader = 6;
constexpr unsigned Act = 0, Pre = 1, Read = 2, Write = 3, Ref = 4;
constexpr Wide A = 0x2000, U = 0x2040, H = 0xffffffc0, FourGiB = UINT64_C(0x100000000);
constexpr unsigned CrossId = 0xad;
constexpr Op GetS = Op::COH_REQ_GETS, PutS = Op::COH_REQ_PUTS;

constexpr bool bit(Wide value, unsigned pos) { return (value >> pos) & 1u; }
constexpr unsigned home(Wide addr) {
    const Wide group = addr >> 8;
    return unsigned((group ^ (group >> 4) ^ (group >> 9)) & 1u);
}
constexpr unsigned part(unsigned h) { return h == 0 ? 1 : 6; }
constexpr unsigned stripe(Wide addr) { return unsigned((addr >> 6) & 3u); }
constexpr unsigned set(Wide addr) { return unsigned((addr >> 7) & 3u); }
constexpr unsigned bank(Wide addr) { return set(addr) & 1u; }
constexpr unsigned sector_index(Wide addr) { return unsigned((addr >> 6) & 1u); }
constexpr unsigned encoded_way(Wide addr) { return 2 * PrefWay + sector_index(addr); }
constexpr unsigned bank_row(Wide addr) { return (set(addr) / 2) * 8 + encoded_way(addr); }
constexpr unsigned dir_set(Wide addr) { return unsigned((addr >> 7) & 7u); }
constexpr Wide physical(unsigned lane, unsigned b, unsigned row, unsigned col) {
    return ((Wide(row) * 8 + b) * 64 + col) * 256 + 64 * lane;
}
constexpr Wide permission(Wide address,unsigned partition,unsigned lo,unsigned hi) {
    return (lo|hi)==0?0:((address>>7)<<9)|(Wide(partition)<<6)|
                        (Wide(hi!=0)<<5)|(Wide(lo!=0)<<4)|(Wide(hi)<<2)|lo;
}
constexpr Wide Low=permission(A,1,2,0), Both=permission(A,1,2,1), Upper=permission(A,1,0,1);
constexpr Wide High=permission(H,6,0,1);
static_assert(Low==0x8052&&Both==0x8076&&Upper==0x8064);
static_assert(home(A)==0&&home(U)==0&&home(H)==1&&(A>>7)==(U>>7)&&H+64==FourGiB);
static_assert(stripe(A)==0&&stripe(U)==1&&stripe(H)==3&&dir_set(A)==0&&dir_set(U)==0&&dir_set(H)==7);
static_assert(bank(A)==0&&bank(U)==0&&bank_row(A)==4&&bank_row(U)==5&&bank(H)==1&&bank_row(H)==13);
const Beat data_a=pattern(0x29),data_u=pattern(0x69),data_h=pattern(0xc1);

'''),
    ("actual stock/permission ledger structure", r'''enum class Scenario {''', r'''void Bench::drive() {''',
     r'''enum class Kind { Fill, Hit, Release, ReleaseDenied };
enum Stage : unsigned {
    Intake, Guard, MeshIn, MeshOut, SliceIn, OrderIssue, OrderAlloc,
    StorageCmd, EndpointCmd, P2Req, BackReq, FgReq, Cas, PhyPay, FgPay, BackPay, TypedPay,
    BankReq, BankAck, EndpointRsp, StorageRsp, DirCmd, LookupRead, LookupInput, LookupResult,
    EncodeIn, EncodeOut, DirectoryWrite, VerifyRead, VerifyInput, VerifyResult, DirectoryPay,
    SliceRsp, OrderRetire, Eject, PublicPay, Steps
};

struct Trial {
    unsigned core=0, h=0, partition=0, packet_id=0, sector_mask=0;
    Wide addr=0, old_row=0, new_row=0;
    Op op=GetS;
    Kind kind=Kind::Fill;
    Beat backing{};
    ReqBits offer{};
    bool release=false;
    std::array<unsigned, Steps> time{};
    std::optional<RspBits> held{};
    unsigned public_hold=0, refused_hold=0, dir_way=None, ord_slot=None;
    bool seen(Stage s) const { return time[s]!=None; }
    bool prior(Stage s,unsigned cycle) const { return seen(s)&&time[s]<cycle; }
    bool external_read() const { return kind==Kind::Fill; }
    bool real_bank() const { return kind==Kind::Fill||kind==Kind::Hit; }
    bool legal() const { return true; } // Every mounted request is lawful at ingress.
    bool release_ok() const { return kind==Kind::Release; }
    bool release_denied() const { return kind==Kind::ReleaseDenied; }
    bool err() const { return false; } // This image has no injected media-error mode.
    bool releasing() const { return kind==Kind::Release||kind==Kind::ReleaseDenied; }
    bool writes_permission() const { return kind==Kind::Fill||kind==Kind::Release; }
    unsigned dir_status() const { return writes_permission()?DirApplied:kind==Kind::Hit?DirAlready:DirNotReader; }
    unsigned order_state() const { return releasing()?DirSI:DirIS; }
    unsigned storage_status() const { return kind==Kind::Hit?ReadHit:ReadFilled; }
    unsigned endpoint_status() const { return kind==Kind::Hit?EndpointHit:EndpointFilled; }
    Beat expected_data() const { return real_bank()?backing:Beat{}; }
};
struct Flight { Trial* owner; unsigned token, due; Code code; };
struct ActiveOrder { Wide line; unsigned id,state; bool valid; };
ActiveOrder order_slot(Wide v) {
    return {(v>>13)&((Wide(1)<<41)-1),unsigned((v>>5)&255),unsigned(v&31),bit(v,54)};
}
struct DirectoryCode {
    Wide word=0;
    Byte parity=0;
    bool operator==(const DirectoryCode& x) const { return word==x.word&&parity==x.parity; }
};
DirectoryCode directory_code(Wide value) { return {value,p2_ref::hsiao_parity(value)}; }
template<class V> DirectoryCode actual_dir_code(const V& v) { return {field<3>(v,0,64),Byte(field<3>(v,64,8))}; }
struct Meta {
    Wide tag;
    unsigned part,valid,dirty,parity;
    bool operator==(const Meta& x) const {
        return tag==x.tag&&part==x.part&&valid==x.valid&&dirty==x.dirty&&parity==x.parity;
    }
};
Meta expected_meta(Wide addr,unsigned partition,unsigned valid) {
    const auto tag=addr>>9;
    auto bits=(tag<<7)|(partition<<4)|(valid<<2);
    unsigned parity=0;
    for(unsigned b=0;bits;++b,bits>>=1)parity^=unsigned(bits&1)<<(b&1);
    return {tag,partition,valid,0,parity};
}
struct Counters {
    unsigned cycles=0, checks=0, declarations=0, core_in=0, core_out=0, legal=0, rejected=0;
    unsigned public_hold=0, guard=0, mesh_in=0, mesh_out=0, slice_in=0, slice_out=0, eject=0;
    unsigned order_issue=0, order_alloc=0, order_retire=0, storage=0, storage_results=0;
    unsigned p2=0, backing=0, foreground=0, typed_read=0, phy_reads=0, phy_pay=0, phy_errors=0, read_lane_mask=0;
    unsigned bank_write=0, bank_read=0, bank_ack=0, refresh_mask=0;
    unsigned dir_issue=0, dir_pay=0, lookup=0, lookup_words=0, verify_reads=0, verify_ok=0;
    unsigned dir_enc=0, dir_writes=0, dir_already=0, dir_denied=0;
    unsigned closed_hold=0, held_a_phy=0, after_eject_hold=0, peer_before_lower_phy=0;
    unsigned shared=0, release_ack=0, release_nack=0, mesh_same_node=0;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx):d_(&ctx),backing_code_{encode(data_a),encode(data_u),encode(data_h)} {
        d_.clk=0;d_.reset=1;d_.media_format_valid=0;d_.media_format=0;
        d_.rsp_out_ready=0;d_.phy_cmd_ready=15;
        d_.qos_cfg=(Wide(1)<<21)|(Wide(2)<<25)|(Wide(4)<<29)|(Wide(8)<<33)
                  |(Wide(16)<<13)|(Wide(128)<<1)|1;
        Beat serial{};
        for(unsigned i=0;i<serial.size();++i)serial[i]=Byte(i);
        const auto anchor=encode(serial);
        const std::array<Byte,8> known{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        need(std::equal(known.begin(),known.end(),anchor.begin()+64)&&
             data_a!=data_u&&data_a!=data_h&&data_u!=data_h&&
             directory_code(Low)==DirectoryCode{0x8052,0x74}&&
             directory_code(Both)==DirectoryCode{0x8076,0xe4}&&directory_code(Upper)==DirectoryCode{0x8064,0xac},
             "independent RS/Hsiao reference or distinctive lower/upper/peer vectors changed");
        step(6);
        for(unsigned s=0;s<Ports;++s) {
            meta_shadow_[s]=actual_meta(s);
            need(!meta_shadow_[s].valid&&!meta_shadow_[s].dirty,"reset left actual paired data metadata live");
            for(unsigned sec=0;sec<2;++sec)rows_[s][sec]=unpack<72>(d_.raw_codeword[s][sec]);
        }
        d_.reset=0;d_.eval();
    }
    void run();
private:
    Vtb_p2_clean_paired_permission_guarded_rs_soc_top d_;
    const std::array<Code,3> backing_code_;
    Counters n_{};
    const char* phase_="reset";
    std::deque<Trial> jobs_;
    std::array<Trial*,Ports> offers_{},core_owned_{},slice_owned_{},awaiting_bank_{};
    std::array<std::optional<Flight>,Lanes> flights_{};
    std::array<std::array<std::optional<unsigned>,8>,Lanes> open_rows_{};
    std::array<std::array<Code,2>,Ports> rows_{};
    std::array<Meta,Ports> meta_shadow_{};
    std::array<std::array<std::array<DirectoryCode,8>,4>,Ports> directory_{};
    std::array<unsigned,Ports> init_rows_{},order_retired_{};
    unsigned mount_write_=0,low_way_=None,high_way_=None;

    void need(bool okay,const char* message) {
        ++n_.checks;
        if(!okay)throw std::runtime_error(std::string(phase_)+" c"+std::to_string(n_.cycles)+": "+message);
    }
    void mark(Trial& t, Stage s) {
        need(!t.seen(s),"actual edge charged one transaction stage twice");
        t.time[s]=n_.cycles;
    }
    bool prior(const Trial& t,Stage s) const {return t.prior(s,n_.cycles);}
    void later(Trial& t,Stage next,Stage earlier,const char* message) {
        need(prior(t,earlier),message);mark(t,next);
    }
    Trial& slice(unsigned s) {
        auto* t=slice_owned_[s];
        need(t&&t->h==s,"real home slice activity had no actual source owner");
        return *t;
    }
    const Code& backing(const Trial& t) {
        need(t.external_read()&&(t.addr==A||t.addr==U||t.addr==H),
             "unexpected real media demand outside exact modeled lower/upper/peer fixture");
        return backing_code_[t.addr==A?0u:t.addr==U?1u:2u];
    }
    bool owed(const Trial& t) const {
        const auto& f=flights_[stripe(t.addr)];
        return f&&f->owner==&t&&t.seen(Cas)&&!t.seen(PhyPay);
    }
    Meta actual_meta(unsigned s) const {
        return {d_.meta_tag[s],d_.meta_partition[s],d_.meta_valid[s],d_.meta_dirty[s],d_.meta_parity[s]};
    }
    template<class F>void until(F f,const char* message) {
        for(unsigned i=0;i<1400&&!f();++i)tick();
        need(f(),message);
    }
    void step(unsigned n) {while(n--)tick();}

    void drive();
    void tick();
    void inspect_before_edges();
    void core_intake();
    void mesh_and_slice();
    void order_edges();
    void permission_edges();
    void storage();
    void bank_edges();
    void physical_edges();
    void backing_edges();
    void core_output();
    Trial& offer(unsigned c,Wide addr,unsigned id,Kind kind,const Beat& data,Wide before,Wide after,bool hold=false);
    void choose_format(unsigned format);
    void check_closed_offer(Trial& t);
    void take(Trial& t,bool hold=true);
};

'''),
    ("actual per-home physical DDR+authority snapshots", r'''void Bench::inspect_before_edges() {''', r'''void Bench::core_intake() {''',
     r'''void Bench::inspect_before_edges() {
    const auto ready_dirs=unsigned(d_.directory_init_done);
    need(n_.cycles<4000&&d_.configuration_ok&&d_.backing_windows_ok&&d_.storage_format==Rs&&
         d_.slice_parked==(3u^ready_dirs)&&!d_.dir_parked&&!d_.core_protocol_fault&&!d_.mesh_deadlock&&
         !d_.mesh_ecc_ue&&!d_.unsupported_traffic&&!d_.forwarded_remote&&!d_.coherent_protocol_fault&&
         !d_.lane_protocol_fault&&!d_.owner_protocol_fault&&!d_.backing_protocol_fault&&!d_.phy_protocol_fault&&
         !d_.guard_protocol_fault&&!d_.lane_guard_protocol_fault&&!d_.router_protocol_fault&&
         !d_.span_protocol_fault&&!d_.patrol_protocol_fault&&!d_.refresh_overdue,
         "actual optional P2 paired-permission mount fault or wider unsupported traffic");
    need(!(d_.write_receipt_valid|d_.direct_issue|d_.direct_pay|d_.direct_offer|d_.direct_owed|
           d_.ord_race_bypass_valid),"clean slice generated write transport or stock order bypass");
    need(bool(d_.media_open)==(mount_write_==Rs+1)&&!d_.media_format_fault&&
         bool(d_.mounted_media_format_valid)==bool(d_.media_format_valid)&&
         bool(d_.media_format_ready)==bool(d_.mounted_media_format_ready),
         "registered media format did not reflect actual original one-shot mount path");
    if(d_.media_format_valid&&d_.media_format_ready) {
        need(!mount_write_&&d_.media_format==Rs,"unexpected media declaration");
        mount_write_=Rs+1;++n_.declarations;
    }
    unsigned occupied_cores=0;
    for(unsigned c=0;c<Ports;++c)if(const auto* t=core_owned_[c]) {
        occupied_cores|=1u<<c;
        need(!bit(d_.req_ready,c)&&prior(*t,Intake)&&!t->seen(PublicPay)&&
             bit(d_.actual_saved_home,c)==bool(t->h),
             "captured source/home changed before the true old public pay");
    }
    need(d_.core_busy==occupied_cores&&d_.accepted_local_hits==n_.guard,
         "real guarded owner or mesh accounting differs from earlier accepted edges");
    for(unsigned s=0;s<Ports;++s) {
        need(bit(ready_dirs,s)==(init_rows_[s]==8)&&d_.ord_q_occ_count[s]<=1&&
             d_.ord_retired_count[s]==order_retired_[s]&&actual_meta(s)==meta_shadow_[s],
             "physical init/order/source data metadata diverged from actual completed edges");
        for(unsigned sec=0;sec<2;++sec)
            need(unpack<72>(d_.raw_codeword[s][sec])==rows_[s][sec],
                 "actual stock paired data SRAM row changed outside its earned bank write");
        for(unsigned way=0;way<4;++way)for(unsigned row=0;row<init_rows_[s];++row)
            need(actual_dir_code(d_.dir_ram_rows[s][way][row])==directory_[s][way][row],
                 "actual authority SRAM codeword changed outside witnessed cold init or same-way mutation");

        auto* t=slice_owned_[s];
        const bool active=t&&prior(*t,OrderAlloc)&&!prior(*t,OrderRetire);
        unsigned found=0;
        for(unsigned q=0;q<2;++q) {
            const auto item=order_slot(d_.ord_active[s][q]);
            if(!item.valid)continue;
            ++found;
            need(active&&item.line==(t->addr>>7)&&item.id==t->packet_id&&item.state==t->order_state(),
                 "actual stock active order row lost full 128B key, exact ID or pending state");
            if(t->ord_slot==None)t->ord_slot=q;
            else need(t->ord_slot==q,"actual order tuple changed slots before true retire");
        }
        need(found==unsigned(active),"stock active table allocation and retirement did not follow real order edges");
    }
}
'''),
    ("real order queue and actual P132 clocks", r'''void Bench::directory() {''', r'''void Bench::storage() {''',
     r'''void Bench::order_edges() {
    need(d_.ord_req_take==d_.actual_slice_accept&&d_.ord_issue_take==d_.ord_alloc_valid&&
         d_.ord_issue_take==(d_.ord_issue_valid&d_.ord_issue_ready)&&d_.ord_issue_take==d_.coordinator_req_take&&
         d_.ord_retire_valid==d_.coordinator_rsp_pay&&d_.ord_retire_valid==d_.actual_slice_response,
         "real stored queue→coordinator allocation or true slice-response retirement edge disagreed");
    for(unsigned s=0;s<Ports;++s) {
        if(bit(d_.ord_issue_valid,s)) {
            auto& t=slice(s);
            need(prior(t,SliceIn)&&!t.seen(OrderIssue)&&words<21>(d_.ord_issue_req[s])==t.offer,
                 "real stock queued tuple changed original packed addr, half, source, partition or operands");
            if(bit(d_.ord_issue_take,s)) {
                need(d_.ord_alloc_addr[s]==t.addr&&d_.ord_alloc_id[s]==t.packet_id&&
                     d_.ord_alloc_state[s]==t.order_state(),
                     "co-edge active stock order allocation changed original byte address/ID or pending state");
                mark(t,OrderIssue);mark(t,OrderAlloc);++n_.order_issue;++n_.order_alloc;
            }
        }
        if(bit(d_.ord_retire_valid,s)) {
            auto& t=slice(s);
            need(t.time[SliceRsp]==n_.cycles&&t.ord_slot<2&&order_slot(d_.ord_active[s][t.ord_slot]).valid&&
                 d_.ord_retire_addr[s]==t.addr&&d_.ord_retire_id[s]==t.packet_id,
                 "real local retire did not consume the exact still-live table row on slice-to-mesh payment");
            mark(t,OrderRetire);++n_.order_retire;++order_retired_[s];
        }
    }
}

void Bench::permission_edges() {
    need(d_.dir_cmd_take==(d_.dir_cmd_valid&d_.dir_cmd_ready)&&d_.dir_cmd_take==d_.coordinator_dir_take&&
         d_.dir_rsp_pay==(d_.dir_rsp_valid&d_.dir_rsp_ready)&&d_.dir_rsp_pay==d_.coordinator_dir_pay,
         "real directory pins and coordinator command/result handshakes diverged");
    for(unsigned s=0;s<Ports;++s) {
        const auto read=d_.dir_ram_read[s], write=d_.dir_ram_write[s];
        const auto dec_in=d_.dir_decoder_input_valid[s], dec_out=d_.dir_decoder_output_valid[s];
        const bool init=bit(d_.dir_init_scrub,s), lookup=bit(d_.dir_lookup_read,s), verify=bit(d_.dir_verify_read,s);
        const bool enci=bit(d_.dir_encoder_input_valid,s), enco=bit(d_.dir_encoder_output_valid,s);
        need(!(read&&write)&&!(lookup&&verify)&&bool(read)==(lookup||verify)&&
             bool(write)==(init||bit(d_.dir_commit_write,s)),
             "unowned real directory RAM activity or simultaneous read/write");
        if(init) {
            need(!bit(d_.directory_init_done,s)&&write==15&&init_rows_[s]<8&&!dec_in&&!dec_out&&!enci&&!enco&&
                 !bit(d_.dir_cmd_valid|d_.dir_rsp_valid,s),"P132 directory init did not own all four physical zero writes");
            const auto row=init_rows_[s]++;
            for(unsigned w=0;w<4;++w) {
                need(d_.dir_ram_waddr[s][w]==row&&actual_dir_code(d_.dir_ram_wcode[s][w])==DirectoryCode{},
                     "actual init selected wrong set or did not write all 72 zero bits");
                directory_[s][w][row]={};
            }
            continue;
        }
        if(bit(d_.dir_cmd_valid,s)) {
            auto& t=slice(s);
            need(prior(t,OrderIssue)&&(!t.real_bank()||prior(t,StorageRsp))&&
                 (!t.releasing()||(!t.seen(StorageCmd)&&!t.seen(BankReq)))&&!t.seen(DirCmd)&&
                 d_.dir_cmd_op[s]==(t.releasing()?1u:0u)&&d_.dir_cmd_id[s]==t.packet_id&&
                 d_.dir_cmd_addr[s]==t.addr&&d_.dir_cmd_partition[s]==t.partition&&
                 d_.dir_cmd_requester[s]==t.core&&d_.dir_cmd_sector_mask[s]==t.sector_mask,
                 "real authority request escaped paid-data ordering or changed original source/full half key");
            if(bit(d_.dir_cmd_take,s)){mark(t,DirCmd);++n_.dir_issue;}
        }
        if(!(read||write||dec_in||dec_out||enci||enco||bit(d_.dir_rsp_valid,s)))continue;
        auto& t=slice(s);
        const auto set_n=dir_set(t.addr);
        need(prior(t,DirCmd)&&init_rows_[s]==8,"actual P132 physical action without earlier original directory capture");
        if(lookup) {
            need(t.dir_way==None&&read==15,"actual initial P132 lookup did not scan four real physical ways");
            unsigned found=0;
            for(unsigned w=0;w<4;++w) {
                const auto current=directory_[s][w][set_n];
                need(d_.dir_ram_raddr[s][w]==set_n,"true directory lookup changed original full-line set");
                if(current==directory_code(t.old_row)) {
                    if(t.dir_way==None)t.dir_way=w;
                    ++found;
                }
            }
            need(t.dir_way<4&&(t.old_row?found==1:found>0),"independent original encoded directory row absent or duplicated");
            mark(t,LookupRead);++n_.lookup;n_.lookup_words+=4;
        }
        if(verify) {
            need(t.writes_permission()&&t.dir_way<4&&read==(1u<<t.dir_way)&&
                 d_.dir_ram_raddr[s][t.dir_way]==set_n&&d_.dir_selected_way[s]==t.dir_way,
                 "verify aliased a different physical directory way or set");
            later(t,VerifyRead,DirectoryWrite,"real verify did not follow paid directory write edge");
            ++n_.verify_reads;
        }
        if(dec_in) {
            const bool checking=t.seen(VerifyRead);
            const auto origin=checking?VerifyRead:LookupRead;
            need(t.dir_way<4&&dec_in==(checking?(1u<<t.dir_way):15u)&&t.seen(origin)&&
                 t.time[origin]+1==n_.cycles,"actual decoder input was not the preceding registered RAM return");
            for(unsigned w=0;w<4;++w)if(bit(dec_in,w)) {
                const auto expect=directory_[s][w][set_n];
                need(actual_dir_code(d_.dir_ram_rcode[s][w])==expect&&
                     actual_dir_code(d_.dir_decoder_input_code[s][w])==expect,
                     "stock RAM return or true ECC decoder input substituted original codeword");
            }
            mark(t,checking?VerifyInput:LookupInput);
        }
        if(dec_out) {
            const bool checking=t.seen(VerifyRead);
            const auto origin=checking?VerifyInput:LookupInput;
            need(t.dir_way<4&&t.seen(origin)&&t.time[origin]+1==n_.cycles&&
                 dec_out==(checking?(1u<<t.dir_way):15u)&&
                 !(d_.dir_decoder_ce[s]|d_.dir_decoder_ue[s])&&
                 (d_.dir_decoder_row_canonical[s]&dec_out)==dec_out,
                 "real P132 ECC returned unowned, unclean, or noncanonical lookup/verify decode");
            for(unsigned w=0;w<4;++w)if(bit(dec_out,w))
                need(d_.dir_decoder_output_row[s][w]==directory_[s][w][set_n].word&&
                     d_.dir_decoder_syndrome[s][w]==0,"actual decoded canonical row disagreed with physically returned bytes");
            if(checking) {
                need(bit(d_.dir_verify_exact,s)&&d_.dir_decoder_output_row[s][t.dir_way]==t.new_row,
                     "genuine original same-way physical reread did not verify complete new permission");
                ++n_.verify_ok;
            }
            mark(t,checking?VerifyResult:LookupResult);
        }
        if(enci) {
            need(t.writes_permission()&&d_.dir_encoder_input_row[s]==t.new_row&&d_.dir_selected_way[s]==t.dir_way,
                 "prepared P132 change lost selected reader, sibling, full tag, partition or independent way");
            later(t,EncodeIn,LookupResult,"P132 encoder input escaped actual old directory decode");
            ++n_.dir_enc;
        }
        if(enco) {
            need(t.writes_permission()&&actual_dir_code(d_.dir_encoder_output_code[s])==directory_code(t.new_row),
                 "new authority word failed independent full ECC codeword oracle");
            later(t,EncodeOut,EncodeIn,"ECC output did not follow exact prepared input");
        }
        if(write) {
            need(t.writes_permission()&&t.dir_way<4&&write==(1u<<t.dir_way)&&
                 d_.dir_ram_waddr[s][t.dir_way]==set_n&&d_.dir_selected_way[s]==t.dir_way&&
                 directory_[s][t.dir_way][set_n]==directory_code(t.old_row)&&
                 actual_dir_code(d_.dir_ram_wcode[s][t.dir_way])==directory_code(t.new_row),
                 "actual write changed wrong way/half/full 72-bit row or wrong/no-reader issued a mutation");
            later(t,DirectoryWrite,EncodeOut,"physical permission update did not follow exact encoder result");
            directory_[s][t.dir_way][set_n]=directory_code(t.new_row);++n_.dir_writes;
        }
        if(bit(d_.dir_rsp_valid,s)) {
            const bool known_row=t.kind!=Kind::ReleaseDenied;
            need(prior(t,t.writes_permission()?VerifyResult:LookupResult)&&!t.seen(DirectoryPay)&&
                 d_.dir_rsp_status[s]==t.dir_status()&&d_.dir_rsp_op[s]==(t.releasing()?1u:0u)&&
                 d_.dir_rsp_addr[s]==t.addr&&d_.dir_rsp_id[s]==t.packet_id&&d_.dir_rsp_partition[s]==t.partition&&
                 d_.dir_rsp_requester[s]==t.core&&d_.dir_rsp_sector_mask[s]==t.sector_mask&&
                 bit(d_.dir_rsp_way_valid,s)==known_row&&d_.dir_rsp_way[s]==(known_row?t.dir_way:0u)&&
                 d_.dir_rsp_before_row[s]==(known_row?t.old_row:0u)&&d_.dir_rsp_after_row[s]==(known_row?t.new_row:0u)&&
                 bit(d_.dir_rsp_commit_verified,s)==t.writes_permission()&&
                 !bit(d_.dir_rsp_fault_valid|d_.dir_rsp_ecc_ce|d_.dir_rsp_ecc_ue,s)&&
                 !d_.dir_rsp_ecc_syndrome[s]&&!d_.dir_rsp_fault_way[s],
                 "P132 typed result lost paid identity/same-way verify or invented no-write permission");
            if(bit(d_.dir_rsp_pay,s)) {
                mark(t,DirectoryPay);++n_.dir_pay;
                n_.dir_already+=unsigned(t.dir_status()==DirAlready);
                n_.dir_denied+=unsigned(t.dir_status()==DirNotReader);
            }
        }
    }
}

'''),
    ("original packed source offer", r'''Trial& Bench::offer(''', r'''void Bench::choose_format(''',
     r'''Trial& Bench::offer(unsigned c,Wide addr,unsigned id,Kind kind,const Beat& data,Wide before,Wide after,bool hold) {
    need(c<Ports&&!offers_[c]&&id<256&&(addr==A||addr==U||addr==H),
         "fixture tried to replace an actual pending request or left its bounded geometry");
    Trial t{};
    t.core=c;t.h=home(addr);t.partition=part(t.h);t.packet_id=id;t.sector_mask=1u<<sector_index(addr);
    t.addr=addr;t.kind=kind;t.op=t.releasing()?PutS:GetS;
    t.backing=data;t.release=!hold;t.old_row=before;t.new_row=after;
    t.time.fill(None);
    p2_ref::CohReq r;
    r.valid=true;r.txn_id=Byte(t.packet_id);r.src_node=Byte(t.core);r.src_die=0;
    r.op=t.op;r.addr=t.addr;r.sector_mask=Byte(t.sector_mask);r.mig_part_id=Byte(t.partition);
    p2_ref::pack_coh_req(t.offer.data(),t.offer.size(),0,r);
    jobs_.push_back(t);offers_[c]=&jobs_.back();drive();d_.eval();return jobs_.back();
}
'''),
    ("single scoped exact mounted proof", r'''void Bench::mounted() {''', None,
     r'''void Bench::run() {
    phase_="real initialized per-home authority opens before first same-line lower request";
    auto& a=offer(1,A,CrossId,Kind::Fill,data_a,0,Low,true);
    for(unsigned i=0;i<Hold;++i){check_closed_offer(a);tick();}
    until([&]{return d_.directory_init_done==3;},"both actual P132 physical directories never completed init");
    check_closed_offer(a);
    choose_format(Rs);

    phase_="true older home0 lane0 token remains unpaid while separate same-ID home1 grant pays";
    until([&]{return owed(a);},"older lower A physical READ never became genuinely owed");
    const auto token=flights_[stripe(A)]->token;
    const auto lower_unpaid=[&] {
        return owed(a)&&flights_[stripe(A)]->token==token&&!a.release&&!bit(d_.phy_cpl_valid,stripe(A))&&
               core_owned_[1]==&a&&a.ord_slot<2&&!a.seen(StorageRsp)&&!a.seen(DirCmd)&&
               bit(d_.owner_busy&d_.owner_backing_owed,0);
    };
    for(unsigned i=0;i<Hold;++i) {
        need(lower_unpaid(),"old true lower physical token or original stock order/dir authority progressed prematurely");
        ++n_.held_a_phy;tick();
    }
    auto& high=offer(0,H,CrossId,Kind::Fill,data_h,0,High);
    until([&]{return high.held.has_value();},"real independent high peer did not finish during old lower physical debt");
    need(lower_unpaid()&&high.packet_id==a.packet_id&&high.h!=a.h&&high.core!=a.core&&
         H+64==FourGiB&&prior(high,PhyPay)&&prior(high,VerifyResult)&&prior(high,DirectoryPay)&&
         high.dir_way<4&&actual_meta(1)==expected_meta(H,6,2)&&
         unpack<72>(d_.raw_codeword[1][1])==sram_code(data_h),
         "same-ID high peer lacked its own real storage/way/verification or consumed original lower debt");
    high_way_=high.dir_way;
    for(unsigned i=0;i<Hold;++i) {
        need(lower_unpaid()&&high.held&&!high.seen(PublicPay),"held high terminal spent the old lower completion");
        ++n_.held_a_phy;tick();
    }
    take(high,false);
    need(prior(high,PublicPay)&&lower_unpaid(),"old lower PHY was spent before distinct high public pay");
    ++n_.peer_before_lower_phy;

    phase_="same-ID other-core upper sibling cannot enter the same line through old A ejection and public pay";
    auto& u=offer(0,U,CrossId,Kind::Fill,data_u,Low,Both);
    const auto wait_upper=[&] {
        return offers_[0]==&u&&!u.seen(Intake)&&words<21>(d_.req_in[0])==u.offer&&
               !bit(d_.req_ready,0)&&!bit(d_.core_busy,0)&&core_owned_[1]==&a&&!a.seen(PublicPay);
    };
    for(unsigned i=0;i<Hold;++i) {
        need(wait_upper()&&lower_unpaid(),"same-line upper prematurely captured during actual lower PHY debt");
        tick();
    }
    a.release=true;
    until([&]{return a.held.has_value();},"lower A never physically paid its data, authority and guarded ejection");
    need(wait_upper()&&prior(a,PhyPay)&&prior(a,OrderRetire)&&prior(a,Eject)&&a.ord_slot<2&&
         !order_slot(d_.ord_active[0][a.ord_slot]).valid&&a.dir_way<4&&
         actual_meta(0)==expected_meta(A,1,1)&&unpack<72>(d_.raw_codeword[0][0])==sram_code(data_a)&&
         actual_dir_code(d_.dir_ram_rows[0][a.dir_way][dir_set(A)])==directory_code(Low),
         "lower result did not fence same-line reuse after real queue retire/eject or physically commit verified 0x8052");
    low_way_=a.dir_way;
    for(unsigned i=0;i<Hold;++i) {
        need(wait_upper()&&a.held&&!order_slot(d_.ord_active[0][a.ord_slot]).valid,
             "valid upper contender escaped original public owner after home transport and order were already released");
        ++n_.after_eject_hold;tick();
    }
    take(a,false);
    need(!u.seen(Intake)&&offers_[0]==&u&&u.refused_hold>Hold,
         "upper accepted at the same edge as the actual old public result payment");
    until([&]{return u.seen(Intake);},"same exact upper request failed to accept on a later edge");
    take(u);
    need(a.time[PublicPay]<u.time[Intake]&&u.dir_way==low_way_&&u.seen(PhyPay)&&u.seen(VerifyResult)&&
         a.packet_id==u.packet_id&&a.core!=u.core&&a.h==u.h&&(a.addr>>7)==(u.addr>>7)&&
         actual_meta(0)==expected_meta(A,1,3)&&unpack<72>(d_.raw_codeword[0][0])==sram_code(data_a)&&
         unpack<72>(d_.raw_codeword[0][1])==sram_code(data_u)&&
         actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)])==directory_code(Both),
         "actual sibling install corrupted selected lower data or failed verified same directory way 0x8076");
    const auto both_data=rows_[0];
    const auto actual_pair_stays=[&] {
        return rows_[0]==both_data&&actual_meta(0)==expected_meta(A,1,3)&&
            unpack<72>(d_.raw_codeword[0][0])==both_data[0]&&unpack<72>(d_.raw_codeword[0][1])==both_data[1]&&
            actual_meta(1)==expected_meta(H,6,2)&&actual_dir_code(d_.dir_ram_rows[1][high_way_][dir_set(H)])==directory_code(High);
    };

    phase_="true upper PUTS by the lower-only reader reaches authority, clean no-write NOT_READER";
    auto& denied=offer(1,U,0xb0,Kind::ReleaseDenied,{},Both,Both);
    take(denied);
    need(denied.dir_way==low_way_&&denied.seen(DirectoryPay)&&!denied.seen(DirectoryWrite)&&
         !denied.seen(StorageCmd)&&!denied.seen(P2Req)&&actual_pair_stays()&&
         actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)])==directory_code(Both),
         "wrong upper reader earned write/data/permission or changed the sibling row");

    phase_="true lower clean PUTS removes only lower permission, no stock data or modeled media work";
    auto& lower_release=offer(1,A,0xb1,Kind::Release,{},Both,Upper);
    take(lower_release);
    need(lower_release.dir_way==low_way_&&lower_release.seen(VerifyResult)&&!lower_release.seen(StorageCmd)&&
         actual_pair_stays()&&actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)])==directory_code(Upper),
         "paid lower-only release did not retain exact upper permission, paired data, or peer authority");

    phase_="actual warm upper read still owes true stock SRAM read and ALREADY with no metadata write";
    auto& warm=offer(0,U,0xb2,Kind::Hit,data_u,Upper,Upper);
    take(warm);
    need(warm.dir_way==low_way_&&warm.seen(BankAck)&&warm.seen(StorageRsp)&&warm.seen(DirectoryPay)&&
         !warm.seen(P2Req)&&!warm.seen(Cas)&&!warm.seen(DirectoryWrite)&&actual_pair_stays(),
         "genuine warm upper SRAM/authority hit generated a new fill, rewrite or wrong sibling result");

    phase_="true last upper PUTS clears the same real directory codeword, not either resident data row";
    auto& last=offer(0,U,0xb3,Kind::Release,{},Upper,0);
    take(last);
    step(Hold);
    need(last.dir_way==low_way_&&last.seen(VerifyResult)&&!last.seen(StorageCmd)&&actual_pair_stays()&&
         actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)])==DirectoryCode{}&&
         !offers_[0]&&!offers_[1]&&!core_owned_[0]&&!core_owned_[1]&&!slice_owned_[0]&&!slice_owned_[1]&&
         !awaiting_bank_[0]&&!awaiting_bank_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();}),
         "last upper receipt did not leave actual authority zero, both data rows intact and no owed transport");
    need(init_rows_==std::array<unsigned,2>{8,8}&&order_retired_==std::array<unsigned,2>{6,1}&&
         n_.declarations==1&&n_.legal==7&&!n_.rejected&&n_.core_in==7&&n_.core_out==7&&
         n_.guard==7&&n_.mesh_in==7&&n_.mesh_out==7&&n_.slice_in==7&&n_.slice_out==7&&n_.eject==7&&
         n_.order_issue==7&&n_.order_alloc==7&&n_.order_retire==7&&n_.mesh_same_node==3&&
         n_.storage==4&&n_.storage_results==4&&n_.p2==3&&n_.backing==3&&n_.foreground==3&&n_.typed_read==3&&
         n_.phy_reads==3&&n_.phy_pay==3&&!n_.phy_errors&&n_.read_lane_mask==11&&
         n_.bank_write==3&&n_.bank_read==1&&n_.bank_ack==4&&n_.shared==4&&n_.release_ack==2&&n_.release_nack==1&&
         n_.dir_issue==7&&n_.dir_pay==7&&n_.lookup==7&&n_.lookup_words==28&&n_.verify_reads==5&&
         n_.verify_ok==5&&n_.dir_enc==5&&n_.dir_writes==5&&n_.dir_already==1&&n_.dir_denied==1&&
         n_.closed_hold>=Hold&&n_.held_a_phy==2*Hold&&n_.peer_before_lower_phy==1&&n_.after_eject_hold==Hold&&
         high.time[PublicPay]<a.time[PhyPay]&&a.time[Eject]<a.time[PublicPay]&&a.time[PublicPay]<u.time[Intake],
         "actual closed/crossed/ordered PHY, storage, independent directory and release ledgers did not reconcile");
    std::cout<<"PASS p2_clean_paired_permission_guarded_rs_soc_mounted"
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" declarations="<<n_.declarations
             <<" init_low_physical_rows="<<4*init_rows_[0]<<" init_high_physical_rows="<<4*init_rows_[1]
             <<" core_take="<<n_.core_in<<" core_pay="<<n_.core_out<<" guard="<<n_.guard
             <<" mesh_in="<<n_.mesh_in<<" mesh_out="<<n_.mesh_out<<" slice_take="<<n_.slice_in
             <<" slice_pay="<<n_.slice_out<<" order_alloc="<<n_.order_alloc<<" order_retire="<<n_.order_retire
             <<" ejection="<<n_.eject<<" same_node_mesh="<<n_.mesh_same_node
             <<" shared="<<n_.shared<<" release_ack="<<n_.release_ack<<" nonreader_nack="<<n_.release_nack
             <<" storage_take="<<n_.storage<<" storage_pay="<<n_.storage_results
             <<" p2_read="<<n_.p2<<" backing_read="<<n_.backing<<" foreground_read="<<n_.foreground
             <<" typed_read="<<n_.typed_read<<" phy_read="<<n_.phy_reads<<" phy_pay="<<n_.phy_pay
             <<" phy_read_lanes="<<n_.read_lane_mask<<" autonomous_refresh_lanes="<<n_.refresh_mask
             <<" bank_installs="<<n_.bank_write<<" warm_bank_reads="<<n_.bank_read
             <<" dir_take="<<n_.dir_issue<<" dir_pay="<<n_.dir_pay<<" dir_lookup="<<n_.lookup
             <<" dir_lookup_way_reads="<<n_.lookup_words<<" dir_write="<<n_.dir_writes
             <<" dir_verify_reads="<<n_.verify_reads<<" dir_verified="<<n_.verify_ok
             <<" dir_already="<<n_.dir_already<<" dir_not_reader="<<n_.dir_denied
             <<" same_line_dir_way="<<low_way_<<" peer_dir_way="<<high_way_
             <<" lower_bank_row="<<bank_row(A)<<" upper_bank_row="<<bank_row(U)
             <<" low_permission="<<Low<<" paired_permission="<<Both<<" upper_permission="<<Upper
             <<" last_permission="<<actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)]).word
             <<" early_phy_hold="<<n_.held_a_phy<<" peer_public_paid_lower_owed="<<n_.peer_before_lower_phy
             <<" upper_block_after_eject="<<n_.after_eject_hold<<" upper_total_core_block="<<u.refused_hold
             <<" peer_public_pay_at="<<high.time[PublicPay]<<" lower_phy_pay_at="<<a.time[PhyPay]
             <<" lower_local_retire_at="<<a.time[OrderRetire]<<" lower_eject_at="<<a.time[Eject]
             <<" lower_public_pay_at="<<a.time[PublicPay]<<" upper_accepted_at="<<u.time[Intake]
             <<" lower_verified_at="<<a.time[VerifyResult]<<" upper_verified_at="<<u.time[VerifyResult]
             <<" last_verified_at="<<last.time[VerifyResult]<<" last_public_pay_at="<<last.time[PublicPay]<<'\n';
    d_.final();
}
} // namespace

int main(int argc,char** argv) {
    if(argc!=1)return 2;
    try {
        VerilatedContext ctx;ctx.commandArgs(argc,argv);
        Bench b(ctx);b.run();return 0;
    } catch(const std::exception& e) {
        std::cerr<<"FAIL p2_clean_paired_permission_guarded_rs_soc "<<e.what()<<'\n';
        return 1;
    }
}
'''),
)


def change(text, before, after, name):
    if before == after or text.count(before) != 1:
        raise ValueError(f"not one effective anchored P133 edit: {name}")
    return text.replace(before, after, 1)


def project(original):
    if sha256(original).hexdigest() != SOURCE_SHA256:
        raise ValueError("not exact published P131 mounted oracle")
    text = original.decode("utf-8")
    edits = list(LITERALS)
    for label, start, end, after in SPANS:
        if text.count(start) != 1 or (end is not None and text.count(end) != 1):
            raise ValueError(f"not one exact P131 region: {label}")
        sub = text[text.index(start):text.index(end) if end is not None else len(text)]
        edits.append((label, sub, after))
    result = text
    for label, before, after in edits:
        result = change(result, before, after, label)
    inverse = result
    for label, before, after in reversed(edits):
        inverse = change(inverse, after, before, label + " inverse")
    if inverse.encode() != original:
        raise ValueError("P133 projection did not invert to exact P131 bytes")
    return result.encode(), len(edits)


def main():
    p = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("output_dir", nargs="?", type=Path)
    p.add_argument("--check", action="store_true")
    a = p.parse_args()
    if a.check == (a.output_dir is not None):
        p.error("provide exactly one new output directory or --check")
    if a.source.name != SOURCE:
        raise ValueError("wrong exact prior oracle basename")
    result, edits = project(a.source.read_bytes())
    if a.output_dir is not None:
        a.output_dir.mkdir()
        target = a.output_dir / TARGET
        with target.open("xb") as stream:
            stream.write(result)
        if target.read_bytes() != result:
            raise ValueError("emitted oracle failed exact readback")
    print(json.dumps({"bytes": len(result), "edits": edits, "filename": TARGET,
                      "input_sha256": SOURCE_SHA256, "inverse_verified": True,
                      "sha256": sha256(result).hexdigest()}, sort_keys=True))


if __name__ == "__main__":
    main()
