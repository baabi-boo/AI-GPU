// SPDX-License-Identifier: Apache-2.0
#include "cases.hpp"

#include <aigpu_blas/resident.hpp>

#include <cstring>

namespace cases {

void wmma(const vx::Device& device, const vx::Module& module) {
  namespace matrix = aigpu::blas::wmma;
  namespace kernels = aigpu::kernels;
  constexpr std::size_t m = 3;
  constexpr std::size_t n = 5;
  constexpr std::size_t k = 35;
  float lhs[m * k];
  float rhs[k * n];
  for (std::size_t i = 0; i < m * k; ++i) {
    lhs[i] = static_cast<int>(i * 17 % 251) - 125;
  }
  for (std::size_t i = 0; i < k * n; ++i) {
    rhs[i] = static_cast<int>(i * 29 % 241) - 120;
  }
  const auto a = kernels::contiguous(kernels::view(lhs), m, k).read_only();
  const auto b = kernels::contiguous(kernels::view(rhs), k, n).read_only();
  matrix::Panel left;
  matrix::Panel right;
  CHECK(matrix::Panel::from_float(matrix::Side::left, a, {matrix::Format::i8},
                                  matrix::Policy::dense, left) == kernels::Status::ok);
  CHECK(matrix::Panel::from_float(matrix::Side::right, b, {matrix::Format::i8},
                                  matrix::Policy::dense, right) == kernels::Status::ok);

  auto queue = device.queue();
  matrix::Resident x;
  matrix::Resident y;
  queue.exclusive([&](auto dev, auto q) {
    matrix::Context context{dev, q, module.handle()};
    CHECK(matrix::Resident::upload(context, left, x).success());
    CHECK(matrix::Resident::upload(context, right, y).success());
  });

  b2::Context context;
  auto stream = context.stream();
  vx::Bridge bridge(stream, queue);
  auto product = context.allocate(m * n * sizeof(std::int32_t));
  auto multiply = bridge.exclusive("resident grouped WMMA", {{product, Mode::write}},
                                   [&](auto dev, auto q, b2::Arguments& args) {
    matrix::Projection request{};
    std::int32_t actual[m * n]{};
    request.left = &x;
    request.right = &y;
    request.integers = kernels::contiguous(kernels::view(actual), m, n);
    request.tiling = {1, 2, matrix::Algorithm::split_k};
    CHECK(matrix::project({dev, q, module.handle()}, {&request, 1}, 4).success());
    std::memcpy(args.write(0), actual, sizeof(actual));
  });
  b2::Graph graph;
  graph.add(multiply);
  auto executable = graph.instantiate();
  for (unsigned run = 0; run < 2; ++run) {
    CHECK(executable.launch(stream).wait().ok());
    auto bytes = stream.download(product).get();
    for (std::size_t i = 0; i < m; ++i) {
      for (std::size_t j = 0; j < n; ++j) {
        std::int32_t expected = 0;
        for (std::size_t p = 0; p < k; ++p) {
          expected += static_cast<std::int32_t>(lhs[i * k + p] * rhs[p * n + j]);
        }
        std::int32_t actual;
        std::memcpy(&actual, bytes.data() + (i * n + j) * sizeof(actual), sizeof(actual));
        CHECK(actual == expected);
      }
    }
  }
}

} // namespace cases
