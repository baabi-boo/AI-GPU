#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Trace a distinct warm page through the original mounted stock fixture."""
import argparse
from hashlib import sha256
from pathlib import Path

EXPECTED="8a77c886112958476ec49600a0cd92dc4db073fe3a29f255a845d72b6031c596"

def once(s,a,b):
    if s.count(a)!=1:raise ValueError(f"unbound P165 driver role {a[:72]}")
    return s.replace(a,b,1)

def main():
    p=argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=EXPECTED:raise ValueError("changed P165 driver")
    s=raw.decode()

    ed=(
        ("    unsigned publish_status, fetch_status;\n",
         "    unsigned publish_status, fetch_status;\n    bool warm_page=false;\n"),
        ("return slot_b() ? reject_src : src_base;", "return (slot_b() ? reject_src : src_base) + (warm_page ? 4u : 0u);"),
        ("return slot_b() ? 128 : 64;", "return (slot_b() ? 128u : 64u) + (warm_page ? 128u : 0u);"),
        ("return slot_b() ? 0x125u : 0x124u;", "return (slot_b() ? 0x125u : 0x124u) + (warm_page ? 0x10u : 0u);"),
        ("    bool seed_error=false, read_error=false;\n",
         """    bool seed_error=false, read_error=false, warm_error=false, warm_seeding=false, warm_active=false;
    unsigned rotate_books=0, rotate_reports=0, rotate_hold=0, old_host_holds=0;
    unsigned revoke_offers=0, revoke_pays=0, reopen_offers=0, reopen_pays=0;
    static constexpr unsigned warm_epoch=0x4165;
"""),
        ("            if(m==\"read-media\") read_error=true;\n",
         "            if(m==\"read-media\") read_error=true;\n            if(m==\"warm-media\") warm_error=true;\n"),
        ("        d.boot_valid=0; d.boot_epoch=provisioning_epoch; d.boot_rsp_ready=0;",
         """        d.boot_valid=0; d.boot_epoch=provisioning_epoch; d.boot_rsp_ready=0;
        d.rotate_valid=0; d.rotate_from_epoch=provisioning_epoch; d.rotate_to_epoch=warm_epoch;
        d.rotate_rsp_ready=0; d.ingest_page_epoch=provisioning_epoch;"""),
        ("        if(d.boot_valid&&d.boot_ready) ++bootstrap_book;\n",
         """        if(d.boot_valid&&d.boot_ready) ++bootstrap_book;
        if(d.rotate_valid&&d.rotate_ready) {
            check(rotate_books==0 && d.rotate_from_epoch==provisioning_epoch &&
                  d.rotate_to_epoch==warm_epoch && ingest_book==2,
                  "rotate did not book the exact old page");
            ++rotate_books;
        }
        if(rotate_books && d.rsp_valid && !d.rsp_ready) {
            check(!revoke_offers && !warm_seeding && d.metadata_read_window_open,
                  "revoke or rewrite escaped an original held host terminal");
            ++old_host_holds;
        }
        if(d.rotate_rsp_valid) {
            check(rotate_books==1 && !d.page_active && d.page_epoch==provisioning_epoch &&
                  d.rotate_rsp_from_epoch==provisioning_epoch && d.rotate_rsp_to_epoch==warm_epoch &&
                  d.rotate_rsp_status==(warm_error?3:0) && d.rotate_rsp_paid_mask==(warm_error?3:15) &&
                  d.rotate_rsp_revoke_paid && bool(d.rotate_rsp_install_paid)==!warm_error &&
                  bool(d.metadata_read_window_open)==!warm_error,
                  "warm result lost paid phases or advanced the public page early");
            if(d.rotate_rsp_ready)++rotate_reports;
            else {
                check(!d.publish_ready&&!d.src_axi_arvalid,"warm ingress opened on held receipt");
                ++rotate_hold;
            }
        }
"""),
        ("""            check(d.seed_epoch==provisioning_epoch && d.seed_index==seed_takes && seed_takes<4 &&
                  unpack<64>(d.seed_data)==seed_image[seed_takes],"unowned seed index/epoch/bytes consumed");""",
         """            const unsigned bias=warm_seeding?4:0;
            check(d.seed_epoch==(warm_seeding?warm_epoch:provisioning_epoch) &&
                  seed_takes>=bias && seed_takes<bias+4 && d.seed_index==seed_takes-bias &&
                  unpack<64>(d.seed_data)==seed_image[seed_takes-bias],
                  "unowned seed index/epoch/bytes consumed");"""),
        ("seed_takes==meta_seed_offers+1&&!d.metadata_activated&&!meta_rd_cfgs,",
         "seed_takes==meta_seed_offers+1&&!d.metadata_activated&&\n                  (warm_seeding?(revoke_pays==1&&!reopen_offers):!meta_rd_cfgs),"),
        ("meta_seed_offers==meta_seed_acks+1&&!meta_rd_cfgs,",
         "meta_seed_offers==meta_seed_acks+1&&(warm_seeding?!reopen_offers:!meta_rd_cfgs),"),
        ("""        if(d.metadata_rd_cfg_fire) {
            check(seed_commits==4&&meta_seed_acks==4&&!meta_rd_cfgs&&!d.metadata_activated,
                  "read configuration escaped before four actual guarded write payments");
            ++meta_rd_cfgs;
        }
        if(d.metadata_rd_cfg_paid) {
            check(meta_rd_cfgs==1&&!meta_rd_paid&&!d.metadata_activated,
                  "read configuration receipt did not correspond to actual paid request");
            ++meta_rd_paid;
        }""",
         """        if(d.metadata_rd_cfg_fire) {
            if(d.p186_rd_cfg_tag==0xaf) {
                check(!revoke_offers && rotate_books==1 && total.outer==2 && cmp_b==4 &&
                      d.staged_tail==128 && d.qualified_tail==128 && d.retired_tail==128 &&
                      !d.slot_live && !d.dispatch_owed && !host_read_debt &&
                      !d.src_axi_arvalid && !d.src_axi_rvalid && !d.rsp_valid &&
                      seed_commits==4 && !d.page_active,"revoke outran real old debt");
                ++revoke_offers;
            } else if(d.p186_rd_cfg_tag==0xb4) {
                check(warm_seeding && revoke_pays==1 && seed_commits==8 && meta_seed_acks==8 &&
                      !reopen_offers && !d.metadata_activated,"new read install outran all four new writes");
                ++reopen_offers;
            } else {
                check(d.p186_rd_cfg_tag==0xae && seed_commits==4 && meta_seed_acks==4 &&
                      !meta_rd_cfgs && !d.metadata_activated,"wrong cold read config");
                ++meta_rd_cfgs;
            }
        }
        if(d.metadata_rd_cfg_paid) {
            if(d.p186_rd_cfg_tag==0xaf) {
                check(revoke_offers==1&&!revoke_pays&&d.p186_rd_cfg_status==1&&!d.metadata_read_window_open,
                      "no actual REVOKED terminal with the closed read window");
                ++revoke_pays;
            } else if(d.p186_rd_cfg_tag==0xb4) {
                check(reopen_offers==1&&!reopen_pays&&d.p186_rd_cfg_status==0&&!d.metadata_activated,
                      "new read configuration was not actually paid");
                ++reopen_pays;
            } else {
                check(d.p186_rd_cfg_tag==0xae && d.p186_rd_cfg_status==0 && meta_rd_cfgs==1 &&
                      !meta_rd_paid && !d.metadata_activated,"cold read configuration not actually paid");
                ++meta_rd_paid;
            }
        }"""),
        ("check(!d.metadata_activated&&!meta_native_writes[lane]&&meta_seed_offers>=lane+1,",
         """check(!d.metadata_activated && meta_native_writes[lane]==unsigned(warm_seeding) &&
                          meta_seed_offers>=lane+1+4u*unsigned(warm_seeding),"""),
        ("check(d.metadata_activated&&d.metadata_read_window_open&&!meta_native_reads[lane]&&",
         """check(d.metadata_activated&&d.metadata_read_window_open&&
                          meta_native_reads[lane]==unsigned(warm_active)&&"""),
        ("f.error=(f.write&&seed_error&&lane==2)||(!f.write&&read_error&&lane==1);",
         "f.error=(f.write&&(warm_seeding?warm_error:seed_error)&&lane==2)||(!f.write&&read_error&&lane==1);"),
        ("check(meta_native_writes[lane]==1&&!meta_writes[lane]&&!meta_storage[lane],",
         """check(meta_native_writes[lane]==1+unsigned(warm_seeding) &&
                              meta_writes[lane]==unsigned(warm_seeding) &&
                              bool(meta_storage[lane])==warm_seeding,"""),
        ("""            check((stage_count == 0 && d.ingress_staged_ticket == 64) ||
                  (stage_count == 1 && d.ingress_staged_ticket == 128), "accepted duplicate or wrong queue stage");""",
         """            check(stage_count<4 && warm_active==(stage_count>=2) && ingesting &&
                  d.ingress_staged_ticket==64u*(stage_count+1) &&
                  d.ingress_staged_ticket==ingesting->ticket(),"accepted duplicate or wrong queue stage");"""),
        ("check(meta_native_reads[lane]==1&&!meta_reads[lane]&&meta_storage[lane],",
         """check(meta_native_reads[lane]==1+unsigned(warm_active) &&
                              meta_reads[lane]==unsigned(warm_active) && meta_storage[lane],"""),
        ("check(!meta_rd_cfgs&&!d.src_axi_arvalid&&!d.boot_rsp_valid,",
         "check((warm_seeding?!reopen_offers:!meta_rd_cfgs)&&!d.src_axi_arvalid&&!d.boot_rsp_valid,"),
        ("        begin(jobs[1]);\n        ax_write(0x120,128);",
         """        d.rotate_valid=1;
        wait([&] { return rotate_books==1; },"verified old page rotation didn't book");
        d.rotate_valid=0;
        hold(hold_edges);
        check(!revoke_offers && d.metadata_read_window_open && !d.page_active && d.slot_live==3,
              "rotation did not close fresh ingest while retaining original slot debts");
        begin(jobs[1]);
        ax_write(0x120,128);"""),
        ("""              total.outer==2&&cmp_b==4,"exact new banked read/write proof or old stock device completion differs");
        output();""",
         """              total.outer==2&&cmp_b==4,"exact new banked read/write proof or old stock device completion differs");
        warm_rollover();"""),
        ("    void output() {",
         """    void warm_rollover() {
        check(old_host_holds>=2*hold_edges,"both old original held host reports were not sampled");
        wait([&] { return revoke_pays==1; },"actual old read-window revoke did not pay");
        check(revoke_offers==1&&d.page_epoch==provisioning_epoch&&!d.page_active&&!d.metadata_activated&&
              !d.metadata_read_window_open&&seed_takes==4&&seed_commits==4&&actual_ar==4&&actual_r==4,
              "closed grant was not a sealed original drain boundary");
        auto older=meta_storage;
        std::array<Job,2> fresh{jobs[1],jobs[2]};
        for(auto& j:fresh) j.warm_page=true;
        const auto a=record_for(fresh[0]), b=record_for(fresh[1]);
        for(unsigned lane=0;lane<4;++lane)
            for(unsigned i=0;i<64;++i) seed_image[lane][i]=(lane<2?a:b)[64*(lane&1u)+i];
        warm_seeding=true;
        for(unsigned lane=0;lane<(warm_error?3u:4u);++lane) {
            d.seed_index=lane;d.seed_epoch=warm_epoch;pack(d.seed_data,seed_image[lane]);
            d.seed_valid=1;
            wait([&] { return seed_takes==5+lane; },"warm seed not accepted in actual order");
            d.seed_valid=0;
        }
        wait([&] { return d.rotate_rsp_valid; },"no real warm activation/failure receipt");
        command(fresh[0]);d.stage_ticket=fresh[0].ticket();d.stage_epoch=fresh[0].epoch();
        d.ingest_page_epoch=warm_epoch;
        hold(hold_edges);
        check(!d.publish_ready&&d.rotate_rsp_valid&&rotate_hold>=hold_edges&&
              ingest_book==2&&stage_goods==2&&actual_ar==4&&actual_r==4,
              "held warm receipt granted a new descriptor");
        d.publish_valid=0;d.rotate_rsp_ready=1;
        wait([&] { return rotate_reports==1; },"warm result receipt never paid");
        d.rotate_rsp_ready=0;
        check(meta_wr_paid==1&&meta_wr_cfgs==1&&meta_rd_paid==1&&meta_rd_cfgs==1&&revoke_pays==1,
              "warm operation synthesized a second writer grant or lost original config");
        if(warm_error) {
            check(!d.page_active&&!d.metadata_activated&&!d.metadata_read_window_open&&
                  d.page_epoch==provisioning_epoch&&seed_takes==7&&seed_commits==6&&meta_seed_acks==7&&
                  meta_writes==std::array<unsigned,4>{2,2,2,1}&&meta_phy_failures==1&&meta_native_errors==1&&
                  !reopen_offers&&!reopen_pays&&meta_storage[2]==older[2]&&meta_storage[3]==older[3]&&
                  actual_ar==4&&actual_r==4&&d.staged_tail==128&&total.outer==2,
                  "real third warm write failure did not preserve exact prefix and zero reopen");
            for(unsigned lane=0;lane<2;++lane)
                check(meta_storage[lane]&&*meta_storage[lane]==encode(seed_image[lane]),
                      "older paid replacement prefix vanished");
        } else {
            check(d.page_active&&d.metadata_activated&&d.page_epoch==warm_epoch && reopen_offers==1 &&
                  reopen_pays==1&&seed_commits==8&&meta_seed_acks==8,
                  "new page activated without all paid warm ownership");
            for(unsigned lane=0;lane<4;++lane)
                check(meta_storage[lane]&&*meta_storage[lane]==encode(seed_image[lane]),
                      "warm stored codeword is not the true second input");
            // Qualified and distinct job identity, but stale page version:
            // this offer may not create an AR, capture, or a new stage.
            command(fresh[0]);d.stage_ticket=fresh[0].ticket();d.stage_epoch=fresh[0].epoch();
            d.ingest_page_epoch=provisioning_epoch;
            hold(hold_edges);
            check(!d.publish_ready&&ingest_book==2&&actual_ar==4&&stage_goods==2,
                  "stale page version entered the retained stock queue");
            d.publish_valid=0;d.ingest_page_epoch=warm_epoch;warm_active=true;
            acquire(fresh[0]);acquire(fresh[1]);
            check(ingest_book==4&&stage_goods==4&&ingest_responses==4&&actual_ar==8&&actual_r==8&&
                  d.staged_tail==256&&d.qualified_tail==128&&d.retired_tail==128&&d.slot_live==3&&
                  total.launches==2&&total.outer==2&&cmp_b==4&&meta_reads==std::array<unsigned,4>{2,2,2,2},
                  "new page did not stage two real changed descriptors or minted a second dispatch");
        }
        std::cout<<"PASS p186_metadata_warm checks="<<checks<<" cycles="<<cycles
                 <<" mode="<<(warm_error?"warm-media":"warm-ok")
                 <<" host_paid="<<total.outer<<" old_host_hold="<<old_host_holds
                 <<" revoke_offer="<<revoke_offers<<" revoke_pay="<<revoke_pays
                 <<" reopen_offer="<<reopen_offers<<" reopen_pay="<<reopen_pays
                 <<" writes="<<meta_seed_acks<<" commits="<<seed_commits
                 <<" reads="<<actual_r<<" stage_paid="<<stage_goods<<" warm_hold="<<rotate_hold<<'\\n';
        d.final();
    }
    void output() {"""),
    )
    for before,after in ed:s=once(s,before,after)
    with a.out.open("x") as f:f.write(s)


if __name__=="__main__":main()
