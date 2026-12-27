// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DXA_COLD_KPAIR_SIM_RUNNER_H
#define AIGPU_DXA_COLD_KPAIR_SIM_RUNNER_H

#if defined(AIGPU_DXA_SECOND_READ_FAILURE) && !defined(AIGPU_DXA_SECOND_SOURCE_WINDOWS)
#error "second read failure reporting requires paired source windows"
#endif
#if defined(AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE) && !defined(AIGPU_DXA_SECOND_READ_FAILURE)
#error "second source error revocation requires a paid second read failure report"
#endif

#include "experimental/dxa_cold_kpair_client.h"
#include "../dxa_guarded/dxa_hbm_phy_media.h"
#include "dxa_cold_kpair_second_tmem_evidence.h"
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
#include "dxa_cold_kpair_second_source_evidence.h"
#endif

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
#include <tuple>
#endif

namespace vortex::dxa::cold_kpair::sim {

enum class MediaScenario { clean, fail_destination_write, fail_second_destination_write,
                           stale_readback_at_write_booking, stale_readback_after_write_phy,
                           fail_second_destination_read, stale_second_verify_tag, stale_readback_at_write_close,
                           stale_second_host_tag, stale_readback_while_second_host_held,
                           stale_second_tmem_cookie, stale_readback_after_second_tmem_booking };
FrameCodec configured_frame_codec();
bool selectable_frame_codec();
bool paid_lease_retire_enabled();
bool paid_source_retire_enabled();
bool paid_boot_rearm_enabled();
bool second_stock_lease_enabled();
struct SourceRetireReceipt { std::uint32_t boot_id, epoch; };
struct LeaseRetireReceipt {
    std::uint32_t prepare_id, epoch;
    std::uint8_t descriptor, status, stock_seen;
};
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
enum class SecondReadFailureProbe { none, held_verify, held_failure };
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
enum class SecondSourceErrorControl { none, deny_cfg0, deny_cfg1, deny_report, replay_final_cfg, replay_held };
#endif

struct SecondImportCase {
    const std::uint8_t* bytes=nullptr;
    std::size_t length=0;
    FrameCheck check{};
    bool use_retired_tag=false;
    bool readback=false;
    bool compute=false;
    bool abort_compute=false;
    bool writeback=false;
    bool result_readback=false;
    bool authorize_result=false;
    bool write_result=false;
    bool verify_result=false;
    bool close_result_write=false;
    bool deliver_result=false;
    bool retire_tmem=false;
    bool source_windows=false;
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    bool read_failure = false;
    bool deny_read_failure = false;
    SecondReadFailureProbe read_failure_probe = SecondReadFailureProbe::none;
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
    bool source_error_revoke = false;
    SecondSourceErrorControl source_error_control = SecondSourceErrorControl::none;
#endif
};
struct SecondImportReceipt {
    std::uint32_t epoch;
    std::uint8_t tag, status, paid;
    std::uint16_t write_mask;
};

struct SecondReadbackReceipt {
    std::uint32_t epoch, prepare_id;
    std::uint8_t tag, status, paid, corrected;
    std::array<std::uint8_t,128> rows;
};
struct SecondComputeReceipt {
    std::uint32_t epoch;
    std::uint8_t desc, status, ld_paid, uop_paid;
    bool array_paid;
    bool canceled;
    std::array<std::uint8_t,64> data;
};
struct SecondWritebackReceipt {
    std::uint32_t epoch;
    std::uint8_t desc, status, st_status, mask;
    bool st_paid;
    std::array<std::uint8_t,64> tile_data;
};
enum class SecondWritebackTerminal { stored, device_failure, invalid };

inline constexpr SecondWritebackTerminal second_writeback_terminal(const SecondWritebackReceipt& r) {
    // The status values are the typed native result-row writer ABI:
    // OK=0, LD_FAIL=1, STORE_FAIL=2, PROTOCOL_FAIL=3. TMEM NOT_ALLOCED=5.
    if(r.status==0 && r.st_paid && r.st_status==0 && r.mask==0xff)
        return SecondWritebackTerminal::stored;
    if(r.mask!=0) return SecondWritebackTerminal::invalid;
    for(const auto byte:r.tile_data)
        if(byte!=0) return SecondWritebackTerminal::invalid;
    if((r.status==1 && !r.st_paid && r.st_status==0)
        || (r.status==2 && r.st_paid && r.st_status==5))
        return SecondWritebackTerminal::device_failure;
    return SecondWritebackTerminal::invalid;
}
struct SecondResultReadbackReceipt {
    std::uint32_t epoch, prepare_id;
    std::uint8_t desc, tag, status, ld_status;
    bool paid, corrected, uncorrectable;
    std::array<std::uint8_t,64> bytes;

    bool operator==(const SecondResultReadbackReceipt& b) const {
        return epoch==b.epoch && prepare_id==b.prepare_id && desc==b.desc && tag==b.tag
            && status==b.status && ld_status==b.ld_status && paid==b.paid && corrected==b.corrected
            && uncorrectable==b.uncorrectable && bytes==b.bytes;
    }
};
struct SecondResultAuthorizationReceipt {
    std::uint32_t epoch, prepare_id;
    std::uint8_t desc, tag, status, cfg_status;
    bool cfg_paid;

    bool operator==(const SecondResultAuthorizationReceipt& b) const {
        return epoch==b.epoch && prepare_id==b.prepare_id && desc==b.desc && tag==b.tag
            && status==b.status && cfg_status==b.cfg_status && cfg_paid==b.cfg_paid;
    }
};
struct SecondGuardedWriteReceipt {
    std::uint32_t epoch, prepare_id;
    std::uint64_t destination;
    std::uint8_t desc, tag, status, write_status;
    bool write_paid;

    bool operator==(const SecondGuardedWriteReceipt& b) const {
        return epoch==b.epoch && prepare_id==b.prepare_id && destination==b.destination && desc==b.desc && tag==b.tag
            && status==b.status && write_status==b.write_status && write_paid==b.write_paid;
    }
};
struct SecondGuardedVerifyReceipt {
    std::uint32_t epoch, prepare_id;
    std::uint64_t destination;
    std::uint8_t desc, write_tag, read_tag, status, read_status, verified_bytes;
    bool install_paid, read_paid, revoke_paid, corrected;
    std::array<std::uint8_t,64> payload;

    bool operator==(const SecondGuardedVerifyReceipt& b) const {
        return epoch==b.epoch && prepare_id==b.prepare_id && destination==b.destination
            && desc==b.desc && write_tag==b.write_tag && read_tag==b.read_tag
            && status==b.status && read_status==b.read_status && verified_bytes==b.verified_bytes
            && install_paid==b.install_paid && read_paid==b.read_paid && revoke_paid==b.revoke_paid
            && corrected==b.corrected && payload==b.payload;
    }
};
struct SecondVerifyCfgPayment {
    std::uint32_t base, end;
    std::uint8_t status, tag;
    bool enable, allow_read, allow_write;
};
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
struct SecondReadFailureReceipt {
  std::uint32_t epoch, prepare_id;
  std::uint8_t source_tag, desc, write_tag, read_tag;
  std::uint64_t destination;
  std::uint8_t op, read_status, installed, revoked, cfg_owed, guard_owed, verify_owed;
  bool data_fenced, read_revoked, write_grant_live, host_visible, tmem_live;
  bool reuse, reset_required, ownership_known, cleanup_fault;

  auto fields() const {
    return std::tie(epoch, prepare_id, source_tag, desc, write_tag, read_tag, destination,
                    op, read_status, installed, revoked, cfg_owed, guard_owed, verify_owed,
                    data_fenced, read_revoked, write_grant_live, host_visible, tmem_live,
                    reuse, reset_required, ownership_known, cleanup_fault);
  }
  bool operator==(const SecondReadFailureReceipt& other) const {
    return fields() == other.fields();
  }
};

struct SecondReadFailureAudit {
  std::optional<SecondReadFailureReceipt> sampled;
  std::uint32_t verify_cycle = 0, offer_cycle = 0, paid_cycle = 0;
  unsigned held = 0, quiet_tail_samples = 0;
  bool paid = false, timed_out = false;
  SecondReadFailureProbe probe = SecondReadFailureProbe::none;
  std::uint32_t replay_cycle = 0, row_fault_cycle = 0, owner_fault_cycle = 0;
  std::uint8_t replay_tag = 0;
  bool grant_live = false, write_revoked = false, lease_live = false, reuse = false;
};
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
struct SecondSourceErrorReceipt {
  std::uint32_t epoch, prepare_id;
  std::uint8_t source_tag;
  std::uint16_t install_tag, revoke_tag;
  std::uint8_t read_status, booked, known, revoked;
  bool cleanup_fault;

  auto fields() const {
    return std::tie(epoch, prepare_id, source_tag, install_tag, revoke_tag,
                    read_status, booked, known, revoked, cleanup_fault);
  }
  bool operator==(const SecondSourceErrorReceipt& other) const {
    return fields() == other.fields();
  }
};

struct SecondSourceErrorAudit {
  std::optional<SecondSourceErrorReceipt> sampled;
  std::uint32_t cmd_cycle = 0, offer_cycle = 0, paid_cycle = 0;
  std::uint16_t revoke_tag = 0;
  std::array<unsigned, 2> cfg_held{};
  unsigned held = 0, quiet_tail_samples = 0;
  std::uint8_t booked = 0, cfg_owed = 0, known = 0, revoked = 0;
  bool protocol_fault = false, timed_out = false;
};
#endif
struct SecondGuardedWriteCloseReceipt {
    std::uint32_t epoch, prepare_id;
    std::uint64_t base, end;
    std::uint8_t desc, install_tag, write_tag, read_tag, close_tag, status, cfg_status;
    bool cfg_paid;
    bool operator==(const SecondGuardedWriteCloseReceipt& b) const {
        return epoch==b.epoch && prepare_id==b.prepare_id && base==b.base && end==b.end && desc==b.desc
            && install_tag==b.install_tag && write_tag==b.write_tag && read_tag==b.read_tag && close_tag==b.close_tag
            && status==b.status && cfg_status==b.cfg_status && cfg_paid==b.cfg_paid;
    }
};
struct SecondWriteCloseAudit {
    std::uint64_t phy_reads=0, phy_writes=0, phy_paid=0, maintenance=0;
    unsigned host_packets=0;
    bool fenced=false, closed=false, allocation_live=false;
};
struct SecondVerifyPhyRequest {
    std::uint32_t beat;
    std::uint8_t lane, bank, column, token;
    std::uint16_t row;
};
struct SecondHostPacket {
    std::uint32_t epoch, prepare_id;
    std::uint64_t destination;
    std::uint8_t desc, install_tag, write_tag, read_tag, close_tag;
    Beat bytes;
    bool operator==(const SecondHostPacket& b) const {
        return epoch==b.epoch && prepare_id==b.prepare_id && destination==b.destination
            && desc==b.desc && install_tag==b.install_tag && write_tag==b.write_tag && read_tag==b.read_tag
            && close_tag==b.close_tag && bytes==b.bytes;
    }
};
struct SecondHostAudit {
    std::uint64_t phy_reads=0, phy_writes=0, phy_paid=0;
    unsigned replay_blocked=0;
    bool read_revoke_paid=false, write_revoke_paid=false, write_close_paid=false, allocation_live=false;
};
struct SecondTmemRetireReceipt {
    std::uint32_t epoch, prepare_id;
    std::uint8_t desc, region, owner, status, stock_seen;
    bool lower_paid;
    bool operator==(const SecondTmemRetireReceipt& b) const {
        return epoch==b.epoch && prepare_id==b.prepare_id && desc==b.desc && region==b.region && owner==b.owner
            && status==b.status && stock_seen==b.stock_seen && lower_paid==b.lower_paid;
    }
};
struct SecondTmemRetireAudit {
    NativeSecondStockTrace setup, retire;
    std::uint32_t setup_cmd_cycle=0, setup_paid_cycle=0, cmd_cycle=0, lower_cmd_cycle=0, lower_paid_cycle=0,
        public_paid_cycle=0, reuse_cycle=0;
    std::uint32_t lower_cmd_id=0, lower_rsp_id=0;
    std::uint32_t replay_probe_cycle=0, row_fault_cycle=0, replay_epoch=0, replay_prepare_id=0, stale_cookie=0;
    std::uint8_t lower_status=0, lower_stock_seen=0, replay_desc=0, replay_tag=0;
    std::uint64_t phy_reads=0, phy_writes=0, phy_paid=0;
    unsigned repeat_retire_blocked=0, third_setup_blocked=0, third_host_blocked=0;
    unsigned replay_denied=0, stale_cookie_denied=0, native_lease_fault_samples=0, raw_access_samples=0;
    bool fresh_cookie_ready=false;
    bool fenced=false, stock_empty=false, reuse=false, allocation_live=false, lease_confirmed=false;
};
struct RunResult {
    Outcome outcome=Outcome::protocol_fault;
    std::uint32_t cycles=0;
    std::array<std::optional<Receipt>,7> paid_reports{};
    std::array<std::uint32_t,7> held_report_samples{};
    unsigned accepted_commands=0;
    unsigned inactive_selector_changed_samples=0;
    unsigned accepted_verifier_commands=0;
    unsigned paid_result_packets=0;
    unsigned held_result_samples=0;
    std::optional<ResultPacket> delivered_result;
    std::optional<LeaseRetireReceipt> paid_lease_retire;
    unsigned held_lease_retire_samples=0;
    unsigned live_lease_payload_samples=0;
    bool lease_live_at_result_boundary=false;
    bool early_lease_departure=false;
    bool lease_close_timed_out=false;
    std::optional<SourceRetireReceipt> paid_source_retire;
    unsigned held_source_retire_samples=0;
    bool source_live_at_lease_boundary=false;
    bool early_source_departure=false;
    bool source_retire_timed_out=false;
    std::optional<BootReport> sampled_rearmed_boot, paid_rearmed_boot;
    unsigned held_rearmed_boot_samples=0, blocked_early_rearm_samples=0;
    bool accepted_boot_rearm=false;
    bool boot_rearm_timed_out=false;
    std::optional<PrepareReport> sampled_second_stock_lease, paid_second_stock_lease;
    unsigned held_second_stock_lease_samples=0;
    bool second_stock_lease_live=false;
    bool second_stock_lease_timed_out=false;
    std::optional<SecondImportReceipt> paid_second_import;
    unsigned held_second_import_samples=0;
    bool second_import_accepted=false;
    bool second_import_timed_out=false;
    bool second_import_lease_live=false;
    std::optional<SecondReadbackReceipt> paid_second_readback;
    unsigned held_second_readback_samples=0;
    bool second_readback_accepted=false, second_readback_timed_out=false;
    std::optional<SecondComputeReceipt> paid_second_compute;
    unsigned held_second_compute_samples=0, native_second_compute_commits=0;
    bool second_compute_accepted=false, second_compute_timed_out=false;
    bool second_compute_abort_accepted=false, second_compute_fault_canceled=false;
    std::optional<SecondWritebackReceipt> paid_second_writeback;
    unsigned held_second_writeback_samples=0;
    bool second_writeback_compute_accepted=false, second_writeback_timed_out=false;
    std::optional<SecondResultReadbackReceipt> paid_second_result_readback;
    unsigned held_second_result_readback_samples=0;
    bool second_result_readback_accepted=false, second_result_readback_timed_out=false;
    bool second_result_readback_fault_retired=false;
    std::optional<SecondResultAuthorizationReceipt> paid_second_result_auth;
    unsigned held_second_result_auth_samples=0;
    bool second_result_auth_accepted=false, second_result_auth_timed_out=false;
    std::optional<SecondGuardedWriteReceipt> paid_second_guarded_write;
    unsigned held_second_guarded_write_samples=0;
    bool second_guarded_write_accepted=false, second_guarded_write_timed_out=false;
    // Passive PHY pins from this phase, not the TMEM row or generated expected data.
    std::optional<vortex::dxa::sim::Codeword> second_write_phy_codeword;
    std::uint32_t second_write_phy_beat=0;
    bool second_write_fault_retired=false;
    bool second_write_scope_probe=false;
    std::optional<SecondGuardedVerifyReceipt> paid_second_guarded_verify;
    unsigned held_second_guarded_verify_samples=0;
    bool second_guarded_verify_accepted=false, second_guarded_verify_timed_out=false;
    bool second_verify_fault_retired=false, second_verify_alias_denied=false;
    std::optional<SecondVerifyCfgPayment> second_verify_cfg_install, second_verify_cfg_revoke;
    std::optional<SecondVerifyPhyRequest> second_verify_phy_request;
    std::optional<vortex::dxa::sim::PhyCompletion> second_verify_phy_return;
    std::optional<SecondVerifyCfgPayment> second_write_cfg_install, second_write_cfg_revoke;
    std::optional<SecondGuardedWriteCloseReceipt> paid_second_write_close;
    SecondWriteCloseAudit second_write_close_audit{};
    unsigned held_second_write_close_samples=0;
    bool second_write_close_accepted=false, second_write_close_timed_out=false;
    bool second_write_close_probe=false, second_write_close_fault_retired=false;
    std::optional<SecondHostPacket> sampled_second_host, paid_second_host;
    unsigned held_second_host_samples=0, paid_second_host_packets=0;
    bool second_host_accepted=false, second_host_timed_out=false, second_host_alias_denied=false;
    bool second_host_probe=false, second_host_fault_retired=false;
    SecondHostAudit second_host_audit{};
    std::uint32_t first_host_paid_cycle=0, second_host_paid_cycle=0;
    std::optional<SecondTmemRetireReceipt> paid_second_tmem_retire;
    SecondTmemRetireAudit second_tmem_retire_audit{};
    unsigned held_second_tmem_retire_samples=0;
    bool second_tmem_retire_accepted=false, second_tmem_retire_timed_out=false, second_tmem_retire_alias_denied=false;
    bool second_tmem_retire_probe=false, second_tmem_retire_fault_retired=false;
#ifdef AIGPU_DXA_SECOND_SOURCE_WINDOWS
    SecondSourceAudit second_source{};
#endif
#ifdef AIGPU_DXA_SECOND_READ_FAILURE
    SecondReadFailureAudit second_read_failure{};
#endif
#ifdef AIGPU_DXA_SECOND_SOURCE_ERROR_REVOKE
    SecondSourceErrorAudit second_source_error{};
#endif
    unsigned sampled_report_payments=0;
    bool adapter_fault=false;
    bool media_idle=false;
    bool undrained=false;
    bool write_closed=false;
    bool timed_out=false;
    vortex::dxa::sim::MediaStats media{};
};

// The runner starts from empty writable modeled media. No preload or raw
// access to the tile's guarded data plane is exposed to the file caller.
RunResult run_file_frame(const std::uint8_t* bytes,std::size_t length,
                         Identity id,unsigned hold_cycles=11,
                         std::uint32_t cycle_budget=20'000,
                         MediaScenario=MediaScenario::clean,
                         DestinationSlot=DestinationSlot::primary,FrameCheck={},
                         std::optional<SecondImportCase> second={});

} // namespace vortex::dxa::cold_kpair::sim
#endif
