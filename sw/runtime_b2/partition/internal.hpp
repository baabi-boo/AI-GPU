// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/partition.hpp>
#include "../src/internal.hpp"

#include <mutex>

namespace aigpu::b2::partition::impl {

using detail::require;
using detail::checked_add;
using detail::checked_multiply;

Budget add(const Budget& left, const Budget& right);
Proposal solve(const Inventory& inventory, std::uint64_t tenant,
               const std::vector<Request>& requests, const Policy& policy);

/// Only the fabric mutex protects placement state. A record intentionally
/// holds no owning context reference, including while workers drain.
struct Record {
  SliceInfo info;
  std::weak_ptr<Context> context;
  std::weak_ptr<detail::Pool> pool;
  std::weak_ptr<detail::Scheduler> controller;
};

struct Link {
  explicit Link(Route route);

  RouteStatus status() const;
  void reserve(std::size_t bytes);
  void submitted();
  void finish(std::size_t bytes, bool accepted, bool delivered) noexcept;

private:
  void increment(std::uint64_t& field, std::uint64_t value = 1) noexcept;

  mutable std::mutex mutex_;
  RouteStatus stats_;
};

struct Control {
  Control(std::vector<Device> devices, std::vector<Tenant> tenants, std::vector<Route> routes);

  /// All methods below require mutex. Never drain or join under that lock.
  void refresh();
  Inventory inventory();
  std::shared_ptr<Link> route(std::uint32_t source, std::uint32_t destination) const;
  void advance() noexcept;
  void require_revision() const;

  std::mutex mutex;
  std::uint64_t revision = 1;
  std::uint64_t next_incident = 1;
  std::vector<Device> devices;
  std::vector<Tenant> tenants;
  std::vector<std::shared_ptr<Link>> links;
  std::vector<std::shared_ptr<Record>> records;
  std::vector<Incident> incidents;
};

struct Lease {
  Lease(std::shared_ptr<Control> control, std::shared_ptr<Record> record,
        std::shared_ptr<Context> context);

  const std::shared_ptr<Control> control;
  const std::shared_ptr<Record> record;
  const std::shared_ptr<Context> context;
};

struct Permit {
  Permit(std::shared_ptr<Link> link, std::shared_ptr<Lease> source,
         std::shared_ptr<Lease> destination);

  Exchange send(const Stream& from, Buffer input, const Stream& to, Buffer output,
                const Waits& waits);

  const std::shared_ptr<Link> link;
  const std::shared_ptr<Lease> source;
  const std::shared_ptr<Lease> destination;
  std::mutex mutex;
  bool revoked = false;
};

} // namespace aigpu::b2::partition::impl
