// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DXA_COLD_KPAIR_SIM_RUNNER_H
#define AIGPU_DXA_COLD_KPAIR_SIM_RUNNER_H

#include "experimental/dxa_cold_kpair_client.h"
#include "../dxa_guarded/dxa_hbm_phy_media.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace vortex::dxa::cold_kpair::sim {

enum class MediaScenario { clean, fail_destination_write };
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

struct SecondImportCase {
    const std::uint8_t* bytes=nullptr;
    std::size_t length=0;
    FrameCheck check{};
    bool use_retired_tag=false;
    bool readback=false;
    bool compute=false;
    bool abort_compute=false;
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
