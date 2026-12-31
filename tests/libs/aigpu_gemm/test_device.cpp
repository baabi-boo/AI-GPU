// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/pack_wmma.hpp"
#include "aigpu_blas/plan.hpp"
#include "vx_fixture.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <vector>

using namespace aigpu::blas::wmma;
using namespace aigpu::kernels;

namespace {

using aigpu::quant::Specification;

template <typename T>
Matrix<const T> matrix(const std::vector<T>& data, size_t rows, size_t cols) {
  return contiguous<const T>({data.data(), data.size()}, rows, cols);
}

struct Upload {
  fixture::Buffer<uint32_t> data;
  fixture::Buffer<uint32_t> scales;
  fixture::Buffer<uint32_t> selectors;

  Upload(const fixture::Device& device, const Panel& panel)
      : data(device, panel.values().size())
      , scales(device, panel.scales().size())
      , selectors(device, panel.selectors().size()) {
    data.write(panel.values());
    scales.write(panel.scales());
    selectors.write(panel.selectors());
  }
};

uint32_t word(float x, bool integer) {
  if (integer) {
    REQUIRE(x == std::trunc(x));
    return static_cast<uint32_t>(static_cast<int32_t>(x));
  }
  return aigpu::quant::bits_of(x);
}

void trial(const fixture::Device& device, Specification spec, Policy policy) {
  constexpr uint32_t m = 11;
  constexpr uint32_t n = 13;
  constexpr uint32_t ldc = 17;
  constexpr uint32_t ldr = 19;
  uint32_t k = 256 / aigpu::quant::encoding(spec.format).bits + 5;
  bool integer = spec.format == Format::i8;
  std::vector<float> a(m * k);
  std::vector<float> b(k * n);
  for (size_t row = 0; row < m; ++row) {
    for (size_t p = 0; p < k; ++p) {
      int value = static_cast<int>((p * 3 + row * 13) % 13) - 6;
      if (policy != Policy::dense && ((p + row + p / 4) % 2 != 0)) {
        value = 0;
      }
      a[row * k + p] = integer ? value * 19 : value;
    }
  }
  for (size_t col = 0; col < n; ++col) {
    for (size_t p = 0; p < k; ++p) {
      int value = static_cast<int>((p * 7 + col * 5 + p / 2) % 13) - 6;
      b[p * n + col] = integer ? value * 21 : value;
    }
  }
  Panel left;
  Panel right;
  REQUIRE(Panel::from_float(Side::left, matrix(a, m, k), spec, policy, left) == Status::ok);
  REQUIRE(Panel::from_float(Side::right, matrix(b, k, n), spec, Policy::dense, right) == Status::ok);
  Problem problem;
  float factor;
  REQUIRE(combine(left, right, problem, factor) == Status::ok);
  Upload lhs(device, left);
  Upload rhs(device, right);
  fixture::Buffer<uint32_t> destination(device, m * ldc);
  fixture::Buffer<float> prior(device, integer ? 0 : m * ldr);
  fixture::Buffer<float> offset(device, integer ? 0 : n);
  fixture::Buffer<uint32_t> reports(device, 2 * warp_size);
  std::vector<float> residual(integer ? 0 : m * ldr);
  std::vector<float> bias(integer ? 0 : n);
  for (size_t i = 0; i < residual.size(); ++i) {
    residual[i] = static_cast<int>(i % 17) - 7;
  }
  for (size_t i = 0; i < bias.size(); ++i) {
    bias[i] = static_cast<int>(i) - 5;
  }
  prior.write(residual);
  offset.write(bias);
  destination.fill(0xdeadbeef);
  reports.fill(0);
  Gemm args{};
  args.dispatch = {reports.location(), 2, warp_size};
  args.problem = problem;
  args.inputs = {lhs.data.location(), rhs.data.location(), lhs.scales.location(),
                 rhs.scales.location(), lhs.selectors.location()};
  args.output = {destination.location(), prior.location(), offset.location(), ldc,
                 integer ? 0u : ldr, {}, factor};
  args.group_height = 2;
  if (!integer) {
    args.output.transform = {0.5f, 0.25f, -100, 100, Activation::clamp};
  }
  Geometry geometry;
  REQUIRE(args.check(geometry) == Status::ok);
  REQUIRE(geometry.tiles == 4 && geometry.steps == 2);
  device.launch("aigpu_gemm", args, args.dispatch.blocks, args.dispatch.lanes);
  auto flags = reports.read();
  uint32_t failed = UINT32_MAX;
  REQUIRE(args.dispatch.collect({flags.data(), flags.size()}, failed) == Status::ok);
  auto result = destination.read();
  for (size_t row = 0; row < m; ++row) {
    for (size_t col = 0; col < ldc; ++col) {
      uint32_t expected = 0xdeadbeef;
      if (col < n) {
        double acc = 0;
        for (size_t p = 0; p < k; ++p) {
          float x;
          float y;
          REQUIRE(left.get(row, p, x) == Status::ok);
          REQUIRE(right.get(col, p, y) == Status::ok);
          acc += static_cast<double>(x) * y;
        }
        if (!integer) {
          acc = std::clamp(0.5 * acc + 0.25 * residual[row * ldr + col] + bias[col], -100.0, 100.0);
        }
        expected = word(static_cast<float>(acc), integer);
      }
      uint32_t actual = result[row * ldc + col];
      if (actual != expected) {
        std::fprintf(stderr, "mismatch format=%u scale=%u policy=%u row=%zu col=%zu expected=%08x actual=%08x\n",
                     unsigned(spec.format), unsigned(spec.scaling), unsigned(policy), row, col, expected, actual);
      }
      REQUIRE(actual == expected);
    }
  }
  std::printf("gemm device format=%u scale=%u policy=%u K=%u matched\n",
              unsigned(spec.format), unsigned(spec.scaling), unsigned(policy), k);
  std::fflush(stdout);
}

void strided_product(const fixture::Device& device, Tiling tiling, bool reject) {
  constexpr uint32_t batches = 2;
  constexpr uint32_t m = 9;
  constexpr uint32_t n = 9;
  constexpr uint32_t k = 57;
  constexpr uint32_t ldc = n + 5;
  std::vector<float> a(batches * m * k);
  std::vector<float> b(k * n);
  for (size_t i = 0; i < a.size(); ++i) {
    a[i] = static_cast<int>((i * 5 + i / 9 + i / 71) % 13) - 6;
  }
  for (size_t i = 0; i < b.size(); ++i) {
    b[i] = static_cast<int>((i * 19 + i / 23) % 17) - 8;
  }
  constexpr Specification spec{Format::f16, Scaling::uniform, 0.5f};
  Panel right;
  REQUIRE(Panel::from_float(Side::right, matrix(b, k, n), spec, Policy::dense, right) == Status::ok);
  Upload rhs(device, right);
  Words packed;
  for (size_t member = 0; member < batches; ++member) {
    Panel left;
    auto input = contiguous<const float>({a.data() + member * m * k, m * k}, m, k);
    REQUIRE(Panel::from_float(Side::left, input, spec, Policy::dense, left) == Status::ok);
    packed.insert(packed.end(), left.values().begin(), left.values().end());
  }
  fixture::Buffer<uint32_t> lhs(device, packed.size());
  lhs.write(packed);
  fixture::Buffer<float> result(device, batches * m * ldc);
  fixture::Buffer<float> residual(device, m * n);
  fixture::Buffer<float> bias(device, n);
  result.fill(-1);
  residual.fill(6);
  bias.fill(0.25f);
  Strided batch;
  batch.base.problem = {m, n, k, Format::f16};
  batch.base.inputs = {lhs.location(), rhs.data.location(), {}, {}, {}};
  batch.base.output = {result.location(), residual.location(), bias.location(), ldc, n,
                       {2, 0.5f, 0, 0, Activation::relu}, 0.25f};
  batch.base.tiling = tiling;
  batch.count = batches;
  batch.stride.a = packed.size() / batches * sizeof(uint32_t);
  batch.stride.result = m * ldc * sizeof(float);
  Plan plan;
  REQUIRE(Plan::batches({&batch, 1}, plan) == Status::ok);
  Resources resources;
  REQUIRE(plan.resources(5, resources) == Status::ok);
  fixture::Buffer<Record> records(device, plan.table().size);
  fixture::Buffer<uint32_t> scratch(device, resources.scratch_bytes / 4 + (resources.scratch_bytes ? 4 : 0));
  fixture::Buffer<uint32_t> reports(device, resources.report_bytes / 4);
  scratch.fill(0x7fc00000);
  Launches launches;
  REQUIRE(plan.bind(5, records.location(), scratch.location(), reports.location(), launches) == Status::ok);
  std::vector<Record> table(plan.table().data, plan.table().data + plan.table().size);
  if (reject) {
    ++table.back().end.tasks;
  }
  records.write(table);
  auto run = [&](const Invocation& args) {
    reports.fill(0);
    device.launch("aigpu_grouped_gemm", args, args.dispatch.blocks, args.dispatch.lanes);
    auto values = reports.read();
    uint32_t failed;
    return args.dispatch.collect({values.data(), values.size()}, failed);
  };
  REQUIRE(run(launches.multiply) == (reject ? Status::malformed : Status::ok));
  if (!reject && launches.needs_reduce()) {
    REQUIRE(run(launches.reduce) == Status::ok);
  }
  auto output = result.read();
  for (size_t row = 0; row < batches * m; ++row) {
    for (size_t col = 0; col < ldc; ++col) {
      double expected = -1;
      if (!reject && col < n) {
        expected = 3.25;
        for (size_t p = 0; p < k; ++p) {
          expected += 2 * a[row * k + p] * b[p * n + col];
        }
        expected = std::max(expected, 0.0);
      }
      NEAR(output[row * ldc + col], expected, 0, 0);
    }
  }
  if (resources.scratch_bytes) {
    auto words = scratch.read();
    for (size_t i = words.size() - 4; i < words.size(); ++i) {
      REQUIRE(words[i] == 0x7fc00000);
    }
  }
  std::printf("strided gemm algorithm=%u partitions=%u reject=%u matched\n",
              unsigned(tiling.algorithm), tiling.partitions, unsigned(reject));
  std::fflush(stdout);
}

} // namespace

void test_resident(const fixture::Device& device);

int main() {
  fixture::Device device;
  test_resident(device);
  uint64_t isa;
  fixture::runtime(vx_device_query(device.device, VX_CAPS_ISA_FLAGS, &isa), "ISA");
  REQUIRE((isa & VX_ISA_EXT_TCU) != 0);
  constexpr Specification formats[] = {
      {Format::i8}, {Format::f16}, {Format::bf16}, {Format::tf32},
      {Format::e4m3fn}, {Format::e5m2}, {Format::e4m3fn, Scaling::mx},
      {Format::e5m2, Scaling::mx}, {Format::e2m1, Scaling::mx},
      {Format::e2m1, Scaling::nvfp4}};
  for (auto spec : formats) {
    trial(device, spec, Policy::dense);
    trial(device, spec, Policy::require_sparse);
  }
  strided_product(device, {}, false);
  strided_product(device, {2, 3, Algorithm::split_k}, false);
  strided_product(device, {1, 3, Algorithm::stream_k}, false);
  strided_product(device, {2, 11, Algorithm::stream_k}, false);
  strided_product(device, {1, 2, Algorithm::split_k}, true);
  return check::done("WMMA device");
}
