// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/recurrent/runner.hpp"
#include "check.hpp"

#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::recurrent;
using aigpu::kernels::Status;

Model projected() {
  Model m;
  m.config = {2, 5, 3, 4, 2, AIGPU_RECURRENT_LSTM, AIGPU_RECURRENT_BOTH,
              2040, 2047, 15, 1, .8f, .3f};
  return m;
}

void chronology() {
  auto m = projected();
  uint8_t enabled[] = {1, 0, 1, 1, 0, 1, 1, 1, 1, 1};
  uint8_t reset[] = {0, 1, 0, 0, 0, 1, 0, 0, 0, 0,
                     1, 1, 0, 0, 0, 0, 1, 0, 0, 0};
  Data data{m};
  data.planes[Model::Enabled] = {reinterpret_cast<uintptr_t>(enabled), sizeof(enabled)};
  data.planes[Model::Reset] = {reinterpret_cast<uintptr_t>(reset), sizeof(reset)};
  for (size_t i = 0; i < m.streams(); ++i) {
    detail::Stream stream(data, i);
    REQUIRE(stream.index() == i && stream.direction() == i/2);
    detail::Point point;
    for (size_t step = 0; step < 5; ++step) {
      REQUIRE(stream.visit(step, point) == Status::ok);
      size_t token = i < 2 ? step : 4-step;
      size_t row = 5*(i%2) + token;
      REQUIRE(point.step == step && point.token == token && point.row == row);
      REQUIRE(point.enabled == bool(enabled[row]));
      REQUIRE(point.reset == (enabled[row] && reset[5*i+token]));
      REQUIRE(stream.output(point) == 4*row + 2*(i/2));
    }
    REQUIRE(stream.visit(5, point) == Status::invalid_argument);
  }
  detail::Point point;
  REQUIRE(detail::Stream(data, 4).visit(0, point) == Status::invalid_argument);
  enabled[0] = 255;
  REQUIRE(detail::Stream(data, 0).visit(0, point) == Status::malformed);
  enabled[0] = 1;
  reset[0] = 2;
  REQUIRE(detail::Stream(data, 0).visit(0, point) == Status::malformed);
}

void workspace() {
  auto m = projected();
  REQUIRE(m.output_width() == 2 && m.state() == 6);
  REQUIRE(m.gate_count() == 4 && m.gate_size() == 16);
  REQUIRE(m.operand_count(AIGPU_RECURRENT_PEEPHOLE) == 24);
  REQUIRE(m.operand_count(AIGPU_RECURRENT_WP) == 16);
  REQUIRE(m.operand_count(AIGPU_RECURRENT_H_SCALE) == 8);
  Sizes sizes;
  REQUIRE(Bridge::requirements(m.config, sizes).success());
  REQUIRE(sizes.final_elements == 24 && sizes.result_elements == 40);
  REQUIRE(m.count(States) == 4*6*6 && m.count(CarryGradient) == 4*2*6);
  REQUIRE(m.count(Unprojected) == 4*5*4);
  REQUIRE(m.count(ProjectionGradient) == 4*5*2);
  m.config.controls |= AIGPU_RECURRENT_RECOMPUTE;
  Sizes recompute;
  REQUIRE(Bridge::requirements(m.config, recompute).success());
  REQUIRE(sizes.workspace_bytes - recompute.workspace_bytes == 4*4*16*8);
  REQUIRE(sizes.staging_bytes == recompute.staging_bytes);

  m.config.controls = AIGPU_RECURRENT_FINAL;
  m.config.gradients = Model::bit(AIGPU_RECURRENT_INITIAL);
  REQUIRE(!m.retain_projection() && !m.retain_adjoint());
  REQUIRE(m.count(Unprojected) == 4*4 && m.count(ProjectionGradient) == 4*2);
  REQUIRE(m.count(GateGradient) == 4*16);
  m.config.gradients = 0;
  REQUIRE(Bridge::requirements(m.config, sizes).success());
  REQUIRE(m.count(Gates) == 4*16 && m.count(States) == 4*2*6);
  REQUIRE(!m.count(ProjectionGradient) && !m.count(GateGradient));
  REQUIRE(!m.count(CarryGradient) && !m.count(ScaleGradient));
  m.config.tokens *= 100;
  Sizes longer;
  REQUIRE(Bridge::requirements(m.config, longer).success());
  REQUIRE(sizes.workspace_bytes == longer.workspace_bytes);
  REQUIRE(100*sizes.result_elements == longer.result_elements);
}

struct Trace {
  size_t elements = 0;
  std::vector<std::string> calls;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    REQUIRE(pass.tasks() > 0);
    calls.emplace_back(invocation(pass).entry);
    elements += pass.elements();
    return {};
  }
};

void schedules() {
  for (unsigned kind = 0; kind <= AIGPU_RECURRENT_COUPLED; ++kind) {
    for (unsigned direction = 0; direction <= AIGPU_RECURRENT_BOTH; ++direction) {
      for (uint32_t selection = 0; selection <= 2047; selection += 11) {
        Model m = projected();
        auto& c = m.config;
        c.cell = kind;
        c.direction = direction;
        if (!m.lstm()) {
          c.optional &= ~(64u | 128u | 256u);
          c.forget_bias = c.cell_clip = c.projection_clip = 0;
          c.projection = 0;
        }
        c.gradients = selection & (7 | c.optional);
        if (!c.gradients) {
          c.controls &= ~AIGPU_RECURRENT_FINAL_UPSTREAM;
        }
        Sizes s;
        REQUIRE(Bridge::requirements(c, s).success());
        Trace trace;
        REQUIRE(execute(trace, Data{m}).success());
        REQUIRE(trace.calls[0] == "aigpu_recurrent_forward");
        REQUIRE(trace.elements * 4 == s.staging_bytes);
        size_t expected = 1 + m.training() + m.wants(AIGPU_RECURRENT_X) + m.parameters();
        REQUIRE(trace.calls.size() == expected);
        size_t parameters = detail::Parameters::tasks(m);
        detail::Parameter entry;
        REQUIRE(detail::Parameter::select(m, parameters, entry) == Status::invalid_argument);
        if (parameters) {
          REQUIRE(trace.calls.back() == "aigpu_recurrent_parameters");
          for (size_t i : {size_t(0), parameters / 2, parameters - 1}) {
            REQUIRE(detail::Parameter::select(m, i, entry) == Status::ok);
            REQUIRE(entry.streams.begin < entry.streams.end && entry.streams.end <= m.streams());
            REQUIRE(entry.index < s.elements[entry.operand]);
            REQUIRE(m.wants(entry.operand));
          }
        }
      }
    }
  }
}

void arithmetic() {
  auto gate = aigpu::dnn::ffn::Logistic::evaluate(50);
  REQUIRE(gate.high == 1 && gate.low > 0);
  NEAR(detail::blend(gate, 0, 1), std::exp(-50.), 0, 1e-14);
  NEAR(detail::blend(gate, -1, 1e20), -1 + std::exp(-50.)*1e20, 0, 1e-14);
  REQUIRE(detail::sigmoid_slope(gate) == gate.low);
  REQUIRE(detail::bound(-2, 1) == -1 && !detail::interior(-1, 1));
  REQUIRE(detail::bound(3, 0) == 3 && detail::interior(-3, 0));
  NEAR(detail::tanh_slope(-40), 4*std::exp(-80.), 0, 1e-14);
  double slots[] = {0, 0, 1, 2};
  detail::Slopes slopes{slots, 1, 3, true};
  REQUIRE(slopes.recurrent(2) == 2);
  REQUIRE(slopes.check(4) == Status::ok);
  slots[3] = std::numeric_limits<double>::infinity();
  REQUIRE(slopes.check(4) == Status::overflow);
}

void invalid() {
  auto reject = [](auto edit) {
    auto m = projected();
    edit(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok && !plan.ready());
  };
  reject([](Config& c) { c.input = 0; });
  reject([](Config& c) { c.projection = c.hidden + 1; });
  reject([](Config& c) { c.cell = AIGPU_RECURRENT_TANH; });
  reject([](Config& c) { c.cell = 6; });
  reject([](Config& c) { c.direction = 3; });
  reject([](Config& c) { c.optional |= 1; });
  reject([](Config& c) { c.gradients = 1 << 20; });
  reject([](Config& c) { c.gradients = c.optional = 0; });
  reject([](Config& c) { c.gradients = 0; });
  reject([](Config& c) { c.controls = AIGPU_RECURRENT_FINAL_UPSTREAM; });
  reject([](Config& c) { c.controls = 32; });
  reject([](Config& c) { c.cell_clip = -1; });
  reject([](Config& c) { c.projection_clip = -1; });
  reject([](Config& c) { c.forget_bias = std::numeric_limits<float>::infinity(); });
  reject([](Config& c) { c.batches = c.tokens = UINT32_MAX; });
  reject([](Config& c) { c.hidden = c.input = UINT32_MAX; });
  reject([](Config& c) { c.batches = c.hidden = UINT32_MAX; });
}

} // namespace

int main() {
  chronology();
  workspace();
  schedules();
  arithmetic();
  invalid();
  return check::done("Recurrent direction, parameter coverage, storage reuse and arithmetic");
}
