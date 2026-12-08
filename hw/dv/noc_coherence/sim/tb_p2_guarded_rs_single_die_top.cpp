// SPDX-License-Identifier: Apache-2.0
// Verify the optional single-die P2 composition through original typed core
// ports and accepted modeled physical commands/completions. The only media
// update is the real matched, clean WRITE completion. Internal taps are read-only.
#include "Vtb_p2_guarded_rs_single_die_top.h"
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
using Byte = std::uint8_t;
using Wide = std::uint64_t;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
#include "p102_rs_codeword_ref.hpp"

constexpr unsigned Nodes=2, Lanes=4, NoCycle=std::numeric_limits<unsigned>::max();
constexpr unsigned GetS=1, GetM=2, PutM=7;
constexpr unsigned DataS=1, DataE=2, DataM=4, WritebackAck=11, Error=12;
constexpr unsigned Invalid=0, Shared=1, Exclusive=2, Modified=4;
constexpr unsigned Act=0, Pre=1, Read=2, Write=3, Ref=4;
constexpr Wide A=0x2000, X=0x2200, U=0x2400, V=0x2600, Y=0x2800;
constexpr Wide H=0xffffff80ULL, E=0xffffff00ULL;
constexpr unsigned SharedID=0x52, ReplaceID=0xa4;
constexpr Wide FullStrobe=std::numeric_limits<Wide>::max();
constexpr bool bit(Wide v,unsigned i) {return ((v>>i)&1u)!=0;}
constexpr unsigned stripe(Wide a) {return unsigned((a>>6)&3u);}
constexpr unsigned local(Wide a) {return unsigned(a>>8);}
constexpr unsigned home(Wide a) {
    const Wide g=a>>8;return unsigned((g^(g>>4)^(g>>9))&1u);
}
constexpr unsigned part(Wide a) {return home(a)?6u:1u;}
constexpr unsigned slc_set(Wide a) {return unsigned((a>>7)&3u);}
constexpr unsigned directory_set(Wide a) {return unsigned((a>>7)&7u);}
static_assert(home(A)==0&&home(X)==0&&home(U)==0&&home(V)==0&&home(Y)==0&&home(H)==1&&home(E)==1);
static_assert(slc_set(A)==0&&slc_set(X)==0&&slc_set(U)==0&&slc_set(V)==0&&slc_set(Y)==0);
static_assert(directory_set(A)==0&&directory_set(U)==0&&directory_set(Y)==0&&
              directory_set(X)==4&&directory_set(V)==4);
static_assert(((A|X|U|V|Y|H|E)&127u)==0&&stripe(H)==2&&stripe(E)==0);
static_assert(Y+64==0x2840&&H+128==0x100000000ULL&&local(H)==0xffffffu);

enum class Mode {Mounted,ReadError,Wrong};
enum Image : unsigned {AOld,XOld,YOld,HOld,EOld,AChanged,UOld,VOld,Zero,Images};
enum Tx : unsigned {
    BeginA,PeerH,WarmA,GetOwnerA,DirtyA,BeginX,BeginU,BeginV,ReplaceY,RefetchA,
    MediaE,ErrorPeerA,ColdA,ColdH,TxCount
};
enum Transfer : unsigned {ARead,HRead,XRead,URead,VRead,YRead,ADirtyWrite,AFreshRead,EFailedRead,PeerAfterError,Transfers};
struct Request {unsigned node,id,op; Wide addr; unsigned reply,grant; Image data; bool hit;};
constexpr std::array<Request,TxCount> req{{
    {1,SharedID,GetS,A,DataE,Exclusive,AOld,false},
    {0,SharedID,GetS,H,DataE,Exclusive,HOld,false},
    {1,0x53,GetS,A,DataS,Shared,AOld,true},
    {1,0x54,GetM,A,DataM,Modified,AOld,true},
    {1,0x55,PutM,A,WritebackAck,Invalid,Zero,true},
    {1,0x56,GetS,X,DataE,Exclusive,XOld,false},
    {1,0x57,GetS,U,DataE,Exclusive,UOld,false},
    {1,0x58,GetS,V,DataE,Exclusive,VOld,false},
    {1,ReplaceID,GetS,Y,DataE,Exclusive,YOld,false},
    {1,ReplaceID,GetS,A,DataE,Exclusive,AChanged,false},
    {0,0x61,GetS,E,Error,Invalid,Zero,false},
    {1,0x61,GetS,A,DataE,Exclusive,AOld,false},
    {1,0x72,GetS,A,0,Invalid,Zero,false},
    {0,0x72,GetS,H,0,Invalid,Zero,false},
}};
struct Operation {Tx job;Wide addr;Image image;bool write,error;};
constexpr std::array<Operation,Transfers> op{{
    {BeginA,A,AOld,false,false}, {PeerH,H,HOld,false,false},
    {BeginX,X,XOld,false,false}, {BeginU,U,UOld,false,false},
    {BeginV,V,VOld,false,false}, {ReplaceY,Y,YOld,false,false},
    {ReplaceY,A,AChanged,true,false}, {RefetchA,A,AChanged,false,false},
    {MediaE,E,EOld,false,true}, {ErrorPeerA,A,AOld,false,false},
}};
constexpr Transfer rd_for(Tx t) {
    switch(t) {
    case BeginA:return ARead; case PeerH:return HRead; case BeginX:return XRead;
    case BeginU:return URead; case BeginV:return VRead; case ReplaceY:return YRead;
    case RefetchA:return AFreshRead; case MediaE:return EFailedRead;
    case ErrorPeerA:return PeerAfterError; default:return Transfers;
    }
}
struct Record {
    Wide addr=0,strobe=0;
    unsigned id=0,partition=0;
    bool write=false,poison=false;
    Beat data{};
    bool operator==(const Record& r) const {
        return addr==r.addr&&strobe==r.strobe&&id==r.id&&partition==r.partition&&
               write==r.write&&poison==r.poison&&data==r.data;
    }
};
struct Reply {
    Wide addr=0;
    unsigned id=0;
    bool error=false,poison=false;
    Beat data{};
    bool operator==(const Reply& r) const {
        return addr==r.addr&&id==r.id&&error==r.error&&poison==r.poison&&data==r.data;
    }
};
struct CoreReply {
    Wide addr=0;
    unsigned id=0,src=0,dst=0,kind=0,grant=0,sector=0;
    bool dirty=false,ce=false,ue=false,poison=false;
    Beat data{};
    bool operator==(const CoreReply& r) const {
        return addr==r.addr&&id==r.id&&src==r.src&&dst==r.dst&&kind==r.kind&&
               grant==r.grant&&sector==r.sector&&dirty==r.dirty&&ce==r.ce&&
               ue==r.ue&&poison==r.poison&&data==r.data;
    }
};
struct WriteReceipt {
    Wide addr=0,strobe=0;
    unsigned id=0,partition=0,status=0;
    bool operator==(const WriteReceipt& r) const {
        return addr==r.addr&&strobe==r.strobe&&id==r.id&&partition==r.partition&&status==r.status;
    }
};

// The C++ clock monitors one common pre-edge snapshot, then commits the
// ledger only after executing the actual rising edge.
enum TxStage : unsigned {
    Inject=1u<<0, Head=1u<<1, Tail=1u<<2, Mesh=1u<<3, Slice=1u<<4,
    Lookup=1u<<5, LookupResult=1u<<6, Install=1u<<7, InstallResult=1u<<8,
    CacheWrite=1u<<9, FillIssue=1u<<10, SliceReply=1u<<11, CorePay=1u<<12, VictimRead=1u<<13
};
enum MemStage : unsigned {
    Capture=0,BackReq,Foreground,Lane,Native,CasAccept,PhyPay,NativePay,
    LanePay,ForegroundPay,BackPay,TypedPay,MemStages
};
struct Debt {
    std::array<unsigned,MemStages> time{};
    Debt(){time.fill(NoCycle);}
    bool has(MemStage s) const{return time[s]!=NoCycle;}
};
struct Flight {
    Transfer transfer=Transfers;
    unsigned token=0,due=0;
    bool booked=false,paid=false;
    Code snapshot{};
    unsigned native_tag=0;
};
struct SlcCommand {Tx t;bool fill,write;};
struct Counters {
    unsigned formats=0, core_tx=0, core_rsp=0, eastern_req=0, western_req=0, mesh_req=0,slice_req=0;
    unsigned slc_hits=0,slc_fills=0,slc_writes=0,victim_reads=0,wb_enq=0,wb_pop=0;
    unsigned owner_captures=0,backing_issues=0,foreground=0,lanes=0,native=0;
    unsigned phy_reads=0,phy_writes=0,phy_pays=0,phy_errors=0,typed_reads=0,typed_writes=0,core_errors=0;
    unsigned east_peer_under_old=0,old_read_hold=0,core_rsp_hold=0,physical_write_hold=0;
    unsigned write_receipt_hold=0,refetch_physical_hold=0,refetch_receipt_hold=0,new_read_after_receipt=0;
    unsigned cold_fill_hold=0;
};
struct Edge {
    std::array<unsigned,TxCount> tx{};
    std::array<unsigned,Transfers> mem{};
    std::array<std::optional<Tx>,Nodes> accepted{},core_done{};
    std::array<std::optional<CoreReply>,Nodes> core_head{};
    std::array<std::optional<Tx>,Nodes> admitted{},slice_done{};
    std::array<std::optional<SlcCommand>,Nodes> slc_cmd{};
    std::array<bool,Nodes> slc_done{};
    std::array<std::optional<Transfer>,Nodes> owner_in{},owner_out{};
    std::array<std::optional<WriteReceipt>,Nodes> receipt_head{};
    std::array<std::optional<Flight>,Lanes> native_new{},cas{};
    std::array<bool,Lanes> phy_pay{},native_pay{},refresh{};
    std::array<std::optional<unsigned>,Lanes> open_bank{},open_row{},close_bank{};
    std::array<std::optional<Record>,Nodes> backing_offer{};
    bool format=false,wb_enq=false,wb_pop=false;
};

class Bench {
    Vtb_p2_guarded_rs_single_die_top d;
    const Mode mode;
    const char* phase="reset";
    unsigned cycle=0,checks=0;
    Counters n{};
    std::array<Beat,Images> image{};
    std::array<Code,Images> code{},media_store{};
    std::array<unsigned,TxCount> steps{};
    std::array<Debt,Transfers> debt{};
    std::array<bool,Transfers> scheduled{};
    std::array<std::optional<Tx>,Nodes> offer{},core{},slice{};
    std::array<std::optional<SlcCommand>,Nodes> slc{};
    std::array<std::optional<CoreReply>,Nodes> held_core{};
    std::array<std::optional<Transfer>,Nodes> owner{};
    std::array<std::optional<WriteReceipt>,Nodes> held_write{};
    std::array<std::optional<Record>,Nodes> held_backing{};
    std::array<std::optional<Flight>,Lanes> flight{};
    std::array<std::array<std::optional<unsigned>,8>,Lanes> bank_rows{};
    unsigned mounted_refresh=0,cold_refresh=0;
    bool pay_old_read=false,pay_dirty_write=false;
    std::optional<WriteReceipt> accepted_write{};

    void need(bool ok,const char* msg) {
        ++checks;
        if(!ok)throw std::runtime_error("cycle="+std::to_string(cycle)+" phase="+phase+" "+msg);
    }
    bool occurred(Tx t,TxStage s) const{return (steps[t]&s)!=0;}
    void mark_in(Edge& e,Tx t,TxStage s) {
        need(!((steps[t]|e.tx[t])&s),"duplicate clocked core/NoC/SLC stage");
        e.tx[t]|=s;
    }
    void mark_in(Edge& e,Transfer m,MemStage s) {
        need(!debt[m].has(s)&&!bit(e.mem[m],s),"duplicate clocked owner/guard/PHY stage");
        e.mem[m]|=1u<<s;
    }
    bool edge_mem(const Edge& e,Transfer m,MemStage s)const {return bit(e.mem[m],s);}
    template<class P> void until(P predicate,const char* why) {
        for(unsigned i=0;i<1200&&!predicate();++i)tick();
        need(predicate(),why);
    }
    void run(unsigned count){while(count--)tick();}
    bool outstanding(Transfer m) const {
        const auto& f=flight[stripe(op[m].addr)];return f&&f->transfer==m&&f->booked&&!f->paid;
    }
    bool authorized_completion(Transfer m) const {
        return (m!=ARead||pay_old_read)&&(m!=ADirtyWrite||pay_dirty_write);
    }
    bool cold() const {return mode==Mode::Wrong;}
    Wide physical(unsigned l,unsigned bank,unsigned row,unsigned col) const {
        return ((Wide(row)*8u+bank)*64u+col)*256u+64u*l;
    }
    Image cell(Wide a) const {
        switch(a) {
        case A:return AOld;case X:return XOld;case U:return UOld;case V:return VOld;
        case Y:return YOld;case H:return HOld;case E:return EOld;
        default:throw std::logic_error("test selected an unknown backing beat");
        }
    }
    const Code& prior_code(Transfer m)const {
        return m==AFreshRead?code[AChanged]:code[cell(op[m].addr)];
    }
    Beat source(Tx t)const {return t==DirtyA?image[AChanged]:Beat{};}
    Beat terminal_data(Transfer m)const {
        return op[m].error||op[m].write?Beat{}:image[op[m].image];
    }
    Record wanted(Transfer m)const {
        const auto& x=op[m];
        return {x.addr,x.write?FullStrobe:0,req[x.job].id,part(x.addr),x.write,false,
                x.write?image[x.image]:Beat{}};
    }
    Reply wanted_read(Transfer m)const {
        const auto& x=op[m];
        return {x.addr,req[x.job].id,x.error,x.error,terminal_data(m)};
    }
    WriteReceipt wanted_write(Transfer m)const {
        const auto q=wanted(m);
        return {q.addr,q.strobe,q.id,q.partition,0};
    }
    Transfer indexed_read(unsigned s) {
        need(slice[s].has_value(),"fill path showed a record without an original accepted slice transaction");
        return rd_for(*slice[s]);
    }
    void seed() {
        Beat anchor{};
        for(unsigned i=0;i<64;++i)anchor[i]=Byte(i);
        const std::array<Byte,8> parity{0xa9,0xdc,0x83,0xc2,0x20,0x87,0x5d,0x8b};
        const auto proof=encode(anchor);
        need(std::equal(parity.begin(),parity.end(),proof.begin()+64),"independent RS1 parity anchor changed");
        for(unsigned i=0;i<Zero;++i) {
            image[i]=pattern(0x35+29*i);
            code[i]=encode(image[i]);
            for(unsigned j=0;j<i;++j)need(code[i]!=code[j],"modeled images must be distinct");
        }
        for(unsigned i=0;i<64;++i)
            need(image[AChanged][i]!=image[AOld][i],"writeback must change every byte of A");
        media_store=code;
    }

    void drive_phy() {
        d.phy_cmd_ready=15;
        d.phy_cpl_valid=d.phy_cpl_write=d.phy_cpl_error=0;
        for(unsigned l=0;l<Lanes;++l) {
            const auto& f=flight[l];
            d.phy_cpl_token[l]=0;
            pack(d.phy_cpl_rcode[l],Code{});
            if(!f||!f->booked||f->paid||f->due>cycle||!authorized_completion(f->transfer))continue;
            const auto& x=op[f->transfer];
            d.phy_cpl_valid|=1u<<l;
            d.phy_cpl_token[l]=f->token;
            if(x.write)d.phy_cpl_write|=1u<<l;
            if(x.error)d.phy_cpl_error|=1u<<l;
            if(!x.write&&!x.error)pack(d.phy_cpl_rcode[l],f->snapshot);
        }
    }
    void header(Edge& e) {
        need(d.configuration_ok&&d.backing_windows_ok&&d.storage_format==1&&
             !d.owner_protocol_fault&&!d.backing_slice_protocol_fault&&
             !d.owner_parked&&!d.backing_slice_parked&&!d.noc_deadlock_alert&&
             !d.phy_protocol_fault&&!d.guard_protocol_fault&&!d.lane_guard_protocol_fault&&
             !d.router_protocol_fault&&!d.span_protocol_fault&&!d.patrol_protocol_fault&&!d.refresh_overdue,
             "unexpected configured owner, backing, NoC, patrol, guard or modeled PHY diagnostic");
        need(!d.noc_ecc_ue_alert||(mode==Mode::ReadError&&debt[EFailedRead].has(BackPay)),
             "unexpected NoC UE diagnostic before a genuinely owned media error");
        need(bool(d.media_format_ready)==(n.formats==0)&&
             bool(d.media_open)==(n.formats==1&&!cold())&&
             bool(d.media_format_fault)==(n.formats==1&&cold()),
             "real one-shot P97 format declaration/mounted state changed");
        e.format=d.media_format_valid&&d.media_format_ready;
        if(e.format)
            need(n.formats==0&&d.media_format==(cold()?0:1)&&!d.media_open,
                 "mount was immediate, repeated, or for the wrong actual declared type");

        if(!d.media_open) {
            // The old core/NoC ingress can itself accept work. Closure is
            // measured only at the downstream backing and actual data PHY.
            need(!d.owner_in_ready&&!d.owner_busy&&!d.owner_backing_owed&&!d.owner_read_valid&&
                 !d.backing_req_ready&&!d.backing_req_valid&&!d.backing_rsp_valid&&!d.write_receipt_valid&&
                 !d.fg_req_valid&&!d.fg_rsp_valid&&!d.native_req_valid&&!d.native_rsp_valid,
                 "closed backing accepted or exposed a read, write, completion, or native operation");
            if(cold()&&d.fill_req_valid==3) {
                need(d.owner_in_valid==3&&!d.fill_req_ready&&!d.owner_in_ready,
                     "cold real dual fill was not stopped at both registered backing owners");
                ++n.cold_fill_hold;
            }
        }
    }
    CoreReply core_reply(unsigned s)const {
        return {d.core_rsp_addr[s],d.core_rsp_id[s],d.core_rsp_src[s],d.core_rsp_dst[s],
                d.core_rsp_op[s],d.core_rsp_state[s],d.core_rsp_sector[s],
                bit(d.core_rsp_dirty,s),bit(d.core_rsp_ecc_ce,s),bit(d.core_rsp_ecc_ue,s),
                bit(d.core_rsp_poison,s),unpack<64>(d.core_rsp_data[s])};
    }
    void check_core(Edge& e) {
        need(!d.core_snp_valid&&!d.core_snp_rsp_valid,
             "directed same-agent coherence issued an unexpected snoop");
        for(unsigned s=0;s<Nodes;++s) {
            const bool valid=bit(d.core_req_valid,s), ready=bit(d.core_req_ready,s);
            need(valid==offer[s].has_value(),"original core VALID disagrees with the held lawful offer");
            if(valid) {
                const Tx t=*offer[s];const auto& r=req[t];
                need(!core[s]&&r.node==s&&d.core_req_id[s]==r.id&&d.core_req_addr[s]==r.addr&&
                     d.core_req_op[s]==r.op&&d.core_req_sector[s]==1&&d.core_req_partition[s]==part(r.addr)&&
                     d.core_req_qos[s]==1&&unpack<64>(d.core_req_data[s])==source(t),
                     "held core request changed full address, tag, sector, partition, operand or QoS");
                if(ready) {
                    mark_in(e,t,Inject);e.accepted[s]=t;
                }
            }
            if(held_core[s])need(bit(d.core_rsp_valid,s),"held original core response withdrew");
            if(!bit(d.core_rsp_valid,s))continue;
            need(core[s].has_value(),"original core response had no accepted public requester");
            const Tx t=*core[s];const auto& r=req[t];
            const auto got=core_reply(s);
            const bool fail=r.reply==Error;
            need(!cold()&&occurred(t,SliceReply)&&got.addr==r.addr&&got.id==r.id&&
                 got.src==0&&got.dst==s&&got.kind==r.reply&&got.grant==r.grant&&got.sector==1&&
                 !got.dirty&&!got.ce&&got.ue==fail&&got.poison==fail&&got.data==image[r.data]&&
                 (!held_core[s]||*held_core[s]==got),
                 "real core grant/error lost original node, address, equal ID, type, data or held stability");
            if(t==PeerH)
                need(outstanding(ARead)&&!pay_old_read&&!debt[ARead].has(NativePay),
                     "peer original completion did not progress against actual held older physical READ");
            e.core_head[s]=got;
            if(bit(d.core_rsp_ready,s)){
                mark_in(e,t,CorePay);e.core_done[s]=t;
            }
        }
    }
    void check_noc(Edge& e) {
        for(unsigned h=0;h<Nodes;++h) {
            if(!bit(d.noc_hop_valid,h)||d.noc_hop_vn[h]!=0)continue; // Defined VN_REQ only.
            // Far end of the eastbound pipe is index 0; westbound is index 1.
            const unsigned from=h, to=h^1u;
            need(core[from].has_value(),"real directional request flit had no earlier local core admission");
            const auto t=*core[from];const auto& r=req[t];
            const unsigned kind=d.noc_hop_type[h];
            need(home(r.addr)==to&&d.noc_hop_id[h]==r.id&&d.noc_hop_op[h]==r.op&&
                 d.noc_hop_src_x[h]==from&&d.noc_hop_dst_x[h]==to,
                 "real registered horizontal request lost direction, address home, opcode or original tag");
            if(kind==2) {
                need(r.op==PutM&&occurred(t,Head),"unexpected two-flit request tail or tail before actual head");
                mark_in(e,t,Tail);
            } else {
                need(kind==(r.op==PutM?0u:3u)&&d.noc_hop_head_addr[h]==r.addr,
                     "real head flit lost whole physical address or actual one/two-flit shape");
                mark_in(e,t,Head);
            }
        }
        for(unsigned s=0;s<Nodes;++s) {
            if(bit(d.mesh_req_valid&d.mesh_req_ready,s)) {
                const unsigned from=d.mesh_req_src[s];
                need(from<Nodes&&core[from].has_value(),"NIU ejection was not for an accepted real source");
                const Tx t=*core[from];const auto& r=req[t];
                need(s==home(r.addr)&&s!=from&&d.mesh_req_id[s]==r.id&&d.mesh_req_op[s]==r.op&&
                     d.mesh_req_addr[s]==r.addr&&occurred(t,Head)&&(r.op!=PutM||occurred(t,Tail)),
                     "NIU ejection lost matching two-node real mesh request");
                mark_in(e,t,Mesh);
            }
            if(bit(d.slice_req_valid&d.slice_req_ready,s)) {
                const unsigned from=d.slice_req_src[s];
                need(from<Nodes&&core[from].has_value()&&!slice[s],"slice took an unowned or duplicate original request");
                const Tx t=*core[from];const auto& r=req[t];
                // Stock slice hashing registers the earlier NIU transfer.
                need(home(r.addr)==s&&occurred(t,Mesh)&&d.slice_req_id[s]==r.id&&d.slice_req_op[s]==r.op&&
                     d.slice_req_addr[s]==r.addr&&d.slice_req_sector[s]==1&&
                     d.slice_req_partition[s]==part(r.addr)&&unpack<64>(d.slice_req_data[s])==source(t),
                     "stock post-hash slice substituted original source, full request, partition or 512-bit operand");
                mark_in(e,t,Slice);e.admitted[s]=t;
            }
            if(bit(d.slice_rsp_valid&d.slice_rsp_ready,s)) {
                need(!cold()&&slice[s].has_value(),"real slice response lacked an admitted stock transaction");
                const Tx t=*slice[s];const auto& r=req[t];const auto m=rd_for(t);
                need(d.slice_rsp_id[s]==r.id&&d.slice_rsp_op[s]==r.reply&&d.slice_rsp_addr[s]==r.addr&&
                     d.slice_rsp_dst[s]==r.node&&bit(d.slice_rsp_poison,s)==(r.reply==Error),
                     "stock slice gave a different return before true NoC transport");
                need(occurred(t,LookupResult),"slice replied before its real SLC lookup result");
                if(m==Transfers) {
                    need(!occurred(t,FillIssue)&&!occurred(t,Install)&&
                         (t!=DirtyA||occurred(t,CacheWrite)),
                         "stock warm/PUTM path generated a false media fill or no dirty local update");
                } else {
                    need(occurred(t,FillIssue)&&debt[m].has(TypedPay)&&
                         (op[m].error?!occurred(t,Install):occurred(t,InstallResult)),
                         "stock core reply did not depend on its paid typed read or bypassed real cache install");
                }
                mark_in(e,t,SliceReply);e.slice_done[s]=t;
            }
        }
    }
    void check_slc(Edge& e) {
        for(unsigned s=0;s<Nodes;++s) {
            if(bit(d.slc_cmd_valid&d.slc_cmd_ready,s)) {
                need(slice[s].has_value()&&!slc[s],"unowned/overlapping real stock SLC command");
                const Tx t=*slice[s];const auto& r=req[t];const auto m=rd_for(t);
                const bool f=bit(d.slc_cmd_fill,s),w=bit(d.slc_cmd_write,s);
                need(!bit(d.slc_cmd_evict,s)&&d.slc_cmd_id[s]==r.id&&d.slc_cmd_addr[s]==r.addr&&
                     d.slc_cmd_sector[s]==1&&w==(r.op==PutM),
                     "real stock SLC command lost original address/ID/sector or operation");
                const auto data=unpack<64>(d.slc_cmd_data[s]);
                if(f) {
                    need(!cold()&&m!=Transfers&&!op[m].error&&debt[m].has(TypedPay)&&
                         occurred(t,LookupResult)&&data==image[r.data],
                         "stock SLC installation did not originate in previously accepted clean actual fill");
                    if(t==ReplaceY)
                        need(occurred(DirtyA,CacheWrite)&&occurred(BeginX,InstallResult)&&
                             occurred(BeginU,InstallResult)&&occurred(BeginV,InstallResult),
                             "four-way PLRU challenge began before all real same-set lines were installed");
                    mark_in(e,t,Install);
                } else {
                    need(data==source(t),"stock SLC lookup/write operand changed");
                    mark_in(e,t,Lookup);
                }
                e.slc_cmd[s]=SlcCommand{t,f,w};
            }
            if(bit(d.array_write_fire,s)) {
                need(slc[s].has_value()&&(slc[s]->fill||slc[s]->write),
                     "real local bank write was outside an accepted fill or PUTM command");
                mark_in(e,slc[s]->t,CacheWrite);++n.slc_writes;
            }
            if(bit(d.array_victim_read_fire,s)) {
                need(s==0&&slc[s].has_value()&&slc[s]->t==ReplaceY&&slc[s]->fill&&!n.victim_reads,
                     "dirty-victim bank read did not belong solely to the actual registered replacement");
                mark_in(e,slc[s]->t,VictimRead);
            }
            if(bit(d.slc_rsp_valid&d.slc_rsp_ready,s)) {
                need(slc[s].has_value(),"unsolicited stock SLC terminal with no actual command");
                const auto pending=*slc[s];const auto t=pending.t;const auto& r=req[t];
                need(d.slc_rsp_id[s]==r.id&&!bit(d.slc_rsp_ecc_ue,s),
                     "stock SLC terminal changed transaction identity or carried unrelated local ECC error");
                if(pending.fill||pending.write)
                    need(occurred(t,CacheWrite),"SLC fill/PUTM terminal preceded actual local bank acceptance");
                if(!pending.fill) {
                    need(bit(d.slc_rsp_hit,s)==r.hit,"stock cache hit/miss did not agree with directed residency");
                    if(r.hit) {
                        need(unpack<64>(d.slc_rsp_data[s])==(pending.write?source(t):image[r.data])&&
                             bit(d.slc_rsp_dirty,s)==pending.write,
                             "warm SLC result was not the expected complete clean/dirty resident sector");
                        ++n.slc_hits;
                    }
                } else {
                    need(unpack<64>(d.slc_rsp_data[s])==image[r.data],"stock fill array returned the wrong data");
                    ++n.slc_fills;
                }
                mark_in(e,t,pending.fill?InstallResult:LookupResult);
                e.slc_done[s]=true;
            }
        }
    }

    Record ingress(unsigned s)const {
        return {d.owner_in_addr[s],d.owner_in_strobe[s],d.owner_in_id[s],d.owner_in_partition[s],
                bit(d.owner_in_write,s),bit(d.owner_in_poison,s),unpack<64>(d.owner_in_data[s])};
    }
    Record backend(unsigned s)const {
        return {d.backing_req_addr[s],d.backing_req_strobe[s],d.backing_req_id[s],d.backing_req_partition[s],
                bit(d.backing_req_write,s),bit(d.backing_req_poison,s),unpack<64>(d.backing_req_data[s])};
    }
    Reply lower_reply(unsigned s)const {
        return {d.backing_rsp_addr[s],d.backing_rsp_id[s],bit(d.backing_rsp_error,s),
                bit(d.backing_rsp_poison,s),unpack<64>(d.backing_rsp_data[s])};
    }
    Reply read_reply(unsigned s)const {
        return {d.owner_read_addr[s],d.owner_read_id[s],bit(d.owner_read_error,s),
                bit(d.owner_read_poison,s),unpack<64>(d.owner_read_data[s])};
    }
    WriteReceipt write_reply(unsigned s)const {
        return {d.write_receipt_addr[s],d.write_receipt_strobe[s],d.write_receipt_id[s],
                d.write_receipt_partition[s],d.write_receipt_status[s]};
    }
    void check_owner(Edge& e) {
        for(unsigned s=0;s<Nodes;++s) {
            const bool inv=bit(d.owner_in_valid,s),inr=bit(d.owner_in_ready,s);
            const bool src_fill=bit(d.fill_req_valid,s),src_wb=bit(d.wb_offer_valid,s);
            const bool fill_take=bit(d.fill_req_valid&d.fill_req_ready,s);
            const bool wb_pop=bit(d.wb_drain_fire,s);
            const bool wb_accept=bit(d.wb_offer_valid&d.wb_offer_ready,s);
            const bool rd=bit(d.owner_read_valid,s),wr=bit(d.write_receipt_valid,s);
            need((inv==(src_fill||src_wb))&&wb_pop==wb_accept&&!(fill_take&&wb_pop)&&
                 ((inv&&inr)==(fill_take||wb_pop)),
                 "actual stock fill/WB mux, FIFO dequeue and captured owner admission disagree");
            if(src_fill) {
                need(slice[s].has_value(),"stock fill offer lost its owning slice");
                const Tx t=*slice[s];const auto& r=req[t];
                need(d.fill_req_id[s]==r.id&&d.fill_req_addr[s]==r.addr&&
                     d.fill_req_partition[s]==part(r.addr)&&occurred(t,LookupResult)&&!r.hit&&r.op==GetS,
                     "original stock memory fill lost its requester or was invented for a cache hit");
            }
            if(bit(d.wb_enq_fire,s)) {
                need(s==0&&!n.wb_enq&&occurred(ReplaceY,VictimRead)&&slc[s]&&slc[s]->t==ReplaceY&&slc[s]->fill&&
                     debt[YRead].has(TypedPay)&&occurred(DirtyA,CorePay)&&
                     d.wb_enq_id[s]==ReplaceID&&d.wb_enq_addr[s]==A&&d.wb_enq_partition[s]==part(A)&&
                     !bit(d.wb_enq_poison,s)&&unpack<64>(d.wb_enq_data[s])==image[AChanged],
                     "actual WB enqueue lacked dirty A from Y replacement (replacing ID, victim data)");
                e.wb_enq=true;
            }
            const auto own=owner[s];
            need(bit(d.owner_busy,s)==own.has_value(),
                 "owner registered busy disagrees with genuine unpaid request/receipt");
            need(bit(d.owner_backing_owed,s)==(own&&debt[*own].has(BackReq)&&!debt[*own].has(BackPay)),
                 "real backing debt flag lost actual earlier issue or matching payment");
            if(own)need(!inr,"owner gave a fresh credit before old independent receipt acceptance");
            if(inv&&inr) {
                need(!cold()&&d.media_open&&!own&&!rd&&!wr,
                     "unmounted or already-owned slice intake became externally spendable");
                const Transfer m=wb_pop?ADirtyWrite:indexed_read(s);
                need(m!=Transfers&&scheduled[m]&&home(op[m].addr)==s&&ingress(s)==wanted(m),
                     "owner capture changed exact full-address/tag/type/strobes/partition/content");
                if(wb_pop) {
                    need(n.wb_enq==1&&!n.wb_pop&&media_store[AOld]==code[AOld]&&!rd&&!wr,
                         "posted FIFO dequeue was treated as true physical payment or typed receipt");
                    e.wb_pop=true;
                } else {
                    mark_in(e,op[m].job,FillIssue);
                    if(m==AFreshRead) {
                        need(accepted_write&&*accepted_write==wanted_write(ADirtyWrite)&&
                             debt[ADirtyWrite].has(PhyPay)&&debt[ADirtyWrite].has(TypedPay)&&
                             debt[ADirtyWrite].time[TypedPay]<cycle&&!d.wb_occupancy[s]&&
                             !bit(d.wb_cam_hit,s)&&media_store[AOld]==code[AChanged],
                             "same original ID/address refetch escaped held old write receipt or used a stale WB/cache image");
                        ++n.new_read_after_receipt;
                    }
                }
                mark_in(e,m,Capture);e.owner_in[s]=m;
            }
            const bool bvalid=bit(d.backing_req_valid,s),bready=bit(d.backing_req_ready,s);
            if(held_backing[s])need(bvalid,"previously offered registered backing payload was withdrawn");
            if(bvalid) {
                need(own.has_value()&&!debt[*own].has(BackReq)&&backend(s)==wanted(*own)&&
                     (!held_backing[s]||*held_backing[s]==backend(s)),
                     "registered owner issue was early or changed its real typed request under backpressure");
                if(bready)mark_in(e,*own,BackReq);else e.backing_offer[s]=backend(s);
            }
            if(bit(d.backing_rsp_valid,s)) {
                need(own.has_value()&&debt[*own].has(ForegroundPay)&&!debt[*own].has(BackPay)&&
                     lower_reply(s)==wanted_read(*own)&&bit(d.backing_rsp_ready,s),
                     "actual P97 response missed its registered owner, full address, no-data WRITE rule or physical outcome");
                mark_in(e,*own,BackPay);
            } else {
                need(!bit(d.backing_rsp_ready,s),"owner acknowledged an absent P97 terminal");
            }
            if(held_write[s])need(wr,"old typed write receipt withdrew while its independent consumer stalled");
            need(!(rd&&wr),"write receipt leaked onto frozen fill response channel");
            if(rd) {
                need(own.has_value()&&!op[*own].write&&debt[*own].has(BackPay)&&
                     read_reply(s)==wanted_read(*own)&&slice[s]==op[*own].job,
                     "frozen read fill consumed a different owner or an unpaid/WRITE response");
                if(bit(d.owner_read_ready,s)) {
                    mark_in(e,*own,TypedPay);e.owner_out[s]=own;
                }
            }
            if(wr) {
                const auto got=write_reply(s);
                need(own.has_value()&&*own==ADirtyWrite&&debt[*own].has(BackPay)&&
                     debt[*own].has(PhyPay)&&media_store[AOld]==code[AChanged]&&
                     got==wanted_write(*own)&&(!held_write[s]||*held_write[s]==got),
                     "held original typed WRITE receipt preceded genuine matching commit or changed ID/strobe/authority");
                e.receipt_head[s]=got;
                if(bit(d.write_receipt_ready,s)) {
                    need(held_write[s].has_value(),"host took write receipt without the required genuine hold");
                    mark_in(e,*own,TypedPay);e.owner_out[s]=own;
                }
            }
            if(s==0&&outstanding(ADirtyWrite)&&!pay_dirty_write) {
                need(own==ADirtyWrite&&!wr&&!rd&&!bit(d.phy_cpl_valid,0)&&!bvalid&&
                     !d.wb_occupancy[s]&&media_store[AOld]==code[AOld],
                     "physically owed WRITE fabricated terminal, kept FIFO credit live or modified the media early");
                ++n.physical_write_hold;
            }
            if(s==0&&slice[s]==RefetchA&&src_fill&&own==ADirtyWrite) {
                need(inv&&!inr&&!bvalid&&!rd&&!bit(d.native_req_valid,0)&&
                     ingress(s)==wanted(AFreshRead)&&!bit(d.wb_cam_hit,s)&&!d.wb_occupancy[s],
                     "fresh real READ had the old numeric tag/address but borrowed write authority or a WB CAM value");
                if(outstanding(ADirtyWrite)&&!pay_dirty_write)++n.refetch_physical_hold;
                if(wr&&!bit(d.write_receipt_ready,s))++n.refetch_receipt_hold;
            }
        }
    }
    Transfer native_candidate(unsigned l) {
        std::optional<Transfer> found;
        for(unsigned s=0;s<Nodes;++s) {
            if(!owner[s])continue;
            const auto m=*owner[s];const auto& x=op[m];
            if(stripe(x.addr)==l&&debt[m].has(Lane)&&!debt[m].has(Native)) {
                need(!found,"fixture has two unscheduled same-lane native applicants");
                found=m;
            }
        }
        need(found.has_value(),"actual native VALID lacked a previously accepted owning lane record");
        return *found;
    }
    void check_guard(Edge& e) {
        for(unsigned s=0;s<Nodes;++s) {
            if(bit(d.fg_req_valid,s)) {
                need(owner[s].has_value(),"P97 gave an unsolicited foreground request");
                const auto m=*owner[s];const auto q=wanted(m);
                need(debt[m].has(BackReq)&&!debt[m].has(Foreground)&&
                     d.fg_req_beat[s]==q.addr/64&&d.fg_req_tag[s]==q.id&&bit(d.fg_req_write,s)==q.write&&
                     unpack<64>(d.fg_req_data[s])==q.data&&d.fg_req_strobe[s]==q.strobe,
                     "P97 foreground narrowed full 26-bit beat, original tag or write bytes");
                if(bit(d.fg_req_ready,s))mark_in(e,m,Foreground);
            }
        }
        for(unsigned l=0;l<Lanes;++l) {
            unsigned taken=0;
            for(unsigned s=0;s<Nodes;++s) {
                const bool req_valid=bit(d.lane_req_valid[l],s),rsp_valid=bit(d.lane_rsp_valid[l],s);
                if(req_valid||rsp_valid) {
                    need(owner[s].has_value(),"native banked router issued/returned without the scoped foreground owner");
                    const auto m=*owner[s];const auto q=wanted(m);
                    need(stripe(q.addr)==l,"banked router assigned the wrong guarded physical stripe");
                    if(req_valid) {
                        need(debt[m].has(Foreground)&&!debt[m].has(Lane)&&
                             d.lane_req_beat[l][s]==local(q.addr)&&d.lane_req_tag[l][s]==q.id&&
                             d.lane_req_op[l][s]==unsigned(q.write),
                             "banked guard request lost its exact normalized local beat, client, op or tag");
                        if(bit(d.lane_req_ready[l],s)){mark_in(e,m,Lane);++taken;}
                    }
                    if(rsp_valid) {
                        need(debt[m].has(NativePay)&&!debt[m].has(LanePay)&&
                             d.lane_rsp_tag[l][s]==q.id&&d.lane_rsp_op[l][s]==unsigned(q.write)&&
                             !bit(d.lane_rsp_corrected[l],s)&&bit(d.lane_rsp_error[l],s)==op[m].error,
                             "banked guard result did not preserve original namespace or matched terminal status");
                        if(bit(d.lane_rsp_ready[l],s))mark_in(e,m,LanePay);
                    }
                }
            }
            need(taken<=1,"one guarded lane admitted two independent requests in one edge");
            if(bit(d.native_req_valid,l)) {
                need(d.media_open&&!flight[l],"native issue offered onto a held matching old lane debt");
                const auto m=native_candidate(l);const auto q=wanted(m);
                const unsigned tag=d.native_req_tag[l];
                need(d.native_req_beat[l]==local(q.addr)&&bit(d.native_req_write,l)==q.write&&
                     unpack<64>(d.native_req_data[l])==q.data,
                     "real controller admission changed normalized physical address, operation or word");
                if(bit(d.native_req_ready,l)) {
                    mark_in(e,m,Native);
                    e.native_new[l]=Flight{m,0,0,false,false,{},tag};
                }
            }
            if(bit(d.native_rsp_valid,l)) {
                need(flight[l].has_value()&&flight[l]->paid,
                     "real native response appeared before a matching accepted PHY terminal");
                const auto& f=*flight[l];const auto m=f.transfer;
                const auto& x=op[m];
                need(!debt[m].has(NativePay)&&debt[m].has(PhyPay)&&d.native_rsp_tag[l]==f.native_tag&&
                     bit(d.native_rsp_write,l)==x.write&&!bit(d.native_rsp_corrected,l)&&
                     bit(d.native_rsp_error,l)==x.error&&unpack<64>(d.native_rsp_data[l])==terminal_data(m),
                     "real controller did not return exact owned native tag/type, whole word and modeled outcome");
                if(bit(d.native_rsp_ready,l)) {
                    mark_in(e,m,NativePay);e.native_pay[l]=true;
                }
            }
        }
        for(unsigned s=0;s<Nodes;++s) {
            if(!bit(d.fg_rsp_valid,s))continue;
            need(owner[s].has_value(),"P97 lower result without an accepted slice record");
            const auto m=*owner[s];
            const auto& x=op[m];
            need(debt[m].has(NativePay)&&!debt[m].has(ForegroundPay)&&
                 d.fg_rsp_tag[s]==req[x.job].id&&bit(d.fg_rsp_write,s)==x.write&&
                 !bit(d.fg_rsp_corrected,s)&&bit(d.fg_rsp_error,s)==x.error&&
                 unpack<64>(d.fg_rsp_data[s])==terminal_data(m),
                 "P97 foreground result omitted exact original per-slice tag/type, data, or error");
            if(bit(d.fg_rsp_ready,s)) {
                need(edge_mem(e,m,LanePay),"P97 foreground return did not consume its true original banked lane result");
                mark_in(e,m,ForegroundPay);
            }
        }
    }
    void check_phy(Edge& e) {
        for(unsigned l=0;l<Lanes;++l) {
            if(bit(d.phy_cmd_valid&d.phy_cmd_ready,l)) {
                const unsigned cmd=d.phy_cmd_op[l], bank=d.phy_cmd_bank[l], row=d.phy_cmd_row[l], col=d.phy_cmd_col[l];
                const unsigned tok=d.phy_cmd_token[l];
                const auto bits=unpack<72>(d.phy_cmd_wcode[l]);
                need(bank<8&&cmd<=Ref,"unknown modeled PHY command or bank");
                const auto old_row=bank_rows[l][bank];
                if(cmd==Read||cmd==Write) {
                    need(!cold()&&d.media_open&&flight[l]&&!flight[l]->booked&&old_row&&*old_row==row,
                         "actual CAS arrived without real prior native debt or matching active row");
                    const auto& f=*flight[l];const auto m=f.transfer;
                    const auto& x=op[m];
                    const auto at=cell(x.addr);
                    need(physical(l,bank,row,col)==x.addr&&(cmd==Write)==x.write&&
                         bits==(x.write?code[x.image]:Code{})&&media_store[at]==prior_code(m),
                         "modeled PHY data command lost full address/operation, old image or independently computed RS word");
                    Flight updated=f;
                    updated.token=tok;updated.due=cycle+4;updated.booked=true;
                    updated.snapshot=x.write?bits:media_store[at];
                    mark_in(e,m,CasAccept);e.cas[l]=updated;
                } else {
                    need(tok==0&&bits==Code{},"maintenance carried unrelated data token/payload");
                    if(cmd==Act) {
                        need(!old_row,"ACT targeted an already-open modeled bank");
                        e.open_bank[l]=bank;e.open_row[l]=row;
                    } else if(cmd==Pre) {
                        need(old_row.has_value(),"PRE targeted a closed modeled bank");
                        e.close_bank[l]=bank;
                    } else {
                        need(!old_row,"REF targeted an open modeled bank");
                        e.refresh[l]=true;
                    }
                }
            }
            if(bit(d.phy_cpl_valid,l)) {
                need(flight[l]&&flight[l]->booked&&!flight[l]->paid,
                     "model completion without exact real admitted PHY data command");
                const auto& f=*flight[l];
                const auto m=f.transfer;const auto& x=op[m];
                need(f.due<=cycle&&authorized_completion(m)&&d.phy_cpl_token[l]==f.token&&
                     bit(d.phy_cpl_write,l)==x.write&&bit(d.phy_cpl_error,l)==x.error&&
                     unpack<72>(d.phy_cpl_rcode[l])==(x.write||x.error?Code{}:f.snapshot),
                     "modeled PHY return changed an accepted full same-lane token, status, write/read or codeword");
                if(bit(d.phy_cpl_ready,l)) {
                    mark_in(e,m,PhyPay);e.phy_pay[l]=true;
                }
            }
        }
    }

    void commit(const Edge& e) {
        if(e.format){++n.formats;d.media_format_valid=0;}
        for(unsigned t=0;t<TxCount;++t)steps[t]|=e.tx[t];
        for(unsigned i=0;i<Transfers;++i)
            for(unsigned j=0;j<MemStages;++j)
                if(bit(e.mem[i],j))debt[i].time[j]=cycle;
        if(e.wb_enq)++n.wb_enq;
        if(e.wb_pop)++n.wb_pop;

        for(unsigned s=0;s<Nodes;++s) {
            if(e.accepted[s]){
                core[s]=e.accepted[s];offer[s].reset();d.core_req_valid&=~(1u<<s);++n.core_tx;
            }
            if(e.admitted[s]){slice[s]=e.admitted[s];++n.slice_req;}
            if(e.slice_done[s])slice[s].reset();
            if(e.slc_cmd[s])slc[s]=e.slc_cmd[s];
            if(e.slc_done[s])slc[s].reset();
            if(e.core_head[s]&&!e.core_done[s]){held_core[s]=e.core_head[s];++n.core_rsp_hold;}
            if(e.core_done[s]) {
                const auto t=*e.core_done[s];
                if(t==PeerH)++n.east_peer_under_old;
                if(t==MediaE)++n.core_errors;
                core[s].reset();held_core[s].reset();++n.core_rsp;
            }
            if(e.owner_in[s]){owner[s]=e.owner_in[s];++n.owner_captures;}
            if(e.receipt_head[s]&&!e.owner_out[s]){held_write[s]=e.receipt_head[s];++n.write_receipt_hold;}
            if(e.owner_out[s]) {
                if(op[*e.owner_out[s]].write) {
                    accepted_write=e.receipt_head[s];++n.typed_writes;
                    held_write[s].reset();
                } else ++n.typed_reads;
                owner[s].reset();
            }
            held_backing[s]=e.backing_offer[s];
        }
        for(unsigned t=0;t<TxCount;++t) {
            if(e.tx[t]&Head){if(req[t].node==0)++n.eastern_req;else ++n.western_req;}
            if(e.tx[t]&Mesh)++n.mesh_req;
            if(e.tx[t]&VictimRead)++n.victim_reads;
        }
        for(unsigned i=0;i<Transfers;++i) {
            n.backing_issues+=bit(e.mem[i],BackReq);
            n.foreground+=bit(e.mem[i],Foreground);
            n.lanes+=bit(e.mem[i],Lane);
            n.native+=bit(e.mem[i],Native);
        }
        for(unsigned l=0;l<Lanes;++l) {
            if(e.open_bank[l])bank_rows[l][*e.open_bank[l]]=e.open_row[l];
            if(e.close_bank[l])bank_rows[l][*e.close_bank[l]].reset();
            if(e.refresh[l]&&n.formats&&!e.format){
                if(cold())cold_refresh|=1u<<l;else mounted_refresh|=1u<<l;
            }
            if(e.native_new[l])flight[l]=e.native_new[l];
            if(e.cas[l]) {
                flight[l]=e.cas[l];
                if(op[e.cas[l]->transfer].write)++n.phy_writes;else ++n.phy_reads;
            }
            if(e.phy_pay[l]) {
                auto& f=*flight[l];const auto& x=op[f.transfer];
                f.paid=true;
                if(x.error)++n.phy_errors;
                if(x.write&&!x.error)media_store[cell(x.addr)]=f.snapshot;
                ++n.phy_pays;
            }
            if(e.native_pay[l])flight[l].reset();
        }
    }
    void tick() {
        need(cycle<4500,"single-die modeled witness exceeded its deterministic cycle bound");
        d.clk=0;drive_phy();d.eval();
        Edge e;
        if(!d.reset) {
            header(e);check_core(e);check_noc(e);check_slc(e);
            check_owner(e);check_guard(e);check_phy(e);
            if(outstanding(ARead)&&!pay_old_read) {
                need(owner[0]==ARead&&!bit(d.phy_cpl_valid,0)&&!bit(d.owner_read_valid,0)&&
                     !occurred(BeginA,SliceReply)&&media_store[AOld]==code[AOld],
                     "held real older lane0 read leaked a return into the original coherent slice");
                ++n.old_read_hold;
            }
        }
        d.clk=1;d.eval();
        if(!d.reset)commit(e);
        ++cycle;
        d.clk=0;drive_phy();d.eval();
    }
    void reset_and_declare() {
        d.clk=0;d.reset=1;d.media_format_valid=d.media_format=0;
        d.core_req_valid=d.core_rsp_ready=d.core_snp_rsp_valid=d.core_snp_rsp_dirty=d.write_receipt_ready=0;
        d.core_snp_ready=3;
        // Packed real NoC qos_cfg: weights[0:3], age boost, starvation and strict critical.
        d.qos_cfg=(Wide(1)<<21)|(Wide(2)<<25)|(Wide(4)<<29)|(Wide(8)<<33)|
                  (Wide(16)<<13)|(Wide(128)<<1)|1;
        for(unsigned s=0;s<Nodes;++s) {
            d.core_req_id[s]=d.core_req_op[s]=d.core_req_sector[s]=d.core_req_partition[s]=d.core_req_qos[s]=0;
            d.core_req_addr[s]=0;pack(d.core_req_data[s],Beat{});
            d.core_snp_rsp_id[s]=d.core_snp_rsp_dst[s]=d.core_snp_rsp_op[s]=d.core_snp_rsp_state[s]=0;
            d.core_snp_rsp_addr[s]=d.core_snp_rsp_sector[s]=0;pack(d.core_snp_rsp_data[s],Beat{});
        }
        seed();
        run(6);d.reset=0;tick();
        d.media_format=cold()?0:1;d.media_format_valid=1;tick();
        need(n.formats==1&&bool(d.media_open)!=cold()&&bool(d.media_format_fault)==cold(),
             "registered real accepted P97 media format never established the selected mode");
    }
    void start(Tx t) {
        const auto& r=req[t];const unsigned s=r.node;
        need(!offer[s]&&!core[s]&&!occurred(t,Inject)&&!bit(d.core_req_valid,s),
             "fixture tried to replace an actual still-owned external offer");
        const auto m=rd_for(t);
        if(m!=Transfers) {
            need(!scheduled[m],"fixture scheduled a duplicate physical expectation");
            scheduled[m]=true;
        }
        if(t==ReplaceY)scheduled[ADirtyWrite]=true;
        offer[s]=t;d.core_req_valid|=1u<<s;
        d.core_req_addr[s]=r.addr;d.core_req_id[s]=r.id;d.core_req_op[s]=r.op;
        d.core_req_partition[s]=part(r.addr);d.core_req_sector[s]=1;d.core_req_qos[s]=1;
        pack(d.core_req_data[s],source(t));
    }
    void take(Tx t,unsigned hold=0) {
        const unsigned s=req[t].node;
        until([&]{return core[s]==t&&held_core[s].has_value();},"original stock core response never became valid");
        run(hold);d.core_rsp_ready|=1u<<s;tick();d.core_rsp_ready&=~(1u<<s);
        need(occurred(t,CorePay)&&!core[s]&&!held_core[s],"actual held original core receipt never paid");
    }
    void mounted() {
        phase="same_ID_independent_slice_with_older_PHY_read";
        start(BeginA);
        until([&]{return outstanding(ARead);},"older low A read never reached a true held PHY token");
        start(PeerH);take(PeerH,7);
        need(owner[0]==ARead&&outstanding(ARead)&&debt[HRead].has(TypedPay)&&!occurred(BeginA,CorePay)&&
             req[BeginA].id==req[PeerH].id&&n.east_peer_under_old==1&&n.old_read_hold>=7,
             "equal true IDs on independent slices did not allow actual peer retirement against older PHY debt");
        pay_old_read=true;take(BeginA);

        phase="warm_stock_hit_and_local_PUTM";
        const auto work=n.owner_captures;
        start(WarmA);take(WarmA);
        start(GetOwnerA);take(GetOwnerA);
        start(DirtyA);take(DirtyA);
        need(n.owner_captures==work&&n.wb_enq==0&&n.wb_pop==0&&n.typed_writes==0&&
             n.phy_writes==0&&media_store[AOld]==code[AOld]&&occurred(DirtyA,CacheWrite),
             "dirty PUTM WB_ACK was incorrectly interpreted as physical eviction/writeback");

        // A is dirty in the first way. The other three real ascending
        // same-set fills occupy the empty ways, then the frozen tree can
        // choose a victim. Observe the actual victim read and FIFO payload;
        // the test cannot force the replacement way or install a substitute.
        phase="fill_three_clean_same_set_ways";
        for(const Tx t:{BeginX,BeginU,BeginV}){start(t);take(t);}
        need(occurred(BeginX,InstallResult)&&occurred(BeginU,InstallResult)&&occurred(BeginV,InstallResult)&&
             n.slc_fills==5&&n.slc_writes==6&&!n.victim_reads&&!n.wb_enq&&!n.wb_pop&&
             media_store[AOld]==code[AOld],
             "true four-way prefill evicted or wrote a line before the enclosing fifth-line challenge");
        phase="fifth_line_replaces_actual_dirty_A";
        start(ReplaceY);take(ReplaceY);
        until([&]{return outstanding(ADirtyWrite);},"real selected dirty victim never reached a matching physical WRITE");
        need(n.wb_enq==1&&n.wb_pop==1&&!n.typed_writes&&!accepted_write&&media_store[AOld]==code[AOld],
             "old FIFO pop/result did not stay separate from genuinely unpaid matching dirty WRITE");

        phase="fresh_same_record_waits_for_old_PHY_and_typed_write_receipt";
        start(RefetchA);
        until([&]{return n.refetch_physical_hold>=8;},"actual fresh READ did not stall while earlier physical WRITE was genuinely owed");
        need(outstanding(ADirtyWrite)&&!debt[AFreshRead].has(Capture)&&!accepted_write&&
             req[RefetchA].id==req[ReplaceY].id&&op[ADirtyWrite].addr==op[AFreshRead].addr,
             "fresh READ side did not byte-match the earlier owned write identity through the whole physical hold");
        pay_dirty_write=true;
        until([&]{return held_write[0].has_value()&&n.refetch_receipt_hold>=8;},
              "stable typed commit did not independently stall the same-address refetch");
        need(debt[ADirtyWrite].has(PhyPay)&&debt[ADirtyWrite].has(BackPay)&&
             !debt[ADirtyWrite].has(TypedPay)&&!debt[AFreshRead].has(Capture)&&media_store[AOld]==code[AChanged],
             "real PHY/backing pay was not distinct from acceptance of held typed write authority");
        d.write_receipt_ready=1;tick();d.write_receipt_ready=0;
        need(accepted_write&&*accepted_write==wanted_write(ADirtyWrite)&&!debt[AFreshRead].has(Capture),
             "same-edge fresh refetch took old write receipt as a backing credit");
        phase="actual_fresh_CAS_and_stock_reinstall";
        take(RefetchA,7);
        need(debt[AFreshRead].has(PhyPay)&&debt[AFreshRead].has(TypedPay)&&
             debt[AFreshRead].time[Capture]>debt[ADirtyWrite].time[TypedPay]&&
             n.new_read_after_receipt==1&&!memory_live(),"true new MEDIA read did not follow actual isolated receipt payment");
        run(8);
        need(n.core_tx==10&&n.core_rsp==10&&n.eastern_req==1&&n.western_req==9&&n.mesh_req==10&&n.slice_req==10&&
             n.slc_hits==3&&n.slc_fills==7&&n.slc_writes==8&&n.victim_reads==1&&n.wb_enq==1&&n.wb_pop==1&&
             n.owner_captures==8&&n.typed_reads==7&&n.typed_writes==1&&n.phy_reads==7&&n.phy_writes==1&&
             n.phy_errors==0&&n.core_errors==0&&n.refetch_physical_hold>=8&&n.refetch_receipt_hold>=8,
             "mounted mixed cold/hit/dirty/refetch evidence did not close exact causal counts");
    }
    void error_read() {
        phase="matching_high_physical_READ_media_error";
        start(MediaE);take(MediaE,8);
        need(debt[EFailedRead].has(PhyPay)&&debt[EFailedRead].has(BackPay)&&debt[EFailedRead].has(TypedPay)&&
             !occurred(MediaE,Install)&&!occurred(MediaE,CacheWrite)&&
             n.phy_errors==1&&n.core_errors==1&&n.typed_reads==1&&!n.typed_writes&&
             media_store==code,
             "true modeled READ failure was not distinct typed error/poison with no stock installation or mutation");
        phase="other_live_slice_after_read_error";
        start(ErrorPeerA);take(ErrorPeerA,4);
        run(8);
        need(n.core_tx==2&&n.core_rsp==2&&n.eastern_req==1&&n.western_req==1&&n.mesh_req==2&&n.slice_req==2&&
             n.slc_hits==0&&n.slc_fills==1&&n.slc_writes==1&&!n.victim_reads&&!n.wb_enq&&!n.wb_pop&&
             n.owner_captures==2&&n.typed_reads==2&&!n.typed_writes&&n.phy_reads==2&&!n.phy_writes&&
             n.phy_errors==1&&n.core_errors==1&&media_store==code&&!memory_live(),
             "separate clean other slice did not retire after the genuinely modeled typed read failure");
    }
    void wrong_first() {
        phase="wrong_first_closed_at_real_backing";
        start(ColdA);start(ColdH);
        until([&]{return n.cold_fill_hold>=12&&cold_refresh==15;},
              "wrong-format case never exposed both true raw fill offers and genuine four-lane REF");
        run(8);
        need(n.core_tx==2&&n.mesh_req==2&&n.slice_req==2&&!n.core_rsp&&
             !n.owner_captures&&!n.backing_issues&&!n.foreground&&!n.lanes&&!n.native&&
             !n.phy_reads&&!n.phy_writes&&!n.phy_pays&&!n.typed_reads&&!n.typed_writes&&
             !n.slc_fills&&!n.slc_writes&&!n.wb_enq&&!n.wb_pop&&media_store==code&&
             core[0]==ColdH&&core[1]==ColdA&&!d.media_open&&d.media_format_fault&&!memory_live(),
             "cold real stock fills crossed the closed backing or autonomous REF stopped");
    }
    bool memory_live()const {
        return std::any_of(owner.begin(),owner.end(),[](const auto& x){return x.has_value();})||
               std::any_of(flight.begin(),flight.end(),[](const auto& x){return x.has_value();});
    }
    void settle() {
        const auto count=unsigned(std::count(scheduled.begin(),scheduled.end(),true));
        need(!memory_live()&&n.formats==1&&count==n.owner_captures&&n.backing_issues==count&&n.foreground==count&&
             n.lanes==count&&n.native==count&&n.phy_reads+n.phy_writes==count&&n.phy_pays==count&&
             n.typed_reads+n.typed_writes==count,"actual typed/guard/native/PHY ownership stages did not settle one-to-one");
        for(unsigned i=0;i<Transfers;++i) {
            const auto& work=debt[i];
            need(work.has(TypedPay)==scheduled[i],"unexpected data transfer or absent independent terminal");
            if(!scheduled[i])continue;
            for(unsigned j=0;j<MemStages;++j)
                need(work.time[j]!=NoCycle&&(!j||work.time[j]>work.time[j-1]||
                     (j==ForegroundPay&&work.time[j]==work.time[j-1])),
                     "actual receipt timeline skipped, merged or reordered a true clocked transport stage");
        }
        for(const Wide a:{A,X,U,V,Y,H,E})
            need(media_store[cell(a)]==code[a==A&&mode==Mode::Mounted?AChanged:cell(a)],
                 "final physical model full word changed outside the actual matched dirty WRITE");
    }
public:
    explicit Bench(Mode m):mode(m){}
    void execute() {
        reset_and_declare();
        if(mode==Mode::Mounted)mounted();else if(mode==Mode::ReadError)error_read();else wrong_first();
        settle();d.final();
        const char* label=mode==Mode::Mounted?"mounted":mode==Mode::ReadError?"read_media_error":"wrong_first";
        std::cout<<"PASS p2_guarded_rs_single_die_"<<label
                 <<" checks="<<checks<<" cycles="<<cycle<<" core_tx="<<n.core_tx<<" core_rsp="<<n.core_rsp
                 <<" east_req="<<n.eastern_req<<" west_req="<<n.western_req<<" mesh_req="<<n.mesh_req<<" slice_req="<<n.slice_req
                 <<" slc_hits="<<n.slc_hits<<" slc_fills="<<n.slc_fills<<" slc_writes="<<n.slc_writes
                 <<" victim_reads="<<n.victim_reads<<" wb_enq="<<n.wb_enq<<" wb_pop="<<n.wb_pop
                 <<" owner_captures="<<n.owner_captures<<" backing_issues="<<n.backing_issues<<" foreground="<<n.foreground
                 <<" lanes="<<n.lanes<<" native="<<n.native<<" phy_reads="<<n.phy_reads<<" phy_writes="<<n.phy_writes
                 <<" phy_pay="<<n.phy_pays<<" phy_errors="<<n.phy_errors<<" typed_reads="<<n.typed_reads
                 <<" typed_writes="<<n.typed_writes<<" core_errors="<<n.core_errors
                 <<" peer_under_older_read="<<n.east_peer_under_old<<" older_read_hold="<<n.old_read_hold
                 <<" core_rsp_hold="<<n.core_rsp_hold<<" physical_write_hold="<<n.physical_write_hold
                 <<" write_receipt_hold="<<n.write_receipt_hold<<" refetch_physical_hold="<<n.refetch_physical_hold
                 <<" refetch_receipt_hold="<<n.refetch_receipt_hold<<" fresh_read_after_receipt="<<n.new_read_after_receipt
                 <<" cold_fill_hold="<<n.cold_fill_hold<<" refresh_mask="<<(cold()?cold_refresh:mounted_refresh)<<'\n';
    }
};
} // namespace

int main(int argc,char** argv) {
    try {
        Mode mode=Mode::Mounted;
        if(argc==2&&std::string(argv[1])=="--read-media-error")mode=Mode::ReadError;
        else if(argc==2&&std::string(argv[1])=="--wrong-first")mode=Mode::Wrong;
        else if(argc!=1)throw std::invalid_argument("expected no flag, --read-media-error, or --wrong-first");
        Verilated::commandArgs(argc,argv);
        Bench(mode).execute();
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<"FAIL p2_guarded_rs_single_die: "<<e.what()<<'\n';
        return 1;
    }
}
