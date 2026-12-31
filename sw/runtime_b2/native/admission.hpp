// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "state.hpp"

namespace aigpu::b2::native::impl {

/// Serialize submission and acquire every fallible resource before enqueue.
/// After successful admission, publishing the event must not allocate or fail.
class Admission final {
public:
  Admission(QueueState& queue, const WaitList& after, std::size_t staging,
            bool launch = false);

  template <typename Submit>
  Event enqueue(const char* operation, std::shared_ptr<const void> payload, Submit submit) {
    auto event = std::make_shared<EventState>();
    event->device = queue_.device;
    event->profiling = queue_.options.profiling;
    event->id = queue_.device->sequence + 1;
    queue_.pending.push_back({event, std::move(payload), staging_});
    try {
      check(submit(queue_.handle, static_cast<std::uint32_t>(waits_.size()),
                   waits_.empty() ? nullptr : waits_.data(), &event->handle), operation);
    } catch (...) {
      queue_.pending.pop_back();
      throw;
    }

    queue_.tail->event = event;
    queue_.device->sequence = event->id;
    if (launch_) {
      queue_.device->last_launch = event;
    }
    auto& stats = queue_.stats;
    ++stats.submitted;
    ++stats.in_flight;
    stats.staging_bytes += staging_;
    stats.peak_in_flight = std::max(stats.peak_in_flight, stats.in_flight);
    stats.peak_staging_bytes = std::max(stats.peak_staging_bytes, stats.staging_bytes);
    return Access::event(std::move(event));
  }

private:
  QueueState& queue_;
  Lock lock_;
  std::size_t staging_;
  bool launch_;
  std::vector<vx_event_h> waits_;
};

inline void accumulate(std::uint64_t& counter, std::size_t value) {
  counter += std::min<std::uint64_t>(UINT64_MAX - counter, value);
}

} // namespace aigpu::b2::native::impl
