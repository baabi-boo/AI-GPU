#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the guarded rank-five raw Snappy witness from the exact P72 stock fixture.

Run with the byte-exact generated P72 fixture directory and either a fresh
output directory or --check. Existing source and fixture files are immutable.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

P72_SOURCE = "c67139bd0bbc7ac3ec91540aa353faeb842b625d"
P72_TREE = "658cabfd6c32d02e0392b480886e097da6c3fe0c"
TOP = "tb_dxa_v2_rv64_guarded_role_pair_exec_tile"
INPUTS = {
    f"{TOP}_top.sv": "fc9a044eabfd0bad283e347a0ddadd937e2204bbbac29280ed5dc8553f999dd4",
    f"{TOP}.cpp": "c103e43fe9250e9e15ae565b2dbe66d2bc019fbd6ba29eef2e2a5487a746501f",
}


def once(text: str, before: str, after: str) -> str:
    if text.count(before) != 1:
        raise ValueError(f"base anchor moved or is ambiguous: {before.splitlines()[0]!r}")
    return text.replace(before, after, 1)


def span(text: str, first: str, following: str, after: str) -> str:
    if text.count(first) != 1 or text.count(following) != 1:
        raise ValueError(f"base span moved: {first!r} -> {following!r}")
    a, b = text.index(first), text.index(following)
    if a >= b:
        raise ValueError("reversed frozen fixture span")
    return text[:a] + after + text[b:]


def derive_sv(text: str) -> str:
    # Only the ordinary trusted bind values and passive observations change.
    text = once(text, "    output wire [7:0]  child_extent0,\n",
                "    output wire [7:0]  child_extent0,\n"
                "    output wire [39:0] child_extents,\n"
                "    output wire [1:0] child_swizzle,\n"
                "    output wire child_im2col,\n")
    text = once(text,
                "    assign child_extent0 = u_exec_tile.u_fabric.u_tile.u_pair.u_service.dxa_cmd_extent[0];",
                """    assign child_extent0 = u_exec_tile.u_fabric.u_tile.u_pair.u_service.dxa_cmd_extent[0];
    assign child_extents = u_exec_tile.u_fabric.u_tile.u_pair.u_service.dxa_cmd_extent;
    assign child_swizzle = u_exec_tile.u_fabric.u_tile.u_pair.u_service.dxa_cmd_swizzle;
    assign child_im2col = u_exec_tile.u_fabric.u_tile.u_pair.u_service.dxa_cmd_im2col;""")
    for old, new in (
        ('.INSTANCE_ID("native-p72-pair-exec-tile")', '.INSTANCE_ID("native-p84-pair-snappy")'),
        (".bind_rank(3'd1)", ".bind_rank(3'd5)"),
        (".bind_elem_log2(2'd3)", ".bind_elem_log2(2'd0)"),
        (".bind_extent(40'd6)", ".bind_extent(40'h0302020202)"),
        (".bind_swizzle('0)", ".bind_swizzle(2'd1)"),
        (".bind_codec('0)", ".bind_codec(2'd1)"),
    ):
        text = once(text, old, new)
    return text


CONSTANTS = r"""constexpr unsigned input_bytes=30,rank=5,element_log2=0,codec_snappy=1,dst_swizzle=1;
constexpr unsigned lmem_base=0x160;
constexpr std::array<unsigned,5> extents{{2,2,2,2,3}};
constexpr Quad motif=0x80bd05e24ca67319ULL;
constexpr std::array<Quad,2> tail{{0x51c67d2210e94fb3ULL,0xdd6237fc03a4895aULL}};
constexpr Quad decoded_word(unsigned i){return i<4?motif:tail[i-4];}
constexpr Byte decoded(unsigned i){return Byte(decoded_word(i/8)>>(8*(i%8)));}
constexpr unsigned physical_offset(unsigned i){return i<32?i:i^16u;}
constexpr unsigned probe(unsigned r){return lmem_base+physical_offset(r?32:0);}
constexpr Quad stock_probe(unsigned r){return r?tail[0]:motif;}
constexpr Quad footprint_mask=0xffff0000ffffffffULL;
constexpr unsigned DE_ERROR=5,DISTANCE=3,CTA_TRANSFER=2,ROLE_TRANSFER=3;
static_assert(extents[0]*extents[1]*extents[2]*extents[3]*extents[4]==width
              &&probe(0)==0x160&&probe(1)==0x190);
"""

FRAMES = r"""constexpr std::array<std::array<Byte,input_bytes>,2> frames{{
    // Raw Snappy: decoded-size varint 48, literal8, overlapping COPY2 24/8,
    // literal16. The reference above does not read these encoded bytes.
    {0x30,0x1c,0x19,0x73,0xa6,0x4c,0xe2,0x05,0xbd,0x80,0x5e,0x08,0x00,0x3c,0xb3,
     0x4f,0xe9,0x10,0x22,0x7d,0xc6,0x51,0x5a,0x89,0xa4,0x03,0xfc,0x37,0x62,0xdd},
    // A clean HBM packet with an invalid offset in the first tag, before
    // any literal. The real decoder must drain its remaining offered bytes.
    {0x30,0x02,0x00,0x00,0xa5,0xb2,0xbf,0xcc,0xd9,0xe6,0xf3,0x00,0x0d,0x1a,0x27,
     0x34,0x41,0x4e,0x5b,0x68,0x75,0x82,0x8f,0x9c,0xa9,0xb6,0xc3,0xd0,0xdd,0xea}
}};
constexpr Byte frame(unsigned j,unsigned off){return frames.at(j).at(off);}
static_assert(frame(0,11)==8&&frame(0,29)==0xdd&&frame(1,1)==2&&!frame(1,2)&&!frame(1,3)
              &&addr(0)+reads[2].off==0x50280&&addr(1)+reads[2].off==0x50300
              &&beat_of(addr(0))==0x1409&&beat_of(addr(0)+29)==0x140a
              &&beat_of(addr(1))==0x140b&&beat_of(addr(1)+29)==0x140c);
"""

BANK_CHECK = r"""    void banks(Job& j) {
        need(!(d.bank_valid&2)&&!(d.bank_fire&2)&&(!d.bank_fire||d.bank_fire==1||d.bank_fire==4),
             "unselected physical CTA slot1 or simultaneous writes on sparse allowed slots");
        need(d.bank_fire==(d.bank_valid&d.bank_ready),"stock SRAM edge differs from actual allowed bank handshake");
        if(j.malformed()) need(!d.bank_valid&&!d.bank_fire&&!d.commit_valid,"malformed Snappy emitted a stock bank offer or commit");
        if(d.commit_valid) {
            need(j.commits<j.n_banks&&!d.commit_error&&d.commit_slot==2*(j.commits%2),
                 "actual engine commit did not follow corresponding bank acceptance");
            if(d.commit_ready) ++j.commits;
        }
        for(unsigned c=0;c<3;++c) {
            if(bit(d.bank_valid,c)) {
                const unsigned elem=j.n_banks/2, delta=physical_offset(elem);
                const unsigned address=lmem_base+delta, off=address%32;
                need(!j.malformed()&&j.child==1&&j.n_banks<j.bank_total()&&c==2*(j.n_banks%2)&&delta<64
                     &&d.bank_row[c]==address/32&&d.bank_strobe[c]==(Word(1)<<off)
                     &&unpack<32>(d.bank_data[c])[off]==decoded(elem)&&j.decoded_bytes>=elem+1
                     &&!(j.footprint[c]&(Quad(1)<<delta)),
                     "real bank offer changed rank-five swizzled physical offset, literal/copy byte or one-byte strobe");
                if(bit(d.bank_fire,c)) {
                    need(d.bank_mask[c]==1u<<(off/8),"stock SRAM write-enable did not spend exactly the chosen byte's word");
                    j.footprint[c]|=Quad(1)<<delta;
                    ++j.n_banks; ++j.banks[c];
                }
            }
            if(!bit(d.bank_fire,c)) need(!d.bank_mask[c],"unaccepted or unselected stock bank write");
        }
    }
"""

TRANSFER_CHECK = r"""    void transfer(Job& j) {
        if(d.child_fire) {
            constexpr Quad extent_record=0x0302020202ULL;
            need(j.child_job()&&j.launches==1&&!j.child&&j.guard_done==4&&d.child_tag==j.epoch()
                 &&d.child_source==addr(j.index)&&d.child_mask==selected&&d.child_input_bytes==input_bytes
                 &&d.child_expected==width&&d.child_rank==rank&&d.child_extent0==extents[0]
                 &&d.child_extents==extent_record&&d.child_elem==element_log2&&d.child_swizzle==dst_swizzle
                 &&!d.child_im2col&&d.child_codec==codec_snappy&&d.child_decompress,
                 "genuine metadata child lost the rank-five axes, bound source, mode or sparse accepted owner");
            ++j.child;
        }
        if(d.decoder_req_valid) {
            need(j.child==1&&!j.decode_launch&&d.decoder_codec==codec_snappy
                 &&d.decoder_input_count==input_bytes&&d.decoder_output_count==width,
                 "wrong actual raw Snappy decoder admission");
            if(d.decoder_req_ready) ++j.decode_launch;
        }
        if(d.src_valid) {
            need(j.decode_launch==1&&j.requests==j.returned&&j.requests<j.n_reads()
                 &&d.src_addr==addr(j.index)+reads.at(j.requests).off&&d.src_size==reads.at(j.requests).size,
                 "actual raw source read skipped its exact aligned bounded input slice");
            if(d.src_ready) ++j.requests;
        }
        if(d.src_rsp_valid) {
            need(j.requests==j.returned+1&&j.returned<j.n_reads()&&j.guard_done>=j.returned+5,
                 "unsolicited real input result");
            const auto slice=reads.at(j.returned); Quad expected=0;
            for(unsigned i=0;i<(1u<<slice.size);++i) expected|=Quad(frame(j.index,slice.off+i))<<(8*i);
            need(!d.src_error&&!d.src_corrected&&!d.feed_error&&d.src_value==expected,
                 "codec rejection was not isolated from clean, exact real HBM data");
            if(d.src_rsp_ready){++j.returned;j.read_bytes+=1u<<slice.size;}
        }
        if(d.decoder_in_valid) {
            need(j.bytes_fed<j.read_bytes&&d.decoder_input==frame(j.index,j.bytes_fed),
                 "actual decoder consumed a byte outside its matched, clean protected input");
            if(d.decoder_in_ready) ++j.bytes_fed;
        }
        need(!d.feed_error,"genuine codec classification was substituted with an HBM feed error");
        if(d.decoder_out_valid) {
            need(!j.malformed()&&j.decoded_bytes<width&&d.decoder_output==decoded(j.decoded_bytes)
                 &&bool(d.decoder_last)==(j.decoded_bytes+1==width),
                 "raw Snappy produced a wrong overlapping-copy byte, wrong last, or malformed output");
            if(d.decoder_out_ready) ++j.decoded_bytes;
        }
        if(d.decoder_done_valid) {
            need(!j.codec_done&&j.bytes_fed==input_bytes&&j.returned==reads.size()
                 &&j.decoded_bytes==j.count(0)&&d.decoder_error==j.codec(),
                 "decoder did not drain the complete real input or lost its exact DISTANCE/OK diagnostic");
            if(d.decoder_done_ready) ++j.codec_done;
        }
        if(d.engine_terminal_fire) {
            need(j.child==1&&!j.engine&&d.engine_tag==j.epoch()&&d.engine_mask==selected
                 &&d.engine_status==j.engine_status()&&d.engine_codec==j.codec()
                 &&j.n_banks==j.bank_total()&&j.commits==j.n_banks&&j.codec_done==1
                 &&d.engine_bytes[0]==j.count(0)&&!d.engine_bytes[1]&&d.engine_bytes[2]==j.count(2),
                 "actual engine status, codec status and per-recipient physical counts did not reconcile");
            ++j.engine;
        }
        need(!(d.source_event_valid&2)&&!(d.source_event_ready&2),"role projector accepted outside mask101");
        for(unsigned c=0;c<3;c+=2) if(bit(d.source_event_valid,c)) {
            need(j.armed()&&j.engine==1&&!bit(j.physical_events,c)
                 &&d.source_event_tag[c]==j.epoch()&&d.source_event_outcome[c]==j.outcome()
                 &&d.source_event_bytes[c]==j.count(c)&&j.banks[c]==j.count(c),
                 "genuine multicast event changed its epoch, accepted footprint or per-role bytes");
            if(bit(d.source_event_ready,c)) j.physical_events|=1u<<c;
            else ++j.source_hold;
        }
        if(d.agg_native_valid) {
            need(j.child_job()&&j.engine==1&&!j.aggregate&&j.physical_events==selected
                &&d.agg_tag==j.epoch()&&d.agg_mask==selected&&d.agg_notified==j.physical_events
                &&d.agg_outcome==j.outcome()&&d.agg_status==j.engine_status()&&d.agg_codec==j.codec()
                &&d.agg_bytes[0]==j.count(0)&&!d.agg_bytes[1]&&d.agg_bytes[2]==j.count(2),
                "genuine P9 aggregate changed events, codec terminal or independently paid logical bytes");
            if(d.agg_native_fire) ++j.aggregate;
        }
    }
"""

RUN = r"""    void run_malformed(Job& j) {
        begin_job(j);
        // Prevent a false early terminal by withholding the real last
        // accepted compressed-read return, on the original lower token.
        until([&]{return held_physical(2);},"malformed clean-media packet did not incur its real final protected READ");
        const auto& pending=*flights[2];
        const auto token=pending.lower->token;
        need(pending.beat==beat_of(addr(j.index)+reads.back().off)&&!pending.write&&!pending.lower->write
             &&pending.old==provisioned(pending.beat)&&backing.at(pending.beat)==pending.old,
             "drain hold did not use the original clean source bytes and real final lower tag");
        for(unsigned k=0;k<hold;++k) {
            need(held_physical(2)&&flights[2]->lower->token==token&&!d.phy_cpl_error
                 &&j.requests==5&&j.returned==4&&j.guard_done==8&&j.bytes_fed==28&&j.read_bytes==28
                 &&!j.decoded_bytes&&!d.decoder_done_valid&&!d.bank_valid&&!d.engine_terminal_fire
                 &&!d.terminal_valid&&!d.source_event_valid&&!d.raw_valid,
                 "clean-media tail hold lost real source debt or fabricated a terminal/lane output");
            ++bad_tail_hold; tick();
        }
        release_bad_tail=true;
        flights[2]->lower->due=cycles+1;
        until([&]{return j.member[0].status_read==1&&j.member[1].status_read==1&&d.group_quarantined;},
              "both real stock roles did not read their own typed transfer failure");
        for(unsigned r=0;r<2;++r) finish_member(j,r); // Real failure diagnostic SD, ACK, EXIT and independent DCR/drain.
        until([&]{return d.raw_valid;},"failed pair did not expose final owned typed receipt after both actual member completions");
        for(unsigned k=0;k<hold;++k) {
            need(d.raw_valid&&!d.rsp_success&&d.group_quarantined&&!d.submit_ready&&!d.group_retire_fire
                 &&raw_terminal()==expected_terminal(j)&&d.member_lease[0]&&d.member_lease[1],
                 "failed typed receipt was unstable, successful, or presented a reusable lease");
            ++bad_host_hold;tick();
        }
        d.raw_ready=1;until([&]{return j.raw==1;},"failed typed group receipt not taken exactly once");
        d.raw_ready=0;
        offer(2);settle(); // An unaccepted valid next epoch; no reset or physical source reseed.
        for(unsigned k=0;k<hold;++k) {
            need(d.group_quarantined&&d.lease_active&&d.lease_epoch==j.epoch()
                 &&d.member_lease[0]&&d.member_lease[1]&&!d.submit_ready&&!d.host_bind_fire
                 &&!d.group_retire_fire&&!d.raw_valid&&!d.guard_req_valid&&!d.bank_valid
                 &&!d.source_event_valid&&!d.tile_faults,
                 "accepting failed raw receipt reclaimed, reused, or relaunched quarantined stock ownership");
            ++blocked_reuse;tick();
        }
        d.submit_valid=0;
        for(unsigned r=0;r<2;++r) {
            const auto& m=j.member[r];
            need(m.admitted==1&&m.claimed==1&&m.expect_write==1&&m.arrival_write==1&&m.posted==1
                 &&m.seq_read==1&&m.status_read==1&&m.pc_hits[fail_i]==1&&m.pc_hits[exit_i]==1
                 &&!m.pc_hits[wait_i]&&!m.pc_hits[local_i]&&!m.waiter&&!m.wait_write&&!m.tx_offer&&!m.tx_write
                 &&!m.wakes&&!m.local_reads&&!m.local_returns&&m.firmware_out==1&&m.ack_accepted==1
                 &&m.exit_returns==1&&m.backing_writes==1&&m.ordinary_loads==1&&m.ordinary_returns==1
                 &&m.dcr_receipts==1&&m.owner_drains==1&&m.mailbox_releases==1&&m.member_done==1
                 &&d.member_quarantine[r]&&recovered_output[j.index][r]==m.typed()
                 &&!ip[r]&&!dp[r]&&!local_tag[r]&&!ordinary_posted[r],
                 "failed real firmware borrowed a WAIT/wake/LMEM success or lost private diagnostic and matching ACK");
        }
        need(j.host==1&&j.launches==1&&j.child==1&&j.guard==j.n_guard()&&j.guard_done==j.n_guard()
             &&j.returned==5&&j.decode_launch==1&&j.bytes_fed==input_bytes&&!j.decoded_bytes&&j.codec_done==1
             &&j.engine==1&&j.aggregate==1&&j.physical_events==5&&j.relays==3&&j.results==3&&j.terminal&&j.raw==1
             &&!j.n_banks&&!j.commits&&j.footprint==std::array<Quad,3>{}&&!j.group_retires,
             "zero-output clean-media error did not close exact Snappy/CTA/P41 ledgers");
        active=nullptr;
    }
public:
    void run() {
        cold_boot();
        auto& good=jobs[0]; auto& bad=jobs[1];
        run_job(good);
        need(good.child==1&&good.decode_launch==1&&good.bytes_fed==input_bytes&&good.decoded_bytes==width
             &&good.codec_done==1&&good.engine==1&&good.aggregate==1
             &&good.footprint==std::array<Quad,3>{footprint_mask,0,footprint_mask}
             &&good.bank_total()==96&&good.n_banks==96,
             "successful epoch lost exact compressed counts or sparse swizzled footprint");
        need(d.runtime_ready&&d.boot_mounted&&!d.group_quarantined&&!d.lease_active
             &&backing.at(6)==descriptor(0,0)&&backing.at(7)==descriptor(0,1),
             "successful epoch did not leave its exact paid descriptor and truly retired ownership");
        // The admission is context-aware even when VALID=0. The just-used
        // epoch, member sequences and phase are not eligible for another bind.
        need(!d.submit_valid&&d.submit_epoch==good.epoch()&&!d.submit_ready&&!d.host_bind_fire,
             "a physically retired epoch was incorrectly offered permission to replay");
        configure_submit(bad.index);
        settle();
        until([&]{return d.submit_ready&&d.bind_ranges_ok;},
              "fresh epoch, member sequences and physical phase did not qualify after atomic retirement");
        need(!d.submit_valid&&!d.host_bind_fire&&!d.lease_active,
             "fresh context readiness spent an unoffered publication");
        run_malformed(bad);
        const unsigned fetches=i_guard_paid[0]+i_guard_paid[1];
        need(boot_starts_total==1&&boot_frames_total==boot_beats.size()&&boot_receipts_total==1&&mounts_total==1
             &&live_handoffs==1&&guard_transfers==guard_returns&&guard_transfers[boot_client]==2*boot_beats.size()
             &&guard_transfers[0]==4&&guard_transfers[1]==4&&guard_transfers[2]==10
             &&guard_transfers[3]==4&&guard_transfers[4]==4
             &&guard_transfers[first_i_client]==i_guard_paid[0]&&guard_transfers[first_i_client+1]==i_guard_paid[1]
             &&i_req==i_ret&&i_ret==fetches+4&&d_req==d_ret
             &&phy_reads==fetches+46&&phy_writes==32&&native_retire==fetches+78
             &&paid_backing_stores==4&&masked_reads==std::array<unsigned,2>{2,2}
             &&cold_refused==hold&&boot_waits>hold&&receipt_waits>=hold&&first_fetch_hold==hold&&exit_hold==4*hold
             &&bad_tail_hold==hold&&bad_host_hold==hold&&blocked_reuse==hold
             &&good.group_retires==1&&!bad.group_retires&&d.runtime_ready&&d.boot_mounted&&d.group_quarantined,
             "same unreset cold model did not reconcile individual PHY debt, stock transport, and group lifetime");
        for(unsigned beat:boot_beats) if(beat>=0x1400)
            need(backing.at(beat)==provisioned(beat),"actual fetch/decode modified an immutable booted packet or instruction");
        need(backing.at(6)==descriptor(1,0)&&backing.at(7)==descriptor(1,1),
             "fresh metadata publication did not commit its own exact LE128 descriptor");
        std::cout<<"PASS dxa_v2_rv64_guarded_role_pair_exec_snappy checks="<<checks<<" cycles="<<cycles
            <<" boots="<<boot_starts_total<<" boot_frames="<<boot_frames_total<<" boot_receipts="<<boot_receipts_total
            <<" mounts="<<mounts_total<<" registered_handoffs="<<live_handoffs<<" stock_i_reads="<<fetches
            <<" good_epoch="<<good.epoch()<<" bad_epoch="<<bad.epoch()
            <<" source_reads_good="<<good.returned<<" source_reads_bad="<<bad.returned
            <<" good_codec_in="<<good.bytes_fed<<" good_codec_out="<<good.decoded_bytes
            <<" bad_codec_in="<<bad.bytes_fed<<" bad_codec_out="<<bad.decoded_bytes
            <<" good_bank="<<good.n_banks<<" good_commit="<<good.commits<<" bad_bank="<<bad.n_banks
            <<" good_footprint0="<<good.footprint[0]<<" good_footprint2="<<good.footprint[2]
            <<" peer_wait_code_hold="<<good.member[0].peer_held<<" bad_tail_hold="<<bad_tail_hold
            <<" good_wakes="<<good.member[0].wakes+good.member[1].wakes
            <<" bad_wakes="<<bad.member[0].wakes+bad.member[1].wakes
            <<" good_lmem_reads="<<good.member[0].local_returns+good.member[1].local_returns
            <<" bad_lmem_reads="<<bad.member[0].local_returns+bad.member[1].local_returns
            <<" real_native="<<native_retire<<" phy_reads="<<phy_reads<<" phy_writes="<<phy_writes
            <<" good_group_retires="<<good.group_retires<<" bad_group_retires="<<bad.group_retires
            <<" bad_host_hold="<<bad_host_hold<<" blocked_reuse="<<blocked_reuse<<"\n";
        d.final();
    }
"""


def derive_cpp(text: str) -> str:
    def edit(old: str, new: str) -> None:
        nonlocal text
        text = once(text, old, new)

    edit("// Actual P72 exec tile. Two immutable firmware images, ordinary seeds and payload arrive through boot client 5.",
         "// P84 uses one exact cold boot for sequential good and malformed rank-five raw Snappy epochs.")
    text = span(text, "constexpr unsigned row_base(unsigned)",
                "// Architectural RV64 instructions", CONSTANTS)
    text = span(text, "constexpr Byte frame(unsigned", "template<std::size_t N> Quad le", FRAMES)
    edit("""    void offer(unsigned j) {
        d.submit_valid=1; d.submit_case=j; d.submit_epoch=epochs.at(j);
        for(unsigned r=0;r<2;++r){d.submit_seq[r]=seq_for(j,r); d.submit_phase[r]=j&1;}
    }""", """    void configure_submit(unsigned j) {
        d.submit_case=j; d.submit_epoch=epochs.at(j);
        for(unsigned r=0;r<2;++r){d.submit_seq[r]=seq_for(j,r); d.submit_phase[r]=j&1;}
    }
    void offer(unsigned j) {
        configure_submit(j);
        d.submit_valid=1;
    }""")
    edit("    if(i==28) return sd(12,28,sink_imm(r));", """    if(i==local_i) return ld(12,9,probe(r));
    if(i==28) return sd(12,28,sink_imm(r));""")
    edit("    d[0]=0x44; d[1]=0x58; d[2]=0x41; d[3]=0x32; d[4]=1; d[5]=1; d[6]=3; d[7]=8;",
         """    d[0]=0x44; d[1]=0x58; d[2]=0x41; d[3]=0x32; d[4]=1; d[5]=rank;
    d[6]=element_log2; d[7]=dst_swizzle | 8u | (codec_snappy<<4);""")
    edit("    d[26]=6; d[94]=48; d[98]=30;", """    for(unsigned axis=0;axis<extents.size();++axis)
        d[26+2*axis]=Byte(extents[axis]); // high bytes remain canonical zero
    d[94]=width; d[98]=input_bytes;""")
    edit("""    bool media_error() const {return group==2;}
    Word seq() const {return seq_for(group,role);}
    unsigned count(unsigned) const {return media_error()?32:48;}
    Quad typed() const {return (Quad(media_error()?3:0)<<32)|count(0);}
    Quad output() const {return media_error()?typed():motifs[group];}""", """    bool malformed() const {return group==1;}
    Word seq() const {return seq_for(group,role);}
    unsigned count(unsigned) const {return malformed()?0:width;}
    Quad typed() const {return (Quad(malformed()?DE_ERROR:0)<<32)|count(0);}
    Quad output() const {return malformed()?typed():stock_probe(role);}""")
    edit("""    bool media_error() const {return index==2;}
    unsigned n_reads() const {return media_error()?3:5;}
    unsigned n_guard() const {return child_job()?4+n_reads():0;}
    unsigned count(unsigned c) const {return c==1?0:media_error()?32:48;}
    unsigned bank_total() const {return (count(0)+count(2))/8;}
    unsigned outcome() const {return media_error()?2:0;}
    unsigned engine_status() const {return media_error()?3:0;}
    unsigned pub_status() const {return 0;}
    unsigned kind() const {return media_error()?3:0;}""", """    bool malformed() const {return index==1;}
    unsigned n_reads() const {return reads.size();}
    unsigned n_guard() const {return 4+n_reads();}
    unsigned count(unsigned c) const {return c==1||malformed()?0:width;}
    unsigned bank_total() const {return count(0)+count(2);}
    unsigned outcome() const {return malformed()?CTA_TRANSFER:0;}
    unsigned engine_status() const {return malformed()?DE_ERROR:0;}
    unsigned codec() const {return malformed()?DISTANCE:0;}
    unsigned pub_status() const {return 0;}
    unsigned kind() const {return malformed()?ROLE_TRANSFER:0;}""")
    edit("    std::array<unsigned,3> banks{};", "    std::array<unsigned,3> banks{};\n    std::array<Quad,3> footprint{};")
    edit("    std::optional<Native> terminal;", "    std::optional<Native> terminal{};")
    edit("    unsigned live_handoffs=0,first_fetch_hold=0,exit_hold=0;",
         """    unsigned live_handoffs=0,first_fetch_hold=0,exit_hold=0;
    unsigned bad_tail_hold=0,bad_host_hold=0,blocked_reuse=0;
    bool release_bad_tail=false;""")
    edit("            if(a>=addr(0)&&a<addr(0)+30) bytes[i]=frame(0,unsigned(a)-addr(0));",
         """            for(unsigned j=0;j<frames.size();++j)
                if(a>=addr(j)&&a<addr(j)+input_bytes) bytes[i]=frame(j,unsigned(a)-addr(j));""")
    edit("            bool postpone=(client==3||client==4)&&n.write;",
         """            bool postpone=(client==3||client==4)&&n.write;
            if(client==2&&job&&job->malformed()&&!release_bad_tail
               &&job->requests==job->n_reads()&&f->beat==beat_of(addr(job->index)+reads.back().off))
                postpone=true;""")
    text = span(text, "    void banks(Job& j)", "    Native source_terminal()", BANK_CHECK+TRANSFER_CHECK)
    edit("j.armed()?selected:0,j.outcome(),j.engine_status(),0,0}",
         "j.armed()?selected:0,j.outcome(),j.engine_status(),j.codec(),0}")
    edit("&&d.role_event_bytes[r]==8*j.banks[c]", "&&d.role_event_bytes[r]==j.banks[c]")
    edit('                need(i<=exit_i&&i!=fail_i,"healthy actual firmware reached unexpected branch");',
         """                need(i<=exit_i&&(j->malformed()?(i<wait_i||i>=fail_i):i!=fail_i),
                     "real firmware fetched a trap or a success-only LD/WAIT in the failed epoch");""")
    edit("            const unsigned expected_word=((stock_lmem_base+0x160)>>3)&0xffff;",
         "            const unsigned expected_word=((stock_lmem_base+probe(r))>>3)&0xffff;")
    edit("d.local_rsp_data[r][0]==motifs[j->group]", "d.local_rsp_data[r][0]==stock_probe(r)")
    edit("j.n_banks==12&&j.commits==j.n_banks&&j.guard==9&&j.guard_done==9",
         "j.n_banks==j.bank_total()&&j.commits==j.n_banks&&j.guard==j.n_guard()&&j.guard_done==j.n_guard()")
    edit("code, ordinary seed or LZ4 frame escaped true physical boot provisioning",
         "code, ordinary seed or either exact Snappy frame escaped true physical boot provisioning")
    text = span(text, "public:\n    void run() {", "};\n}\nint main(int argc,char** argv) {", RUN)
    edit('std::cerr<<"dxa_v2_rv64_guarded_role_pair_exec_tile: "',
         'std::cerr<<"dxa_v2_rv64_guarded_role_pair_exec_snappy: "')
    expected_legacy_predicate_calls = 12
    if text.count("media_error()") != expected_legacy_predicate_calls:
        raise ValueError(f"legacy branch count moved: {text.count('media_error()')}")
    text = text.replace("media_error()", "malformed()")
    for obsolete in ("motifs[", "LZ4", "row_base(", "media_error()"):
        if obsolete in text:
            raise ValueError(f"unqualified legacy DV behavior remained: {obsolete}")
    return text


def digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def derive(directory: Path) -> dict[str, bytes]:
    snapshots: dict[str, str] = {}
    for name, expected in INPUTS.items():
        blob = (directory/name).read_bytes()
        actual = digest(blob)
        if actual != expected:
            raise ValueError(f"{name}: expected {expected}, got {actual}")
        snapshots[name] = blob.decode("utf-8")
    return {name: (derive_sv(text) if name.endswith(".sv") else derive_cpp(text)).encode("utf-8")
            for name, text in snapshots.items()}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline", type=Path, help="exact generated P72 fixture directory")
    p.add_argument("output", type=Path, nargs="?", help="fresh derived fixture directory")
    p.add_argument("--check", action="store_true", help="verify, derive and hash without writing")
    args = p.parse_args()
    if bool(args.check) == (args.output is not None):
        p.error("provide exactly one of --check and a fresh output directory")
    try:
        outputs = derive(args.baseline)
        if args.output is not None:
            args.output.mkdir()
            for name, data in outputs.items():
                with (args.output/name).open("xb") as f:
                    f.write(data)
        for name, data in outputs.items():
            print(f"{digest(data)} {len(data)} {name}")
    except (OSError, ValueError) as e:
        p.exit(1, f"derive P84 fixture: {e}\n")


if __name__ == "__main__":
    main()
