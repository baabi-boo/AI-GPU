// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/drm_cache.hpp>
#include "../src/internal.hpp"

#include <cerrno>
#include <cstring>
#include <mutex>

namespace aigpu::b2::drm::impl {

using detail::require;
using Lock = std::lock_guard<std::mutex>;

template <typename T>
const std::shared_ptr<T>& valid(const std::shared_ptr<T>& state, const char* description) {
  require(state != nullptr, Code::invalid_handle, description);
  return state;
}

inline void check(int status, const char* operation, Progress progress = {}) {
  if (status) {
    throw DriverError(status, operation, progress);
  }
}

template <typename T>
void request(const ag_endpoint& endpoint, unsigned int command, T& record, const char* description) {
  auto& header = record.header;
  header.version = DRM_AIGPU_VERSION;
  header.size = sizeof(T);
  check(endpoint.request(endpoint.opaque, command, &record, sizeof(T)), description);
  if (header.version != DRM_AIGPU_VERSION || header.size != sizeof(T)
      || header.flags || header.reserved) {
    throw DriverError(-EPROTO, description);
  }
}

inline void accumulate(std::uint64_t& total, std::uint64_t amount = 1) {
  total += std::min(UINT64_MAX - total, amount);
}

struct DeviceState {
  ~DeviceState();
  ag_mock_device* device = nullptr;
};

struct FileState {
  ~FileState();
  void reclaimed(std::uint64_t Cleanup::*field, int status);

  std::shared_ptr<void> lifetime;
  ag_mock_file* mock = nullptr;
  ag_endpoint api{};
  std::mutex mutex;
  Cleanup cleanup;
};

struct LeaseState {
  ~LeaseState();

  const ag_endpoint* api() const {
    return &file->api;
  }

  std::uint64_t id() const {
    return context.handle;
  }

  drm_aigpu_memory memory() const;
  std::optional<drm_aigpu_fault> fault() const;
  int resolve(const drm_aigpu_fault& fault, std::uint32_t domain);
  int service();

  std::shared_ptr<FileState> file;
  drm_aigpu_context context{};
  std::mutex mutex;
  FaultPolicy policy = FaultPolicy::manual;
  Statistics stats;
  WorkingSet working_set;
  CacheStatistics service_stats;
  std::array<ServiceRecord, ServiceHistory::capacity> journal{};
  std::uint64_t service_sequence = 0;
  bool journal_saturated = false;
  std::size_t mapping_count = 0;
  std::weak_ptr<const detail::Domain> ordering;
};

struct Object {
  ~Object();
  drm_aigpu_bo info() const;

  std::shared_ptr<LeaseState> lease;
  std::uint64_t handle = 0;
  Domain domain = Domain::system;
  std::size_t logical = 0;
  std::size_t storage = 0;
};

struct Mapping {
  ~Mapping();
  int update(std::uint32_t action, std::uint32_t rights);

  std::shared_ptr<Object> object;
  std::uint64_t base = 0;
  Mode access = Mode::read_write;
};

struct BridgeState {
  std::shared_ptr<LeaseState> lease;
  std::shared_ptr<const detail::Domain> ordering;
};

struct Access {
  static Lease lease(const BridgeState& bridge) {
    return Lease(bridge.lease);
  }

  static const std::shared_ptr<FileState>& state(const File& file) {
    return valid(file.state_, "empty DRM file");
  }

  static const std::shared_ptr<LeaseState>& state(const Lease& lease) {
    return valid(lease.state_, "empty DRM lease");
  }

  static const std::shared_ptr<Object>& object(const Region& region) {
    return valid(region.object_, "empty DRM region");
  }

  static const std::shared_ptr<Mapping>& mapping(const Region& region) {
    return valid(region.mapping_, "DRM region is not mapped");
  }

  static const std::shared_ptr<const ProgramState>& state(const Program& program) {
    return valid(program.state_, "empty DRM program");
  }

  static const std::shared_ptr<BridgeState>& state(const Bridge& bridge) {
    return valid(bridge.state_, "empty DRM bridge");
  }
};

std::uint32_t domain_id(Domain domain);
std::uint32_t resident_domain(Domain domain);
void validate_policy(FaultPolicy policy);
void validate_ticket(const LeaseState& state, const drm_aigpu_fault& fault);
int commit_service(LeaseState& state, const drm_aigpu_fault& fault, bool automatic,
                   drm_aigpu_service& receipt);
drm_aigpu_range checked_range(const Region& region, std::uint64_t expected, std::uint32_t access);
void demand(LeaseState& lease, int status, std::size_t& budget, Progress prefix);
std::size_t fault_limit(const Region& region);
std::uint32_t rights(Mode mode);
void check_whole(const Region& region);
std::size_t page_extent(const Region& region);
drm_aigpu_range page_range(const Region& region, std::uint64_t expected);
void validate_pattern(std::size_t bytes, const void* pattern, std::size_t width);
void download(const Region& region, void* destination, std::uint64_t expected);
void validate_budget(Budget budget);

} // namespace aigpu::b2::drm::impl
