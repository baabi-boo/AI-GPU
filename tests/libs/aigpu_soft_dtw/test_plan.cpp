// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/soft_dtw/runner.hpp"
#include "check.hpp"

#include <cmath>
#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::soft_dtw;
using aigpu::kernels::Status;

void branches() {
  detail::Cost choices[3] = {{{0x1p80, 1}, true}, {{0x1p80, 0}, true}, {{0x1p80, 40}, true}};
  detail::Cost result;
  detail::Transition edge;
  REQUIRE(detail::combine(choices, 0, result, edge) == Status::ok);
  REQUIRE(result.reached && !result.value.low && edge.probability[1] == 1 && !edge.entropy);
  REQUIRE(detail::combine(choices, 1, result, edge) == Status::ok);
  NEAR(result.value.low, -std::log1p(std::exp(-1.)), 0, 1e-15);
  NEAR(edge.probability[0], 1/(1+std::exp(1.)), 0, 1e-15);
  NEAR(edge.probability[2], std::exp(-40.)/(1+std::exp(-1.)), 0, 1e-15);
  NEAR(edge.entropy, -result.value.low + edge.probability[0], 0, 1e-15);
  choices[0] = {};
  REQUIRE(detail::combine(choices, 1, result, edge) == Status::ok);
  REQUIRE(edge.mass(1).high == 1 && edge.mass(1).low == -std::exp(-40.));
  double saved[4];
  edge.store(saved);
  detail::Transition restored;
  REQUIRE(detail::Transition::load(saved, restored) == Status::ok);
  for (size_t i = 0; i < 4; ++i) {
    edge.store(saved);
    saved[i] = std::numeric_limits<double>::quiet_NaN();
    REQUIRE(detail::Transition::load(saved, restored) == Status::malformed);
  }
  edge.store(saved);
  saved[0] = .5;
  REQUIRE(detail::Transition::load(saved, restored) == Status::malformed);
  choices[1] = choices[2] = {};
  REQUIRE(detail::combine(choices, .01, result, edge) == Status::ok);
  REQUIRE(!result.reached && !result.value.value() && !edge.entropy);
  double words[9];
  detail::PrefixRow row{words, 2};
  row.clear();
  REQUIRE(row.get(2, result) == Status::ok && !result.reached);
  REQUIRE(row.get(3, result) == Status::invalid_argument);
  words[2] = 2;
  REQUIRE(row.get(0, result) == Status::malformed);
  words[2] = 0;
  words[0] = 2;
  REQUIRE(row.get(0, result) == Status::malformed);
}

struct Recorder {
  std::vector<std::string> entries;
  size_t written = 0;
  template <class Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    REQUIRE(pass.tasks());
    entries.push_back(invocation(pass).entry);
    written += pass.elements();
    return {};
  }
};

void schedules() {
  Model m;
  auto& s = m.config;
  s = {3, 11, 7, 5, 3, 0, 0, 0};
  for (s.flags = 0; s.flags < 512; ++s.flags) {
    for (s.gradients = 0; s.gradients < 64; ++s.gradients) {
      s.reduction = (s.gradients+s.flags)%3;
      bool reject = s.gradients & 28 & ~s.flags;
      Sizes sizes;
      REQUIRE(Bridge::requirements(s, sizes).success() != reject);
      if (reject) {
        continue;
      }
      REQUIRE(sizes.workspace_bytes == sizes.rolling_bytes + sizes.transition_bytes
              + sizes.adjoint_bytes + sizes.partial_bytes);
      REQUIRE(sizes.cells == 231 && sizes.left_elements == 165 && sizes.right_elements == 105);
      REQUIRE(sizes.loss_elements == (s.reduction ? 1 : 3));
      bool reverse = (s.gradients & 47) || (s.flags & 32);
      REQUIRE(sizes.transition_bytes == (reverse ? sizes.cells*32 : 0));
      Recorder recorder;
      REQUIRE(Interface::evaluate(recorder, Data{m}).success());
      REQUIRE(recorder.written*4 == sizes.staging_bytes);
      REQUIRE(recorder.entries.size() == 2u + reverse);
      REQUIRE(recorder.entries.front() == "aigpu_soft_dtw_forward");
      REQUIRE(recorder.entries.back() == "aigpu_soft_dtw_reduce");
    }
  }
}

void bounds() {
  if constexpr (sizeof(size_t) > 4) {
    REQUIRE(detail::PrefixRow::stride(UINT32_MAX) == 3ull*(UINT32_MAX+1ull));
    REQUIRE(detail::PrefixRow::stride(UINT32_MAX/3) == UINT32_MAX+3ull);
    Model large;
    large.config = {1, 1, UINT32_MAX, 1, UINT32_MAX, AIGPU_DTW_LENGTHS, 0, 0};
    REQUIRE(large.check() == Status::ok);
    REQUIRE(large.count(Prefix) == 2*detail::PrefixRow::stride(large.config.right_frames));
  }
  Config s{1, 10000, 1024, 4, UINT32_MAX, 16, 16, 2};
  Sizes info;
  REQUIRE(Bridge::requirements(s, info).success());
  REQUIRE(info.workspace_bytes == 8*(3+1025*6));
  REQUIRE(!info.transition_bytes && !info.partial_bytes && !info.adjoint_bytes);
  s.gradients |= AIGPU_DTW_D_GAMMA;
  REQUIRE(Bridge::requirements(s, info).success());
  REQUIRE(info.transition_bytes == 10000*1024*32 && info.partial_bytes == 16);
  auto invalid = [&](auto change) {
    Config bad = s;
    change(bad);
    REQUIRE(!Bridge::requirements(bad, info).success());
    REQUIRE(info.partial_bytes == 16);
  };
  invalid([](Config& c) { c.gradients = 64; });
  invalid([](Config& c) { c.flags = 512; });
  invalid([](Config& c) { c.features = 0; });
  invalid([](Config& c) { c.batches = 0; });
  invalid([](Config& c) { c.reduction = 3; });
  invalid([](Config& c) { c.right_frames = c.left_frames = UINT32_MAX; });
  invalid([](Config& c) { c.batches = c.features = UINT32_MAX; });
}

} // namespace

int main() {
  branches();
  schedules();
  bounds();
  return check::done("Soft DTW prefix state, kernel scheduling and memory bounds");
}
