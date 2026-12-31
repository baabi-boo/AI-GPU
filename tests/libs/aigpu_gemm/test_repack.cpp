// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/pack_wmma.hpp"
#include "aigpu_blas/repack.hpp"
#include "aigpu_quant/quantize.hpp"
#include "check.hpp"

#include <algorithm>
#include <vector>

using namespace aigpu::blas::wmma;
using namespace aigpu::kernels;
namespace q = aigpu::quant;

namespace {

template <typename T>
Buffer location(std::vector<T>& data) {
  if (data.empty()) {
    return {};
  }
  return {reinterpret_cast<uintptr_t>(data.data()), data.size() * sizeof(T)};
}

void verify(PanelInfo info, uint32_t workers) {
  PanelMap map;
  REQUIRE(PanelMap::compute(info, map) == Status::ok);
  auto shape = info.shape();
  q::Capacity capacity;
  REQUIRE(q::storage_for(shape, capacity) == Status::ok);
  std::vector<float> memory(shape.rows * shape.cols);
  for (size_t i = 0; i < memory.size(); ++i) {
    int value = static_cast<int>((i * 13 + i / 29 * 3) % 21) - 10;
    memory[i] = std::ldexp(static_cast<float>(value), static_cast<int>(i / 17 % 7) - 2);
  }
  auto input = contiguous<const float>({memory.data(), memory.size()}, shape.rows, shape.cols);
  std::vector<uint8_t> values(capacity.data_bytes);
  std::vector<uint8_t> scales(capacity.scale_bytes);
  q::Output planes{shape, {values.data(), values.size()}, {scales.data(), scales.size()}};
  REQUIRE(q::quantize(input, planes).status == Status::ok);
  Panel reference;
  REQUIRE(Panel::from_planes(info.side, planes.read_only(), info.policy, reference) == Status::ok);
  size_t bytes;
  REQUIRE(map.bytes(bytes) == Status::ok);
  REQUIRE(bytes == (reference.values().size() + reference.scales().size()
                   + reference.selectors().size()) * 4);
  std::vector<uint32_t> packed(bytes / 4 + 8, UINT32_MAX);
  std::vector<Pruning> metrics(workers);
  std::vector<uint32_t> reports(workers);
  PackedBuffers buffers;
  REQUIRE(PackedBuffers::bind(map, location(packed), buffers) == Status::ok);
  REQUIRE(buffers.check(map) == Status::ok);
  Repack args{{location(reports), 1, workers}, info, location(values), location(scales),
              buffers, location(metrics)};
  REQUIRE(args.check(map, capacity) == Status::ok);
  for (size_t worker = workers; worker > 0; --worker) {
    REQUIRE(args.run(worker - 1) == Status::ok);
  }
  REQUIRE(args.run(workers) == Status::invalid_argument);
  size_t offset = 0;
  for (const auto* words : {&reference.values(), &reference.scales(), &reference.selectors()}) {
    REQUIRE(std::equal(words->begin(), words->end(), packed.begin() + offset));
    offset += words->size();
  }
  REQUIRE(std::all_of(packed.begin() + offset, packed.end(), [](auto word) { return word == UINT32_MAX; }));
  Pruning stats;
  REQUIRE(args.summarize({metrics.data(), metrics.size()}, stats) == Status::ok);
  REQUIRE(stats.removed == reference.pruning().removed);
  REQUIRE(stats.retained_nonzero == reference.pruning().retained_nonzero);
  NEAR(stats.squared_error, reference.pruning().squared_error, 0, 1e-13);
  REQUIRE(stats.max_error == reference.pruning().max_error);
  metrics.back().retained_nonzero = UINT64_MAX;
  REQUIRE(args.summarize({metrics.data(), metrics.size()}, stats) == Status::malformed);
  REQUIRE(args.summarize({metrics.data(), metrics.size() - 1}, stats) == Status::insufficient_storage);

  Repack broken = args;
  broken.output.values.bytes -= 4;
  REQUIRE(broken.run(0) == Status::insufficient_storage);
  broken = args;
  broken.output.values.address += 1;
  REQUIRE(broken.run(0) == Status::misaligned);
  broken = args;
  broken.statistics.address = broken.output.values.address;
  REQUIRE(broken.run(0) == Status::overlap);
  broken = args;
  broken.dispatch.reports.address = broken.output.values.address;
  REQUIRE(broken.run(0) == Status::overlap);
  broken = args;
  broken.statistics = {};
  REQUIRE(broken.summarize({metrics.data(), metrics.size()}, stats) == Status::invalid_argument);
  REQUIRE(broken.run(0) == Status::ok);
  if (info.scaling == Scaling::mx) {
    scales[0] = 255;
    REQUIRE(args.run(0) == Status::nonfinite);
  }
}

} // namespace

int main() {
  for (uint32_t workers : {1, 3, 8}) {
    for (uint32_t lines : {1, 8, 27, 97}) {
      verify({lines, 71, 1, Side::left, Policy::prune, Format::i8}, workers);
      verify({lines, 35, 1, Side::left, Policy::prune, Format::tf32}, workers);
      verify({lines, 71, 0.25f, Side::left, Policy::prune, Format::e2m1, Scaling::nvfp4}, workers);
      verify({lines, 67, 2, Side::right, Policy::dense, Format::e2m1, Scaling::mx}, workers);
      verify({lines, 41, 1, Side::left, Policy::prune, Format::e4m3fn, Scaling::mx}, workers);
    }
  }
  return check::done("WMMA repack");
}
