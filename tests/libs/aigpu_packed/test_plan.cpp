// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/packed/binding.hpp"
#include "aigpu_blas/packed/launch.hpp"
#include "tensor_fixture.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <vector>

namespace {

using namespace tensor_fixture;
namespace mm = aigpu::blas::packed;
namespace op = aigpu::blas::operators;
using mm::mask;

mm::Configuration problem() {
  mm::Configuration shape{};
  shape.batches = 3;
  shape.op.rows = 2;
  shape.op.cols = 5;
  shape.op.depth = 17;
  shape.op.alpha = 1;
  return shape;
}

void invalid_shapes() {
  auto config = problem();
  mm::Plan plan;
  REQUIRE(mm::Plan::build(config, plan) == Status::ok);
  auto original = plan.sizes();
  for (unsigned trial = 0; trial < 12; ++trial) {
    auto bad = config;
    switch (trial) {
    case 0:
      bad.op.operation = AIGPU_OP_RMS_NORM;
      break;
    case 1:
      bad.batches = 0;
      break;
    case 2:
      bad.shared = mask(AIGPU_MM_UPSTREAM);
      break;
    case 3:
      bad.types[AIGPU_ARG_X] = {12, AIGPU_MM_PACKED};
      break;
    case 4:
      bad.types[AIGPU_ARG_X] = {0, AIGPU_MM_COLUMNS};
      break;
    case 5:
      bad.types[AIGPU_ARG_BIAS] = {AIGPU_Q_NVFP4, AIGPU_MM_PACKED};
      bad.op.optional = mask(AIGPU_ARG_BIAS);
      break;
    case 6:
      bad.types[AIGPU_ARG_UP] = {AIGPU_Q_FP16, AIGPU_MM_PACKED};
      break;
    case 7:
      bad.types[AIGPU_ARG_X] = {AIGPU_Q_FP16, 0};
      break;
    case 8:
      bad.types[AIGPU_ARG_X] = {0, 5};
      break;
    case 9:
      bad.op.cols = bad.op.depth = UINT32_MAX;
      break;
    case 10:
      bad.op.rows = bad.batches = UINT32_MAX;
      break;
    default:
      bad.op.alpha = std::numeric_limits<float>::quiet_NaN();
      break;
    }
    REQUIRE(mm::Plan::build(bad, plan) != Status::ok);
    auto after = plan.sizes();
    REQUIRE(!std::memcmp(&after, &original, sizeof(after)));
  }
  mm::Binding bound;
  REQUIRE(mm::Binding::connect({}, {}, bound) == Status::wrong_order);
  REQUIRE(bound.publish({}) == Status::wrong_order);
  REQUIRE(!plan.has(op::plane_count));
  REQUIRE(plan.offset(op::plane_count) == SIZE_MAX);
  REQUIRE(!plan.plane(op::plane_count).exists());
  Buffer storage{4096, original.device_bytes}, records, writable;
  REQUIRE(plan.device_sections(storage, writable, writable) == Status::overlap);
  storage.address++;
  REQUIRE(plan.device_sections(storage, records, writable) == Status::misaligned);
  storage.address--;
  storage.bytes--;
  REQUIRE(plan.device_sections(storage, records, writable) == Status::insufficient_storage);
  aigpu::blas::device::Engine unopened;
  auto failed = mm::native::run(unopened, storage.bytes, config, {});
  REQUIRE(failed.status == Status::insufficient_storage);
  REQUIRE(failed.stage == aigpu::blas::device::Stage::allocate);
}

void verify_layout(const mm::Configuration& config) {
  mm::Plan plan;
  REQUIRE(mm::Plan::build(config, plan) == Status::ok);
  const auto sizes = plan.sizes();
  Buffer storage{4096, sizes.device_bytes}, records, writable;
  REQUIRE(plan.device_sections(storage, records, writable) == Status::ok);
  REQUIRE(writable.bytes == plan.writable_elements() * 4);
  REQUIRE(records.bytes == sizes.reduction_bytes);
  REQUIRE(!writable.region().overlaps(records.region()));
  std::vector<Region> used{records.region()};
  auto remember = [&](Region region) {
    for (auto occupied : used) {
      REQUIRE(!occupied.overlaps(region));
    }
    used.push_back(region);
  };
  std::vector<float> staging(sizes.staging_bytes / sizeof(float), 0);
  Span<float> destinations{staging.data(), staging.size()};
  size_t scratch = 0;
  size_t folded = 0;
  for (size_t slot = 0; slot < op::plane_count; ++slot) {
    auto plane = plan.plane(slot);
    if (!plane.exists()) {
      continue;
    }
    REQUIRE(slot == plane.slot());
    size_t address = storage.address + plan.offset(slot);
    remember({address, plane.data() + plane.scales()});
    if (op::source(slot)) {
      t::Tensor view;
      float scale = plane.packed() ? .5f : 1.f;
      REQUIRE(plan.input_view(storage, slot, scale, view) == Status::ok);
      REQUIRE(view.elements() == plane.elements());
      REQUIRE(view.data.address == address);
      REQUIRE(view.tensor_scale == scale);
      size_t slices = config.shared & mask(slot) ? 1 : config.batches;
      REQUIRE(sizes.data_bytes[slot] == view.data.bytes * slices);
      REQUIRE(sizes.scale_bytes[slot] == view.scales.bytes * slices);
      REQUIRE(sizes.multipliers[slot] == (plane.packed() ? slices : 0));
      if (view.scales.bytes) {
        REQUIRE(view.scales.address == view.data.address + view.data.bytes);
      }
      continue;
    }
    size_t offset;
    REQUIRE(plan.writable_offset(slot, offset) == Status::ok);
    REQUIRE(address == writable.address + offset);
    REQUIRE(address % alignof(float) == 0);
    if (!op::destination(slot)) {
      scratch += plane.data();
      continue;
    }
    if (plan.reduced(slot)) {
      REQUIRE(offset == folded * sizeof(float));
      folded += plane.elements();
    }
    for (size_t b = 0; b < plan.batches(); ++b) {
      Span<float> target;
      Status status = plan.target(destinations, slot, b, target);
      if (plan.reduced(slot) && b + 1 != plan.batches()) {
        REQUIRE(status == Status::incomplete);
      } else {
        REQUIRE(status == Status::ok);
        REQUIRE(target.size == plane.elements());
        for (size_t i = 0; i < target.size; ++i) {
          target[i] += 1;
        }
      }
    }
  }
  REQUIRE(scratch == sizes.scratch_bytes);
  REQUIRE(folded == plan.reduction_count());
  REQUIRE(std::all_of(staging.begin(), staging.end(), [](float v) { return v == 1; }));
  size_t bytes = 0;
  for (auto region : used) {
    bytes += region.bytes;
  }
  REQUIRE(bytes == sizes.device_bytes);
}

void layouts() {
  for (uint32_t trial = 0; trial < 512; ++trial) {
    auto config = problem();
    config.batches = 1 + trial % 4;
    if (trial & 16) {
      config.op.rank = 3;
      config.op.adapter = .125f;
    }
    op::Contract contract{config.op};
    uint32_t seed = 0x9e3779b9u * (trial + 1);
    config.op.optional = seed & contract.allowed();
    if (config.op.optional & mask(AIGPU_ARG_RESIDUAL)) {
      config.op.beta = .75f;
    }
    uint32_t live = contract.required() | config.op.optional;
    config.op.gradients = (seed >> 8) & live;
    if (config.op.gradients) {
      live |= mask(AIGPU_MM_UPSTREAM);
    }
    config.shared = (seed >> 17) & live;
    for (size_t i = 0; i < AIGPU_MM_INPUTS; ++i) {
      if (live & mm::packable & mask(i) & seed) {
        uint32_t format = static_cast<uint32_t>((trial + 7 * i) % 12);
        uint32_t flags = AIGPU_MM_PACKED | (trial & 2);
        config.types[i] = {format, flags};
      }
    }
    verify_layout(config);
  }
}

void reductions() {
  constexpr size_t n = 77;
  std::vector<float> values(n);
  std::vector<mm::Accumulator> records(n);
  mm::Reduction op{location(values), location(records), n, 0, 4};
  REQUIRE(op.tasks() == 3);
  REQUIRE(op.overlaps(location(values).region()));
  REQUIRE(op.overlaps(location(records).region()));
  t::Metrics metrics;
  for (uint32_t batch = 0; batch < op.batches; ++batch) {
    op.batch = batch;
    for (size_t i = 0; i < values.size(); ++i) {
      float x = static_cast<float>(i) - 42;
      float inputs[] = {1.e30f, x, .125f, -1.e30f};
      values[i] = inputs[batch];
    }
    REQUIRE(t::run_host(op, batch + 1, metrics) == Status::ok);
    REQUIRE(metrics.elements == n);
    if (batch > 0) {
      REQUIRE(t::run_host(op, 1, metrics) == Status::wrong_order);
    }
  }
  for (size_t i = 0; i < n; ++i) {
    REQUIRE(values[i] == static_cast<float>(i) - 42 + .125f);
    REQUIRE(records[i].next == op.batches);
  }
  op.batch = 0;
  REQUIRE(t::run_host(op, 3, metrics) == Status::ok);
  std::swap(records[0], records[1]);
  op.batch = 1;
  REQUIRE(t::run_host(op, 1, metrics) == Status::wrong_order);
  std::swap(records[0], records[1]);
  records[0].sum = std::numeric_limits<double>::infinity();
  REQUIRE(t::run_host(op, 1, metrics) == Status::nonfinite);
  op.batch = 0;
  values[0] = std::numeric_limits<float>::quiet_NaN();
  REQUIRE(t::run_host(op, 4, metrics) == Status::nonfinite);
  op.contributions.address = op.records.address;
  REQUIRE(op.check() == Status::overlap);
  op.count = UINT64_MAX;
  REQUIRE(op.check() == Status::overflow);
  mm::Accumulator empty;
  float value = 42;
  REQUIRE(empty.finish(value) == Status::incomplete);
  REQUIRE(empty.add(0) == Status::wrong_order);
  REQUIRE(value == 42);
}

} // namespace

int main() {
  invalid_shapes();
  layouts();
  reductions();
  return check::done("packed matrix workspace, broadcast planning and adjoint reduction");
}
