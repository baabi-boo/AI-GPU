// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/ffn/launch.hpp"
#include "aigpu_dnn/ffn/runner.hpp"
#include "aigpu_dnn/batch/binding.hpp"
#include "tensor_fixture.hpp"

#include <cstring>
#include <limits>

namespace {

using namespace tensor_fixture;
namespace f = aigpu::dnn::ffn;
namespace batch = aigpu::dnn::batch;

f::Model example() {
  f::Model model;
  auto& c = model.config;
  c.rows = 3;
  c.input = 3;
  c.hidden = 5;
  c.output = 2;
  c.alpha = 1;
  return model;
}

void shapes() {
  auto model = example();
  model.config.optional = f::Model::valid ^ f::Model::required;
  model.config.beta = 2;
  model.config.normalization = AIGPU_FFN_RMS;
  model.config.epsilon = .125f;
  constexpr size_t t = 3, d = 3, h = 5, o = 2;
  constexpr size_t expected[] = {t*d, h*d, h*d, h*o, h, h, o, d, d, t*o, o};
  constexpr auto excluded = f::bit(AIGPU_FFN_DOWN) | f::bit(AIGPU_FFN_DOWN_BIAS)
                          | f::bit(AIGPU_FFN_RESIDUAL) | f::bit(AIGPU_FFN_CHANNEL);
  for (uint32_t bits = 0; bits <= f::Model::valid; ++bits) {
    model.config.gradients = bits;
    f::Plan plan;
    REQUIRE(f::Plan::describe(model, plan) == Status::ok);
    REQUIRE(model.hidden_gradient() == bool(bits & ~excluded));
    size_t outputs = t * o;
    for (size_t j = 0; j < AIGPU_FFN_COUNT; ++j) {
      REQUIRE(model.count(f::source(j)) == expected[j]);
      size_t n = bits & f::bit(j) ? expected[j] : 0;
      REQUIRE(model.count(f::derivative(j)) == n);
      outputs += n;
    }
    REQUIRE(model.count(f::Upstream) == (bits ? t*o : 0));
    REQUIRE(plan.staging() == 4 * outputs);
    REQUIRE(f::Contract::elements(model) + f::LastParameters::elements(model)
            + f::FirstParameters::elements(model) + f::Input::elements(model)
            + f::Affine::elements(model)
            + (model.wants(AIGPU_FFN_X) ? t*d : 0) == outputs);
    auto checkpoint = model;
    checkpoint.config.controls = AIGPU_FFN_CHECKPOINT;
    f::Plan smaller;
    auto status = f::Plan::describe(checkpoint, smaller);
    if (bits & ~excluded) {
      REQUIRE(status == Status::ok);
      REQUIRE(smaller.workspace() + 8*t*h == plan.workspace());
      REQUIRE(smaller.capacity() + 8*t*h == plan.capacity());
      if (model.gate_gradient() && model.up_gradient()) {
        REQUIRE(checkpoint.gate_delta() != checkpoint.up_delta());
      }
    } else {
      REQUIRE(status == Status::invalid_argument);
    }
  }
}

void malformed() {
  auto model = example();
  f::Sizes sizes{};
  REQUIRE(f::native::requirements(model.config, sizes).success());
  REQUIRE(sizes.hidden_elements == 15 && sizes.workspace_bytes == 120);
  auto invalid = [&](auto change) {
    auto copy = model.config;
    change(copy);
    f::Sizes saved = sizes;
    REQUIRE(!f::native::requirements(copy, sizes).success());
    REQUIRE(!std::memcmp(&saved, &sizes, sizeof(saved)));
  };
  invalid([](auto& c) { c.optional = f::bit(AIGPU_FFN_X); });
  invalid([](auto& c) { c.optional = f::bit(AIGPU_FFN_UP_BIAS); });
  invalid([](auto& c) { c.gradients = f::bit(AIGPU_FFN_CHANNEL); });
  invalid([](auto& c) { c.alpha = 0; });
  invalid([](auto& c) { c.beta = 1; });
  invalid([](auto& c) { c.reserved_tail = 1; });
  invalid([](auto& c) { c.gradients = 2048; });
  invalid([](auto& c) { c.controls = 64; });
  invalid([](auto& c) { c.controls = AIGPU_FFN_UNIT_OFFSET; });
  invalid([](auto& c) { c.controls = AIGPU_FFN_GATE_MAX_ONLY; });
  invalid([](auto& c) { c.controls = AIGPU_FFN_OUTPUT_KEEP; });
  invalid([](auto& c) { c.controls = AIGPU_FFN_HIDDEN_KEEP; c.hidden_multiplier = .5f; });
  invalid([](auto& c) { c.output_multiplier = 2; });
  invalid([](auto& c) { c.epsilon = NAN; });
  invalid([](auto& c) { c.normalization = AIGPU_FFN_RMS; });
  invalid([](auto& c) { c.normalization = 3; });
  invalid([](auto& c) { c.activation = 7; });
  invalid([](auto& c) { c.silu_scale = 1; });
  invalid([](auto& c) { c.up_shift = .5f; });
  invalid([](auto& c) { c.gate_limit = -1; });
  invalid([](auto& c) { c.up_limit = 1; });
  invalid([](auto& c) { c.hidden = 0; });
  invalid([](auto& c) { c.hidden = c.output = UINT32_MAX; });
  invalid([](auto& c) { c.rows = c.input = UINT32_MAX; });
  f::native::Engine engine;
  auto outcome = f::native::run(engine, sizes.device_bytes - 1, model.config, {});
  REQUIRE(outcome.status == Status::insufficient_storage && outcome.stage == f::Stage::allocate);
}

void frames() {
  f::Model model = example();
  model.config.controls = AIGPU_FFN_ENABLED;
  f::Plan plan;
  f::Data data;
  REQUIRE(f::Data::device(plan, {}, data) == Status::wrong_order);
  REQUIRE(f::Plan::describe(model, plan) == Status::ok);
  Buffer allocation{0x10000, plan.capacity()};
  REQUIRE(f::Data::device(plan, allocation, data) == Status::ok);
  size_t offset = 0;
  for (size_t i = 0; i < f::Model::slots; ++i) {
    auto part = plan.section(i);
    REQUIRE(part.offset == offset && part.bytes == data.planes[i].bytes);
    REQUIRE(part.bytes ? data.planes[i].address == allocation.address + offset : data.planes[i].absent());
    offset += part.bytes;
  }
  REQUIRE(offset == plan.capacity());
  REQUIRE(data.overlaps(allocation.region()));
  REQUIRE(!data.overlaps({0, 8}));
  REQUIRE(f::Prepare{data}.check() == Status::wrong_order);
  REQUIRE(f::InputGradient{data}.check() == Status::wrong_order);
  REQUIRE(f::Expansion{data}.check() == Status::ok && f::Output{data}.check() == Status::ok);
  REQUIRE(f::ExpandGradient{data}.check() == Status::wrong_order);
  REQUIRE(data.source(f::Result).empty() && data.temporary(f::Enabled).empty());
  data.planes[f::Result].address = data.planes[f::Hidden].address;
  REQUIRE(data.check() == Status::overlap);
  REQUIRE(f::Data::device(plan, allocation, data) == Status::ok);
  --data.planes[f::Hidden].bytes;
  REQUIRE(data.check() == Status::insufficient_storage);
  ++allocation.address;
  REQUIRE(f::Data::device(plan, allocation, data) == Status::misaligned);
  --allocation.address;
  --allocation.bytes;
  REQUIRE(f::Data::device(plan, allocation, data) == Status::insufficient_storage);
}

void staging() {
  f::Model model = example();
  model.config.gradients = f::bit(AIGPU_FFN_GATE);
  model.config.controls = AIGPU_FFN_ENABLED;
  f::Plan plan;
  f::Data data;
  REQUIRE(f::Plan::describe(model, plan) == Status::ok);
  std::vector<float> x(15), y(6, 55), g(15, 66);
  std::vector<double> work(plan.workspace()/8);
  std::vector<float> output(plan.staging()/4);
  std::vector<uint8_t> enabled{1, 1, 1};
  batch::Binding<f::Model> binding;
  batch::Arguments<f::Model> args;
  for (size_t i : {f::source(AIGPU_FFN_X), f::source(AIGPU_FFN_GATE),
                   f::source(AIGPU_FFN_DOWN), f::Upstream}) {
    args.sources[i - f::Model::inputs] = x.data();
  }
  args.results[0] = y.data();
  args.results[AIGPU_FFN_GATE + 1] = g.data();
  args.masks[2] = enabled.data();
  REQUIRE(binding.validate() == Status::wrong_order);
  REQUIRE(decltype(binding)::connect(plan, args, binding) == Status::ok);
  REQUIRE(binding.validate() == Status::ok);
  auto copy = args;
  copy.results[0] = x.data() + 1;
  REQUIRE(decltype(binding)::connect(plan, copy, binding) == Status::overlap);
  copy = args;
  copy.masks[0] = enabled.data();
  REQUIRE(decltype(binding)::connect(plan, copy, binding) == Status::invalid_argument);
  x[14] = std::numeric_limits<float>::infinity();
  REQUIRE(binding.validate() == Status::nonfinite);
  x[14] = 1;
  enabled[1] = 2;
  REQUIRE(binding.validate() == Status::malformed);
  enabled[1] = 1;
  REQUIRE(binding.host(location(work), location(output), data) == Status::ok);
  bool value;
  REQUIRE(data.enabled(f::Enabled, 2, value) == Status::ok && value);
  REQUIRE(data.enabled(f::Enabled, 3, value) == Status::insufficient_storage);
  REQUIRE(data.enabled(f::Hidden, 0, value) == Status::invalid_argument);
  auto damaged = data;
  damaged.planes[f::GateTape].address -= 8;
  REQUIRE(damaged.check() == Status::invalid_layout);
  output.back() = NAN;
  REQUIRE(binding.publish(location(output)) == Status::nonfinite);
  REQUIRE(g.back() == 66 && y.front() == 55);
  output.back() = 11;
  REQUIRE(binding.publish(location(output)) == Status::ok);
  REQUIRE(g.back() == 11 && y.front() == 0);
}

void activation() {
  auto model = example();
  auto& c = model.config;
  c.gradients = f::bit(AIGPU_FFN_X);
  c.optional = f::bit(AIGPU_FFN_UP);
  c.gate_limit = 2;
  c.up_limit = 3;
  c.up_shift = 1;
  f::Product p;
  REQUIRE(f::Product::evaluate(model, 2, 1, 2, p) == Status::ok);
  REQUIRE(p.value == 8 && p.gate == 0 && p.up == 4);
  REQUIRE(f::Product::evaluate(model, -5, -3, 1, p) == Status::ok);
  REQUIRE(p.value == 4 && p.gate == 0 && p.up == 0);
  c.controls = AIGPU_FFN_GATE_MAX_ONLY;
  REQUIRE(f::Product::evaluate(model, -5, -3, 1, p) == Status::ok);
  REQUIRE(p.value == 10 && p.gate == -2 && p.up == 0);
  REQUIRE(f::Product::evaluate(model, NAN, 1, 1, p) == Status::nonfinite);
  for (c.activation = 0; c.activation <= AIGPU_FFN_SQUARED_RELU; ++c.activation) {
    for (int i = -72; i <= 72; ++i) {
      double x = i / 7. + .0625;
      f::ActivationPair pair, a, b;
      constexpr double step = 1e-5;
      REQUIRE(f::ActivationPair::evaluate(c, x, pair) == Status::ok);
      REQUIRE(f::ActivationPair::evaluate(c, x-step, a) == Status::ok);
      REQUIRE(f::ActivationPair::evaluate(c, x+step, b) == Status::ok);
      NEAR(pair.slope, (b.value-a.value)/(2*step), 1e-9, 2e-9);
    }
  }
}

void parallel_gradient() {
  auto c = example().config;
  c.rows = c.hidden = c.output = 1;
  c.input = 2;
  c.epsilon = .125f;
  c.gradients = f::bit(AIGPU_FFN_X);
  constexpr float large = 0x1p48f;
  constexpr float amplified = 0x1p112f;
  const float x[] = {large, -large};
  const float gate[] = {1, -1};
  const float down = 1;
  float y, dx[2];
  f::Arrays arrays{};
  arrays.inputs[AIGPU_FFN_X] = x;
  arrays.inputs[AIGPU_FFN_GATE] = gate;
  arrays.inputs[AIGPU_FFN_DOWN] = &down;
  arrays.upstream = &amplified;
  arrays.result = &y;
  arrays.derivatives[AIGPU_FFN_X] = dx;
  for (uint32_t norm : {AIGPU_FFN_RMS, AIGPU_FFN_LAYER}) {
    c.normalization = norm;
    REQUIRE(f::native::host(c, arrays, 2).success());
    double expected = double(amplified) * c.epsilon / std::pow(double(large), 3);
    REQUIRE(y == 2);
    NEAR(dx[0], expected, 0, 1e-6);
    NEAR(dx[1], -expected, 0, 1e-6);
  }
}

} // namespace

int main() {
  shapes();
  malformed();
  frames();
  staging();
  activation();
  parallel_gradient();
  return check::done("FFN schedules, memory, activation slopes, and normalized transposes");
}
