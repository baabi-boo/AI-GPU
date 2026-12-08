#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive an exact mounted P138 buffered-record fail-stop witness.

P136's actual post-write verification fault checker supplies the complete
directory/PHY ledger. Adapt it to P137's passive accepted buffer and raw
guarded request observations, without replacing the fault or fabricating
a response. The younger true intake is never charged to transport.
"""

import argparse
import hashlib
import json
from pathlib import Path

SOURCE_SHA = "ce12b9433d608757ee076c55651bfe932c9b1e9fb5e0a5d0ce1e25c9e36dc537"
SOURCE_GIT = "6d4356f02154cd4ac7901e0e512d7660c2237326"
FILENAME = "tb_p2_clean_paired_buffer_verify_fault.cpp"


def digests(raw: bytes) -> tuple[str, str]:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha256(raw).hexdigest(), hashlib.sha1(header + raw).hexdigest()


def project(raw: bytes) -> tuple[bytes, dict]:
    if digests(raw) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("input differs from the exact measured P136 R2 mounted driver")
    src = raw.decode("utf-8")
    edits: list[tuple[str, str]] = []

    def swap(before: str, after: str) -> None:
        nonlocal src
        if before == after or src.count(before) != 1:
            raise ValueError(f"nonunique or unchanged P136 source anchor: {before[:120]!r}")
        src = src.replace(before, after, 1)
        edits.append((before, after))

    def section(start: str, end: str, after: str) -> None:
        if src.count(start) != 1 or src.count(end) != 1:
            raise ValueError(f"nonunique P136 section {start!r} through {end!r}")
        lo = src.index(start)
        hi = src.index(end, lo + len(start))
        swap(src[lo:hi], after)

    swap("""// Fault the exact real post-write authority decode for a paired release.
// Keep the physical write and read, but do not earn a release or new data.
#include "Vtb_p2_clean_paired_release_guarded_rs_soc_top.h"
""","""// Accept a distinct-line request under real old transport, then park that
// home through the old paired release's actual selected post-write decode.
#include "Vtb_p2_clean_paired_buffer_guarded_rs_soc_top.h"
""")
    swap("    Vtb_p2_clean_paired_release_guarded_rs_soc_top d_;",
         "    Vtb_p2_clean_paired_buffer_guarded_rs_soc_top d_;")
    swap("constexpr Wide A = 0x2000, U = 0x2040, H = 0xffffffc0, FourGiB = UINT64_C(0x100000000);",
         "constexpr Wide A = 0x2000, U = 0x2040, B = 0x2080, H = 0xffffffc0, FourGiB = UINT64_C(0x100000000);")
    swap("const Beat data_a=pattern(0x29),data_u=pattern(0x69),data_h=pattern(0xc1);\n",
         """static_assert(home(B)==0&&(B>>7)!=(A>>7)&&stripe(B)==2&&dir_set(B)==1&&
              set(B)==1&&bank(B)==1&&bank_row(B)==4);
const Beat data_a=pattern(0x29),data_u=pattern(0x69),data_h=pattern(0xc1);
""")
    swap("enum class Kind { Fill, Hit, WarmAcquire, PairRelease, PairNotReader, PairUnverified, BadWideGet, BadUpperPut };",
         "enum class Kind { Fill, Hit, WarmAcquire, PairRelease, PairNotReader, PairUnverified, RetainedPending, BadWideGet, BadUpperPut };")
    swap("    Intake, Guard, MeshIn, MeshOut, SliceIn, OrderIssue, OrderAlloc,\n",
         "    Intake, BufferCapture, Guard, MeshIn, MeshOut, SliceIn, OrderIssue, OrderAlloc,\n")
    swap("    bool external_read() const { return kind==Kind::Fill; }\n",
         "    bool expected_buffer() const { return kind==Kind::RetainedPending; }\n"
         "    bool external_read() const { return kind==Kind::Fill; }\n")
    swap("    unsigned still_parked_after_pay=0;\n",
         """    unsigned still_parked_after_pay=0;
    unsigned pending_capture=0, pending_samples=0, pending_prewrite=0, pending_parked=0;
    unsigned pending_on_eject=0, pending_on_public_pay=0, last_pending_at=None;
""")
    swap("""        }
        d_.reset=0;d_.eval();
    }
""","""        }
        saved_b_meta_=actual_other_meta();
        saved_b_row_=unpack<72>(d_.h0_other_line_codeword);
        need(!saved_b_meta_.valid&&!saved_b_meta_.dirty,"reset left the untouched distinct-line metadata live");
        d_.reset=0;d_.eval();
    }
""")
    swap("    std::array<Meta,Ports> meta_shadow_{};\n",
         "    std::array<Meta,Ports> meta_shadow_{};\n"
         "    Meta saved_b_meta_{};\n"
         "    Code saved_b_row_{};\n"
         "    Trial* predecessor_=nullptr;\n")
    swap("    template<class F>void until(F f,const char* message) {\n",
         """    Meta actual_other_meta() const {
        return {d_.h0_other_meta_tag,d_.h0_other_meta_partition,d_.h0_other_meta_valid,
                d_.h0_other_meta_dirty,d_.h0_other_meta_parity};
    }
    template<class F>void until(F f,const char* message) {
""")
    swap("    void core_intake();\n", "    void core_intake();\n    void buffered_edges();\n")
    swap("""    need(d_.core_busy==occupied_cores&&d_.accepted_local_hits==n_.guard,
         "real guarded owner or mesh accounting differs from earlier accepted edges");
""", """    need(d_.core_busy==occupied_cores&&d_.accepted_local_hits==n_.guard,
         "real guarded owner or mesh accounting differs from earlier accepted edges");
    need(actual_other_meta()==saved_b_meta_&&unpack<72>(d_.h0_other_line_codeword)==saved_b_row_,
         "queued distinct-line bank1 row4 or set1 metadata changed despite no activated transaction");
""")
    swap("""        if(t->legal()) {
            need(!slice_owned_[t->h],"fixture's legal request collided with another actual home owner");
            slice_owned_[t->h]=t;
            ++n_.legal;
        } else ++n_.rejected;
""","""        need(bit(d_.buffer_capture,c)==t->expected_buffer(),"actual core acceptance used the wrong buffered/direct cut");
        if(t->expected_buffer()) {
            need(t->legal()&&c==0&&t->addr==B&&t->h==0&&t->partition==1&&t->sector_mask==1&&t->op==GetS&&
                 predecessor_&&slice_owned_[0]==predecessor_&&prior(*predecessor_,Guard)&&
                 (predecessor_->addr>>7)!=(t->addr>>7)&&predecessor_->packet_id==t->packet_id&&
                 !predecessor_->seen(DirectoryWrite)&&!d_.dir_commit_write&&!d_.dir_parked&&!d_.slice_parked,
                 "genuine queue capture was not distinct same-home behind earlier guarded PUTS and before its write/park");
            mark(*t,BufferCapture);
            ++n_.pending_capture;
        } else if(t->legal()) {
            need(!slice_owned_[t->h],"fixture's routed request collided with another actual home owner");
            slice_owned_[t->h]=t;
        }
        if(t->legal())++n_.legal;
        else ++n_.rejected;
""")
    swap("void Bench::mesh_and_slice() {\n", """void Bench::buffered_edges() {
    // Check actual stock transport separately from P136's routed-result
    // ledger, which retains a pointer through public payment.
    unsigned transport=0;
    for(unsigned c=0;c<Ports;++c)if(const auto* t=core_owned_[c]) {
        if(t->legal()&&!t->expected_buffer()&&prior(*t,Intake)&&!t->seen(Eject))transport|=1u<<c;
    }
    need(d_.buffer_transport_owned==transport,"actual guard transport did not end on the exact registered ejection");
    auto* b=core_owned_[0];
    const bool reserved=b&&b->expected_buffer();
    const bool capture=reserved&&b->seen(BufferCapture)&&b->time[BufferCapture]==n_.cycles;
    const bool pending=reserved&&prior(*b,BufferCapture);
    need(!d_.buffer_promote&&d_.buffer_capture==unsigned(capture)&&d_.buffer_pending==unsigned(pending),
         "unexpected buffer promotion, capture, or loss of real accepted queued lifetime");
    if(!reserved)return;
    need(predecessor_&&b->seen(BufferCapture)&&!b->seen(Guard)&&!b->seen(MeshIn)&&!b->seen(SliceIn)&&
         !b->seen(OrderAlloc)&&!b->seen(StorageCmd)&&!b->seen(P2Req)&&!b->seen(Cas)&&!b->seen(DirCmd)&&
         !b->seen(Eject)&&!b->seen(PublicPay)&&
         !field<21>(d_.observed_guarded_request[0],658,1)&&!field<19>(d_.rsp_out[0],591,1)&&
         !bit(d_.actual_guarded_issue|d_.actual_mesh_req_in|d_.actual_core_ejection|d_.actual_public_payment,0),
         "queued B launched real guarded VALID/transport or received a fabricated/borrowed result");
    if(!pending)return;
    need(bit(d_.core_busy,0)&&!bit(d_.req_ready,0)&&!offers_[0]&&words<21>(d_.req_in[0])==ReqBits{}&&
         words<21>(d_.observed_buffered_request[0])==b->offer&&bit(d_.actual_saved_home,0)==bool(b->h),
         "stored queued original tuple withdrew or changed after real intake and producer deassertion");
    ++n_.pending_samples;
    n_.last_pending_at=n_.cycles;
    if(!predecessor_->seen(DirectoryWrite)&&!bit(d_.dir_commit_write,0))++n_.pending_prewrite;
    if(bit(d_.slice_parked,0))++n_.pending_parked;
    n_.pending_on_eject+=unsigned(bit(d_.actual_core_ejection,1));
    n_.pending_on_public_pay+=unsigned(bit(d_.actual_public_payment,1));
    if(prior(*predecessor_,PublicPay)) {
        need(!transport&&!slice_owned_[0]&&bit(d_.slice_parked,0)&&
             !(d_.actual_mesh_req_out|d_.actual_slice_accept|d_.actual_slice_response|
               d_.ord_req_take|d_.ord_issue_take|d_.dir_cmd_valid|d_.storage_cmd_valid|
               d_.endpoint_cmd_valid|d_.fg_req_valid|d_.commit_fire),
             "after true old public pay, parked queued B acquired new downstream work");
        ++n_.still_parked_after_pay;
    }
}
void Bench::mesh_and_slice() {
""")
    swap("        core_intake();\n        mesh_and_slice();\n","        core_intake();\n        buffered_edges();\n        mesh_and_slice();\n")
    swap("    need(c<Ports&&!offers_[c]&&id<256&&(addr==A||addr==U||addr==H),\n",
         """    need(c<Ports&&!offers_[c]&&id<256&&(addr==A||addr==U||addr==H||addr==B)&&
         ((addr==B)==(kind==Kind::RetainedPending)),
""")
    section('    phase_="one real paired write followed by selected same-way CE',
            "} // namespace\n\nint main(", """    phase_="guard-issue old paired PUTS, then capture true distinct-line B before the real write";
    auto& first=offer(1,A,VerifyFaultId,Kind::PairUnverified,{},BothPairs,Core0Pair);
    predecessor_=&first;
    until([&]{return first.seen(Guard);},"old core1 paired PUTS never actually guard-issued");
    need(prior(first,Guard)&&!first.seen(DirectoryWrite)&&n_.paired_dir_writes==0&&d_.buffer_transport_owned==2&&
         !d_.buffer_pending&&!d_.dir_parked&&!d_.slice_parked&&!core_owned_[0]&&low_dir()==both_owner,
         "ordinary older real transport was not active with idle peer and pre-write authority");
    auto& b=offer(0,B,first.packet_id,Kind::RetainedPending,{},0,0);
    for(unsigned wait=0;wait<Hold&&!b.seen(Intake)&&!first.seen(DirectoryWrite);++wait)tick();
    need(b.seen(Intake)&&b.seen(BufferCapture)&&b.time[Intake]==b.time[BufferCapture]&&
         first.time[Guard]<b.time[BufferCapture]&&!first.seen(DirectoryWrite)&&!d_.slice_parked&&
         core_owned_[0]==&b&&d_.buffer_pending==1&&d_.buffer_transport_owned==2&&
         words<21>(d_.observed_buffered_request[0])==b.offer,
         "B did not genuinely capture an exact same-home distinct-line record before the real older write and park");

    phase_="real post-write selected decoder CE parks H0 without spending the original queued B";
    until([&]{return first.held.has_value();},"post-write verification refusal did not expose original clean NACK");
    const auto written_unverified=low_dir();
    need(metadata_only(first)&&first.seen(DirectoryWrite)&&first.seen(VerifyResult)&&
         b.time[BufferCapture]<first.time[DirectoryWrite]&&
         first.time[DirectoryWrite]<first.time[VerifyRead]&&first.time[VerifyRead]<first.time[VerifyInput]&&
         first.time[VerifyInput]<first.time[VerifyResult]&&first.time[VerifyResult]<first.time[DirectoryPay]&&
         first.time[DirectoryPay]<first.time[OrderRetire]&&first.time[OrderRetire]<first.time[Eject]&&
         first.ord_slot<2&&!order_slot(d_.ord_active[0][first.ord_slot]).valid&&!first.seen(PublicPay)&&
         written_unverified==directory_code(Core0Pair)&&unchanged_residency()&&n_.paired_dir_writes==1&&
         n_.paired_dir_verified==0&&n_.fault_dir_pay==1&&n_.fault_status==DirUnverified&&
         n_.fault_way==low_way_&&n_.fault_dir_flags==5&&d_.dir_parked==1&&d_.slice_parked==1&&
         d_.buffer_pending==1&&!d_.buffer_transport_owned&&n_.pending_on_eject==1&&core_owned_[0]==&b,
         "actual one-time paired write did not yield type10/old ejection with only B still pending");
    const auto failed_head=*first.held;

    phase_="old exact held NACK pays independently while the real captured B remains pending and unissued";
    for(unsigned i=0;i<Hold;++i) {
        need(first.held&&*first.held==failed_head&&!first.seen(PublicPay)&&d_.buffer_pending==1&&
             core_owned_[0]==&b&&words<21>(d_.observed_buffered_request[0])==b.offer&&
             !d_.buffer_transport_owned&&low_dir()==written_unverified&&unchanged_residency(),
             "parked buffer or the original independently held terminal changed during backpressure");
        tick();
    }
    take(first,false);
    need(first.public_hold>=Hold&&first.time[Eject]<first.time[PublicPay]&&n_.pending_on_public_pay==1&&
         n_.fault_public_pay==1&&n_.fault_public_flags==0&&
         core_owned_[0]==&b&&!core_owned_[1]&&!slice_owned_[0]&&!slice_owned_[1]&&
         !order_slot(d_.ord_active[0][first.ord_slot]).valid,
         "old genuine NACK payment did not retire only its original owner with B still accepted");
    phase_="bounded post-payment fail-stop retains accepted B, its dropped producer, and zero new fabric debt";
    step(Hold);
    const auto final_row=low_dir();
    need(d_.buffer_pending==1&&!d_.buffer_promote&&!d_.buffer_transport_owned&&d_.core_busy==1&&
         core_owned_[0]==&b&&!core_owned_[1]&&!offers_[0]&&!offers_[1]&&
         !slice_owned_[0]&&!slice_owned_[1]&&!bit(d_.req_ready,0)&&d_.dir_parked==1&&d_.slice_parked==1&&
         words<21>(d_.req_in[0])==ReqBits{}&&words<21>(d_.observed_buffered_request[0])==b.offer&&
         !field<21>(d_.observed_guarded_request[0],658,1)&&!field<19>(d_.rsp_out[0],591,1)&&
         !b.seen(Guard)&&!b.seen(DirectoryWrite)&&!b.seen(PublicPay)&&
         final_row==written_unverified&&unchanged_residency()&&actual_other_meta()==saved_b_meta_&&
         unpack<72>(d_.h0_other_line_codeword)==saved_b_row_&&
         n_.fault_inputs==1&&n_.fault_decodes==1&&n_.fault_syndrome==DataBit0Syndrome&&
         fault_raw_ram_==DirectoryCode{0x8075,0xe8}&&fault_decoder_input_==DirectoryCode{0x8074,0xe8}&&
         fault_corrected_row_==fault_raw_ram_.word&&
         !awaiting_bank_[0]&&!awaiting_bank_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();}),
         "parked fail-stop lost the accepted packet, changed original raw content, or invented data/authority work");
    for(unsigned w=0;w<4;++w)
        need(actual_dir_code(d_.dir_ram_rows[0][w][dir_set(B)])==DirectoryCode{},
             "queued never-issued B altered an actual unused distinct-line directory way");
    need(init_rows_==std::array<unsigned,2>{8,8}&&order_retired_==std::array<unsigned,2>{6,1}&&
         n_.declarations==1&&n_.legal==8&&n_.rejected==0&&n_.core_in==8&&n_.core_out==7&&
         n_.guard==7&&n_.mesh_in==7&&n_.mesh_out==7&&n_.slice_in==7&&n_.slice_out==7&&n_.eject==7&&
         n_.order_issue==7&&n_.order_alloc==7&&n_.order_retire==7&&n_.mesh_same_node==3&&
         n_.storage==5&&n_.storage_results==5&&n_.p2==3&&n_.backing==3&&n_.foreground==3&&n_.typed_read==3&&
         n_.phy_reads==3&&n_.phy_pay==3&&!n_.phy_errors&&n_.read_lane_mask==11&&
         n_.bank_write==3&&n_.bank_read==2&&n_.bank_ack==5&&n_.shared==5&&n_.release_ack==0&&
         n_.release_nack==1&&n_.local_errors==0&&
         n_.dir_issue==7&&n_.dir_pay==7&&n_.lookup==7&&n_.lookup_words==28&&n_.verify_reads==6&&
         n_.verify_ok==5&&n_.dir_enc==6&&n_.dir_writes==6&&n_.paired_dir_writes==1&&n_.paired_dir_verified==0&&
         n_.dir_already==0&&n_.dir_denied==1&&n_.closed_hold>=Hold&&n_.held_a_phy==2*Hold&&
         n_.peer_before_lower_phy==1&&n_.pending_capture==1&&n_.pending_prewrite>0&&n_.pending_parked>Hold&&
         n_.pending_on_eject==1&&n_.pending_on_public_pay==1&&n_.still_parked_after_pay==Hold&&
         n_.last_pending_at>first.time[PublicPay]&&n_.pending_samples>n_.pending_parked&&
         high.time[PublicPay]<a.time[PhyPay]&&high.time[PublicPay]<b.time[BufferCapture],
         "accepted-only queued ownership did not reconcile with actual old unverified write and bounded retained state");
    std::cout<<"PASS p2_clean_paired_buffer_guarded_rs_soc_buffered_verify_fault"
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" declarations="<<n_.declarations
             <<" core_take="<<n_.core_in<<" core_pay="<<n_.core_out<<" routed="<<n_.guard
             <<" order_alloc="<<n_.order_alloc<<" order_retire="<<n_.order_retire<<" ejection="<<n_.eject
             <<" shared="<<n_.shared<<" paired_ack="<<n_.release_ack<<" partial_nack="<<n_.release_nack
             <<" partial_status="<<n_.partial_release_status
             <<" storage_take="<<n_.storage<<" storage_pay="<<n_.storage_results
             <<" p2_read="<<n_.p2<<" backing_read="<<n_.backing<<" foreground_read="<<n_.foreground
             <<" typed_read="<<n_.typed_read<<" phy_read="<<n_.phy_reads<<" phy_pay="<<n_.phy_pay
             <<" phy_read_lanes="<<n_.read_lane_mask<<" autonomous_refresh_lanes="<<n_.refresh_mask
             <<" bank_installs="<<n_.bank_write<<" warm_bank_reads="<<n_.bank_read
             <<" dir_take="<<n_.dir_issue<<" dir_pay="<<n_.dir_pay<<" dir_lookup="<<n_.lookup
             <<" dir_lookup_way_reads="<<n_.lookup_words<<" dir_write="<<n_.dir_writes
             <<" dir_verify_reads="<<n_.verify_reads<<" dir_verified="<<n_.verify_ok
             <<" paired_dir_writes="<<n_.paired_dir_writes<<" paired_dir_verified="<<n_.paired_dir_verified
             <<" dir_fault_status="<<n_.fault_status<<" dir_fault_way="<<n_.fault_way
             <<" dir_fault_flags="<<n_.fault_dir_flags<<" dir_fault_syndrome="<<n_.fault_syndrome
             <<" dir_fault_pay="<<n_.fault_dir_pay
             <<" fault_decoder_inputs="<<n_.fault_inputs<<" fault_decoder_returns="<<n_.fault_decodes
             <<" public_failure_pay="<<n_.fault_public_pay<<" public_failure_flags="<<n_.fault_public_flags
             <<" initial_core1_pair_row="<<initial_pair.word
             <<" pre_paired_row="<<both_owner.word<<" pre_paired_parity="<<unsigned(both_owner.parity)
             <<" verify_ram_word="<<fault_raw_ram_.word<<" verify_ram_parity="<<unsigned(fault_raw_ram_.parity)
             <<" verify_operand_word="<<fault_decoder_input_.word<<" verify_operand_parity="<<unsigned(fault_decoder_input_.parity)
             <<" verify_corrected_word="<<fault_corrected_row_<<" retained_row="<<final_row.word
             <<" retained_parity="<<unsigned(final_row.parity)
             <<" old_guard_issue_at="<<first.time[Guard]<<" b_accept_at="<<b.time[BufferCapture]
             <<" write_at="<<first.time[DirectoryWrite]<<" verify_read_at="<<first.time[VerifyRead]
             <<" decoder_sample_at="<<first.time[VerifyInput]<<" decode_return_at="<<first.time[VerifyResult]
             <<" dir_failure_pay_at="<<first.time[DirectoryPay]<<" h0_order_retire_at="<<first.time[OrderRetire]
             <<" h0_eject_at="<<first.time[Eject]<<" h0_failure_public_pay_at="<<first.time[PublicPay]
             <<" h0_public_hold="<<first.public_hold<<" parked_home_mask="<<unsigned(d_.slice_parked)
             <<" buffer_take="<<n_.pending_capture<<" buffer_promote_at_stop="<<unsigned(d_.buffer_promote)
             <<" buffered_mask_at_stop="<<unsigned(d_.buffer_pending)<<" busy_core_mask_at_stop="<<unsigned(d_.core_busy)
             <<" retained_b_addr="<<field<21>(d_.observed_buffered_request[0],584,48)
             <<" pending_samples="<<n_.pending_samples<<" pending_prewrite_samples="<<n_.pending_prewrite
             <<" pending_parked_samples="<<n_.pending_parked<<" pending_on_eject="<<n_.pending_on_eject
             <<" pending_on_public_pay="<<n_.pending_on_public_pay
             <<" post_public_park_hold="<<n_.still_parked_after_pay<<" last_pending_at="<<n_.last_pending_at<<'\\n';
    // The observed true queued slot is deliberately still owned at stop.
    d_.final();
}
""")
    swap('        std::cerr<<"FAIL p2_clean_paired_release_guarded_rs_soc_verify_fault "',
         '        std::cerr<<"FAIL p2_clean_paired_buffer_guarded_rs_soc_buffered_verify_fault "')
    output = src.encode("utf-8")
    inverse = src
    for before, after in reversed(edits):
        if inverse.count(after) != 1:
            raise ValueError(f"nonunique P138 inverse anchor: {after[:120]!r}")
        inverse = inverse.replace(after, before, 1)
    if inverse.encode("utf-8") != raw:
        raise ValueError("P138 inverse did not return the exact measured P136 input")
    sha, git = digests(output)
    return output, {
        "bytes": len(output), "edits": len(edits), "filename": FILENAME, "git_blob": git,
        "input_git_blob": SOURCE_GIT, "input_sha256": SOURCE_SHA, "inverse_verified": True, "sha256": sha,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output_dir", nargs="?", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == (args.output_dir is not None):
        parser.error("provide either --check or a fresh output directory")
    try:
        result, receipt = project(args.source.read_bytes())
        if args.output_dir is not None:
            args.output_dir.mkdir()
            target = args.output_dir / FILENAME
            with target.open("xb") as stream:
                stream.write(result)
            if target.read_bytes() != result:
                raise ValueError("written P138 source differs from checked bytes")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
