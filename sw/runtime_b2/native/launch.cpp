// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

#include <cstring>

namespace aigpu::b2::native {

namespace impl {

namespace {

void dimensions(std::uint32_t* out, Dimensions shape) {
  out[0] = shape.x;
  out[1] = shape.y;
  out[2] = shape.z;
}

} // namespace

LaunchData::LaunchData(Kernel kernel, Geometry geometry, Params params)
    : kernel(std::move(kernel))
    , geometry(geometry)
    , params(std::move(params))
    , resources(occupancy(this->kernel.module().device().capabilities(), geometry)) {
  const auto& device = Access::state(this->kernel)->device;
  for (const auto& binding : this->params.bindings()) {
    same_device(device, Access::state(binding.buffer)->device);
  }
  // Empty parameters activate legacy DCR reuse in the C API. Prevent a
  // moved-from argument block from inheriting the previous launch's address.
  require(!this->params.bytes().empty(), Code::invalid_argument, "empty native parameters");
  info.struct_size = sizeof(info);
  info.kernel = this->kernel.handle();
  info.args_host = this->params.bytes().data();
  info.args_size = this->params.bytes().size();
  info.ndim = resources.dimensions;
  dimensions(info.grid_dim, geometry.grid);
  dimensions(info.block_dim, geometry.block);
  dimensions(info.cluster_dim, geometry.cluster);
  info.lmem_size = geometry.local_bytes;
}

void validate(const DeviceState& device, const Launch& launch) {
  require(Access::state(launch.kernel())->device.get() == &device, Code::wrong_context,
          "launch belongs to a different native device");
}

void validate(const DeviceState& device, const Batch& batch) {
  require(!batch.launches().empty(), Code::invalid_argument, "empty native batch");
  for (const auto& launch : batch.launches()) {
    validate(device, launch);
  }
}

} // namespace impl

using impl::Access;
using impl::require;

Params::Params(std::size_t bytes) {
  require(bytes != 0, Code::invalid_argument, "empty native parameters");
  require(bytes <= UINT32_MAX, Code::out_of_range, "native parameter block exceeds 32 bits");
  bytes_.resize(bytes);
}

Params::Params(const void* initial, std::size_t bytes)
    : Params(bytes) {
  write(0, initial, bytes);
}

void Params::check_write(std::size_t offset, std::size_t bytes) const {
  impl::check_range(bytes_.size(), offset, bytes);
  for (const auto address : addresses_) {
    require(offset + bytes <= address || address + sizeof(std::uint64_t) <= offset,
            Code::invalid_argument, "native parameter overlaps bound address");
  }
}

Params& Params::write(std::size_t offset, const void* source, std::size_t bytes) {
  require(source != nullptr, Code::invalid_argument, "missing native parameter bytes");
  check_write(offset, bytes);
  std::memmove(bytes_.data() + offset, source, bytes);
  return *this;
}

Params& Params::bind(std::size_t offset, Buffer buffer, Mode mode) {
  require(offset % 8 == 0, Code::invalid_argument, "unaligned device pointer field");
  check_write(offset, sizeof(std::uint64_t));
  const auto address = buffer.address();
  addresses_.push_back(offset);
  try {
    retain(std::move(buffer), mode);
  } catch (...) {
    addresses_.pop_back();
    throw;
  }
  for (std::size_t i = 0; i < sizeof(address); ++i) {
    bytes_[offset + i] = static_cast<std::uint8_t>(address >> (8 * i));
  }
  return *this;
}

Params& Params::retain(Buffer buffer, Mode mode) {
  Access::state(buffer);
  require(mode == Mode::read || mode == Mode::write || mode == Mode::read_write,
          Code::invalid_argument, "unknown native buffer mode");
  bindings_.push_back({std::move(buffer), mode});
  return *this;
}

const std::vector<std::uint8_t>& Params::bytes() const noexcept {
  return bytes_;
}

const std::vector<Binding>& Params::bindings() const noexcept {
  return bindings_;
}

Launch::Launch(Kernel kernel, Geometry geometry, Params params)
    : data_(std::make_shared<impl::LaunchData>(std::move(kernel), geometry, std::move(params))) {}

Kernel Launch::kernel() const {
  return Access::state(*this)->kernel;
}

Geometry Launch::geometry() const {
  return Access::state(*this)->geometry;
}

Occupancy Launch::occupancy() const {
  return Access::state(*this)->resources;
}

const Params& Launch::params() const & {
  return Access::state(*this)->params;
}

Params Launch::params() && {
  return Access::state(*this)->params;
}

Batch::Batch(std::vector<Launch> launches)
    : launches_(std::move(launches)) {
  require(!launches_.empty(), Code::invalid_argument, "empty native batch");
  require(launches_.size() <= max_launches, Code::out_of_range, "native batch exceeds ring budget");
  const auto& device = Access::state(launches_[0].kernel())->device;
  impl::validate(*device, *this);
  for (const auto& launch : launches_) {
    argument_bytes_ = impl::checked_add(argument_bytes_, launch.params().bytes().size());
  }
}

const std::vector<Launch>& Batch::launches() const noexcept {
  return launches_;
}

std::size_t Batch::argument_bytes() const noexcept {
  return argument_bytes_;
}

} // namespace aigpu::b2::native
