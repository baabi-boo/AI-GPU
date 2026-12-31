// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/runtime.hpp>

namespace aigpu::b2::partition {

namespace impl {
struct Control;
struct Lease;
struct Permit;
}

inline constexpr std::uint32_t any_device = UINT32_MAX;
inline constexpr std::size_t max_devices = 64;
inline constexpr std::size_t max_tenants = 4096;
inline constexpr std::size_t max_gang = 64;
inline constexpr std::size_t max_search = 1 << 20;

/// Independently named logical resources. Bit positions need not be contiguous.
struct Masks {
  std::uint64_t clusters = 0;
  std::uint64_t cache_ways = 0;
  std::uint64_t channels = 0;
  std::uint64_t queues = 0;

  bool empty() const noexcept;
  bool contains(Masks other) const noexcept;
  bool overlaps(Masks other) const noexcept;
  Masks united(Masks other) const noexcept;
  Masks without(Masks other) const noexcept;
};

struct Units {
  std::uint32_t clusters = 1;
  std::uint32_t cache_ways = 1;
  std::uint32_t channels = 1;
  std::uint32_t queues = 2;

  static Units count(Masks resources) noexcept;
};

/// Software admission inventory. Board and die together identify one device.
/// The ordinal is the position within the fabric's device list.
struct Device {
  std::uint32_t board = 0;
  std::uint32_t die = 0;
  Masks capacity;
  std::size_t bytes_per_channel = 0;
  std::size_t bandwidth_units = 0;
};

/// Aggregate reservations across every partition belonging to a tenant.
struct Budget {
  std::size_t contexts = 0;
  std::size_t workers = 0;
  std::size_t memory_bytes = 0;
  std::size_t staging_bytes = 0;
  std::size_t queue_slots = 0;
  std::size_t dependencies = 0;
  std::size_t trace_slots = 0;
  std::size_t bandwidth_units = 0;

  static Budget unlimited() noexcept;
  bool allows(const Budget& usage) const noexcept;
};

struct Tenant {
  std::uint64_t id = 0;
  Budget limit;
};

/// A directed host staging route. Self-routes enable peers on the same device.
/// Limits are shared by all permits for this ordered device pair.
struct Route {
  std::uint32_t source = 0;
  std::uint32_t destination = 0;
  std::size_t packets = 0;
  std::size_t staging_bytes = 0;
};

/// All counts must be positive. Any nonzero exact mask fixes that entire
/// resource dimension and requires an explicit device ordinal.
struct Request {
  std::uint32_t device = any_device;
  Units units;
  Masks exact;
  std::size_t bandwidth_units = 1;
  Options execution;
};

enum class Affinity : std::uint32_t {
  unrestricted,
  same_device,
  same_board,
  distinct_devices,
  distinct_boards
};

enum class Placement : std::uint32_t {
  compact,
  spread
};

struct Policy {
  Affinity affinity = Affinity::unrestricted;
  Placement placement = Placement::compact;
  bool mutual_peers = false;
  std::size_t search_nodes = 65536;
  std::uint64_t expected_revision = 0;
};

struct Assignment {
  std::uint32_t device = 0;
  Masks masks;
  std::size_t bandwidth_units = 0;
  Options execution;

  Budget charge() const;
};

struct Proposal {
  std::uint64_t revision = 0;
  std::uint64_t tenant = 0;
  std::size_t searched = 0;
  std::vector<Assignment> assignments;
};

enum class Phase : std::uint32_t {
  active,
  draining,
  retained,
  released
};

enum class Stop : std::uint32_t {
  none,
  drain,
  cancel,
  quarantine
};

struct DeviceStatus {
  Device device;
  Masks free;
  Masks quarantined;
  std::size_t available_bandwidth = 0;
};

struct TenantStatus {
  Tenant tenant;
  Budget used;
};

struct RouteStatus {
  Route route;
  std::size_t in_flight = 0;
  std::size_t staged_bytes = 0;
  std::size_t peak_in_flight = 0;
  std::size_t peak_staged_bytes = 0;
  std::uint64_t submitted = 0;
  std::uint64_t delivered = 0;
  std::uint64_t discarded = 0;
  std::uint64_t delivered_bytes = 0;
  bool counter_saturated = false;
};

struct SliceInfo {
  std::uint64_t context = 0;
  std::uint64_t tenant = 0;
  Assignment assignment;
  Phase phase = Phase::active;
  Stop reason = Stop::none;
  std::uint64_t incident = 0;
  PoolStats pool;
};

struct Incident {
  std::uint64_t id = 0;
  std::uint32_t device = 0;
  Masks masks;
  std::uint32_t reason = 0;
  std::vector<std::uint64_t> affected;
};

/// The revision tracks placement changes. Pool and route counters are
/// individually sampled and can change without advancing the revision.
struct Inventory {
  std::uint64_t revision = 0;
  std::vector<DeviceStatus> devices;
  std::vector<TenantStatus> tenants;
  std::vector<RouteStatus> routes;
  std::vector<SliceInfo> slices;
  std::vector<Incident> incidents;
};

/// A logical partition backed by an ordinary host dispatch context.
/// Copies share ownership. Explicit close also invalidates existing streams.
class Slice final {
public:
  Slice() noexcept = default;
  std::uint64_t id() const noexcept;
  SliceInfo info() const;
  std::shared_ptr<Context> context() const;

  /// Stop admission, optionally cancel unclaimed work, and drain. Retained
  /// buffers keep the placement charged until the last storage is returned.
  void close(bool cancel = false) const;

private:
  friend class Fabric;
  explicit Slice(std::shared_ptr<impl::Lease> lease);
  impl::Lease& checked() const;

  std::shared_ptr<impl::Lease> lease_;
};

struct Waits {
  std::vector<Ticket> source;
  std::vector<Ticket> destination;
};

struct Exchange {
  Ticket producer;
  Ticket consumer;
};

/// A directed, revocable grant between two different slices of one tenant.
class Peer final {
public:
  Peer() noexcept = default;

  /// Capture source bytes after the source tail. Publish to the destination
  /// after both the capture and its previous local dependencies succeed.
  Exchange copy(const Stream& from, Buffer input, const Stream& to, Buffer output,
                const Waits& waits = {}) const;

  /// Insert a one-way completion edge with no payload.
  Exchange fence(const Stream& from, const Stream& to, const Waits& waits = {}) const;

  /// Revoke all copies of this grant. Admitted packets still drain.
  void revoke() const;
  bool revoked() const;
  RouteStatus route() const;

private:
  friend class Fabric;
  explicit Peer(std::shared_ptr<impl::Permit> permit);
  impl::Permit& checked() const;

  std::shared_ptr<impl::Permit> permit_;
};

/// Host-side resource controller. Logical masks and bandwidth units
/// support admission decisions, without changing accelerator registers.
class Fabric final {
public:
  Fabric(std::vector<Device> devices, std::vector<Tenant> tenants,
         std::vector<Route> routes = {});

  Inventory inventory() const;

  /// Preview uses the same bounded search as provision. Set expected_revision
  /// to the returned revision to reject a stale placement.
  Proposal preview(std::uint64_t tenant, const std::vector<Request>& requests,
                   const Policy& policy = {}) const;

  /// All contexts become available together, in caller request order.
  std::vector<Slice> provision(std::uint64_t tenant, const std::vector<Request>& requests,
                               const Policy& policy = {}) const;

  Peer connect(const Slice& source, const Slice& destination) const;

  /// Cancel pending work on every intersecting partition and leave the
  /// specified resources unavailable until explicit recovery.
  Incident quarantine(std::uint32_t device, Masks masks, std::uint32_t reason) const;
  void recover(std::uint64_t incident) const;

private:
  impl::Control& checked() const;
  std::shared_ptr<impl::Control> control_;
};

} // namespace aigpu::b2::partition
