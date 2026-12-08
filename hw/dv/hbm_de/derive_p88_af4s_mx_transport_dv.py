#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive two genuine MX media-failure cuts from the byte-exact P87 board driver."""

import argparse
import hashlib
from pathlib import Path

P87_CPP = "tb_dxa_v2_af4s_stock_pair_b_load.cpp"
P87_SHA256 = "7d8a48f546b572c08fd19e7cbef6fc385edb0121f39964aa6718933197eebe4a"
P87_BYTES = 79214
CPP_NAME = "tb_dxa_v2_af4s_stock_pair_b_load_mx_transport.cpp"
CPP_SHA256 = "fdc86b34971f905c1bf1cc89e953b3dfcb9c19055006d7e17248ba19847a69cc"
CPP_BYTES = 97909

# This only changes the C++ scoreboard and board/PHY stimulus. Use the frozen
# P87 SV top and its actual 178 opened HDL/tool input closure. No additional
# RTL probe or response source may be substituted.
#
# Exact old/new sections make the transformation independently reviewable.
# Keep the no-argument positive run and its native output byte-identical.
EDITS = (
    ("source scope header",
     r"""// clients. The scoreboard replaces no handshake or native outcome.
#include""",
     r"""// clients. The scoreboard replaces no handshake or native outcome.
// P88 optionally pays one genuine MX READ or WRITE CAS with a modeled
// media error. Both runs leave the frozen P87 stock service unmodified.
#include"""),
    ("test mode and stable MX geometry",
     r"""enum Client : unsigned { FrameRead, BPut, RawPut, RawRead, MXPut, DescPut, DescRead, TensorRead };
constexpr Word epoch""",
     r"""enum Client : unsigned { FrameRead, BPut, RawPut, RawRead, MXPut, DescPut, DescRead, TensorRead };
enum class MxCut { None, Write, RmwRead };
constexpr unsigned mx_beat=mx_base/64,mx_lane=mx_beat&1;
constexpr unsigned metadata_error=13,prep_fail=2;
constexpr Word epoch"""),
    ("existing guard flight error credit",
     r"""    bool merged_valid=false;
    Beat merged{},returned{};""",
     r"""    bool merged_valid=false,media_error=false;
    Beat merged{},returned{};"""),
    ("fault cut and physical/native identity",
     r"""class Bench {
    Vtb_dxa_v2_af4s_stock_pair_b_load_top d;
    Job job{};""",
     r"""class Bench {
    Vtb_dxa_v2_af4s_stock_pair_b_load_top d;
    const MxCut cut;
    struct CasWitness {
        unsigned op,row,bank,col,token;
        Code code;
        bool operator==(const CasWitness& x) const {
            return op==x.op&&row==x.row&&bank==x.bank&&col==x.col&&token==x.token&&code==x.code;
        }
    };
    struct AcceptedError {
        unsigned ordinal,native_tag,phy_token;
        bool write;
    };
    std::optional<AcceptedError> accepted_error;
    bool allow_mx_cas=false,allow_mx_error=false;
    std::array<unsigned,2> mx_cas_attempts{},phy_clean{};
    unsigned phy_errors=0,native_errors=0,guard_errors=0;
    unsigned phy_error_at=never,native_error_at=never,guard_error_at=never;
    unsigned mx_cmd_hold=0,mx_cpl_hold=0,successor_held=0,successor_parked=0;
    Job job{};"""),
    ("gate only actually offered matching physical CAS",
     r"""    void settle() {
        d.clk=0; drive_phy(); drive_i(0); drive_i(1); drive_d(0); drive_d(1); d.eval();
    }""",
     r"""    bool failing() const {return cut!=MxCut::None;}
    bool failed_write() const {return cut==MxCut::Write;}
    bool selected_phase(const Flight& f) const {
        return failing()&&f.client==MXPut&&f.beat==mx_beat&&f.tag==1u
            &&f.strobe==0xffffffffULL&&f.phase_write==failed_write();
    }
    bool selected_accepted_error(const Flight& f) const {
        return accepted_error&&selected_phase(f)&&f.native_active&&f.cas
            &&f.ordinal==accepted_error->ordinal&&f.native_tag==accepted_error->native_tag
            &&f.token==accepted_error->phy_token&&f.phase_write==accepted_error->write;
    }
    CasWitness mx_cas() const {
        return {d.phy_cmd_op[mx_lane],d.phy_cmd_row[mx_lane],d.phy_cmd_bank[mx_lane],
                d.phy_cmd_col[mx_lane],d.phy_cmd_token[mx_lane],unpack<72>(d.phy_cmd_wcode[mx_lane])};
    }
    bool mx_cas_offered() const {
        const auto& f=flights[MXPut];
        if(!f||!f->native_active||f->cas||!selected_phase(*f)||!bit(d.phy_cmd_valid,mx_lane))return false;
        const auto cas=mx_cas();
        return cas.op==(failed_write()?3u:2u)&&((cas.row*8+cas.bank)*64+cas.col)*2+mx_lane==f->beat;
    }
    void settle() {
        d.clk=0; drive_phy(); drive_i(0); drive_i(1); drive_d(0); drive_d(1); d.eval();
        // Only a genuinely observed currently offered MX CAS can lose board
        // READY. ACT/PRE/REF and the other physical lane remain untouched.
        if(failing()&&!allow_mx_cas&&mx_cas_offered()){
            d.phy_cmd_ready&=~(1u<<mx_lane);
            d.eval();
        }
    }"""),
    ("look up genuine accepted MX debt",
     r"""    void drive_phy() {
        d.phy_cmd_ready=3;""",
     r"""    Flight* owed_mx_error() {
        auto& f=flights[MXPut];
        if(f&&f->native_active&&f->cas&&!f->phy_paid&&selected_phase(*f))return &*f;
        return nullptr;
    }
    void drive_phy() {
        d.phy_cmd_ready=3;"""),
    ("one normal modeled PHY error",
     r"""                d.phy_cpl_valid|=1u<<lane;d.phy_cpl_token[lane]=f->token;
                if(!f->phase_write)code=encode(backing.at(f->beat));""",
     r"""                d.phy_cpl_valid|=1u<<lane;d.phy_cpl_token[lane]=f->token;
                if(allow_mx_error&&selected_accepted_error(*f))d.phy_cpl_error|=1u<<lane;
                if(!f->phase_write)code=encode(backing.at(f->beat));"""),
    ("bind error to exact accepted PHY token and clean-only backing writes",
     r"""            need(f&&f->due<=cycles&&!bit(d.phy_cpl_error,lane)
                 &&unpack<72>(d.phy_cpl_rcode[lane])==(f->phase_write?Code{}:encode(backing.at(f->beat))),
                 "actual channel/token response did not carry the paid addressed codeword or write ACK");
            if(f->phase_write){
                if(f->client==MXPut)
                    need(backing.at(f->beat)==initial_memory(f->beat)&&f->merged==final_mx_beat(),
                         "the true MX write terminal did not originate from the original high-half sentinel");
                backing.at(f->beat)=f->partial()?f->merged:f->client_data;
            }
            f->phy_paid=true;""",
     r"""            const bool error=bit(d.phy_cpl_error,lane);
            need(f&&f->due<=cycles&&error==(allow_mx_error&&selected_accepted_error(*f))
                 &&unpack<72>(d.phy_cpl_rcode[lane])==(f->phase_write?Code{}:encode(backing.at(f->beat))),
                 "actual channel/accepted token did not carry the exact addressed codeword, write ACK or requested media error");
            if(error){
                need(lane==mx_lane&&!phy_errors&&phy_error_at==never,
                     "the selected accepted MX physical error was paid more than once or by the wrong lane");
                ++phy_errors;phy_error_at=cycles;
            }else ++phy_clean[unsigned(f->phase_write)];
            if(f->phase_write){
                if(f->client==MXPut)
                    need(backing.at(f->beat)==initial_memory(f->beat)&&f->merged==final_mx_beat(),
                         "the true MX write terminal did not originate from the original high-half sentinel");
                if(!error)backing.at(f->beat)=f->partial()?f->merged:f->client_data;
            }
            f->phy_paid=true;f->media_error=error;"""),
    ("preserve native phase identity and zero error data",
     r"""            need(f&&f->phy_paid&&bool(d.native_rsp_write)==f->phase_write&&!d.native_rsp_error&&!d.native_rsp_corrected
                 &&unpack<64>(d.native_rsp_data)==(f->phase_write?Beat{}:backing.at(f->beat)),
                 "guard/controller terminal did not reflect the exact actually owed native transaction");
            if(d.native_rsp_ready){
                if(f->partial()&&!f->phase_write){""",
     r"""            need(f&&f->phy_paid&&bool(d.native_rsp_write)==f->phase_write
                 &&bool(d.native_rsp_error)==f->media_error&&!d.native_rsp_corrected
                 &&unpack<64>(d.native_rsp_data)==((f->phase_write||f->media_error)?Beat{}:backing.at(f->beat)),
                 "guard/controller terminal did not reflect the exact actually owed native transaction");
            if(d.native_rsp_ready){
                if(f->media_error){
                    need(selected_accepted_error(*f)&&phy_errors==1&&phy_error_at<cycles&&!native_errors,
                         "native MX error did not pay exactly the observed physical debt at the captured phase");
                    ++native_errors;native_error_at=cycles;
                    f->returned={};f->finished=true;
                }else if(f->partial()&&!f->phase_write){"""),
    ("original guard WRITE receipt with its typed error",
     r"""                need(p&&p->finished&&!p->native_active&&d.guard_rsp_tag[c]==p->tag
                     &&d.guard_rsp_op[c]==unsigned(p->write)&&!bit(d.guard_rsp_error,c)
                     &&!bit(d.guard_rsp_corrected,c)&&unpack<64>(d.guard_rsp_data[c])==p->returned,
                     "original guard terminal was not backed by all owed physical and native phases");
                if(bit(d.guard_rsp_fire,c)){p.reset();++guard_returns[c];}""",
     r"""                need(p&&p->finished&&!p->native_active&&d.guard_rsp_tag[c]==p->tag
                     &&d.guard_rsp_op[c]==unsigned(p->write)&&bit(d.guard_rsp_error,c)==p->media_error
                     &&!bit(d.guard_rsp_corrected,c)&&unpack<64>(d.guard_rsp_data[c])==p->returned,
                     "original guard terminal was not backed by all owed physical and native phases");
                if(bit(d.guard_rsp_fire,c)){
                    if(p->media_error){
                        need(c==MXPut&&p->write&&p->tag==1&&p->returned==Beat{}&&native_errors==1
                             &&native_error_at<cycles&&!guard_errors,
                             "original MX WRITE receipt changed owner/op/data or hid the paid native failure");
                        ++guard_errors;guard_error_at=cycles;
                    }
                    p.reset();++guard_returns[c];
                }"""),
    ("separate MX RMW CAS phases",
     r"""            f->cas=true;f->token=d.phy_cmd_token[lane];f->due=f->client==MXPut&&f->phase_write?never:cycles+3;
            if(f->phase_write)++phy_writes;""",
     r"""            f->cas=true;f->token=d.phy_cmd_token[lane];
            f->due=f->client==MXPut&&(f->phase_write||selected_phase(*f))?never:cycles+3;
            if(f->client==MXPut)++mx_cas_attempts[unsigned(f->phase_write)];
            if(f->phase_write)++phy_writes;"""),
    ("publisher original MX ERROR acceptance",
     r"""        if(d.meta_put_ack) {
            need(j.mx_issued==1&&!j.mx_paid&&guard_returns[MXPut]==1&&bit(d.guard_rsp_fire,MXPut)
                 &&rmw_reads[MXPut]==1&&rmw_writes[MXPut]==1&&backing[mx_base/64]==final_mx_beat(),
                 "publisher MX ACK preceded actual held matched old-read/full merged write payment");
            ++j.mx_paid;
        }""",
     r"""        if(d.meta_put_ack) {
            if(failing()){
                need(j.mx_issued==1&&!j.mx_paid&&guard_returns[MXPut]==1&&bit(d.guard_rsp_fire,MXPut)
                     &&guard_errors==1&&guard_error_at==cycles&&rmw_reads[MXPut]==unsigned(failed_write())
                     &&!rmw_writes[MXPut]&&backing[mx_beat]==initial_memory(mx_beat),
                     "publisher MX ACK did not consume the actual typed guard error or credited a failed write");
            }else {
                need(j.mx_issued==1&&!j.mx_paid&&guard_returns[MXPut]==1&&bit(d.guard_rsp_fire,MXPut)
                     &&rmw_reads[MXPut]==1&&rmw_writes[MXPut]==1&&backing[mx_base/64]==final_mx_beat(),
                     "publisher MX ACK preceded actual held matched old-read/full merged write payment");
            }
            ++j.mx_paid;
        }"""),
    ("original typed prep-only error receipt",
     r"""        if(d.prep_rsp_valid){
            need(j.prep_cmd==1&&j.stage_done==1&&j.scale_paid==1&&j.mx_paid==1&&!j.prep_rsp&&quiet_media()
                 &&d.prep_rsp_epoch==j.epoch()&&!d.prep_rsp_error&&d.prep_rsp_publish&&d.prep_rsp_layout_version==1
                 &&!d.prep_rsp_read_corrected&&d.prep_rsp_b_base==image_base&&d.prep_rsp_b_bytes==b_bytes
                 &&d.prep_rsp_mx_b_base==mx_base&&d.prep_rsp_mx_b_bytes==mx_bytes&&!d.tile_bind_valid,
                 "genuine typed publisher terminal changed exact paid image/metadata scope or overlapped bind");
            if(d.prep_rsp_fire){need(d.prep_rsp_ready,"false prep receipt edge");++j.prep_rsp;j.prep_rsp_cycle=cycles;}
        }else need(!d.prep_rsp_fire,"fabricated AF4S publisher transfer");""",
     r"""        if(d.prep_rsp_valid){
            if(failing()){
                need(j.prep_cmd==1&&j.stage_done==1&&j.scale_paid==1&&j.mx_paid==1&&!j.prep_rsp&&quiet_media()
                     &&guard_errors==1&&guard_error_at<cycles&&d.prep_rsp_epoch==j.epoch()
                     &&d.prep_rsp_error==metadata_error&&!d.prep_rsp_publish&&!d.prep_rsp_layout_version
                     &&!d.prep_rsp_read_corrected&&!d.prep_rsp_b_base&&!d.prep_rsp_b_bytes
                     &&!d.prep_rsp_mx_b_base&&!d.prep_rsp_mx_b_bytes&&!d.tile_bind_valid,
                     "actual publisher MX error did not report META_WRITE_ERROR without publication or image authority");
            }else {
                need(j.prep_cmd==1&&j.stage_done==1&&j.scale_paid==1&&j.mx_paid==1&&!j.prep_rsp&&quiet_media()
                     &&d.prep_rsp_epoch==j.epoch()&&!d.prep_rsp_error&&d.prep_rsp_publish&&d.prep_rsp_layout_version==1
                     &&!d.prep_rsp_read_corrected&&d.prep_rsp_b_base==image_base&&d.prep_rsp_b_bytes==b_bytes
                     &&d.prep_rsp_mx_b_base==mx_base&&d.prep_rsp_mx_b_bytes==mx_bytes&&!d.tile_bind_valid,
                     "genuine typed publisher terminal changed exact paid image/metadata scope or overlapped bind");
            }
            if(d.prep_rsp_fire){need(d.prep_rsp_ready,"false prep receipt edge");++j.prep_rsp;j.prep_rsp_cycle=cycles;}
        }else need(!d.prep_rsp_fire,"fabricated AF4S publisher transfer");"""),
    ("check actual outward PREP_FAIL and zero group payload",
     r"""    void projection(Job& j) {
        const unsigned prior_relays=j.relays;""",
     r"""    void failed_projection(Job& j) {
        // The only legal outer result here is the exact accepted publisher
        // tuple. No group/member record is inferred from the staged bytes.
        need(j.cmd==1&&j.prep_rsp==1&&!j.raw&&j.prep_rsp_cycle<cycles&&quiet_media()
             &&d.raw_valid&&d.quarantined&&d.rsp_prep_valid&&d.rsp_epoch==j.epoch()&&!d.rsp_success
             &&d.rsp_status==prep_fail&&d.rsp_prep_epoch==j.epoch()&&d.rsp_prep_error==metadata_error
             &&!d.rsp_prep_publish&&!d.rsp_prep_layout_version&&!d.rsp_prep_read_corrected
             &&!d.rsp_prep_b_base&&!d.rsp_prep_b_bytes&&!d.rsp_prep_mx_b_base&&!d.rsp_prep_mx_b_bytes
             &&!d.rsp_group_valid&&!d.rsp_member_projected&&raw_terminal()==Native{},
             "held outward result lost original PREP_FAIL/metadata error 13 or fabricated a published/group result");
        for(unsigned r=0;r<2;++r)
            need(!d.rsp_member_seq[r]&&!d.rsp_member_kind[r]&&!d.rsp_member_status[r]&&!d.rsp_member_bytes[r],
                 "failed preparation produced a stock role receipt");
        if(d.raw_ready){++j.raw;j.host_cycle=cycles;}else ++j.host_hold;
    }
    void projection(Job& j) {
        const unsigned prior_relays=j.relays;"""),
    ("honest preparation-only projection",
     r"""        if(d.raw_valid) {
            need(prior_terminal&&!j.raw&&raw_terminal()==*j.terminal""",
     r"""        if(d.raw_valid&&failing()) {
            failed_projection(j);
        }else if(d.raw_valid) {
            need(prior_terminal&&!j.raw&&raw_terminal()==*j.terminal"""),
    ("retain healthy-only stock projection",
     r"""        if(d.raw_valid) {
            need(j&&j->member[0].member_done==1&&j->member[1].member_done==1""",
     r"""        if(d.raw_valid&&!failing()) {
            need(j&&j->member[0].member_done==1&&j->member[1].member_done==1"""),
    ("independently deny stock/LMEM/wake activity",
     r"""    void tick() {
        need(cycles<15000,"bounded P87 fixture exceeded cycle budget");
        settle();
        if(!d.reset){
            need(!d.protocol_fault&&!d.tile_faults&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault
                 &&!d.refresh_overdue&&!d.native_slot1_active&&!d.quarantined&&!d.group_quarantined,
                 "unexpected positive open AF4S or stock/PHY diagnostic");
            auto* j=active;""",
     r"""    void forbid_stock() {
        need(!d.host_bind_fire&&!d.tile_bind_valid&&!d.boot_write&&!d.boot_start&&!d.publish_fire
             &&!d.source_lease_valid&&!d.source_child_admitted&&!d.fetch_cmd_valid&&!d.fetch_rsp_valid
             &&!d.child_fire&&!d.src_valid&&!d.src_rsp_valid&&!d.engine_terminal_fire
             &&!d.agg_native_valid&&!d.source_event_valid&&!d.terminal_valid
             &&!d.role_event_valid&&!d.role_result_valid&&!d.bank_valid&&!d.bank_fire&&!d.commit_valid
             &&!d.lease_active&&!d.member_accept&&!d.pair_rsp_fire&&!d.rsp_group_valid
             &&!d.group_retire_fire&&!d.scratch_release_fire
             &&!(d.guard_req_valid&0xe0)&&!(d.guard_rsp_valid&0xe0),
             "failed AF4S preparation offered stock bind, descriptor/source, LMEM, group or scratch release activity");
        for(unsigned r=0;r<2;++r)
            need(!d.kmu_valid[r]&&!d.core_launch_fire[r]&&!d.scheduler_active[r]&&!d.scheduler_stalled[r]
                 &&!d.i_req_valid[r]&&!d.d_req_valid[r]&&!d.d_core_req_valid[r]&&!d.local_req_valid[r]
                 &&!d.local_rsp_valid[r]&&!d.sink_fire[r]&&!d.stock_bar_fire[r]&&!d.stock_store_valid[r]
                 &&!d.stock_unlock[r]&&!d.txbar_offer[r]&&!d.txbar_fire[r]&&!d.txbar_applied[r]
                 &&!d.member_lease[r]&&!d.mailbox_live[r]&&!d.claim_fire[r]&&!d.result_post[r]
                 &&!d.program_ack_fire[r]&&!d.member_done_valid[r]&&!d.owner_drain_fire[r]&&!d.dcr_rsp_valid[r],
                 "stock instruction, local barrier/wake, data or owner transport escaped failed preparation");
    }
    void tick() {
        need(cycles<15000,"bounded P87 fixture exceeded cycle budget");
        settle();
        if(!d.reset){
            auto* j=active;
            const bool owned_quarantine=failing()&&j&&(d.raw_valid||j->raw!=0);
            need(!d.protocol_fault&&!d.tile_faults&&!d.service_fault&&!d.guard_fault&&!d.phy_protocol_fault
                 &&!d.refresh_overdue&&!d.native_slot1_active&&bool(d.quarantined)==owned_quarantine
                 &&!d.group_quarantined&&!d.service_protocol_fault,
                 "unexpected protocol or group diagnostic, or missing owned AF4S quarantine");
            if(failing())forbid_stock();"""),
    ("share exact admission prologue",
     r"""    void run_job(Job& j) {
        for(unsigned r=0;r<2;++r){
            j.member[r].role=r;d.sink_ready[r]=0;d.txbar_allow[r]=0;d.board_attest[r]=31;""",
     r"""    void start_job(Job& j) {
        for(unsigned r=0;r<2;++r){
            j.member[r].role=r;d.sink_ready[r]=0;d.txbar_allow[r]=0;d.board_attest[r]=31;"""),
    ("retain no-argument positive stock job",
     r"""        settle();

        until([&]{return owed_mx_write()!=nullptr;},"actual merged MX_B physical WRITE never became owed");""",
     r"""        settle();
    }
    void run_job(Job& j) {
        start_job(j);
        until([&]{return owed_mx_write()!=nullptr;},"actual merged MX_B physical WRITE never became owed");"""),
    ("two qualified MX media cuts",
     r"""    void check_vector() {
        // Independent open AF4S-v1 check""",
     r"""    bool intact_failed_backing() const {
        // This is modeled backing, not an extra PHY read or rollback claim.
        for(unsigned beat=0;beat<backing.size();++beat){
            const auto expected=beat==image_base/64?image_weight_beat(0):
                beat==image_base/64+1?image_weight_beat(1):beat==raw_base/64?final_raw_beat():initial_memory(beat);
            if(backing[beat]!=expected)return false;
        }
        return true;
    }
    void check_waiting_error(const Job& j) {
        need(j.cmd==1&&j.prep_cmd==1&&j.stage_done==1&&j.scale_paid==1&&j.mx_issued==1&&!j.mx_paid&&!j.prep_rsp
             &&j.stage_paid==std::array<unsigned,2>{n_columns,raw_bytes}&&j.frame_paid==frame_slices.size()
             &&!phy_errors&&!native_errors&&!guard_errors&&!d.phy_cpl_valid&&!d.prep_rsp_valid&&!d.raw_valid
             &&d.scratch_lease_active&&d.scratch_lease_epoch==j.epoch()&&!d.quarantined&&!d.cmd_ready
             &&intact_failed_backing(),
             "unpaid actual MX transport advanced toward publication or changed paid B, private raw, source, metadata or MX backing");
        for(unsigned c=0;c<clients;++c)
            need(bool(flights[c])==(c==MXPut),"a foreign hardware guard obligation overlapped the owned MX fault cut");
    }
    void run_failed(Job& j) {
        start_job(j);
        until([&]{return mx_cas_offered();},"selected actual initial MX RMW READ or final WRITE CAS never offered");
        const auto held_cmd=mx_cas();
        const auto held_native=flights[MXPut]->native_tag;
        const auto held_ordinal=flights[MXPut]->ordinal;
        need(held_cmd.code==(failed_write()?encode(final_mx_beat()):Code{}),
             "selected MX CAS did not present the exact owned codeword for its direction");
        for(unsigned k=0;k<hold;++k){
            const auto& f=flights[MXPut];
            need(f&&mx_cas_offered()&&!bit(d.phy_cmd_ready,mx_lane)&&mx_cas()==held_cmd
                 &&f->native_tag==held_native&&f->ordinal==held_ordinal&&!f->cas&&!f->phy_paid
                 &&!mx_cas_attempts[unsigned(failed_write())],
                 "actual MX physical offer did not hold full geometry, token and codeword through eight preedges");
            check_waiting_error(j);++mx_cmd_hold;tick();
        }
        allow_mx_cas=true;settle();
        need(mx_cas_offered()&&bit(d.phy_cmd_ready,mx_lane)&&mx_cas()==held_cmd,
             "released MX physical READY accepted a different command from the held offer");
        until([&]{return owed_mx_error()!=nullptr;},"selected actual MX physical CAS never took the released command credit");
        const auto* f=owed_mx_error();
        need(f->token==held_cmd.token&&f->native_tag==held_native&&f->ordinal==held_ordinal
             &&f->phase_write==failed_write()&&f->merged_valid==failed_write()
             &&(!failed_write()||f->merged==final_mx_beat())&&f->due==never&&f->write,
             "owned actual error token was not derived from the held physical command and original client WRITE");
        accepted_error=AcceptedError{f->ordinal,f->native_tag,f->token,f->phase_write};
        for(unsigned k=0;k<hold;++k){
            f=owed_mx_error();
            need(f&&selected_accepted_error(*f)&&f->due==never
                 &&mx_cas_attempts==std::array<unsigned,2>{1,unsigned(failed_write())},
                 "actual accepted MX token/direction changed while its matching media terminal was withheld");
            check_waiting_error(j);++mx_cpl_hold;tick();
        }
        // Only the already accepted full token is paid. The old READ returns
        // an exact backing codeword plus a normal modeled media error; there
        // is no synthetic client result or substituted controller response.
        owed_mx_error()->due=cycles;
        allow_mx_error=true;settle();
        need(bit(d.phy_cpl_valid,mx_lane)&&bit(d.phy_cpl_error,mx_lane)
             &&d.phy_cpl_token[mx_lane]==accepted_error->phy_token,
             "MODELED MX completion did not present the actual previously accepted physical identity");
        until([&]{return d.raw_valid;},"paid MX media error never reached the real held outer preparation receipt");

        // The same producer keeps one immutable, genuinely VALID candidate
        // through both host backpressure and the parked tail. WRITE mode uses
        // a legal newer identity/current phase; READ mode retries the exact
        // old accepted identity. There is no stock bind to advance a phase.
        offer(failed_write());
        for(unsigned r=0;r<2;++r)d.cmd_phase[r]=0;
        d.cmd_valid=1;settle();
        for(unsigned k=0;k<hold;++k){
            need(d.raw_valid&&!d.raw_ready&&!d.cmd_ready&&!d.cmd_fire&&d.cmd_valid&&d.busy
                 &&d.quarantined&&d.scratch_lease_active&&d.scratch_lease_epoch==j.epoch()
                 &&j.prep_rsp==1&&!j.raw&&quiet_media()&&intact_failed_backing(),
                 "real held PREP_FAIL did not deny the offered successor, or leaked/changed its scratch owner");
            ++successor_held;tick();
        }
        d.raw_ready=1;settle();
        until([&]{return j.raw==1;},"exact typed preparation-only receipt did not transfer to the real host");
        d.raw_ready=0;settle();
        for(unsigned k=0;k<hold;++k){
            need(!d.raw_valid&&!d.cmd_ready&&!d.cmd_fire&&d.cmd_valid&&d.busy&&d.quarantined
                 &&d.scratch_lease_active&&d.scratch_lease_epoch==j.epoch()&&quiet_media()&&intact_failed_backing(),
                 "parked failure duplicated its receipt or made a still-owned scratch slot available");
            ++successor_parked;tick();
        }
        const std::array<unsigned,clients> guard_count{{unsigned(frame_slices.size()),n_columns,raw_bytes,1,1,0,0,0}};
        const std::array<unsigned,clients> clean_rmw_reads{{0,n_columns,raw_bytes,0,unsigned(failed_write()),0,0,0}};
        const std::array<unsigned,clients> clean_rmw_writes{{0,n_columns,raw_bytes,0,0,0,0,0}};
        const unsigned physical_rd=guard_count[FrameRead]+guard_count[RawRead]+n_columns+raw_bytes+1;
        const unsigned physical_clean_wr=n_columns+raw_bytes;
        need(j.cmd==1&&j.prep_cmd==1&&j.stage_done==1&&j.scale_paid==1&&j.mx_issued==1&&j.mx_paid==1
             &&j.prep_rsp==1&&j.raw==1&&j.host_hold==hold&&mx_cmd_hold==hold&&mx_cpl_hold==hold
             &&successor_held==hold&&successor_parked==hold
             &&phy_errors==1&&native_errors==1&&guard_errors==1&&phy_error_at<native_error_at
             &&native_error_at<guard_error_at&&guard_error_at<j.prep_rsp_cycle&&j.prep_rsp_cycle<j.host_cycle
             &&guard_transfers==guard_count&&guard_returns==guard_count
             &&rmw_reads==clean_rmw_reads&&rmw_writes==clean_rmw_writes
             &&mx_cas_attempts==std::array<unsigned,2>{1,unsigned(failed_write())}
             &&phy_reads==physical_rd&&phy_clean[0]==physical_rd-unsigned(!failed_write())
             &&phy_writes==physical_clean_wr+unsigned(failed_write())&&phy_clean[1]==physical_clean_wr
             &&native_retire==phy_reads+phy_writes&&quiet_media()&&!frame_owed
             &&j.frame_paid==frame_slices.size()&&j.frame_bytes_paid==frame.size()
             &&!j.host&&!j.boot_starts&&!j.launches&&!j.fetches&&!j.child&&!j.tensor_issued
             &&!j.n_banks&&!j.commits&&!j.group_retires&&!j.scratch_releases
             &&!i_req&&!i_ret&&!d_req&&!d_ret&&intact_failed_backing()&&d.quarantined&&d.scratch_lease_active
             &&!d.cmd_ready&&d.cmd_valid&&!d.raw_valid,
             "failed case did not conserve actual phase attempts, clean backing effects, exact typed host receipt and parked ownership");
        unsigned guarded=0;for(auto n:guard_returns)guarded+=n;
        std::cout<<"PASS dxa_v2_af4s_stock_pair_b_load_"<<(failed_write()?"mx_write_error":"mx_rmw_read_error")
          <<" checks="<<checks<<" cycles="<<cycles<<" frame_narrow="<<j.frame_paid<<" frame_bytes="<<j.frame_bytes_paid
          <<" rejected_physical_write="<<unsigned(accepted_error->write)
          <<" error_lane="<<mx_lane<<" error_phy_token="<<accepted_error->phy_token<<" error_native_tag="<<accepted_error->native_tag
          <<" mx_command_hold="<<mx_cmd_hold<<" mx_completion_hold="<<mx_cpl_hold<<" host_hold="<<j.host_hold
          <<" fresh_successor_held="<<(failed_write()?successor_held+successor_parked:0)
          <<" stale_successor_held="<<(failed_write()?0:successor_held+successor_parked)
          <<" mx_read_attempts="<<mx_cas_attempts[0]<<" mx_write_attempts="<<mx_cas_attempts[1]
          <<" phy_read_attempts="<<phy_reads<<" phy_write_attempts="<<phy_writes
          <<" phy_clean_reads="<<phy_clean[0]<<" phy_clean_writes="<<phy_clean[1]
          <<" native_terminals="<<native_retire<<" guard_terminals="<<guarded
          <<" phy_errors="<<phy_errors<<" native_errors="<<native_errors<<" guard_errors="<<guard_errors
          <<" prep_receipts="<<j.prep_rsp<<" host_receipts="<<j.raw<<" prep_status="<<prep_fail<<" publisher_error="<<metadata_error
          <<" weight_prefix_bytes="<<16*j.stage_paid[0]<<" raw_scale_prefix_bytes="<<j.stage_paid[1]
          <<" unchanged_mx_backing="<<(backing[mx_beat]==initial_memory(mx_beat))
          <<" stock_pair_binds="<<j.host<<" stock_starts="<<j.boot_starts<<" stock_i_reads="<<i_req
          <<" metadata_writes="<<guard_returns[DescPut]<<" metadata_reads="<<guard_returns[DescRead]
          <<" tensor_reads="<<j.tensor_issued<<" bank_commits="<<j.commits
          <<" stock_wakes="<<j.member[0].wakes+j.member[1].wakes
          <<" group_retires="<<j.group_retires<<" scratch_releases="<<j.scratch_releases
          <<" scratch_retained="<<unsigned(d.scratch_lease_active)<<" quarantined="<<unsigned(d.quarantined)<<"\n";
    }
    void check_vector() {
        // Independent open AF4S-v1 check"""),
    ("explicit simulator mode owner",
     r"""public:
    void run() {
        d.clk=0;""",
     r"""public:
    explicit Bench(MxCut mode): cut(mode) {}
    void run() {
        d.clk=0;"""),
    ("preserve frozen no-argument execution",
     r"""        need(!d.cmd_fire&&!d.host_bind_fire&&!d.scratch_lease_active,"VALID-low AF4S candidate spent ownership");
        run_job(job);""",
     r"""        need(!d.cmd_fire&&!d.host_bind_fire&&!d.scratch_lease_active,"VALID-low AF4S candidate spent ownership");
        if(failing()){
            run_failed(job);
            d.final();
            return;
        }
        run_job(job);"""),
    ("parse only exact opt-in modes",
     r"""int main(int argc,char** argv) {
    if(argc!=1){std::cerr<<"usage: "<<argv[0]<<"\n";return 2;}
    Verilated::commandArgs(argc,argv);
    try {Bench b; b.run(); return 0;}
    catch(const std::exception& e){std::cerr<<"dxa_v2_af4s_stock_pair_b_load: "<<e.what()<<"\n";return 1;}
}""",
     r"""int main(int argc,char** argv) {
    MxCut mode=MxCut::None;
    if(argc==2&&std::string(argv[1])=="--mx-write-error")mode=MxCut::Write;
    else if(argc==2&&std::string(argv[1])=="--mx-rmw-read-error")mode=MxCut::RmwRead;
    else if(argc!=1){
        std::cerr<<"usage: "<<argv[0]<<" [--mx-write-error | --mx-rmw-read-error]\n";
        return 2;
    }
    Verilated::commandArgs(argc,argv);
    try {Bench b(mode); b.run(); return 0;}
    catch(const std::exception& e){std::cerr<<"dxa_v2_af4s_stock_pair_b_load: "<<e.what()<<"\n";return 1;}
}"""),
)


def derive(source: bytes) -> bytes:
    if len(source) != P87_BYTES or hashlib.sha256(source).hexdigest() != P87_SHA256:
        raise ValueError("not the exact corrected P87 positive board driver")
    text = source.decode("utf-8", errors="strict")
    for name, before, after in EDITS:
        if text.count(before) != 1:
            raise ValueError(f"P88 projection lost its unique {name} anchor")
        text = text.replace(before, after, 1)
    before, after = 'need(bool(d.pair_rsp_fire)==bool(d.raw_valid&&d.raw_ready),', 'need(bool(d.pair_rsp_fire)==bool(d.raw_valid&&d.raw_ready&&!failing()),'
    if text.count(before) != 1:
        raise ValueError("P88 projection lost the unique P66 host payment anchor")
    text = text.replace(before, after, 1)
    result = text.encode("utf-8")
    if len(result) != CPP_BYTES or hashlib.sha256(result).hexdigest() != CPP_SHA256:
        raise ValueError("P88 MX transport board projection differs from the exact fixture")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p87_fixture", type=Path, help="freshly generated exact corrected P87 driver directory")
    parser.add_argument("out_dir", type=Path, nargs="?", help="new destination for the one derived C++ driver")
    parser.add_argument("--check", action="store_true", help="verify projection without writing an output file")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a new output directory or --check")
    data = derive((args.p87_fixture / P87_CPP).read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        (args.out_dir / CPP_NAME).write_bytes(data)
    print(f"{CPP_SHA256} {CPP_BYTES} {CPP_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
