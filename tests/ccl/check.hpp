// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/host.hpp>
#include <array>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>

namespace suite {

using namespace aigpu::ccl;

inline std::atomic<std::size_t> checks{0};

inline void check(bool passed, const char* filename, int line, const char* expression) {
  if (!passed) {
    std::fprintf(stderr, "%s:%d failed %s\n", filename, line, expression);
    std::abort();
  }
  ++checks;
}

#define CHECK(...) suite::check(bool((__VA_ARGS__)), __FILE__, __LINE__, #__VA_ARGS__)

template <typename Function>
void fails(Code reason, Function call, const char* filename, int line) {
  try {
    call();
  } catch (const Error& error) {
    if (reason == error.code()) {
      ++checks;
      return;
    }
    std::fprintf(stderr, "%s:%d expected %s, received %s (%s)\n", filename, line,
                 name(reason), name(error.code()), error.what());
    std::abort();
  }
  std::fprintf(stderr, "%s:%d missing %s failure\n", filename, line, name(reason));
  std::abort();
}

#define FAILS(reason, ...) suite::fails(reason, [&] { __VA_ARGS__; }, __FILE__, __LINE__)

constexpr std::array<Algorithm, 5> algorithms{
  Algorithm::ring, Algorithm::double_tree, Algorithm::hierarchical,
  Algorithm::pairwise, Algorithm::automatic
};

constexpr std::array<Type, 6> types{
  Type::f32, Type::f16, Type::bf16, Type::e4m3fn, Type::e5m2, Type::i8
};

constexpr std::array<Reduction, 5> reductions{
  Reduction::sum, Reduction::mean, Reduction::product,
  Reduction::minimum, Reduction::maximum
};

constexpr Profile local{Fabric::d2d, 50, 240000};
constexpr Profile remote{Fabric::pcie, 900, 32000};

inline Topology network(Rank ranks) {
  std::vector<Rank> groups;
  while (ranks > 0) {
    const auto next = std::min<Rank>(ranks, 2);
    groups.push_back(next);
    ranks -= next;
  }
  return Topology::grouped(groups, local, remote);
}

inline int done(const char* name) {
  std::printf("aigpuCCL %s: %zu checks PASS\n", name, checks.load());
  return 0;
}

} // namespace suite
