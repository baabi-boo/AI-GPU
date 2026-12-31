// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::native {
namespace impl {

EventState::~EventState() {
  if (handle) {
    vx_event_release(handle);
  }
}

} // namespace impl

namespace {

using impl::check;
using impl::Access;
using impl::require;
using Clock = std::chrono::steady_clock;
using Duration = std::chrono::nanoseconds;

class Timeout {
public:
  explicit Timeout(Duration duration)
      : start_(Clock::now())
      , duration_(duration) {
    require(duration.count() >= 0, Code::invalid_argument, "negative native wait timeout");
  }

  Duration remaining() const {
    const auto elapsed = std::chrono::duration_cast<Duration>(Clock::now() - start_);
    return elapsed < duration_ ? duration_ - elapsed : Duration::zero();
  }

private:
  Clock::time_point start_;
  Duration duration_;
};

std::uint64_t value_of(vx_event_h event) {
  std::uint64_t value = 0;
  check(vx_event_get_value(event, &value), "vx_event_get_value");
  return value;
}

bool timed_wait(vx_event_h event, std::uint64_t value, const Timeout& timeout) {
  constexpr Duration chunk = std::chrono::hours(1);
  for (;;) {
    // The underlying wait converts a duration to an absolute deadline. A
    // nanoseconds::max() request would overflow when added to the clock.
    const auto slice = std::min(chunk, timeout.remaining());
    auto result = vx_event_wait_value(event, value, slice.count());
    if (result == VX_ERR_TIMEOUT) {
      if (value_of(event) < value) {
        if (timeout.remaining().count() == 0) {
          return false;
        }
        continue;
      }
      // A CP poll timeout can also be the terminal status of a completed
      // command. Re-query the now-terminal event to avoid hiding that error.
      result = vx_event_wait_value(event, value, 0);
    }
    check(result, "vx_event_wait_value");
    return true;
  }
}

} // namespace

Event::Event(std::shared_ptr<impl::EventState> state)
    : state_(std::move(state)) {}

vx_event_h Event::handle() const {
  return Access::state(*this)->handle;
}

std::uint64_t Event::id() const {
  return Access::state(*this)->id;
}

void Event::wait() const {
  check(vx_event_wait_value(handle(), 1, VX_TIMEOUT_INFINITE), "vx_event_wait_value");
}

bool Event::wait_for(std::chrono::nanoseconds timeout) const {
  return timed_wait(handle(), 1, Timeout(timeout));
}

bool Event::ready() const {
  return value_of(handle()) >= 1;
}

vx_profile_info_t Event::profile() const {
  require(Access::state(*this)->profiling, Code::not_supported, "native profiling was disabled");
  wait();
  vx_profile_info_t profile{};
  check(vx_event_get_profiling(handle(), &profile), "vx_event_get_profiling");
  require(profile.queued_ns <= profile.submit_ns && profile.submit_ns <= profile.start_ns
          && profile.start_ns <= profile.end_ns, Code::backend_error,
          "nonmonotonic native queue timestamps");
  return profile;
}

bool wait_all(const WaitList& events, std::chrono::nanoseconds timeout) {
  const Timeout budget(timeout);
  for (const auto& event : events) {
    Access::state(event);
  }
  for (const auto& event : events) {
    if (!timed_wait(event.handle(), 1, budget)) {
      return false;
    }
  }
  return true;
}

Timeline Device::timeline() const {
  const auto& device = Access::state(*this);
  auto state = std::make_shared<impl::EventState>();
  state->device = device;
  impl::Lock lock(*device);
  check(vx_event_create(device->handle, &state->handle), "vx_event_create");
  return Access::timeline(std::move(state));
}

Timeline::Timeline(std::shared_ptr<impl::EventState> state)
    : state_(std::move(state)) {}

vx_event_h Timeline::handle() const {
  return Access::state(*this)->handle;
}

std::uint64_t Timeline::value() const {
  return value_of(handle());
}

void Timeline::signal(std::uint64_t value) const {
  check(vx_event_signal(handle(), value), "vx_event_signal");
}

void Timeline::wait(std::uint64_t value) const {
  check(vx_event_wait_value(handle(), value, VX_TIMEOUT_INFINITE), "vx_event_wait_value");
}

bool Timeline::wait_for(std::uint64_t value, std::chrono::nanoseconds timeout) const {
  return timed_wait(handle(), value, Timeout(timeout));
}

Download::Download(Event event, std::shared_ptr<std::vector<std::uint8_t>> bytes)
    : event_(std::move(event))
    , bytes_(std::move(bytes)) {}

const Event& Download::event() const noexcept {
  return event_;
}

const std::vector<std::uint8_t>& Download::get() const & {
  event_.wait();
  return *bytes_;
}

std::vector<std::uint8_t> Download::get() && {
  event_.wait();
  // The queue and other Download copies may still reference the bytes.
  // Moving a shared vector would invalidate all of those readbacks.
  if (bytes_.unique()) {
    return std::move(*bytes_);
  }
  return *bytes_;
}

} // namespace aigpu::b2::native
