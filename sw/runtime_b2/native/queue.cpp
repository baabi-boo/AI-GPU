// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::native {
namespace impl {

namespace {

vx_queue_priority_e native_priority(Priority priority) {
  switch (priority) {
  case Priority::high:
    return VX_QUEUE_PRIORITY_HIGH;
  case Priority::normal:
    return VX_QUEUE_PRIORITY_NORMAL;
  case Priority::low:
    return VX_QUEUE_PRIORITY_LOW;
  }
  detail::fail(Code::invalid_argument, "unknown native queue priority");
}

} // namespace

QueueState::QueueState(std::shared_ptr<DeviceState> device, QueueOptions options)
    : device(std::move(device))
    , options(options) {
  require(options.capacity && options.staging_bytes, Code::invalid_argument,
          "empty native queue budget");
  vx_queue_info_t info{};
  info.struct_size = sizeof(info);
  info.priority = native_priority(options.priority);
  info.flags = options.profiling ? VX_QUEUE_PROFILING_ENABLE : 0;
  Lock lock(*this->device);
  tail = this->device->tails.emplace(this->device->tails.end());
  const auto status = vx_queue_create(this->device->handle, &info, &handle);
  if (status != VX_SUCCESS) {
    this->device->tails.erase(tail);
    check(status, "vx_queue_create");
  }
}

QueueState::~QueueState() {
  std::lock_guard<std::recursive_mutex> lock(device->mutex);
  // No command can depend on a future submission. Waiting for the tail covers
  // all host buffers and kernel arguments, even if the raw queue was retained.
  if (!pending.empty()) {
    vx_event_wait_value(pending.back().event->handle, 1, VX_TIMEOUT_INFINITE);
  }
  vx_queue_release(handle);
  device->tails.erase(tail);
}

void QueueState::collect() {
  while (!pending.empty()) {
    const auto& front = pending.front();
    std::uint64_t value = 0;
    check(vx_event_get_value(front.event->handle, &value), "vx_event_get_value");
    if (value == 0) {
      break;
    }
    ++stats.retired;
    if (vx_event_wait_value(front.event->handle, 1, 0) != VX_SUCCESS) {
      ++stats.failed;
    }
    --stats.in_flight;
    stats.staging_bytes -= front.staging;
    pending.pop_front();
  }
  if (pending.empty()) {
    tail->event.reset();
  }
}

void QueueState::drain() {
  const auto status = vx_queue_finish(handle, VX_TIMEOUT_INFINITE);
  collect();
  check(status, "vx_queue_finish");
}

} // namespace impl

using impl::Access;
using impl::check;
using impl::require;

Queue Device::queue(const QueueOptions& options) const {
  auto device = Access::state(*this);
  impl::Lock lock(*device);
  auto queue = std::make_shared<impl::QueueState>(device, options);
  queue->tail->queue = queue;
  return Access::queue(std::move(queue));
}

std::size_t Device::collect() const {
  const auto& device = Access::state(*this);
  impl::Lock lock(*device);
  std::size_t total = 0;
  for (auto it = device->tails.begin(); it != device->tails.end();) {
    // Dropping a transient strong reference may remove its own list node.
    auto queue = it->queue.lock();
    ++it;
    if (queue) {
      const auto before = queue->pending.size();
      queue->collect();
      total += before - queue->pending.size();
    }
  }
  return total;
}

Queue::Queue(std::shared_ptr<impl::QueueState> state)
    : state_(std::move(state)) {}

vx_queue_h Queue::handle() const {
  return Access::state(*this)->handle;
}

Device Queue::device() const {
  return Access::device(Access::state(*this)->device);
}

QueueOptions Queue::options() const {
  return Access::state(*this)->options;
}

QueueStats Queue::stats() const {
  const auto& queue = Access::state(*this);
  impl::Lock lock(*queue->device);
  queue->collect();
  return queue->stats;
}

void Queue::flush() const {
  const auto& queue = Access::state(*this);
  impl::Lock lock(*queue->device);
  check(vx_queue_flush(queue->handle), "vx_queue_flush");
}

void Queue::finish() const {
  const auto& queue = Access::state(*this);
  impl::Lock lock(*queue->device);
  queue->drain();
}

void Queue::exclusive(const Client& client) const {
  require(static_cast<bool>(client), Code::invalid_argument, "empty native client");
  // Retain the queue by value. The callback may drop its last public handle.
  auto queue = Access::state(*this);
  auto& device = *queue->device;
  impl::Lock lock(device);
  for (const auto& tail : device.tails) {
    if (const auto event = tail.event.lock()) {
      check(vx_event_wait_value(event->handle, 1, VX_TIMEOUT_INFINITE), "exclusive queue drain");
    }
  }
  queue->drain();
  device.exclusive = true;
  try {
    client(device.handle, queue->handle);
  } catch (...) {
    device.exclusive = false;
    // Complete any work submitted by the client before propagating its error.
    vx_queue_finish(queue->handle, VX_TIMEOUT_INFINITE);
    throw;
  }
  device.exclusive = false;
  queue->drain();
}

} // namespace aigpu::b2::native
