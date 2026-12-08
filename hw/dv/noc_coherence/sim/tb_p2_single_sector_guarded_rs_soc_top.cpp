// SPDX-License-Identifier: Apache-2.0
// Bounded mounted integration: original core ports, real stock NoC/L2,
// actual guarded controller and PHY transactions, and modeled RS1 backing.
// Upper-sector traffic is unsupported here; a local ERR is not a stock hit.
#include "Vtb_p2_single_sector_guarded_rs_soc_top.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte=std::uint8_t;
using Wide=std::uint64_t;
using Beat=std::array<Byte,64>;
using Code=std::array<Byte,72>;
#include "p102_rs_codeword_ref.hpp"

constexpr unsigned Nodes=2,Lanes=4,NoCycle=std::numeric_limits<unsigned>::max();
constexpr unsigned GetS=1,GetM=2,PutM=7,RespS=1,RespE=2,RespM=4,WritebackAck=11,Err=12;
constexpr unsigned I=0,S=1,E=2,M=4;
constexpr unsigned Act=0,Pre=1,Rd=2,Wr=3,Ref=4;
constexpr Wide A=0x2000,U=0x2040,X=0x2200,H=0xffffff80ULL;
constexpr unsigned LocalAndPeerId=0x69;
constexpr bool bit(Wide v,unsigned s){return ((v>>s)&1u)!=0;}
constexpr unsigned home(Wide a){const auto g=a>>8;return unsigned((g^(g>>4)^(g>>9))&1u);}
constexpr unsigned stripe(Wide a){return unsigned((a>>6)&3u);}
constexpr unsigned local(Wide a){return unsigned(a>>8);}
constexpr unsigned part(Wide a){return home(a)?6u:1u;}
static_assert((A>>7)==(U>>7)&&home(A)==home(U)&&home(X)==0&&home(H)==1);
static_assert(stripe(A)==0&&stripe(U)==1&&local(A)==local(U)&&stripe(H)==2&&local(H)==0xffffffu);
static_assert(((A|X|H)&127u)==0&&(U&127u)==64&&H+64<=0x100000000ULL);

enum Image : unsigned {ImgA,ImgH,ImgX,ImgUpper,ImgDirty,Zero,Images};
enum Tx : unsigned {FirstA,LocalUpper,PeerH,WarmA,FreshX,OwnX,PutX,TxCount};
struct Work {
    unsigned node, id, opcode, mask, rsp, grant;
    Wide addr;
    Image result;
    bool miss;
};
constexpr std::array<Work,TxCount> work{{
    {1,0x52,GetS,1,RespE,E,A,ImgA,true},
    {1,LocalAndPeerId,GetS,2,Err,I,U,Zero,false},
    {0,LocalAndPeerId,GetS,1,RespE,E,H,ImgH,true},
    {1,0x53,GetS,1,RespS,S,A,ImgA,false},
    {1,0x54,GetS,1,RespE,E,X,ImgX,true},
    {1,0x55,GetM,1,RespM,M,X,ImgX,false},
    {1,0x56,PutM,1,WritebackAck,I,X,Zero,false},
}};
struct CoreResult {
    Wide addr=0;
    unsigned id=0,src=0,dst=0,op=0,grant=0,mask=0;
    bool dirty=false,ce=false,ue=false,poison=false;
    Beat data{};
    bool operator==(const CoreResult& r)const {
        return addr==r.addr&&id==r.id&&src==r.src&&dst==r.dst&&op==r.op&&grant==r.grant&&
               mask==r.mask&&dirty==r.dirty&&ce==r.ce&&ue==r.ue&&poison==r.poison&&data==r.data;
    }
};
struct Flight {
    Tx txn=TxCount;
    unsigned native_tag=0,phy_token=0,due=0;
    bool booked=false,paid=false;
    Code code{};
};
struct SlcCommand {Tx txn;bool fill,write;};

// The expected clocks are populated only after the sampled handshake is
// actually applied. The only same-edge pair below is the banked lane/FG pay.
enum Mark : unsigned {
    CoreIn,GuardIssue,HopHead,HopTail,MeshIn,SliceIn,
    Lookup,LookupAnswer,Install,InstallAnswer,ArrayWrite,
    OwnerIn,BackingIn,FgIn,LaneIn,NativeIn,CasIn,PhysicalPay,
    NativePay,LanePay,FgPay,BackingPay,OwnerRead,
    SliceOut,GuardReturn,CorePay,Marks
};
static_assert(Marks<32);
struct Ledger {
    std::array<unsigned,Marks> times{};
    Ledger(){times.fill(NoCycle);}
    bool has(Mark m)const{return times[m]!=NoCycle;}
};
struct Edge {
    std::array<std::uint32_t,TxCount> marks{};
    std::array<std::optional<Tx>,Nodes> front{},sliced{},slice_pay{},owner_new{},owner_pay{},core_pay{};
    std::array<std::optional<CoreResult>,Nodes> core_result{};
    std::array<std::optional<SlcCommand>,Nodes> slc_new{};
    std::array<bool,Nodes> slc_pay{};
    std::array<std::optional<Flight>,Lanes> native_new{},new_cas{};
    std::array<std::optional<unsigned>,Lanes> activate_bank{},activate_row{},precharge_bank{};
    std::array<bool,Lanes> phy_pay{},native_pay{},ref{};
    bool format=false;
};
struct Counts {
    unsigned format=0,core_req=0,core_rsp=0,guard_pass=0,guard_return=0;
    unsigned east_heads=0,west_heads=0,putm_tails=0,mesh_req=0,slice_req=0;
    unsigned slc_hits=0,slc_fills=0,slc_writes=0,owner_req=0,backing_req=0;
    unsigned fg_req=0,lane_req=0,native_req=0,phy_reads=0,phy_writes=0,phy_complete=0;
    unsigned typed_reads=0,local_err=0,local_hold=0,peer_during_local=0,lower_warm=0,stock_wb_ack=0;
};

class Bench {
    Vtb_p2_single_sector_guarded_rs_soc_top d;
    const char* phase="reset";
    unsigned cycle=0,checks=0,ref_mask=0;
    Counts n{};
    std::array<Beat,Images> data{};
    std::array<Code,Images> media{};
    std::array<Ledger,TxCount> proof{};
    std::array<std::optional<Tx>,Nodes> offer{},core{},slice{},owner{};
    std::array<std::optional<SlcCommand>,Nodes> slc{};
    std::array<std::optional<CoreResult>,Nodes> held_core{};
    std::array<std::optional<Flight>,Lanes> flight{};
    std::array<std::array<std::optional<unsigned>,8>,Lanes> rows{};

    void need(bool ok,const char* msg) {
        ++checks;
        if(!ok)throw std::runtime_error("cycle="+std::to_string(cycle)+" phase="+phase+" "+msg);
    }
    bool seen(Tx t,Mark m)const{return proof[t].has(m);}
    bool now(const Edge& e,Tx t,Mark m)const{return bit(e.marks[t],m);}
    void note(Edge& e,Tx t,Mark m) {
        need(!seen(t,m)&&!now(e,t,m),"duplicate realized causal stage");
        e.marks[t]|=1u<<m;
    }
    template<class P> void until(P pred,const char* msg) {
        for(unsigned i=0;i<900&&!pred();++i)tick();
        need(pred(),msg);
    }
    void step(unsigned count){while(count--)tick();}
    Beat request_data(Tx t)const{return t==PutX?data[ImgDirty]:Beat{};}
    CoreResult expected(Tx t)const{
        const auto& q=work[t];
        return {q.addr,q.id,0,q.node,q.rsp,q.grant,q.mask,false,false,false,t==LocalUpper,data[q.result]};
    }
    CoreResult actual(unsigned p)const {
        return {d.core_rsp_addr[p],d.core_rsp_id[p],d.core_rsp_src[p],d.core_rsp_dst[p],
                d.core_rsp_op[p],d.core_rsp_state[p],d.core_rsp_sector[p],bit(d.core_rsp_dirty,p),
                bit(d.core_rsp_ecc_ce,p),bit(d.core_rsp_ecc_ue,p),bit(d.core_rsp_poison,p),
                unpack<64>(d.core_rsp_data[p])};
    }
    void data_image() {
        Beat anchor{};
        for(unsigned i=0;i<64;++i)anchor[i]=Byte(i);
        const auto c=encode(anchor);
        constexpr std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        need(std::equal(parity.begin(),parity.end(),c.begin()+64),"independent RS1 parity anchor changed");
        for(unsigned i=0;i<Zero;++i){
            data[i]=pattern(0x27+29*i);media[i]=encode(data[i]);
            for(unsigned j=0;j<i;++j)need(media[i]!=media[j],"fixture's independent sector sentinels aliased");
        }
        for(unsigned i=0;i<64;++i)
            need(data[ImgA][i]!=data[ImgUpper][i]&&data[ImgX][i]!=data[ImgDirty][i],
                 "supported lower, forbidden upper or modified-cache sentinels lack discrimination");
    }
    void drive_phy() {
        d.phy_cmd_ready=15;d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<Lanes;++l) {
            d.phy_cpl_token[l]=0;pack(d.phy_cpl_rcode[l],Code{});
            const auto& f=flight[l];
            if(!f||!f->booked||f->paid||f->due>cycle)continue;
            d.phy_cpl_valid|=1u<<l;d.phy_cpl_token[l]=f->phy_token;
            pack(d.phy_cpl_rcode[l],f->code);
        }
    }
    void check_environment(Edge& e) {
        need(d.configuration_ok&&d.backing_windows_ok&&d.storage_format==1&&
             !d.core_admission_protocol_fault&&!d.owner_protocol_fault&&!d.backing_slice_protocol_fault&&
             !d.owner_parked&&!d.backing_slice_parked&&!d.noc_deadlock_alert&&!d.noc_ecc_ue_alert&&
             !d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault&&!d.refresh_overdue,
             "normal mounted scoped workload raised unexpected admission, NoC, backing, guard, or physical fault");
        need(!d.core_snp_valid&&!d.core_snp_rsp_valid&&!d.wb_enq_fire&&!d.wb_drain_fire&&
             !d.wb_offer_valid&&!d.array_victim_read_fire&&!d.write_receipt_valid,
             "fixture requires genuine single-agent halves and no dirty replacement/physical write claim");
        need(bool(d.media_format_ready)==(n.format==0)&&bool(d.media_open)==(n.format==1)&&!d.media_format_fault,
             "unchanged P97 format did not open only on its prior actual accepted declaration");
        e.format=d.media_format_valid&&d.media_format_ready;
        if(e.format)need(n.format==0&&!d.media_open&&d.media_format==1,"wrong format request");
    }

    void front(Edge& e) {
        for(unsigned p=0;p<Nodes;++p) {
            const auto active=core[p];
            need(bit(d.core_admission_busy,p)==active.has_value()&&
                 (!active||!bit(d.core_req_ready,p)),
                 "guard no longer represents independently captured capacity-one original core owner");
            need(bit(d.core_req_valid,p)==offer[p].has_value(),"driver lost original held core offer");
            if(offer[p]) {
                const auto t=*offer[p];const auto q=work[t];
                need(q.node==p&&d.core_req_addr[p]==q.addr&&d.core_req_id[p]==q.id&&d.core_req_op[p]==q.opcode&&
                     d.core_req_sector[p]==q.mask&&d.core_req_partition[p]==part(q.addr)&&
                     d.core_req_qos[p]==1&&unpack<64>(d.core_req_data[p])==request_data(t),
                     "original offered request changed full identity, scope, or payload");
                if(bit(d.core_req_ready,p)){note(e,t,CoreIn);e.front[p]=t;}
            }
            const bool need_pass=active&&*active!=LocalUpper&&!seen(*active,GuardIssue);
            need(bit(d.guard_pass_valid,p)==need_pass,
                 "guard omitted valid lower transport or leaked locally denied upper offer toward stock");
            if(need_pass) {
                const auto t=*active;const auto q=work[t];
                need(d.guard_pass_id[p]==q.id&&d.guard_pass_addr[p]==q.addr&&seen(t,CoreIn),
                     "actual guard-to-stock offer lost its previously captured original ID/full address");
                if(bit(d.guard_pass_ready,p))note(e,t,GuardIssue);
            }
            if(bit(d.guard_stock_rsp_valid,p)) {
                need(active&&*active!=LocalUpper&&seen(*active,SliceOut)&&!seen(*active,GuardReturn)&&
                     d.guard_stock_rsp_id[p]==work[*active].id&&d.guard_stock_rsp_addr[p]==work[*active].addr&&
                     bit(d.guard_stock_rsp_ready,p),
                     "real stock read/WB_ACK reached guard without valid exact original slot or changed identity");
                note(e,*active,GuardReturn);
            }
            if(held_core[p])need(bit(d.core_rsp_valid,p),"held registered original core terminal withdrew");
            if(!bit(d.core_rsp_valid,p))continue;
            need(active.has_value(),"original observed core result had no accepted front record");
            const auto t=*active;
            const auto got=actual(p);
            need(seen(t,CoreIn)&&(t==LocalUpper?!seen(t,GuardIssue):seen(t,GuardReturn))&&
                 got==expected(t)&&(!held_core[p]||*held_core[p]==got),
                 "public result changed original address/tag, type, state, mask, ECC/poison or complete data");
            e.core_result[p]=got;
            if(bit(d.core_rsp_ready,p)) {
                if(t==PeerH) {
                    need(core[1]==LocalUpper&&held_core[1]&&*held_core[1]==expected(LocalUpper)&&
                         !bit(d.core_rsp_ready,1)&&seen(FirstA,CorePay)&&!seen(LocalUpper,CorePay),
                         "genuine distinct high peer did not pay independently while original local denial was held");
                    ++n.peer_during_local;
                }
                note(e,t,CorePay);e.core_pay[p]=t;
            }
        }
    }
    void noc(Edge& e) {
        for(unsigned dxy=0;dxy<Nodes;++dxy) {
            if(!bit(d.noc_hop_valid,dxy)||d.noc_hop_vn[dxy]!=0)continue;
            need(core[dxy].has_value()&&*core[dxy]!=LocalUpper,"unexpected genuine hop, or rejected upper crossed actual NoC");
            const auto t=*core[dxy];const auto q=work[t];
            const unsigned view=d.noc_hop_type[dxy];
            const auto target=dxy^1u;
            need(seen(t,GuardIssue)&&home(q.addr)==target&&d.noc_hop_src_x[dxy]==dxy&&
                 d.noc_hop_dst_x[dxy]==target&&d.noc_hop_id[dxy]==q.id&&d.noc_hop_op[dxy]==q.opcode,
                 "actual registered directional NoC request lost source, destination, type, or ID");
            if(view==2){
                need(t==PutX&&seen(t,HopHead),"unexpected request tail before its genuine dirty-sector head");
                note(e,t,HopTail);
            } else {
                need(view==(t==PutX?0u:3u)&&d.noc_hop_head_addr[dxy]==q.addr,
                     "actual physical NoC head discarded full address or expected one/two-flit shape");
                note(e,t,HopHead);
            }
        }
        for(unsigned s=0;s<Nodes;++s) {
            if(bit(d.mesh_req_valid&d.mesh_req_ready,s)) {
                const auto p=unsigned(d.mesh_req_src[s]);
                need(p<Nodes&&core[p]&&*core[p]!=LocalUpper,"real NIU ejection accepted a denied or missing source");
                const auto t=*core[p];const auto q=work[t];
                need(home(q.addr)==s&&p!=s&&d.mesh_req_id[s]==q.id&&d.mesh_req_addr[s]==q.addr&&
                     d.mesh_req_op[s]==q.opcode&&seen(t,HopHead)&&(t!=PutX||seen(t,HopTail)),
                     "real NIU ejection changed request or lacked appropriate older physical ingress flits");
                note(e,t,MeshIn);
            }
            if(bit(d.slice_req_valid&d.slice_req_ready,s)) {
                const auto p=unsigned(d.slice_req_src[s]);
                need(!slice[s]&&p<Nodes&&core[p]&&*core[p]!=LocalUpper,
                     "unowned duplicate or forbidden upper reached actual post-hash stock slice");
                const auto t=*core[p];const auto q=work[t];
                need(home(q.addr)==s&&seen(t,MeshIn)&&d.slice_req_id[s]==q.id&&d.slice_req_addr[s]==q.addr&&
                     d.slice_req_op[s]==q.opcode&&d.slice_req_sector[s]==q.mask&&
                     d.slice_req_partition[s]==part(q.addr)&&unpack<64>(d.slice_req_data[s])==request_data(t),
                     "registered hash slice did not preserve full previously accepted real NoC request");
                note(e,t,SliceIn);e.sliced[s]=t;
            }
            if(bit(d.slice_rsp_valid&d.slice_rsp_ready,s)) {
                need(slice[s].has_value(),"stock response without admitted live slice request");
                const auto t=*slice[s];const auto q=work[t];
                need(seen(t,LookupAnswer)&&d.slice_rsp_id[s]==q.id&&d.slice_rsp_addr[s]==q.addr&&
                     d.slice_rsp_op[s]==q.rsp&&d.slice_rsp_dst[s]==q.node&&!bit(d.slice_rsp_poison,s)&&
                     (q.miss?(seen(t,OwnerRead)&&seen(t,InstallAnswer)):(!seen(t,OwnerIn)&&!seen(t,Install)))&&
                     (t!=PutX||seen(t,ArrayWrite)),
                     "stock response bypassed genuine lookup, paid read/install, or the actual local PUTM write");
                note(e,t,SliceOut);e.slice_pay[s]=t;
            }
        }
    }
    void cache(Edge& e) {
        for(unsigned s=0;s<Nodes;++s) {
            if(bit(d.slc_cmd_valid&d.slc_cmd_ready,s)) {
                need(slice[s].has_value()&&!slc[s],"real SLC accepted an unowned or second command");
                const auto t=*slice[s];const auto q=work[t];
                const bool fill=bit(d.slc_cmd_fill,s),wr=bit(d.slc_cmd_write,s);
                need(d.slc_cmd_addr[s]==q.addr&&d.slc_cmd_id[s]==q.id&&d.slc_cmd_sector[s]==1&&
                     !bit(d.slc_cmd_evict,s)&&wr==(t==PutX),
                     "real stock cache command changed exact lower ID, address, selector or write direction");
                if(fill) {
                    need(q.miss&&seen(t,LookupAnswer)&&seen(t,OwnerRead)&&
                         unpack<64>(d.slc_cmd_data[s])==data[q.result],
                         "SLC install not sourced from true checked paid lower backing read");
                    note(e,t,Install);
                } else {
                    need(unpack<64>(d.slc_cmd_data[s])==request_data(t),
                         "stock lower lookup or PUTM changed original 512-bit data");
                    note(e,t,Lookup);
                }
                e.slc_new[s]=SlcCommand{t,fill,wr};
            }
            if(bit(d.array_write_fire,s)) {
                need(slc[s]&&(slc[s]->fill||slc[s]->write),"unexpected real cache array write");
                note(e,slc[s]->txn,ArrayWrite);
            }
            if(bit(d.slc_rsp_valid&d.slc_rsp_ready,s)) {
                need(slc[s].has_value(),"stock SLC paid an unowned command");
                const auto c=*slc[s];const auto q=work[c.txn];
                need(d.slc_rsp_id[s]==q.id&&!bit(d.slc_rsp_ecc_ue,s)&&
                     (!(c.fill||c.write)||seen(c.txn,ArrayWrite)),
                     "real SLC terminal had wrong tag, unrelated ECC status or early local array commit");
                if(c.fill) {
                    need(unpack<64>(d.slc_rsp_data[s])==data[q.result],"actual stock install returned wrong checked full beat");
                    note(e,c.txn,InstallAnswer);++n.slc_fills;
                } else {
                    need(bit(d.slc_rsp_hit,s)==!q.miss,"stock cache lookup hit/miss disagrees with actual mounted sector history");
                    if(!q.miss) {
                        need(unpack<64>(d.slc_rsp_data[s])==(c.write?request_data(c.txn):data[q.result])&&
                             bit(d.slc_rsp_dirty,s)==c.write,
                             "warm cache or real lower PUTM lost complete selected 64 bytes or private dirty state");
                        ++n.slc_hits;
                        if(c.txn==WarmA)++n.lower_warm;
                    }
                    note(e,c.txn,LookupAnswer);
                }
                e.slc_pay[s]=true;
            }
        }
    }

    void backing(Edge& e) {
        for(unsigned s=0;s<Nodes;++s) {
            const auto m=owner[s];
            const bool fv=bit(d.fill_req_valid,s),iv=bit(d.owner_in_valid,s);
            need(fv==iv&&bit(d.fill_req_ready,s)==(iv&&bit(d.owner_in_ready,s))&&
                 bit(d.owner_busy,s)==m.has_value()&&
                 bit(d.owner_backing_owed,s)==(m&&seen(*m,BackingIn)&&!seen(*m,BackingPay)),
                 "real untouched read mux/typed backing owner changed its accepted-order obligations");
            if(iv) {
                need(slice[s].has_value(),"stock raw fill without true slice owner");
                const auto t=*slice[s];const auto q=work[t];
                need(q.miss&&t!=LocalUpper&&seen(t,LookupAnswer)&&!seen(t,OwnerIn)&&
                     d.fill_req_addr[s]==q.addr&&d.fill_req_id[s]==q.id&&d.fill_req_partition[s]==part(q.addr)&&
                     d.owner_in_addr[s]==q.addr&&d.owner_in_id[s]==q.id&&d.owner_in_partition[s]==part(q.addr)&&
                     !bit(d.owner_in_write,s)&&!bit(d.owner_in_poison,s)&&!d.owner_in_strobe[s]&&
                     unpack<64>(d.owner_in_data[s])==Beat{},
                     "upper/warm/PUTM reached backing or true lower fill changed full original record");
                if(bit(d.owner_in_ready,s)) {
                    need(!m,"two live owned backing requests entered one typed slot");
                    note(e,t,OwnerIn);e.owner_new[s]=t;
                }
            }
            if(bit(d.backing_req_valid,s)) {
                need(m&&!seen(*m,BackingIn),"unowned or duplicate actual P97 slot request");
                const auto q=work[*m];
                need(!bit(d.backing_req_write,s)&&!bit(d.backing_req_poison,s)&&
                     d.backing_req_addr[s]==q.addr&&d.backing_req_id[s]==q.id&&
                     d.backing_req_partition[s]==part(q.addr)&&!d.backing_req_strobe[s]&&
                     unpack<64>(d.backing_req_data[s])==Beat{},
                     "registered backing READ lost exact 48-bit lower address/tag or invented write data");
                if(bit(d.backing_req_ready,s))note(e,*m,BackingIn);
            }
            if(bit(d.backing_rsp_valid,s)) {
                need(m&&seen(*m,FgPay)&&!seen(*m,BackingPay),"P97 result preceded true stripe return or lacked owner");
                const auto q=work[*m];
                need(d.backing_rsp_addr[s]==q.addr&&d.backing_rsp_id[s]==q.id&&
                     !bit(d.backing_rsp_error,s)&&!bit(d.backing_rsp_poison,s)&&unpack<64>(d.backing_rsp_data[s])==data[q.result],
                     "P97 returned another namespace, address, or corrupted checked whole word");
                if(bit(d.backing_rsp_ready,s))note(e,*m,BackingPay);
            }
            if(bit(d.owner_read_valid,s)) {
                need(m&&seen(*m,BackingPay)&&slice[s]==m,"stock fill owner returned an unowned/early response");
                const auto q=work[*m];
                need(d.owner_read_addr[s]==q.addr&&d.owner_read_id[s]==q.id&&
                     !bit(d.owner_read_error,s)&&!bit(d.owner_read_poison,s)&&unpack<64>(d.owner_read_data[s])==data[q.result],
                     "typed public read feed lost precise identity/data or manufactured error");
                if(bit(d.owner_read_ready,s)){note(e,*m,OwnerRead);e.owner_pay[s]=m;}
            }
        }
    }
    Tx native_candidate(unsigned lane) {
        std::optional<Tx> found;
        for(const auto t:owner)
            if(t&&stripe(work[*t].addr)==lane&&seen(*t,LaneIn)&&!seen(*t,NativeIn)){
                need(!found,"fixture admitted more than one true read onto a private physical lane");
                found=t;
            }
        need(found.has_value(),"native controller saw a READ without an older real lane booking");
        return *found;
    }
    void guard(Edge& e) {
        for(unsigned s=0;s<Nodes;++s) {
            if(!bit(d.fg_req_valid,s))continue;
            need(owner[s]&&seen(*owner[s],BackingIn)&&!seen(*owner[s],FgIn),
                 "actual P97 foreground accepted an unowned or duplicate record");
            const auto t=*owner[s];const auto q=work[t];
            need(d.fg_req_beat[s]==q.addr/64&&d.fg_req_tag[s]==q.id&&!bit(d.fg_req_write,s)&&
                 !d.fg_req_strobe[s]&&unpack<64>(d.fg_req_data[s])==Beat{},
                 "native foreground link failed to preserve full 26-bit beat/client/tag or clean READ envelope");
            if(bit(d.fg_req_ready,s))note(e,t,FgIn);
        }
        for(unsigned l=0;l<Lanes;++l) {
            for(unsigned s=0;s<Nodes;++s) {
                const bool rv=bit(d.lane_req_valid[l],s),sv=bit(d.lane_rsp_valid[l],s);
                if(!rv&&!sv)continue;
                need(owner[s].has_value(),"banked route used a lane or return with no qualified foreground owner");
                const auto t=*owner[s];const auto q=work[t];
                need(l==stripe(q.addr),"real banked guard chose wrong physical stripe");
                if(rv) {
                    need(seen(t,FgIn)&&!seen(t,LaneIn)&&d.lane_req_beat[l][s]==local(q.addr)&&
                         d.lane_req_tag[l][s]==q.id&&d.lane_req_op[l][s]==0,
                         "guard lane request changed full selected beat, op or original tag");
                    if(bit(d.lane_req_ready[l],s))note(e,t,LaneIn);
                }
                if(sv) {
                    need(seen(t,NativePay)&&!seen(t,LanePay)&&d.lane_rsp_tag[l][s]==q.id&&d.lane_rsp_op[l][s]==0&&
                         !bit(d.lane_rsp_corrected[l],s)&&!bit(d.lane_rsp_error[l],s),
                         "real lane return preceded its physical terminal or changed type/tag/status");
                    if(bit(d.lane_rsp_ready[l],s))note(e,t,LanePay);
                }
            }
            if(bit(d.native_req_valid,l)) {
                need(d.media_open&&!flight[l],"actual lower native READ overlapped unowned previous debt");
                const auto t=native_candidate(l);const auto q=work[t];
                need(d.native_req_beat[l]==local(q.addr)&&!bit(d.native_req_write,l)&&
                     unpack<64>(d.native_req_data[l])==Beat{},"controller did not see exact normalized clean READ");
                if(bit(d.native_req_ready,l)){
                    note(e,t,NativeIn);
                    e.native_new[l]=Flight{t,unsigned(d.native_req_tag[l]),0,0,false,false,{}};
                }
            }
            if(bit(d.native_rsp_valid,l)) {
                need(flight[l]&&flight[l]->paid,"actual controller response lacked older accepted matching PHY token");
                const auto f=*flight[l];const auto q=work[f.txn];
                need(seen(f.txn,PhysicalPay)&&d.native_rsp_tag[l]==f.native_tag&&!bit(d.native_rsp_write,l)&&
                     !bit(d.native_rsp_corrected,l)&&!bit(d.native_rsp_error,l)&&
                     unpack<64>(d.native_rsp_data[l])==data[q.result],
                     "actual native return changed dynamically captured tag, direction, RS data or status");
                if(bit(d.native_rsp_ready,l)){note(e,f.txn,NativePay);e.native_pay[l]=true;}
            }
        }
        for(unsigned s=0;s<Nodes;++s) {
            if(!bit(d.fg_rsp_valid,s))continue;
            need(owner[s].has_value(),"foreground terminal had no true original captured owner");
            const auto t=*owner[s];const auto q=work[t];
            need(seen(t,NativePay)&&!seen(t,FgPay)&&d.fg_rsp_tag[s]==q.id&&!bit(d.fg_rsp_write,s)&&
                 !bit(d.fg_rsp_corrected,s)&&!bit(d.fg_rsp_error,s)&&unpack<64>(d.fg_rsp_data[s])==data[q.result],
                 "P97 foreground terminal did not match earlier checked native return");
            if(bit(d.fg_rsp_ready,s)){
                need(now(e,t,LanePay),"foreground take lacked its genuine same-edge selected lane return");
                note(e,t,FgPay);
            }
        }
    }
    void physical(Edge& e) {
        for(unsigned l=0;l<Lanes;++l) {
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned op=d.phy_cmd_op[l],bank=d.phy_cmd_bank[l],row=d.phy_cmd_row[l],col=d.phy_cmd_col[l];
                const auto code=unpack<72>(d.phy_cmd_wcode[l]);
                const unsigned token=d.phy_cmd_token[l];
                if(op==Wr)++n.phy_writes;
                need(bank<8&&op<=Ref&&!n.phy_writes,"unsupported modeled command or unexpectedly persistent WRITE");
                const auto open=rows[l][bank];
                if(op==Rd) {
                    need(d.media_open&&flight[l]&&!flight[l]->booked&&open&&*open==row&&code==Code{},
                         "physical read without activated row, older native debt or canonical zero write word");
                    auto f=*flight[l];const auto q=work[f.txn];
                    const Wide full=((Wide(row)*8+bank)*64+col)*256+64*l;
                    need(seen(f.txn,NativeIn)&&full==q.addr&&full!=U,
                         "true physical RD used forbidden sibling or a different full authorized address");
                    f.booked=true;f.phy_token=token;f.due=cycle+4;f.code=media[q.result];
                    note(e,f.txn,CasIn);e.new_cas[l]=f;
                } else {
                    need(token==0&&code==Code{},"maintenance improperly carried data or completion token");
                    if(op==Act) {
                        need(!open,"ACT targeted an already-open bank");e.activate_bank[l]=bank;e.activate_row[l]=row;
                    } else if(op==Pre) {
                        need(open.has_value(),"PRE targeted a closed bank");e.precharge_bank[l]=bank;
                    } else {
                        need(!open,"REF targeted a still-open bank");e.ref[l]=true;
                    }
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(flight[l]&&flight[l]->booked&&!flight[l]->paid,
                     "PHY model was about to issue a result without an earlier observed accepted exact READ");
                const auto f=*flight[l];
                need(f.due<=cycle&&d.phy_cpl_token[l]==f.phy_token&&!bit(d.phy_cpl_write,l)&&
                     !bit(d.phy_cpl_error,l)&&unpack<72>(d.phy_cpl_rcode[l])==f.code,
                     "modeled response changed actual owned physical token or independently generated RS codeword");
                if(bit(d.phy_cpl_ready,l)){note(e,f.txn,PhysicalPay);e.phy_pay[l]=true;}
            }
        }
    }

    void commit(const Edge& e) {
        if(e.format){++n.format;d.media_format_valid=0;}
        for(unsigned t=0;t<TxCount;++t) {
            for(unsigned m=0;m<Marks;++m)
                if(bit(e.marks[t],m))proof[t].times[m]=cycle;
            n.guard_pass+=now(e,Tx(t),GuardIssue);
            n.guard_return+=now(e,Tx(t),GuardReturn);
            if(now(e,Tx(t),HopHead)){
                if(work[t].node==0)++n.east_heads;else ++n.west_heads;
            }
            n.putm_tails+=now(e,Tx(t),HopTail);
            n.mesh_req+=now(e,Tx(t),MeshIn);
            n.slc_writes+=now(e,Tx(t),ArrayWrite);
            n.backing_req+=now(e,Tx(t),BackingIn);
            n.fg_req+=now(e,Tx(t),FgIn);
            n.lane_req+=now(e,Tx(t),LaneIn);
            n.native_req+=now(e,Tx(t),NativeIn);
        }
        for(unsigned p=0;p<Nodes;++p) {
            if(e.front[p]){
                ++n.core_req;core[p]=e.front[p];offer[p].reset();d.core_req_valid&=~(1u<<p);
            }
            if(e.sliced[p]){++n.slice_req;slice[p]=e.sliced[p];}
            if(e.slice_pay[p])slice[p].reset();
            if(e.slc_new[p])slc[p]=e.slc_new[p];
            if(e.slc_pay[p])slc[p].reset();
            if(e.owner_new[p]){++n.owner_req;owner[p]=e.owner_new[p];}
            if(e.owner_pay[p]){++n.typed_reads;owner[p].reset();}
            if(e.core_result[p]&&!e.core_pay[p]){
                held_core[p]=e.core_result[p];
                if(core[p]==LocalUpper)++n.local_hold;
            }
            if(e.core_pay[p]){
                ++n.core_rsp;
                if(*e.core_pay[p]==LocalUpper)++n.local_err;
                if(*e.core_pay[p]==PutX)++n.stock_wb_ack;
                core[p].reset();held_core[p].reset();
            }
        }
        for(unsigned l=0;l<Lanes;++l) {
            if(e.activate_bank[l])rows[l][*e.activate_bank[l]]=e.activate_row[l];
            if(e.precharge_bank[l])rows[l][*e.precharge_bank[l]].reset();
            if(e.ref[l])ref_mask|=1u<<l;
            if(e.native_new[l])flight[l]=e.native_new[l];
            if(e.new_cas[l]){flight[l]=e.new_cas[l];++n.phy_reads;}
            if(e.phy_pay[l]){flight[l]->paid=true;++n.phy_complete;}
            if(e.native_pay[l])flight[l].reset();
        }
    }
    void tick() {
        need(cycle<2200,"mounted single-sector witness exceeded its explicit clock bound");
        d.clk=0;drive_phy();d.eval();
        Edge e;
        if(!d.reset){
            check_environment(e);front(e);noc(e);cache(e);backing(e);guard(e);physical(e);
        }
        d.clk=1;d.eval();
        if(!d.reset)commit(e);
        ++cycle;d.clk=0;drive_phy();d.eval();
    }
    void reset_and_mount() {
        d.clk=0;d.reset=1;d.media_format_valid=d.media_format=0;
        d.core_req_valid=d.core_rsp_ready=d.core_snp_rsp_valid=d.core_snp_rsp_dirty=d.write_receipt_ready=0;
        d.core_snp_ready=3;
        d.qos_cfg=(Wide(1)<<21)|(Wide(2)<<25)|(Wide(4)<<29)|(Wide(8)<<33)|
                  (Wide(16)<<13)|(Wide(128)<<1)|1;
        for(unsigned s=0;s<Nodes;++s) {
            d.core_req_id[s]=d.core_req_op[s]=d.core_req_sector[s]=d.core_req_partition[s]=d.core_req_qos[s]=0;
            d.core_req_addr[s]=0;pack(d.core_req_data[s],Beat{});
            d.core_snp_rsp_id[s]=d.core_snp_rsp_dst[s]=d.core_snp_rsp_op[s]=d.core_snp_rsp_state[s]=0;
            d.core_snp_rsp_addr[s]=d.core_snp_rsp_sector[s]=0;pack(d.core_snp_rsp_data[s],Beat{});
        }
        data_image();step(6);
        d.reset=0;tick();
        d.media_format=1;d.media_format_valid=1;tick();
        need(d.media_open&&n.format==1,"actual P97 did not accept intentional RS1 format");
    }
    void start(Tx t) {
        const auto q=work[t];const auto p=q.node;
        need(!offer[p]&&!core[p]&&!seen(t,CoreIn),"driver replaced a real outstanding requester");
        d.core_req_id[p]=q.id;d.core_req_op[p]=q.opcode;d.core_req_addr[p]=q.addr;
        d.core_req_sector[p]=q.mask;d.core_req_partition[p]=part(q.addr);d.core_req_qos[p]=1;
        pack(d.core_req_data[p],request_data(t));
        offer[p]=t;d.core_req_valid|=1u<<p;
    }
    void hold(Tx t) {
        const auto p=work[t].node;
        until([&]{return core[p]==t&&held_core[p].has_value();},"original owned core result never offered");
    }
    void take(Tx t,unsigned more_hold=0) {
        const auto p=work[t].node;
        hold(t);step(more_hold);d.core_rsp_ready|=1u<<p;tick();d.core_rsp_ready&=~(1u<<p);
        need(seen(t,CorePay)&&!core[p]&&!held_core[p],"exact public owner never paid actual held result");
    }
    void mounted() {
        phase="genuinely_warm_lower_stock_before_testing_sibling";
        start(FirstA);take(FirstA,3);
        need(seen(FirstA,GuardIssue)&&seen(FirstA,GuardReturn)&&seen(FirstA,PhysicalPay)&&
             seen(FirstA,InstallAnswer)&&n.phy_reads==1&&n.typed_reads==1,
             "first accepted aligned lower line was not physically paid and genuinely installed before upper test");

        phase="local_upper_ERR_held_with_genuine_other_core_progress";
        start(LocalUpper);hold(LocalUpper);step(8);
        need(n.local_hold>=8&&!seen(LocalUpper,GuardIssue)&&!seen(LocalUpper,HopHead)&&
             !seen(LocalUpper,SliceIn)&&n.phy_reads==1&&n.owner_req==1,
             "unsupported upper reached guard output, NoC, stock or real backing while lower was warm");
        start(PeerH);take(PeerH,5);
        need(n.peer_during_local==1&&seen(PeerH,PhysicalPay)&&seen(PeerH,GuardReturn)&&n.phy_reads==2&&
             !seen(LocalUpper,CorePay)&&held_core[1]&&*held_core[1]==expected(LocalUpper),
             "unrelated genuine high peer did not make real modeled memory and core progress during same-ID local hold");
        take(LocalUpper);

        phase="actual_lower_warm_unchanged_and_new_lower_backing_read";
        const auto before=n.phy_reads;
        start(WarmA);take(WarmA,3);
        need(n.lower_warm==1&&seen(WarmA,LookupAnswer)&&!seen(WarmA,OwnerIn)&&n.phy_reads==before&&
             n.typed_reads==before&&proof[WarmA].times[CoreIn]>proof[LocalUpper].times[CorePay],
             "normal warm lower lost original bytes/hit or repeated backing after held local rejection");
        start(FreshX);take(FreshX);
        need(seen(FreshX,PhysicalPay)&&seen(FreshX,InstallAnswer)&&n.phy_reads==before+1,
             "genuine new lawful lower did not route to actual PHY and cache after rejection");

        phase="real_lower_GETM_and_PUTM_WB_ACK_not_physical_write";
        start(OwnX);take(OwnX);
        start(PutX);take(PutX,5);step(8);
        need(proof[PutX].times[CoreIn]>proof[OwnX].times[CorePay]&&seen(PutX,ArrayWrite)&&
             n.stock_wb_ack==1&&n.phy_reads==3&&n.phy_complete==3&&n.typed_reads==3,
             "genuine local lower PUTM was not preceded by authentic M grant or confused WB_ACK with persistence");
    }
    void close() {
        constexpr std::array<Mark,13> media_path{OwnerIn,BackingIn,FgIn,LaneIn,NativeIn,CasIn,
            PhysicalPay,NativePay,LanePay,FgPay,BackingPay,OwnerRead,InstallAnswer};
        constexpr std::array<Mark,10> core_path{CoreIn,GuardIssue,HopHead,MeshIn,SliceIn,Lookup,
            LookupAnswer,SliceOut,GuardReturn,CorePay};
        for(unsigned i=0;i<TxCount;++i){
            const auto t=Tx(i);
            const auto q=work[t];const auto& ledger=proof[t];
            if(t==LocalUpper){
                for(unsigned m=0;m<Marks;++m)
                    need(seen(t,Mark(m))==(m==CoreIn||m==CorePay),"local unsupported sibling had hidden stock/PHY side effect");
                need(ledger.times[CoreIn]<ledger.times[CorePay],"local result preceded original acceptance");
                continue;
            }
            unsigned prior=0;
            for(const auto m:core_path){
                need(seen(t,m)&&ledger.times[m]>prior,"genuine original transport skipped/reordered a committed core/cache stage");
                prior=ledger.times[m];
            }
            prior=ledger.times[LookupAnswer];
            for(const auto m:media_path){
                need(seen(t,m)==q.miss,"stock cache hit or writeback acknowledgment shared lower media authority");
                if(q.miss){
                    need(ledger.times[m]>prior||(m==FgPay&&ledger.times[m]==prior),
                         "real typed guard/native/physical path reordered/merged an independent affected read stage");
                    prior=ledger.times[m];
                }
            }
            if(t==PutX)need(seen(t,HopTail)&&seen(t,ArrayWrite),"real PUTM did not traverse genuine data flit and local bank");
        }
        for(const auto& x:flight)need(!x,"unsettled actual physical data debt");
        for(unsigned s=0;s<Nodes;++s)
            need(!offer[s]&&!core[s]&&!slice[s]&&!owner[s]&&!slc[s]&&!held_core[s],
                 "test ended before all real lower/locally-denied transport settled");
        need(n.format==1&&n.core_req==7&&n.core_rsp==7&&n.guard_pass==6&&n.guard_return==6&&
             n.east_heads==1&&n.west_heads==5&&n.putm_tails==1&&n.mesh_req==6&&n.slice_req==6&&
             n.slc_hits==3&&n.slc_fills==3&&n.slc_writes==4&&n.owner_req==3&&n.backing_req==3&&
             n.fg_req==3&&n.lane_req==3&&n.native_req==3&&n.phy_reads==3&&!n.phy_writes&&n.phy_complete==3&&
             n.typed_reads==3&&n.local_err==1&&n.local_hold>=8&&n.peer_during_local==1&&
             n.lower_warm==1&&n.stock_wb_ack==1,
             "actual causal counts did not match seven original core transactions with exactly three physical reads");
    }
public:
    void execute() {
        reset_and_mount();mounted();close();d.final();
        std::cout<<"PASS p2_single_sector_guarded_rs_soc_mounted"
                 <<" checks="<<checks<<" cycles="<<cycle<<" core_req="<<n.core_req<<" core_rsp="<<n.core_rsp
                 <<" guard_pass="<<n.guard_pass<<" guard_return="<<n.guard_return
                 <<" east_heads="<<n.east_heads<<" west_heads="<<n.west_heads<<" putm_tails="<<n.putm_tails
                 <<" mesh_req="<<n.mesh_req<<" slice_req="<<n.slice_req<<" slc_hits="<<n.slc_hits
                 <<" slc_fills="<<n.slc_fills<<" slc_writes="<<n.slc_writes<<" owner_req="<<n.owner_req
                 <<" backing_req="<<n.backing_req<<" fg_req="<<n.fg_req<<" lane_req="<<n.lane_req
                 <<" native_req="<<n.native_req<<" phy_reads="<<n.phy_reads<<" phy_writes="<<n.phy_writes
                 <<" phy_complete="<<n.phy_complete<<" typed_reads="<<n.typed_reads
                 <<" local_err="<<n.local_err<<" local_hold="<<n.local_hold<<" peer_during_local="<<n.peer_during_local
                 <<" lower_warm="<<n.lower_warm<<" stock_wb_ack="<<n.stock_wb_ack<<" refresh_mask="<<ref_mask<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    try {
        if(argc!=1)throw std::invalid_argument("mounted check expects no arguments");
        Verilated::commandArgs(argc,argv);
        Bench().execute();
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<"FAIL p2_single_sector_guarded_rs_soc_mounted: "<<e.what()<<'\n';
        return 1;
    }
}
