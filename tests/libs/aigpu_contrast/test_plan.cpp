// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/contrast/runner.hpp"
#include "check.hpp"

#include <cmath>
#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::contrast;
using aigpu::kernels::Status;

void partitions() {
  detail::Peak peak;
  peak.consider(1, {0x1p80, -40});
  peak.consider(3, {0x1p80, 0});
  peak.consider(4, {0x1p80, 0});
  REQUIRE(peak.index == 3 && peak.count == 3 && peak.value.value() == 0x1p80);
  REQUIRE(peak.precedes(2, {0x1p80, 0}));
  REQUIRE(!peak.precedes(7, {0x1p80, 0}));
  detail::Terms terms;
  terms.add(peak, 1, {0x1p80, -40});
  terms.add(peak, 3, {0x1p80, 0});
  terms.add(peak, 4, {0x1p80, 0});
  auto result = terms.finish(peak);
  NEAR(result.log_mass, std::log(2.), 0, 1e-15);
  NEAR(result.mean_gap, 40./3., 0, 1e-15);
  NEAR(result.centered({0x1p80, 0}), 1./6., 0, 1e-15);
  NEAR(result.probability({0x1p80, -40}), std::exp(-40.)/2, 0, 1e-14);
  double saved[Model::distribution_words];
  result.store(saved);
  detail::Distribution decoded;
  REQUIRE(detail::Distribution::load(saved, 7, decoded) == Status::ok);
  REQUIRE(decoded.peak.count == 3 && decoded.peak.index == 3);
  for (size_t i = 0; i < Model::distribution_words; ++i) {
    result.store(saved);
    saved[i] = std::numeric_limits<double>::quiet_NaN();
    REQUIRE(detail::Distribution::load(saved, 7, decoded) == Status::malformed);
  }
  result.store(saved);
  REQUIRE(detail::Distribution::load(saved, 3, decoded) == Status::malformed);
}

void vectors() {
  float x[] = {1, -0x1p80f, 2, -3};
  auto n = detail::Norm::measure(x, 4, 2);
  REQUIRE(n.pivot == 1 && n.remainder == 16 && n.length == 0x1p80);
  auto y = n.component(x, 1);
  REQUIRE(y.high == -1 && y.low == 0x1p-157);
  double words[4];
  n.save(words);
  detail::Norm out;
  REQUIRE(detail::Norm::load(words, 4, out) == Status::ok && out.tail == n.tail);
  words[0] = 1.5;
  REQUIRE(detail::Norm::load(words, 4, out) == Status::malformed);
  words[0] = 4;
  REQUIRE(detail::Norm::load(words, 4, out) == Status::malformed);
  auto gap = detail::difference({1, 0x1p-80}, {1, -0x1p-80});
  REQUIRE(gap.value() == 0x1p-79);
  REQUIRE(!detail::Label{UINT32_MAX-1}.matches({UINT32_MAX-1}));
  REQUIRE(!detail::Label{UINT32_MAX}.active());
  REQUIRE(detail::Label{9}.matches({9}));
  detail::Label last{UINT32_MAX-1, true};
  REQUIRE(last.ordinary() && last.matches(last));
}

struct Recorder {
  std::vector<std::string> names;
  size_t written = 0;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    REQUIRE(pass.tasks());
    names.emplace_back(invocation(pass).entry);
    written += pass.elements();
    return {};
  }
};

void schedules() {
  Model m;
  auto& c = m.config;
  c = {10, 13, 7, 0, 0, 0, .5f, .5f, 0, .125f, 1, 0};
  for (c.flags = 0; c.flags < 1024; c.flags += 3) {
    c.similarity = (c.flags/3)%3;
    c.epsilon = c.similarity == AIGPU_CONTRAST_COSINE ? 1e-6f : 0;
    for (c.gradients = 0; c.gradients < 256; ++c.gradients) {
      bool invalid = !(c.flags & 1) || ((c.gradients & 8) && !(c.flags & 32))
                  || (((c.gradients >> 3) & 30) & ~c.flags);
      Sizes sizes;
      REQUIRE(Bridge::requirements(c, sizes).success() != invalid);
      if (invalid) {
        continue;
      }
      REQUIRE(sizes.pairs == 130 && sizes.rows == 23);
      REQUIRE(sizes.left_elements == 70 && sizes.right_elements == 91);
      REQUIRE(sizes.statistics_elements == (c.flags & 64 ? 138 : 0));
      REQUIRE(sizes.normalization_bytes == (c.similarity == 1 ? 4*23*8 : 0));
      REQUIRE(sizes.workspace_bytes == sizes.normalization_bytes + sizes.partition_bytes
              + sizes.adjoint_bytes + sizes.partial_bytes);
      Recorder recorder;
      REQUIRE(Interface::evaluate(recorder, Data{m}).success());
      REQUIRE(recorder.written*4 == sizes.staging_bytes);
      REQUIRE(recorder.names.size() == 3u + bool(c.gradients & 63) + bool(c.gradients & 12));
      REQUIRE(recorder.names[0] == "aigpu_contrast_prepare");
      REQUIRE(recorder.names[1] == "aigpu_contrast_forward");
      REQUIRE(recorder.names[2] == "aigpu_contrast_objective");
    }
  }
}

void bounds() {
  Config c{32768, 65536, 32, 0, 1, 7, 1, 1, 0, 0, 0, 0};
  Sizes sizes;
  REQUIRE(Bridge::requirements(c, sizes).success());
  REQUIRE(sizes.pairs == 2147483648u);
  REQUIRE(sizes.workspace_bytes < sizes.pairs/20);
  auto invalid = [&](auto change) {
    Config bad = c;
    change(bad);
    REQUIRE(!Bridge::requirements(bad, sizes).success());
    REQUIRE(sizes.pairs == 2147483648u);
  };
  invalid([](Config& s) { s.left_rows = 0; });
  invalid([](Config& s) { s.right_rows = 0; });
  invalid([](Config& s) { s.features = 0; });
  invalid([](Config& s) { s.gradients = 256; });
  invalid([](Config& s) { s.flags = 1024; });
  invalid([](Config& s) { s.left_factor = s.right_factor = 0; });
  invalid([](Config& s) { s.epsilon = 1; });
  invalid([](Config& s) { s.similarity = 1; });
  invalid([](Config& s) { s.similarity = 3; });
  invalid([](Config& s) { s.margin = -1; });
  invalid([](Config& s) { s.smoothing = 1.25f; });
  invalid([](Config& s) { s.margin = std::numeric_limits<float>::infinity(); });
  invalid([](Config& s) { s.reserved = 1; });
  invalid([](Config& s) { s.flags |= 64; s.left_rows = 16777217; });
  invalid([](Config& s) { s.features = s.left_rows = UINT32_MAX; });
}

} // namespace

int main() {
  partitions();
  vectors();
  schedules();
  bounds();
  return check::done("Contrastive row statistics, norms, scratch budgets and pass accounting");
}
