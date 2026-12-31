// SPDX-License-Identifier: Apache-2.0
#include "resident_io.hpp"

#include "repack.hpp"
#include "../aigpu_quant/device.hpp"

#include <utility>

namespace aigpu::blas::wmma {

struct Resident::Data {
  vx_device_h device{};
  PanelMap map;
  detail::Allocation memory;
  PackedBuffers buffers;

  Outcome allocate(Context context, PanelInfo info) {
    device = context.device;
    Status status = PanelMap::compute(info, map);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    size_t bytes;
    status = map.bytes(bytes);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Outcome outcome = memory.allocate(context, bytes);
    if (!outcome.success()) {
      return outcome;
    }
    status = PackedBuffers::bind(map, memory.buffer(), buffers);
    return status == Status::ok ? Outcome{} : Outcome{status, Stage::address};
  }
};

Resident::Resident() = default;
Resident::Resident(Resident&&) noexcept = default;
Resident& Resident::operator=(Resident&&) noexcept = default;
Resident::~Resident() = default;

bool Resident::valid() const {
  return data_ && data_->device && !data_->buffers.values.absent();
}

vx_device_h Resident::device() const {
  return data_ ? data_->device : nullptr;
}

PanelInfo Resident::info() const {
  return data_ ? data_->map.info : PanelInfo{};
}

PackedBuffers Resident::buffers() const {
  return data_ ? data_->buffers : PackedBuffers{};
}

Outcome Resident::upload(Context context, const Panel& source, Resident& result) {
  PanelInfo info;
  Status status = source.describe(info);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Outcome outcome = detail::capabilities(context);
  if (!outcome.success()) {
    return outcome;
  }
  auto data = std::make_unique<Data>();
  outcome = data->allocate(context, info);
  if (!outcome.success()) {
    return outcome;
  }
  size_t offset = 0;
  for (const Words* plane : {&source.values(), &source.scales(), &source.selectors()}) {
    size_t bytes = plane->size() * sizeof(uint32_t);
    outcome = data->memory.write(context, offset, plane->data(), bytes, Stage::upload);
    if (!outcome.success()) {
      return outcome;
    }
    offset += bytes;
  }
  result.data_ = std::move(data);
  return {};
}

Outcome Resident::repack(Context context, PanelInfo info, Buffer data, Buffer scales,
                         uint32_t max_blocks, Resident& result, Pruning* statistics) {
  Outcome outcome = detail::capabilities(context);
  if (!outcome.success()) {
    return outcome;
  }
  PanelMap map;
  Status status = PanelMap::compute(info, map);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  uint32_t blocks;
  size_t bytes;
  status = detail::grid(map.sections(), max_blocks, blocks, bytes);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  detail::Entry entry;
  outcome = entry.resolve(context, "aigpu_prepare_panel");
  if (!outcome.success()) {
    return outcome;
  }
  detail::Allocation reports;
  outcome = reports.allocate(context, bytes);
  if (!outcome.success()) {
    return outcome;
  }
  detail::Allocation metrics;
  if (statistics) {
    size_t required = blocks * warp_size * sizeof(Pruning);
    outcome = metrics.allocate(context, required);
    if (!outcome.success()) {
      return outcome;
    }
  }
  auto prepared = std::make_unique<Data>();
  outcome = prepared->allocate(context, info);
  if (!outcome.success()) {
    return outcome;
  }
  Repack args{{reports.buffer(), blocks, warp_size}, info, data, scales,
              prepared->buffers, metrics.buffer()};
  quant::Capacity capacity;
  status = args.check(map, capacity);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  outcome = entry.run(context, args, reports, Stage::repack);
  if (!outcome.success()) {
    return outcome;
  }
  if (statistics) {
    std::vector<Pruning> readback(args.dispatch.workers());
    outcome = metrics.read(context, 0, readback.data(), readback.size() * sizeof(Pruning),
                           Stage::read_statistics);
    if (!outcome.success()) {
      return outcome;
    }
    status = args.summarize({readback.data(), readback.size()}, *statistics);
    if (status != Status::ok) {
      return {status, Stage::read_statistics};
    }
  }
  result.data_ = std::move(prepared);
  return {};
}

Outcome Resident::quantize(Context context, Side side, kernels::Matrix<const float> input,
                           quant::Specification spec, Policy policy, uint32_t max_blocks,
                           Resident& result, Pruning* statistics) {
  Status status = input.check();
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  auto order = side == Side::left ? kernels::Layout::row_major : kernels::Layout::column_major;
  quant::Shape shape{input.rows, input.cols, order, spec};
  PanelInfo info;
  status = PanelInfo::describe(side, shape, policy, info);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  quant::Capacity capacity;
  status = quant::storage_for(shape, capacity);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  uint32_t blocks;
  size_t report_bytes;
  status = detail::grid(info.lines, max_blocks, blocks, report_bytes);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Outcome outcome = detail::capabilities(context);
  if (!outcome.success()) {
    return outcome;
  }
  detail::Entry entry;
  outcome = entry.resolve(context, "aigpu_quantize");
  if (!outcome.success()) {
    return outcome;
  }
  // Copy logical values only so an arbitrary host pitch works without
  // exposing uninitialized padding to the device.
  std::vector<float> contiguous(input.rows * input.cols);
  for (size_t row = 0; row < input.rows; ++row) {
    for (size_t col = 0; col < input.cols; ++col) {
      contiguous[row * input.cols + col] = input(row, col);
    }
  }
  detail::Allocation dense;
  outcome = dense.allocate(context, contiguous.size() * sizeof(float));
  if (!outcome.success()) {
    return outcome;
  }
  outcome = dense.write(context, 0, contiguous.data(), dense.buffer().bytes, Stage::upload);
  if (!outcome.success()) {
    return outcome;
  }
  detail::Allocation reports;
  outcome = reports.allocate(context, report_bytes);
  if (!outcome.success()) {
    return outcome;
  }
  detail::Allocation data;
  outcome = data.allocate(context, capacity.data_bytes);
  if (!outcome.success()) {
    return outcome;
  }
  detail::Allocation scales;
  if (capacity.scale_bytes) {
    outcome = scales.allocate(context, capacity.scale_bytes);
    if (!outcome.success()) {
      return outcome;
    }
  }
  quant::Conversion args{{reports.buffer(), blocks, warp_size}, dense.buffer(),
                         data.buffer(), scales.buffer(), static_cast<uint32_t>(input.rows),
                         static_cast<uint32_t>(input.cols), static_cast<uint32_t>(input.cols),
                         spec.tensor_scale, kernels::Layout::row_major, order, spec.format, spec.scaling};
  status = args.check();
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  outcome = entry.run(context, args, reports, Stage::quantize);
  if (!outcome.success()) {
    return outcome;
  }
  return repack(context, info, data.buffer(), scales.buffer(), max_blocks, result, statistics);
}

Status product(const Resident& left, const Resident& right, Destination output,
               Tiling tiling, Group& result) {
  if (!left.valid() || !right.valid() || left.device() != right.device()) {
    return Status::invalid_argument;
  }
  Group group;
  float scale;
  Status status = combine(left.info(), right.info(), group.problem, scale);
  if (status != Status::ok) {
    return status;
  }
  if (output.tensor_scale != 1 && output.tensor_scale != scale) {
    return Status::invalid_argument;
  }
  PackedBuffers a = left.buffers();
  PackedBuffers b = right.buffers();
  group.inputs = {a.values, b.values, a.scales, b.scales, a.selectors};
  group.output = output;
  group.output.tensor_scale = scale;
  group.tiling = tiling;
  Geometry geometry;
  Work work;
  status = group.check(geometry, work);
  if (status == Status::ok) {
    result = group;
  }
  return status;
}

struct Prepared::Data {
  vx_device_h device{};
  vx_module_h module{};
  detail::Entry kernel;
  detail::Allocation table;
  detail::Allocation reports;
  detail::Allocation scratch;
  Resources resources;
  Launches launches;
};

Prepared::Prepared() = default;
Prepared::Prepared(Prepared&&) noexcept = default;
Prepared& Prepared::operator=(Prepared&&) noexcept = default;
Prepared::~Prepared() = default;

Outcome Prepared::prepare(Context context, const Plan& plan, uint32_t max_blocks,
                          Prepared& result) {
  Outcome outcome = detail::capabilities(context);
  if (!outcome.success()) {
    return outcome;
  }
  auto data = std::make_unique<Data>();
  data->device = context.device;
  data->module = context.module;
  Resources& memory = data->resources;
  Status status = plan.resources(max_blocks, memory);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  outcome = data->kernel.resolve(context, "aigpu_grouped_gemm");
  if (!outcome.success()) {
    return outcome;
  }
  outcome = data->table.allocate(context, memory.table_bytes);
  if (!outcome.success()) {
    return outcome;
  }
  outcome = data->reports.allocate(context, memory.report_bytes);
  if (!outcome.success()) {
    return outcome;
  }
  if (memory.scratch_bytes) {
    outcome = data->scratch.allocate(context, memory.scratch_bytes);
    if (!outcome.success()) {
      return outcome;
    }
  }
  status = plan.bind(max_blocks, data->table.buffer(), data->scratch.buffer(),
                     data->reports.buffer(), data->launches);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  outcome = data->table.write(context, 0, plan.table().data, memory.table_bytes, Stage::upload);
  if (!outcome.success()) {
    return outcome;
  }
  result.data_ = std::move(data);
  return {};
}

Outcome Prepared::execute(Context context) {
  if (!data_ || !context.queue || data_->device != context.device || data_->module != context.module) {
    return {Status::invalid_argument, Stage::validate};
  }
  Outcome outcome = data_->kernel.run(context, data_->launches.multiply, data_->reports, Stage::multiply);
  if (!outcome.success() || !data_->launches.needs_reduce()) {
    return outcome;
  }
  return data_->kernel.run(context, data_->launches.reduce, data_->reports, Stage::reduce);
}

Resources Prepared::resources() const {
  return data_ ? data_->resources : Resources{};
}

} // namespace aigpu::blas::wmma
