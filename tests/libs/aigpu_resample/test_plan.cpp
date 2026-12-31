// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/resample/runner.hpp"
#include "check.hpp"

#include <limits>
#include <numeric>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::resample;
using aigpu::kernels::Status;

Model sample() {
  Model m;
  m.config = {3, 2, 200, 44100, 16000, 6, AIGPU_RESAMPLE_KAISER, AIGPU_RESAMPLE_ZERO,
              AIGPU_RESAMPLE_NORMALIZE, 127, .9375, 8, 0, 0, {0, 0}};
  return m;
}

void geometry() {
  auto m = sample();
  auto& c = m.config;
  for (c.source_rate = 1; c.source_rate <= 18; ++c.source_rate) {
    for (c.target_rate = 1; c.target_rate <= 18; ++c.target_rate) {
      auto g = m.grid();
      REQUIRE(std::gcd(g.up, g.down) == 1);
      REQUIRE(g.up*c.source_rate == g.down*c.target_rate);
      REQUIRE(g.count == (c.samples*c.target_rate+c.source_rate-1)/c.source_rate);
      double cutoff = std::min(1., double(c.target_rate)/c.source_rate)*c.rolloff;
      NEAR(g.cutoff, cutoff, 1e-16, 0);
      REQUIRE(g.radius == size_t(std::ceil(c.lobes / cutoff)));
      for (size_t i = 0; i < g.count; ++i) {
        auto center = g.center(i);
        REQUIRE(center.source >= 0 && center.source < c.samples);
        REQUIRE(static_cast<uint64_t>(center.source)*g.up+center.remainder == i*g.down);
        REQUIRE(center.remainder < g.up);
      }
    }
  }
  c.source_rate = 1;
  c.target_rate = c.samples = UINT32_MAX;
  c.first = uint64_t(UINT32_MAX)*UINT32_MAX - 1;
  c.count = 1;
  Sizes sizes;
  REQUIRE(Bridge::requirements(c, sizes).success());
  REQUIRE(sizes.selected_samples == 1 && sizes.phases == 1);
  auto g = m.grid();
  REQUIRE(g.active(UINT32_MAX-1) == 0 && g.active(UINT32_MAX) == 1);
  auto last = g.center(0);
  REQUIRE(last.source == UINT32_MAX-1 && last.remainder == UINT32_MAX-1);
  ++c.first;
  REQUIRE(!Bridge::requirements(c, sizes).success());
}

void windows() {
  auto m = sample();
  auto& c = m.config;
  for (float beta : {.0f, .25f, 1.f, 5.f, 14.f, 37.f, 64.f}) {
    c.beta = beta;
    auto bessel = detail::Bessel::evaluate(beta);
    NEAR(bessel.zero, std::cyl_bessel_i(0., beta), 2e-14, 2e-14);
    NEAR(beta*bessel.one_over_x, std::cyl_bessel_i(1., beta), 2e-14, 2e-14);
    auto taper = detail::Taper(c);
    for (int i = -127; i <= 127; ++i) {
      double x = i / 128.;
      double z = std::sqrt(1-x*x);
      auto w = taper.evaluate(x, 1-std::abs(x));
      double base = std::cyl_bessel_i(0., beta);
      double numerator = std::cyl_bessel_i(0., beta*z);
      double deriv = std::cyl_bessel_i(1., beta*z);
      double ref = z*deriv/base - numerator/base*(std::cyl_bessel_i(1., beta)/base);
      NEAR(w.value, numerator/base, 3e-14, 2e-14);
      NEAR(w.beta, ref, 4e-14, 2e-14);
      NEAR(w.slope, -x*beta*deriv/(z*base), 5e-14, 2e-14);
    }
  }
  for (int i = -2; i <= 2; ++i) {
    auto s = detail::Sinc::evaluate({i, 0});
    REQUIRE(s.value == (i == 0));
    REQUIRE(s.cosine == (i%2 ? -1 : 1));
    REQUIRE(s.slope == (i ? s.cosine/i : 0));
  }
  auto near_zero = detail::Sinc::evaluate({0, 1e-35});
  REQUIRE(near_zero.value == 1);
  NEAR(near_zero.slope, -3.289868133696453e-35, 0, 1e-15);
}

struct Recorder {
  std::vector<std::string> calls;
  size_t elements = 0;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& op) {
    REQUIRE(op.tasks());
    calls.emplace_back(invocation(op).entry);
    elements += op.elements();
    return {};
  }
};

void schedules() {
  auto m = sample();
  auto& c = m.config;
  for (c.flags = 0; c.flags < 128; ++c.flags) {
    for (c.window = 0; c.window < 3; ++c.window) {
      c.beta = c.window == AIGPU_RESAMPLE_KAISER ? 4 : 0;
      bool invalid = (!m.has(AIGPU_RESAMPLE_DELAYS) && m.has(AIGPU_RESAMPLE_D_DELAYS))
                  || (!c.beta && m.has(AIGPU_RESAMPLE_D_BETA));
      Sizes sizes;
      REQUIRE(Bridge::requirements(c, sizes).success() != invalid);
      if (invalid) {
        continue;
      }
      REQUIRE(sizes.total_samples == 73 && sizes.selected_samples == 73);
      REQUIRE(sizes.up == 160 && sizes.down == 441 && sizes.phases == 73);
      REQUIRE(sizes.workspace_bytes == sizes.coefficient_bytes + sizes.transpose_bytes
              + sizes.partial_bytes);
      REQUIRE(sizes.coefficient_bytes == m.tables()*73*sizes.taps*(1+m.parameters())*8);
      REQUIRE(sizes.upstream_elements == (m.gradients() ? sizes.result_elements : 0));
      Recorder recorder;
      REQUIRE(Interface::evaluate(recorder, Data{m}).success());
      REQUIRE(recorder.calls.size() == 1u + bool(m.tables()) + bool(m.parameters()));
      REQUIRE(recorder.calls[bool(m.tables())] == "aigpu_resample_process");
      REQUIRE(recorder.elements*4 == sizes.staging_bytes);
    }
  }
}

void bad() {
  auto reject = [](auto modify) {
    Model m = sample();
    modify(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok && !plan.ready());
  };
  reject([](Config& c) { c.source_rate = 0; });
  reject([](Config& c) { c.target_rate = 0; });
  reject([](Config& c) { c.samples = 0; });
  reject([](Config& c) { c.channels = 0; });
  reject([](Config& c) { c.batches = 0; });
  reject([](Config& c) { c.lobes = 0; });
  reject([](Config& c) { c.lobes = 1u << 20; });
  reject([](Config& c) { c.rolloff = std::numeric_limits<float>::denorm_min(); });
  reject([](Config& c) { c.rolloff = 1.1f; });
  reject([](Config& c) { c.beta = 65; });
  reject([](Config& c) { c.beta = std::numeric_limits<float>::quiet_NaN(); });
  reject([](Config& c) { c.first = 1; });
  reject([](Config& c) { c.count = 74; });
  reject([](Config& c) { c.padding = 4; });
  reject([](Config& c) { c.window = 3; });
  reject([](Config& c) { c.padding = 1; c.normalization = AIGPU_RESAMPLE_VALID; });
  reject([](Config& c) { c.channels = c.batches = UINT32_MAX; });
}

} // namespace

int main() {
  geometry();
  windows();
  schedules();
  bad();
  return check::done("Rational grid, phase, Kaiser derivatives, layout and bounds");
}
