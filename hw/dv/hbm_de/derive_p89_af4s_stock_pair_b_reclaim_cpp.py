#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the sealed P88 guard/stock board oracle onto opt-in P89 reclaim.

The actual P88 physical transport, independent encoder, stock firmware, and
board I/D/DCR oracle remain as the base. Only the new reclaim boundary and
same-boot successor/stale scenarios are layered onto that fixture.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

SOURCE_NAME = "tb_dxa_v2_af4s_stock_pair_b_load_mx_transport.cpp"
SOURCE_SHA256 = "fdc86b34971f905c1bf1cc89e953b3dfcb9c19055006d7e17248ba19847a69cc"
OUTPUT_NAME = "tb_dxa_v2_af4s_stock_pair_b_reclaim.cpp"
OUTPUT_SHA256 = "e27c1f38ac197ed8b813276bf24072adbae9eb6aca377be4c9fa4d68691ea43c"
OUTPUT_BYTES = 118084


def swap(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"expected one exact P88 anchor: {old.splitlines()[0]!r}")
    return text.replace(old, new, 1)


def section(text: str, start: str, end: str, new: str) -> str:
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError(f"nonunique exact P88 section: {start!r}, {end!r}")
    first, last = text.index(start), text.index(end)
    if first >= last:
        raise ValueError(f"invalid P88 section: {start!r}, {end!r}")
    return text[:first] + new + text[last:]


GEOMETRY = r"""constexpr unsigned never=std::numeric_limits<unsigned>::max(), clients=9;
enum Client : unsigned { FrameRead, BPut, RawPut, RawRead, MXPut, DescPut, DescRead, TensorRead, ReclaimPut };
enum class MxCut { None, Write, RmwRead, WriteStale, WriteB1 };
constexpr std::array<unsigned,4> reclaim_beats{{image_base/64,image_base/64+1,mx_base/64,raw_base/64}};
constexpr std::array<Quad,4> reclaim_strobes{{~Quad(0),~Quad(0),0xffffffffULL,0xffULL}};
constexpr unsigned all_steps=0x0f;
constexpr unsigned reclaim_index(unsigned beat) {
    for(unsigned i=0;i<reclaim_beats.size();++i)if(reclaim_beats[i]==beat)return i;
    return unsigned(reclaim_beats.size());
}
"""


LEDGERS = r"""    std::optional<AcceptedError> reclaim_error;
    bool old_scope=false;
    Job fresh{};
    std::array<unsigned,4> reclaim_ack_at{{never,never,never,never}};
    unsigned witness_count=0,reclaim_cmd_at=never,reclaim_rsp_at=never,reclaim_release_at=never;
    unsigned reclaim_phy_error_at=never,reclaim_native_error_at=never,reclaim_guard_error_at=never;
    unsigned reclaim_phy_paid=0,reclaim_guard_paid=0,reclaim_rmw=0,reclaim_hold=0,reclaim_rsp_hold=0;
    unsigned observed_status=0,observed_attempted=0,observed_paid=0,observed_corrected=0;
    unsigned fresh_phy_read=0,fresh_native_read=0,fresh_write_issued=0;
    unsigned prior_guard=0,prior_reads=0,prior_writes=0,prior_native=0;
"""


RECLAIM_PREIMAGES = r"""    Beat failure_preimage(unsigned beat) const {
        if(beat==reclaim_beats[0])return image_weight_beat(0);
        if(beat==reclaim_beats[1])return image_weight_beat(1);
        if(beat==reclaim_beats[3])return final_raw_beat();
        return initial_memory(beat);
    }
    Beat reclaimed_beat(unsigned index) const {
        auto expected=failure_preimage(reclaim_beats.at(index));
        const auto mask=reclaim_strobes.at(index);
        for(unsigned b=0;b<expected.size();++b)if(bit(mask,b))expected[b]=0;
        return expected;
    }
    bool intact_reclaim_backing(unsigned paid) const {
        for(unsigned beat=0;beat<backing.size();++beat){
            const auto index=reclaim_index(beat);
            const auto expected=index<reclaim_beats.size()&&bit(paid,index)?reclaimed_beat(index):failure_preimage(beat);
            if(backing[beat]!=expected)return false;
        }
        return true;
    }
    Beat mx_preimage() const {
        return active==&fresh?reclaimed_beat(2):initial_memory(mx_beat);
    }
    bool successor_reclaim_beat(const Flight& f) const {
        const auto index=reclaim_index(f.beat);
        return active==&fresh&&index<reclaim_beats.size()
            &&f.client==(index<2?BPut:index==2?MXPut:RawPut);
    }
    void observe_successor_phy_read(const Flight& f,unsigned lane) {
        if(!successor_reclaim_beat(f)||f.phase_write)return;
        const auto i=reclaim_index(f.beat);
        if(bit(fresh_phy_read,i))return;
        need(!f.media_error&&!bit(fresh_write_issued,i)&&backing.at(f.beat)==reclaimed_beat(i)
             &&unpack<72>(d.phy_cpl_rcode[lane])==encode(reclaimed_beat(i)),
             "first true successor PHY READ did not return the clean reclaimed preimage before any successor WRITE");
        fresh_phy_read|=1u<<i;
    }
    void observe_successor_native_read(const Flight& f) {
        if(!successor_reclaim_beat(f)||f.phase_write)return;
        const auto i=reclaim_index(f.beat);
        if(bit(fresh_native_read,i))return;
        need(bit(fresh_phy_read,i)&&!bit(fresh_write_issued,i)&&!f.media_error&&!d.native_rsp_corrected
             &&unpack<64>(d.native_rsp_data)==reclaimed_beat(i),
             "first true successor native old READ did not preserve independently verified cleanup/sentinels");
        fresh_native_read|=1u<<i;
    }
    void observe_successor_write_issue(const Flight& f) {
        if(!successor_reclaim_beat(f)||!f.phase_write)return;
        const auto i=reclaim_index(f.beat);
        need(bit(fresh_native_read,i),"fresh write of a reclaimed beat outran its exact genuine readback");
        fresh_write_issued|=1u<<i;
    }
    bool selected_reclaim_error(const Flight& f) const {
        return reclaim_error&&f.client==ReclaimPut&&f.beat==reclaim_beats[1]&&f.phase_write
            &&f.native_active&&f.cas&&f.ordinal==reclaim_error->ordinal
            &&f.native_tag==reclaim_error->native_tag&&f.token==reclaim_error->phy_token;
    }
    Flight* held_reclaim_write(unsigned index) {
        auto& f=flights[ReclaimPut];
        return f&&f->beat==reclaim_beats.at(index)&&f->native_active&&f->phase_write&&f->cas
            &&!f->phy_paid&&f->due==never?&*f:nullptr;
    }
"""


PHY_TERMINAL = r"""            if(error){
                if(f->client==ReclaimPut){
                    need(selected_reclaim_error(*f)&&reclaim_phy_error_at==never,
                         "cleanup injected an error on something other than the captured B1 write");
                    reclaim_phy_error_at=cycles;
                }else{
                    need(lane==mx_lane&&!phy_errors&&phy_error_at==never,
                         "the selected accepted MX physical error was paid more than once or by the wrong lane");
                    ++phy_errors;phy_error_at=cycles;
                }
            }else ++phy_clean[unsigned(f->phase_write)];
            if(f->phase_write){
                if(f->client==MXPut)
                    need(backing.at(f->beat)==mx_preimage()&&f->merged==final_mx_beat(),
                         "the true MX WRITE did not originate from its applicable original/reclaimed preimage");
                if(f->client==ReclaimPut){
                    const auto i=reclaim_index(f->beat);
                    need(i<reclaim_beats.size()&&!bit(reclaim_phy_paid,i)&&backing.at(f->beat)==failure_preimage(f->beat),
                         "cleanup WRITE paid twice, outside its private footprint, or over a modified old beat");
                    if(!error)reclaim_phy_paid|=1u<<i;
                }
                if(!error)backing.at(f->beat)=f->partial()?f->merged:f->client_data;
                if(f->client==ReclaimPut)
                    need(intact_reclaim_backing(reclaim_phy_paid),
                         "matched cleanup PHY terminal did not conserve exact zeroed prefix and all sentinel bytes");
            }
            f->phy_paid=true;f->media_error=error;
            observe_successor_phy_read(*f,lane);
"""


NATIVE_TERMINAL = r"""                observe_successor_native_read(*f);
                if(f->media_error){
                    if(f->client==ReclaimPut){
                        need(selected_reclaim_error(*f)&&reclaim_phy_error_at<cycles&&reclaim_native_error_at==never,
                             "cleanup native B1 error lacked its actual matched earlier PHY terminal");
                        reclaim_native_error_at=cycles;
                    }else{
                        need(selected_accepted_error(*f)&&phy_errors==1&&phy_error_at<cycles&&!native_errors,
                             "native MX error did not pay exactly the observed physical debt at the captured phase");
                        ++native_errors;native_error_at=cycles;
                    }
                    f->returned={};f->finished=true;
                }else if(f->partial()&&!f->phase_write){
                    need(!f->merged_valid,"guard repeated the old-data read of a masked operation");
                    if(f->client==ReclaimPut){
                        const auto i=reclaim_index(f->beat);
                        need(i>=2&&i<reclaim_beats.size()&&!bit(reclaim_rmw,i)
                             &&unpack<64>(d.native_rsp_data)==failure_preimage(f->beat),
                             "masked cleanup did not read the exact old MX/RAW contents and protected sentinel");
                        reclaim_rmw|=1u<<i;
                    }
                    f->merged=merge(backing.at(f->beat),f->client_data,f->strobe);f->merged_valid=true;
                    f->read_tag=f->native_tag;++rmw_reads[f->client];
"""


GUARD_TERMINAL = r"""                    if(c==ReclaimPut){
                        const auto i=reclaim_index(p->beat);
                        need(i<reclaim_beats.size()&&i==guard_returns[c]&&reclaim_ack_at[i]==never
                             &&d.reclaim_guard_owed&&p->returned==Beat{}&&p->media_error!=bit(reclaim_phy_paid,i),
                             "cleanup original WRITE return was out of order or not backed by the exact physical outcome");
                        reclaim_ack_at[i]=cycles;
                        if(p->media_error){
                            need(i==1&&reclaim_native_error_at<cycles&&reclaim_guard_error_at==never,
                                 "cleanup error did not retire the genuine B1 guard debt and native failure");
                            reclaim_guard_error_at=cycles;
                        }else reclaim_guard_paid|=1u<<i;
                    }else if(p->media_error){
                        need(c==MXPut&&p->write&&p->tag==1&&p->returned==Beat{}&&native_errors==1
                             &&native_error_at<cycles&&!guard_errors,
                             "original MX WRITE receipt changed owner/op/data or hid the paid native failure");
                        ++guard_errors;guard_error_at=cycles;
                    }
"""


GUARD_OFFER = r"""            const bool write=c==BPut||c==RawPut||c==MXPut||c==DescPut||c==ReclaimPut;
            unsigned beat=0,tag=0;
            Quad mask=0;Beat data{};
            need(!flights[c]&&j.cmd&&(c==ReclaimPut?(reclaim_cmd_at<cycles&&j.raw==1)
                    :(c<DescPut?j.prep_cmd==1:j.launches==1)),
                 "unowned guard offer or paired request before genuine stock/reclaim admission");
            if(c==ReclaimPut){
                need(n<reclaim_beats.size()&&guard_returns[c]==n&&!d.reclaim_guard_owed
                     &&!d.reclaim_rsp_valid&&d.scratch_lease_active&&d.scratch_lease_epoch==job.epoch()
                     &&(!n||(bit(reclaim_guard_paid,n-1)&&reclaim_ack_at[n-1]+2<=cycles)),
                     "dedicated cleanup client offered beyond paid prefix or bypassed its old lease/check edge");
                beat=reclaim_beats.at(n);tag=n;mask=reclaim_strobes.at(n);
            }else if(c==FrameRead){
"""

OWNER_OBSERVATION = r"""    void observe_reclaim() {
        need(bool(d.reclaim_cmd_fire)==bool(d.reclaim_valid&&d.reclaim_ready)
             &&bool(d.reclaim_rsp_fire)==bool(d.reclaim_rsp_valid&&d.reclaim_rsp_ready)
             &&bool(d.scratch_release_fire)==bool(d.normal_release_fire||d.reclaim_release_fire)
             &&!(d.normal_release_fire&&d.reclaim_release_fire),"reclaim separated an actual public/writer or lease edge");
        const bool owed_before=bit(d.guard_rsp_fire,ReclaimPut)
            || (flights[ReclaimPut]&&!bit(d.guard_req_fire,ReclaimPut));
        need(bool(d.reclaim_guard_owed)==owed_before,"dedicated writer and true C8 accepted debt disagreed");
        if(d.reclaim_eligible)
            need(failing()&&failed_write()&&job.raw==1&&job.host_cycle<cycles&&witness_count==1
                 &&reclaim_cmd_at==never&&d.scratch_lease_active&&d.scratch_lease_epoch==job.epoch(),
                 "reclaim eligibility lacked the matched old WRITE failure and paid original host receipt");
        if(d.reclaim_cmd_fire){
            need(d.reclaim_eligible&&quiet_media()&&d.reclaim_epoch==job.epoch()&&d.reclaim_exclusive
                 &&!d.cmd_fire&&!d.raw_valid&&!(d.guard_req_valid&0x100u),
                 "trusted reclaim did not acquire the original exclusive lease on its own edge");
            reclaim_cmd_at=cycles;
        }
        if(d.reclaim_rsp_valid){
            const bool error=cut==MxCut::WriteB1;
            const unsigned attempted=error?3u:all_steps,paid=error?1u:all_steps,count=error?2u:4u;
            need(failing()&&failed_write()&&reclaim_cmd_at<cycles&&reclaim_rsp_at==never
                 &&guard_transfers[ReclaimPut]==count&&guard_returns[ReclaimPut]==count
                 &&reclaim_ack_at[count-1]<cycles&&reclaim_phy_paid==paid&&reclaim_guard_paid==paid
                 &&quiet_media()&&intact_reclaim_backing(paid)&&!d.reclaim_guard_owed
                 &&d.reclaim_rsp_epoch==job.epoch()&&d.reclaim_rsp_status==unsigned(error)
                 &&d.reclaim_rsp_attempted_mask==attempted&&d.reclaim_rsp_paid_mask==paid&&!d.reclaim_rsp_corrected_mask
                 &&d.scratch_lease_active&&d.scratch_lease_epoch==job.epoch()&&!d.cmd_ready&&!d.cmd_fire&&!d.scratch_release_fire,
                 "cleanup receipt misrepresented real paid prefix or released old scratch on the response edge");
            if(d.reclaim_rsp_fire){
                need(reclaim_rsp_hold==hold,"cleanup response accepted before the independent hold");
                reclaim_rsp_at=cycles;
                observed_status=d.reclaim_rsp_status;observed_attempted=d.reclaim_rsp_attempted_mask;
                observed_paid=d.reclaim_rsp_paid_mask;observed_corrected=d.reclaim_rsp_corrected_mask;
            }else ++reclaim_rsp_hold;
        }
        if(d.reclaim_release_fire){
            need(failing()&&failed_write()&&cut!=MxCut::WriteB1&&reclaim_release_at==never
                 &&reclaim_rsp_at!=never&&cycles==reclaim_rsp_at+1&&!d.reclaim_rsp_valid&&!d.reclaim_rsp_fire
                 &&d.scratch_lease_active&&d.scratch_lease_epoch==job.epoch()&&!d.cmd_ready&&!d.cmd_fire
                 &&!d.lease_active&&!d.group_retire_fire&&quiet_media()&&intact_reclaim_backing(all_steps),
                 "cleanup released before the distinct checked post-receipt edge and complete guarded payments");
            reclaim_release_at=cycles;
        }
    }
"""


RECOVERY_FLOW = r"""        // Keep the accepted-mode successor offered with immutable fields through
        // cleanup. Stale mode deliberately has no live normal offer yet.
        offer(1,false);
        const bool offer_fresh=cut==MxCut::Write||cut==MxCut::WriteB1;
        d.cmd_valid=offer_fresh;
        d.reclaim_epoch=j.epoch();d.reclaim_exclusive=1;d.reclaim_valid=1;
        settle();
        for(unsigned k=0;k<hold;++k){
            need(d.raw_valid&&!d.raw_ready&&!d.cmd_ready&&!d.cmd_fire&&bool(d.cmd_valid)==offer_fresh
                 &&!d.reclaim_ready&&!d.reclaim_eligible&&d.reclaim_valid&&!d.reclaim_cmd_fire
                 &&!d.guard_req_valid&&!d.reclaim_rsp_valid&&!d.scratch_release_fire
                 &&d.quarantined&&d.scratch_lease_active&&d.scratch_lease_epoch==j.epoch()
                 &&j.prep_rsp==1&&!j.raw&&quiet_media()&&intact_failed_backing(),
                 "original held PREP_FAIL allowed new normal or trusted recovery work");
            ++successor_held;tick();
        }
        d.raw_ready=1;settle();
        until([&]{return j.raw==1;},"exact typed preparation-only receipt did not transfer to the real host");
        d.raw_ready=0;settle();
        verify_old(j);
    }
    void verify_old(const Job& j) {
        const std::array<unsigned,clients> guard_count{{unsigned(frame_slices.size()),n_columns,raw_bytes,1,1,0,0,0,0}};
        const std::array<unsigned,clients> clean_rmw_reads{{0,n_columns,raw_bytes,0,unsigned(failed_write()),0,0,0,0}};
        const std::array<unsigned,clients> clean_rmw_writes{{0,n_columns,raw_bytes,0,0,0,0,0,0}};
        need(j.cmd==1&&j.prep_cmd==1&&j.stage_done==1&&j.scale_paid==1&&j.mx_issued==1&&j.mx_paid==1
             &&j.prep_rsp==1&&j.raw==1&&j.host_hold==hold&&mx_cmd_hold==hold&&mx_cpl_hold==hold&&successor_held==hold
             &&witness_count==unsigned(failed_write())&&phy_errors==1&&native_errors==1&&guard_errors==1
             &&phy_error_at<native_error_at&&native_error_at<guard_error_at
             &&guard_error_at<j.prep_rsp_cycle&&j.prep_rsp_cycle<j.host_cycle
             &&guard_transfers==guard_count&&guard_returns==guard_count
             &&rmw_reads==clean_rmw_reads&&rmw_writes==clean_rmw_writes
             &&mx_cas_attempts==std::array<unsigned,2>{1,unsigned(failed_write())}
             &&phy_reads==32&&phy_clean[0]==32-unsigned(!failed_write())
             &&phy_writes==16+unsigned(failed_write())&&phy_clean[1]==16
             &&native_retire==phy_reads+phy_writes&&quiet_media()&&!frame_owed
             &&j.frame_paid==frame_slices.size()&&j.frame_bytes_paid==frame.size()
             &&!j.host&&!j.boot_starts&&!j.launches&&!j.fetches&&!j.child&&!j.tensor_issued
             &&!j.n_banks&&!j.commits&&!j.group_retires&&!j.scratch_releases
             &&!i_req&&!i_ret&&!d_req&&!d_ret&&intact_failed_backing()&&d.quarantined&&d.scratch_lease_active
             &&!d.cmd_ready&&!d.raw_valid&&reclaim_cmd_at==never&&reclaim_release_at==never,
             "old preparation did not conserve the matched phase error, backing prefix and separate paid failure");
    }
    void keep_read_failure_denied() {
        for(unsigned k=0;k<hold;++k){
            need(d.reclaim_valid&&d.reclaim_exclusive&&d.reclaim_epoch==job.epoch()
                 &&!d.reclaim_ready&&!d.reclaim_eligible&&!d.reclaim_cmd_fire&&!d.reclaim_rsp_valid
                 &&!d.cmd_ready&&!d.cmd_fire&&!d.raw_valid&&!d.scratch_release_fire&&!d.guard_req_valid
                 &&d.quarantined&&d.scratch_lease_active&&d.scratch_lease_epoch==job.epoch()
                 &&quiet_media()&&intact_failed_backing(),"matched initial RMW READ error minted reclaim permission");
            ++successor_parked;tick();
        }
        need(reclaim_cmd_at==never&&reclaim_rsp_at==never&&reclaim_release_at==never&&!witness_count
             &&!guard_transfers[ReclaimPut]&&!guard_returns[ReclaimPut],
             "READ-error denial exercised cleanup or lost old ownership");
    }
    void run_cleanup() {
        const bool error=cut==MxCut::WriteB1;
        const unsigned last=error?1u:3u,prior=error?1u:7u;
        until([&]{return reclaim_cmd_at!=never;},"true matching trusted reclaim never accepted after old host failure");
        d.reclaim_valid=0;settle();
        until([&]{return held_reclaim_write(last)!=nullptr;},"true last selected cleanup write never became owed");
        const auto owed=*held_reclaim_write(last);
        for(unsigned k=0;k<hold;++k){
            const auto* f=held_reclaim_write(last);
            need(f&&f->ordinal==owed.ordinal&&f->native_tag==owed.native_tag&&f->token==owed.token
                 &&f->strobe==reclaim_strobes.at(last)&&d.reclaim_guard_owed
                 &&guard_transfers[ReclaimPut]==last+1&&guard_returns[ReclaimPut]==last
                 &&reclaim_guard_paid==prior&&reclaim_phy_paid==prior&&reclaim_rmw==(error?0u:12u)
                 &&intact_reclaim_backing(prior)&&d.scratch_lease_active&&d.scratch_lease_epoch==job.epoch()
                 &&!d.reclaim_rsp_valid&&!d.cmd_ready&&!d.cmd_fire&&!d.scratch_release_fire,
                 "held actual cleanup terminal prematurely advanced the exact acknowledged prefix or old ownership");
            ++reclaim_hold;tick();
        }
        if(error)reclaim_error=AcceptedError{owed.ordinal,owed.native_tag,owed.token,true};
        held_reclaim_write(last)->due=cycles;settle();
        until([&]{return d.reclaim_rsp_valid;},"paid matching cleanup terminal did not yield its real typed result");
        for(unsigned k=0;k<hold;++k){
            need(d.reclaim_rsp_valid&&!d.reclaim_rsp_ready&&!d.reclaim_rsp_fire
                 &&!d.reclaim_release_fire&&!d.scratch_release_fire&&!d.cmd_ready&&!d.cmd_fire,
                 "held cleanup receipt unlocked old scratch or admitted a new command");
            tick();
        }
        d.reclaim_rsp_ready=1;settle();
        until([&]{return reclaim_rsp_at!=never;},"real cleanup result was not actually consumed");
        d.reclaim_rsp_ready=0;settle();
        if(error){
            for(unsigned k=0;k<hold;++k){
                need(d.cmd_valid&&!d.cmd_ready&&!d.cmd_fire&&!d.reclaim_ready&&!d.reclaim_rsp_valid
                     &&!d.scratch_release_fire&&d.scratch_lease_active&&d.quarantined
                     &&d.scratch_lease_epoch==job.epoch()&&guard_transfers[ReclaimPut]==2&&guard_returns[ReclaimPut]==2
                     &&intact_reclaim_backing(1)&&quiet_media(),
                     "paid cleanup B1 error attempted later stages or allowed a still-owned scratch reuse");
                ++successor_parked;tick();
            }
            need(reclaim_phy_error_at<reclaim_native_error_at&&reclaim_native_error_at<reclaim_guard_error_at
                 &&reclaim_guard_error_at<reclaim_rsp_at&&reclaim_release_at==never
                 &&phy_reads==32&&phy_writes==19&&native_retire==51
                 &&phy_clean[0]==32&&phy_clean[1]==17&&!rmw_reads[ReclaimPut]&&!rmw_writes[ReclaimPut],
                 "failed cleanup did not report two attempted writes and one paid B0 with no later demand");
            return;
        }
        until([&]{return reclaim_release_at!=never;},"successful cleanup had no independent checked scratch release");
        need(!d.scratch_lease_active&&!d.scratch_release_fire&&!d.quarantined&&quiet_media()
             &&d.outer_epoch_floor==job.epoch()&&d.outer_seq_floor[0]==job.member[0].seq()
             &&d.outer_seq_floor[1]==job.member[1].seq()&&intact_reclaim_backing(all_steps)
             &&guard_transfers[ReclaimPut]==4&&guard_returns[ReclaimPut]==4
             &&rmw_reads[ReclaimPut]==2&&rmw_writes[ReclaimPut]==2
             &&phy_reads==34&&phy_writes==21&&native_retire==55&&phy_clean[0]==34&&phy_clean[1]==20
             &&reclaim_phy_error_at==never&&reclaim_native_error_at==never&&reclaim_guard_error_at==never,
             "reclaim release did not conserve all paid exact bytes/sentinels or forgot the prior identity watermark");
    }
    void keep_stale_denied() {
        need(!d.cmd_valid&&reclaim_release_at!=never,"stale case attempted to replace an already held normal command");
        offer(0,false);d.cmd_valid=1;settle();
        for(unsigned k=0;k<hold;++k){
            need(d.cmd_valid&&d.tile_bind_ready&&!d.outer_fresh&&!d.cmd_ready&&!d.cmd_fire
                 &&d.cmd_epoch==job.epoch()&&d.cmd_seq[0]==job.member[0].seq()&&d.cmd_seq[1]==job.member[1].seq()
                 &&!d.cmd_phase[0]&&!d.cmd_phase[1]&&d.cmd_source_addr==source&&d.cmd_source_bytes==frame.size()
                 &&!d.scratch_lease_active&&!d.busy&&!d.reclaim_ready&&!d.reclaim_rsp_valid
                 &&!d.prep_cmd_valid&&!d.guard_req_valid&&quiet_media()&&intact_reclaim_backing(all_steps),
                 "freshness floor did not refuse exact old offered identity despite actual stock READY and no live lease");
            ++successor_parked;tick();
        }
        // End this separate process with the stable denied VALID still live.
        need(d.cmd_valid&&!d.cmd_fire&&job.cmd==1&&job.raw==1&&witness_count==1,
             "denied stale candidate changed old admission or result history");
    }
    unsigned all_guard_returns() const {
        unsigned count=0;for(auto n:guard_returns)count+=n;return count;
    }
    void run_successor() {
        fresh.identity=1;
        need(d.cmd_valid&&d.cmd_ready&&d.outer_fresh&&!d.scratch_lease_active
             &&reclaim_release_at<cycles&&d.outer_epoch_floor==job.epoch()
             &&d.cmd_epoch==fresh.epoch()&&d.cmd_seq[0]==seq_for(1,0)&&d.cmd_seq[1]==seq_for(1,1)
             &&!d.cmd_phase[0]&&!d.cmd_phase[1]&&d.cmd_source_addr==source&&d.cmd_source_bytes==frame.size()
             &&quiet_media()&&intact_reclaim_backing(all_steps),
             "legitimate newer candidate was not still held at the true post-cleanup admission boundary");
        prior_guard=all_guard_returns();prior_reads=phy_reads;prior_writes=phy_writes;prior_native=native_retire;
        need(prior_guard==36&&prior_reads==34&&prior_writes==21&&prior_native==55,
             "old failure plus successful reclaim did not close expected transport before new ownership");
        // New oracle ledgers, but no DUT reset, media reload, or re-offer.
        guard_transfers={};guard_returns={};rmw_reads={};rmw_writes={};phy_clean={};
        phy_reads=0;phy_writes=0;native_retire=0;frame_cursor=source;
        old_scope=false;active=&fresh;configure_members(fresh);
        until([&]{return fresh.cmd==1;},"held newer normal tuple did not actually acquire scratch after cleanup");
        need(d.scratch_lease_active&&d.scratch_lease_epoch==fresh.epoch()&&d.outer_epoch_floor==fresh.epoch()
             &&d.outer_seq_floor[0]==fresh.member[0].seq()&&d.outer_seq_floor[1]==fresh.member[1].seq(),
             "genuine higher admission did not record the exact new outer epoch and both startup sequences");
        poison_consumed_command();
        run_admitted(fresh);
        verify_healthy(fresh);
        need(fresh_phy_read==all_steps&&fresh_native_read==all_steps&&fresh_write_issued==all_steps
             &&prior_guard+all_guard_returns()==92&&prior_reads+phy_reads==88
             &&prior_writes+phy_writes==40&&prior_native+native_retire==128,
             "fresh successor did not finish all four real post-cleanup readbacks and honest combined transport");
    }

"""

HEALTHY_RUN = r"""    explicit Bench(MxCut mode): cut(mode),old_scope(mode!=MxCut::None) {}
    void verify_healthy(const Job& j) {
        until([&]{return d.cmd_ready;},"retired stock did not expose legal higher prospective READY");
        step(hold);
        const std::array<unsigned,clients> guard_count{{unsigned(frame_slices.size()),n_columns,raw_bytes,1,1,2,2,words,0}};
        const std::array<unsigned,clients> rmw_count{{0,n_columns,raw_bytes,0,1,0,0,0,0}};
        need(j.cmd==1&&paid_backing_stores==2&&retained_board_post==2*hold&&refused_old_certificate==4
             &&guard_transfers==guard_count&&guard_returns==guard_count&&rmw_reads==rmw_count&&rmw_writes==rmw_count
             &&phy_reads==54&&phy_writes==19&&native_retire==73&&phy_clean[0]==54&&phy_clean[1]==19
             &&i_req==i_ret&&d_req==d_ret&&quiet_media()
             &&backing[mx_base/64]==final_mx_beat()&&backing[raw_base/64]==final_raw_beat()
             &&!d.scratch_lease_active&&!d.reclaim_eligible&&!d.reclaim_rsp_valid&&!d.cmd_valid,
             "real successor stock/PHY coverage changed or private/raw and MX sentinels were modified");
    }
    void report() const {
        const char* mode=cut==MxCut::None?"baseline":cut==MxCut::Write?"recover_successor":
            cut==MxCut::RmwRead?"rmw_read_denied":cut==MxCut::WriteStale?"recover_stale_held":"reclaim_b1_write_error";
        const auto& stock=cut==MxCut::Write?fresh:job;
        std::cout<<"PASS dxa_v2_af4s_stock_pair_b_reclaim_"<<mode
          <<" checks="<<checks<<" cycles="<<cycles<<" guard_terminals="<<prior_guard+all_guard_returns()
          <<" phy_reads="<<prior_reads+phy_reads<<" phy_writes="<<prior_writes+phy_writes
          <<" native_terminals="<<prior_native+native_retire
          <<" old_prep_failures="<<unsigned(cut!=MxCut::None)
          <<" old_phy_errors="<<phy_errors<<" old_native_errors="<<native_errors<<" old_guard_errors="<<guard_errors
          <<" old_error_was_write="<<unsigned(accepted_error&&accepted_error->write)
          <<" old_error_phy_token="<<(accepted_error?accepted_error->phy_token:0u)
          <<" old_error_native_tag="<<(accepted_error?accepted_error->native_tag:0u)
          <<" mx_write_witnesses="<<witness_count<<" old_cmd_hold="<<mx_cmd_hold<<" old_completion_hold="<<mx_cpl_hold
          <<" old_host_hold="<<(cut!=MxCut::None?job.host_hold:0)
          <<" reclaim_commands="<<unsigned(reclaim_cmd_at!=never)<<" reclaim_receipts="<<unsigned(reclaim_rsp_at!=never)
          <<" reclaim_status="<<observed_status<<" reclaim_attempted="<<observed_attempted
          <<" reclaim_paid="<<observed_paid<<" reclaim_corrected="<<observed_corrected
          <<" reclaim_rmw_mask="<<reclaim_rmw
          <<" reclaim_phy_errors="<<unsigned(reclaim_phy_error_at!=never)
          <<" reclaim_native_errors="<<unsigned(reclaim_native_error_at!=never)
          <<" reclaim_guard_errors="<<unsigned(reclaim_guard_error_at!=never)
          <<" reclaim_last_write_hold="<<reclaim_hold<<" reclaim_response_hold="<<reclaim_rsp_hold
          <<" reclaim_releases="<<unsigned(reclaim_release_at!=never)
          <<" denied_tail_hold="<<successor_parked<<" successor_commands="<<fresh.cmd
          <<" successor_phy_readback_mask="<<fresh_phy_read<<" successor_native_readback_mask="<<fresh_native_read
          <<" stock_binds="<<stock.host<<" bank_commits="<<stock.commits
          <<" slot0_bytes="<<stock.banks[0]*8<<" slot2_bytes="<<stock.banks[2]*8
          <<" role0_stock_ld="<<recovered_output[0]<<" role1_stock_ld="<<recovered_output[1]
          <<" stock_wakes="<<stock.member[0].wakes+stock.member[1].wakes
          <<" group_retires="<<stock.group_retires<<" normal_scratch_releases="<<stock.scratch_releases<<"\n";
    }
    void run() {
        d.clk=0;d.reset=1;d.cmd_valid=0;offer();d.raw_ready=0;
        d.reclaim_valid=0;d.reclaim_epoch=0;d.reclaim_exclusive=0;d.reclaim_rsp_ready=0;
        for(unsigned r=0;r<2;++r){
            d.dcr_valid[r]=0;d.dcr_write[r]=0;d.dcr_addr[r]=0;d.dcr_data[r]=0;
            d.txbar_allow[r]=0;d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
            d.drain_epoch[r]=0;d.drain_seq[r]=0;d.sink_ready[r]=0;d.board_attest[r]=31;
        }
        check_vector();
        for(unsigned i=0;i<backing.size();++i)backing[i]=initial_memory(i);
        step(6);d.reset=0;tick();settle();
        until([&]{return d.cmd_ready;},"legal inactive AF4S candidate failed prospective READY");
        need(!d.cmd_fire&&!d.host_bind_fire&&!d.scratch_lease_active&&!d.reclaim_eligible,
             "VALID-low cold candidate spent ownership");
        if(!failing()){
            run_job(job);verify_healthy(job);
        }else{
            run_failed(job);
            if(cut==MxCut::RmwRead)keep_read_failure_denied();
            else {
                run_cleanup();
                if(cut==MxCut::Write)run_successor();
                else if(cut==MxCut::WriteStale)keep_stale_denied();
            }
        }
        report();
        d.final();
    }
};
}
int main(int argc,char** argv) {
    MxCut mode=MxCut::Write;
    if(argc==2&&std::string(argv[1])=="--baseline")mode=MxCut::None;
    else if(argc==2&&std::string(argv[1])=="--recover-successor")mode=MxCut::Write;
    else if(argc==2&&std::string(argv[1])=="--recover-stale-held")mode=MxCut::WriteStale;
    else if(argc==2&&std::string(argv[1])=="--mx-rmw-read-denied")mode=MxCut::RmwRead;
    else if(argc==2&&std::string(argv[1])=="--reclaim-b1-write-error")mode=MxCut::WriteB1;
    else if(argc!=1){
        std::cerr<<"usage: "<<argv[0]<<" [--baseline | --recover-successor | --recover-stale-held | "
                 <<"--mx-rmw-read-denied | --reclaim-b1-write-error]\n";
        return 2;
    }
    Verilated::commandArgs(argc,argv);
    try {Bench b(mode); b.run(); return 0;}
    catch(const std::exception& e){std::cerr<<"dxa_v2_af4s_stock_pair_b_reclaim: "<<e.what()<<"\n";return 1;}
}
"""


def project(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise ValueError("expected exact corrected P88 native C++ source bytes")
    t = source.decode("utf-8", errors="strict")
    t = section(t, "// P87 retains the real detached stock board driver", "#include \"Vtb_dxa_v2_af4s_stock_pair_b_load_top.h\"",
                """// P89 derives the actual P88 board/PHY oracle. The nine-client optional
// reclaim path is exercised only on original paid ownership. The scoreboard
// does not replace any guard, stock or cleanup response.
""")
    t = swap(t, 'Vtb_dxa_v2_af4s_stock_pair_b_load_top.h', 'Vtb_dxa_v2_af4s_stock_pair_b_reclaim_top.h')
    t = swap(t, '    Vtb_dxa_v2_af4s_stock_pair_b_load_top d;', '    Vtb_dxa_v2_af4s_stock_pair_b_reclaim_top d;')
    t = section(t, "constexpr unsigned never=", "constexpr unsigned mx_beat=", GEOMETRY)
    t = swap(t, "struct Job {\n    unsigned index=0;", "struct Job {\n    unsigned index=0,identity=0;")
    t = swap(t, "    Word epoch() const {return ::epoch;}", "    Word epoch() const {return ::epoch+identity*0x10000u;}")
    t = swap(t, "    std::optional<AcceptedError> accepted_error;\n",
             "    std::optional<AcceptedError> accepted_error;\n"+LEDGERS)
    t = swap(t, "    std::array<Beat,raw_base/64+1> backing{};",
             "    std::array<Beat,raw_base/64+2> backing{};")
    t = swap(t, """    bool failing() const {return cut!=MxCut::None;}
    bool failed_write() const {return cut==MxCut::Write;}""",
             """    bool failing() const {return old_scope;}
    bool failed_write() const {return cut!=MxCut::RmwRead;}""")
    t = section(t, "    void offer(bool next=false) {", "    bool quiet_media() const {",
                """    void offer(unsigned identity=0,bool next_phase=false) {
        d.cmd_epoch=epoch+identity*0x10000u;
        d.cmd_source_addr=source;d.cmd_source_bytes=frame.size();
        for(unsigned r=0;r<2;++r){d.cmd_seq[r]=seq_for(identity,r);d.cmd_phase[r]=next_phase;}
    }
""")
    t = swap(t, "    void drive_phy() {\n", RECLAIM_PREIMAGES+"    void drive_phy() {\n")
    t = swap(t, "                if(allow_mx_error&&selected_accepted_error(*f))d.phy_cpl_error|=1u<<lane;",
             "                if((allow_mx_error&&selected_accepted_error(*f))||selected_reclaim_error(*f))d.phy_cpl_error|=1u<<lane;")
    t = swap(t, "error==(allow_mx_error&&selected_accepted_error(*f))",
             "error==((allow_mx_error&&selected_accepted_error(*f))||selected_reclaim_error(*f))")
    t = section(t, "            if(error){\n                need(lane==mx_lane", "        }\n        if(d.native_rsp_valid){", PHY_TERMINAL)
    t = section(t, "                if(f->media_error){\n                    need(selected_accepted_error",
                "                }else{\n                    f->returned=f->write?Beat{}:backing.at(f->beat);"
                "f->finished=true;", NATIVE_TERMINAL)
    t = section(t, "                    if(p->media_error){\n                        need(c==MXPut",
                "                    p.reset();++guard_returns[c];", GUARD_TERMINAL)
    t = section(t, "            const bool write=c==BPut||c==RawPut||c==MXPut||c==DescPut;",
                "                need(frame_owed&&j.frame_issued==n+1,", GUARD_OFFER)
    t = swap(t, "                beat=mx_base/64;tag=1;mask=0xffffffffULL;data=mx_payload();",
             "                beat=mx_base/64;tag=j.identity+1;mask=0xffffffffULL;data=mx_payload();")
    t = swap(t, "            f->due=f->client==MXPut&&(f->phase_write||selected_phase(*f))?never:cycles+3;",
             """            observe_successor_write_issue(*f);
            const bool held_mx=f->client==MXPut&&(f->phase_write||selected_phase(*f));
            const bool held_cleanup=f->client==ReclaimPut&&f->phase_write
                &&f->beat==reclaim_beats[cut==MxCut::WriteB1?1:3];
            f->due=held_mx||held_cleanup?never:cycles+3;""")
    t = swap(t, "&&backing[raw_base/64]==final_raw_beat()&&backing[mx_base/64]==initial_memory(mx_base/64),",
             "&&backing[raw_base/64]==final_raw_beat()&&backing[mx_base/64]==mx_preimage(),")
    t = swap(t, """            if(d.prep_rsp_fire){need(d.prep_rsp_ready,"false prep receipt edge");++j.prep_rsp;j.prep_rsp_cycle=cycles;}
        }else need(!d.prep_rsp_fire,"fabricated AF4S publisher transfer");""",
             """            if(d.prep_rsp_fire){need(d.prep_rsp_ready,"false prep receipt edge");++j.prep_rsp;j.prep_rsp_cycle=cycles;}
        }else need(!d.prep_rsp_fire,"fabricated AF4S publisher transfer");
        need(bool(d.mx_write_fault_fire)==bool(d.prep_rsp_fire&&failing()&&failed_write()),
             "passive seam classified matching physical WRITE incorrectly or authorized initial READ error");
        if(d.mx_write_fault_fire)++witness_count;""")
    t = swap(t, """            need(j&&!j->cmd&&d.cmd_valid&&d.cmd_ready&&d.cmd_epoch==j->epoch()
                 &&!d.scratch_lease_active&&!d.host_bind_fire&&!d.lease_active,""",
             """            need(j&&!j->cmd&&d.cmd_valid&&d.cmd_ready&&d.outer_fresh&&d.cmd_epoch==j->epoch()
                 &&d.cmd_seq[0]==j->member[0].seq()&&d.cmd_seq[1]==j->member[1].seq()
                 &&!d.cmd_phase[0]&&!d.cmd_phase[1]&&d.cmd_source_addr==source&&d.cmd_source_bytes==frame.size()
                 &&!d.scratch_lease_active&&!d.host_bind_fire&&!d.lease_active,""")
    t = swap(t, "        if(j&&j->cmd&&!d.cmd_fire&&!j->scratch_releases)\n",
             """        if(j&&j->cmd&&!d.cmd_fire)
            need(d.outer_epoch_floor==j->epoch()&&d.outer_seq_floor[0]==j->member[0].seq()
                 &&d.outer_seq_floor[1]==j->member[1].seq(),"outer watermark changed without distinct real admission");
        if(j&&j->cmd&&!d.cmd_fire&&!j->scratch_releases&&!(j==&job&&reclaim_release_at!=never))
""")
    t = swap(t, "        if(d.scratch_release_fire) {\n", "        if(d.normal_release_fire) {\n")
    t = swap(t, "             &&!d.group_retire_fire&&!d.scratch_release_fire\n",
             "             &&!d.group_retire_fire&&!d.normal_release_fire\n")
    t = swap(t, "    void tick() {\n", OWNER_OBSERVATION+"\n    void tick() {\n")
    t = swap(t, "            const bool owned_quarantine=failing()&&j&&(d.raw_valid||j->raw!=0);",
             "            const bool owned_quarantine=failing()&&reclaim_release_at==never&&j&&(d.raw_valid||j->raw!=0);")
    t = swap(t, "                 &&!d.group_quarantined&&!d.service_protocol_fault,",
             "                 &&!d.group_quarantined&&!d.service_protocol_fault&&!d.reclaim_protocol_fault&&!d.mx_witness_ambiguous,")
    t = swap(t, "            observe_owners(j);\n", "            observe_owners(j);\n            observe_reclaim();\n")
    t = section(t, "    void start_job(Job& j) {", "        until([&]{return owed_mx_write()!=nullptr;}",
                """    void configure_members(Job& j) {
        for(unsigned r=0;r<2;++r){
            j.member[r].role=r;j.member[r].group=j.identity;
            d.sink_ready[r]=0;d.txbar_allow[r]=0;d.board_attest[r]=31;
            d.program_ack_allow[r]=0;d.owner_drain_allow[r]=0;
            d.drain_epoch[r]=j.epoch();d.drain_seq[r]=j.member[r].seq();
        }
    }
    void poison_consumed_command() {
        d.cmd_valid=0;d.cmd_source_addr=0x740;d.cmd_source_bytes=24;d.cmd_epoch^=0x80000000u;
        for(unsigned r=0;r<2;++r){d.cmd_seq[r]^=0x01000000u;d.cmd_phase[r]^=1;}
        settle();
    }
    void start_job(Job& j) {
        configure_members(j);
        active=&j;d.raw_ready=0;offer(j.identity);d.cmd_valid=1;
        until([&]{return j.cmd==1;},"legal AF4S host command never booked an independent private image lease");
        poison_consumed_command();
    }
    void run_job(Job& j) {
        start_job(j);run_admitted(j);
    }
    void run_admitted(Job& j) {
""")
    t = swap(t, "need(f&&f->due==never&&f->tag==1&&f->strobe==0xffffffffULL&&f->merged==final_mx_beat()",
             "need(f&&f->due==never&&f->tag==j.identity+1&&f->strobe==0xffffffffULL&&f->merged==final_mx_beat()")
    t = swap(t, "&&rmw_reads[MXPut]==1&&!rmw_writes[MXPut]&&backing[mx_base/64]==initial_memory(mx_base/64)",
             "&&rmw_reads[MXPut]==1&&!rmw_writes[MXPut]&&backing[mx_base/64]==mx_preimage()")
    t = swap(t, "        offer(true);settle(); // Never assert VALID for the prospective successor.",
             "        offer(j.identity+1,true);settle(); // Observation only; no extra command is offered.")
    t = section(t, "        // The same producer keeps one immutable, genuinely VALID candidate\n",
                "    void check_vector() {", RECOVERY_FLOW)
    final = "    explicit Bench(MxCut mode): cut(mode) {}\n"
    if t.count(final)!=1:
        raise ValueError("P88 public driver tail anchor changed")
    t = t[:t.index(final)] + HEALTHY_RUN
    return t.encode("utf-8")


def derive(source: bytes) -> bytes:
    result = project(source)
    if len(result) != OUTPUT_BYTES or hashlib.sha256(result).hexdigest() != OUTPUT_SHA256:
        raise ValueError("projected P89 C++ does not match the sealed fixture receipt")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("p88_cpp", type=Path, help=f"path to the exact {SOURCE_NAME}")
    parser.add_argument("out_dir", type=Path, nargs="?", help="fresh directory for the single generated C++ driver")
    parser.add_argument("--check", action="store_true", help="validate deterministic projection without writing")
    args = parser.parse_args()
    if args.check == (args.out_dir is not None):
        parser.error("set exactly one of a new output directory or --check")
    result = derive(args.p88_cpp.read_bytes())
    if not args.check:
        args.out_dir.mkdir(exist_ok=False)
        with (args.out_dir / OUTPUT_NAME).open("xb") as output:
            output.write(result)
    print(f"{OUTPUT_SHA256} {OUTPUT_BYTES} {OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
