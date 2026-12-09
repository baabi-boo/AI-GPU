#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Prove the original source comes from paid guarded PHY writes, not preload."""
import argparse
from hashlib import sha256
from pathlib import Path

SOURCE="9f869b0a4e9c2798e195bce5ac806060bdfd294bcc3cd75045de0a03a83df727"

def one(s,before,after):
    if s.count(before)!=1:
        raise ValueError(f"expected one exact P216 host anchor: {before!r}")
    return s.replace(before,after,1)

def project(s):
    s=one(s,"#include <deque>","#include <deque>\n#include <optional>")
    s=one(s,"struct Flight { unsigned token, beat, due; bool write=false; };",
        '''struct Flight {
    unsigned token, beat, due;
    bool write=false, cold=false;
    Code escrow{};
};''')
    s=one(s,"    bool bad_crc, bad_read, media_error;",
          "    bool bad_crc, bad_read, media_error, boot_media;")
    s=one(s,"    std::array<Code,owned> media{};",
        '''    std::array<Beat,owned> source_payload{};
    std::array<std::optional<Code>,owned> source_media{};
    std::array<bool,256> cold_native{}, cold_native_write{};
    std::array<unsigned,owned> cold_native_w{}, cold_native_r{}, cold_native_wp{}, cold_native_rp{};
    std::array<unsigned,owned> cold_phy_w{}, cold_phy_r{}, cold_phy_wp{}, cold_phy_rp{};
    unsigned boot_start=0, boot_data_count=0, boot_hold=0, boot_paid=0, boot_mount=0;
    unsigned boot_paid_cycle=0, boot_blocked_import=0, c4_w=0, c4_r=0, c4_wp=0, c4_rp=0;''')
    s=one(s,"                    } else code=media[f.beat-first];",
        '''                    } else {
                        require(f.beat>=first && f.beat<first+owned,"unknown original source PHY beat");
                        const unsigned i=f.beat-first;
                        if(!f.write) {
                            require(source_media[i].has_value(),"read attempted to use non-installed source");
                            code=*source_media[i];
                            if(f.cold && boot_media && i+1==owned) d.phy_cpl_error|=1u<<c;
                        }
                    }''')
    s=one(s,"    void observe_memory() {",r'''    void observe_boot() {
        require(!d.cold_protocol_fault && !d.cold_import_identity_fault && !d.phy_witness_fault,
                "unexpected cold source ownership fault");
        if(d.boot_start_valid && d.boot_start_ready)
            require(++boot_start==1 && d.boot_start_id==epoch,"invalid or duplicate original boot start");
        if(d.boot_data_valid && d.boot_data_ready)
            require(boot_start==1 && d.boot_data_id==epoch && boot_data_count<owned &&
                    d.boot_data_addr==64*(first+boot_data_count++),"host payload escaped exact boot aperture");
        if(d.c4_req_valid && d.c4_req_ready) {
            const bool write=d.c4_req_op==1;
            const unsigned i=write?c4_w:c4_r;
            require(!boot_paid && i<owned && d.c4_req_beat==first+i &&
                    d.c4_req_tag==2*i+unsigned(!write) && (write||d.c4_req_op==0) &&
                    (write?boot_data_count>i:c4_wp>i),"c4 request used foreign direction, scope or debt");
            if(write) ++c4_w;
            else ++c4_r;
        }
        if(d.c4_rsp_valid && d.c4_rsp_ready) {
            const bool write=d.c4_rsp_op==1;
            const unsigned i=write?c4_wp:c4_rp;
            require(!boot_paid && i<owned && (write||d.c4_rsp_op==0) &&
                    d.c4_rsp_tag==2*i+unsigned(!write) && !d.c4_rsp_corrected &&
                    d.c4_rsp_error==(!write&&boot_media&&i+1==owned) &&
                    (write?(c4_w>i&&cold_native_wp[i]==1):(c4_r>i&&cold_native_rp[i]==1)),
                    "c4 original paid return crossed debt, code or scope");
            if(write) ++c4_wp;
            else ++c4_rp;
        }
        if(boot_paid && !boot_media)
            require(d.source_open==(t>=boot_paid_cycle+2),
                    "source openness did not follow the separate stock mount verification edge");
        if(!d.source_open) {
            require(!d.import_ready && !launch && !feed && !d.feed_terminal_valid,
                    "still blocked cold source permitted a fresh import or native feed");
            if(d.import_valid && setup_pay==1) ++boot_blocked_import;
        } else
            require(!boot_media && boot_paid==1 && boot_mount==1 && d.source_prepared &&
                    !d.boot_guard_active && d.boot_mounted,"open source lacked settled mount evidence");
        if(d.boot_rsp_valid) {
            require(boot_start==1 && boot_data_count==owned && c4_wp==owned && c4_rp==owned &&
                    d.boot_rsp_id==epoch && d.boot_rsp_status==(boot_media?3:0) &&
                    d.boot_rsp_committed_beats==owned && d.boot_rsp_verified_beats==(boot_media?owned-1:owned) &&
                    d.boot_rsp_fault_addr_valid==boot_media &&
                    (!boot_media||d.boot_rsp_fault_addr==64*(first+owned-1)) && !d.source_open &&
                    !d.import_ready && !d.boot_guard_active && d.native_debt_clear,
                    "original boot receipt or pay-before-mount behavior changed");
            if(d.boot_rsp_ready) {
                require(boot_hold>=hold && ++boot_paid==1,"boot receipt paid early or twice");
                boot_paid_cycle=t;
            }
            else ++boot_hold;
        }
        if(d.boot_mount_fire)
            require(!boot_media && d.boot_rsp_valid && d.boot_rsp_ready && boot_paid==1 &&
                    ++boot_mount==1 && !d.source_open,"source mounted without original qualified payment");
    }
    void observe_memory() {''')
    s=one(s,"            if(d.native_req_write) {",
        '''            const bool cold=beat>=first && beat<first+owned && !boot_paid;
            if(cold) {
                const unsigned i=beat-first;
                const bool write=d.native_req_write;
                require(!launch && (write?c4_w>i:c4_r>i),"cold L2 guard reached memory without its c4 acceptance");
                if(d.native_req_ready) {
                    require(!native_owned[id] && (write?++cold_native_w[i]:++cold_native_r[i])==1,
                            "duplicate native cold READ/WRITE ownership");
                    native_owned[id]=beat;
                    cold_native[id]=true;
                    cold_native_write[id]=write;
                }
            } else if(d.native_req_write) {''')
    s=one(s,'require(beat>=first && beat<first+owned,"native read span/direction");',
        'require(beat>=first && beat<first+owned && d.source_open && launch==1,'
        '"non-cold native read escaped paid source admission");')
    s=one(s,'''                } else ++phy_pays[f.beat-first];''',
        '''                } else if(f.cold) {
                    const unsigned i=f.beat-first;
                    if(f.write) {
                        require(!source_media[i] && !bit(d.phy_cpl_error,c) && ++cold_phy_wp[i]==1,
                                "source store was not one successful actual cold WRITE payment");
                        source_media[i]=f.escrow;
                    } else
                        require(source_media[i].has_value() &&
                                bit(d.phy_cpl_error,c)==(boot_media && i+1==owned) && ++cold_phy_rp[i]==1,
                                "cold READ did not pay actual installed code");
                } else ++phy_pays[f.beat-first];''')
    s=one(s,'''                    if(op==write_op)
                        require(!bad_crc && !bad_read && native_write==1 && beat==dstbeat,''',
        '''                    const bool cold=beat>=first && beat<first+owned && !boot_paid;
                    if(cold)
                        require(!launch && (op==write_op?cold_native_w[beat-first]:cold_native_r[beat-first])==1,
                                "cold PHY command not owned by its exact accepted native debt");
                    else if(op==write_op)
                        require(!bad_crc && !bad_read && native_write==1 && beat==dstbeat,''')
    s=one(s,'else require(beat>=first && beat<first+owned,"PHY read outside exact source");',
        'else require(beat>=first && beat<first+owned && d.source_open && launch==1,'
        '"non-cold PHY read escaped paid source admission");')
    s=one(s,'''                        if(op==write_op) {
                            require(++phy_write==1,''',
        '''                        if(cold) {
                            const unsigned i=beat-first;
                            const bool write=op==write_op;
                            Code actual{};
                            if(write) {
                                require(!source_media[i] && ++cold_phy_w[i]==1,"duplicate cold PHY WRITE");
                                const Code expected=secded(source_payload[i]);
                                for(unsigned b=0;b<actual.size();++b)
                                    actual[b]=Byte(d.phy_cmd_wcode[c][b/4]>>(8*(b%4)));
                                require(actual==expected,"cold physical WRITE was not the exact source bundle");
                            } else
                                require(source_media[i].has_value() && ++cold_phy_r[i]==1,
                                        "cold PHY READ preceded the real source write");
                            const unsigned delay=write ? 7 : (i+1==owned?hold+9:7);
                            return_queue[c].push_back({d.phy_cmd_token[c],beat,t+delay+c,write,true,actual});
                        } else if(op==write_op) {
                            require(++phy_write==1,''')
    s=one(s,'''            if(d.native_rsp_write)
                require(beat==dstbeat''',
        '''            if(cold_native[id]) {
                require(beat>=first && beat<first+owned && d.native_rsp_write==cold_native_write[id],
                        "retired native cold tag escaped source or changed direction");
                const unsigned i=beat-first;
                if(d.native_rsp_write)
                    require(source_media[i].has_value() && cold_phy_wp[i]==1 &&
                            !d.native_rsp_error && ++cold_native_wp[i]==1,"invalid native cold WRITE pay");
                else
                    require(cold_phy_rp[i]==1 && d.native_rsp_error==(boot_media && i+1==owned) &&
                            ++cold_native_rp[i]==1,"invalid native cold READ pay");
                cold_native[id]=false;
            } else if(d.native_rsp_write)
                require(beat==dstbeat''')
    s=one(s,'''            observe_memory();
            observe_import();''',
        '''            // Observe original native pay before the public c4 pay
            // on a shared edge; the held request can only earn later debt.
            observe_memory();
            observe_boot();
            observe_import();''')
    s=one(s,'''    explicit Trial(bool corrupt,bool altered,bool failed,Mode mode):bad_crc(corrupt),bad_read(altered),media_error(failed),verify_mode(mode) {
        const auto bytes=bad_crc?p159::bad_crc_member():p159::member;
        std::array<Beat,owned> beats{};
        for(unsigned i=0;i<bytes.size();++i) beats[(base%64+i)/64][(base+i)%64]=bytes[i];
        for(unsigned i=0;i<owned;++i) media[i]=secded(beats[i]);
    }''',
        '''    explicit Trial(bool corrupt,bool altered,bool failed,bool cold_failed,Mode mode)
        :bad_crc(corrupt),bad_read(altered),media_error(failed),boot_media(cold_failed),verify_mode(mode) {
        const auto bytes=bad_crc?p159::bad_crc_member():p159::member;
        for(unsigned i=0;i<bytes.size();++i) source_payload[(base%64+i)/64][(base+i)%64]=bytes[i];
        // The expected upload payload does not preload any source codeword.
    }''')
    s=one(s,'''        d.import_window_base=first*64; d.import_window_end=(first+owned)*64;''',
        '''        d.cold_platform_ready=0; d.boot_start_valid=0; d.boot_data_valid=0; d.boot_rsp_ready=0;
        d.boot_start_id=epoch; d.boot_data_id=epoch; d.boot_data_addr=first*64;
        for(unsigned i=0;i<16;++i) d.boot_data[i]=0;''')
    s=one(s,'''        d.reset=0;
        const bool must_close_write''','''        d.reset=0; d.cold_platform_ready=1;
        const bool must_close_write''')
    s=one(s,'''        while(bad_crc ? result==0 : ((verify_eligible() ? verify_paid==0 : export_paid==0) ||
              (must_close_write && c2_paid==0))) {
            d.alloc_valid=alloc==0;''',
        '''        while(boot_media ? boot_paid==0 : (bad_crc ? result==0 :
              ((verify_eligible() ? verify_paid==0 : export_paid==0) || (must_close_write && c2_paid==0)))) {
            d.boot_start_valid=boot_start==0;
            d.boot_data_valid=boot_start==1 && boot_data_count<owned;
            d.boot_rsp_ready=boot_hold>=hold;
            if(boot_data_count<owned) {
                d.boot_data_addr=64*(first+boot_data_count);
                const auto& payload=source_payload[boot_data_count];
                for(unsigned i=0;i<payload.size();i+=4)
                    d.boot_data[i/4]=std::uint32_t(payload[i]) | std::uint32_t(payload[i+1])<<8 |
                        std::uint32_t(payload[i+2])<<16 | std::uint32_t(payload[i+3])<<24;
            }
            d.alloc_valid=alloc==0;''')
    s=one(s,'''        d.alloc_valid=0; d.import_valid=0;
        d.compute_valid=bad_crc;''',
        '''        d.alloc_valid=0; d.import_valid=boot_media; d.boot_start_valid=0; d.boot_data_valid=0;
        d.compute_valid=bad_crc;''')
    s=one(s,'''        require(stock_setup_alloc==1 && stock_alloc_receipt==1 && stock_query_take==1 &&''',
        r'''        require(boot_start==1 && boot_data_count==owned && boot_hold>=hold && boot_paid==1 &&
                c4_w==owned && c4_wp==owned && c4_r==owned && c4_rp==owned &&
                boot_blocked_import>=hold && boot_mount==unsigned(!boot_media),
                "cold source boot debt, independent import hold or mount count changed");
        for(unsigned i=0;i<owned;++i)
            require(cold_native_w[i]==1 && cold_native_wp[i]==1 && cold_native_r[i]==1 &&
                    cold_native_rp[i]==1 && cold_phy_w[i]==1 && cold_phy_wp[i]==1 &&
                    cold_phy_r[i]==1 && cold_phy_rp[i]==1 && source_media[i].has_value(),
                    "source bytes or stock cold receipts were missing after the trial");
        if(boot_media) {
            require(!d.source_open && !d.source_prepared && !d.boot_mounted && !launch && !feed &&
                    !gzip && !de && !stores && !acks && !loads && !array && !compute &&
                    !write_result && !auth_take && !export_take && !verify_take &&
                    !native_write && !phy_write && sum(native_takes)==0 &&
                    alloc==1 && setup_pay==1 && d.allocation_live,
                    "failed boot admitted original data work or erased the separate valid TMEM lease");
            std::printf("P217_COLD_BOOT_MEDIA_PASS checks=%u cycles=%u c4_w=%u c4_r=%u source_open=%u\n",
                        checks,t,c4_wp,c4_rp,unsigned(d.source_open));
            d.final();
            return;
        }
        require(d.source_open && d.source_prepared && d.boot_mounted,"prepared source was lost in the healthy case");
        std::printf("P217_COLD_SOURCE_PASS writes=%u reads=%u held=%u pays=%u blocked=%u\n",
                    c4_wp,c4_rp,boot_hold,boot_paid,boot_blocked_import);
        require(stock_setup_alloc==1 && stock_alloc_receipt==1 && stock_query_take==1 &&''')
    s=one(s,'''    if(argc>1&&!bad&&!altered&&!media&&!wrong&&!read_error) return 2;''',
        '''    const bool cold_error=argc==2 && std::string(argv[1])=="boot-read-media";
    if(argc>1&&!bad&&!altered&&!media&&!wrong&&!read_error&&!cold_error) return 2;''')
    return one(s,"Trial(bad,altered,media,wrong?", "Trial(bad,altered,media,cold_error,wrong?")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    raw=a.source.read_bytes()
    if sha256(raw).hexdigest()!=SOURCE:
        raise ValueError("expected immutable P216 native driver")
    with a.out.open("x") as output:
        output.write(project(raw.decode()))


if __name__=="__main__":
    main()
