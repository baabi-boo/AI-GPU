// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::native {

namespace impl {

BufferState::~BufferState() {
  if (handle) {
    vx_buffer_release(handle);
  }
}

void validate(const DeviceState& device, const Region& region) {
  require(Access::state(region.envelope())->device.get() == &device,
          Code::wrong_context, "region belongs to a different device");
}

void validate_copy(const DeviceState& device, const Region& destination, const Region& source) {
  validate(device, destination);
  validate(device, source);
  const auto dst = destination.extent();
  const auto src = source.extent();
  require(dst.width == src.width && dst.rows == src.rows && dst.slices == src.slices,
          Code::invalid_argument, "native copy extents differ");
  require(!destination.envelope().overlaps(source.envelope()),
          Code::invalid_argument, "native copy envelopes overlap");
}

void validate_pattern(const DeviceState& device, const Buffer& destination,
                      const void* pattern, std::size_t bytes) {
  require(Access::state(destination)->device.get() == &device,
          Code::wrong_context, "fill belongs to a different device");
  require(pattern != nullptr && bytes > 0 && destination.size() % bytes == 0,
          Code::invalid_argument, "fill requires whole nonempty patterns");
  // The Vortex queue emits bounded chunks of whole patterns. At least one
  // pattern must fit or the low-level chunk loop cannot make progress.
  require(bytes <= 64 * 1024, Code::out_of_range, "pattern exceeds the native fill chunk");
}

} // namespace impl

using impl::Access;
using impl::checked_add;
using impl::checked_multiply;
using impl::require;

Buffer Device::allocate(std::size_t bytes, Placement placement) const {
  const auto& device = Access::state(*this);
  require(bytes > 0, Code::invalid_argument, "empty native allocation");
  require(bytes <= device->caps.global_bytes && bytes <= UINT64_MAX - UINT32_MAX,
          Code::out_of_range, "allocation exceeds the native address space");
  std::uint32_t flags = VX_MEM_READ_WRITE;
  switch (placement) {
  case Placement::regular:
    break;
  case Placement::physical:
    flags |= VX_MEM_PHYS;
    break;
  default:
    detail::fail(Code::invalid_argument, "unknown native placement");
  }

  auto state = std::make_shared<impl::BufferState>();
  state->device = device;
  state->placement = placement;
  impl::Lock lock(*device);
  impl::check(vx_buffer_create(device->handle, bytes, flags, &state->handle), "vx_buffer_create");
  impl::check(vx_buffer_address(state->handle, &state->address), "vx_buffer_address");
  require(bytes <= UINT64_MAX - state->address, Code::backend_error, "invalid native buffer range");
  return Access::buffer(std::move(state), bytes);
}

Buffer::Buffer(std::shared_ptr<impl::BufferState> state, std::size_t offset, std::size_t size)
    : state_(std::move(state))
    , offset_(offset)
    , size_(size) {}

vx_buffer_h Buffer::handle() const {
  return Access::state(*this)->handle;
}

Device Buffer::device() const {
  return Access::device(Access::state(*this)->device);
}

std::uint64_t Buffer::address() const {
  return Access::state(*this)->address + offset_;
}

Placement Buffer::placement() const {
  return Access::state(*this)->placement;
}

std::size_t Buffer::size() const noexcept {
  return state_ ? size_ : 0;
}

std::size_t Buffer::offset() const noexcept {
  return state_ ? offset_ : 0;
}

bool Buffer::contains(const Buffer& other) const noexcept {
  return state_ && state_ == other.state_ && offset_ <= other.offset_
      && other.offset_ + other.size_ <= offset_ + size_;
}

bool Buffer::overlaps(const Buffer& other) const noexcept {
  return state_ && state_ == other.state_ && offset_ < other.offset_ + other.size_
      && other.offset_ < offset_ + size_;
}

Buffer Buffer::slice(std::size_t offset, std::size_t bytes) const {
  Access::state(*this);
  impl::check_range(size_, offset, bytes);
  auto view = *this;
  view.offset_ += offset;
  view.size_ = bytes;
  return view;
}

Region::Region(Buffer buffer)
    : Region(buffer, {buffer.size()}) {}

Region::Region(Buffer buffer, Extent extent, Pitches pitches)
    : extent_(extent)
    , pitches_(pitches) {
  Access::state(buffer);
  const auto width = extent.width;
  const auto rows = extent.rows;
  const auto slices = extent.slices;
  require(width != 0 && rows != 0 && slices != 0, Code::invalid_argument, "empty native region");
  if (pitches_.row == 0) {
    pitches_.row = width;
  }
  require(pitches_.row >= width, Code::invalid_argument, "native row pitch too small");
  const auto plane = checked_multiply(pitches_.row, rows);
  if (pitches_.slice == 0) {
    pitches_.slice = plane;
  }
  require(pitches_.slice >= plane, Code::invalid_argument, "native slice pitch too small");

  const auto last_slice = checked_multiply(pitches_.slice, slices - 1);
  const auto last_row = checked_multiply(pitches_.row, rows - 1);
  const auto span = checked_add(checked_add(last_slice, last_row), width);
  envelope_ = buffer.slice(0, span);
  bytes_ = checked_multiply(checked_multiply(width, rows), slices);
}

const Buffer& Region::envelope() const noexcept {
  return envelope_;
}

Extent Region::extent() const noexcept {
  return extent_;
}

Pitches Region::pitches() const noexcept {
  return pitches_;
}

std::size_t Region::bytes() const noexcept {
  return bytes_;
}

bool Region::contiguous() const noexcept {
  return bytes_ == envelope_.size();
}

} // namespace aigpu::b2::native
