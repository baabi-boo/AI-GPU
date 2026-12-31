// SPDX-License-Identifier: Apache-2.0
#include "arena.hpp"
#include "resident_io.hpp"

#include <algorithm>
#include <utility>
#include <vector>

namespace aigpu::blas::device {
namespace {

struct Slot {
  quant::Shape shape;
  quant::Capacity capacity;
  size_t start = 0;
  size_t bytes = 0;
};

Status describe(Span<const quant::Shape> shapes, std::vector<Slot>* slots, size_t& total) {
  if (shapes.empty()) {
    return Status::invalid_shape;
  }
  Status status = shapes.check(shapes.size);
  if (status != Status::ok) {
    return status;
  }
  size_t offset = 0;
  for (size_t i = 0; i < shapes.size; ++i) {
    Slot slot;
    slot.shape = shapes[i];
    if (slot.shape.rows > UINT32_MAX || slot.shape.cols > UINT32_MAX) {
      return Status::overflow;
    }
    status = quant::storage_for(slot.shape, slot.capacity);
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::checked_align(offset, 64, slot.start)
        || !kernels::checked_add(slot.capacity.data_bytes, slot.capacity.scale_bytes, slot.bytes)
        || !kernels::checked_add(slot.start, slot.bytes, offset) || offset > PTRDIFF_MAX) {
      return Status::overflow;
    }
    if (slots) {
      slots->push_back(slot);
    }
  }
  total = offset;
  return Status::ok;
}

bool same(quant::Shape expected, quant::Shape supplied) {
  return expected.rows == supplied.rows && expected.cols == supplied.cols
      && expected.layout == supplied.layout && expected.spec.format == supplied.spec.format
      && expected.spec.scaling == supplied.spec.scaling
      && expected.spec.tensor_scale == supplied.spec.tensor_scale;
}

struct Staging {
  std::vector<uint8_t> bytes;
  quant::Reader checked;

  quant::Output planes(const Slot& slot) {
    return {slot.shape, {bytes.data(), slot.capacity.data_bytes},
            {bytes.data() + slot.capacity.data_bytes, slot.capacity.scale_bytes}};
  }
};

Outcome failed(Status status, size_t index, Stage stage = Stage::validate) {
  uint32_t slot = index < UINT32_MAX ? static_cast<uint32_t>(index) : UINT32_MAX;
  return {status, stage, VX_SUCCESS, slot};
}

} // namespace

struct Arena::Storage {
  std::vector<Slot> slots;
  vx_device_h device = nullptr;
  wmma::detail::Allocation memory;

  bool valid(Context context, size_t index) const {
    return context.device == device && context.queue && index < slots.size();
  }

  Outcome read(Context context, size_t index, Staging& staged) const {
    const Slot& slot = slots[index];
    staged.bytes.resize(slot.bytes);
    Outcome outcome = memory.read(context, slot.start, staged.bytes.data(), slot.bytes,
                                  Stage::read_results);
    if (!outcome.success()) {
      return outcome;
    }
    Status status = quant::Reader::open(staged.planes(slot).read_only(), staged.checked);
    return status == Status::ok ? Outcome{} : failed(status, index, Stage::read_results);
  }
};

Arena::Arena() = default;
Arena::Arena(Arena&&) noexcept = default;
Arena& Arena::operator=(Arena&&) noexcept = default;
Arena::~Arena() = default;

Status Arena::required(Span<const quant::Shape> shapes, size_t& bytes) {
  return describe(shapes, nullptr, bytes);
}

Outcome Arena::allocate(Context context, Span<const quant::Shape> shapes, Arena& output) {
  if (!context.device) {
    return {Status::invalid_argument, Stage::validate};
  }
  auto storage = std::make_unique<Storage>();
  size_t bytes;
  Status status = describe(shapes, &storage->slots, bytes);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Outcome outcome = storage->memory.allocate(context, bytes);
  if (!outcome.success()) {
    return outcome;
  }
  storage->device = context.device;
  output.data_ = std::move(storage);
  return {};
}

size_t Arena::size() const {
  return data_ ? data_->slots.size() : 0;
}

size_t Arena::bytes() const {
  return data_ ? static_cast<size_t>(data_->memory.buffer().bytes) : 0;
}

vx_device_h Arena::device() const {
  return data_ ? data_->device : nullptr;
}

Status Arena::shape(size_t index, quant::Shape& output) const {
  if (index >= size()) {
    return Status::invalid_argument;
  }
  output = data_->slots[index].shape;
  return Status::ok;
}

Status Arena::view(size_t index, Tensor& output, Access access) const {
  if (index >= size()) {
    return Status::invalid_argument;
  }
  const auto& slot = data_->slots[index];
  Buffer allocation = data_->memory.buffer();
  Buffer values;
  Buffer scales;
  Status status = allocation.subrange(slot.start, slot.capacity.data_bytes, values);
  if (status != Status::ok) {
    return status;
  }
  if (slot.capacity.scale_bytes) {
    status = allocation.subrange(slot.start + slot.capacity.data_bytes,
                                 slot.capacity.scale_bytes, scales);
    if (status != Status::ok) {
      return status;
    }
  }
  return Tensor::bind(slot.shape, values, scales, access, output);
}

Outcome Arena::upload(Context context, size_t index, quant::Input source) {
  if (!data_ || !data_->valid(context, index)) {
    return failed(Status::invalid_argument, index);
  }
  const auto& slot = data_->slots[index];
  if (!same(slot.shape, source.shape)) {
    return failed(Status::invalid_shape, index);
  }
  quant::Reader reader;
  Status status = quant::Reader::open(source, reader);
  if (status != Status::ok) {
    return failed(status, index);
  }
  std::vector<uint8_t> bytes(slot.bytes);
  std::copy_n(source.data.data, slot.capacity.data_bytes, bytes.data());
  if (slot.capacity.scale_bytes) {
    std::copy_n(source.scales.data, slot.capacity.scale_bytes,
                bytes.data() + slot.capacity.data_bytes);
  }
  return data_->memory.write(context, slot.start, bytes.data(), bytes.size(), Stage::upload);
}

Outcome Arena::encode(Context context, size_t index, Matrix<const float> source,
                      quant::Statistics* statistics) {
  if (!data_ || !data_->valid(context, index)) {
    return failed(Status::invalid_argument, index);
  }
  const Slot& slot = data_->slots[index];
  Status status = source.check();
  if (status != Status::ok) {
    return failed(status, index);
  }
  if (source.rows != slot.shape.rows || source.cols != slot.shape.cols) {
    return failed(Status::invalid_shape, index);
  }
  Staging staged;
  staged.bytes.resize(slot.bytes);
  auto conversion = quant::quantize(source, staged.planes(slot));
  if (conversion.status != Status::ok) {
    return failed(conversion.status, index, Stage::quantize);
  }
  Outcome outcome = data_->memory.write(context, slot.start, staged.bytes.data(),
                                        slot.bytes, Stage::upload);
  if (outcome.success() && statistics) {
    *statistics = conversion.statistics;
  }
  return outcome;
}

Outcome Arena::download(Context context, size_t index, quant::Output destination) const {
  if (!data_ || !data_->valid(context, index)) {
    return failed(Status::invalid_argument, index);
  }
  const auto& slot = data_->slots[index];
  if (!same(slot.shape, destination.shape)) {
    return failed(Status::invalid_shape, index);
  }
  quant::Capacity required;
  Status status = destination.check_storage(required);
  if (status != Status::ok) {
    return failed(status, index);
  }
  Staging staged;
  Outcome outcome = data_->read(context, index, staged);
  if (!outcome.success()) {
    return outcome;
  }
  std::copy_n(staged.bytes.data(), required.data_bytes, destination.data.data);
  if (required.scale_bytes) {
    std::copy_n(staged.bytes.data() + required.data_bytes, required.scale_bytes,
                destination.scales.data);
  }
  return {};
}

Outcome Arena::decode(Context context, size_t index, Matrix<float> destination) const {
  Readback request{index, destination};
  return publish(context, {&request, 1});
}

Outcome Arena::publish(Context context, Span<const Readback> requests) const {
  if (!data_ || requests.empty()) {
    return {Status::invalid_argument, Stage::validate};
  }
  Status status = requests.check(requests.size);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  kernels::Region descriptors = requests.region(requests.size);
  for (size_t i = 0; i < requests.size; ++i) {
    const auto& request = requests[i];
    if (!data_->valid(context, request.index)) {
      return failed(Status::invalid_argument, request.index);
    }
    const auto& slot = data_->slots[request.index];
    const auto& matrix = request.destination;
    status = matrix.check();
    if (status != Status::ok) {
      return failed(status, request.index);
    }
    if (slot.shape.rows != matrix.rows || slot.shape.cols != matrix.cols) {
      return failed(Status::invalid_shape, request.index);
    }
    if (matrix.region().overlaps(descriptors)) {
      return failed(Status::overlap, request.index);
    }
    for (size_t j = 0; j < i; ++j) {
      if (matrix.region().overlaps(requests[j].destination.region())) {
        return failed(Status::overlap, request.index);
      }
    }
  }
  std::vector<Staging> staged(requests.size);
  for (size_t i = 0; i < requests.size; ++i) {
    Outcome outcome = data_->read(context, requests[i].index, staged[i]);
    if (!outcome.success()) {
      return outcome;
    }
  }
  for (size_t i = 0; i < requests.size; ++i) {
    status = staged[i].checked.unpack(requests[i].destination);
    if (status != Status::ok) {
      return failed(status, requests[i].index, Stage::publish);
    }
  }
  return {};
}

} // namespace aigpu::blas::device
