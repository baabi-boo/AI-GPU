// SPDX-License-Identifier: Apache-2.0
#include "admission.hpp"

#include <cstring>

namespace aigpu::b2::native {
namespace {

using impl::Access;
using impl::Admission;
using impl::require;

struct Staging {
  explicit Staging(const Region& region)
      : buffer(region.envelope())
      , bytes(std::make_shared<std::vector<std::uint8_t>>(region.bytes())) {}

  Buffer buffer;
  std::shared_ptr<std::vector<std::uint8_t>> bytes;
};

vx_rect_info_t rectangle(const Region& device, const Region* second = nullptr) {
  vx_rect_info_t info{};
  info.struct_size = sizeof(info);
  info.region[0] = device.extent().width;
  info.region[1] = device.extent().rows;
  info.region[2] = device.extent().slices;
  info.buffer_origin[0] = device.envelope().offset();
  info.buffer_row_pitch = device.pitches().row;
  info.buffer_slice_pitch = device.pitches().slice;
  if (second) {
    info.host_origin[0] = second->envelope().offset();
    info.host_row_pitch = second->pitches().row;
    info.host_slice_pitch = second->pitches().slice;
  }
  return info;
}

} // namespace

Event Queue::write(const Region& destination, const void* source, std::size_t bytes,
                   const WaitList& after) const {
  auto& queue = *Access::state(*this);
  impl::validate(*queue.device, destination);
  require(source != nullptr && bytes == destination.bytes(),
          Code::invalid_argument, "native upload size mismatch");
  Admission admission(queue, after, bytes);
  auto staging = std::make_shared<Staging>(destination);
  std::memcpy(staging->bytes->data(), source, bytes);
  const auto& buffer = staging->buffer;
  const auto* data = staging->bytes->data();
  auto event = admission.enqueue("native upload", staging,
                                 [&](auto q, auto count, auto waits, auto out) {
    if (destination.contiguous()) {
      return vx_enqueue_write(q, buffer.handle(), buffer.offset(), data, bytes, count, waits, out);
    }
    const auto rect = rectangle(destination);
    return vx_enqueue_write_rect(q, buffer.handle(), data, &rect, count, waits, out);
  });
  impl::accumulate(queue.stats.host_to_device, bytes);
  return event;
}

Download Queue::read(const Region& source, const WaitList& after) const {
  auto& queue = *Access::state(*this);
  impl::validate(*queue.device, source);
  Admission admission(queue, after, source.bytes());
  auto staging = std::make_shared<Staging>(source);
  const auto& buffer = staging->buffer;
  auto* data = staging->bytes->data();
  auto event = admission.enqueue("native download", staging,
                                 [&](auto q, auto count, auto waits, auto out) {
    if (source.contiguous()) {
      return vx_enqueue_read(q, data, buffer.handle(), buffer.offset(),
                             source.bytes(), count, waits, out);
    }
    const auto rect = rectangle(source);
    return vx_enqueue_read_rect(q, data, buffer.handle(), &rect, count, waits, out);
  });
  impl::accumulate(queue.stats.device_to_host, source.bytes());
  return Access::download(std::move(event), staging->bytes);
}

Event Queue::copy(const Region& destination, const Region& source, const WaitList& after) const {
  auto& queue = *Access::state(*this);
  impl::validate_copy(*queue.device, destination, source);
  Admission admission(queue, after, 0);
  const auto& dst = destination.envelope();
  const auto& src = source.envelope();
  auto retained = std::make_shared<std::pair<Buffer, Buffer>>(dst, src);
  auto event = admission.enqueue("native device copy", std::move(retained),
                                 [&](auto q, auto count, auto waits, auto out) {
    if (destination.contiguous() && source.contiguous()) {
      return vx_enqueue_copy(q, dst.handle(), dst.offset(), src.handle(), src.offset(),
                             source.bytes(), count, waits, out);
    }
    const auto rect = rectangle(destination, &source);
    return vx_enqueue_copy_rect(q, dst.handle(), src.handle(), &rect, count, waits, out);
  });
  impl::accumulate(queue.stats.device_to_device, source.bytes());
  return event;
}

Event Queue::fill(const Buffer& destination, const void* pattern, std::size_t bytes,
                  const WaitList& after) const {
  auto& queue = *Access::state(*this);
  impl::validate_pattern(*queue.device, destination, pattern, bytes);
  Admission admission(queue, after, bytes);
  auto event = admission.enqueue("vx_enqueue_fill_buffer", std::make_shared<Buffer>(destination),
                                 [&](auto q, auto count, auto waits, auto out) {
    return vx_enqueue_fill_buffer(q, destination.handle(), destination.offset(), destination.size(),
                                  pattern, bytes, count, waits, out);
  });
  impl::accumulate(queue.stats.filled, destination.size());
  return event;
}

Event Queue::fill(const Buffer& destination, std::uint8_t byte, const WaitList& after) const {
  return fill(destination, &byte, 1, after);
}

} // namespace aigpu::b2::native
