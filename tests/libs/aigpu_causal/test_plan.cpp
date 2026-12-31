// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/causal/backward.hpp"
#include "aigpu_dnn/causal/forward.hpp"
#include "aigpu_dnn/batch/binding.hpp"
#include "tensor_fixture.hpp"

#include <limits>

namespace {

using namespace aigpu::dnn::causal;
using tensor_fixture::location;
using aigpu::kernels::Status;
using Binding = aigpu::dnn::batch::Binding<Model>;
using Arguments = aigpu::dnn::batch::Arguments<Model>;

Model model() {
  Model m;
  m.config = {2, 6, 4, 6, 2, 3, 2, Model::valid ^ Model::required, Model::valid,
              AIGPU_CAUSAL_ENABLED | AIGPU_CAUSAL_RESET | AIGPU_CAUSAL_FINAL | AIGPU_CAUSAL_FINAL_UPSTREAM,
              AIGPU_CAUSAL_SILU, AIGPU_CAUSAL_SIGMOID, AIGPU_CAUSAL_GELU_TANH, .25f};
  return m;
}

void plans() {
  Model m = model();
  Plan plan;
  REQUIRE(Plan::describe(m, plan) == Status::ok);
  REQUIRE(m.history() == 4 && m.state_count() == 32 && m.filter_count() == 36);
  REQUIRE(m.in_group() == 2 && m.out_group() == 3);
  REQUIRE(plan.workspace() == 8 * (3 * 12 + 2 + 48 + 72));
  REQUIRE(plan.staging() == 4 * (72 + 32 + 48 + 36 + 6 + 32 + 48 + 72 + 72));
  REQUIRE(plan.capacity() == 2 * plan.staging() + plan.workspace() + 24);
  auto& c = m.config;
  for (size_t i = 0; i < 7; ++i) {
    auto copy = m;
    auto& shape = copy.config;
    uint32_t* fields[] = {&shape.batches, &shape.tokens, &shape.input, &shape.output,
                          &shape.groups, &shape.width, &shape.dilation};
    *fields[i] = 0;
    REQUIRE(Plan::describe(copy, plan) == Status::invalid_shape);
    REQUIRE(plan.model().config.width == 3 && plan.model().config.input == 4);
  }
  c.groups = 3;
  REQUIRE(m.check() == Status::invalid_shape);
  c.groups = 1;
  c.activation = 99;
  REQUIRE(m.check() == Status::unsupported);
  c.activation = AIGPU_CAUSAL_SILU;
  c.optional |= Model::required;
  REQUIRE(m.check() == Status::invalid_argument);
  c.optional = Model::valid ^ Model::required;
  c.gradients = 0;
  REQUIRE(m.check() == Status::invalid_argument);
  c.controls = 0;
  c.beta = 0;
  REQUIRE(m.check() == Status::invalid_argument);
  c.beta = std::numeric_limits<float>::quiet_NaN();
  REQUIRE(m.check() == Status::nonfinite);
  c.beta = 1;
  c.width = 1;
  REQUIRE(m.check() == Status::invalid_argument);
  c.width = UINT32_MAX;
  c.input = c.output = UINT32_MAX;
  REQUIRE(m.check() == Status::overflow);
  c.input = c.output = 2;
  c.dilation = UINT32_MAX;
  REQUIRE(m.check() == Status::overflow);
  c.width = 1;
  c.batches = c.tokens = UINT32_MAX;
  c.optional = c.gate_activation = c.input_activation = 0;
  c.beta = 0;
  REQUIRE(m.check() == Status::overflow);
}

void accounting() {
  for (uint32_t option = 0; option <= (Model::valid >> 2); ++option) {
    Model m = model();
    auto& c = m.config;
    c.optional = option << 2;
    if (!m.has(AIGPU_CAUSAL_INPUT_GATE)) {
      c.input_activation = AIGPU_CAUSAL_IDENTITY;
    }
    if (!m.has(AIGPU_CAUSAL_GATE)) {
      c.gate_activation = AIGPU_CAUSAL_IDENTITY;
    }
    if (!m.has(AIGPU_CAUSAL_RESIDUAL)) {
      c.beta = 0;
    }
    for (uint32_t gradient = 0; gradient <= Model::valid; ++gradient) {
      for (uint32_t modes = 0; modes < 8; ++modes) {
        c.gradients = gradient & (c.optional | Model::required);
        c.controls = modes;
        if ((modes & AIGPU_CAUSAL_FINAL) && c.gradients) {
          c.controls |= AIGPU_CAUSAL_FINAL_UPSTREAM;
        }
        Plan plan;
        REQUIRE(Plan::describe(m, plan) == Status::ok);
        size_t elements = Evaluate::elements(m) + Transpose::elements(m) + Parameters::elements(m);
        REQUIRE(plan.staging() == elements * sizeof(float));
        REQUIRE(m.indexed() == bool(modes & 3));
        REQUIRE((m.count(Drive) != 0) == m.has(AIGPU_CAUSAL_INPUT_GATE));
        size_t upstream = c.gradients ? m.output_count() : 0;
        REQUIRE(m.count(Model::Upstream) == upstream);
        REQUIRE(plan.section(Delta).bytes == (m.reverse() || m.parameters() ? 8 * m.output_count() : 0));
      }
    }
  }
}

void timeline() {
  constexpr size_t n = 6;
  Model m = model();
  m.config.batches = 1;
  m.config.gradients = 0;
  m.config.controls = AIGPU_CAUSAL_ENABLED | AIGPU_CAUSAL_RESET;
  m.config.optional = 0;
  m.config.input_activation = m.config.gate_activation = 0;
  m.config.beta = 0;
  Plan plan;
  REQUIRE(Plan::describe(m, plan) == Status::ok);
  std::vector<double> scratch(plan.workspace() / 8);
  std::vector<float> staging(plan.staging() / 4);
  std::vector<float> x(m.input_count()), filter(m.filter_count());
  uint8_t enabled[n];
  uint8_t reset[n];
  Arguments args;
  std::vector<float> output(m.output_count());
  args.results[0] = output.data();
  args.sources[0] = x.data();
  args.sources[1] = filter.data();
  args.masks[0] = enabled;
  args.masks[1] = reset;
  Binding binding;
  REQUIRE(Binding::connect(plan, args, binding) == Status::ok);
  Data data;
  REQUIRE(binding.host(location(scratch), location(staging), data) == Status::ok);
  Index compact{data};
  REQUIRE(compact.check() == Status::ok);
  for (unsigned bits = 0; bits < 1U << (2 * n); ++bits) {
    for (size_t i = 0; i < n; ++i) {
      enabled[i] = (bits >> i) & 1;
      reset[i] = (bits >> (n + i)) & 1;
    }
    aigpu::tensor::Metrics metrics;
    REQUIRE(compact.run(1, 0, metrics) == Status::ok && !metrics.elements);
    Timeline axis;
    REQUIRE(Timeline::open(data, 0, axis) == Status::ok);
    size_t position = m.history();
    size_t boundary = 0;
    for (size_t t = 0; t < n; ++t) {
      Point point;
      REQUIRE(axis.locate(t, point) == Status::ok);
      REQUIRE(point.active == bool(enabled[t]) && point.row == t);
      if (point.active) {
        if (reset[t]) {
          boundary = position;
        }
        REQUIRE(point.position == position && point.floor == boundary);
        size_t row;
        REQUIRE(axis.physical(position, row) == Status::ok && row == t);
        ++position;
      }
    }
    size_t first;
    REQUIRE(axis.final_boundary(first) == Status::ok && first == boundary && axis.stop() == position);
    REQUIRE(axis.physical(axis.stop(), first) == Status::invalid_argument);
  }
  Timeline axis;
  Point token;
  REQUIRE(Timeline::open(data, 1, axis) == Status::invalid_argument);
  REQUIRE(Timeline::open(data, 0, axis) == Status::ok);
  REQUIRE(axis.locate(n, token) == Status::invalid_argument);
  data.temporary(Ranks)[0] = std::numeric_limits<double>::quiet_NaN();
  REQUIRE(axis.locate(0, token) == Status::malformed);
  data.temporary(Order)[0] = 3.5;
  size_t row;
  REQUIRE(axis.physical(m.history(), row) == Status::malformed);
  data.temporary(Boundary)[0] = 2;
  REQUIRE(axis.boundary(0, row) == Status::malformed);
  data.temporary(Length)[0] = n + 1;
  REQUIRE(Timeline::open(data, 0, axis) == Status::malformed);
}

} // namespace

int main() {
  plans();
  accounting();
  timeline();
  return check::done("Causal storage, physical/compact indices and reset boundaries");
}
