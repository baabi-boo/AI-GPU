// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/resident.hpp"
#include "vx_fixture.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>
#include <vector>

using namespace aigpu::blas::wmma;
using namespace aigpu::kernels;
namespace q = aigpu::quant;

namespace {

void success(Outcome outcome) {
  if (!outcome.success()) {
    std::fprintf(stderr, "stage %u error %s runtime %s group %u worker %u\n",
                 unsigned(outcome.stage), describe(outcome.status), vx_result_string(outcome.runtime),
                 outcome.group, outcome.worker);
  }
  REQUIRE(outcome.success());
}

double dot(const Panel& left, const Panel& right, size_t row, size_t col) {
  double sum = 0;
  for (size_t k = 0; k < left.depth(); ++k) {
    float x;
    float y;
    REQUIRE(left.get(row, k, x) == Status::ok && right.get(col, k, y) == Status::ok);
    sum += static_cast<double>(x) * y;
  }
  return sum;
}

void reuse(const fixture::Device& device, Context context, const Resident& left,
           const Resident& right, const Panel& a, const Panel& b) {
  size_t cells = a.lines() * b.lines();
  fixture::Buffer<float> output(device, cells);
  fixture::Buffer<float> residual(device, cells);
  uint32_t n = static_cast<uint32_t>(b.lines());
  Destination destination{output.location(), residual.location(), {}, n, n, {1, 0.5f}, 1};
  Group group;
  REQUIRE(product(left, right, destination, {}, group) == Status::ok);
  Plan plan;
  REQUIRE(Plan::build({&group, 1}, plan) == Status::ok);
  Prepared prepared;
  REQUIRE(prepared.execute(context).status == Status::invalid_argument);
  success(Prepared::prepare(context, plan, 4, prepared));
  REQUIRE(prepared.resources().table_bytes == sizeof(Record));
  Prepared work = std::move(prepared);
  REQUIRE(prepared.execute(context).status == Status::invalid_argument);
  REQUIRE(work.execute({}).status == Status::invalid_argument);
  residual.fill(NAN);
  auto failed = work.execute(context);
  REQUIRE(failed.stage == Stage::multiply && failed.status == Status::nonfinite);
  REQUIRE(failed.runtime == VX_SUCCESS && failed.worker < work.resources().multiply_blocks * warp_size);
  for (float prior : {3.0f, -7.0f}) {
    residual.fill(prior);
    success(work.execute(context));
    auto result = output.read();
    for (size_t i = 0; i < cells; ++i) {
      NEAR(result[i], dot(a, b, i / n, i % n) + 0.5 * prior, 0, 0);
    }
  }
}

} // namespace

void test_resident(const fixture::Device& device) {
  Context context{device.device, device.queue, device.module};
  constexpr uint32_t m = 9;
  constexpr uint32_t n = 3;
  constexpr uint32_t k = 7;
  float x[(m + 1) * k];
  float y[k * n];
  std::fill_n(x, (m + 1) * k, NAN);
  Matrix<float> a{view(x), m, k, m + 1, Layout::column_major};
  auto b = contiguous(view(y), k, n);
  for (size_t row = 0; row < m; ++row) {
    for (size_t col = 0; col < k; ++col) {
      a(row, col) = static_cast<int>((row * 7 + col * 11) % 13) - 6;
    }
  }
  for (size_t i = 0; i < k * n; ++i) {
    y[i] = static_cast<int>((i * 5) % 13) - 6;
  }
  constexpr q::Specification spec{Format::e2m1, Scaling::mx, 0.5f};
  Panel left;
  Panel right;
  REQUIRE(Panel::from_float(Side::left, a.read_only(), spec, Policy::prune, left) == Status::ok);
  REQUIRE(Panel::from_float(Side::right, b.read_only(), spec, Policy::dense, right) == Status::ok);
  Pruning metrics;
  Resident lhs;
  Resident rhs;
  REQUIRE(Resident::upload({}, left, lhs).status == Status::invalid_argument);
  success(Resident::quantize(context, Side::left, a.read_only(), spec, Policy::prune, 2, lhs, &metrics));
  REQUIRE(metrics.removed == left.pruning().removed && metrics.removed > 0);
  REQUIRE(metrics.retained_nonzero == left.pruning().retained_nonzero);
  REQUIRE(metrics.max_error == left.pruning().max_error);
  REQUIRE(metrics.squared_error == left.pruning().squared_error);
  success(Resident::quantize(context, Side::right, b.read_only(), spec, Policy::dense, 2, rhs));
  REQUIRE(lhs.valid() && rhs.valid() && lhs.info().policy == Policy::prune);
  auto old_address = lhs.buffers().values.address;
  auto rejected = Resident::quantize(context, Side::left, a.read_only(), spec,
                                     Policy::require_sparse, 1, lhs);
  REQUIRE(rejected.status == Status::rejected && rejected.stage == Stage::repack);
  REQUIRE(rejected.worker == 0 && lhs.buffers().values.address == old_address);
  float old = b(3, 1);
  b(3, 1) = NAN;
  rejected = Resident::quantize(context, Side::right, b.read_only(), spec, Policy::dense, 1, rhs);
  REQUIRE(rejected.status == Status::nonfinite && rejected.stage == Stage::quantize);
  REQUIRE(rejected.worker == 1);
  b(3, 1) = old;
  reuse(device, context, lhs, rhs, left, right);

  constexpr uint32_t depth = 35;
  float u[2 * depth];
  float v[depth];
  for (size_t p = 0; p < depth; ++p) {
    u[p] = static_cast<int>(p * 13 % 251) - 125;
    u[depth + p] = static_cast<int>(p * 11 % 201) - 100;
    v[p] = static_cast<int>(p * 29 % 251) - 125;
  }
  auto aa = contiguous<const float>(view(u).read_only(), 2, depth);
  auto bb = contiguous<const float>(view(v).read_only(), depth, 1);
  Panel ax;
  Panel bx;
  REQUIRE(Panel::from_float(Side::left, aa, {Format::i8}, Policy::dense, ax) == Status::ok);
  REQUIRE(Panel::from_float(Side::right, bb, {Format::i8}, Policy::dense, bx) == Status::ok);
  Resident al;
  Resident br;
  success(Resident::upload(context, ax, al));
  success(Resident::upload(context, bx, br));

  float host[(m + 1) * n];
  std::fill_n(host, (m + 1) * n, -4.0f);
  int32_t integer[2] = {-1, -1};
  float bias[] = {3, -1, 7};
  Projection requests[2]{};
  requests[0].left = &lhs;
  requests[0].right = &rhs;
  requests[0].values = {view(host), m, n, m + 1, Layout::column_major};
  requests[0].residual = requests[0].values.read_only();
  requests[0].bias = view(bias).read_only();
  requests[0].transform = {0.5f, 0.25f, 0, 0, Activation::relu};
  requests[1].left = &al;
  requests[1].right = &br;
  requests[1].integers = contiguous(view(integer), 2, 1);
  requests[1].tiling = {1, 2, Algorithm::split_k};
  auto input = view(requests).read_only();
  success(project(context, input, 4));
  for (size_t row = 0; row < m; ++row) {
    for (size_t col = 0; col < n; ++col) {
      double expected = std::max(0.0, dot(left, right, row, col) * 0.5 - 1 + bias[col]);
      NEAR(host[col * (m + 1) + row], expected, 0, 0);
    }
  }
  for (size_t col = 0; col < n; ++col) {
    REQUIRE(host[col * (m + 1) + m] == -4);
  }
  for (size_t row = 0; row < 2; ++row) {
    int32_t expected = 0;
    for (size_t p = 0; p < depth; ++p) {
      expected += static_cast<int32_t>(u[row * depth + p] * v[p]);
    }
    REQUIRE(integer[row] == expected);
  }
  Projection saved = requests[1];
  requests[1] = requests[0];
  REQUIRE(project(context, input, 1).status == Status::overlap);
  requests[1] = saved;
  requests[1].values = requests[0].values;
  REQUIRE(project(context, input, 1).status == Status::invalid_argument);
  requests[1] = saved;
  bias[1] = NAN;
  REQUIRE(project(context, input, 1).status == Status::nonfinite);
  bias[1] = -1;
  std::fill_n(host, (m + 1) * n, -99);
  std::fill_n(integer, 2, -99);
  requests[0].transform.alpha = std::numeric_limits<float>::max();
  rejected = project(context, input, 1);
  REQUIRE(rejected.stage == Stage::multiply && rejected.status == Status::overflow);
  REQUIRE(std::all_of(host, host + (m + 1) * n, [](float value) { return value == -99; }));
  REQUIRE(integer[0] == -99 && integer[1] == -99);
  std::puts("resident panels, prepared reuse and mixed ragged projections matched");
  std::fflush(stdout);
}
