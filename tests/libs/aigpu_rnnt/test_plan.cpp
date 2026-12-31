// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/rnnt/runner.hpp"
#include "check.hpp"

#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::rnnt;
using aigpu::kernels::Status;

Model joint() {
  Model m;
  m.config = {3, 225, 23, 30, 6, 5, AIGPU_RNNT_JOINT, AIGPU_RNNT_TANH,
              AIGPU_CTC_ROWS, 63, 126, 15, 1, 0, 0, 0};
  return m;
}

void activations() {
  using detail::Activation;
  for (double x : {-30., -4., -.1, 0., .2, 1., 2., 24.}) {
    auto a = Activation::evaluate(AIGPU_RNNT_LINEAR, {x, 0});
    REQUIRE(a.slope == 1 && a.value.value() == x);
    auto b = Activation::evaluate(AIGPU_RNNT_TANH, {x, 0});
    NEAR(b.value.value(), std::tanh(x), 0, 5e-16);
    NEAR(b.slope, 1 / (std::cosh(x)*std::cosh(x)), 0, 8e-16);
    auto c = Activation::evaluate(AIGPU_RNNT_RELU, {x, 0});
    REQUIRE(c.value.value() == (x > 0 ? x : 0));
    REQUIRE(c.slope == (x > 0 ? 1 : 0));
    auto d = Activation::evaluate(AIGPU_RNNT_SILU, {x, 0});
    NEAR(d.value.value(), x/(1 + std::exp(-x)), 0, 6e-16);
    NEAR(d.slope, (1 + x/(1+std::exp(x)))/(1 + std::exp(-x)), 0, 1e-15);
  }
  auto large = Activation::evaluate(AIGPU_RNNT_TANH, {-48, 0});
  REQUIRE(large.value.high == -1);
  NEAR(large.value.low, 2*std::exp(-96.), 0, 1e-15);
  double storage[6];
  detail::Sums totals{storage, 3};
  totals.clear();
  totals.multiply(1, 0x1p85, 1.5);
  totals.multiply(1, 3, 7);
  totals.multiply(1, -0x1p85, 1.5);
  REQUIRE(totals.get(1).value() == 21 && totals.get(0).value() == 0 && totals.get(2).value() == 0);
}

void storage() {
  Model m = joint();
  Sizes tiled, full;
  REQUIRE(Bridge::requirements(m.config, tiled).success());
  REQUIRE(tiled.checkpoint_rows == 15 && m.count(Checkpoints) == 3*15*31*2);
  REQUIRE(tiled.lattice_bytes == 16*3*(1+31*(15+15+2)));
  REQUIRE(tiled.joint_bytes == 8*3*(2*6+6+2*23));
  REQUIRE(m.count(ProjectionPartials) == 3*23*6*2);
  REQUIRE(m.count(PredictorRows) == 3*31*6*2);
  REQUIRE(!tiled.score_elements && tiled.cells == 3*225*31);
  m.config.stride = 1;
  REQUIRE(Bridge::requirements(m.config, full).success());
  REQUIRE(tiled.lattice_bytes*6 < full.lattice_bytes);
  REQUIRE(tiled.staging_bytes == full.staging_bytes);
  REQUIRE(tiled.adjoint_bytes == full.adjoint_bytes);
  REQUIRE(tiled.joint_bytes == full.joint_bytes);
  Data data{m};
  detail::Example item(data, 2);
  REQUIRE(item.cell(224, 30) == full.cells-1);
  REQUIRE(item.prediction(30) == 92);
  REQUIRE(detail::Example(data, 3).open() == Status::invalid_argument);
  item.target.frames = 8;
  item.target.length = 2;
  m.config.delay = 2;
  data.model.config = m.config;
  REQUIRE(item.penalty(7) == 2 && item.permits(3, 1) && !item.permits(3, 2));
  detail::Replay replay(item);
  REQUIRE(replay.prepare(0, 1) == Status::ok);
  REQUIRE(replay.prepare(4, 6) == Status::invalid_argument);
  REQUIRE(replay.prepare(8, 9) == Status::invalid_argument);
  data.model.config.stride = 2;
  REQUIRE(replay.prepare(3, 4) == Status::invalid_argument);
}

struct Recorder {
  std::vector<std::string> names;
  size_t elements = 0;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    REQUIRE(pass.tasks());
    names.emplace_back(invocation(pass).entry);
    elements += pass.elements();
    return {};
  }
};

void schedules() {
  Model m = joint();
  auto& c = m.config;
  for (c.kind = 0; c.kind <= AIGPU_RNNT_JOINT; ++c.kind) {
    c.hidden = m.joint() ? 4 : 0;
    c.activation = m.joint() ? AIGPU_RNNT_SILU : AIGPU_RNNT_LINEAR;
    for (c.flags = 0; c.flags < 64; ++c.flags) {
      for (c.gradients = 0; c.gradients < 128; ++c.gradients) {
        c.reduction = (c.gradients + c.flags) % 4;
        bool reverse = (c.gradients & 63) || (c.flags & 32);
        c.stride = reverse ? 4 : 0;
        bool invalid = (!m.joint() && ((c.flags & 4) || (c.gradients & 30)))
                    || (m.joint() && (c.gradients & 1))
                    || ((c.gradients & 16) && !(c.flags & 4))
                    || ((c.gradients & 32) && !(c.flags & 2))
                    || ((c.gradients & 64) && !(c.flags & 1))
                    || ((c.kind == 1 || c.kind == 2) && (c.flags & 2));
        Sizes s;
        REQUIRE(Bridge::requirements(c, s).success() != invalid);
        if (!invalid) {
          REQUIRE(s.workspace_bytes == s.lattice_bytes + s.joint_bytes + s.adjoint_bytes);
          REQUIRE(s.upstream_elements == (c.gradients ? s.loss_elements : 0));
          REQUIRE(s.checkpoint_rows == (reverse ? 57 : 0));
          Recorder recorder;
          REQUIRE(Interface::evaluate(recorder, Data{m}).success());
          REQUIRE(recorder.names.size() == 2u + reverse);
          REQUIRE(recorder.names.front() == "aigpu_rnnt_forward");
          REQUIRE(recorder.names.back() == "aigpu_rnnt_reduce");
          REQUIRE(recorder.elements*4 == s.staging_bytes);
        }
      }
    }
  }
}

void rejected() {
  auto bad = [](auto change) {
    Model m = joint();
    change(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok && !plan.ready());
  };
  bad([](Config& c) { c.tokens = 0; });
  bad([](Config& c) { c.batches = 0; });
  bad([](Config& c) { c.hidden = 0; });
  bad([](Config& c) { c.blank = c.classes; });
  bad([](Config& c) { c.kind = 4; });
  bad([](Config& c) { c.reduction = 4; });
  bad([](Config& c) { c.activation = 4; });
  bad([](Config& c) { c.flags = 64; });
  bad([](Config& c) { c.gradients = 128; });
  bad([](Config& c) { c.delay = -.5; });
  bad([](Config& c) { c.delay = std::numeric_limits<float>::infinity(); });
  bad([](Config& c) { c.stride = 0; });
  bad([](Config& c) { c.stride = c.tokens+1; });
  bad([](Config& c) { c.reserved = 1; });
  bad([](Config& c) { c.scale = 0; });
  bad([](Config& c) { c.batches = c.classes = UINT32_MAX; });
  bad([](Config& c) { c.targets = c.hidden = UINT32_MAX; });
  bad([](Config& c) { c.tokens = c.targets = UINT32_MAX; });
}

} // namespace

int main() {
  activations();
  storage();
  schedules();
  rejected();
  return check::done("Transducer replay, activations, joint scratch and request bounds");
}
