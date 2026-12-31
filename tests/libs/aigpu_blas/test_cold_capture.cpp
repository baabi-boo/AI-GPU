// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/cold_pair.hpp"
#include "check.hpp"

#include <algorithm>
#include <charconv>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <vector>

using namespace aigpu::blas;
using namespace aigpu::blas::cold;
using namespace aigpu::kernels;
namespace fs = std::filesystem;

namespace {

size_t dimension(const char* text) {
  size_t result = 0;
  auto end = text + std::strlen(text);
  auto parsed = std::from_chars(text, end, result);
  REQUIRE(parsed.ec == std::errc{} && parsed.ptr == end && result > 0);
  REQUIRE(result <= max_tiles * tile_depth);
  return result;
}

template <typename T = uint8_t>
std::vector<T> read(const fs::path& path, size_t count) {
  std::ifstream stream(path, std::ios::binary);
  REQUIRE(stream && stream.good());
  std::vector<T> bytes(count);
  stream.read(reinterpret_cast<char*>(bytes.data()), static_cast<std::streamsize>(count));
  REQUIRE(stream.good());
  REQUIRE(stream.get() == std::char_traits<char>::eof() && stream.eof());
  return bytes;
}

void compare(const Member& expected, const fs::path& path) {
  auto bytes = read(path, sizeof(expected.bytes));
  REQUIRE(std::equal(bytes.begin(), bytes.end(), expected.bytes));
}

} // namespace

int main(int argc, char** argv) {
  if (argc != 8) {
    std::fprintf(stderr, "usage: test_cold_capture M K N A.i8 B.i8 C.i32le trace-directory\n");
    return 2;
  }
  size_t m = dimension(argv[1]);
  size_t k = dimension(argv[2]);
  size_t n = dimension(argv[3]);
  REQUIRE(m * k + k * n + 4 * m * n <= max_operand_bytes);
  auto a = read<int8_t>(argv[4], m * k);
  auto b = read<int8_t>(argv[5], k * n);
  auto c = read(argv[6], m * n * 4);
  SignedProduct product{contiguous<const int8_t>({a.data(), a.size()}, m, k),
                        contiguous<const int8_t>({b.data(), b.size()}, k, n)};
  Plan plan;
  REQUIRE(Plan::create(product, plan) == Status::ok);
  std::vector<int32_t> scratch(plan.workspace_cells());
  Reduction reduction;
  REQUIRE(reduction.begin(plan, 1, {scratch.data(), scratch.size()}) == Status::ok);
  std::vector<Request> requests(plan.pairs());
  for (size_t pair = 0; pair < plan.pairs(); ++pair) {
    REQUIRE(reduction.issue(pair, requests[pair]) == Status::ok);
  }
  // Reverse order exercises the completion map with actual captured response bytes.
  for (size_t pair = plan.pairs(); pair-- > 0;) {
    char name[32];
    std::snprintf(name, sizeof(name), "pair-%04zu", pair + 1);
    fs::path directory = fs::path(argv[7]) / name;
    const auto& request = requests[pair];
    compare(request.first, directory / "first.gz");
    compare(request.second, directory / "second.gz");
    auto frame = read(directory / "stdout.bin", response_bytes);
    REQUIRE(reduction.receive(request.ticket, {frame.data(), frame.size()}) == Status::ok);
  }
  std::vector<int32_t> result(scratch.size());
  REQUIRE(reduction.finish(contiguous<int32_t>({result.data(), result.size()}, m, n)) == Status::ok);
  for (size_t i = 0; i < result.size(); ++i) {
    uint32_t raw = static_cast<uint32_t>(result[i]);
    for (size_t j = 0; j < 4; ++j) {
      REQUIRE(static_cast<uint8_t>(raw >> (8 * j)) == c[i * 4 + j]);
    }
  }
  std::printf("cold capture matched %zu frames and %zu cells\n", plan.pairs(), result.size());
  return check::done("cold capture host");
}
