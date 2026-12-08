#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive two mounted P134 error witnesses without weakening the P133 baseline.

The input is the exact measured generated P133 C++ checker. This projection
keeps its real stock transport and SRAM scoreboards, adding independent
storage, bank, directory and public-result expectations for the two cuts.
Directory CE takes a separate decoder-input-only SV model; the backing
media case uses the unchanged model's real completion interface.
"""

import argparse
import hashlib
import json
from pathlib import Path

INPUT_SHA = "dff85df6ab6bc5dcc3e4403866cf30a56a56f6a4e4ff8915cfbde0e622679aae"
INPUT_GIT = "005d41748e94c1b48e90a607616dd8bd6073b9d4"
FILENAME = "tb_p2_clean_paired_permission_mount_faults.cpp"


def digests(raw: bytes) -> tuple[str, str]:
    git = hashlib.sha1(f"blob {len(raw)}\0".encode("ascii") + raw).hexdigest()
    return hashlib.sha256(raw).hexdigest(), git


def project(raw: bytes) -> tuple[bytes, dict]:
    if digests(raw) != (INPUT_SHA, INPUT_GIT):
        raise ValueError("input differs from the exact measured P133 mounted driver")
    src = raw.decode("utf-8")
    edits: list[tuple[str, str]] = []

    def swap(before: str, after: str) -> None:
        nonlocal src
        if before == after or src.count(before) != 1:
            raise ValueError(f"nonunique or unchanged P133 anchor: {before[:120]!r}")
        src = src.replace(before, after, 1)
        edits.append((before, after))

    def section(start: str, end: str, after: str) -> None:
        if src.count(start) != 1 or src.count(end) != 1:
            raise ValueError(f"nonunique P133 section: {start!r}, {end!r}")
        lo = src.index(start)
        hi = src.index(end, lo + len(start))
        swap(src[lo:hi], after)

    swap("""// The same physical line holds two clean permissions through real P2 mesh,
// stock order, paired data SRAM, P132 ECC directory and modeled RS backing.
""", """// Mounted fault boundaries through the same real P2 mesh, stock order,
// paired data SRAM, P132 ECC directory and modeled RS backing as P133.
""")
    swap("constexpr unsigned CrossId = 0xad;",
         "constexpr unsigned CrossId = 0xad, CeId = 0xc4, RetryId = 0xc5;\n"
         "constexpr unsigned StorageMedia = 8, EndpointMedia = 11, DirCe = 7, DataBit0Syndrome = 7;")
    swap("constexpr Wide High=permission(H,6,0,1);\n",
         "constexpr Wide High=permission(H,6,0,1), AddedUpper=permission(A,1,2,3);\n"
         "static_assert(AddedUpper==0x807e);\n")
    swap("enum class Kind { Fill, Hit, Release, ReleaseDenied };",
         "enum class Mode { DirectoryCe, MediaError };\n"
         "enum class Kind { Fill, Hit, Release, ReleaseDenied, AuthorityCe, WarmAcquire, MediaError };")
    section("    bool external_read() const ", "    Beat expected_data() const ", """    bool external_read() const { return kind==Kind::Fill||err(); }
    bool storage_needed() const { return !releasing(); }
    bool real_bank() const { return storage_needed()&&!err(); }
    bool legal() const { return true; } // The two failing requests are both lawful at ingress.
    bool release_ok() const { return kind==Kind::Release; }
    bool release_denied() const { return kind==Kind::ReleaseDenied; }
    bool dir_ce() const { return kind==Kind::AuthorityCe; }
    bool err() const { return kind==Kind::MediaError; }
    bool releasing() const { return release_ok()||release_denied(); }
    bool needs_dir() const { return !err(); }
    bool public_shared() const { return real_bank()&&!dir_ce(); }
    bool writes_permission() const { return kind==Kind::Fill||release_ok()||kind==Kind::WarmAcquire; }
    unsigned dir_status() const {
        if(dir_ce())return DirCe;
        if(!needs_dir())return 0;
        return writes_permission()?DirApplied:kind==Kind::Hit?DirAlready:DirNotReader;
    }
    unsigned order_state() const { return releasing()?DirSI:DirIS; }
    unsigned storage_status() const { return err()?StorageMedia:external_read()?ReadFilled:ReadHit; }
    unsigned endpoint_status() const { return err()?EndpointMedia:external_read()?EndpointFilled:EndpointHit; }
""")
    swap("    unsigned shared=0, release_ack=0, release_nack=0, mesh_same_node=0;\n",
         """    unsigned shared=0, release_ack=0, release_nack=0, mesh_same_node=0;
    unsigned ce_inputs=0, ce_decodes=0, ce_dir_pays=0, directory_nacks=0, media_nacks=0;
    unsigned ce_syndrome=0, ce_status=0, media_status=0, media_token=None;
""")
    swap("""             directory_code(Both)==DirectoryCode{0x8076,0xe4}&&directory_code(Upper)==DirectoryCode{0x8064,0xac},
""","""             directory_code(Both)==DirectoryCode{0x8076,0xe4}&&directory_code(Upper)==DirectoryCode{0x8064,0xac}&&
             directory_code(AddedUpper)==DirectoryCode{0x807e,0xc7}&&
             (directory_code(Both).parity^directory_code(Both^1u).parity)==DataBit0Syndrome,
""")
    swap("    void run();\n", """    void run(Mode mode);
""")
    swap("    void take(Trial& t,bool hold=true);\n", """    void take(Trial& t,bool hold=true);
    void finish(Mode mode,const Trial& a,const Trial& high,const Trial* ce=nullptr,
                const Trial* retry=nullptr,DirectoryCode after_ce={});
""")
    section("            need(bit(d_.rsp_dir_paid,s)&&", "            ++n_.slice_out;",
"""            need(bit(d_.rsp_dir_paid,s)==t.needs_dir()&&d_.rsp_dir_status[s]==t.dir_status()&&
                 bit(d_.rsp_storage_paid,s)==t.storage_needed()&&
                 d_.rsp_storage_status[s]==(t.storage_needed()?t.storage_status():0u)&&
                 (!t.releasing()||(!t.seen(StorageCmd)&&!t.seen(EndpointCmd)&&!t.seen(P2Req)&&
                                  !t.seen(BankReq)&&!t.seen(Cas)))&&
                 (!t.err()||(!t.seen(DirCmd)&&!t.seen(LookupRead)&&!t.seen(BankReq)))&&
                 (!t.public_shared()||t.time[DirectoryPay]+1<n_.cycles),
                 "slice terminal did not retain separate paid storage/authority, FINALIZE, or clean no-directory media denial");
            if(t.needs_dir())
                later(t,SliceRsp,DirectoryPay,"actual slice result preceded accepted original typed directory terminal");
            else
                later(t,SliceRsp,StorageRsp,"actual media denial preceded paid original storage error");
""")
    swap("            need(prior(t,OrderIssue)&&(!t.real_bank()||prior(t,StorageRsp))&&\n",
         "            need(t.needs_dir()&&prior(t,OrderIssue)&&(!t.storage_needed()||prior(t,StorageRsp))&&\n")
    swap('        need(prior(t,DirCmd)&&init_rows_[s]==8,"actual P132 physical action without earlier original directory capture");\n',
         '        need(t.needs_dir()&&prior(t,DirCmd)&&init_rows_[s]==8,\n'
         '             "actual P132 physical action without earlier original directory capture or after a storage error");\n')
    swap("""            for(unsigned w=0;w<4;++w)if(bit(dec_in,w)) {
                const auto expect=directory_[s][w][set_n];
                need(actual_dir_code(d_.dir_ram_rcode[s][w])==expect&&
                     actual_dir_code(d_.dir_decoder_input_code[s][w])==expect,
                     "stock RAM return or true ECC decoder input substituted original codeword");
            }
""","""            const bool target=t.dir_ce()&&!checking;
            if(target) {
                need(s==0&&t.dir_way==0&&set_n==0&&t.addr==U&&t.packet_id==CeId&&t.core==1&&
                     t.partition==1&&t.sector_mask==2&&t.old_row==Both&&prior(t,StorageRsp),
                     "decoder-only perturbation did not target the actual retained post-data directory request and physical way");
                ++n_.ce_inputs;
            }
            for(unsigned w=0;w<4;++w)if(bit(dec_in,w)) {
                const auto ram=directory_[s][w][set_n];
                auto expected_input=ram;
                if(target&&w==t.dir_way)expected_input.word^=1;
                need(actual_dir_code(d_.dir_ram_rcode[s][w])==ram&&
                     actual_dir_code(d_.dir_decoder_input_code[s][w])==expected_input,
                     "real RAM return differed from retained codeword or exact decoder-only input contrast");
            }
""")
    swap("""            need(t.dir_way<4&&t.seen(origin)&&t.time[origin]+1==n_.cycles&&
                 dec_out==(checking?(1u<<t.dir_way):15u)&&
                 !(d_.dir_decoder_ce[s]|d_.dir_decoder_ue[s])&&
                 (d_.dir_decoder_row_canonical[s]&dec_out)==dec_out,
                 "real P132 ECC returned unowned, unclean, or noncanonical lookup/verify decode");
            for(unsigned w=0;w<4;++w)if(bit(dec_out,w))
                need(d_.dir_decoder_output_row[s][w]==directory_[s][w][set_n].word&&
                     d_.dir_decoder_syndrome[s][w]==0,"actual decoded canonical row disagreed with physically returned bytes");
""","""            const bool target=t.dir_ce()&&!checking;
            need(t.dir_way<4&&t.seen(origin)&&t.time[origin]+1==n_.cycles&&
                 dec_out==(checking?(1u<<t.dir_way):15u)&&
                 d_.dir_decoder_ce[s]==(target?(1u<<t.dir_way):0u)&&!d_.dir_decoder_ue[s]&&
                 (d_.dir_decoder_row_canonical[s]&dec_out)==dec_out,
                 "real P132 registered ECC did not uniquely classify the selected returned codeword");
            for(unsigned w=0;w<4;++w)if(bit(dec_out,w))
                need(d_.dir_decoder_output_row[s][w]==directory_[s][w][set_n].word&&
                     d_.dir_decoder_syndrome[s][w]==(target&&w==t.dir_way?DataBit0Syndrome:0u),
                     "actual decoded row or syndrome disagreed with the independently matched RAM return");
            if(target) {
                ++n_.ce_decodes;
                n_.ce_syndrome=d_.dir_decoder_syndrome[s][t.dir_way];
            }
""")
    swap("            const bool known_row=t.kind!=Kind::ReleaseDenied;\n",
         "            const bool known_row=!t.release_denied()&&!t.dir_ce();\n")
    swap("""                 !bit(d_.dir_rsp_fault_valid|d_.dir_rsp_ecc_ce|d_.dir_rsp_ecc_ue,s)&&
                 !d_.dir_rsp_ecc_syndrome[s]&&!d_.dir_rsp_fault_way[s],
""","""                 bit(d_.dir_rsp_fault_valid,s)==t.dir_ce()&&bit(d_.dir_rsp_ecc_ce,s)==t.dir_ce()&&
                 !bit(d_.dir_rsp_ecc_ue,s)&&d_.dir_rsp_fault_way[s]==(t.dir_ce()?t.dir_way:0u)&&
                 d_.dir_rsp_ecc_syndrome[s]==(t.dir_ce()?DataBit0Syndrome:0u)&&
                 (!t.dir_ce()||(!t.seen(DirectoryWrite)&&!t.seen(VerifyRead)&&!t.seen(EncodeIn))),
""")
    swap("                n_.dir_denied+=unsigned(t.dir_status()==DirNotReader);\n",
         """                n_.dir_denied+=unsigned(t.dir_status()==DirNotReader);
                if(t.dir_ce()) { ++n_.ce_dir_pays; n_.ce_status=d_.dir_rsp_status[s]; }
""")
    swap("            need(t.real_bank()&&prior(t,OrderIssue)&&!t.seen(StorageCmd)&&!t.seen(DirCmd)&&\n",
         "            need(t.storage_needed()&&prior(t,OrderIssue)&&!t.seen(StorageCmd)&&!t.seen(DirCmd)&&\n")
    swap("            need(t.real_bank()&&prior(t,EndpointRsp)&&!t.seen(StorageRsp)&&!t.seen(DirCmd)&&\n",
         "            need(t.storage_needed()&&prior(t,EndpointRsp)&&!t.seen(StorageRsp)&&!t.seen(DirCmd)&&\n")
    swap("                 t.sector_mask==(1u<<sector_index(t.addr))&&d_.storage_rsp_way[s]==PrefWay&&\n",
         "                 t.sector_mask==(1u<<sector_index(t.addr))&&d_.storage_rsp_way[s]==(t.err()?0u:PrefWay)&&\n")
    swap("            if(bit(d_.storage_rsp_ready,s)) { mark(t,StorageRsp); ++n_.storage_results; }\n",
         """            if(bit(d_.storage_rsp_ready,s)) {
                mark(t,StorageRsp);++n_.storage_results;
                if(t.err())n_.media_status=d_.storage_rsp_status[s];
            }
""")
    swap("                n_.phy_errors+=f->owner->err();\n",
         """                if(f->owner->err()) {
                    need(l==0&&f->owner->h==0&&f->owner->core==1&&f->owner->addr==A&&
                         f->owner->packet_id==CrossId&&n_.media_token==None&&n_.peer_before_lower_phy==1,
                         "modeled error did not pay original accepted lower READ debt after the genuine peer");
                    n_.media_token=f->token;
                    ++n_.phy_errors;
                }
""")
    swap("            (t->err()||t->release_denied())?Rsp::COH_RSP_NACK:\n",
         "            (t->err()||t->dir_ce()||t->release_denied())?Rsp::COH_RSP_NACK:\n")
    swap("""             r.grant_state==(t->real_bank()?Grant::MOESI_S:Grant::MOESI_I)&&
             bytes(r.data)==t->expected_data()&&!r.dirty&&!r.ecc_ce&&!r.ecc_ue&&r.poison==!t->legal(),
             "core result lost whole address/ID/physical source or conflated local poison, media NACK, and clean DATA_S");
""","""             r.grant_state==(t->public_shared()?Grant::MOESI_S:Grant::MOESI_I)&&
             bytes(r.data)==(t->public_shared()?t->expected_data():Beat{})&&
             !r.dirty&&!r.ecc_ce&&!r.ecc_ue&&r.poison==!t->legal(),
             "core result lost original identity or conflated paid directory CE, media error and clean DATA_S");
""")
    swap("            n_.shared+=unsigned(t->real_bank());n_.release_ack+=t->release_ok();n_.release_nack+=t->release_denied();\n",
         """            n_.shared+=unsigned(t->public_shared());n_.release_ack+=t->release_ok();n_.release_nack+=t->release_denied();
            n_.directory_nacks+=t->dir_ce();n_.media_nacks+=t->err();
""")
    swap("void Bench::run() {\n", "void Bench::run(Mode mode) {\n")
    swap("    auto& a=offer(1,A,CrossId,Kind::Fill,data_a,0,Low,true);\n",
         "    auto& a=offer(1,A,CrossId,mode==Mode::MediaError?Kind::MediaError:Kind::Fill,data_a,0,Low,true);\n")
    swap("    ++n_.peer_before_lower_phy;\n\n", """    ++n_.peer_before_lower_phy;

    if(mode==Mode::MediaError) {
        phase_="pay matching modeled lower READ error, never offer directory or install the failed row";
        const auto original_rows=rows_[0];
        const auto original_meta=actual_meta(0);
        const auto original_dir=directory_[0];
        const auto no_low_effect=[&] {
            return rows_[0]==original_rows&&actual_meta(0)==original_meta&&directory_[0]==original_dir&&
                   !actual_meta(0).valid&&!actual_meta(0).dirty&&
                   unpack<72>(d_.raw_codeword[0][0])==original_rows[0]&&
                   unpack<72>(d_.raw_codeword[0][1])==original_rows[1]&&
                   !bit(d_.dir_cmd_valid|d_.dir_rsp_valid|d_.commit_fire|d_.slice_parked|d_.dir_parked,0)&&
                   !a.seen(DirCmd)&&!a.seen(LookupRead)&&!a.seen(DirectoryPay)&&!a.seen(DirectoryWrite)&&
                   !a.seen(BankReq)&&!a.seen(BankAck);
        };
        need(lower_unpaid()&&no_low_effect(),"failed lower test did not begin at unspent original physical READ debt");
        a.release=true;
        until([&]{return a.held.has_value();},"matching modeled lower READ failure did not surface a held public NACK");
        need(prior(a,PhyPay)&&prior(a,FgPay)&&prior(a,BackPay)&&prior(a,TypedPay)&&
             prior(a,EndpointRsp)&&prior(a,StorageRsp)&&prior(a,OrderRetire)&&prior(a,Eject)&&
             high.time[PublicPay]<a.time[PhyPay]&&n_.media_token==token&&!a.seen(PublicPay)&&no_low_effect(),
             "matched READ failure lost paid native/typed provenance, escaped retirement, or emitted authority work");
        take(a);
        step(Hold);
        need(a.public_hold>=Hold&&no_low_effect()&&d_.media_open&&!d_.slice_parked&&
             actual_meta(1)==expected_meta(H,6,2)&&unpack<72>(d_.raw_codeword[1][1])==sram_code(data_h)&&
             actual_dir_code(d_.dir_ram_rows[1][high_way_][dir_set(H)])==directory_code(High),
             "owned media NACK changed low authority/data, parked the healthy profile, or damaged the independent peer");
        finish(mode,a,high);
        return;
    }

""")
    section('    phase_="true upper PUTS by the lower-only reader',
            "} // namespace\n\nint main(", """    phase_="paid warm upper data does not grant before true corrected directory response";
    need(low_way_==0&&actual_pair_stays(),"decoder variant's selected physical way or actual paired data changed before challenge");
    auto& ce=offer(1,U,CeId,Kind::AuthorityCe,data_u,Both,Both);
    until([&]{return ce.held.has_value();},"true corrected directory denial did not expose a stable public terminal");
    const auto after_ce=actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)]);
    need(u.time[PublicPay]<ce.time[Intake]&&ce.dir_way==low_way_&&
         prior(ce,BankAck)&&prior(ce,StorageRsp)&&prior(ce,LookupResult)&&prior(ce,DirectoryPay)&&
         prior(ce,OrderRetire)&&prior(ce,Eject)&&!ce.seen(PublicPay)&&
         !ce.seen(P2Req)&&!ce.seen(Cas)&&!ce.seen(DirectoryWrite)&&!ce.seen(VerifyRead)&&
         n_.ce_inputs==1&&n_.ce_decodes==1&&n_.ce_dir_pays==1&&
         after_ce==directory_code(Both)&&actual_pair_stays(),
         "corrected-directory denial lost genuinely paid warm data, mutated a sibling, or invented verified permission");
    take(ce);
    need(ce.public_hold>=Hold&&actual_pair_stays()&&
         actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)])==after_ce&&!d_.slice_parked&&!d_.dir_parked,
         "held public CE denial mutated original rows or parked the frozen nonfatal CE path");

    phase_="fresh clean warm upper request earns same-way verified authority before actual grant";
    auto& retry=offer(1,U,RetryId,Kind::WarmAcquire,data_u,Both,AddedUpper);
    take(retry);
    step(Hold);
    need(ce.time[PublicPay]<retry.time[Intake]&&ce.packet_id!=retry.packet_id&&
         retry.dir_way==low_way_&&prior(retry,BankAck)&&prior(retry,StorageRsp)&&
         prior(retry,DirectoryWrite)&&prior(retry,VerifyResult)&&prior(retry,DirectoryPay)&&
         !retry.seen(P2Req)&&!retry.seen(Cas)&&actual_pair_stays()&&
         actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)])==directory_code(AddedUpper),
         "fresh retry granted stale data/authority without exact same-way verified selected-half edit");
    finish(mode,a,high,&ce,&retry,after_ce);
}

void Bench::finish(Mode mode,const Trial& a,const Trial& high,const Trial* ce,const Trial* retry,
                   DirectoryCode after_ce) {
    const bool dir=mode==Mode::DirectoryCe;
    const unsigned jobs=dir?5u:2u, reads=dir?3u:2u, bank_writes=dir?3u:1u;
    const unsigned dir_pays=dir?5u:1u, dir_writes=dir?4u:1u;
    need(!offers_[0]&&!offers_[1]&&!core_owned_[0]&&!core_owned_[1]&&!slice_owned_[0]&&!slice_owned_[1]&&
         !awaiting_bank_[0]&&!awaiting_bank_[1]&&
         std::none_of(flights_.begin(),flights_.end(),[](const auto& f){return f.has_value();}),
         "final exact success/denial failed to settle original owners and bank/PHY debt");
    need(init_rows_==std::array<unsigned,2>{8,8}&&
         order_retired_==std::array<unsigned,2>{dir?4u:1u,1u}&&
         n_.declarations==1&&n_.legal==jobs&&!n_.rejected&&n_.core_in==jobs&&n_.core_out==jobs&&
         n_.guard==jobs&&n_.mesh_in==jobs&&n_.mesh_out==jobs&&n_.slice_in==jobs&&n_.slice_out==jobs&&n_.eject==jobs&&
         n_.order_issue==jobs&&n_.order_alloc==jobs&&n_.order_retire==jobs&&n_.mesh_same_node==unsigned(dir)&&
         n_.storage==jobs&&n_.storage_results==jobs&&n_.p2==reads&&n_.backing==reads&&n_.foreground==reads&&
         n_.typed_read==reads&&n_.phy_reads==reads&&n_.phy_pay==reads&&n_.phy_errors==unsigned(!dir)&&
         n_.read_lane_mask==(dir?11u:9u)&&n_.bank_write==bank_writes&&n_.bank_read==(dir?2u:0u)&&
         n_.bank_ack==bank_writes+n_.bank_read&&n_.shared==jobs-1&&n_.release_ack==0&&n_.release_nack==0&&
         n_.directory_nacks==unsigned(dir)&&n_.media_nacks==unsigned(!dir)&&
         n_.dir_issue==dir_pays&&n_.dir_pay==dir_pays&&n_.lookup==dir_pays&&n_.lookup_words==4*dir_pays&&
         n_.verify_reads==dir_writes&&n_.verify_ok==dir_writes&&n_.dir_enc==dir_writes&&n_.dir_writes==dir_writes&&
         !n_.dir_already&&!n_.dir_denied&&n_.ce_inputs==unsigned(dir)&&n_.ce_decodes==unsigned(dir)&&n_.ce_dir_pays==unsigned(dir)&&
         n_.closed_hold>=Hold&&n_.held_a_phy==2*Hold&&n_.peer_before_lower_phy==1&&n_.after_eject_hold==(dir?Hold:0u)&&
         high.time[PublicPay]<a.time[PhyPay]&&a.time[OrderRetire]<a.time[Eject]&&a.time[Eject]<a.time[PublicPay],
         "real core, transport, distinct storage and directory debt counts did not reconcile");
    need(dir?(ce&&retry&&n_.media_token==None&&n_.media_status==0&&n_.ce_status==DirCe&&
              n_.ce_syndrome==DataBit0Syndrome):
             (!ce&&!retry&&n_.media_token!=None&&n_.media_status==StorageMedia&&n_.ce_status==0&&n_.ce_syndrome==0),
         "fault proof mixed decoder CE and ordinary modeled PHY READ error boundaries");
    std::cout<<"PASS p2_clean_paired_permission_guarded_rs_soc_"<<(dir?"directory_ce":"media_error")
             <<" checks="<<n_.checks<<" cycles="<<n_.cycles<<" declarations="<<n_.declarations
             <<" core_take="<<n_.core_in<<" core_pay="<<n_.core_out<<" order_alloc="<<n_.order_alloc
             <<" order_retire="<<n_.order_retire<<" ejection="<<n_.eject
             <<" storage_take="<<n_.storage<<" storage_pay="<<n_.storage_results
             <<" shared="<<n_.shared<<" directory_nack="<<n_.directory_nacks<<" media_nack="<<n_.media_nacks
             <<" p2_read="<<n_.p2<<" backing_read="<<n_.backing<<" foreground_read="<<n_.foreground
             <<" typed_read="<<n_.typed_read<<" phy_read="<<n_.phy_reads<<" phy_pay="<<n_.phy_pay
             <<" phy_read_error="<<n_.phy_errors<<" phy_read_lanes="<<n_.read_lane_mask
             <<" autonomous_refresh_lanes="<<n_.refresh_mask
             <<" bank_installs="<<n_.bank_write<<" warm_bank_reads="<<n_.bank_read
             <<" dir_take="<<n_.dir_issue<<" dir_pay="<<n_.dir_pay<<" dir_lookup="<<n_.lookup
             <<" dir_lookup_way_reads="<<n_.lookup_words<<" dir_write="<<n_.dir_writes
             <<" dir_verify_reads="<<n_.verify_reads<<" dir_verified="<<n_.verify_ok
             <<" peer_public_paid_lower_owed="<<n_.peer_before_lower_phy
             <<" peer_public_pay_at="<<high.time[PublicPay]<<" lower_phy_pay_at="<<a.time[PhyPay];
    if(dir) {
        const auto new_dir=actual_dir_code(d_.dir_ram_rows[0][low_way_][dir_set(A)]);
        std::cout<<" ce_input="<<n_.ce_inputs<<" ce_decode="<<n_.ce_decodes
                 <<" ce_pay="<<n_.ce_dir_pays<<" ce_status="<<n_.ce_status<<" ce_syndrome="<<n_.ce_syndrome
                 <<" same_dir_way="<<ce->dir_way<<" lower_bank_row="<<bank_row(A)<<" upper_bank_row="<<bank_row(U)
                 <<" denied_row="<<after_ce.word<<" denied_parity="<<unsigned(after_ce.parity)
                 <<" retried_row="<<new_dir.word<<" retried_parity="<<unsigned(new_dir.parity)
                 <<" ce_storage_pay_at="<<ce->time[StorageRsp]<<" ce_dir_take_at="<<ce->time[DirCmd]
                 <<" ce_dir_pay_at="<<ce->time[DirectoryPay]<<" ce_public_pay_at="<<ce->time[PublicPay]
                 <<" ce_public_held="<<ce->public_hold<<" retry_verified_at="<<retry->time[VerifyResult]
                 <<" retry_public_pay_at="<<retry->time[PublicPay];
    } else {
        std::cout<<" media_storage_status="<<n_.media_status<<" media_phy_token="<<n_.media_token
                 <<" media_storage_pay_at="<<a.time[StorageRsp]<<" media_order_retire_at="<<a.time[OrderRetire]
                 <<" media_public_pay_at="<<a.time[PublicPay]<<" media_public_held="<<a.public_hold;
    }
    std::cout<<'\\n';
    d_.final();
}
""")
    swap("""    if(argc!=1)return 2;
    try {
        VerilatedContext ctx;ctx.commandArgs(argc,argv);
        Bench b(ctx);b.run();return 0;
""", """    if(argc!=2)return 2;
    const auto mode=std::string(argv[1]);
    if(mode!="--directory-ce"&&mode!="--media-error")return 2;
    try {
        VerilatedContext ctx;ctx.commandArgs(argc,argv);
        Bench b(ctx);b.run(mode=="--directory-ce"?Mode::DirectoryCe:Mode::MediaError);return 0;
""")
    out = src.encode("utf-8")
    inverse = src
    for before, after in reversed(edits):
        if inverse.count(after) != 1:
            raise ValueError(f"nonunique P134 inverse anchor: {after[:120]!r}")
        inverse = inverse.replace(after, before, 1)
    if inverse.encode("utf-8") != raw:
        raise ValueError("P134 inverse did not return the exact input")
    sha, git = digests(out)
    return out, {
        "bytes": len(out), "edits": len(edits), "filename": FILENAME, "git_blob": git,
        "input_git_blob": INPUT_GIT, "input_sha256": INPUT_SHA, "inverse_verified": True, "sha256": sha,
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
        out, receipt = project(args.source.read_bytes())
        if args.output_dir is not None:
            args.output_dir.mkdir()
            target = args.output_dir / FILENAME
            with target.open("xb") as stream:
                stream.write(out)
            if target.read_bytes() != out:
                raise ValueError("written P134 C++ differs from checked bytes")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
