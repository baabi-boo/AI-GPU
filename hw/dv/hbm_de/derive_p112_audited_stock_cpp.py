#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the frozen P106 stock checker onto the P112 audited-source board."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

OLD = "dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile"
NEW = "dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile"
OLD_SHA = "45059e1bd29c52ecd247b9eaf4dca30828b7ae79a324447fc792285cb6ca4d75"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def project(raw):
    require(sha256(raw).hexdigest() == OLD_SHA, "P106 stock checker input bytes changed")
    old = raw.decode("utf-8")
    text = old
    edits = []

    def one(before, after):
        nonlocal text
        require(before != after and text.count(before) == 1, f"non-unique P106 anchor: {before[:180]!r}")
        text = text.replace(before, after, 1)
        edits.append((before, after))

    def span(start, end, replacement):
        require(text.count(start) == text.count(end) == 1, f"non-unique C++ span anchor: {start!r}, {end!r}")
        i = text.index(start)
        j = text.index(end, i + len(start))
        one(text[i:j] + end, replacement + end)

    one(f'#include "Vtb_{OLD}_top.h"', f'#include "Vtb_{NEW}_top.h"')
    one(f"    Vtb_{OLD}_top d;", f"    Vtb_{NEW}_top d;")
    one("// Demand-only reuse for two independently resident raw Snappy loans on one actual stock pair.",
        "// Two independently resident raw Snappy loans, qualified by real readback before stock.")
    one("constexpr unsigned addr(unsigned j){return unsigned(source_bases[source_slot(j)]+24);}",
        """constexpr unsigned source_addr(unsigned s){return unsigned(source_bases[s]+24);}
constexpr unsigned addr(unsigned j){return source_addr(source_slot(j));}""")
    span("constexpr Byte decoded(unsigned j,unsigned i)", "static_assert(stock_probe(0,0)", """\
constexpr Byte decoded_source(unsigned s,unsigned i) {return literal(s,i<literal_bytes?i:i-8);}
constexpr Quad decoded_source_word(unsigned s,unsigned i) {
    Quad value=0;
    for(unsigned n=0;n<8;++n)value|=Quad(decoded_source(s,8*i+n))<<(8*n);
    return value;
}
constexpr unsigned stock_probe_offset(unsigned r){return r?0x1a0:0x160;}
constexpr Quad source_probe(unsigned s,unsigned r){return decoded_source_word(s,(stock_probe_offset(r)-0x160)/8);}
constexpr Quad stock_probe(unsigned j,unsigned r){return source_probe(source_slot(j),r);}
""")
    one("constexpr unsigned first_upper=5, corrected_retry=1, injected_symbol=24;\nconstexpr Byte injected_delta=1;",
        "constexpr unsigned first_upper=5, mismatch_byte=19;\nconstexpr Byte mismatch_delta=0x3b;")
    one("    return injected_symbol==24&&injected_delta==1&&frame(0,0)==0x48;",
        "    return mismatch_byte<frame_bytes-lower_input_bytes&&mismatch_delta!=0&&frame(0,0)==0x48;")
    one("Beat descriptor(unsigned j,unsigned part) {", "Beat descriptor(unsigned source,unsigned part) {")
    one("    for(unsigned i=0;i<8;++i)d[8+i]=Byte(Quad(addr(j))>>(8*i));",
        "    for(unsigned i=0;i<8;++i)d[8+i]=Byte(Quad(source_addr(source))>>(8*i));")
    one("""enum Mode { Good, UpperMedia, CorrectedFirst, Wrong };
constexpr unsigned lanes=4, writer=0, first_stock=4, first_patrol=7;
constexpr unsigned payload_client=6, payload_port=2;
constexpr bool successful(Mode mode) {return mode==Good||mode==CorrectedFirst;}""",
        """enum Mode { Good, AuditMismatch, UpperMedia, Wrong };
constexpr unsigned lanes=4, writer=0, first_stock=4, payload_client=6, audit_client=7;
constexpr unsigned payload_port=2, first_patrol=8, clients=first_patrol+lanes;
constexpr unsigned number_of_groups(Mode mode) {return mode==Wrong?0u:mode==Good?2u:1u;}
// Ordinals own stock epochs/sequences/barrier phases; sources own the bytes.
// In the mismatch scenario A is the first ever stock group (phase zero).
constexpr unsigned source_for(Mode mode,unsigned ordinal) {return mode==AuditMismatch?ordinal:source_slot(ordinal);}
constexpr unsigned audit_ok=0, audit_mismatch=3;
static_assert(source_for(Good,0)==1 && source_for(Good,1)==0 && source_for(AuditMismatch,0)==0);""")
    span("constexpr unsigned fills=4, stock_steps=4+reads.size();", "struct Upload {", """\
constexpr unsigned fills=4, audits=4, stock_begin=fills+audits, stock_steps=4+reads.size();
enum Event : unsigned {Events=stock_begin+2*stock_steps};
constexpr Event fill_event(unsigned s,unsigned half) {return Event(2*s+half);}
constexpr Event audit_event(unsigned s,unsigned half) {return Event(fills+2*s+half);}
constexpr Event stock_event(unsigned j,unsigned step) {return Event(stock_begin+j*stock_steps+step);}
constexpr Event payload_event(unsigned j,unsigned n) {return stock_event(j,4+n);}
constexpr bool fill_write(Event x) {return unsigned(x)<fills;}
constexpr bool audit_read(Event x) {return unsigned(x)>=fills&&unsigned(x)<stock_begin;}
constexpr unsigned fill_slot(Event x) {return unsigned(x)/2;}
constexpr unsigned fill_index(Event x) {return unsigned(x)%2;}
constexpr unsigned audit_slot(Event x) {return (unsigned(x)-fills)/2;}
constexpr unsigned audit_half(Event x) {return (unsigned(x)-fills)%2;}
constexpr unsigned media_job(Event x) {return (unsigned(x)-stock_begin)/stock_steps;}
constexpr unsigned stock_step(Event x) {return (unsigned(x)-stock_begin)%stock_steps;}
constexpr bool payload_read(Event x) {return !fill_write(x)&&!audit_read(x)&&stock_step(x)>=4;}
constexpr unsigned payload_ordinal(Event x) {return stock_step(x)-4;}
constexpr unsigned payload_half(Event x) {return unsigned(payload_ordinal(x)>=first_upper);}
struct Media {Image image; unsigned client; bool wr;};
constexpr std::array<Media,Events> media_events(Mode mode) {
    std::array<Media,Events> out{};
    for(unsigned s=0;s<2;++s) for(unsigned half=0;half<2;++half) {
        out[fill_event(s,half)]={src_image(s,half),writer,true};
        out[audit_event(s,half)]={src_image(s,half),audit_client,false};
    }
    for(unsigned j=0;j<2;++j) {
        const unsigned s=source_for(mode,j);
        for(unsigned k=0;k<4;++k)
            out[stock_event(j,k)]={meta_image(s,k%2),k<2?4u:5u,k<2};
        for(unsigned k=0;k<reads.size();++k)
            out[payload_event(j,k)]={src_image(s,payload_half(payload_event(j,k))),payload_client,false};
    }
    return out;
}
using LaneOrder=std::array<std::array<Event,8>,lanes>;
""")
    one("    unsigned group=0, role=0, index=0;", "    unsigned group=0, role=0, index=0, source=0;")
    one("    Quad output() const {return media_error()?typed():stock_probe(group,role);}",
        "    Quad output() const {return media_error()?typed():source_probe(source,role);}")
    one("    unsigned index;\n    bool failed=false;", "    unsigned index=0, source=0;\n    bool failed=false;")
    one("""    bool release_first=false,release_upper=false,release_retry=false;""",
        """    bool release_first=false,release_upper=false;""")
    one("""    unsigned payload_phy_reads=0,phy_corrected=0,guard_corrected=0,src_corrected=0,retry_hold=0;
    unsigned slot() const {return source_slot(index);}""",
        """    unsigned payload_phy_reads=0;
    unsigned slot() const {return source;}""")
    one("class Bench {\n", """\
struct AuditHead {
    unsigned slot,epoch,status,match,issued,paid,prefix,fault,beat;
    bool operator==(const AuditHead& h) const {
        return slot==h.slot&&epoch==h.epoch&&status==h.status&&match==h.match
            &&issued==h.issued&&paid==h.paid&&prefix==h.prefix&&fault==h.fault&&beat==h.beat;
    }
};
struct Audit {
    unsigned captured=0,commands=0,issued=0,paid=0,receipts=0,prefix=0,status=0;
    unsigned command_cycle=0,receipt_cycle=0,b_hold=0,receipt_hold=0;
    std::array<unsigned,2> physical_hold{};
    std::array<bool,2> release_phy{};
    bool qualified=false,clean_data_mismatch=false;
};
class Bench {
""")
    one("    const Mode mode;\n    std::array<Job,2> jobs{};", """\
    const Mode mode;
    const std::array<Media,Events> event;
    std::array<Job,2> jobs{};
    std::array<Audit,2> audit{};
    std::optional<unsigned> audit_offer_slot,audit_owner;
    std::optional<AuditHead> held_audit;
    unsigned audit_phy_reads=0,mismatched_write_backing=0;
    unsigned stock_pre_b_hold=0,stock_before_receipt=0,stock_with_held_receipt=0,parked_submit_hold=0;
    std::array<unsigned,2> observed_b_cycle{};
""")
    span("    bool media_corrected(Event x) const {", "    unsigned origin_mask() const {", """\
    bool wanted_original(Event x) const {
        if(mode==Wrong) return false;
        if(fill_write(x)||audit_read(x)) return true;
        if(media_job(x)>=number_of_groups(mode)) return false;
        return mode!=UpperMedia||stock_step(x)<4+first_upper+1;
    }
    bool wanted_physical(Event x) const {
        if(!wanted_original(x)) return false;
        if(!payload_read(x)) return true;
        const unsigned n=payload_ordinal(x);
        return n==0||n==first_upper;
    }
""")
    span("    Code corrected_wire_code(Code code) const {", "    Beat terminal_data(Event x) const {", """\
    Beat audited_data(unsigned s,unsigned half) const {
        auto bytes=fill_data[src_image(s,half)];
        if(mode==AuditMismatch&&s==1&&half==1)bytes[mismatch_byte]^=mismatch_delta;
        return bytes;
    }
    Code resident_code(unsigned s,unsigned half) const {return encode(audited_data(s,half));}
    Beat event_data(Event x) const {
        const auto m=event.at(x);
        if(audit_read(x))return audited_data(audit_slot(x),audit_half(x));
        if(unsigned(m.image)<fills)return fill_data[m.image];
        return descriptor(jobs[media_job(x)].slot(),unsigned(m.image)%2);
    }
""")
    one("need(encode(descriptor(1-s,half))!=initial_code[meta_image(s,half)]",
        "need(encode(descriptor(s,half))!=initial_code[meta_image(s,half)]")
    span("        const std::array<unsigned,lanes> counts=mode==Good?", "        need(lane_count==counts", """\
        const std::array<unsigned,lanes> counts=mode==Good?std::array<unsigned,lanes>{5,5,5,5}:
            mode==UpperMedia?std::array<unsigned,lanes>{4,4,3,3}:
            mode==AuditMismatch?std::array<unsigned,lanes>{3,3,4,4}:std::array<unsigned,lanes>{};
""")
    one("""            } else {
                const auto& j=jobs[media_job(x)];
                if((x==payload_event(j.index,0)&&!j.release_first)||
                   (x==payload_event(j.index,first_upper)&&!j.release_upper)||
                   (mode==CorrectedFirst&&x==payload_event(0,corrected_retry)&&!j.release_retry))continue;
            }
            d.phy_cpl_valid""",
        """            } else if(audit_read(x)) {
                if(!audit[audit_slot(x)].release_phy[audit_half(x)])continue;
            } else {
                const auto& j=jobs[media_job(x)];
                if((x==payload_event(j.index,0)&&!j.release_first)||
                   (x==payload_event(j.index,first_upper)&&!j.release_upper))continue;
            }
            d.phy_cpl_valid""")
    span("                    if(media_corrected(x)) {", "                } else {\n                    need(!d.phy_cmd_token", """\
                    if(m.wr) ++phy_writes;
                    else {
                        ++phy_reads;
                        if(payload_read(x)) ++jobs[media_job(x)].payload_phy_reads;
                        if(audit_read(x)) ++audit_phy_reads;
                    }
""")
    span("                if(media_failed(x)) {\n                    need(!m.wr&&x==", "                f.phy_paid=true;debt[x].phy=true;", """\
                if(media_failed(x)) {
                    const auto earlier=audit_event(1,1);
                    need(!m.wr&&x==payload_event(0,first_upper)&&l==3&&event[earlier].client==audit_client
                         &&event[earlier].image==m.image&&debt[earlier].phy&&debt[earlier].native
                         &&debt[earlier].upstream&&audit[1].qualified&&audit[1].receipt_cycle<cycles
                         &&backing[BSrc1]==uploaded_code[BSrc1],
                         "later original c6 READ failed before separately completed healthy c7 audit of the same beat");
                    ++phy_errors;
                }
                if(m.wr) {
                    need(backing[m.image]==initial_code[m.image],"premature physical WRITE modification");
                    if(mode==AuditMismatch&&x==fill_event(1,1)) {
                        need(f.snapshot==uploaded_code[BSrc1]&&!mismatched_write_backing&&!d.phy_cpl_error,
                             "modeled mismatch did not follow the exact genuine clean upper B WRITE acknowledgment");
                        backing[m.image]=resident_code(1,1);
                        need(backing[m.image]!=f.snapshot,"independent clean wrong codeword aliases transmitted codeword");
                        ++mismatched_write_backing;
                    } else backing[m.image]=f.snapshot;
                }
""")

    one("            const bool corrected=media_corrected(x);\n            if(p==payload_port) {\n                const unsigned n=payload_ordinal(x);",
        "            if(p==payload_port) {\n                const unsigned n=payload_ordinal(x);")
    one("""                     &&bit(d.guard_rsp_corrected,p)==corrected,
                     "original c6 response spent the wrong debt, reused a bad correction, or created lower work on a hit");
                if(bit(d.guard_rsp_ready,p)) {
                    t.paid=true;j->outstanding_payload.reset();
                    if(corrected)++j->guard_corrected;
                }""",
        """                     &&!bit(d.guard_rsp_corrected,p),
                     "original c6 response spent the wrong debt, returned a correction, or created lower work on a hit");
                if(bit(d.guard_rsp_ready,p)) {
                    t.paid=true;j->outstanding_payload.reset();
                }""")
    one("&&j->payload[payload_ordinal(*origin)].paid&&!media_failed(*origin)&&!media_corrected(*origin),",
        "&&j->payload[payload_ordinal(*origin)].paid&&!media_failed(*origin),")
    one("bit(d.bridge_rsp_corrected,c)==media_corrected(x)&&bit(d.bridge_rsp_error,c)==media_failed(x)&&",
        "!bit(d.bridge_rsp_corrected,c)&&bit(d.bridge_rsp_error,c)==media_failed(x)&&")
    one("const bool clean=!media_failed(x)&&!media_corrected(x);", "const bool clean=!media_failed(x);")
    one("for(unsigned c=0;c<11;++c)if(bit(mask,c)) {", "for(unsigned c=0;c<clients;++c)if(bit(mask,c)) {")
    one("bit(d.lane_native_rsp_corrected,l)==media_corrected(x)&&bit(d.lane_native_rsp_error,l)==media_failed(x)&&",
        "!bit(d.lane_native_rsp_corrected,l)&&bit(d.lane_native_rsp_error,l)==media_failed(x)&&")
    one("            if(bit(d.bridge_req_valid,c)) {\n                need(c==writer||c>=first_stock,", """\
            if(c==audit_client) {
                audit_bridge_edges();
                continue;
            }
            if(bit(d.bridge_req_valid,c)) {
                need(c==writer||c>=first_stock,""")
    one("    void bridge_edges() {\n", """\
    // Audit debt is an original c7 client transfer, not a P66/P9 demand or
    // a shortcut from the modeled backing store into the auditor.
    void audit_bridge_edges() {
        const bool request=bit(d.bridge_req_valid,audit_client);
        const bool response=bit(d.bridge_rsp_valid,audit_client);
        const bool issue=bit(d.bridge_req_fire,audit_client);
        const bool pay=bit(d.bridge_rsp_fire,audit_client);
        need(bool(d.audit_read_issue_fire)==issue&&bool(d.audit_read_pay_fire)==pay
             &&(!issue||request)&&(!pay||response)&&(!(request||response)||audit_owner),
             "auditor guard debt did not originate at the same genuine c7 request/return port");
        if(!audit_owner)return;
        const unsigned s=*audit_owner;
        auto& a=audit[s];
        if(request) {
            need(!response&&a.issued==a.paid&&a.issued<2&&!d.audit_guard_owed&&cycles>a.command_cycle,
                 "c7 issued a duplicate/early audit request under its previous debt");
            const auto x=audit_event(s,a.issued);
            const unsigned tag=((source_epochs[s]<<2)|(s<<1)|a.issued)&255u;
            need(!debt[x].tag&&d.bridge_req_tag[audit_client]==tag
                 &&d.bridge_req_op[audit_client]==read&&d.bridge_req_beat[audit_client]==physical[event[x].image]/64
                 &&!d.bridge_req_strobe[audit_client]&&unpack<64>(d.bridge_req_data[audit_client])==Beat{}
                 &&upload[s].b==1&&a.captured==2&&debt[fill_event(s,a.issued)].upstream
                 &&observed_b_cycle[s]<a.command_cycle,
                 "c7 offer did not follow original matching B and two final c0 WRITE observations");
            if(issue) {
                debt[x].tag=tag;debt[x].forwarded=true;
                ++a.issued;
            }
        }
        if(response) {
            need(!request&&a.paid<a.issued&&d.audit_guard_owed&&a.issued==a.paid+1,
                 "c7 returned before its genuine registered read ticket");
            const unsigned half=a.paid;
            const auto x=audit_event(s,half);
            const auto bytes=unpack<64>(d.bridge_rsp_data[audit_client]);
            need(debt[x].tag==unsigned(d.bridge_rsp_tag[audit_client])
                 &&debt[x].forwarded&&debt[x].guard&&debt[x].phy&&debt[x].native
                 &&!debt[x].returned&&!debt[x].upstream
                 &&d.bridge_rsp_op[audit_client]==read&&!bit(d.bridge_rsp_error|d.bridge_rsp_corrected,audit_client)
                 &&bytes==audited_data(s,half),
                 "audit c7 lost the real matching clean native/PHY return, original tag or full beat");
            if(pay) {
                bool match=bytes==fill_data[src_image(s,half)];
                need(match!=(mode==AuditMismatch&&s==1&&half==1),
                     "audit model returned neither the genuine written bytes nor the intended clean differing upper");
                if(!match) {
                    need(mismatched_write_backing==1&&observed_b_cycle[s]<cycles,
                         "audit mismatch did not follow one genuine previously paid original WRITE/B");
                    a.clean_data_mismatch=true;
                }
                debt[x].returned=true;debt[x].upstream=true;
                ++a.paid;
            }
        }
    }
    void bridge_edges() {
""")
    one("            if(d.s_bready){++u.b;held_b.reset();aw_live.reset();}", """\
            if(d.s_bready){
                need(!observed_b_cycle[s]&&d.slot_b_fire==(1u<<s)&&d.lease_b_fire,
                     "audit predecessor was not the actual original slot-local B acceptance");
                observed_b_cycle[s]=cycles;
                ++u.b;held_b.reset();aw_live.reset();
            }""")
    one("    void observe_composition() {\n", """\
    void audit_edges() {
        const unsigned route_mask=d.scope_valid?(1u<<d.selected_slot):0u;
        const unsigned qualifiers=unsigned(audit[0].qualified&&!upload[0].released)
                                 |(unsigned(audit[1].qualified&&!upload[1].released)<<1);
        const unsigned bad_value=audit[1].clean_data_mismatch?2u:0u;
        const auto later_fault=payload_event(0,first_upper);
        need(!d.audit_common_fault&&d.audit_raw_source_prepared==d.fill_source_prepared
             &&d.audit_checked_release_fire==d.fill_release_fire&&d.selector_route_mask==route_mask
             &&d.selector_source_prepared==(d.fill_source_prepared&(route_mask|qualifiers))
             &&d.qualified_source==qualifiers
             &&d.audit_slot_parked==(bad_value|d.audit_slot_transport_fault)
             &&(!d.audit_slot_transport_fault||(mode==UpperMedia&&d.audit_slot_transport_fault==2
                  &&audit[1].qualified&&debt[later_fault].returned&&d.scope_live)),
             "audit proof leaked into raw lender evidence, changed ownership, or escaped selected scope");
        for(unsigned s=0;s<2;++s) {
            need(field(d.qualified_epoch,32,s)==(bit(qualifiers,s)?source_epochs[s]:0u),
                 "audit permission was not exact paid full source epoch");
            if(bit(d.fill_release_fire,s))
                need(bit(qualifiers,s)&&audit[s].receipts==1&&audit[s].receipt_cycle<cycles,
                     "real checked release lost its exact previously qualified source");
        }
        const bool c0=d.lease_fill_req_fire;
        need(c0==bit(d.bridge_req_fire,writer)&&(!c0||aw_live.has_value())
             &&d.audit_c0_capture==(c0&&aw_live?(1u<<*aw_live):0u),
             "audit captured an unaccepted original W or a peer/intermediate c0 offer");
        if(c0) {
            const unsigned s=*aw_live;
            const auto x=current_fill();
            auto& a=audit[s];
            need(a.captured==fill_index(x)&&!a.commands&&!upload[s].b
                 &&d.bridge_req_beat[writer]==physical[event[x].image]/64
                 &&d.bridge_req_op[writer]==write&&d.bridge_req_strobe[writer]==~Quad(0)
                 &&unpack<64>(d.bridge_req_data[writer])==fill_data[event[x].image],
                 "audit shadow did not originate from the exact full final c0 source data");
            ++a.captured;
        }

        const Audit* live_a=audit_owner?&audit[*audit_owner]:nullptr;
        need(bool(d.audit_active)==audit_owner.has_value()
             &&bool(d.audit_guard_owed)==bool(live_a&&live_a->issued!=live_a->paid)
             &&bool(d.audit_cmd_valid)==audit_offer_slot.has_value()
             &&bool(d.audit_cmd_fire)==bool(d.audit_cmd_valid&&d.audit_cmd_ready)
             &&bool(d.audit_rsp_fire)==bool(d.audit_rsp_valid&&d.audit_rsp_ready),
             "audit public/private edges, owner, or guarded read debt disagreed");
        if(!d.media_open)
            need(!d.audit_cmd_ready&&!d.audit_rsp_valid&&!d.audit_active&&!d.audit_guard_owed
                 &&!qualifiers&&!d.audit_c0_capture&&!d.audit_read_issue_fire&&!d.audit_read_pay_fire,
                 "closed real RS format leaked audit demand or checked qualification");
        if(!audit_owner)
            need(!d.audit_rsp_valid&&!d.audit_guard_owed&&!d.audit_good_fire
                 &&!bit(d.bridge_req_valid|d.bridge_rsp_valid,audit_client),
                 "gratuitous c7/typed work appeared without accepted audit command");

        if(d.submit_valid&&active&&!bit(qualifiers,active->slot())) {
            const unsigned s=active->slot();
            need(!d.submit_ready&&!d.scope_reserve_fire&&!d.route_joint_fire&&!d.scope_live&&!d.selector_route_mask
                 &&!d.tile_bind_valid&&!d.tile_bind_fire&&!d.host_bind_fire&&!d.loan_valid&&!d.boot_start&&!d.boot_write
                 &&!d.core_launch_fire[0]&&!d.core_launch_fire[1]&&!d.publish_fire&&!d.child_fire
                 &&!(d.bridge_req_valid&0x70)&&!d.snapshot_scope_active&&!d.snapshot_demand_fire&&!d.raw_valid,
                 "fresh stock scope launched while its actual accepted audit receipt was still absent");
            if(d.media_open&&s==1&&mode!=AuditMismatch) {
                if(!upload[s].b && !d.s_bready)++stock_pre_b_hold;
                if(upload[s].b)++stock_before_receipt;
                if(d.audit_rsp_valid&&!d.audit_rsp_ready)++stock_with_held_receipt;
            }
        }

        if(audit_offer_slot) {
            const unsigned s=*audit_offer_slot;
            auto& a=audit[s];
            need(d.audit_cmd_slot==s&&d.audit_cmd_source_epoch==source_epochs[s]&&!a.commands&&!a.receipts,
                 "fixture replaced an immutable offered audit source tuple");
            if(!upload[s].b) {
                need(!d.audit_cmd_ready&&!d.audit_cmd_fire&&!bit(d.qualified_source|d.fill_source_b_paid,s),
                     "audit accepted on physical writes without its separately accepted original B");
                if(d.media_open) {
                    need(aw_live==s&&d.s_bvalid&&d.s_bid==fill_id&&d.s_bresp==okay
                         &&a.captured==2&&upload[s].guard_rsp==2&&upload[s].writer_rsp==2
                         &&field(d.fill_source_write_paid_mask,2,s)==3,
                         "held audit command was not tested against a real original B and both true WRITEs");
                    if(!d.s_bready)++a.b_hold;
                }
            }
            if(d.audit_cmd_fire) {
                need(!audit_owner&&d.media_open&&a.b_hold>=hold&&a.captured==2&&upload[s].b==1
                     &&observed_b_cycle[s]&&cycles>observed_b_cycle[s]
                     &&bit(d.audit_raw_source_prepared&d.fill_lease_active&d.fill_source_b_paid,s)
                     &&field(d.fill_lease_epoch,32,s)==source_epochs[s]
                     &&!bit(d.bridge_req_valid|d.bridge_rsp_valid,audit_client),
                     "c7 command accepted before true original B, correct lease, or its registered issue edge");
                ++a.commands;
                a.command_cycle=cycles;
                audit_owner=s;
                audit_offer_slot.reset();
            }
        }

        if(held_audit)need(d.audit_rsp_valid,"held typed audit report was withdrawn");
        if(d.audit_rsp_valid) {
            const unsigned s=*audit_owner;
            auto& a=audit[s];
            const bool mismatch=a.clean_data_mismatch;
            const AuditHead h{d.audit_rsp_slot,d.audit_rsp_source_epoch,d.audit_rsp_status,d.audit_rsp_match_mask,
                d.audit_rsp_issued_mask,d.audit_rsp_paid_mask,d.audit_rsp_prefix_bytes,d.audit_rsp_fault_beat_valid,
                d.audit_rsp_fault_beat};
            const AuditHead expected{s,source_epochs[s],mismatch?audit_mismatch:audit_ok,mismatch?1u:3u,
                3,3,mismatch?64u:128u,unsigned(mismatch),mismatch?unsigned(physical[BSrc1]/64):0u};
            need(a.commands==1&&a.issued==2&&a.paid==2&&!a.receipts&&!a.qualified&&h==expected
                 &&(!held_audit||h==*held_audit)&&!d.audit_guard_owed
                 &&!bit(d.bridge_req_valid|d.bridge_rsp_valid,audit_client)
                 &&debt[audit_event(s,0)].upstream&&debt[audit_event(s,1)].upstream
                 &&bool(d.audit_good_fire)==bool(d.audit_rsp_ready&&!mismatch),
                 "typed c7 report lost genuine complete debts, source epoch, exact mask/prefix or held value");
            if(d.audit_rsp_fire) {
                need(a.receipt_hold==hold&&!bit(d.qualified_source,s),
                     "audit result was not sampled held or granted before actual outward acceptance");
                ++a.receipts;
                a.receipt_cycle=cycles;a.prefix=h.prefix;a.status=h.status;a.qualified=!mismatch;
                held_audit.reset();audit_owner.reset();
            } else {
                held_audit=h;++a.receipt_hold;
            }
        } else need(!d.audit_good_fire,"audit published a credit without its original typed receipt");
    }
    void observe_composition() {
""")
    one("""                 d.fill_source_write_paid_mask==(j->index?3u:15u),
                 "selector reservation invented joint credit or selected an unprepared unrelated slot");""",
        """                 bit(d.qualified_source,j->slot())&&audit[j->slot()].qualified
                 &&audit[j->slot()].receipt_cycle<cycles
                 &&field(d.qualified_epoch,32,j->slot())==j->source_epoch()
                 &&d.fill_source_write_paid_mask==(j->index?3u:15u),
                 "fresh selection invented joint credit or used an unpaid/peer audit to start stock");""")
    span("            if(!j->index) {\n                need(bit(d.fill_source_prepared", "        } else {\n            need(!d.scope_live", """\
            if(!j->index) {
                const unsigned q=1-j->slot();
                need(bit(d.fill_source_prepared&d.fill_source_b_paid&d.fill_lease_active,q)
                     &&field(d.fill_source_write_paid_mask,2,q)==3&&field(d.fill_source_paid_prefix_bytes,8,q)==128
                     &&field(d.fill_lease_epoch,32,q)==source_epochs[q]&&field(d.fill_status,4,q)==1
                     &&!bit(d.fill_quarantined|d.fill_release_fire,q)&&!upload[q].loans&&!upload[q].release_req
                     &&bit(d.qualified_source,q)==(mode!=AuditMismatch)
                     &&bit(d.audit_slot_parked,q)==(mode==AuditMismatch)
                     &&backing[src_image(q,0)]==resident_code(q,0)&&backing[src_image(q,1)]==resident_code(q,1)
                     &&backing[meta_image(q,0)]==initial_code[meta_image(q,0)]
                     &&backing[meta_image(q,1)]==initial_code[meta_image(q,1)],
                     "unselected resident lost raw paid identity, audit state, physical backing, or inactive metadata");
                ++j->peer_resident_samples;
            }
""")
    one("""            need(u.b==1&&u.guard_rsp==2&&bit(d.fill_source_prepared&d.fill_source_b_paid,s)
                 &&h==LoanHead""",
        """            need(u.b==1&&u.guard_rsp==2&&bit(d.fill_source_prepared&d.fill_source_b_paid&d.qualified_source,s)
                 &&audit[s].qualified&&audit[s].receipt_cycle<j->reserve_cycle
                 &&h==LoanHead""")

    one("""                     &&addr(j->index)+reads[n].off>=physical[m.image]
                     &&addr(j->index)+reads[n].off+(1u<<reads[n].size)<=physical[m.image]+64,""",
        """                     &&source_addr(j->slot())+reads[n].off>=physical[m.image]
                     &&source_addr(j->slot())+reads[n].off+(1u<<reads[n].size)<=physical[m.image]+64,""")
    one("&&d.submit_source_base==addr(j.index)&&d.submit_group_epoch==j.epoch()",
        "&&d.submit_source_base==source_addr(j.slot())&&d.submit_group_epoch==j.epoch()")
    one("==decoded_word(j.index,elem)", "==decoded_source_word(j.slot(),elem)")
    one("&&d.child_source==addr(j.index)&&d.child_mask", "&&d.child_source==source_addr(j.slot())&&d.child_mask")
    one("&&d.src_addr==addr(j.index)+reads[j.requests].off", "&&d.src_addr==source_addr(j.slot())+reads[j.requests].off")
    one("const bool failed=media_failed(x),corrected=media_corrected(x);", "const bool failed=media_failed(x);")
    one("expected|=Quad(frame(j.index,slice.off+i))<<(8*i);", "expected|=Quad(frames[j.slot()][slice.off+i])<<(8*i);")
    one("bool(d.src_error)==failed&&bool(d.src_corrected)==corrected", "bool(d.src_error)==failed&&!d.src_corrected")
    span("                if(corrected) {\n                    need(j.guard_corrected", "            }\n        }\n        if(d.decoder_in_valid) {", "")
    one("&&d.decoder_input==frame(j.index,j.bytes_fed)", "&&d.decoder_input==frames[j.slot()][j.bytes_fed]")
    one("&&d.decoder_output==decoded(j.index,j.decoded_bytes)", "&&d.decoder_output==decoded_source(j.slot(),j.decoded_bytes)")
    one("d.local_rsp_data[r][0]==stock_probe(j->group,r)", "d.local_rsp_data[r][0]==source_probe(j->source,r)")
    one("""            need(bool(d.payload_corrected_pulse)==bool(d.src_rsp_valid&&d.src_rsp_ready&&d.src_corrected)
                 &&(!d.payload_corrected_pulse||(mode==CorrectedFirst&&active==&jobs[0])),
                 "real original stock correction pulse was lost, moved, or spuriously derived from a hit");""",
        """            need(!d.payload_corrected_pulse,"ordinary clean or modeled-error c6 request produced a corrected pulse");""")
    one("            host_edges();observe_composition();", "            audit_edges();host_edges();observe_composition();")
    one("        const bool clear_f=d.format_take,clear_job=d.host_bind_fire;",
        "        const bool clear_f=d.format_take,clear_job=d.host_bind_fire,clear_audit=d.audit_cmd_fire;")
    one("        if(clear_job)d.submit_valid=0;\n", "        if(clear_job)d.submit_valid=0;\n        if(clear_audit)d.audit_cmd_valid=0;\n")
    one("        d.submit_slot=0;d.raw_ready=0;\n",
        "        d.submit_slot=0;d.raw_ready=0;\n        d.audit_cmd_valid=d.audit_cmd_slot=d.audit_cmd_source_epoch=d.audit_rsp_ready=0;\n")
    one("d.submit_source_epoch=j.source_epoch();d.submit_group_epoch=j.epoch();d.submit_source_base=addr(j.index);",
        "d.submit_source_epoch=j.source_epoch();d.submit_group_epoch=j.epoch();d.submit_source_base=source_addr(j.slot());")
    one("    void fill_both() {\n", """\
    void audit_offer(unsigned s) {
        need(!audit_owner&&!audit_offer_slot&&!d.audit_cmd_valid&&!audit[s].commands,
             "fixture attempted to replace an offered/accepted audit command");
        audit_offer_slot=s;d.audit_cmd_valid=1;d.audit_cmd_slot=s;d.audit_cmd_source_epoch=source_epochs[s];
    }
    void run_audit(unsigned s) {
        phase="accepted original B followed by actual independent c7 audit command";
        auto& a=audit[s];
        need(upload[s].b==1&&audit_offer_slot==s&&!d.audit_rsp_ready,"audit phase began without actual paid B");
        until([&]{return a.commands==1;},"qualified original B never made its exact audit command eligible");
        for(unsigned half=0;half<2;++half) {
            const auto x=audit_event(s,half);
            const auto l=stripe(event[x].image);
            phase=half?"hold exact upper c7 physical token":"hold exact lower c7 physical token";
            until([&]{return has_phy(x);},"actual c7 READ never reached the genuine modeled PHY");
            const unsigned token=*live[l]->token;
            for(unsigned n=0;n<hold;++n) {
                need(has_phy(x)&&live[l]->token==token&&!bit(d.phy_cpl_valid,l)&&!debt[x].phy
                     &&d.audit_guard_owed&&!d.audit_rsp_valid&&a.issued==half+1&&a.paid==half
                     &&!bit(d.qualified_source,s)&&!d.scope_reserve_fire,
                     "held actual c7 PHY debt fabricated audit match, receipt or stock ownership");
                ++a.physical_hold[half];tick();
            }
            a.release_phy[half]=true;
            until([&]{return a.paid==half+1;},"paying exact c7 PHY token did not settle its genuine audit return");
            need(debt[x].phy&&debt[x].native&&debt[x].returned&&debt[x].upstream,
                 "audit handler skipped its observed matching real physical/native payment");
        }
        phase="hold fully paid original typed audit receipt before its public accept";
        until([&]{return d.audit_rsp_valid;},"both true c7 terminals never exposed the typed report");
        for(unsigned n=0;n<hold;++n) {
            need(d.audit_rsp_valid&&!d.audit_rsp_ready&&!bit(d.qualified_source,s)&&!d.scope_reserve_fire,
                 "valid-but-unaccepted typed report granted new stock work or lost its hold");
            tick();
        }
        d.audit_rsp_ready=1;tick();d.audit_rsp_ready=0;settle();
        need(a.receipts==1&&!audit_owner&&!d.audit_rsp_valid
             &&bit(d.qualified_source,s)==a.qualified&&a.receipt_cycle<cycles,
             "registered permission or failed report did not follow actual original audit acceptance");
    }
    void fill_both() {
""")
    one("""        full_aw(0);fill_writes(0);
        phase="A original B held while real same-ID B AW contends";
        full_aw(1);step(11);""",
        """        full_aw(0);fill_writes(0);audit_offer(0);
        phase="A original B and audit offer held while real same-ID B AW contends";
        full_aw(1);step(11);""")
    one("""        pay_upload(0);
        fill_writes(1);step(9);pay_upload(1);
        for(unsigned s=0;s<2;++s)for(unsigned i=0;i<2;++i)
            need(backing[src_image(s,i)]==uploaded_code[src_image(s,i)]""",
        """        pay_upload(0);run_audit(0);
        fill_writes(1);
        if(mode!=AuditMismatch) {
            // B is a genuine valid stock offer while its original B is held
            // and later while c7 and the typed audit report are still owed.
            prepare_group(jobs[0]);active=&jobs[0];stock_offer(jobs[0]);
        }
        audit_offer(1);
        phase="B original B and exact audit request held before any permission";
        step(9);pay_upload(1);run_audit(1);
        for(unsigned s=0;s<2;++s)for(unsigned i=0;i<2;++i)
            need(backing[src_image(s,i)]==resident_code(s,i)""")
    span("    void start_job(Job& j) {", "        until([&]{return j.host==1;}", """\
    void prepare_group(Job& j) {
        need(!active&&!d.scope_valid&&!d.loan_adapter_active&&!d.lease_active&&!d.submit_valid,
             "new stock descriptor replaced an existing scope or outstanding offer");
        for(unsigned r=0;r<2;++r) {
            need(!ip[r]&&!dp[r]&&!local_tag[r]&&!ordinary_posted[r]&&!flush_live[r]
                 &&!receptive[r]&&!hold_wait_fetch[r],"previous actual stock board debt did not settle before rebind");
            j.member[r].group=j.index;j.member[r].role=r;j.member[r].index=j.index&1;j.member[r].source=j.slot();
            j.member[r].failed=j.media_error();
            d.sink_ready[r]=0;d.txbar_allow[r]=j.media_error();d.board_attest[r]=31;
            d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
            d.drain_epoch[r]=j.epoch();d.drain_seq[r]=j.member[r].seq();
        }
    }
    void start_job(Job& j) {
        need(upload[j.slot()].b==1&&bit(d.fill_source_prepared&d.qualified_source,j.slot())
             &&audit[j.slot()].qualified&&field(d.qualified_epoch,32,j.slot())==j.source_epoch()
             &&!d.scope_valid&&!d.loan_adapter_active&&!d.lease_active,
             "fresh stock launch lacked prior paid audit, exact resident source, or a whole idle transition");
        phase=j.index?"fresh second audited stock group with phase one":"first audited stock group with phase zero";
        if(active==&j) {
            need(!j.index&&!j.reserved&&!j.host&&offered_exact(j)
                 &&stock_pre_b_hold>=hold&&stock_before_receipt>=hold&&stock_with_held_receipt==hold,
                 "first true B submit was not held immutably across original B, c7 and ready-low receipt");
        } else {
            prepare_group(j);
            if(j.index)prebind(j);
            else {active=&j;stock_offer(j);}
        }
""")
    one("d.submit_slot=1-j.slot();d.submit_source_base=addr(1-j.index);",
        "d.submit_slot=1-j.slot();d.submit_source_base=source_addr(1-j.slot());")
    span("    void run_corrected_retry(Job& j) {", "    void run_upper_read(Job& j) {", "")
    one("""        const bool corrected=mode==CorrectedFirst&&j.index==0;
        if(corrected)run_corrected_retry(j);
        run_upper_read(j);""", """        run_upper_read(j);""")
    one("""        const unsigned physical_payload=2+unsigned(corrected);
        need(!j.outstanding_payload&&j.requests==j.n_reads()&&j.payload_misses==physical_payload
             &&j.payload_hits==j.n_reads()-physical_payload&&j.payload_phy_reads==physical_payload
             &&j.payload_guard_pays==physical_payload&&j.payload_fills==(bad?1u:2u)
             &&j.phy_corrected==unsigned(corrected)&&j.guard_corrected==unsigned(corrected)
             &&j.src_corrected==unsigned(corrected)&&j.retry_hold==(corrected?hold:0),
             "original payload demand, actual misses, corrected replay avoidance or snapshot retire did not reconcile");""",
        """        constexpr unsigned physical_payload=2;
        need(!j.outstanding_payload&&j.requests==j.n_reads()&&j.payload_misses==physical_payload
             &&j.payload_hits==j.n_reads()-physical_payload&&j.payload_phy_reads==physical_payload
             &&j.payload_guard_pays==physical_payload&&j.payload_fills==(bad?1u:2u),
             "original payload demand, true misses, or independently paid snapshot lifecycle did not reconcile");""")

    span("    void verify_media_and_roles() {", "    void run_upper_read(Job& j) {", """\
    void verify_media_and_roles() {
        const bool two=mode==Good, mismatch=mode==AuditMismatch, late=mode==UpperMedia;
        for(unsigned l=0;l<lanes;++l)
            need(!live[l]&&lane_cursor[l]==lane_count[l],"a real modeled lane debt survived final settlement");
        for(unsigned k=0;k<Events;++k) {
            const auto x=Event(k);
            const bool lower=wanted_physical(x),original=wanted_original(x);
            need(debt[x].tag.has_value()==lower&&debt[x].forwarded==lower&&debt[x].guard==lower&&
                 debt[x].native==lower&&debt[x].phy==lower&&debt[x].returned==lower&&
                 debt[x].upstream==(original&&!payload_read(x))&&debt[x].captured==fill_write(x),
                 "original upload, c7 audit, selected metadata or real snapshot MISS left unmatched physical debt");
            if(payload_read(x)){
                const auto& t=jobs[media_job(x)].payload[payload_ordinal(x)];
                need(t.tag.has_value()==original&&t.paid==original&&t.miss==lower&&
                     t.clean_origin.has_value()==(original&&!lower)&&t.guard_paid_cycle.has_value()==lower,
                     "an original c6 hit was skipped, created physical work or falsely marked a missing lower response settled");
            }
        }
        const unsigned physical_reads=two?12u:8u;
        const unsigned physical_writes=two?8u:6u;
        const unsigned stock_reads=two?20u:late?6u:10u;
        const unsigned meta=two?4u:2u;
        need(!aw_offer&&!aw_live&&!held_b&&!held_loan&&!audit_owner&&!audit_offer_slot&&!held_audit
             &&d.exchange_filter_idle==15&&guard_transfers==guard_returns
             &&guard_transfers==std::array<unsigned,3>{meta,meta,stock_reads}
             &&phy_reads==physical_reads&&phy_writes==physical_writes&&phy_errors==unsigned(late)
             &&audit_phy_reads==4&&mismatched_write_backing==unsigned(mismatch)
             &&native_retire==physical_reads+physical_writes&&guard_admits==native_retire&&contender_hold>=11
             &&i_req==i_ret&&d_req==d_ret&&paid_backing_stores==(two?4u:2u)
             &&retained_board_post==(two?32u:16u)&&refused_old_certificate==(two?8u:4u),
             "original stock, independent c7, per-lane native and physical totals did not reconcile");
        for(unsigned s=0;s<2;++s) {
            const auto& u=upload[s];
            const auto& a=audit[s];
            const bool bad_audit=mismatch&&s==1;
            const bool borrowed=two||(s==unsigned(late));
            const bool released=borrowed&&!late;
            need(u.arms==1&&u.aw==1&&u.w==2&&u.b==1&&u.captures==2&&u.guard_req==2&&
                 u.guard_rsp==2&&u.writer_rsp==2&&u.physical_hold[0]>=9&&u.physical_hold[1]>=9&&u.b_hold>=9&&
                 u.loans==unsigned(borrowed)&&u.release_req==unsigned(released)&&u.release_checks==unsigned(released),
                 "a parked/unselected source gained credit, or its actual owned source accounting was lost");
            need(a.captured==2&&a.b_hold>=hold&&observed_b_cycle[s]<a.command_cycle
                 &&a.commands==1&&a.issued==2&&a.paid==2&&a.receipts==1&&a.command_cycle<a.receipt_cycle
                 &&a.physical_hold[0]==hold&&a.physical_hold[1]==hold&&a.receipt_hold==hold
                 &&a.qualified==!bad_audit&&a.clean_data_mismatch==bad_audit
                 &&a.prefix==(bad_audit?64u:128u)&&a.status==(bad_audit?audit_mismatch:audit_ok)
                 &&bit(d.qualified_source,s)==(!bad_audit&&!released),
                 "c7 did not carry exact previous B, true two-read debt, held typed prefix or checked release");
            for(unsigned i=0;i<2;++i)
                need(backing[src_image(s,i)]==resident_code(s,i)
                     &&backing[meta_image(s,i)]==(borrowed?encode(descriptor(s,i)):initial_code[meta_image(s,i)]),
                     "stock changed the wrong resident bytes, replaced audit backing, or published peer metadata");
        }
        need(jobs[0].peer_resident_samples>=hold&&!d.span_busy&&!d.span_rsp_valid,
             "missing intact peer while actual stock or unexpected patrol result");
        if(two) {
            need(pre_hold>=11&&pre_i_paid==1&&pre_d_paid==1&&pre_dcr_paid==1
                 &&!snapshot_owner&&!origin_mask()&&!snapshot_failed&&!d.snapshot_scope_active
                 &&!d.qualified_source&&!d.audit_slot_parked&&!d.fill_lease_active,
                 "two audited successes lost authentic restart governor or checked prior-source release");
        } else if(late) {
            need(!pre_hold&&!pre_i_paid&&!pre_d_paid&&!pre_dcr_paid&&!jobs[1].host&&!jobs[1].reserved&&!jobs[1].guard
                 &&snapshot_owner==&jobs[0]&&snapshot_failed&&origin_mask()==1&&d.snapshot_scope_active
                 &&d.snapshot_media_error&&d.snapshot_valid_mask==1&&d.qualified_source==3
                 &&d.audit_slot_transport_fault==2&&d.audit_slot_parked==2&&d.fill_lease_active==3,
                 "later original c6 failure lost paid historical audits or allowed a fresh peer/stock release");
        } else {
            need(mismatch&&!pre_hold&&!pre_i_paid&&!pre_d_paid&&!pre_dcr_paid
                 &&!snapshot_owner&&!origin_mask()&&!snapshot_failed&&!d.snapshot_scope_active
                 &&parked_submit_hold>=hold&&d.audit_slot_parked==2&&!d.audit_slot_transport_fault
                 &&d.fill_lease_active==2&&!d.qualified_source&&!d.scope_valid,
                 "audit mismatch lost B's retained failed slot or interfered with independent A retirement");
        }
    }
""")
    one("        const auto& b=jobs[0];const auto& a=jobs[1];",
        "        const auto& b=jobs[mode==AuditMismatch?1:0];const auto& a=jobs[mode==AuditMismatch?0:1];")
    one(f'        std::cout<<"PASS {OLD}_"<<label', f'        std::cout<<"PASS {NEW}_"<<label')
    span('                 <<" phy_corrected="<<b.phy_corrected', '                 <<" ref0="', """\
                 <<" audit_capture_a="<<audit[0].captured<<" audit_capture_b="<<audit[1].captured
                 <<" audit_commands_a="<<audit[0].commands<<" audit_commands_b="<<audit[1].commands
                 <<" audit_reads_a="<<audit[0].paid<<" audit_reads_b="<<audit[1].paid
                 <<" audit_receipts_a="<<audit[0].receipts<<" audit_receipts_b="<<audit[1].receipts
                 <<" audit_prefix_a="<<audit[0].prefix<<" audit_prefix_b="<<audit[1].prefix
                 <<" audit_status_a="<<audit[0].status<<" audit_status_b="<<audit[1].status
                 <<" audit_pre_b_a="<<audit[0].b_hold<<" audit_pre_b_b="<<audit[1].b_hold
                 <<" audit_report_hold_a="<<audit[0].receipt_hold<<" audit_report_hold_b="<<audit[1].receipt_hold
                 <<" c7_phy_reads="<<audit_phy_reads<<" qualified_final="<<unsigned(d.qualified_source)
                 <<" parked_final="<<unsigned(d.audit_slot_parked)<<" clean_wrong_backing="<<mismatched_write_backing
                 <<" stock_pre_b_hold="<<stock_pre_b_hold<<" stock_pre_audit_receipt="<<stock_before_receipt
                 <<" stock_held_audit_receipt="<<stock_with_held_receipt<<" parked_b_submit_hold="<<parked_submit_hold
                 <<" parked_b_during_a="<<(mode==AuditMismatch?a.peer_resident_samples:0u)
""")
    span("    void mounted() {", "    void wrong() {", """\
    void probe_parked_b() {
        need(mode==AuditMismatch&&!active&&jobs[0].slot()==0&&jobs[0].cleared==1
             &&upload[0].released&&!upload[1].released&&audit[0].qualified&&!audit[1].qualified
             &&audit[1].receipts==1&&audit[1].clean_data_mismatch&&d.fill_source_prepared==2
             &&d.fill_source_b_paid==2&&d.fill_lease_active==2&&!d.fill_quarantined
             &&d.audit_slot_parked==2&&!d.qualified_source&&!d.scope_valid&&!d.lease_active,
             "checked successful A retirement did not leave exactly the original raw-paid, failed B unchanged");
        phase="hold exact fresh B stock request after independent healthy A completed";
        auto& candidate=jobs[1];
        need(candidate.slot()==1&&candidate.epoch()>jobs[0].epoch()&&candidate.source_epoch()==source_epochs[1],
             "parked probe is not a fresh stock identity naming the exact resident B source");
        prepare_group(candidate);active=&candidate;stock_offer(candidate);settle();
        for(unsigned n=0;n<hold+4;++n) {
            need(offered_exact(candidate)&&d.bind_profile_ok&&d.selector_configuration_ok
                 &&!d.submit_ready&&!d.scope_reserve_fire&&!d.route_joint_fire&&!d.scope_valid&&!d.lease_active
                 &&!candidate.reserved&&!candidate.host&&!candidate.boot_starts&&!candidate.launches
                 &&!bit(d.bridge_req_valid|d.bridge_rsp_valid,audit_client)
                 &&!d.audit_rsp_valid&&!d.raw_valid&&!d.fill_release_fire&&!d.audit_checked_release_fire
                 &&d.fill_source_prepared==2&&d.fill_source_b_paid==2&&d.fill_lease_active==2
                 &&d.audit_slot_parked==2&&!d.qualified_source&&!d.selector_source_prepared,
                 "raw paid B inherited healthy A audit, was released, or entered stock after its actual mismatch");
            ++parked_submit_hold;tick();
        }
    }
    void mounted() {
        fill_both();run_job(jobs[0]);
        if(mode==Good)run_job(jobs[1]);
        if(mode==AuditMismatch)probe_parked_b();
        verify_media_and_roles();
        report(mode==Good?"mounted":mode==AuditMismatch?"upper_b_audit_mismatch":"upper_b_read_media_error");
    }
""")
    one("        arm_pair();active=&jobs[0];stock_offer(jobs[0]);full_aw(0);full_w(0,0);",
        "        arm_pair();active=&jobs[0];stock_offer(jobs[0]);full_aw(0);full_w(0,0);audit_offer(1);")
    one("""             !phy_reads&&!phy_writes&&!phy_errors&&!native_retire&&!guard_admits&&backing==initial_code,
             "wrong first format captured stock or uploaded source or withdrew a genuine denied offer");""",
        """             !phy_reads&&!phy_writes&&!phy_errors&&!native_retire&&!guard_admits&&backing==initial_code
             &&d.audit_cmd_valid&&d.audit_cmd_slot==1&&d.audit_cmd_source_epoch==source_epochs[1]
             &&!d.audit_cmd_ready&&!d.audit_rsp_valid&&!d.audit_c0_capture&&!d.qualified_source
             &&!audit_phy_reads&&!audit[0].commands&&!audit[1].commands&&!d.audit_slot_parked,
             "wrong first format captured stock, audit or upload or withdrew a genuine denied offer");""")
    one("""    explicit Bench(Mode m):mode(m) {jobs[0].index=0;jobs[1].index=1;jobs[0].failed=m==UpperMedia;}""",
        """    explicit Bench(Mode m):mode(m),event(media_events(m)) {
        for(unsigned j=0;j<jobs.size();++j){jobs[j].index=j;jobs[j].source=source_for(m,j);}
        jobs[0].failed=m==UpperMedia;
    }""")
    one('else if(flag=="--corrected-first-b-read")mode=CorrectedFirst;',
        'else if(flag=="--upper-b-audit-mismatch")mode=AuditMismatch;')
    one('"unknown P106 mode "', '"unknown P112 mode "')
    one(f'"FAIL {OLD} "', f'"FAIL {NEW} "')

    inverse = text
    for before, after in reversed(edits):
        require(after and inverse.count(after) == 1, f"non-unique inverse site: {after[:180]!r}")
        inverse = inverse.replace(after, before, 1)
    require(inverse.encode("utf-8") == raw, "C++ projection is not byte-reversible")
    driver = text.encode("utf-8")
    return driver, {
        "old_driver_sha256": OLD_SHA,
        "driver_sha256": sha256(driver).hexdigest(),
        "inverse": True,
        "replacement_sites": len(edits),
    }


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("old_driver", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    driver, result = project(args.old_driver.read_bytes())
    if args.check:
        require(args.output.read_bytes() == driver, "projected P112 C++ changed")
    else:
        with args.output.open("xb") as stream:
            stream.write(driver)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
