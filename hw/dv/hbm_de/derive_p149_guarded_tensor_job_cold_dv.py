#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the mounted cold-source tensor job fixture from exact P148 assets."""
from pathlib import Path
import hashlib

BOARD_NAME = "tb_guarded_tensor_job_cold_top.sv"
DRIVER_NAME = "tb_guarded_tensor_job_cold.cpp"
BOARD_SHA = "576b3f9d3539a11ce25a4150331b459b3851b82544a97ed99015356f299fbfe9"
BOARD_GIT = "878afde35ac99e7e5488b6b4616bda2c1579777e"
DRIVER_SHA = "a5855126a791017426471f0dd74d4c89b8b075618c68e7c892afdc26b856c479"
DRIVER_GIT = "bcd02e4d05315d5f7e5e0ea9af873a590a4febf3"

COLD_PINS = {
    "phy_platform_ready": ("input",1),
    "boot_start_valid": ("input",1), "boot_start_ready": ("output",1), "boot_start_id": ("input",32),
    "boot_data_valid": ("input",1), "boot_data_ready": ("output",1), "boot_data_id": ("input",32),
    "boot_data_addr": ("input",32), "boot_data": ("input",512), "boot_next_addr": ("output",32),
    "boot_rsp_valid": ("output",1), "boot_rsp_ready": ("input",1), "boot_rsp_id": ("output",32),
    "boot_rsp_status": ("output",4), "boot_rsp_committed_beats": ("output",8), "boot_rsp_verified_beats": ("output",8),
    "boot_rsp_fault_addr_valid": ("output",1), "boot_rsp_fault_addr": ("output",32),
    "boot_mount_fire": ("output",1), "boot_mounted": ("output",1), "boot_quarantined": ("output",1),
    "boot_protocol_fault": ("output",1), "boot_guard_active": ("output",1), "phy_witness_fault": ("output",2),
    "native_debt_clear": ("output",1), "source_prepared": ("output",1), "source_open": ("output",1),
}
OBS = {
    "shared_phy_reset": (1,"u_pipeline.u_guarded.reset"),
    "child_desc_valid": (1,"u_job.desc_valid"),
    "child_desc_ready": (1,"u_job.desc_ready"),
    "fence_boot_start_take": (1,"u_pipeline.u_cold.u_fence.boot_start_take"),
    "fence_boot_report_take": (1,"u_pipeline.u_cold.u_fence.boot_report_take"),
    "fence_qualify_boot_pay": (1,"u_pipeline.u_cold.u_fence.qualify_boot_pay"),
    "fence_qualify_prepared": (1,"u_pipeline.u_cold.u_fence.qualify_prepared"),
    "witness_accepted_cas": (2,"u_pipeline.u_cold.u_fence.accepted_cas"),
    "witness_native_debt": (2,"u_pipeline.u_cold.u_fence.native_debt"),
}
for kind, names in (
    ("req", {"valid":1,"ready":1,"op":2,"beat":25,"tag":8,"data":512,"strobe":64}),
    ("rsp", {"valid":1,"ready":1,"op":2,"tag":8,"data":512,"corrected":1,"error":1}),
):
    for name,width in names.items():
        OBS[f"boot_guard_{kind}_{name}"]=(width,f"u_pipeline.u_guarded.{kind}_{name}[3]")


def pins(data):
    return (hashlib.sha256(data).hexdigest(),
            hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest())


class Projection:
    def __init__(self, raw, sha, git):
        if pins(raw)!=(sha,git):
            raise ValueError("not the exact frozen P148 fixture")
        self.original=self.text=raw.decode("ascii")
        self.edits=[]
    def repl(self, old, new):
        if not old or self.text.count(old)!=1:
            raise ValueError(f"nonexact anchor {self.text.count(old)}/1: {old[:100]!r}")
        at=self.text.index(old)
        self.text=self.text[:at]+new+self.text[at+len(old):]
        self.edits.append((at,old,new))
    def section(self, begin, stop, new):
        if self.text.count(begin)!=1 or self.text.count(stop)!=1:
            raise ValueError(f"nonexact section: {begin!r} to {stop!r}")
        i,j=self.text.index(begin),self.text.index(stop)
        if i>=j:
            raise ValueError("reversed section")
        self.repl(self.text[i:j],new)
    def seal(self):
        check=self.text
        for at,old,new in reversed(self.edits):
            if check[at:at+len(new)]!=new:
                raise ValueError("inverse anchor changed")
            check=check[:at]+old+check[at+len(new):]
        if check!=self.original:
            raise ValueError("exact inverse did not recover P148 bytes")
        return self.text.encode("ascii"),len(self.edits)


def decl(name,direction,width):
    w="" if width==1 else f"[{width-1}:0]"
    return f"    {direction:6} wire {w:8} {name},\n"


def project_board(raw):
    p=Projection(raw,BOARD_SHA,BOARD_GIT)
    p.repl("module tb_guarded_tensor_job_top (","module tb_guarded_tensor_job_cold_top (")
    p.repl("// Verification-only passive shell for the autonomous guarded tensor-job descriptor.",
           "// Verification-only passive shell for the cold-source guarded tensor job.")
    anchor="    input  wire         reset,\n"
    p.repl(anchor,anchor+"".join(decl(name,d,w) for name,(d,w) in COLD_PINS.items())
           +"".join(decl(name,"output",w) for name,(w,_) in OBS.items())+"\n")
    p.repl("    VX_dxa_v2_guarded_tensor_job_top u_dut (\n        .clk,\n        .reset,\n",
           "    VX_dxa_v2_guarded_tensor_job_cold_top u_dut (\n        .clk,\n        .reset,\n"
           +"".join(f"        .{x},\n" for x in COLD_PINS))
    anchor2="    assign cmd_valid = u_dut.u_pipeline.cmd_valid;\n"
    p.repl(anchor2,"".join(f"    assign {name} = u_dut.{tap};\n" for name,(_,tap) in OBS.items())+"\n"+anchor2)
    return p.seal()


BOOT_MONITOR = r'''    struct ColdFlight {
        unsigned guard_at = never, guard_tag = never, guard_pay = never;
        unsigned native_at = never, native_tag = never, native_pay = never;
        unsigned phy_at = never, phy_token = never, phy_due = never, phy_pay = never;
        HbmCode actual_code{};
    };
    std::array<ColdFlight, 6> cold{};
    std::array<unsigned, 3> boot_data_at{{never,never,never}};
    unsigned boot_start_at = never, boot_offer_at = never, boot_pay_at = never, boot_mounted_at = never;
    unsigned source_prepared_at = never, source_open_at = never, mount_at = never;
    unsigned boot_data_count = 0, boot_guard_count = 0, boot_phy_write = 0, boot_phy_read = 0;
    unsigned boot_phy_write_pay = 0, boot_phy_read_pay = 0, boot_committed = 0, boot_verified = 0;
    unsigned boot_start_blocked = 0, boot_data_blocked = 0, boot_final_read_held = 0, boot_rsp_held = 0;
    unsigned cold_desc_blocked = 0, receipt_desc_blocked = 0, boot_pay_desc_blocked = 0;
    unsigned boot_status_seen = never, boot_fault_seen = never;
    bool old_boot_rsp_held = false;

    bool boot_read_failure() const { return mode == Mode::BootReadMediaError; }
    static bool cold_write(unsigned n) { return (n % 2) == 0; }
    static unsigned cold_beat(unsigned n) { return first_beat + n / 2; }
    static unsigned cold_lane(unsigned n) { return cold_beat(n) % 2; }
    bool cold_error(unsigned n) const { return n == 5 && boot_read_failure(); }

    template <typename Predicate>
    unsigned find_cold(Predicate found) {
        unsigned idx = never;
        for (unsigned i = 0; i < cold.size(); ++i)
            if (found(i)) {
                need(idx == never, "ambiguous attempted cold physical owner");
                idx = i;
            }
        return idx;
    }
    unsigned cold_native_offer() {
        if (!d.native_req_valid) return never;
        return find_cold([&](unsigned i) {
            return before(cold[i].guard_at) && !before(cold[i].native_at)
                && cold_beat(i) == d.native_req_beat && cold_write(i) == bool(d.native_req_write);
        });
    }
    unsigned cold_native_return() {
        if (!d.native_rsp_valid) return never;
        return find_cold([&](unsigned i) {
            return before(cold[i].native_at) && !before(cold[i].native_pay) && cold[i].native_tag == d.native_rsp_tag;
        });
    }
    unsigned cold_phy_offer(unsigned lane) {
        if (!bit(d.phy_cmd_valid, lane)) return never;
        return find_cold([&](unsigned i) {
            return before(cold[i].native_at) && !before(cold[i].phy_at) && cold_lane(i) == lane
                && phy_beat(lane) == cold_beat(i) && d.phy_cmd_op[lane] == (cold_write(i) ? phy_write : phy_read);
        });
    }
    unsigned cold_phy_debt(unsigned lane) {
        return find_cold([&](unsigned i) {
            return cold_lane(i) == lane && before(cold[i].phy_at) && !before(cold[i].phy_pay);
        });
    }

    void boot_transport() {
        if (d.boot_guard_req_valid) {
            const auto i = boot_guard_count;
            need(i < cold.size() && !d.source_open && d.boot_guard_active && before(boot_data_at[i/2])
                && (i == 0 || before(cold[i-1].guard_pay)) && cold[i].guard_at == never,
                "cold guard offer lacks exact earlier host input or matching predecessor terminal");
            const bool wr = cold_write(i);
            need(d.boot_guard_req_op == (wr ? 1u : 0u) && d.boot_guard_req_tag == i
                && d.boot_guard_req_beat == cold_beat(i)
                && d.boot_guard_req_strobe == (wr ? ~Quad{0} : 0)
                && unpack<64>(d.boot_guard_req_data) == (wr ? backing[i/2] : Beat{}),
                "actual shared-client3 request did not carry the exact boot WRITE or canonical separate READ");
            if (!wr) need(code[i/2].has_value(), "boot offered fresh readback with absent physical source slot");
            if (d.boot_guard_req_ready) {
                cold[i].guard_at = cycles;
                cold[i].guard_tag = d.boot_guard_req_tag;
                ++boot_guard_count;
            }
        }
        const auto n = cold_native_offer();
        if (n != never) {
            auto& f = cold[n];
            need(!d.source_open && f.native_at == never && before(f.guard_at)
                && unpack<64>(d.native_req_data) == (cold_write(n) ? backing[n/2] : Beat{}),
                "actual shared native request lost exact c3 ownership or data");
            for (const auto& older : this->f)
                need(older.native_tag == never, "ordinary source debt appeared during genuine cold native request");
            if (d.native_req_ready) {
                f.native_at = cycles;
                f.native_tag = d.native_req_tag;
            }
        }
        for (unsigned lane = 0; lane < 2; ++lane) {
            const auto c = cold_phy_offer(lane);
            if (c != never) {
                auto& f = cold[c];
                const bool wr = cold_write(c);
                const auto phy_code = unpack<72>(d.phy_cmd_wcode[lane]);
                need(!d.source_open && f.phy_at == never && physical[lane] < 0 && !egress_phy_debt(lane)
                    && d.phy_cmd_bank[lane] == 0 && d.phy_cmd_row[lane] == 0
                    && d.phy_cmd_col[lane] == (cold_beat(c) >> 1)
                    && phy_code == (wr ? media_secded(backing[c/2]) : HbmCode{})
                    && code[c/2].has_value() == !wr,
                    "true cold PHY transfer changed geometry, 576-bit protection, or wrote over preseed");
                if (bit(d.phy_cmd_ready, lane)) {
                    f.phy_at = cycles;
                    f.phy_token = d.phy_cmd_token[lane];
                    f.phy_due = c == 5 ? never : cycles + 4;
                    if (wr) {
                        f.actual_code = phy_code;
                        ++boot_phy_write;
                    } else ++boot_phy_read;
                }
            }
            const auto debt = cold_phy_debt(lane);
            if (debt != never && bit(d.phy_cpl_valid, lane)) {
                auto& f = cold[debt];
                const bool wr = cold_write(debt);
                need(!d.source_open && physical[lane] < 0 && f.phy_pay == never && f.phy_due != never
                    && d.phy_cpl_token[lane] == f.phy_token && cycles >= f.phy_due
                    && bit(d.phy_cpl_error, lane) == cold_error(debt),
                    "cold completion not original accepted lane/token or modeled matched status");
                need(code[debt/2].has_value() == !wr
                    && unpack<72>(d.phy_cpl_rcode[lane]) == (wr || cold_error(debt) ? HbmCode{} : code[debt/2].value()),
                    "cold READ completion did not come from the actual protected physical WRITE");
                if (bit(d.phy_cpl_ready, lane)) {
                    f.phy_pay = cycles;
                    if (wr) {
                        code[debt/2] = f.actual_code; // Only actual matching accepted successful cold WRITE populates media.
                        ++boot_phy_write_pay;
                    } else ++boot_phy_read_pay;
                }
            }
        }
        if (const auto i = cold_native_return(); i != never) {
            auto& f = cold[i];
            const bool wr = cold_write(i);
            need(before(f.phy_pay) && f.native_pay == never && bool(d.native_rsp_write) == wr
                && !d.native_rsp_corrected && bool(d.native_rsp_error) == cold_error(i)
                && unpack<64>(d.native_rsp_data) == (wr || cold_error(i) ? Beat{} : backing[i/2]),
                "actual native return did not pay the earlier exact cold PHY data/error");
            if (d.native_rsp_ready) f.native_pay = cycles;
        }
        if (d.boot_guard_rsp_valid) {
            const auto i = d.boot_guard_rsp_tag;
            need(i < cold.size() && before(cold[i].guard_at) && before(cold[i].native_pay)
                && cold[i].guard_pay == never && cold[i].guard_tag == i && d.boot_guard_active,
                "client3 response had no exact older paid native physical owner");
            const bool wr = cold_write(i);
            need(d.boot_guard_rsp_op == (wr ? 1u : 0u) && !d.boot_guard_rsp_corrected
                && bool(d.boot_guard_rsp_error) == cold_error(i)
                && unpack<64>(d.boot_guard_rsp_data) == (wr || cold_error(i) ? Beat{} : backing[i/2]),
                "boot true guard return changed request type, exact stored data, or matching READ error");
            if (d.boot_guard_rsp_ready) {
                cold[i].guard_pay = cycles;
                if (wr) ++boot_committed;
                else if (!cold_error(i)) ++boot_verified;
            }
        }
    }

    void boot_control() {
        const bool start = d.boot_start_valid && d.boot_start_ready;
        const bool pay = d.boot_rsp_valid && d.boot_rsp_ready;
        const bool dt = d.desc_valid && d.desc_ready;
        const bool intended = pay && !boot_read_failure();
        need(!d.shared_phy_reset && !d.phy_witness_fault && !d.boot_protocol_fault,
            "unsolicited reset or unexpected shared PHY/cold source diagnostic");
        need(bool(d.fence_boot_start_take) == start && bool(d.fence_boot_report_take) == pay
            && bool(d.fence_qualify_boot_pay) == intended
            && bool(d.native_debt_clear) == !(d.witness_accepted_cas || d.witness_native_debt),
            "new cold handoff does not reflect true stock receipt and accepted CAS/debt witness");
        need(dt == bool(d.child_desc_valid && d.child_desc_ready),
            "actual P148 descriptor acceptance differs from its outer cold-source gate");
        if (d.boot_start_valid)
            need(d.boot_start_id == reboot_tag && !before(boot_start_at),
                "unexpected repeat or changed real cold boot identity");
        if (d.boot_start_valid && !d.phy_platform_ready) {
            need(!d.boot_start_ready && !d.boot_data_ready && !d.boot_guard_req_valid,
                "cold host entered true guard before actual platform readiness");
            ++boot_start_blocked;
        }
        if (start) {
            need(boot_start_at == never && !d.source_prepared && !d.source_open && d.phy_platform_ready
                && !code[0] && !code[1] && !code[2],
                "real boot start did not address initially absent modeled source slots");
            boot_start_at = cycles;
        }
        if (d.boot_data_valid) {
            const auto k = boot_data_count;
            need(k < backing.size() && before(boot_start_at) && d.boot_data_id == reboot_tag
                && d.boot_data_addr == lo + 64*k && unpack<64>(d.boot_data) == backing[k],
                "held actual cold data ID, address, or 512-bit source changed");
            if (d.boot_data_ready) {
                need((k == 0 || before(cold[2*k-1].guard_pay)) && !code[k] && boot_data_at[k] == never
                    && d.boot_next_addr == lo + 64*k,
                    "next host data bypassed earlier real verified READ or filled a preseeded backing slot");
                boot_data_at[k] = cycles;
                ++boot_data_count;
            } else if (k > 0) ++boot_data_blocked;
        }
        if (before(cold[5].phy_at) && cold[5].phy_due == never) {
            need(boot_phy_write_pay == 3 && boot_committed == 3 && boot_verified == 2
                && cold[5].phy_pay == never && !d.native_debt_clear && !d.boot_rsp_valid && !d.source_open
                && code[0] && code[1] && code[2],
                "all actually materialized source words improperly qualified unpaid final READ");
            ++boot_final_read_held;
        }
        if (old_boot_rsp_held) need(d.boot_rsp_valid, "already offered real boot receipt was retracted");
        if (d.boot_rsp_valid) {
            need(before(boot_start_at) && boot_pay_at == never && before(cold[5].guard_pay) && d.native_debt_clear
                && !d.boot_guard_active && d.boot_rsp_id == reboot_tag
                && d.boot_rsp_status == (boot_read_failure() ? 3u : 0u)
                && d.boot_rsp_committed_beats == 3 && d.boot_rsp_committed_beats == boot_committed
                && d.boot_rsp_verified_beats == (boot_read_failure() ? 2u : 3u)
                && d.boot_rsp_verified_beats == boot_verified
                && bool(d.boot_rsp_fault_addr_valid) == boot_read_failure()
                && d.boot_rsp_fault_addr == (boot_read_failure() ? footer : 0)
                && bool(d.boot_quarantined) == boot_read_failure() && !d.boot_mounted,
                "typed boot receipt is not the same true fully paid physical prefix and fault record");
            if (boot_offer_at == never) boot_offer_at = cycles;
            if (pay) {
                for (unsigned k=0; k<code.size(); ++k)
                    need(code[k] && code[k].value() == cold[2*k].actual_code
                        && code[k].value() == media_secded(backing[k]), "cold report backing no longer equals real prior writes");
                source_initial = code; // Snapshot proofs, not source initialization.
                boot_status_seen = d.boot_rsp_status;
                if (d.boot_rsp_fault_addr_valid) boot_fault_seen = d.boot_rsp_fault_addr;
                boot_pay_at = cycles;
            } else ++boot_rsp_held;
        }
        old_boot_rsp_held = d.boot_rsp_valid && !d.boot_rsp_ready;
        need(bool(d.boot_mount_fire) == intended, "the real boot receipt was confused with a failed or unpaid mount");
        if (d.boot_mount_fire) {
            need(mount_at == never && d.native_debt_clear
                && !d.source_prepared && !d.source_open && !d.desc_ready && !d.child_desc_valid,
                "same-edge good boot payment admitted a new descriptor");
            mount_at = cycles;
        }
        if (d.boot_mounted && boot_mounted_at == never) {
            need(before(mount_at) && !boot_read_failure() && !d.source_open,
                "stock mounted did not first appear after its own paid exact result");
            boot_mounted_at = cycles;
        }
        if (d.fence_qualify_prepared)
            need(before(mount_at) && d.boot_mounted && d.native_debt_clear && !d.source_prepared
                && !d.source_open && !d.child_desc_valid, "later hardware source certificate was not a clean debt-free sample");
        if (d.source_prepared && source_prepared_at == never) {
            need(before(boot_mounted_at) && before(mount_at) && !boot_read_failure() && d.native_debt_clear,
                "runtime source certified before an earlier registered mounted debt-free witness");
            source_prepared_at = cycles;
        }
        if (!d.source_open) {
            need(!d.desc_ready && !d.child_desc_valid && !d.job_desc_take && !d.cmd_valid && !d.guard_req_valid
                && !d.eg_guard_req_valid && !d.st_req_valid && !d.native_ld_valid
                && !d.tmem_sram_write && !d.tmem_sram_ld_read && !d.host_arready && !d.pipeline_host_arvalid,
                "cold/unpaid/quarantined source leaked recipient descriptor or genuine runtime data activity");
            if (d.desc_valid) {
                ++cold_desc_blocked;
                if (d.boot_rsp_valid && !d.boot_rsp_ready) ++receipt_desc_blocked;
                if (pay) ++boot_pay_desc_blocked;
            }
        } else {
            need(!boot_read_failure() && d.source_prepared && d.boot_mounted && before(mount_at)
                && !d.boot_guard_req_valid && !d.boot_data_ready && !d.boot_start_ready,
                "warm runtime escaped exact old source or overlapped the real cold owner");
            if (source_open_at == never) {
                need(d.native_debt_clear && source_prepared_at != never, "first source access had unpaid shared data debt");
                source_open_at = cycles;
            }
        }
    }

    void run_boot() {
        // Original descriptor and host requests are simultaneously offered before source permission.
        d.boot_start_valid = 1;
        ticks(hold);
        need(boot_start_blocked >= hold && boot_start_at == never && !d.source_open,
            "actual platform-not-ready interval failed to deny first boot and descriptor");
        d.phy_platform_ready = 1;
        until([&] { return boot_start_at != never; }, "cold boot host start never actually paid");
        d.boot_start_valid = 0;
        for (unsigned i=0; i<backing.size(); ++i) {
            d.boot_data_addr = lo+64*i;
            pack(d.boot_data,backing[i]);
            d.boot_data_valid = 1;
            until([&] { return boot_data_at[i] != never; }, "boot source word was never accepted at its real window");
        }
        d.boot_data_valid = 0;

        until([&] { return cold[5].phy_at != never; }, "actual final source boot READ did not traverse the shared PHY");
        ticks(hold);
        need(boot_final_read_held >= hold && boot_offer_at == never && desc_at == never,
            "held true final READ failed to demonstrate all source bytes alone are insufficient");
        cold[5].phy_due = cycles;
        until([&] { return boot_offer_at != never; }, "fully recorded actual cold terminal never offered");
        ticks(hold);
        need(boot_rsp_held >= hold && receipt_desc_blocked >= hold && boot_pay_at == never && desc_at == never,
            "genuinely held paid lower boot receipt did not fence the original immutable descriptor");
        d.boot_rsp_ready = 1;
        until([&] { return boot_pay_at != never; }, "actual old held boot report was never consumed");
        d.boot_rsp_ready = 0;
        need(boot_pay_desc_blocked == 1 && boot_phy_write == 3 && boot_phy_read == 3
            && boot_phy_write_pay == 3 && boot_phy_read_pay == 3 && boot_guard_count == 6 && boot_data_count == 3
            && boot_data_blocked >= hold && boot_committed == 3 && boot_verified == (boot_read_failure() ? 2u : 3u),
            "real boot data/guard/native/physical debts, or same-edge descriptor fence not reconciled");
    }

'''

def project_driver(raw):
    p=Projection(raw,DRIVER_SHA,DRIVER_GIT)
    p.repl('#include "Vtb_guarded_tensor_job_top.h"','#include "Vtb_guarded_tensor_job_cold_top.h"')
    p.repl("    Vtb_guarded_tensor_job_top d;","    Vtb_guarded_tensor_job_cold_top d;")
    p.repl("#include <limits>\n","#include <limits>\n#include <optional>\n")
    p.repl("// One genuine immutable descriptor drives the existing protected chain and releases\n"
           "// stock AXI host readback only on its own precise, paid terminal.\n",
           "// Cold source words are absent until three actual guarded writes and independent reads.\n"
           "// The true paid, certified boot then supplies the retained P148 descriptor and host path.\n")
    p.repl("constexpr unsigned config_tag = 0x9d, host_id = 0xac, reject_host_id = 0xad;\n",
           "constexpr unsigned config_tag = 0x9d, host_id = 0xac, reject_host_id = 0xad;\n"
           "constexpr unsigned reboot_tag = 0x1490a91du;\n")
    p.repl("enum class Mode { Mounted, BadCrc, WriteMediaError };","enum class Mode { Mounted, BootReadMediaError, BadCrc, WriteMediaError };")
    p.repl("    std::array<HbmCode, 3> code{};\n",
           "    // No source backing exists before the actual matching modeled PHY WRITE completion.\n"
           "    std::array<std::optional<HbmCode>, 3> code{};\n")
    p.repl("    std::array<HbmCode, 3> source_initial{};\n","    std::array<std::optional<HbmCode>, 3> source_initial{};\n")
    p.repl("    void seed_egress_model() {\n        source_initial = code;\n",
           "    void seed_egress_model() {\n        need(!code[0] && !code[1] && !code[2], \"source model prepopulated before cold upload\");\n")
    p.repl("        for (unsigned j = 0; j < backing.size(); ++j) code[j] = media_secded(backing[j]);\n","")
    p.repl("        need((code[2] != media_secded(clean_footer)) == bad_crc(),\n",
           "        need((media_secded(backing[2]) != media_secded(clean_footer)) == bad_crc(),\n")
    p.repl("    void update_phy_response() {\n",BOOT_MONITOR+"    void update_phy_response() {\n")
    p.repl("                    payload = code[slices[i].beat() - first_beat];",
           "                    const auto& stored = code[slices[i].beat() - first_beat];\n"
           "                    need(stored.has_value(), \"runtime source read cannot use absent modeled source\");\n"
           "                    payload = stored.value();")
    p.repl("            pack(d.phy_cpl_rcode[lane], payload);\n",
           '''            if (const auto i = cold_phy_debt(lane); i != never) {
                auto& owned = cold[i];
                need(physical[lane] < 0 && !egress_phy_debt(lane), "cold debt overlaps a runtime shared PHY owner");
                if (cycles >= owned.phy_due) {
                    d.phy_cpl_valid |= 1u << lane;
                    d.phy_cpl_token[lane] = owned.phy_token;
                    if (cold_error(i))
                        d.phy_cpl_error |= 1u << lane;
                    else if (!cold_write(i)) {
                        need(code[i/2].has_value(), "boot readback cannot use absent modeled source");
                        payload = code[i/2].value();
                    }
                }
            }
            pack(d.phy_cpl_rcode[lane], payload);
''')
    p.repl("        if (d.native_req_valid && d.native_req_beat != export_beat) {\n",
           "        if (d.native_req_valid && d.native_req_beat != export_beat && cold_native_offer() == never) {\n")
    p.repl("        if (d.native_rsp_valid && !egress_native_return()) {\n",
           "        if (d.native_rsp_valid && !egress_native_return() && cold_native_return() == never) {\n")
    p.repl("            if (bit(d.phy_cmd_valid, lane) && !is_egress_phy(lane)) {\n",
           "            if (bit(d.phy_cmd_valid, lane) && !is_egress_phy(lane) && cold_phy_offer(lane) == never) {\n")
    p.repl("            if (bit(d.phy_cpl_valid & d.phy_cpl_ready, lane) && !egress_phy_debt(lane)) {\n",
           "            if (bit(d.phy_cpl_valid & d.phy_cpl_ready, lane) && !egress_phy_debt(lane)\n"
           "                && cold_phy_debt(lane) == never) {\n")
    p.repl("            allocation();\n            source_transport();",
           "            allocation();\n            boot_transport();\n            boot_control();\n            source_transport();")
    p.repl("            need(desc_at == never && !d.cmd_valid && !d.compute_cmd_valid && !d.export_cmd_valid,\n",
           "            need(desc_at == never && before(boot_pay_at) && before(mount_at) && before(boot_mounted_at)\n"
           "                && d.source_prepared && d.source_open && source_open_at != never && source_open_at <= cycles\n"
           "                && !d.cmd_valid && !d.compute_cmd_valid && !d.export_cmd_valid,\n")
    p.repl("        d.reset = 1;\n        d.desc_valid = 0;\n",
           '''        d.reset = 1;
        d.phy_platform_ready = 0;
        d.boot_start_valid = 0;
        d.boot_start_id = reboot_tag;
        d.boot_data_valid = 0;
        d.boot_data_id = reboot_tag;
        d.boot_data_addr = lo;
        pack(d.boot_data, Beat{});
        d.boot_rsp_ready = 0;
        d.desc_valid = 0;
''')
    p.repl("        d.host_arvalid = 1; // Original immutable host demand before either grant.\n"
           "        until([&] { return desc_at != never; }, \"first exact descriptor did not actually accept\");\n",
           '''        d.host_arvalid = 1; // Original immutable host demand before any real grant.
        run_boot();
        if (boot_read_failure()) {
            ticks(fail_hold);
            need(boot_status_seen == 3 && boot_fault_seen == footer && d.boot_quarantined
                && !d.boot_mounted && !d.source_prepared && !d.source_open && !d.descriptor_published
                && !d.desc_ready && !d.child_desc_valid && !d.host_arready && d.desc_valid && d.host_arvalid
                && desc_at == never && cmd_at == never && desc_pay_at == never && compute_take_at == never
                && export_pay_at == never && hbm_write.phy_at == never && host_read.phy_at == never
                && narrow_take == 0 && phy_take == 0 && guard_take == 0 && native_take == 0
                && code == source_initial && export_media == export_initial && !backend_stores && d.native_debt_clear,
                "paid real boot read media error admitted runtime or undid the three successful earlier model writes");
            raw_sram();
            d.final();
            return;
        }
        until([&] { return desc_at != never; }, "same first cold-held descriptor did not accept after the later true certificate");
        need(before(boot_pay_at) && boot_status_seen == 0 && boot_verified == 3 && d.source_open
            && before(boot_mounted_at) && source_open_at <= desc_at && d.native_debt_clear,
            "fresh exact descriptor did not wait for later physical verifier and registered source permission");
''')
    p.repl('        const char* suffix = bad_crc() ? "bad_crc" : failed_write() ? "write_media_error" : "mounted";\n'
           '        std::cout << "PASS guarded_tensor_job_" << suffix\n',
           '        const char* suffix = boot_read_failure() ? "boot_read_media_error" : bad_crc() ? "bad_crc"\n'
           '                           : failed_write() ? "write_media_error" : "mounted";\n'
           '        std::cout << "PASS guarded_tensor_job_cold_" << suffix\n')
    p.repl('            << " exact_source_and_canaries=1" << \'\\n\';\n',
           r'''            << " boot_start_at=" << report_cycle(boot_start_at) << " boot_offer_at=" << report_cycle(boot_offer_at)
            << " boot_pay_at=" << report_cycle(boot_pay_at) << " boot_mount_at=" << report_cycle(mount_at)
            << " boot_mounted_at=" << report_cycle(boot_mounted_at) << " source_prepared_at=" << report_cycle(source_prepared_at)
            << " source_open_at=" << report_cycle(source_open_at) << " boot_held=" << boot_rsp_held
            << " boot_start_blocked=" << boot_start_blocked << " cold_desc_blocked=" << cold_desc_blocked
            << " boot_data=" << boot_data_count << " boot_data_blocked=" << boot_data_blocked
            << " boot_guard_data_ops=" << boot_guard_count << " boot_phy_writes=" << boot_phy_write
            << " boot_phy_reads=" << boot_phy_read << " boot_phy_write_pay=" << boot_phy_write_pay
            << " boot_phy_read_pay=" << boot_phy_read_pay << " boot_committed=" << boot_committed
            << " boot_verified=" << boot_verified << " boot_final_read_held=" << boot_final_read_held
            << " boot_final_phy_token=" << report_cycle(cold[5].phy_token)
            << " boot_final_phy_pay_at=" << report_cycle(cold[5].phy_pay)
            << " boot_final_guard_pay_at=" << report_cycle(cold[5].guard_pay)
            << " boot_receipt_desc_blocked=" << receipt_desc_blocked << " boot_pay_desc_blocked=" << boot_pay_desc_blocked
            << " boot_status=" << report_cycle(boot_status_seen) << " boot_fault_addr=" << report_cycle(boot_fault_seen)
            << " modeled_total_writes=" << boot_phy_write + (hbm_write.phy_at != never)
            << " modeled_total_reads=" << boot_phy_read + phy_take + (host_read.phy_at != never)
            << " exact_source_and_canaries=1" << '\n';
''')
    p.repl('        if (argc == 2 && std::string(argv[1]) == "--bad-crc") mode = Mode::BadCrc;\n',
           '        if (argc == 2 && std::string(argv[1]) == "--boot-read-media-error") mode = Mode::BootReadMediaError;\n'
           '        else if (argc == 2 && std::string(argv[1]) == "--bad-crc") mode = Mode::BadCrc;\n')
    p.repl('usage: [--bad-crc|--write-media-error]','usage: [--boot-read-media-error|--bad-crc|--write-media-error]')
    p.repl('FAIL guarded_tensor_job: ','FAIL guarded_tensor_job_cold: ')
    return p.seal()


def main():
    import argparse
    import json
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--board-source",type=Path,required=True)
    p.add_argument("--cpp-source",type=Path,required=True)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check",action="store_true")
    mode.add_argument("--out-dir",type=Path)
    args=p.parse_args()
    try:
        board,driver=args.board_source.read_bytes(),args.cpp_source.read_bytes()
        generated={BOARD_NAME:project_board(board),DRIVER_NAME:project_driver(driver)}
        if args.out_dir:
            args.out_dir.mkdir(parents=False,exist_ok=False)
            for name,(data,_) in generated.items():
                with (args.out_dir/name).open("xb") as f:f.write(data)
    except (ValueError,OSError) as e:
        p.exit(1,f"P149 cold source DV: {e}\n")
    def receipt(data):
        sha,git=pins(data)
        return dict(sha256=sha,git_blob=git,bytes=len(data))
    print(json.dumps(dict(format_version=1,inverse_verified=True,
                          sources=dict(board=receipt(board),driver=receipt(driver)),
                          artifacts={n:dict(receipt(data),edits=edits) for n,(data,edits) in generated.items()}),
                     sort_keys=True))


if __name__=="__main__":
    main()
