#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project the exact measured P133 mounted C++ onto the P135 release proof.

The old P133 fixture is untouched. Keep the actual P2, stock order, RS,
paired-storage, registered decoder and physical-directory scoreboards; replace
only the scoped directed run and its per-request expectations. Paired releases
are checked on the original request and separately on the metadata and public
payment paths, never against an inferred release proxy.
"""

import argparse
import hashlib
import json
from pathlib import Path

SOURCE_SHA = "dff85df6ab6bc5dcc3e4403866cf30a56a56f6a4e4ff8915cfbde0e622679aae"
SOURCE_GIT = "005d41748e94c1b48e90a607616dd8bd6073b9d4"
FILENAME = "tb_p2_clean_paired_release_guarded_rs_soc_top.cpp"


def digests(raw: bytes) -> tuple[str, str]:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha256(raw).hexdigest(), hashlib.sha1(header + raw).hexdigest()


def project(raw: bytes) -> tuple[bytes, dict]:
    if digests(raw) != (SOURCE_SHA, SOURCE_GIT):
        raise ValueError("input differs from the exact measured P133 mounted C++")
    src = raw.decode("utf-8")
    edits: list[tuple[str, str]] = []

    def swap(before: str, after: str) -> None:
        nonlocal src
        if before == after or src.count(before) != 1:
            raise ValueError(f"nonunique or unchanged P133 source anchor: {before[:120]!r}")
        src = src.replace(before, after, 1)
        edits.append((before, after))

    def section(start: str, end: str, after: str) -> None:
        if src.count(start) != 1 or src.count(end) != 1:
            raise ValueError(f"nonunique P133 section {start!r} through {end!r}")
        lo = src.index(start)
        hi = src.index(end, lo + len(start))
        swap(src[lo:hi], after)

    swap("""// The same physical line holds two clean permissions through real P2 mesh,
// stock order, paired data SRAM, P132 ECC directory and modeled RS backing.
#include "Vtb_p2_clean_paired_permission_guarded_rs_soc_top.h"
""", """// Atomic two-half clean release through the real P2 mesh and stock order,
// with independently observed paired data SRAM and one checked authority row.
#include "Vtb_p2_clean_paired_release_guarded_rs_soc_top.h"
""")
    swap("    Vtb_p2_clean_paired_permission_guarded_rs_soc_top d_;",
         "    Vtb_p2_clean_paired_release_guarded_rs_soc_top d_;")
    swap("""constexpr Wide Low=permission(A,1,2,0), Both=permission(A,1,2,1), Upper=permission(A,1,0,1);
constexpr Wide High=permission(H,6,0,1);
static_assert(Low==0x8052&&Both==0x8076&&Upper==0x8064);
""", """constexpr Wide Low=permission(A,1,2,0), Core1Pair=permission(A,1,2,2);
constexpr Wide Core0Lower=permission(A,1,3,2), BothPairs=permission(A,1,3,3);
constexpr Wide Core0Pair=permission(A,1,1,1), High=permission(H,6,0,1);
static_assert(Low==0x8052&&Core1Pair==0x807a&&Core0Lower==0x807b&&
              BothPairs==0x807f&&Core0Pair==0x8075);
""")
    swap("enum class Kind { Fill, Hit, Release, ReleaseDenied };", """enum class Kind { Fill, Hit, WarmAcquire, PairRelease, PairNotReader, BadWideGet, BadUpperPut };""")
    section("    bool external_read() const ", "    Beat expected_data() const ", """    bool external_read() const { return kind==Kind::Fill; }
    bool real_bank() const { return kind==Kind::Fill||kind==Kind::Hit||kind==Kind::WarmAcquire; }
    bool legal() const { return kind!=Kind::BadWideGet&&kind!=Kind::BadUpperPut; }
    bool release_ok() const { return kind==Kind::PairRelease; }
    bool release_denied() const { return kind==Kind::PairNotReader; }
    bool err() const { return false; } // Fault cohorts use the separate unchanged P134 fixture.
    bool releasing() const { return release_ok()||release_denied()||kind==Kind::BadUpperPut; }
    bool full_mask() const { return releasing()||kind==Kind::BadWideGet; }
    bool writes_permission() const { return external_read()||kind==Kind::WarmAcquire||release_ok(); }
    unsigned dir_status() const { return writes_permission()?DirApplied:kind==Kind::Hit?DirAlready:DirNotReader; }
    unsigned order_state() const { return releasing()?DirSI:DirIS; }
    unsigned storage_status() const { return external_read()?ReadFilled:ReadHit; }
    unsigned endpoint_status() const { return external_read()?EndpointFilled:EndpointHit; }
""")
    swap("""    unsigned shared=0, release_ack=0, release_nack=0, mesh_same_node=0;
""", """    unsigned shared=0, release_ack=0, release_nack=0, mesh_same_node=0;
    unsigned paired_dir_writes=0, paired_dir_verified=0, partial_release_status=0, local_errors=0;
""")
    swap("""             directory_code(Low)==DirectoryCode{0x8052,0x74}&&
             directory_code(Both)==DirectoryCode{0x8076,0xe4}&&directory_code(Upper)==DirectoryCode{0x8064,0xac},
""","""             directory_code(Low)==DirectoryCode{0x8052,0x74}&&
             directory_code(Core1Pair)==DirectoryCode{0x807a,0xd4}&&
             directory_code(Core0Lower)==DirectoryCode{0x807b,0xd3}&&
             directory_code(BothPairs)==DirectoryCode{0x807f,0xc0}&&
             directory_code(Core0Pair)==DirectoryCode{0x8075,0xe8},
""")
    swap("""        need(!bit(d_.req_ready,c)&&prior(*t,Intake)&&!t->seen(PublicPay)&&
             bit(d_.actual_saved_home,c)==bool(t->h),
""","""        need(!bit(d_.req_ready,c)&&prior(*t,Intake)&&!t->seen(PublicPay)&&
             (!t->legal()||bit(d_.actual_saved_home,c)==bool(t->h)),
""")
    swap("            need(prior(t,OrderIssue)&&(!t.real_bank()||prior(t,StorageRsp))&&\n",
         "            need(t.legal()&&prior(t,OrderIssue)&&(!t.real_bank()||prior(t,StorageRsp))&&\n"
         "                 (!t.releasing()||(t.sector_mask==3&&(t.addr&127u)==0))&&\n")
    swap("                ++n_.verify_ok;\n", """                ++n_.verify_ok;
                n_.paired_dir_verified+=unsigned(t.release_ok());
""")
    swap("            directory_[s][t.dir_way][set_n]=directory_code(t.new_row);++n_.dir_writes;\n",
         """            directory_[s][t.dir_way][set_n]=directory_code(t.new_row);++n_.dir_writes;
            n_.paired_dir_writes+=unsigned(t.release_ok());
""")
    swap("            const bool known_row=t.kind!=Kind::ReleaseDenied;\n",
         "            const bool known_row=!t.release_denied();\n")
    swap("                n_.dir_denied+=unsigned(t.dir_status()==DirNotReader);\n",
         """                n_.dir_denied+=unsigned(t.dir_status()==DirNotReader);
                if(t.release_denied())n_.partial_release_status=d_.dir_rsp_status[s];
""")
    swap("            n_.shared+=unsigned(t->real_bank());n_.release_ack+=t->release_ok();n_.release_nack+=t->release_denied();\n",
         """            n_.shared+=unsigned(t->real_bank());n_.release_ack+=t->release_ok();n_.release_nack+=t->release_denied();
            n_.local_errors+=unsigned(!t->legal());
""")
    swap("""    t.core=c;t.h=home(addr);t.partition=part(t.h);t.packet_id=id;t.sector_mask=1u<<sector_index(addr);
    t.addr=addr;t.kind=kind;t.op=t.releasing()?PutS:GetS;
""","""    t.core=c;t.h=home(addr);t.partition=part(t.h);t.packet_id=id;
    t.addr=addr;t.kind=kind;t.op=t.releasing()?PutS:GetS;
    t.sector_mask=t.full_mask()?3u:1u<<sector_index(addr);
""")
    section('    phase_="same-ID other-core upper sibling',
            "} // namespace\n\nint main(", """    phase_="original core1 earns lower and upper readers through two separately paid stock data rows";
    a.release=true;
    take(a);
    need(prior(a,PhyPay)&&prior(a,VerifyResult)&&prior(a,DirectoryPay)&&a.dir_way<4&&
         a.time[OrderRetire]<a.time[Eject]&&a.time[Eject]<a.time[PublicPay]&&
         actual_meta(0)==expected_meta(A,1,1)&&unpack<72>(d_.raw_codeword[0][0])==sram_code(data_a)&&
         actual_dir_code(d_.dir_ram_rows[0][a.dir_way][dir_set(A)])==directory_code(Low),
         "original core1 lower read did not earn exact verified selected-half authority");
    low_way_=a.dir_way;
    const auto low_dir=[&] {
        return actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)]);
    };
    auto& u=offer(1,U,CrossId,Kind::Fill,data_u,Low,Core1Pair);
    take(u);
    const auto physical_pair=rows_[0];
    const auto unchanged_residency=[&] {
        return rows_[0]==physical_pair&&actual_meta(0)==expected_meta(A,1,3)&&
            unpack<72>(d_.raw_codeword[0][0])==physical_pair[0]&&
            unpack<72>(d_.raw_codeword[0][1])==physical_pair[1]&&
            actual_meta(1)==expected_meta(H,6,2)&&unpack<72>(d_.raw_codeword[1][1])==sram_code(data_h)&&
            actual_dir_code(d_.dir_ram_rows[1][high_way_][dir_set(H)])==directory_code(High);
    };
    need(a.time[PublicPay]<u.time[Intake]&&u.dir_way==low_way_&&a.core==u.core&&a.packet_id==u.packet_id&&
         a.h==u.h&&(a.addr>>7)==(u.addr>>7)&&u.sector_mask==2&&u.seen(PhyPay)&&u.seen(VerifyResult)&&
         unchanged_residency()&&physical_pair==std::array<Code,2>{sram_code(data_a),sram_code(data_u)}&&
         low_dir()==directory_code(Core1Pair),
         "second real half failed to add the same requester's other reader while preserving two exact physical rows");
    const auto initial_pair=low_dir();

    const auto warm_read=[&](const Trial& t) {
        return t.dir_way==low_way_&&t.seen(BankAck)&&t.seen(StorageRsp)&&t.seen(DirectoryPay)&&
               t.time[BankAck]<t.time[StorageRsp]&&t.time[StorageRsp]<t.time[DirCmd]&&
               !t.seen(P2Req)&&!t.seen(Cas)&&unchanged_residency();
    };
    const auto metadata_only=[&](const Trial& t) {
        return t.legal()&&t.releasing()&&t.sector_mask==3&&t.addr==A&&t.dir_way==low_way_&&
               t.seen(DirCmd)&&t.seen(LookupResult)&&t.seen(DirectoryPay)&&
               !t.seen(StorageCmd)&&!t.seen(StorageRsp)&&!t.seen(EndpointCmd)&&!t.seen(P2Req)&&
               !t.seen(Cas)&&!t.seen(BankReq)&&!t.seen(BankAck);
    };

    phase_="core0 earns only lower permission using the real unchanged warm lower stock row";
    auto& lower=offer(0,A,0xd0,Kind::WarmAcquire,data_a,Core1Pair,Core0Lower);
    take(lower);
    const auto partial_before=low_dir();
    need(warm_read(lower)&&lower.seen(VerifyResult)&&partial_before==directory_code(Core0Lower),
         "partial-owner setup did not add only the actual caller's lower reader");

    phase_="one-half owner paired PUTS takes real NOT_READER with neither reader removed";
    const auto writes_before=n_.dir_writes, verifies_before=n_.verify_reads, enc_before=n_.dir_enc;
    auto& partial=offer(0,A,0xd1,Kind::PairNotReader,{},Core0Lower,Core0Lower);
    until([&]{return partial.held.has_value();},"legal paired partial claimant never offered actual clean NACK");
    need(metadata_only(partial)&&partial.seen(OrderRetire)&&partial.seen(Eject)&&!partial.seen(PublicPay)&&
         n_.partial_release_status==DirNotReader&&!partial.seen(EncodeIn)&&!partial.seen(DirectoryWrite)&&
         !partial.seen(VerifyRead)&&n_.dir_writes==writes_before&&n_.verify_reads==verifies_before&&
         n_.dir_enc==enc_before&&low_dir()==partial_before&&unchanged_residency(),
         "partial paired release removed a real reader, exposed fake write authority, or launched data work");
    take(partial);
    const auto partial_after=low_dir();
    need(partial.public_hold>=Hold&&partial_after==partial_before&&unchanged_residency()&&
         n_.dir_writes==writes_before&&n_.verify_reads==verifies_before,
         "held paired release denial mutated actual directory or data before public payment");

    phase_="core0 earns the missing upper reader from the unchanged real warm row";
    auto& upper=offer(0,U,0xd2,Kind::WarmAcquire,data_u,Core0Lower,BothPairs);
    take(upper);
    const auto both_owner=low_dir();
    need(warm_read(upper)&&upper.seen(VerifyResult)&&both_owner==directory_code(BothPairs)&&
         partial.time[PublicPay]<upper.time[Intake],
         "accepted second warm permission did not retain original core1 and lower bits");

    phase_="one actual paired release removes only core1 on one checked physical way";
    auto& first=offer(1,A,0xd3,Kind::PairRelease,{},BothPairs,Core0Pair);
    until([&]{return first.held.has_value();},"genuine atomic paired release did not expose original WB_ACK");
    const auto after_core1=low_dir();
    need(metadata_only(first)&&first.seen(DirectoryWrite)&&first.seen(VerifyResult)&&
         first.time[DirectoryWrite]<first.time[VerifyResult]&&first.time[VerifyResult]<first.time[DirectoryPay]&&
         first.time[DirectoryPay]<first.time[OrderRetire]&&first.time[OrderRetire]<first.time[Eject]&&
         first.ord_slot<2&&!order_slot(d_.ord_active[0][first.ord_slot]).valid&&!first.seen(PublicPay)&&
         after_core1==directory_code(Core0Pair)&&unchanged_residency()&&
         n_.paired_dir_writes==1&&n_.paired_dir_verified==1,
         "first paired release did not make exactly one clean checked edit retaining both actual peer readers");

    phase_="actual peer same-line GETS remains immutable and blocked through held old paired WB_ACK payment";
    auto& warm=offer(0,U,first.packet_id,Kind::Hit,data_u,Core0Pair,Core0Pair);
    const auto awaits_release=[&] {
        return offers_[0]==&warm&&!warm.seen(Intake)&&words<21>(d_.req_in[0])==warm.offer&&
               !bit(d_.req_ready|d_.core_busy,0)&&core_owned_[1]==&first&&first.held&&!first.seen(PublicPay)&&
               !order_slot(d_.ord_active[0][first.ord_slot]).valid&&unchanged_residency()&&low_dir()==after_core1;
    };
    for(unsigned i=0;i<Hold;++i) {
        need(awaits_release(),"same-line contender escaped the real older public-pay fence after local retire and ejection");
        ++n_.after_eject_hold;tick();
    }
    take(first,false);
    need(first.public_hold>=Hold&&!warm.seen(Intake)&&offers_[0]==&warm&&warm.refused_hold>Hold,
         "same-line peer accepted at the old actual public paired-release payment edge");
    until([&]{return warm.seen(Intake);},"immutable same-line peer did not accept after real old public paired payment");
    take(warm);
    need(first.time[PublicPay]<warm.time[Intake]&&first.packet_id==warm.packet_id&&first.core!=warm.core&&
         (first.addr>>7)==(warm.addr>>7)&&warm_read(warm)&&!warm.seen(DirectoryWrite)&&!warm.seen(VerifyRead)&&
         n_.dir_already==1&&low_dir()==after_core1,
         "post-release survivor did not earn genuine warm bank read and ALREADY without new backing or write");

    phase_="both malformed whole-mask shapes remain local and cannot alter resident permissions";
    const auto local_only=[&](Trial& t) {
        const auto no_route=[&] {
            return !(d_.actual_guarded_issue|d_.actual_mesh_req_in|d_.actual_mesh_req_out|d_.actual_slice_accept|
                     d_.actual_slice_response|d_.actual_core_ejection|d_.ord_req_take|d_.ord_issue_take|
                     d_.dir_cmd_valid|d_.dir_rsp_valid|d_.storage_cmd_valid|d_.endpoint_cmd_valid|
                     d_.fg_req_valid|d_.commit_fire)&&unchanged_residency()&&low_dir()==after_core1;
        };
        need(!t.legal()&&t.sector_mask==3&&no_route(),"malformed mask/align input surfaced outside the actual core guard");
        until([&]{return t.held.has_value();},"expected exact old local no-debt ERR did not hold");
        need(t.seen(Intake)&&!t.seen(Guard)&&!t.seen(OrderAlloc)&&!t.seen(DirCmd)&&!t.seen(Eject)&&no_route(),
             "malformed paired request entered actual stock transport or changed real permissions");
        take(t);
        need(t.public_hold>=Hold&&no_route()&&!t.seen(SliceRsp)&&!t.seen(StorageCmd),
             "accepted local malformed result created downstream debt or damaged either retained reader");
    };
    auto& wide_get=offer(1,A,0xd4,Kind::BadWideGet,{},0,0);
    local_only(wide_get);
    auto& upper_put=offer(0,U,0xd5,Kind::BadUpperPut,{},0,0);
    local_only(upper_put);

    phase_="last actual owner clears both bits once without changing physical paired data or peer";
    auto& last=offer(0,A,0xd6,Kind::PairRelease,{},Core0Pair,0);
    take(last);
    step(Hold);
    const auto final_row=low_dir();
    need(metadata_only(last)&&last.seen(DirectoryWrite)&&last.seen(VerifyResult)&&
         last.time[DirectoryWrite]<last.time[VerifyResult]&&last.time[VerifyResult]<last.time[DirectoryPay]&&
         last.time[DirectoryPay]<last.time[OrderRetire]&&last.time[OrderRetire]<last.time[Eject]&&
         last.time[Eject]<last.time[PublicPay]&&last.public_hold>=Hold&&final_row==DirectoryCode{}&&
         unchanged_residency()&&!offers_[0]&&!offers_[1]&&!core_owned_[0]&&!core_owned_[1]&&
         !slice_owned_[0]&&!slice_owned_[1]&&!awaiting_bank_[0]&&!awaiting_bank_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();}),
         "last paired release did not settle one verified full-row clear or damaged old data/owners");
    need(init_rows_==std::array<unsigned,2>{8,8}&&order_retired_==std::array<unsigned,2>{8,1}&&
         n_.declarations==1&&n_.legal==9&&n_.rejected==2&&n_.core_in==11&&n_.core_out==11&&
         n_.guard==9&&n_.mesh_in==9&&n_.mesh_out==9&&n_.slice_in==9&&n_.slice_out==9&&n_.eject==9&&
         n_.order_issue==9&&n_.order_alloc==9&&n_.order_retire==9&&n_.mesh_same_node==5&&
         n_.storage==6&&n_.storage_results==6&&n_.p2==3&&n_.backing==3&&n_.foreground==3&&n_.typed_read==3&&
         n_.phy_reads==3&&n_.phy_pay==3&&!n_.phy_errors&&n_.read_lane_mask==11&&
         n_.bank_write==3&&n_.bank_read==3&&n_.bank_ack==6&&n_.shared==6&&n_.release_ack==2&&
         n_.release_nack==1&&n_.local_errors==2&&
         n_.dir_issue==9&&n_.dir_pay==9&&n_.lookup==9&&n_.lookup_words==36&&n_.verify_reads==7&&
         n_.verify_ok==7&&n_.dir_enc==7&&n_.dir_writes==7&&n_.paired_dir_writes==2&&n_.paired_dir_verified==2&&
         n_.dir_already==1&&n_.dir_denied==1&&n_.closed_hold>=Hold&&n_.held_a_phy==2*Hold&&
         n_.peer_before_lower_phy==1&&n_.after_eject_hold==Hold&&high.time[PublicPay]<a.time[PhyPay],
         "actual full-line release, verifier, per-home transport and original public ledger did not reconcile");
    std::cout<<"PASS p2_clean_paired_release_guarded_rs_soc_mounted"
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" declarations="<<n_.declarations
             <<" core_take="<<n_.core_in<<" core_pay="<<n_.core_out<<" routed="<<n_.guard
             <<" order_alloc="<<n_.order_alloc<<" order_retire="<<n_.order_retire<<" ejection="<<n_.eject
             <<" shared="<<n_.shared<<" paired_ack="<<n_.release_ack<<" partial_nack="<<n_.release_nack
             <<" partial_status="<<n_.partial_release_status<<" local_errors="<<n_.local_errors
             <<" storage_take="<<n_.storage<<" storage_pay="<<n_.storage_results
             <<" p2_read="<<n_.p2<<" backing_read="<<n_.backing<<" foreground_read="<<n_.foreground
             <<" typed_read="<<n_.typed_read<<" phy_read="<<n_.phy_reads<<" phy_pay="<<n_.phy_pay
             <<" phy_read_lanes="<<n_.read_lane_mask<<" autonomous_refresh_lanes="<<n_.refresh_mask
             <<" bank_installs="<<n_.bank_write<<" warm_bank_reads="<<n_.bank_read
             <<" dir_take="<<n_.dir_issue<<" dir_pay="<<n_.dir_pay<<" dir_lookup="<<n_.lookup
             <<" dir_lookup_way_reads="<<n_.lookup_words<<" dir_write="<<n_.dir_writes
             <<" dir_verify_reads="<<n_.verify_reads<<" dir_verified="<<n_.verify_ok
             <<" paired_dir_writes="<<n_.paired_dir_writes<<" paired_dir_verified="<<n_.paired_dir_verified
             <<" dir_already="<<n_.dir_already<<" dir_way="<<low_way_
             <<" data_lower_row="<<bank_row(A)<<" data_upper_row="<<bank_row(U)
             <<" core1_pair_row="<<initial_pair.word<<" partial_before_row="<<partial_before.word
             <<" partial_after_row="<<partial_after.word<<" both_owner_row="<<both_owner.word
             <<" survivor_row="<<after_core1.word<<" final_row="<<final_row.word
             <<" partial_dir_pay_at="<<partial.time[DirectoryPay]<<" partial_public_pay_at="<<partial.time[PublicPay]
             <<" first_write_at="<<first.time[DirectoryWrite]<<" first_verified_at="<<first.time[VerifyResult]
             <<" first_dir_pay_at="<<first.time[DirectoryPay]<<" first_eject_at="<<first.time[Eject]
             <<" first_public_pay_at="<<first.time[PublicPay]<<" first_public_hold="<<first.public_hold
             <<" survivor_accepted_at="<<warm.time[Intake]<<" after_eject_block="<<n_.after_eject_hold
             <<" last_write_at="<<last.time[DirectoryWrite]<<" last_verified_at="<<last.time[VerifyResult]
             <<" last_public_pay_at="<<last.time[PublicPay]
             <<" peer_public_pay_at="<<high.time[PublicPay]<<" lower_phy_pay_at="<<a.time[PhyPay]<<'\\n';
    d_.final();
}
""")
    swap('        std::cerr<<"FAIL p2_clean_paired_permission_guarded_rs_soc "',
         '        std::cerr<<"FAIL p2_clean_paired_release_guarded_rs_soc "')
    output = src.encode("utf-8")
    inverted = src
    for before, after in reversed(edits):
        if inverted.count(after) != 1:
            raise ValueError(f"nonunique P135 inverse anchor: {after[:120]!r}")
        inverted = inverted.replace(after, before, 1)
    if inverted.encode("utf-8") != raw:
        raise ValueError("P135 inverse did not return the exact measured P133 input")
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
                raise ValueError("written P135 source differs from checked bytes")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
