#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Add mixed-host transport witnesses to the exact P106 stock workload.

The original firmware, stock board model, decoder, snapshot and retirement
ledgers remain within the same test. Only the mixed host and its separately
identified scalar read are projected here; no replacement media/core model.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

OLD = "dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile"
NEW = "dxa_v2_rv64_guarded_role_pair_rs_resident_mixed_buffered_snappy_tile"
PARENT_SHA256 = "45059e1bd29c52ecd247b9eaf4dca30828b7ae79a324447fc792285cb6ca4d75"


class Projection:
    """Reject ambiguous anchors and prove that every original byte is recoverable."""

    def __init__(self, raw: bytes):
        if sha256(raw).hexdigest() != PARENT_SHA256:
            raise ValueError("P109 needs the exact generated P106 C++ fixture")
        self.original = raw
        self.source = raw.decode("utf-8")
        self.edits: list[tuple[str, str, int]] = []

    def change(self, before: str, after: str, expected: int = 1) -> None:
        if not before or not after or before == after or self.source.count(before) != expected:
            raise ValueError("nonexact projection site: " + repr(before[:100]))
        self.source = self.source.replace(before, after)
        self.edits.append((before, after, expected))

    def finish(self) -> bytes:
        reverse = self.source
        for before, after, number in reversed(self.edits):
            if reverse.count(after) != number:
                raise ValueError("nonexact inverse site: " + repr(after[:100]))
            reverse = reverse.replace(after, before)
        if reverse.encode("utf-8") != self.original:
            raise ValueError("parent disagrees after exact inverse projection")
        if OLD in self.source or re.search(r"\bd\.s64_\w+|\bidle_peer_addr\b", self.source):
            raise ValueError("retained old top or disconnected scalar stimulus")
        return self.source.encode("utf-8")


MIXED_HOST = r"""    // Independent ledger of the original public edge and the observed private
    // profile edge. A numeric ID can be reused only after its real prior B.
    void mixed_host_edges() {
        const bool scalar_owner=denied_aw==1&&!denied_b;
        const bool audit_owner=audit_ar==1&&!audit_r;
        const unsigned aw=d.host_awvalid&d.host_awready;
        const unsigned w=d.host_wvalid&d.host_wready;
        const unsigned ar=d.host_arvalid&d.host_arready;
        const bool public_aw=d.s_awvalid&&d.s_awready;
        const bool public_w=d.s_wvalid&&d.s_wready;
        const bool public_ar=d.s_arvalid&&d.s_arready;
        const unsigned wp=scalar_owner?scalar_profile:bulk_profile;
        need(bool(d.host_write_owned)==(scalar_owner||aw_live.has_value())
             &&bool(d.host_write_profile)==scalar_owner
             &&d.host_read_owned==(audit_owner?4u:0u)
             &&aw==(public_aw?(d.s_awsize==3?scalar_profile:bulk_profile):0u)
             &&w==(public_w?wp:0u)&&ar==(public_ar?scalar_profile:0u)
             &&(d.host_awvalid==0||(d.s_awvalid&&d.host_awvalid==(d.s_awsize==3?scalar_profile:bulk_profile)))
             &&(d.host_wvalid==0||(d.s_wvalid&&(scalar_owner||aw_live)&&d.host_wvalid==wp))
             &&(d.host_arvalid==0||(d.s_arvalid&&d.host_arvalid==scalar_profile&&d.s_arsize==3))
             &&d.host_bvalid==(d.s_bvalid?wp:0u)&&d.host_bready==(d.s_bvalid&&d.s_bready?wp:0u)
             &&d.host_rvalid==(d.s_rvalid?scalar_profile:0u)
             &&d.host_rready==(d.s_rvalid&&d.s_rready?scalar_profile:0u)
             &&bool(d.scalar_aw_take)==bit(aw,1)&&bool(d.scalar_w_take)==bit(w,1)
             &&bool(d.scalar_ar_take)==bit(ar,1)
             &&bool(d.scalar_aw_offer)==bit(d.host_awvalid,1)
             &&bool(d.scalar_w_offer)==bit(d.host_wvalid,1)
             &&bool(d.scalar_ar_offer)==bit(d.host_arvalid,1),
             "mixed public/private profile edge, owner, or full host ready/valid direction diverged");
        if(deny_in_progress)
            need(!aw_live&&!aw_offer&&d.fill_lease_active==3&&!d.bulk_aw_active&&!d.bulk_aw_window
                 &&!d.fill_source_prepared&&!d.fill_source_b_paid&&!d.fill_source_write_paid_mask
                 &&!d.fill_source_paid_prefix_bytes&&!d.lease_permit_source_fill&&!d.lease_permit_source_beat
                 &&!d.slot_aw_fire&&!d.slot_w_fire&&!d.slot_b_fire&&!d.slot_guard_req_fire&&!d.slot_guard_rsp_fire
                 &&!d.lease_fill_req_fire&&!d.lease_fill_rsp_fire&&!d.exchange_fill_capture
                 &&!d.bridge_req_valid&&!d.bridge_rsp_valid&&!d.lane_native_req_valid&&!d.lane_native_rsp_valid
                 &&!active&&!d.scope_valid&&!d.route_joint_fire&&!d.boot_start&&!d.loan_valid
                 &&!phy_reads&&!phy_writes&&!native_retire&&backing==initial_code,
                 "protected SIZE3 denial spent real bulk, stock or native transport credit");
        if(aw==scalar_profile) {
            need(deny_in_progress&&!scalar_owner&&!denied_aw&&!denied_w&&!denied_b
                 &&!w&&d.s_awaddr==physical[BSrc0]&&d.s_awid==fill_id&&d.s_awsize==3
                 &&d.s_awlen==0&&d.s_awburst==1&&!d.s_awlock,
                 "wrong public scalar AW, full ID, or original protected low-beat address");
            ++denied_aw;
        } else if(aw==bulk_profile)
            need(denied_b==1&&!deny_in_progress&&!scalar_owner,
                 "a bulk AW took the same numeric ID before real scalar B payment");
        if(w==scalar_profile) {
            need(deny_in_progress&&scalar_owner&&!denied_w&&d.s_wlast&&
                 d.s_wstrb==deny_strobe&&unpack<64>(d.s_wdata)==deny_data(),
                 "wrong original lane-zero masked W for the scalar denial");
            ++denied_w;
        }
        if(denied_b_hold&&!denied_b)
            need(d.s_bvalid&&scalar_owner,"held private scalar denial withdrew its public B");
        if(d.s_bvalid&&scalar_owner) {
            need(deny_in_progress&&denied_w==1&&denied_capture==1&&denied_terminal==1
                 &&d.s_bid==fill_id&&d.s_bresp==slverr
                 &&field(d.host_bid,8,1)==fill_id&&field(d.host_bresp,2,1)==slverr,
                 "local protected denial did not return the real held scalar B/SLVERR and full AWID");
            if(d.s_bready)++denied_b;
            else ++denied_b_hold;
        }
        if(audit_in_progress) {
            need(aw_live==1u&&d.bulk_aw_active&&d.bulk_aw_window==2&&!scalar_owner
                 &&d.s_bvalid&&d.host_bvalid==bulk_profile&&!d.s_bready&&!d.host_bready
                 &&d.s_bid==fill_id&&d.s_bresp==okay&&held_b&&*held_b==BHead{fill_id,okay}
                 &&upload[1].w==2&&upload[1].guard_rsp==2&&upload[1].writer_rsp==2&&!upload[1].b
                 &&debt[fill_event(1,0)].phy&&debt[fill_event(1,1)].phy
                 &&backing[BSrc1]==uploaded_code[BSrc1]
                 &&d.fill_source_write_paid_mask==15&&field(d.fill_source_paid_prefix_bytes,8,1)==128
                 &&d.fill_source_b_paid==1&&d.fill_source_prepared==1&&d.fill_lease_active==3
                 &&!active&&!d.scope_valid&&!d.route_joint_fire&&!d.boot_start&&!d.loan_valid
                 &&!d.submit_ready&&!d.snapshot_scope_active&&!d.snapshot_valid_mask,
                 "upper-B scalar audit advanced its held original B, prepared stock, or reused the snapshot lease");
            ++audit_b_hold;
        }
        if(ar==scalar_profile) {
            need(audit_in_progress&&!audit_owner&&!audit_ar&&!audit_r&&d.s_araddr==audit_addr
                 &&d.s_arid==fill_id&&d.s_arlen==0&&d.s_arsize==3&&d.s_arburst==1&&!d.s_arlock,
                 "scalar audit did not accept the one original narrow AR with the same full numeric ID");
            ++audit_ar;
        }
        if(audit_r_hold&&!audit_r)
            need(d.s_rvalid&&audit_owner,"held private scalar read disappeared before public R acceptance");
        if(d.s_rvalid) {
            const auto& q=debt[AuditRead];
            need(audit_in_progress&&audit_owner&&q.phy&&q.native&&q.returned&&q.upstream
                 &&d.s_rid==fill_id&&d.s_rresp==okay&&d.s_rlast
                 &&field(d.host_rid,8,1)==fill_id&&field(d.host_rresp,2,1)==okay
                 &&d.host_rlast==scalar_profile&&unpack<64>(d.s_rdata)==audit_reply(),
                 "real scalar R changed its full RID, LAST, lane-one word or zero unaddressed bytes");
            if(d.s_rready)++audit_r;
            else ++audit_r_hold;
        }
        need(!d.pair_ar_take&&!d.reader_ar_take&&!d.reader_r_take,
             "the mixed fixture released a bulk read instead of its single selected scalar");
    }
    void scalar_filter_edges() {
        if(bit(d.exchange_req_valid,1)) {
            const unsigned tag=d.exchange_req_tag[1];
            need(!d.scalar_guard_owed&&(deny_in_progress!=audit_in_progress),
                 "unexpected or unowned scalar prefilter request");
            if(deny_in_progress) {
                need(denied_w==1&&!denied_offer_tag&&d.exchange_req_op[1]==write
                     &&d.exchange_req_beat[1]==(physical[BSrc0]>>6)
                     &&d.exchange_req_strobe[1]==deny_strobe
                     &&unpack<64>(d.exchange_req_data[1])==deny_data(),
                     "scalar narrow WRITE never reached its actual protected filter tuple");
                if(bit(d.exchange_req_fire,1))denied_offer_tag=tag;
            } else {
                auto& q=debt[AuditRead];
                need(audit_ar==1&&!q.tag&&d.exchange_req_op[1]==read&&
                     d.exchange_req_beat[1]==(audit_addr>>6)&&!d.exchange_req_strobe[1]
                     &&unpack<64>(d.exchange_req_data[1])==Beat{},
                     "scalar audit req did not present the real originating c3 guarded READ tuple");
                if(bit(d.exchange_req_fire,1))q.tag=tag;
            }
        }
        need(!d.bulk_filter_deny_capture&&d.scalar_filter_deny_capture==field(d.exchange_deny_capture,2,1)
             &&(d.exchange_deny_capture==0||d.exchange_deny_capture==8)
             &&d.exchange_fill_capture==d.bulk_filter_fill_capture,
             "the actual local deny was not isolated to the second scalar exchange stage");
        if(d.exchange_deny_capture) {
            need(deny_in_progress&&denied_offer_tag&&!denied_capture&&denied_w==1
                 &&d.exchange_stage_beat[1][1]==(physical[BSrc0]>>6)
                 &&d.exchange_stage_tag[1][1]==*denied_offer_tag
                 &&d.exchange_stage_strobe[1][1]==deny_strobe&&!d.bridge_req_valid&&!d.bridge_rsp_valid,
                 "stage-1 exact protected denial was missing, misidentified, or forwarded physically");
            ++denied_capture;
        }
    }
    void scalar_terminals() {
        const bool take=bit(d.exchange_rsp_fire,1);
        need(bool(d.scalar_guard_terminal)==take
             &&bit(d.bridge_rsp_fire,scalar_client)==(audit_in_progress&&take)
             &&!d.scalar_guard_read_corrected_pulse&&!d.scalar_guard_write_corrected_pulse,
             "scalar private terminal did not match its actual local/physical route");
        if(!bit(d.exchange_rsp_valid,1))return;
        need(d.scalar_guard_owed&&(deny_in_progress!=audit_in_progress)
             &&!bit(d.exchange_rsp_corrected,1),"scalar reply lacks exact original private debt");
        if(deny_in_progress) {
            need(denied_offer_tag&&denied_capture==1&&!denied_terminal&&d.exchange_rsp_op[1]==write
                 &&d.exchange_rsp_tag[1]==*denied_offer_tag&&bit(d.exchange_rsp_error,1)
                 &&unpack<64>(d.exchange_rsp_data[1])==Beat{}&&!bit(d.bridge_rsp_valid,scalar_client),
                 "private scalar WRITE denial was not the exact zero-data local error");
            if(take)++denied_terminal;
        } else {
            auto& q=debt[AuditRead];
            need(q.tag&&q.phy&&q.native&&q.returned&&!q.upstream&&d.exchange_rsp_op[1]==read
                 &&d.exchange_rsp_tag[1]==*q.tag&&!bit(d.exchange_rsp_error,1)
                 &&unpack<64>(d.exchange_rsp_data[1])==fill_data[BSrc1],
                 "audit private scalar response did not carry its real full clean paid upper B beat");
            if(take)q.upstream=true;
        }
    }
"""


MIXED_STIMULUS = r"""    void prove_local_scalar_deny() {
        phase="protect B lower beat: actual narrow masked WRITE denied before any bulk AW";
        deny_in_progress=true;
        d.s_awaddr=physical[BSrc0];d.s_awid=fill_id;d.s_awlen=0;d.s_awsize=3;d.s_awvalid=1;
        until([&]{return denied_aw==1;},"mounted scalar AW never acquired the actual private owner");
        d.s_wvalid=1;d.s_wlast=1;d.s_wstrb=deny_strobe;pack(d.s_wdata,deny_data());
        until([&]{return d.s_bvalid;},"no actual scalar B/SLVERR after local stage-1 protected deny");
        step(hold);
        need(denied_w==1&&denied_capture==1&&denied_terminal==1&&denied_b_hold==hold
             &&!denied_b&&d.host_write_owned&&d.host_write_profile&&d.host_bvalid==scalar_profile,
             "the real scalar B error was not held with its older exclusive write owner");
        d.s_bready=1;tick();d.s_bready=0;deny_in_progress=false;
        need(denied_b==1&&!d.host_write_owned&&!d.s_bvalid&&!d.host_bvalid
             &&d.exchange_filter_idle==15&&!d.bulk_aw_active&&!d.fill_source_b_paid
             &&!d.scope_valid&&backing==initial_code,
             "same-ID bulk window did not begin strictly after its real scalar B or deny modified media");
    }
    void prove_upper_b_scalar_audit() {
        phase="hold real upper-B audit PHY READ while separately paid original bulk B is withheld";
        const unsigned l=stripe(BSrc1);
        need(l==3&&local(BSrc1)==0x30&&aw_live==1u&&held_b&&!d.s_bready
             &&d.s_bvalid&&upload[1].guard_rsp==2&&!upload[1].b&&!audit_in_progress&&!d.s_arvalid,
             "upper B audit did not begin after both true WRs and held original bulk B");
        audit_in_progress=true;
        d.s_araddr=audit_addr;d.s_arid=fill_id;d.s_arlen=0;d.s_arsize=3;d.s_arvalid=1;
        until([&]{return has_phy(AuditRead);},"no real lane-3 PHY READ owned by the scalar audit");
        const auto token=*live[l]->token;
        for(unsigned n=0;n<hold;++n) {
            const auto& q=debt[AuditRead];
            need(audit_ar==1&&audit_phy_reads==1&&has_phy(AuditRead)&&live[l]->token==token
                 &&d.host_read_owned==4&&q.tag&&q.forwarded&&q.guard&&!q.phy&&!q.native
                 &&!q.returned&&!q.upstream&&!bit(d.phy_cpl_valid,l)&&!d.s_rvalid
                 &&!d.scalar_guard_terminal&&!d.snapshot_demand_fire&&!d.snapshot_fill_fire,
                 "held actual upper-B audit PHY token fabricated scalar result or snapshot authority");
            ++audit_phy_hold;tick();
        }
        phase="hold original narrow lane-one R alongside still-unpaid separate bulk B";
        allow_audit_return=true;
        until([&]{return d.s_rvalid;},"real matched clean scalar audit PHY READ did not return its original R");
        step(hold);
        need(audit_r_hold==hold&&!audit_r&&d.host_read_owned==4&&d.host_write_owned
             &&!d.host_write_profile&&d.host_bvalid==bulk_profile&&d.host_rvalid==scalar_profile,
             "independent scalar R was not retained alongside always held original bulk B");
        d.s_rready=1;tick();d.s_rready=0;audit_in_progress=false;
        need(audit_r==1&&audit_b_hold>=2*hold+1&&d.host_read_owned==0&&!d.s_rvalid
             &&d.s_bvalid&&d.host_bvalid==bulk_profile&&held_b&&aw_live==1u&&!upload[1].b
             &&d.fill_source_b_paid==1&&d.fill_source_prepared==1&&!d.scope_valid,
             "actual scalar R payment incorrectly paid older B or prepared B stock");
    }
"""


def render(raw: bytes) -> tuple[bytes, int]:
    p = Projection(raw)
    edit = p.change
    edit(OLD, NEW, 4)
    edit("unknown P106 mode ", "unknown P109 mode ")
    edit(
        "constexpr Quad idle_peer_addr=0x3140;",
        """constexpr unsigned scalar_client=3, bulk_profile=1, scalar_profile=2, slverr=2;
constexpr Quad audit_addr=0x30c8, audit_word=0x74aecbe4013d5077ULL, deny_strobe=0x55;
Beat deny_data() {return pattern(0xb7);}""",
    )
    edit(
        "constexpr unsigned fills=4, stock_steps=4+reads.size();\nenum Event : unsigned {Events=fills+2*stock_steps};",
        """constexpr unsigned fills=4, first_stock_event=fills+1, stock_steps=4+reads.size();
enum Event : unsigned {AuditRead=fills, Events=first_stock_event+2*stock_steps};""",
    )
    edit("return Event(fills+j*stock_steps+step);", "return Event(first_stock_event+j*stock_steps+step);")
    edit("return (unsigned(x)-fills)/stock_steps;", "return (unsigned(x)-first_stock_event)/stock_steps;")
    edit("return (unsigned(x)-fills)%stock_steps;", "return (unsigned(x)-first_stock_event)%stock_steps;")
    edit("return !fill_write(x)&&stock_step(x)>=4;", "return x>=first_stock_event&&stock_step(x)>=4;")
    edit("    for(unsigned j=0;j<2;++j) {\n        const unsigned s=source_slot(j);",
         "    out[AuditRead]={BSrc1,scalar_client,false};\n    for(unsigned j=0;j<2;++j) {\n        const unsigned s=source_slot(j);")
    edit("    unsigned format_count=0,old_cold_w=0,contender_hold=0;",
         """    unsigned format_count=0,old_cold_w=0,contender_hold=0;
    bool deny_in_progress=false,audit_in_progress=false,allow_audit_return=false;
    std::optional<unsigned> denied_offer_tag;
    unsigned denied_aw=0,denied_w=0,denied_capture=0,denied_terminal=0,denied_b=0,denied_b_hold=0;
    unsigned audit_ar=0,audit_phy_reads=0,audit_phy_hold=0,audit_r=0,audit_r_hold=0,audit_b_hold=0;""")
    edit("return mode!=Wrong&&(successful(mode)||fill_write(x)||",
         "return mode!=Wrong&&(fill_write(x)||x==AuditRead||successful(mode)||")
    edit("    void seed() {",
         """    Beat audit_reply() const {
        Beat data{};
        const unsigned byte_lane=unsigned(audit_addr&63);
        std::copy_n(fill_data[BSrc1].begin()+byte_lane,8,data.begin()+byte_lane);
        return data;
    }
    void seed() {""")
    edit("        for(unsigned k=0;k<Events;++k) {\n            const auto x=Event(k);\n            if(!wanted_physical(x))continue;",
         """        static_assert((audit_addr>>6)==(physical[BSrc1]>>6)&&(audit_addr&63)==8);
        need(le(fill_data[BSrc1],8,8)==audit_word,"independent uploaded B bytes do not contain the known narrow audit word");
        for(unsigned k=0;k<Events;++k) {
            const auto x=Event(k);
            if(!wanted_physical(x))continue;""")
    edit("mode==Good?std::array<unsigned,lanes>{4,4,4,4}:", "mode==Good?std::array<unsigned,lanes>{4,4,4,5}:")
    edit("mode==UpperMedia?std::array<unsigned,lanes>{3,3,2,2}:", "mode==UpperMedia?std::array<unsigned,lanes>{3,3,2,3}:")
    edit("mode==CorrectedFirst?std::array<unsigned,lanes>{4,4,5,4}:", "mode==CorrectedFirst?std::array<unsigned,lanes>{4,4,5,5}:")
    edit("""            if(fill_write(x)) {
                if(!release_fill[fill_slot(x)][fill_index(x)])continue;
            } else {
                const auto& j=jobs[media_job(x)];""",
         """            if(fill_write(x)) {
                if(!release_fill[fill_slot(x)][fill_index(x)])continue;
            } else if(x==AuditRead) {
                if(!allow_audit_return)continue;
            } else {
                const auto& j=jobs[media_job(x)];""")
    edit("""                        ++phy_reads;
                        if(payload_read(x)) ++jobs[media_job(x)].payload_phy_reads;""",
         """                        ++phy_reads;
                        if(x==AuditRead) {
                            need(audit_in_progress&&audit_ar==1&&!audit_r&&!audit_phy_reads
                                 &&m.client==scalar_client&&l==3&&m.image==BSrc1
                                 &&backing[BSrc1]==uploaded_code[BSrc1]&&d.host_read_owned==4
                                 &&aw_live==1u&&d.host_bvalid==bulk_profile&&!d.host_bready,
                                 "actual c3 lane-3 audit command lost its own narrow read and held bulk B");
                            ++audit_phy_reads;
                        }
                        if(payload_read(x)) ++jobs[media_job(x)].payload_phy_reads;""")
    edit("""                    need(!m.wr&&x==payload_event(0,first_upper)&&l==3&&backing[BSrc1]==uploaded_code[BSrc1],
                         "upper fault did not pay one actual READ with unchanged clean uploaded data");""",
         """                    need(!m.wr&&x==payload_event(0,first_upper)&&m.client==payload_client
                         &&l==3&&backing[BSrc1]==uploaded_code[BSrc1]&&audit_r==1&&debt[AuditRead].upstream
                         &&!audit_in_progress&&!media_failed(AuditRead),
                         "upper fault did not pay the later distinct c6 READ with unchanged earlier c3-audited data");""")
    edit("""                need(c==writer||c>=first_stock,
                     "unrequested AXI peer or scalar traffic touched a resident image");""",
         """                need(c==writer||c>=first_stock||(c==scalar_client&&audit_in_progress&&audit_ar==1),
                     "unrequested AXI peer or unapproved scalar traffic touched a resident image");""")
    edit("""    void host_edges() {
        const bool aw=d.s_awvalid&&d.s_awready,w=d.s_wvalid&&d.s_wready,b=d.s_bvalid&&d.s_bready;
        need(bool(d.writer_aw_offer)==bool(d.media_open&&d.s_awvalid)&&
             bool(d.writer_w_offer)==bool(d.media_open&&d.s_wvalid)&&""",
         MIXED_HOST + """    void host_edges() {
        mixed_host_edges();
        scalar_filter_edges();
        const bool aw=bit(d.host_awvalid&d.host_awready,0),w=bit(d.host_wvalid&d.host_wready,0);
        const bool b=bit(d.host_bvalid&d.host_bready,0);
        need(bool(d.writer_aw_offer)==bool(d.media_open&&bit(d.host_awvalid,0))&&
             bool(d.writer_w_offer)==bool(d.media_open&&bit(d.host_wvalid,0))&&""")
    edit("""        need(!d.pair_ar_take&&!d.scalar_ar_take&&!d.scalar_aw_take&&!d.scalar_w_take&&
             !d.s_rvalid&&!d.s64_rvalid&&!d.s64_bvalid&&!bit(d.exchange_req_valid|d.exchange_rsp_valid,1),
             "unexpected host AR or scalar media traffic read an unselected reservation");
        for(unsigned s=0;s<2;++s) {""",
         """        // C0 retains the original P106 ledger, using only dispatched bulk handshakes.
        for(unsigned s=0;s<2;++s) {""")
    edit("""        need(!d.exchange_deny_capture&&!d.bulk_filter_deny_capture&&!d.scalar_filter_deny_capture&&
             d.exchange_fill_capture==d.bulk_filter_fill_capture,"an actual protected upload was denied or scalar captured credit");
        if(d.bulk_filter_fill_capture) {""",
         """        if(d.bulk_filter_fill_capture) {  // The scalar denial/response is counted separately.""")
    edit("""        if(held_b)need(d.s_bvalid,"held original BVALID was withdrawn");
        if(d.s_bvalid) {
            need(aw_live.has_value(),"original B lacked its actual serial AW owner");
            const auto s=*aw_live;
            auto& u=upload[s];
            const BHead h{d.s_bid,d.s_bresp};""",
         """        if(held_b)need(bit(d.host_bvalid,0)&&d.s_bvalid,"held original private bulk BVALID was withdrawn");
        if(bit(d.host_bvalid,0)) {
            need(aw_live.has_value()&&d.s_bvalid,"private bulk B lacked its actual serial AW owner or public result");
            const auto s=*aw_live;
            auto& u=upload[s];
            const BHead h{field(d.host_bid,8,0),field(d.host_bresp,2,0)};
            need(h==BHead{d.s_bid,d.s_bresp},"real bulk B lost its original full public ID/status");""")
    edit("            if(d.s_bready){++u.b;held_b.reset();aw_live.reset();}",
         "            if(b){++u.b;held_b.reset();aw_live.reset();}")
    edit("    void frontend_terminals() {\n        const bool req=bit(d.bridge_req_fire,0),rsp=bit(d.bridge_rsp_fire,0);",
         "    void frontend_terminals() {\n        scalar_terminals();\n        const bool req=bit(d.bridge_req_fire,0),rsp=bit(d.bridge_rsp_fire,0);")


    edit("""        need(!d.s_awready&&!d.s_wready&&!d.s_arready&&!d.s_bvalid&&!d.s_rvalid&&
             !d.s64_awready&&!d.s64_wready&&!d.s64_arready&&!d.s64_bvalid&&!d.s64_rvalid&&
             !d.writer_aw_take&&!d.writer_w_take&&!d.scalar_w_take&&!d.scalar_w_buffer_valid&&!d.scalar_ar_take&&""",
         """        need(!d.s_awready&&!d.s_wready&&!d.s_arready&&!d.s_bvalid&&!d.s_rvalid&&
             !d.host_awvalid&&!d.host_wvalid&&!d.host_arvalid&&!d.host_bvalid&&!d.host_rvalid&&
             !d.host_bready&&!d.host_rready&&!d.host_write_owned&&!d.host_write_profile&&!d.host_read_owned&&
             !d.writer_aw_take&&!d.writer_w_take&&!d.scalar_aw_take&&!d.scalar_w_take&&!d.scalar_w_buffer_valid&&!d.scalar_ar_take&&""")
    edit("        if(d.s64_wvalid&&!d.s64_awvalid)++old_cold_w;",
         """        if(d.s_wvalid) {
            need(mode==Wrong&&!d.s_wlast&&d.s_wstrb==~Quad(0)&&unpack<64>(d.s_wdata)==fill_data[ASrc0],
                 "one immutable public cold W changed before any accepted AW or format");
            if(!d.s_awvalid)++old_cold_w;
        }""")
    edit("                 !d.scalar_protocol_fault&&!d.fill_protocol_fault&&!d.exchange_filter_protocol_fault&&",
         """                 !d.host_dispatch_protocol_fault&&!d.scalar_protocol_fault&&!d.fill_protocol_fault&&
                 !d.exchange_filter_protocol_fault&&""")
    edit("        const bool clear_aw=d.writer_aw_take,clear_w=d.writer_w_take,clear_ar=d.pair_ar_take,clear_sa=d.scalar_ar_take;",
         """        const bool clear_aw=d.s_awvalid&&d.s_awready,clear_w=d.s_wvalid&&d.s_wready;
        const bool clear_ar=d.s_arvalid&&d.s_arready;""")
    edit("        if(clear_ar)d.s_arvalid=0;\n        if(clear_sa)d.s64_arvalid=0;\n        settle();",
         "        if(clear_ar)d.s_arvalid=0;\n        settle();")
    edit("""        d.s64_awvalid=d.s64_wvalid=d.s64_bready=d.s64_arvalid=d.s64_rready=0;
        d.s64_awaddr=d.s64_araddr=0;d.s64_awid=d.s64_arid=d.s64_awlen=d.s64_arlen=0;
        d.s64_awsize=d.s64_arsize=3;d.s64_awburst=d.s64_arburst=1;d.s64_awlock=d.s64_arlock=0;
        d.s64_wlast=0;d.s64_wstrb=0;pack(d.s64_wdata,Beat{});
        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;""",
         """        d.foreground_busy_hint=d.span_run_valid=d.span_rsp_ready=0;""")
    edit("        aw_offer=s;d.s_awvalid=1;d.s_awaddr=source_bases[s];d.s_awid=fill_id;d.s_awlen=1;",
         "        aw_offer=s;d.s_awvalid=1;d.s_awaddr=source_bases[s];d.s_awid=fill_id;d.s_awlen=1;d.s_awsize=6;")
    edit("    void fill_both() {", MIXED_STIMULUS + "    void fill_both() {")
    edit("""        until([&]{return upload[0].arms==1&&upload[1].arms==1;},"both actual source-epoch arms never accepted");
        full_aw(0);fill_writes(0);""",
         """        until([&]{return upload[0].arms==1&&upload[1].arms==1;},"both actual source-epoch arms never accepted");
        prove_local_scalar_deny();
        full_aw(0);fill_writes(0);""")
    edit("        fill_writes(1);step(9);pay_upload(1);",
         """        fill_writes(1);step(9);
        prove_upper_b_scalar_audit();
        pay_upload(1);""")
    edit("        const unsigned physical_reads=good?(mode==CorrectedFirst?9u:8u):4u;",
         "        const unsigned physical_reads=good?(mode==CorrectedFirst?10u:9u):5u;")
    edit("""        need(!aw_offer&&!aw_live&&!held_b&&!held_loan&&d.exchange_filter_idle==15&&
             guard_transfers==guard_returns""",
         """        need(!deny_in_progress&&!audit_in_progress&&denied_offer_tag
             &&denied_aw==1&&denied_w==1&&denied_capture==1&&denied_terminal==1&&denied_b==1&&denied_b_hold==hold
             &&audit_ar==1&&audit_phy_reads==1&&audit_phy_hold==hold&&audit_r==1&&audit_r_hold==hold
             &&audit_b_hold>=2*hold+1&&debt[AuditRead].upstream&&!d.host_read_owned&&!d.host_write_owned
             &&!d.host_bvalid&&!d.host_rvalid,
             "mixed local denial or independent paid scalar upper-B audit did not retire exactly once");
        need(!aw_offer&&!aw_live&&!held_b&&!held_loan&&d.exchange_filter_idle==15&&
             guard_transfers==guard_returns""")
    edit('                 <<" native_returns="<<native_retire<<" guard_admits="<<guard_admits<<" cold_early_w="<<old_cold_w',
         '''                 <<" native_returns="<<native_retire<<" guard_admits="<<guard_admits<<" cold_early_w="<<old_cold_w
                 <<" scalar_aw="<<denied_aw<<" scalar_w="<<denied_w<<" scalar_deny="<<denied_capture
                 <<" scalar_deny_terminal="<<denied_terminal<<" scalar_b="<<denied_b<<" scalar_b_hold="<<denied_b_hold
                 <<" audit_ar="<<audit_ar<<" audit_phy_reads="<<audit_phy_reads<<" audit_phy_hold="<<audit_phy_hold
                 <<" audit_r="<<audit_r<<" audit_r_hold="<<audit_r_hold<<" audit_while_bulk_b_held="<<audit_b_hold''')
    edit("""        d.s64_wvalid=1;d.s64_wlast=1;d.s64_wstrb=0xff00;pack(d.s64_wdata,fill_data[ASrc0]);
        step(4);
        need(old_cold_w==4&&!d.scalar_w_buffer_valid,"early cold scalar W captured without AW or format");
        arm_pair();active=&jobs[0];stock_offer(jobs[0]);full_aw(0);full_w(0,0);
        d.s_arvalid=1;d.s_araddr=idle_peer_addr;d.s_arid=0xb1;
        d.s_bready=d.s_rready=d.s64_bready=d.s64_rready=d.raw_ready=1;""",
         """        full_w(0,0); // One original public W. It stays unchanged through every cold offer.
        step(4);
        need(old_cold_w==4&&!d.host_write_owned&&!d.scalar_w_buffer_valid,
             "early cold shared W advanced without any accepted AW or format");
        arm_pair();active=&jobs[0];stock_offer(jobs[0]);full_aw(0);
        d.s_arvalid=1;d.s_araddr=audit_addr;d.s_arid=fill_id;d.s_arsize=3;
        d.s_bready=d.s_rready=d.raw_ready=1;""")
    edit("""             d.fill_arm_valid==3&&d.submit_valid&&d.s_awvalid&&d.s_wvalid&&d.s_arvalid&&d.s64_wvalid&&
             d.media_format_valid""",
         """             d.fill_arm_valid==3&&d.submit_valid&&d.s_awvalid&&d.s_wvalid&&d.s_arvalid&&
             old_cold_w==4&&!denied_capture&&!denied_b&&!audit_ar&&!audit_phy_reads&&!audit_r&&
             !d.host_bvalid&&!d.host_rvalid&&!d.host_awvalid&&!d.host_wvalid&&!d.host_arvalid&&
             d.media_format_valid""")
    return p.finish(), len(p.edits)


def main() -> None:
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("source", type=Path, help="exact generated P106 C++ fixture")
    parser.add_argument("output", type=Path, help="new P109 .cpp path, never overwritten")
    parser.add_argument("--check", action="store_true", help="verify the existing output byte-for-byte")
    args = parser.parse_args()
    result, replacements = render(args.source.read_bytes())
    if args.check:
        if args.output.read_bytes() != result:
            raise ValueError("existing P109 C++ fixture is not the exact projection")
    else:
        with args.output.open("xb") as output:
            output.write(result)
    print(json.dumps({"driver": sha256(result).hexdigest(), "inverse": True,
                      "old": PARENT_SHA256, "replacement_sites": replacements}, sort_keys=True))


if __name__ == "__main__":
    main()
