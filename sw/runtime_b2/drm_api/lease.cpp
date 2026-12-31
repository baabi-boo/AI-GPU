// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;

aigpuResult aigpuDrmLeaseCreate(aigpuDrmFile file, const ag_placement* placement,
                               uint32_t policy, aigpuDrmLease* lease) {
  return driver::object<Lease>(lease, [&] {
    return get<File>(file)->reserve(input(placement), driver::policy(policy));
  });
}

aigpuResult aigpuDrmLeaseInfo(aigpuDrmLease lease, drm_aigpu_context* info) {
  return driver::query(info, [&] { return get<Lease>(lease)->info(); });
}

aigpuResult aigpuDrmLeaseMemory(aigpuDrmLease lease, drm_aigpu_memory* memory) {
  return driver::query(memory, [&] { return get<Lease>(lease)->memory(); });
}

aigpuResult aigpuDrmLeaseMappings(aigpuDrmLease lease, ag_vm_snapshot* snapshot) {
  return driver::query(snapshot, [&] { return get<Lease>(lease)->mappings(); });
}

aigpuResult aigpuDrmLeaseStatistics(aigpuDrmLease lease, aigpuDrmStatistics* stats) {
  return driver::query(stats, [&] {
    auto s = get<Lease>(lease)->statistics();
    return aigpuDrmStatistics{s.host_read_bytes, s.host_written_bytes, s.resolved_system,
                              s.resolved_local, s.fallbacks, s.programs, s.failures, s.sweeps,
                              s.attempts, s.retired};
  });
}

aigpuResult aigpuDrmLeasePolicy(aigpuDrmLease lease, uint32_t* policy) {
  return driver::query(policy, [&] { return static_cast<uint32_t>(get<Lease>(lease)->policy()); });
}

aigpuResult aigpuDrmLeaseSetPolicy(aigpuDrmLease lease, uint32_t policy) {
  return driver::call([&] { get<Lease>(lease)->set_policy(driver::policy(policy)); });
}

aigpuResult aigpuDrmLeaseFault(aigpuDrmLease lease, drm_aigpu_fault* receipt) {
  return driver::query(receipt, [&] {
    return get<Lease>(lease)->fault().value_or(drm_aigpu_fault{});
  });
}

aigpuResult aigpuDrmLeaseResolve(aigpuDrmLease lease, const drm_aigpu_fault* receipt,
                                uint32_t domain) {
  return driver::call([&] { get<Lease>(lease)->resolve(input(receipt), driver::domain(domain)); });
}

aigpuResult aigpuDrmLeaseCancel(aigpuDrmLease lease, const drm_aigpu_fault* receipt) {
  return driver::call([&] { get<Lease>(lease)->cancel(input(receipt)); });
}

aigpuResult aigpuDrmLeaseOwns(aigpuDrmLease lease, aigpuDrmRegion region, uint32_t* owns) {
  return driver::query(owns, [&] { return get<Lease>(lease)->owns(*get<Region>(region)); });
}

aigpuResult aigpuDrmAllocate(aigpuDrmLease lease, size_t bytes, uint32_t domain,
                            aigpuDrmRegion* region) {
  return driver::object<Region>(region, [&] {
    return get<Lease>(lease)->allocate(bytes, driver::domain(domain));
  });
}
