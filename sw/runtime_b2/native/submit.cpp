// SPDX-License-Identifier: Apache-2.0
#include "admission.hpp"

namespace aigpu::b2::native {
namespace impl {

Admission::Admission(QueueState& queue, const WaitList& after, std::size_t staging,
                     bool launch)
    : queue_(queue)
    , lock_(*queue.device)
    , staging_(staging)
    , launch_(launch) {
  queue.collect();
  require(queue.device->sequence < UINT64_MAX, Code::out_of_range, "native event id exhausted");
  require(queue.stats.in_flight < queue.options.capacity, Code::queue_full, "native queue is full");
  require(staging <= queue.options.staging_bytes - queue.stats.staging_bytes,
          Code::queue_full, "native staging budget exceeded");
  require(after.size() < UINT32_MAX, Code::out_of_range, "native wait list too long");
  waits_.reserve(after.size() + 1);
  vx_event_h predecessor = nullptr;
  if (launch) {
    // Queues have separate worker locks. Serialize launches until retirement
    // so the KMU and console buffers cannot be programmed concurrently.
    if (auto prior = queue.device->last_launch.lock()) {
      std::uint64_t value = 0;
      check(vx_event_get_value(prior->handle, &value), "vx_event_get_value");
      if (value == 0) {
        // Vortex stops waiting on the first failed dependency. Keep this
        // predecessor first so a failed user wait cannot cut the chain.
        // Pending owns the event until the device lock is released.
        predecessor = prior->handle;
        waits_.push_back(predecessor);
      }
    }
  }
  for (const auto& dependency : after) {
    same_device(queue.device, Access::state(dependency)->device);
    const auto handle = dependency.handle();
    if (handle != predecessor) {
      waits_.push_back(handle);
    }
  }
}

} // namespace impl

using impl::Access;
using impl::Admission;

Event Queue::barrier(const WaitList& after) const {
  auto& queue = *Access::state(*this);
  Admission admission(queue, after, 0);
  return admission.enqueue("vx_enqueue_barrier", {},
                           [](auto q, auto count, auto waits, auto out) {
    return vx_enqueue_barrier(q, count, waits, out);
  });
}

Event Queue::signal(const Timeline& timeline, std::uint64_t value, const WaitList& after) const {
  auto& queue = *Access::state(*this);
  impl::same_device(queue.device, Access::state(timeline)->device);
  Admission admission(queue, after, 0);
  return admission.enqueue("vx_enqueue_signal", Access::state(timeline),
                           [&](auto q, auto count, auto waits, auto out) {
    return vx_enqueue_signal(q, timeline.handle(), value, count, waits, out);
  });
}

Event Queue::launch(const Launch& dispatch, const WaitList& after) const {
  auto& queue = *Access::state(*this);
  impl::validate(*queue.device, dispatch);
  const auto& data = Access::state(dispatch);
  Admission admission(queue, after, data->info.args_size, true);
  auto event = admission.enqueue("vx_enqueue_launch", data,
                                 [&](auto q, auto count, auto waits, auto out) {
    return vx_enqueue_launch(q, &data->info, count, waits, out);
  });
  impl::accumulate(queue.stats.launches, 1);
  return event;
}

Event Queue::batch(const Batch& batch, const WaitList& after) const {
  auto& queue = *Access::state(*this);
  impl::validate(*queue.device, batch);
  Admission admission(queue, after, batch.argument_bytes(), true);
  auto retained = std::make_shared<Batch>(batch);
  std::vector<vx_command_t> commands(batch.launches().size());
  for (std::size_t i = 0; i < commands.size(); ++i) {
    commands[i].type = VX_COMMAND_LAUNCH;
    commands[i].data.launch = &Access::state(batch.launches()[i])->info;
  }
  auto event = admission.enqueue("vx_enqueue_commands", std::move(retained),
                                 [&](auto q, auto count, auto waits, auto out) {
    return vx_enqueue_commands(q, commands.data(), static_cast<std::uint32_t>(commands.size()),
                               count, waits, out);
  });
  impl::accumulate(queue.stats.launches, commands.size());
  ++queue.stats.batches;
  return event;
}

} // namespace aigpu::b2::native
