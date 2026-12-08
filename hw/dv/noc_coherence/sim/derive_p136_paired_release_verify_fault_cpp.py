#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the P136 mounted paired-release verify-fault checker.

P135's successful mounted fixture remains exact. This checker uses its same
typed transport, SRAM and PHY ledgers in a separately compiled SV variant.
There must be one genuine physical paired write and same-way readback, but
no verified release authority. The test observes the real decoder boundary;
it does not drive directory status, force a RAM row, or emulate a mesh pay.
"""

import argparse
import hashlib
import json
from pathlib import Path

SOURCE_SHA = "4411da1513407bc5238ed3de40d347f1f17d4171bc7b617c21004464476001f9"
SOURCE_GIT = "902a294b01b799eee5deddbce091ed1cb4e9118d"
FILENAME = "tb_p2_clean_paired_release_verify_fault.cpp"


def digests(raw: bytes) -> tuple[str, str]:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha256(raw).hexdigest(), hashlib.sha1(header + raw).hexdigest()


def project(raw: bytes) -> tuple[bytes, dict]:
    if digests(raw) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("input differs from the exact measured P135 mounted C++")
    src = raw.decode("utf-8")
    edits: list[tuple[str, str]] = []

    def swap(before: str, after: str) -> None:
        nonlocal src
        if before == after or src.count(before) != 1:
            raise ValueError(f"nonunique or unchanged P135 source anchor: {before[:120]!r}")
        src = src.replace(before, after, 1)
        edits.append((before, after))

    def section(start: str, end: str, after: str) -> None:
        if src.count(start) != 1 or src.count(end) != 1:
            raise ValueError(f"nonunique P135 section {start!r} through {end!r}")
        lo = src.index(start)
        hi = src.index(end, lo + len(start))
        swap(src[lo:hi], after)

    swap("""// Atomic two-half clean release through the real P2 mesh and stock order,
// with independently observed paired data SRAM and one checked authority row.
""", """// Fault the exact real post-write authority decode for a paired release.
// Keep the physical write and read, but do not earn a release or new data.
""")
    swap("constexpr unsigned CrossId = 0xad;", """constexpr unsigned CrossId = 0xad, VerifyFaultId = 0xd3;
constexpr unsigned DirUnverified=10, DataBit0Syndrome=7;
""".rstrip())
    swap("enum class Kind { Fill, Hit, WarmAcquire, PairRelease, PairNotReader, BadWideGet, BadUpperPut };",
         "enum class Kind { Fill, Hit, WarmAcquire, PairRelease, PairNotReader, PairUnverified, BadWideGet, BadUpperPut };")
    swap("""    bool release_denied() const { return kind==Kind::PairNotReader; }
    bool err() const { return false; } // Fault cohorts use the separate unchanged P134 fixture.
    bool releasing() const { return release_ok()||release_denied()||kind==Kind::BadUpperPut; }
    bool full_mask() const { return releasing()||kind==Kind::BadWideGet; }
    bool writes_permission() const { return external_read()||kind==Kind::WarmAcquire||release_ok(); }
    unsigned dir_status() const { return writes_permission()?DirApplied:kind==Kind::Hit?DirAlready:DirNotReader; }
""","""    bool release_denied() const { return kind==Kind::PairNotReader; }
    bool release_fault() const { return kind==Kind::PairUnverified; }
    bool err() const { return false; } // This fixture does not inject any PHY completion error.
    bool releasing() const { return release_ok()||release_denied()||release_fault()||kind==Kind::BadUpperPut; }
    bool full_mask() const { return releasing()||kind==Kind::BadWideGet; }
    bool writes_permission() const { return external_read()||kind==Kind::WarmAcquire||release_ok()||release_fault(); }
    bool verified_permission() const { return writes_permission()&&!release_fault(); }
    unsigned dir_status() const {
        return release_fault()?DirUnverified:writes_permission()?DirApplied:kind==Kind::Hit?DirAlready:DirNotReader;
    }
""")
    swap("    unsigned paired_dir_writes=0, paired_dir_verified=0, partial_release_status=0, local_errors=0;\n",
         """    unsigned paired_dir_writes=0, paired_dir_verified=0, partial_release_status=0, local_errors=0;
    unsigned fault_inputs=0, fault_decodes=0, fault_status=0, fault_way=None, fault_syndrome=0;
    unsigned fault_dir_pay=0, fault_public_pay=0, fault_dir_flags=None, fault_public_flags=None;
    unsigned still_parked_after_pay=0;
""")
    swap("""             directory_code(Core0Pair)==DirectoryCode{0x8075,0xe8},
""","""             directory_code(Core0Pair)==DirectoryCode{0x8075,0xe8}&&
             (directory_code(Core0Pair).parity^directory_code(Core0Pair^1u).parity)==DataBit0Syndrome,
""")
    swap("    unsigned mount_write_=0,low_way_=None,high_way_=None;\n",
         """    unsigned mount_write_=0,low_way_=None,high_way_=None;
    DirectoryCode fault_raw_ram_{},fault_decoder_input_{};
    Wide fault_corrected_row_=0;
""")
    swap("""    const auto ready_dirs=unsigned(d_.directory_init_done);
    need(n_.cycles<4000&&d_.configuration_ok&&d_.backing_windows_ok&&d_.storage_format==Rs&&
         d_.slice_parked==(3u^ready_dirs)&&!d_.dir_parked&&!d_.core_protocol_fault&&!d_.mesh_deadlock&&
""","""    const auto ready_dirs=unsigned(d_.directory_init_done);
    // This tick samples old sequential state. A previous real, registered
    // verifier return at H0, not the planned request, earns this park.
    const unsigned expected_park=n_.fault_decodes?1u:0u;
    need(n_.cycles<4000&&d_.configuration_ok&&d_.backing_windows_ok&&d_.storage_format==Rs&&
         d_.slice_parked==((3u^ready_dirs)|expected_park)&&d_.dir_parked==expected_park&&
         !d_.core_protocol_fault&&!d_.mesh_deadlock&&
""")
    swap("""                 (t.dir_status()==DirNotReader||t.time[DirectoryPay]+1<n_.cycles),
""","""                 (t.release_denied()||t.release_fault()||t.time[DirectoryPay]+1<n_.cycles),
""")
    section("        if(dec_in) {\n", "        if(enci) {\n", """        if(dec_in) {
            const bool checking=t.seen(VerifyRead);
            const bool target=checking&&t.release_fault();
            const auto origin=checking?VerifyRead:LookupRead;
            need(t.dir_way<4&&dec_in==(checking?(1u<<t.dir_way):15u)&&t.seen(origin)&&
                 t.time[origin]+1==n_.cycles,"actual decoder input was not the preceding registered RAM return");
            if(target) {
                need(s==0&&t.dir_way==low_way_&&set_n==0&&t.addr==A&&t.packet_id==VerifyFaultId&&
                     t.core==1&&t.partition==1&&t.sector_mask==3&&t.old_row==BothPairs&&t.new_row==Core0Pair&&
                     prior(t,DirectoryWrite)&&d_.dir_selected_way[s]==t.dir_way&&n_.paired_dir_writes==1,
                     "decoder fault did not reach the original selected real paired PUTS11 verify credit");
                ++n_.fault_inputs;
            }
            for(unsigned w=0;w<4;++w)if(bit(dec_in,w)) {
                const auto original=directory_[s][w][set_n];
                auto expected_input=original;
                if(target&&w==t.dir_way)expected_input.word^=1;
                const auto raw_return=actual_dir_code(d_.dir_ram_rcode[s][w]);
                const auto input_code=actual_dir_code(d_.dir_decoder_input_code[s][w]);
                need(raw_return==original&&input_code==expected_input,
                     "real selected RAM return or verifier decoder operand lost the single-bit contrast");
                if(target&&w==t.dir_way) {
                    fault_raw_ram_=raw_return;
                    fault_decoder_input_=input_code;
                }
            }
            mark(t,checking?VerifyInput:LookupInput);
        }
        if(dec_out) {
            const bool checking=t.seen(VerifyRead);
            const bool target=checking&&t.release_fault();
            const auto origin=checking?VerifyInput:LookupInput;
            need(t.dir_way<4&&t.seen(origin)&&t.time[origin]+1==n_.cycles&&
                 dec_out==(checking?(1u<<t.dir_way):15u)&&
                 d_.dir_decoder_ce[s]==(target?(1u<<t.dir_way):0u)&&!d_.dir_decoder_ue[s]&&
                 (d_.dir_decoder_row_canonical[s]&dec_out)==dec_out,
                 "real registered P132 ECC returned wrong selected-way verified decode class");
            for(unsigned w=0;w<4;++w)if(bit(dec_out,w))
                need(d_.dir_decoder_output_row[s][w]==directory_[s][w][set_n].word&&
                     d_.dir_decoder_syndrome[s][w]==(target&&w==t.dir_way?DataBit0Syndrome:0u),
                     "true corrected decode or syndrome disagreed with physically returned codeword");
            if(checking) {
                need(bit(d_.dir_verify_exact,s)==!t.release_fault()&&
                     d_.dir_decoder_output_row[s][t.dir_way]==t.new_row,
                     "actual selected same-way reread misrepresented whether the entire written row verified");
                if(target) {
                    need(!d_.dir_parked&&n_.fault_inputs==1&&!n_.fault_decodes,
                         "fault was reported outside the single registered selected verification edge");
                    ++n_.fault_decodes;
                    fault_corrected_row_=d_.dir_decoder_output_row[s][t.dir_way];
                    n_.fault_syndrome=d_.dir_decoder_syndrome[s][t.dir_way];
                } else {
                    ++n_.verify_ok;
                    n_.paired_dir_verified+=unsigned(t.release_ok());
                }
            }
            mark(t,checking?VerifyResult:LookupResult);
        }
""")
    swap("            n_.paired_dir_writes+=unsigned(t.release_ok());\n",
         "            n_.paired_dir_writes+=unsigned(t.release_ok()||t.release_fault());\n")
    swap("            const bool known_row=!t.release_denied();\n",
         "            const bool known_row=!t.release_denied()&&!t.release_fault();\n")
    swap("""                 bit(d_.dir_rsp_commit_verified,s)==t.writes_permission()&&
                 !bit(d_.dir_rsp_fault_valid|d_.dir_rsp_ecc_ce|d_.dir_rsp_ecc_ue,s)&&
                 !d_.dir_rsp_ecc_syndrome[s]&&!d_.dir_rsp_fault_way[s],
                 "P132 typed result lost paid identity/same-way verify or invented no-write permission");
""","""                 bit(d_.dir_rsp_commit_verified,s)==t.verified_permission()&&
                 bit(d_.dir_rsp_fault_valid,s)==t.release_fault()&&
                 bit(d_.dir_rsp_ecc_ce,s)==t.release_fault()&&!bit(d_.dir_rsp_ecc_ue,s)&&
                 d_.dir_rsp_ecc_syndrome[s]==(t.release_fault()?DataBit0Syndrome:0u)&&
                 d_.dir_rsp_fault_way[s]==(t.release_fault()?t.dir_way:0u)&&
                 (!t.release_fault()||(bit(d_.dir_parked,s)&&bit(d_.slice_parked,s)&&n_.fault_decodes==1)),
                 "typed directory result confused actual same-way write with verified authority or wrong fault identity");
""")
    swap("                if(t.release_denied())n_.partial_release_status=d_.dir_rsp_status[s];\n",
         """                if(t.release_denied())n_.partial_release_status=d_.dir_rsp_status[s];
                if(t.release_fault()) {
                    ++n_.fault_dir_pay;
                    n_.fault_status=d_.dir_rsp_status[s];n_.fault_way=d_.dir_rsp_fault_way[s];
                    n_.fault_dir_flags=(unsigned(bit(d_.dir_rsp_ecc_ce,s))<<0)|
                        (unsigned(bit(d_.dir_rsp_ecc_ue,s))<<1)|(unsigned(bit(d_.dir_rsp_fault_valid,s))<<2)|
                        (unsigned(bit(d_.dir_rsp_commit_verified,s))<<3)|(unsigned(bit(d_.dir_rsp_way_valid,s))<<4);
                }
""")
    swap("            (t->err()||t->release_denied())?Rsp::COH_RSP_NACK:\n",
         "            (t->err()||t->release_denied()||t->release_fault())?Rsp::COH_RSP_NACK:\n")
    swap('             "core result lost whole address/ID/physical source or conflated local poison, media NACK, and clean DATA_S");',
         '             "actual core terminal lost identity or promoted corrected verification refusal to ECC error or paired WB_ACK");')
    swap("            n_.local_errors+=unsigned(!t->legal());\n",
         """            n_.local_errors+=unsigned(!t->legal());
            if(t->release_fault()) {
                ++n_.fault_public_pay;
                n_.fault_public_flags=(unsigned(r.ecc_ce)<<0)|(unsigned(r.ecc_ue)<<1)|(unsigned(r.poison)<<2);
            }
""")
    section('    phase_="one actual paired release removes only core1',
            "} // namespace\n\nint main(", """    phase_="one real paired write followed by selected same-way CE and typed unverified denial";
    auto& first=offer(1,A,VerifyFaultId,Kind::PairUnverified,{},BothPairs,Core0Pair);
    until([&]{return first.held.has_value();},"post-write verification refusal did not expose original clean NACK");
    const auto written_unverified=low_dir();
    need(metadata_only(first)&&first.seen(DirectoryWrite)&&first.seen(VerifyResult)&&
         first.time[DirectoryWrite]<first.time[VerifyRead]&&first.time[VerifyRead]<first.time[VerifyInput]&&
         first.time[VerifyInput]<first.time[VerifyResult]&&first.time[VerifyResult]<first.time[DirectoryPay]&&
         first.time[DirectoryPay]<first.time[OrderRetire]&&first.time[OrderRetire]<first.time[Eject]&&
         first.ord_slot<2&&!order_slot(d_.ord_active[0][first.ord_slot]).valid&&!first.seen(PublicPay)&&
         written_unverified==directory_code(Core0Pair)&&unchanged_residency()&&n_.paired_dir_writes==1&&
         n_.paired_dir_verified==0&&n_.fault_dir_pay==1&&n_.fault_status==DirUnverified&&
         n_.fault_way==low_way_&&n_.fault_dir_flags==5&&d_.dir_parked==1&&d_.slice_parked==1,
         "a real one-time paired write did not yield paid unverified status10 or resulted in fabricated authority/rollback");
    const auto failed_head=*first.held;

    phase_="healthy other home pays true same-ID warm data while old H0 failure is externally held";
    auto& peer=offer(0,H,first.packet_id,Kind::Hit,data_h,High,High);
    take(peer);
    need(peer.core!=first.core&&peer.h!=first.h&&peer.packet_id==first.packet_id&&peer.dir_way==high_way_&&
         peer.addr==H&&peer.sector_mask==2&&peer.seen(BankAck)&&peer.seen(StorageRsp)&&peer.seen(DirectoryPay)&&
         first.time[Eject]<peer.time[Intake]&&peer.time[BankAck]<peer.time[StorageRsp]&&
         peer.time[StorageRsp]<peer.time[DirCmd]&&peer.time[DirectoryPay]<peer.time[PublicPay]&&
         !peer.seen(P2Req)&&!peer.seen(Cas)&&!peer.seen(DirectoryWrite)&&!peer.seen(VerifyRead)&&n_.dir_already==1&&
         first.held&&*first.held==failed_head&&!first.seen(PublicPay)&&first.public_hold>=Hold&&
         low_dir()==written_unverified&&unchanged_residency()&&d_.dir_parked==1&&d_.slice_parked==1,
         "real same-ID peer warm grant under held lower failure changed the old terminal or borrowed parked authority");

    phase_="legal H0 successor remains immutable and unaccepted after the actual older public failure pays";
    auto& successor=offer(0,U,0xd7,Kind::Hit,data_u,Core0Pair,Core0Pair);
    const auto blocked_without_fabric_work=[&] {
        return offers_[0]==&successor&&successor.legal()&&successor.h==0&&successor.sector_mask==2&&
               !successor.seen(Intake)&&!successor.seen(Guard)&&!successor.seen(OrderAlloc)&&
               words<21>(d_.req_in[0])==successor.offer&&!bit(d_.req_ready|d_.core_busy,0)&&
               !(d_.actual_guarded_issue|d_.actual_mesh_req_in|d_.actual_mesh_req_out|d_.actual_slice_accept|
                 d_.actual_slice_response|d_.actual_core_ejection|d_.ord_req_take|d_.ord_issue_take|
                 d_.dir_cmd_valid|d_.dir_rsp_valid|d_.storage_cmd_valid|d_.endpoint_cmd_valid|
                 d_.fg_req_valid|d_.commit_fire)&&
               d_.media_open&&d_.dir_parked==1&&d_.slice_parked==1&&!d_.coherent_protocol_fault&&
               low_dir()==written_unverified&&unchanged_residency();
    };
    for(unsigned i=0;i<Hold;++i) {
        need(blocked_without_fabric_work()&&first.held&&*first.held==failed_head&&!first.seen(PublicPay),
             "fresh same-line access escaped while the actual unverified terminal was held");
        ++n_.after_eject_hold;tick();
    }
    take(first,false);
    need(peer.time[PublicPay]<first.time[PublicPay]&&
         n_.fault_public_pay==1&&n_.fault_public_flags==0&&blocked_without_fabric_work()&&
         !core_owned_[0]&&!core_owned_[1]&&!slice_owned_[0]&&!slice_owned_[1]&&
         !order_slot(d_.ord_active[0][first.ord_slot]).valid,
         "true clean NACK payment failed to retire the old owner or improperly enabled fresh parked traffic");
    for(unsigned i=0;i<Hold;++i) {
        need(prior(first,PublicPay)&&!core_owned_[1]&&blocked_without_fabric_work(),
             "fresh H0 offer unparked after actual old public pay or detached held accepted history");
        ++n_.still_parked_after_pay;tick();
    }
    // The legal successor remains electrically valid at stop. No reset,
    // retraction, scrub, repair, retry admission or recovery is claimed.
    const auto final_row=low_dir();
    need(blocked_without_fabric_work()&&successor.refused_hold==2*Hold+1&&
         final_row==written_unverified&&n_.fault_inputs==1&&n_.fault_decodes==1&&n_.fault_syndrome==DataBit0Syndrome&&
         fault_raw_ram_==DirectoryCode{0x8075,0xe8}&&fault_decoder_input_==DirectoryCode{0x8074,0xe8}&&
         fault_corrected_row_==fault_raw_ram_.word&&
         !awaiting_bank_[0]&&!awaiting_bank_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();}),
         "park did not preserve the one physically written word, actual decoder contrast, and unchanged paired data");
    need(init_rows_==std::array<unsigned,2>{8,8}&&order_retired_==std::array<unsigned,2>{6,2}&&
         n_.declarations==1&&n_.legal==8&&n_.rejected==0&&n_.core_in==8&&n_.core_out==8&&
         n_.guard==8&&n_.mesh_in==8&&n_.mesh_out==8&&n_.slice_in==8&&n_.slice_out==8&&n_.eject==8&&
         n_.order_issue==8&&n_.order_alloc==8&&n_.order_retire==8&&n_.mesh_same_node==3&&
         n_.storage==6&&n_.storage_results==6&&n_.p2==3&&n_.backing==3&&n_.foreground==3&&n_.typed_read==3&&
         n_.phy_reads==3&&n_.phy_pay==3&&!n_.phy_errors&&n_.read_lane_mask==11&&
         n_.bank_write==3&&n_.bank_read==3&&n_.bank_ack==6&&n_.shared==6&&n_.release_ack==0&&
         n_.release_nack==1&&n_.local_errors==0&&
         n_.dir_issue==8&&n_.dir_pay==8&&n_.lookup==8&&n_.lookup_words==32&&n_.verify_reads==6&&
         n_.verify_ok==5&&n_.dir_enc==6&&n_.dir_writes==6&&n_.paired_dir_writes==1&&n_.paired_dir_verified==0&&
         n_.dir_already==1&&n_.dir_denied==1&&n_.closed_hold>=Hold&&n_.held_a_phy==2*Hold&&
         n_.peer_before_lower_phy==1&&n_.after_eject_hold==Hold&&n_.still_parked_after_pay==Hold&&
         high.time[PublicPay]<a.time[PhyPay],
         "paired unverified one-write/zero-authority and actual independent peer ledgers did not reconcile");
    std::cout<<"PASS p2_clean_paired_release_guarded_rs_soc_verify_fault"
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
             <<" dir_already="<<n_.dir_already<<" dir_fault_status="<<n_.fault_status
             <<" dir_fault_way="<<n_.fault_way<<" dir_fault_flags="<<n_.fault_dir_flags
             <<" dir_fault_syndrome="<<n_.fault_syndrome<<" dir_fault_pay="<<n_.fault_dir_pay
             <<" fault_decoder_inputs="<<n_.fault_inputs<<" fault_decoder_returns="<<n_.fault_decodes
             <<" public_failure_pay="<<n_.fault_public_pay<<" public_failure_flags="<<n_.fault_public_flags
             <<" initial_core1_pair_row="<<initial_pair.word
             <<" pre_paired_row="<<both_owner.word<<" pre_paired_parity="<<unsigned(both_owner.parity)
             <<" verify_ram_word="<<fault_raw_ram_.word<<" verify_ram_parity="<<unsigned(fault_raw_ram_.parity)
             <<" verify_operand_word="<<fault_decoder_input_.word<<" verify_operand_parity="<<unsigned(fault_decoder_input_.parity)
             <<" verify_corrected_word="<<fault_corrected_row_<<" retained_row="<<final_row.word
             <<" retained_parity="<<unsigned(final_row.parity)
             <<" write_at="<<first.time[DirectoryWrite]<<" verify_read_at="<<first.time[VerifyRead]
             <<" decoder_sample_at="<<first.time[VerifyInput]<<" decode_return_at="<<first.time[VerifyResult]
             <<" dir_failure_pay_at="<<first.time[DirectoryPay]<<" h0_order_retire_at="<<first.time[OrderRetire]
             <<" h0_eject_at="<<first.time[Eject]<<" h0_failure_public_pay_at="<<first.time[PublicPay]
             <<" h0_public_hold="<<first.public_hold<<" peer_accepted_at="<<peer.time[Intake]
             <<" peer_public_pay_at="<<peer.time[PublicPay]<<" parked_home_mask="<<unsigned(d_.slice_parked)
             <<" post_public_park_hold="<<n_.still_parked_after_pay<<" blocked_offer_samples="<<successor.refused_hold<<'\\n';
    d_.final();
}
""")
    swap('        std::cerr<<"FAIL p2_clean_paired_release_guarded_rs_soc "',
         '        std::cerr<<"FAIL p2_clean_paired_release_guarded_rs_soc_verify_fault "')
    output = src.encode("utf-8")
    inverse = src
    for before, after in reversed(edits):
        if inverse.count(after) != 1:
            raise ValueError(f"nonunique P136 inverse anchor: {after[:120]!r}")
        inverse = inverse.replace(after, before, 1)
    if inverse.encode("utf-8") != raw:
        raise ValueError("P136 inverse did not return the exact measured P135 input")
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
                raise ValueError("written P136 C++ differs from checked bytes")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
