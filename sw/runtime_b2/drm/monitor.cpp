// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::drm {

using impl::Access;
using impl::check;

namespace impl {

struct MonitorState {
  explicit MonitorState(File file)
    : file(std::move(file)) {
  }

  MonitorResult report(std::uint32_t consumed) const {
    MonitorResult result{cursor.summary, cursor.previous.ticket, consumed, {}};
    __u32 average;
    auto rc = ag_monitor_average_power(&cursor, &average);
    if (!rc) {
      result.average_uw = average;
    } else if (rc != -ENODATA && rc != -EOVERFLOW) {
      throw DriverError(rc, "estimate DRM input power");
    }
    return result;
  }

  File file;
  std::mutex mutex;
  ag_monitor cursor{};
};

} // namespace impl

drm_aigpu_health File::health() const {
  const auto& file = *Access::state(*this);
  drm_aigpu_health status{};
  check(ag_health_read(&file.api, &status), "read DRM health");
  return status;
}

std::uint64_t File::recover(const drm_aigpu_health& snapshot, drm_aigpu_quarantine clear) const {
  const auto& file = *Access::state(*this);
  __u64 generation;
  check(ag_recover(&file.api, &snapshot, &clear, &generation), "acknowledge DRM quarantine");
  return generation;
}

Monitor::Monitor(File file, std::uint64_t max_interval_ns) {
  const auto status = file.health();
  state_ = std::make_shared<impl::MonitorState>(std::move(file));
  check(ag_monitor_start(&state_->cursor, &status.limits, max_interval_ns), "start DRM monitor");
}

MonitorResult Monitor::poll(std::uint32_t budget) const {
  auto& state = *impl::valid(state_, "empty DRM monitor");
  const auto& file = *Access::state(state.file);
  impl::Lock lock(state.mutex);
  __u32 completed = 0;
  check(ag_monitor_pull(&state.cursor, &file.api, budget, &completed), "consume DRM health journal");
  return state.report(completed);
}

MonitorResult Monitor::snapshot() const {
  auto& state = *impl::valid(state_, "empty DRM monitor");
  impl::Lock lock(state.mutex);
  return state.report(0);
}

} // namespace aigpu::b2::drm
