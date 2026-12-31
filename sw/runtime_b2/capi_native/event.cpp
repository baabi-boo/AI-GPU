// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuNativeEventId(aigpuNativeEvent event, uint64_t* id) {
  return invoke([&] {
    output(id) = get<native::Event>(event)->id();
  });
}

aigpuResult aigpuNativeEventQuery(aigpuNativeEvent event) {
  return invoke([&] {
    const auto owner = get<native::Event>(event);
    if (!owner->ready()) {
      return Code::pending;
    }
    // A signalled event may represent a failed command.
    owner->wait();
    return Code::success;
  });
}

aigpuResult aigpuNativeEventWait(aigpuNativeEvent event, uint64_t timeout_ns) {
  return invoke([&] {
    const auto owner = get<native::Event>(event);
    if (timeout_ns == AIGPU_WAIT_FOREVER) {
      owner->wait();
      return Code::success;
    }
    return owner->wait_for(timeout(timeout_ns)) ? Code::success : Code::timeout;
  });
}

aigpuResult aigpuNativeWaitAll(size_t count, const aigpuNativeEvent* events, uint64_t timeout_ns) {
  return invoke([&] {
    const auto pending = dependencies(count, events);
    if (timeout_ns == AIGPU_WAIT_FOREVER) {
      for (const auto& event : pending) {
        event.wait();
      }
      return Code::success;
    }
    return native::wait_all(pending, timeout(timeout_ns)) ? Code::success : Code::timeout;
  });
}

aigpuResult aigpuNativeEventProfile(aigpuNativeEvent event, vx_profile_info_t* profile) {
  return invoke([&] {
    auto& result = output(profile);
    result = get<native::Event>(event)->profile();
  });
}

aigpuResult aigpuNativeTimelineCreate(aigpuNativeDevice device, aigpuNativeTimeline* timeline) {
  return create<native::Timeline>(timeline, [&] {
    return get<native::Device>(device)->timeline();
  });
}

aigpuResult aigpuNativeTimelineValue(aigpuNativeTimeline timeline, uint64_t* value) {
  return invoke([&] {
    output(value) = get<native::Timeline>(timeline)->value();
  });
}

aigpuResult aigpuNativeTimelineSignal(aigpuNativeTimeline timeline, uint64_t value) {
  return invoke([&] {
    get<native::Timeline>(timeline)->signal(value);
  });
}

aigpuResult aigpuNativeTimelineWait(aigpuNativeTimeline timeline, uint64_t value,
                                    uint64_t timeout_ns) {
  return invoke([&] {
    const auto owner = get<native::Timeline>(timeline);
    if (timeout_ns == AIGPU_WAIT_FOREVER) {
      owner->wait(value);
      return Code::success;
    }
    return owner->wait_for(value, timeout(timeout_ns)) ? Code::success : Code::timeout;
  });
}

aigpuResult aigpuNativeQueueSignal(aigpuNativeQueue queue, aigpuNativeTimeline timeline,
                                   uint64_t value, size_t count,
                                   const aigpuNativeEvent* waits, aigpuNativeEvent* event) {
  return create<native::Event>(event, [&] {
    return get<native::Queue>(queue)->signal(*get<native::Timeline>(timeline), value,
                                              dependencies(count, waits));
  });
}
